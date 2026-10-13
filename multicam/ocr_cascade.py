"""
Confidence-aware OCR cascade.

Uses the OCR engines Sentrix already integrates (they are attached to the
`OCRReader` instance by the desktop app) but decides *when* each one runs:

1. The local EasyOCR reader runs on a rectified, enhanced plate crop. Its raw
   text is kept as read; format decisions are left to `PlateAggregator`.
2. Other local engines (PaddleOCR) are consulted only if the result is weak.
3. Configured cloud engines are consulted only for weak results, only when the
   caller allows it (once per vehicle on its sharpest crop) and rate-limited.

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

from multicam.plate_image import prepare_plate, enhance_plate
from multicam.plate_text import normalize_plate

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

    def __init__(self, primary: Any = None,
                 local_fallbacks: Optional[List[Tuple[str, Any]]] = None,
                 cloud_fallbacks: Optional[List[Tuple[str, Any]]] = None,
                 escalate_below: float = 0.55, cloud_min_interval_s: float = 2.0,
                 cloud_confidence_cap: float = 0.80,
                 clock: Callable[[], float] = time.time):
        self.primary = primary
        self.local_fallbacks = list(local_fallbacks or [])
        self.cloud_fallbacks = list(cloud_fallbacks or [])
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
        local, cloud = [], []
        if ocr_reader is not None:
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
                   escalate_below=float(settings.get("ocr_escalate_below", 0.55)))

    @property
    def available(self) -> bool:
        return self.primary is not None or bool(self.local_fallbacks)

    @property
    def engine_names(self) -> List[str]:
        names = ["EasyOCR"] if self.primary is not None else []
        return names + [n for n, _ in self.local_fallbacks] + [n for n, _ in self.cloud_fallbacks]

    # ------------------------------------------------------------------

    def read(self, plate_crop: np.ndarray, allow_cloud: bool = False) -> List[OCRResult]:
        """Run the cascade on one plate candidate crop."""
        if plate_crop is None or plate_crop.size == 0:
            return []
        results: List[OCRResult] = []
        prepared, method = prepare_plate(plate_crop)

        primary = self._run_primary(prepared)
        if primary is None and method != "none":
            # The geometric correction may have hurt; retry on the plain enhanced crop.
            primary = self._run_primary(enhance_plate(plate_crop))
        if primary:
            results.append(primary)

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
                return self._read_easyocr_raw(easy, image)
            # Reader without raw access (e.g. a test double): use its public API.
            text, conf = reader.extract_with_confidence(image)
            if text:
                return OCRResult(str(text), float(conf), "EasyOCR")
        except Exception as e:
            logger.debug(f"EasyOCR error: {e}")
        return None

    @staticmethod
    def _read_easyocr_raw(easy: Any, image: np.ndarray) -> Optional[OCRResult]:
        detections = easy.readtext(image, detail=1, paragraph=False, allowlist=_ALLOWLIST,
                                   contrast_ths=0.1, adjust_contrast=0.5,
                                   text_threshold=0.35, low_text=0.25)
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
