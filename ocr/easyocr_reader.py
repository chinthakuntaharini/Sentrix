"""
OCR Module using EasyOCR for license plate text extraction

Enhanced with:
- Strict alphanumeric character whitelisting
- Multi-pass contrast & binarization preprocessors
- Context-aware character disambiguation (e.g. State code rules & digit vs letter position fixing)
- Multi-hypothesis candidate selection & confidence scoring
"""

import logging
import os
import re
from typing import Optional, List, Tuple, Dict, Any
import cv2
import numpy as np
import easyocr

logger = logging.getLogger(__name__)

# Valid Indian state codes
INDIAN_STATE_CODES = {
    "AN", "AP", "AR", "AS", "BR", "CG", "CH", "DD", "DL", "DN",
    "GA", "GJ", "HP", "HR", "JH", "JK", "KA", "KL", "LA", "LD",
    "MH", "ML", "MN", "MP", "MZ", "NL", "OD", "PB", "PY", "RJ",
    "SK", "TG", "TN", "TR", "TS", "UK", "UP", "WB"
}

# Common state code OCR misrecognitions
STATE_CODE_CORRECTIONS = {
    "C6": "CG", "CO": "CG", "CQ": "CG",
    "D0": "DL", "DI": "DL", "OL": "DL",
    "M8": "MH", "MN": "MH", "M4": "MH",
    "K4": "KA", "K1": "KA",
    "T1": "TS", "T5": "TS", "7S": "TS",
    "IG": "TG", "1G": "TG", "7G": "TG", "T6": "TG", "TC": "TG",
    "H8": "HR", "HA": "HR", "HB": "HR",
    "U9": "UP", "UF": "UP",
    "A9": "AP", "AI": "AP", "A8": "AP",
    "R1": "RJ", "RI": "RJ", "R9": "RJ",
    "G1": "GJ", "GL": "GJ", "6J": "GJ",
    "P8": "PB", "FB": "PB",
    "B1": "BR", "8R": "BR",
    "J9": "JH", "JK": "JH",
    "M9": "MP", "MB": "MP",
    "T0": "TN", "7N": "TN", "TM": "TN",
    "U8": "UK", "0K": "UK",
    "0D": "OD", "O0": "OD",
}

LETTER_TO_DIGIT = {
    'O': '0', 'D': '0', 'Q': '0', 'B': '8', 'I': '1', 'L': '1',
    'Z': '2', 'S': '5', 'G': '6', 'T': '7', 'A': '4', 'J': '3'
}

DIGIT_TO_LETTER = {
    '0': 'O', '8': 'B', '1': 'I', '2': 'Z', '5': 'S', '6': 'G',
    '7': 'T', '4': 'A', '3': 'E'
}


class OCRReader:
    """OCR reader for extracting and validating text from license plates."""

    def __init__(self, languages: List[str] = ['en'], gpu: bool = None):
        """
        Initialize OCR reader.

        Args:
            languages: List of languages to support
            gpu: Use GPU acceleration if available
        """
        self.languages = languages
        self.gpu = gpu if gpu is not None else self._check_gpu_available()

        # External service holders (attached by main_window / app)
        self.google_vision_ocr = None
        self.azure_ocr = None
        self.ocrspace_ocr = None
        self.huggingface_ocr = None
        self.paddle_ocr = None

        try:
            self.reader = easyocr.Reader(
                self.languages,
                gpu=self.gpu,
                verbose=False
            )
            logger.info(f"EasyOCR initialized (languages: {self.languages}, GPU: {self.gpu})")
        except Exception as e:
            logger.warning(f"Error initializing EasyOCR on GPU/default, falling back to CPU: {e}")
            self.gpu = False
            self.reader = easyocr.Reader(self.languages, gpu=False, verbose=False)

        # Standard Indian license plate formats
        self.indian_patterns = [
            re.compile(r'^[A-Z]{2}[0-9]{2}[A-Z]{1,3}[0-9]{4}$'),  # Standard: DL01AB1234
            re.compile(r'^[A-Z]{2}[0-9]{1,2}[A-Z]{1,2}[0-9]{4}$'), # Standard short
            re.compile(r'^[A-Z]{2}[0-9]{1,2}[A-Z]{1,2}[0-9]{1,4}$'), # General format
            re.compile(r'^[A-Z]{2}[0-9]{4}[A-Z]{1,2}$'),          # Commercial
            re.compile(r'^[A-Z]{3}[0-9]{1,4}$'),                  # Vintage format
        ]

        # International patterns
        self.intl_patterns = [
            re.compile(r'^[A-Z0-9]{5,10}$'),
            re.compile(r'^[A-Z0-9]{4,12}$'),
        ]

    def _check_gpu_available(self) -> bool:
        """Check if GPU is available for OCR."""
        try:
            import torch
            return torch.cuda.is_available()
        except ImportError:
            return False

    def extract_text(self, plate_image: np.ndarray) -> Optional[str]:
        """Extract text from license plate image."""
        text, _ = self.extract_with_confidence(plate_image)
        return text

    def extract_with_confidence(self, plate_image: np.ndarray) -> Tuple[Optional[str], float]:
        """
        Extract plate text with fast multi-pass preprocessing and confidence score.

        Returns:
            Tuple of (extracted_text, confidence_score)
        """
        if plate_image is None or plate_image.size == 0:
            return None, 0.0

        try:
            candidates: List[Tuple[str, float, str]] = []

            # Generate lightweight preprocessed variants (Primary: CLAHE, Fallback: Otsu)
            variants = self._generate_preprocessed_variants(plate_image)

            for variant, pass_name in variants:
                try:
                    # Run EasyOCR with strict alphanumeric allowlist and tuned thresholds
                    results = self.reader.readtext(
                        variant,
                        detail=1,
                        paragraph=False,
                        allowlist='ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789',
                        contrast_ths=0.1,
                        adjust_contrast=0.5,
                        text_threshold=0.35,
                        low_text=0.25
                    )

                    if results:
                        texts = []
                        confs = []
                        for _, text_item, conf in results:
                            cleaned_item = re.sub(r'[^A-Z0-9]', '', str(text_item).upper().strip())
                            if cleaned_item and conf >= 0.20:
                                texts.append(cleaned_item)
                                confs.append(float(conf))

                        if texts:
                            raw_combined = ''.join(texts)
                            avg_conf = sum(confs) / len(confs)

                            # Apply contextual license plate character disambiguation
                            cleaned_plate = self._clean_and_disambiguate_plate(raw_combined)

                            if self._validate_plate_text(cleaned_plate):
                                # Pattern score boost
                                score_boost = 0.0
                                if any(p.match(cleaned_plate) for p in self.indian_patterns):
                                    score_boost = 0.15
                                elif 6 <= len(cleaned_plate) <= 10:
                                    score_boost = 0.08

                                final_conf = min(0.99, avg_conf + score_boost)
                                candidates.append((cleaned_plate, final_conf, pass_name))

                                # Early exit if valid plate found on primary pass
                                if final_conf >= 0.45:
                                    return cleaned_plate, final_conf
                except Exception as pass_err:
                    logger.debug(f"OCR pass {pass_name} error: {pass_err}")
                    continue

            if not candidates:
                return None, 0.0

            # Rank candidates by confidence and length suitability
            candidates.sort(key=lambda c: (
                1 if any(p.match(c[0]) for p in self.indian_patterns) else 0,
                c[1],
                -abs(len(c[0]) - 10)
            ), reverse=True)

            best_text, best_conf, best_pass = candidates[0]
            logger.debug(f"EasyOCR success ({best_pass}): {best_text} (conf: {best_conf:.2f})")
            return best_text, best_conf

        except Exception as e:
            logger.warning(f"Error in OCR extraction: {e}")
            return None, 0.0

    def _generate_preprocessed_variants(self, image: np.ndarray) -> List[Tuple[np.ndarray, str]]:
        """Generate fast, high-quality enhanced variants of the candidate plate crop."""
        variants = []
        h, w = image.shape[:2]
        if h == 0 or w == 0:
            return variants

        # Target height of 48-64px for optimal CRAFT detection without CPU blowup
        target_h = 56
        scale = max(1.0, float(target_h) / float(max(1, h)))
        # Cap max dimensions to prevent memory and CPU thrashing
        new_h = min(120, max(36, int(h * scale)))
        new_w = min(360, max(120, int(w * scale)))
        resized = cv2.resize(image, (new_w, new_h), interpolation=cv2.INTER_LINEAR)

        gray = cv2.cvtColor(resized, cv2.COLOR_BGR2GRAY) if len(resized.shape) == 3 else resized.copy()

        # Variant 1: CLAHE Contrast Enhanced (Primary, works for 90%+ cases in <1ms)
        clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(4, 4))
        enhanced_clahe = clahe.apply(gray)
        variants.append((enhanced_clahe, "clahe"))

        # Variant 2: Adaptive Otsu Binarization (Fallback only)
        _, otsu = cv2.threshold(enhanced_clahe, 0, 255, cv2.THRESH_BINARY | cv2.THRESH_OTSU)
        variants.append((otsu, "otsu_binary"))

        return variants

    def format_indian_plate_spaced(self, text: str) -> str:
        """Format standard Indian license plate with spaces (e.g. KA 02 MN 1826)."""
        if not text:
            return ""
        cleaned = re.sub(r'[^A-Z0-9]', '', text.upper())
        if cleaned.startswith('IND') and len(cleaned) > 5:
            cleaned = cleaned[3:]
        elif (cleaned.startswith('I') or cleaned.startswith('1')) and len(cleaned) in (10, 11) and any(cleaned[1:3].startswith(sc) for sc in INDIAN_STATE_CODES):
            cleaned = cleaned[1:]

        # Match 2 letters + 2 digits + 1-2 letters + 4 digits: KA 02 MN 1826
        m1 = re.match(r'^([A-Z]{2})([0-9]{2})([A-Z]{1,3})([0-9]{4})$', cleaned)
        if m1:
            s, d, ser, num = m1.groups()
            return f"{s} {d} {ser} {num}"

        # Match 2 letters + 2 digits + 4 digits: DL 01 1234
        m2 = re.match(r'^([A-Z]{2})([0-9]{2})([0-9]{4})$', cleaned)
        if m2:
            s, d, num = m2.groups()
            return f"{s} {d} {num}"

        if len(cleaned) == 10 and any(cleaned.startswith(sc) for sc in INDIAN_STATE_CODES):
            return f"{cleaned[:2]} {cleaned[2:4]} {cleaned[4:6]} {cleaned[6:]}"
        elif len(cleaned) == 9 and any(cleaned.startswith(sc) for sc in INDIAN_STATE_CODES):
            return f"{cleaned[:2]} {cleaned[2:4]} {cleaned[4:5]} {cleaned[5:]}"

        return cleaned

    def _clean_and_disambiguate_plate(self, text: str) -> str:
        """Clean raw text and apply context-aware license plate character disambiguation."""
        if not text:
            return ""

        # Remove everything except A-Z and 0-9
        raw = re.sub(r'[^A-Z0-9]', '', text.upper())
        
        # Strip blue IND country identifier badge if captured
        if raw.startswith('IND') and len(raw) > 5:
            raw = raw[3:]
        elif (raw.startswith('I') or raw.startswith('1')) and len(raw) in (10, 11) and any(raw[1:3].startswith(sc) for sc in INDIAN_STATE_CODES):
            raw = raw[1:]

        # Search for embedded state code (e.g. ECGO4HU9220J -> CGO4HU9220)
        for sc in INDIAN_STATE_CODES:
            idx = raw.find(sc)
            if idx != -1:
                candidate_slice = raw[idx:min(len(raw), idx + 10)]
                if len(candidate_slice) >= 8:
                    raw = candidate_slice
                    break

        if len(raw) < 4:
            return raw

        chars = list(raw)
        n = len(chars)

        # 1. State Code Fix (first 2 characters)
        prefix_2 = raw[:2]
        if prefix_2 in STATE_CODE_CORRECTIONS:
            corrected = STATE_CODE_CORRECTIONS[prefix_2]
            chars[0] = corrected[0]
            chars[1] = corrected[1]
        else:
            # Force first 2 characters to be letters
            if chars[0] in DIGIT_TO_LETTER:
                chars[0] = DIGIT_TO_LETTER[chars[0]]
            if chars[1] in DIGIT_TO_LETTER:
                chars[1] = DIGIT_TO_LETTER[chars[1]]

        # 2. Standard Indian 10-char plate format: [AA][00][AA][0000]
        if 9 <= n <= 11:
            # Characters 2..3 should be digits (District code)
            for i in range(2, min(4, n)):
                if chars[i] in LETTER_TO_DIGIT:
                    chars[i] = LETTER_TO_DIGIT[chars[i]]

            # Characters n-4 .. n-1 (last 4 characters) should be digits
            for i in range(max(4, n - 4), n):
                if chars[i] in LETTER_TO_DIGIT:
                    chars[i] = LETTER_TO_DIGIT[chars[i]]

            # Middle characters (between district and last 4) should be letters
            for i in range(4, max(4, n - 4)):
                if chars[i] in DIGIT_TO_LETTER:
                    chars[i] = DIGIT_TO_LETTER[chars[i]]

        elif 6 <= n <= 8:
            for i in range(max(2, n - 4), n):
                if chars[i] in LETTER_TO_DIGIT:
                    chars[i] = LETTER_TO_DIGIT[chars[i]]

        cleaned = ''.join(chars)

        # Remove trailing single noisy character if plate is 11 chars ending with extra digit
        if len(cleaned) == 11 and any(cleaned.startswith(code) for code in INDIAN_STATE_CODES):
            if cleaned[-5:].isdigit():
                cleaned = cleaned[:-1]

        # Format with spaces (e.g. KA 02 MN 1826)
        formatted = self.format_indian_plate_spaced(cleaned)
        return formatted

    def _validate_plate_text(self, text: str) -> bool:
        """Validate if extracted text conforms to a plausible license plate."""
        if not text:
            return False

        clean_raw = re.sub(r'[^A-Z0-9]', '', text.upper())
        if len(clean_raw) < 4 or len(clean_raw) > 12:
            return False

        has_number = any(c.isdigit() for c in clean_raw)
        has_letter = any(c.isalpha() for c in clean_raw)

        # Must have both letters and digits for valid plates
        if not (has_number and has_letter):
            return False

        # Match against standard patterns
        for pattern in self.indian_patterns + self.intl_patterns:
            if pattern.match(clean_raw):
                return True

        return len(clean_raw) >= 5

    def get_ocr_info(self) -> dict:
        """Get OCR configuration information."""
        return {
            'engine': 'EasyOCR',
            'languages': self.languages,
            'gpu_enabled': self.gpu,
            'supported_patterns': len(self.indian_patterns + self.intl_patterns),
            'multi_pass': True,
        }


class TesseractBackup:
    """Backup OCR using Tesseract if available."""

    def __init__(self):
        try:
            import pytesseract
            self.tesseract = pytesseract
            self.available = True
        except ImportError:
            self.available = False

    def extract_text(self, image: np.ndarray) -> Optional[str]:
        """Extract text using Tesseract."""
        if not self.available or image is None:
            return None
        try:
            config = '--psm 8 -c tessedit_char_whitelist=ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789'
            text = self.tesseract.image_to_string(image, config=config)
            cleaned = re.sub(r'[^A-Z0-9]', '', text.upper())
            return cleaned if len(cleaned) >= 4 else None
        except Exception:
            return None
