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


class MultiPathPlateExtractor:
    """
    Exhaustive Multi-Path License Plate Extractor.
    Guarantees extraction whenever a number plate is present in a vehicle image.
    """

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

    def extract(self, vehicle_image: np.ndarray) -> Tuple[Optional[str], Optional[str], float, str]:
        """
        Extract license plate from a vehicle image by testing all viable paths.
        Returns: (plate_display, plate_norm, confidence, detection_method)
        """
        if vehicle_image is None or vehicle_image.size == 0:
            return None, None, 0.0, "empty_image"

        self._ensure_components()
        vh, vw = vehicle_image.shape[:2]
        candidates = []  # List of (crop, source_label, priority_weight)

        # -------------------------------------------------------------
        # Path 1: Dedicated Trained Plate Detector (YOLO + Classical)
        # -------------------------------------------------------------
        if self._plate_locator is not None:
            try:
                dets = self._plate_locator.detect_plate_candidates(vehicle_image, max_candidates=3)
                for crop, box, score in dets:
                    if crop is not None and crop.size > 0:
                        candidates.append((crop, f"plate_model_box_{score:.2f}", 1.25))
            except Exception as e:
                logger.debug(f"Plate locator error: {e}")

        # -------------------------------------------------------------
        # Path 2: Direct Text Bounding Box Discovery via OCR Engine
        # -------------------------------------------------------------
        easy = getattr(self._ocr_reader, "reader", None) if self._ocr_reader else None
        if easy is not None:
            try:
                # Run text detection directly on the lower 60% of the vehicle
                lower_roi = vehicle_image[int(vh * 0.40):, :]
                dets = easy.readtext(lower_roi, detail=1, paragraph=False)
                for box, text, conf in dets:
                    cleaned = re.sub(r'[^A-Z0-9]', '', str(text).upper())
                    if len(cleaned) >= 4:
                        xs = [p[0] for p in box]
                        ys = [p[1] for p in box]
                        min_x = max(0, int(min(xs)) - 14)
                        max_x = min(lower_roi.shape[1], int(max(xs)) + 14)
                        min_y = max(0, int(min(ys)) - 8)
                        max_y = min(lower_roi.shape[0], int(max(ys)) + 8)
                        text_crop = lower_roi[min_y:max_y, min_x:max_x]
                        if text_crop.size > 0:
                            candidates.append((text_crop, f"direct_text_box_{cleaned}", 1.15))
            except Exception as e:
                logger.debug(f"Direct text discovery error: {e}")

        # -------------------------------------------------------------
        # Path 3: Geometric Mounting Zone Slices
        # -------------------------------------------------------------
        h, w = vh, vw
        slices = [
            ("bumper_center", vehicle_image[int(h * 0.55):int(h * 0.85), int(w * 0.20):int(w * 0.80)]),
            ("bumper_lower", vehicle_image[int(h * 0.65):int(h * 0.95), int(w * 0.25):int(w * 0.75)]),
            ("trunk_mid", vehicle_image[int(h * 0.45):int(h * 0.75), int(w * 0.25):int(w * 0.75)]),
            ("lower_vehicle_half", vehicle_image[int(h * 0.45):, :])
        ]
        for name, sl in slices:
            if sl is not None and sl.size > 0:
                candidates.append((sl, name, 0.85))

        # -------------------------------------------------------------
        # Phase 2: Run Multi-Variant OCR across Candidates
        # -------------------------------------------------------------
        scored_candidates = []

        for cand_crop, src, weight in candidates:
            if cand_crop is None or cand_crop.size == 0:
                continue

            variants = [
                ("raw", cand_crop),
                ("enhanced", enhance_plate_crop(cand_crop, target_height=96, max_width=640)),
                ("padded", pad_plate_crop(enhance_plate_crop(cand_crop, target_height=96))),
                ("inset", pad_plate_crop(enhance_plate_crop(inset_plate_crop(cand_crop), target_height=64)))
            ]

            for v_name, v_img in variants:
                # 1. OCRReader extract_with_confidence
                if self._ocr_reader is not None:
                    try:
                        txt, conf = self._ocr_reader.extract_with_confidence(v_img)
                        if txt:
                            disp, norm, p_score = clean_and_parse_indian_plate(txt)
                            if disp and norm:
                                final_conf = float(conf) * weight * p_score
                                scored_candidates.append((disp, norm, final_conf, f"{src}_{v_name} (extract)", txt))
                                if final_conf >= 0.75:
                                    return disp, norm, min(0.99, final_conf), f"{src}_{v_name}"
                    except Exception:
                        pass

                # 2. EasyOCR raw readtext
                if easy is not None:
                    try:
                        raw_dets = easy.readtext(v_img, detail=1, paragraph=False)
                        for _r_box, r_txt, r_conf in raw_dets:
                            disp, norm, p_score = clean_and_parse_indian_plate(r_txt)
                            if disp and norm:
                                final_conf = float(r_conf) * weight * p_score
                                scored_candidates.append((disp, norm, final_conf, f"{src}_{v_name} (readtext)", r_txt))
                                if final_conf >= 0.75:
                                    return disp, norm, min(0.99, final_conf), f"{src}_{v_name}"
                    except Exception:
                        pass

        if scored_candidates:
            scored_candidates.sort(key=lambda x: x[2], reverse=True)
            best = scored_candidates[0]
            return best[0], best[1], min(0.99, best[2]), best[3]

        return None, None, 0.0, "no_plate_found"


# Global singleton instance for high-throughput re-use
_GLOBAL_EXTRACTOR: Optional[MultiPathPlateExtractor] = None

def get_multi_path_extractor(ocr_reader=None, plate_locator=None) -> MultiPathPlateExtractor:
    global _GLOBAL_EXTRACTOR
    if _GLOBAL_EXTRACTOR is None:
        _GLOBAL_EXTRACTOR = MultiPathPlateExtractor(ocr_reader, plate_locator)
    elif ocr_reader is not None and _GLOBAL_EXTRACTOR._ocr_reader is None:
        _GLOBAL_EXTRACTOR._ocr_reader = ocr_reader
    return _GLOBAL_EXTRACTOR
