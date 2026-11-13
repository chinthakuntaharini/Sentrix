"""
Confidence-aware OCR cascade.

Uses the OCR engines Sentrix already integrates (they are attached to the
`OCRReader` instance by the desktop app) but decides *when* each one runs:

1. Plate recognisers (PaddleOCR's text-line model, when installed) read the
   plate crop the plate detector found.
2. The local EasyOCR reader runs on a rectified, enhanced plate crop, unless a
   recogniser already gave a strong, valid registration. Raw text is kept as
   read; format decisions are left to `PlateAggregator`.
3. Other local engines (the full PaddleOCR pipeline) are consulted only if the
   result is weak.
4. Configured cloud engines are consulted only for weak results, only when the
   caller allows it (once per vehicle on its sharpest crop) and rate-limited.

`read_thorough()` is the slower variant used once per vehicle on its best
snapshots: every local engine reads several preparations of the crop.

Every engine's answer is returned as a separate reading so that agreement
between engines and frames, not one engine's self-reported score, is what
makes a plate reliable.
"""

import logging
import re
import time
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional, Tuple

import numpy as np

from multicam.plate_image import enhance_plate, prepare_plate, snapshot_variants
from multicam.plate_text import FORMAT_BHARAT, FORMAT_INDIAN, FORMAT_INVALID, classify_format, normalize_plate

logger = logging.getLogger(__name__)

CLOUD_MODES = ("keyed", "all", "off")
_ALLOWLIST = "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"


@dataclass
class OCRResult:
    text_raw: str
    confidence: float
    engine: str


def _engine_available(engine: Any) -> bool:
    if engine is None:
        return False
    try:
        available = getattr(engine, "is_available", True)
        return bool(available() if callable(available) else available)
    except Exception:
        return False


class OCRCascade:
    CLOUD_MAX_MISSES = 5            # consecutive empty answers before a cloud engine is paused
    CLOUD_PAUSE_SECONDS = 600.0

    STRONG_RECOGNISER = 0.85        # a recogniser reading this sure of a valid plate makes EasyOCR redundant
    SECOND_OPINION = 0.50           # ... and from this sure, EasyOCR reads once and is not retried

    def __init__(self, primary: Any = None,
                 local_fallbacks: Optional[List[Tuple[str, Any]]] = None,
                 cloud_fallbacks: Optional[List[Tuple[str, Any]]] = None,
                 escalate_below: float = 0.55, cloud_min_interval_s: float = 2.0,
                 cloud_confidence_cap: float = 0.80,
                 clock: Callable[[], float] = time.time,
                 recognizers: Optional[List[Tuple[str, Any]]] = None):
        self.primary = primary
        self.local_fallbacks = list(local_fallbacks or [])
        self.cloud_fallbacks = list(cloud_fallbacks or [])
        self.recognizers = list(recognizers or [])      # may still be loading: checked per call
        self.escalate_below = escalate_below
        self.cloud_min_interval_s = cloud_min_interval_s
        self.cloud_confidence_cap = cloud_confidence_cap
        self._clock = clock
        self._last_cloud_call = 0.0
        self.stats: Dict[str, int] = {}
        self._self_tested: set = set()
        self._cloud_misses: Dict[str, int] = {}
        self._cloud_paused_until: Dict[str, float] = {}
        self.disabled: Dict[str, str] = {}          # engine name -> why it is not used

    @classmethod
    def from_reader(cls, ocr_reader: Any, settings: Dict[str, Any]) -> "OCRCascade":
        """Build the cascade from the app's OCRReader and its attached engines."""
        mode = settings.get("ocr_cloud_fallback", "keyed")
        if mode not in CLOUD_MODES:
            mode = "keyed"
        local, cloud, recognizers = [], [], []
        if ocr_reader is not None:
            rec = getattr(ocr_reader, "paddle_rec", None)
            if rec is not None and (getattr(rec, "is_loading", False) or _engine_available(rec)):
                recognizers.append(("PaddleOCR", rec))
            paddle = getattr(ocr_reader, "paddle_ocr", None)
            if _engine_available(paddle):
                local.append(("PaddleOCR", paddle))
            if mode != "off":
                # Engines the user supplied credentials for.
                for name, attr in (("OCR.Space", "ocrspace_ocr"), ("Azure", "azure_ocr"),
                                   ("Google Vision", "google_vision_ocr")):
                    engine = getattr(ocr_reader, attr, None)
                    if _engine_available(engine):
                        cloud.append((name, engine))
                # Hugging Face needs no key, so it is only used when explicitly opted in.
                if mode == "all":
                    hf = getattr(ocr_reader, "huggingface_ocr", None)
                    if _engine_available(hf):
                        cloud.append(("Hugging Face", hf))
        return cls(primary=ocr_reader, local_fallbacks=local, cloud_fallbacks=cloud,
                   escalate_below=float(settings.get("ocr_escalate_below", 0.55)),
                   recognizers=recognizers)

    @property
    def available(self) -> bool:
        return self.primary is not None or bool(self.local_fallbacks) or bool(self.recognizers)

    @property
    def engine_names(self) -> List[str]:
        names = [n for n, e in self.recognizers if _engine_available(e) or getattr(e, "is_loading", False)]
        names += ["EasyOCR"] if self.primary is not None else []
        return names + [n for n, _ in self.local_fallbacks] + [n for n, _ in self.cloud_fallbacks]

    # ------------------------------------------------------------------

    def _run_recognizers(self, image: np.ndarray) -> List[OCRResult]:
        out = []
        for name, engine in self.recognizers:
            if _engine_available(engine):
                res = self._run_engine(name, engine, image, cap=1.0)
                if res:
                    out.append(res)
        return out

    @staticmethod
    def _strong(results: List[OCRResult], threshold: float) -> bool:
        return any(r.confidence >= threshold and
                   classify_format(normalize_plate(r.text_raw)) in (FORMAT_INDIAN, FORMAT_BHARAT)
                   for r in results)

    def read(self, plate_crop: np.ndarray, allow_cloud: bool = False) -> List[OCRResult]:
        """Run the cascade on one plate candidate crop."""
        if plate_crop is None or plate_crop.size == 0:
            return []
        h, w = plate_crop.shape[:2]
        if max(h, w) > 480:
            import cv2
            scale = 480.0 / float(max(h, w))
            plate_crop = cv2.resize(plate_crop, (max(1, int(w * scale)), max(1, int(h * scale))),
                                    interpolation=cv2.INTER_LINEAR)
        results: List[OCRResult] = self._run_recognizers(plate_crop)

        if not self._strong(results, self.STRONG_RECOGNISER):
            prepared, method = prepare_plate(plate_crop)
            primary = self._run_primary(prepared)
            easy = getattr(self.primary, "reader", None)
            # Once a recogniser has read a valid registration, EasyOCR is a second opinion
            # and one pass is enough for that. The retries below are for crops nothing has
            # read yet; on a CPU they are most of the cost of a reading.
            second_opinion = self._strong(results, self.SECOND_OPINION)
            if easy is not None and hasattr(easy, "readtext") and not second_opinion:
                if primary is None or primary.confidence < 0.60:
                    raw_primary = self._run_primary(plate_crop)
                    if raw_primary:
                        if primary is None or raw_primary.confidence > primary.confidence:
                            primary = raw_primary
                        elif raw_primary.text_raw != primary.text_raw:
                            results.append(raw_primary)
                if primary is None or primary.confidence < 0.60:
                    # The geometric correction may have hurt or text touches border; retry on padded enhanced crop.
                    from multicam.plate_image import pad_plate
                    alt = self._run_primary(pad_plate(enhance_plate(plate_crop, target_height=96, max_width=640), fraction=0.2))
                    if alt:
                        if primary is None or alt.confidence > primary.confidence:
                            primary = alt
                        elif alt.text_raw != primary.text_raw:
                            results.append(alt)
            if primary and primary not in results:
                results.append(primary)
        else:
            prepared = plate_crop
        self._escalate(prepared, results, allow_cloud)
        return results

    def _escalate(self, prepared: np.ndarray, results: List[OCRResult], allow_cloud: bool) -> None:
        """Ask the fallback engines when what was read so far is weak (appends to `results`)."""
        def best() -> float:
            return max((r.confidence for r in results), default=0.0)

        if best() < self.escalate_below:
            for name, engine in self._working_local_fallbacks():
                res = self._run_engine(name, engine, prepared, cap=1.0)
                if res:
                    results.append(res)

        if allow_cloud and self.cloud_fallbacks and best() < self.escalate_below:
            now = self._clock()
            if now - self._last_cloud_call >= self.cloud_min_interval_s:
                for name, engine in self.cloud_fallbacks:
                    if now < self._cloud_paused_until.get(name, 0.0):
                        continue
                    self._last_cloud_call = now
                    # Several cloud engines report a fixed score, so it is capped: one
                    # cloud answer alone must not make a plate "reliable".
                    res = self._run_engine(name, engine, prepared, cap=self.cloud_confidence_cap)
                    self._note_cloud_result(name, res is not None, now)
                    if res:
                        results.append(res)
                        break

    def read_thorough(self, plate_crop: np.ndarray, allow_cloud: bool = False) -> List[OCRResult]:
        """Slow, careful reading of one plate crop from a vehicle snapshot.

        Every local engine reads several preparations of the crop (as captured,
        enhanced, border trimmed). One preparation can lose a character another
        keeps; the aggregator votes across all of them. Used once per vehicle.
        """
        if plate_crop is None or plate_crop.size == 0:
            return []
        h, w = plate_crop.shape[:2]
        if max(h, w) > 480:
            import cv2
            scale = 480.0 / float(max(h, w))
            plate_crop = cv2.resize(plate_crop, (max(1, int(w * scale)), max(1, int(h * scale))),
                                    interpolation=cv2.INTER_LINEAR)
        results: List[OCRResult] = []
        variants = snapshot_variants(plate_crop)
        for _name, image in variants:
            results.extend(self._run_recognizers(image))
        if self._strong(results, self.STRONG_RECOGNISER):
            return results
        # EasyOCR is slower: run on enhanced plate variant first, and stop if a clear plate is read.
        easy = getattr(self.primary, "reader", None)
        for (_name, image), tuned in ((variants[1], False), (variants[2], False)):
            if easy is not None and hasattr(easy, "readtext"):
                self._count("EasyOCR")
                try:
                    res = self._read_easyocr_raw(easy, image, tuned=tuned)
                except Exception as e:
                    logger.debug(f"EasyOCR error: {e}")
                    res = None
            else:
                res = self._run_primary(image)
            if res:
                results.append(res)
                if res.confidence >= 0.60 or self._strong(results, 0.55):
                    break
        if not results and easy is not None and hasattr(easy, "readtext"):
            try:
                res = self._read_easyocr_raw(easy, variants[1][1], tuned=True)
                if res:
                    results.append(res)
            except Exception:
                pass
        if not self._strong(results, self.STRONG_RECOGNISER):
            self._escalate(variants[1][1], results, allow_cloud)
        return results

    # ------------------------------------------------------------------
    # Engine health
    # ------------------------------------------------------------------

    def _working_local_fallbacks(self) -> List[Tuple[str, Any]]:
        """Local fallback engines that passed a one-off self-test (run on first use)."""
        for name, engine in list(self.local_fallbacks):
            if name in self._self_tested:
                continue
            self._self_tested.add(name)
            if not self._self_test(engine):
                # An engine can import fine and still fail every call (version mismatch).
                # Calling it for each weak plate would only waste time.
                self.local_fallbacks.remove((name, engine))
                self.disabled[name] = "failed its self-test"
                logger.warning(f"OCR engine {name} could not read a clean test plate; it will not be used")
        return list(self.local_fallbacks)

    @staticmethod
    def _self_test(engine: Any) -> bool:
        import cv2
        image = np.full((90, 360, 3), 235, dtype=np.uint8)
        cv2.putText(image, "TS09AB1234", (14, 62), cv2.FONT_HERSHEY_DUPLEX, 1.45, (15, 15, 15), 3, cv2.LINE_AA)
        try:
            text, _confidence = engine.extract_with_confidence(image)
        except Exception:
            return False
        return len(normalize_plate(text)) >= 4

    def _note_cloud_result(self, name: str, answered: bool, now: float) -> None:
        if answered:
            self._cloud_misses[name] = 0
            return
        self._cloud_misses[name] = self._cloud_misses.get(name, 0) + 1
        if self._cloud_misses[name] >= self.CLOUD_MAX_MISSES:
            # Typically a wrong key, exhausted quota or no network: stop spending calls on it for a while.
            self._cloud_misses[name] = 0
            self._cloud_paused_until[name] = now + self.CLOUD_PAUSE_SECONDS
            logger.warning(f"OCR engine {name} gave no answer {self.CLOUD_MAX_MISSES} times in a row; "
                           f"pausing it for {int(self.CLOUD_PAUSE_SECONDS // 60)} minutes")

    # ------------------------------------------------------------------

    def _count(self, name: str) -> None:
        self.stats[name] = self.stats.get(name, 0) + 1

    def _run_primary(self, image: np.ndarray) -> Optional[OCRResult]:
        reader = self.primary
        if reader is None:
            return None
        self._count("EasyOCR")
        try:
            easy = getattr(reader, "reader", None)
            if easy is not None and hasattr(easy, "readtext"):
                res = self._read_easyocr_raw(easy, image, tuned=False)
                if res and (res.confidence >= 0.50 or classify_format(normalize_plate(res.text_raw)) != FORMAT_INVALID):
                    return res
                res_tuned = self._read_easyocr_raw(easy, image, tuned=True)
                return res_tuned if res_tuned and (not res or res_tuned.confidence > res.confidence) else res
            # Reader without raw access (e.g. a test double): use its public API.
            text, conf = reader.extract_with_confidence(image)
            if text:
                return OCRResult(str(text), float(conf), "EasyOCR")
        except Exception as e:
            logger.debug(f"EasyOCR error: {e}")
        return None

    @staticmethod
    def _read_easyocr_raw(easy: Any, image: np.ndarray, tuned: bool = True) -> Optional[OCRResult]:
        # The tuned thresholds find faint text; EasyOCR's defaults keep the plate border
        # out of the text box more often. On plates neither is better every time.
        options = dict(contrast_ths=0.1, adjust_contrast=0.5, text_threshold=0.35, low_text=0.25) if tuned else {}
        detections = easy.readtext(image, detail=1, paragraph=False, allowlist=_ALLOWLIST, **options)
        if not detections:
            detections = easy.readtext(image, detail=1, paragraph=False, **options)
        parts = []
        for box, text, conf in detections:
            cleaned = re.sub(r"[^A-Z0-9]", "", str(text).upper())
            if not cleaned or float(conf) < 0.15 or cleaned == "IND":
                continue
            ys = [p[1] for p in box]
            xs = [p[0] for p in box]
            parts.append((min(ys), max(ys), min(xs), cleaned, float(conf)))
        if not parts:
            return None
        # Reading order: rows top-to-bottom (two-line plates), then left-to-right.
        parts.sort(key=lambda p: p[0])
        rows: List[List[tuple]] = []
        for part in parts:
            if rows and part[0] < rows[-1][0][0] + 0.6 * (rows[-1][0][1] - rows[-1][0][0]):
                rows[-1].append(part)
            else:
                rows.append([part])
        ordered = [p for row in rows for p in sorted(row, key=lambda p: p[2])]
        text = "".join(p[3] for p in ordered)
        total = sum(len(p[3]) for p in ordered)
        confidence = sum(p[4] * len(p[3]) for p in ordered) / total
        return OCRResult(text, confidence, "EasyOCR")

    def _run_engine(self, name: str, engine: Any, image: np.ndarray, cap: float) -> Optional[OCRResult]:
        self._count(name)
        try:
            text, conf = engine.extract_with_confidence(image)
            if text:
                return OCRResult(str(text), min(float(conf), cap), name)
        except Exception as e:
            logger.debug(f"OCR engine {name} failed: {e}")
        return None
