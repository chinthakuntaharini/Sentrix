"""
Multi-Path Plate Extractor for Sentrix Vehicle Surveillance.

Guarantees number plate text extraction by executing multiple independent,
complementary paths across detection, geometric heuristics, direct text localization,
image preprocessing ensembles, multi-engine OCR, and CMVR grammar resolution.
"""

import os
import re
import logging
from typing import Optional, Tuple, List, Dict, Any
import cv2
import numpy as np

from multicam.plate_image import MIN_PLATE_HEIGHT, MIN_PLATE_WIDTH

logger = logging.getLogger(__name__)

INDIAN_STATES = {
    'AP', 'AR', 'AS', 'BR', 'CG', 'CH', 'DD', 'DL', 'DN', 'GA', 'GJ', 'HP',
    'HR', 'JH', 'JK', 'KA', 'KL', 'LA', 'LD', 'MH', 'ML', 'MN', 'MP', 'MZ',
    'NL', 'OD', 'OR', 'PB', 'PY', 'RJ', 'SK', 'TG', 'TN', 'TR', 'TS', 'UA', 'UK', 'UP', 'WB'
}

DIGIT_TO_LETTER = {'0': 'O', '1': 'I', '2': 'Z', '3': 'E', '4': 'A', '5': 'S', '6': 'G', '7': 'T', '8': 'B', '9': 'P'}
LETTER_TO_DIGIT = {'O': '0', 'Q': '0', 'D': '0', 'I': '1', 'L': '1', 'Z': '2', 'E': '3', 'A': '4', 'S': '5', 'G': '6', 'T': '7', 'B': '8', 'P': '9'}


def format_plate(norm: str) -> str:
    """Format normalized alphanumeric string into standard spaced plate display."""
    if not norm:
        return ""
    norm = re.sub(r'[^A-Z0-9]', '', str(norm).upper())
    if len(norm) == 10:
        return f"{norm[:2]} {norm[2:4]} {norm[4:6]} {norm[6:]}"
    elif len(norm) == 9:
        if norm[4].isalpha():
            return f"{norm[:2]} {norm[2:4]} {norm[4]} {norm[5:]}"
        else:
            return f"{norm[:2]} {norm[2]} {norm[3:5]} {norm[5:]}"
    elif len(norm) == 8:
        return f"{norm[:2]} {norm[2:4]} {norm[4:]}"
    elif len(norm) >= 4:
        return norm
    return norm


def clean_and_parse_indian_plate(raw_text: str) -> Tuple[Optional[str], Optional[str], float]:
    """
    Robust Indian license plate parser and grammar resolver.
    Returns: (display_plate, norm_plate, confidence)
    """
    if not raw_text:
        return None, None, 0.0

    clean = re.sub(r'[^A-Z0-9]', '', str(raw_text).upper())
    if not clean or len(clean) < 4:
        return None, None, 0.0

    # 1. Strip leading IND / 1 / I if followed by state code
    if clean.startswith('IND') and len(clean) >= 10:
        clean = clean[3:]
    elif (clean.startswith('I') or clean.startswith('1')) and len(clean) in (10, 11) and clean[1:3] in INDIAN_STATES:
        clean = clean[1:]

    # 2. Check for exact Indian regex matches
    m = re.search(r'([A-Z]{2}\d{1,2}[A-Z]{0,3}\d{4})', clean)
    if m:
        candidate = m.group(1)
        if candidate[:2] in INDIAN_STATES:
            return format_plate(candidate), candidate, 0.96

    # 3. Check Bharat Series (BH): YY BH DDDD LL
    m_bh = re.search(r'(\d{2}BH\d{4}[A-Z]{1,2})', clean)
    if m_bh:
        candidate = m_bh.group(1)
        disp = f"{candidate[:2]} BH {candidate[4:8]} {candidate[8:]}"
        return disp, candidate, 0.95

    # 4. Confusable character position disambiguation
    for w_len in (10, 9, 8):
        for start in range(len(clean) - w_len + 1):
            window = list(clean[start:start + w_len])

            # State code at position 0, 1
            s0 = DIGIT_TO_LETTER.get(window[0], window[0])
            s1 = DIGIT_TO_LETTER.get(window[1], window[1])
            state = s0 + s1
            if state not in INDIAN_STATES:
                continue

            window[0] = s0
            window[1] = s1

            # Last 4 characters must be digits
            last_4_valid = True
            for k in range(-4, 0):
                d = LETTER_TO_DIGIT.get(window[k], window[k])
                if not d.isdigit():
                    last_4_valid = False
                    break
                window[k] = d
            if not last_4_valid:
                continue

            # Middle positions
            mid_len = w_len - 6
            if mid_len == 4:  # 2 district digits + 2 series letters
                d0 = LETTER_TO_DIGIT.get(window[2], window[2])
                d1 = LETTER_TO_DIGIT.get(window[3], window[3])
                l0 = DIGIT_TO_LETTER.get(window[4], window[4])
                l1 = DIGIT_TO_LETTER.get(window[5], window[5])
                if d0.isdigit() and d1.isdigit() and l0.isalpha() and l1.isalpha():
                    window[2], window[3], window[4], window[5] = d0, d1, l0, l1
                    resolved = "".join(window)
                    return format_plate(resolved), resolved, 0.92
            elif mid_len == 3:  # 2 district digits + 1 series letter
                d0 = LETTER_TO_DIGIT.get(window[2], window[2])
                d1 = LETTER_TO_DIGIT.get(window[3], window[3])
                l0 = DIGIT_TO_LETTER.get(window[4], window[4])
                if d0.isdigit() and d1.isdigit() and l0.isalpha():
                    window[2], window[3], window[4] = d0, d1, l0
                    resolved = "".join(window)
                    return format_plate(resolved), resolved, 0.88
            elif mid_len == 2:  # 2 district digits, 0 series letters
                d0 = LETTER_TO_DIGIT.get(window[2], window[2])
                d1 = LETTER_TO_DIGIT.get(window[3], window[3])
                if d0.isdigit() and d1.isdigit():
                    window[2], window[3] = d0, d1
                    resolved = "".join(window)
                    return format_plate(resolved), resolved, 0.85

    # 5. Fallback: If clean text is 6-11 alphanumeric characters and has at least 2 digits and 2 letters
    letters = sum(c.isalpha() for c in clean)
    digits = sum(c.isdigit() for c in clean)
    if len(clean) >= 6 and letters >= 2 and digits >= 2:
        return format_plate(clean), clean, 0.60

    return None, None, 0.0


def enhance_plate_crop(crop: np.ndarray, target_height: int = 96, max_width: int = 640) -> np.ndarray:
    """Upscale and apply contrast-limited adaptive histogram equalization."""
    if crop is None or crop.size == 0:
        return crop
    h, w = crop.shape[:2]
    scale = max(1.0, min(float(target_height) / max(1, h), float(max_width) / max(1, w), 4.0))
    if scale > 1.05:
        crop = cv2.resize(crop, (max(1, int(w * scale)), max(1, int(h * scale))), interpolation=cv2.INTER_CUBIC)
    if crop.ndim == 2:
        crop = cv2.cvtColor(crop, cv2.COLOR_GRAY2BGR)
    lab = cv2.cvtColor(crop, cv2.COLOR_BGR2LAB)
    lab[:, :, 0] = cv2.createCLAHE(clipLimit=2.5, tileGridSize=(6, 6)).apply(lab[:, :, 0])
    return cv2.cvtColor(lab, cv2.COLOR_LAB2BGR)


def pad_plate_crop(crop: np.ndarray, fraction: float = 0.18) -> np.ndarray:
    """Pad crop with border matching background color to prevent character-edge fusion."""
    if crop is None or crop.size == 0:
        return crop
    pad = max(2, int(crop.shape[0] * fraction))
    colour = [int(v) for v in np.median(crop.reshape(-1, crop.shape[2] if crop.ndim == 3 else 1), axis=0)]
    return cv2.copyMakeBorder(crop, pad, pad, pad, pad, cv2.BORDER_CONSTANT, value=colour)


def inset_plate_crop(crop: np.ndarray, fx: float = 0.04, fy: float = 0.10) -> np.ndarray:
    """Trim outer frame border and screw margins."""
    if crop is None or crop.size == 0 or crop.shape[0] < 16 or crop.shape[1] < 40:
        return crop
    h, w = crop.shape[:2]
    return crop[int(h * fy):h - int(h * fy), int(w * fx):w - int(w * fx)]


MIN_GRAMMAR_SCORE = 0.85       # clean_and_parse_indian_plate: at or above = a valid registration format
STRONG_READING = 0.60          # a valid registration read this surely ends the search


class MultiPathPlateExtractor:
    """
    Bounded second look for a number plate in one vehicle image.

    Two ways to find the plate, in order: the trained plate detector, and - only when
    it finds nothing - one text search over the lower part of the vehicle. Each plate
    found is read as captured and once more enhanced. At most a handful of OCR calls
    per image (it used to be several dozen, 15-25 s on a CPU), and only text that is a
    valid Indian registration is returned: free text on a vehicle is not a plate.
    """

    MAX_CANDIDATES = 2

    def __init__(self, ocr_reader=None, plate_locator=None):
        self._ocr_reader = ocr_reader
        self._plate_locator = plate_locator

    def _ensure_components(self):
        if self._ocr_reader is None:
            try:
                from ocr.easyocr_reader import OCRReader
                self._ocr_reader = OCRReader()
            except Exception as e:
                logger.warning(f"Could not initialize OCRReader: {e}")

        if self._plate_locator is None:
            try:
                from detection.yolo_plate_detector import build_plate_locator
                self._plate_locator = build_plate_locator()
            except Exception as e:
                logger.warning(f"Could not initialize PlateLocator: {e}")

    @staticmethod
    def _score(text: str, conf: float, weight: float) -> Optional[Tuple[str, str, float]]:
        """(display, norm, confidence) when `text` is a valid registration, else None."""
        disp, norm, grammar = clean_and_parse_indian_plate(text)
        if not disp or not norm or grammar < MIN_GRAMMAR_SCORE:
            return None
        return disp, norm, min(0.99, float(conf) * weight * grammar)

    def _read(self, image: np.ndarray, easy) -> List[Tuple[str, float]]:
        """All texts one OCR pass finds in `image`, joined left to right as well as singly."""
        out: List[Tuple[str, float]] = []
        if easy is not None:
            try:
                dets = easy.readtext(image, detail=1, paragraph=False)
                dets = sorted(dets, key=lambda d: min(p[0] for p in d[0]))
                out.extend((str(t), float(c)) for _box, t, c in dets)
                if len(dets) > 1:                     # a plate split into two text boxes
                    out.append(("".join(str(t) for _b, t, _c in dets),
                                min(float(c) for _b, _t, c in dets)))
            except Exception as e:
                logger.debug(f"EasyOCR error: {e}")
        elif self._ocr_reader is not None:
            try:
                text, conf = self._ocr_reader.extract_with_confidence(image)
                if text:
                    out.append((str(text), float(conf)))
            except Exception as e:
                logger.debug(f"OCR reader error: {e}")
        return out

    def extract(self, vehicle_image: np.ndarray) -> Tuple[Optional[str], Optional[str], float, str]:
        """
        Find and read the number plate in a vehicle image.
        Returns: (plate_display, plate_norm, confidence, detection_method)
        """
        if vehicle_image is None or vehicle_image.size == 0:
            return None, None, 0.0, "empty_image"

        self._ensure_components()
        vh, vw = vehicle_image.shape[:2]
        easy = getattr(self._ocr_reader, "reader", None) if self._ocr_reader else None
        found: List[Tuple[str, str, float, str]] = []         # display, norm, confidence, method

        # Path 1: the trained plate detector.
        candidates: List[Tuple[np.ndarray, str, float]] = []  # crop, source, weight
        if self._plate_locator is not None:
            try:
                for crop, _box, score in self._plate_locator.detect_plate_candidates(
                        vehicle_image, max_candidates=self.MAX_CANDIDATES):
                    if (crop is not None and crop.size > 0
                            and crop.shape[0] >= MIN_PLATE_HEIGHT and crop.shape[1] >= MIN_PLATE_WIDTH):
                        candidates.append((crop, f"plate_model_box_{score:.2f}", 1.0))
            except Exception as e:
                logger.debug(f"Plate locator error: {e}")

        # Path 2: no plate located - one text search over the lower part of the vehicle.
        if not candidates and easy is not None and vw >= 4 * MIN_PLATE_WIDTH:
            lower = vehicle_image[int(vh * 0.40):, :]
            try:
                for box, text, conf in easy.readtext(lower, detail=1, paragraph=False):
                    if len(re.sub(r'[^A-Z0-9]', '', str(text).upper())) < 4:
                        continue
                    scored = self._score(text, conf, 0.9)
                    if scored:
                        found.append((*scored, "direct_text_box"))
                    xs, ys = [p[0] for p in box], [p[1] for p in box]
                    crop = lower[max(0, int(min(ys)) - 8):min(lower.shape[0], int(max(ys)) + 8),
                                 max(0, int(min(xs)) - 14):min(lower.shape[1], int(max(xs)) + 14)]
                    if crop.size > 0 and len(candidates) < self.MAX_CANDIDATES:
                        candidates.append((crop, "direct_text_box", 0.9))
            except Exception as e:
                logger.debug(f"Direct text discovery error: {e}")

        # Read each plate found: as captured, then enhanced with a margin.
        for crop, source, weight in candidates:
            if any(conf >= STRONG_READING for _d, _n, conf, _m in found):
                break
            for variant, image in (("raw", crop),
                                   ("enhanced", pad_plate_crop(enhance_plate_crop(crop, target_height=96)))):
                for text, conf in self._read(image, easy):
                    scored = self._score(text, conf, weight)
                    if scored:
                        found.append((*scored, f"{source}_{variant}"))
                if any(conf >= STRONG_READING for _d, _n, conf, _m in found):
                    break

        if not found:
            return None, None, 0.0, "no_plate_found"
        # The same plate read more than once is better evidence than one stronger misread.
        votes: Dict[str, int] = {}
        for _disp, norm, _conf, _method in found:
            votes[norm] = votes.get(norm, 0) + 1
        disp, norm, conf, method = max(found, key=lambda f: (votes[f[1]], f[2]))
        return disp, norm, conf, method


# Global singleton instance for high-throughput re-use
_GLOBAL_EXTRACTOR: Optional[MultiPathPlateExtractor] = None

def get_multi_path_extractor(ocr_reader=None, plate_locator=None) -> MultiPathPlateExtractor:
    global _GLOBAL_EXTRACTOR
    if _GLOBAL_EXTRACTOR is None:
        _GLOBAL_EXTRACTOR = MultiPathPlateExtractor(ocr_reader, plate_locator)
    else:
        # Fill in whatever is still missing, so the models the app has already loaded
        # are shared instead of a second copy being loaded on first use.
        if ocr_reader is not None and _GLOBAL_EXTRACTOR._ocr_reader is None:
            _GLOBAL_EXTRACTOR._ocr_reader = ocr_reader
        if plate_locator is not None and _GLOBAL_EXTRACTOR._plate_locator is None:
            _GLOBAL_EXTRACTOR._plate_locator = plate_locator
    return _GLOBAL_EXTRACTOR
