"""
OCR.Space API for License Plate Recognition

Free tier: 25,000 calls/month with just email signup!
No credit card required, excellent for license plates.

Setup (2 minutes):
1. Go to https://ocr.space/ocrapi
2. Sign up with email
3. Get your free API key
4. Add to Sentrix settings
"""

import logging
import os
import re
from typing import Optional, Tuple

import cv2
import numpy as np

logger = logging.getLogger(__name__)

# Indian plate patterns
_PLATE_PATTERNS = [
    re.compile(r'^[A-Z]{2}[0-9]{1,2}[A-Z]{1,3}[0-9]{1,4}$'),   # MH12AB1234
    re.compile(r'^[A-Z]{2}[0-9]{2}[A-Z]{2}[0-9]{4}$'),          # KA01AB1234
    re.compile(r'^[A-Z0-9]{4,12}$'),                              # generic fallback
]


def _best_plate_candidate(texts: list[str]) -> Optional[str]:
    """Pick the text fragment that most looks like a plate."""
    # Prefer exact pattern matches first
    for t in texts:
        clean = re.sub(r'[^A-Z0-9]', '', t.upper())
        if len(clean) >= 4 and any(p.match(clean) for p in _PLATE_PATTERNS):
            return clean
    # Fallback: concatenate all tokens and return if long enough
    combined = re.sub(r'[^A-Z0-9]', '', ''.join(texts).upper())
    return combined if len(combined) >= 4 else None


class OCRSpaceOCR:
    """
    OCR.Space API for license plate recognition.
    
    Free tier: 25,000 calls/month (just email signup)
    Excellent accuracy for license plates.
    """

    def __init__(self, api_key: str = None):
        self._api_key = None
        self._available = False

        # Get API key
        self._api_key = (
            api_key 
            or os.environ.get("OCRSPACE_API_KEY", "")
        )

        if self._api_key and len(self._api_key) >= 10:
            self._available = True
            logger.info("OCR.Space OCR ready")
        else:
            logger.warning(
                "OCR.Space API key not found. "
                "Sign up at https://ocr.space/ocrapi for 25,000 free calls/month. "
                "Set OCRSPACE_API_KEY environment variable or add to Sentrix settings."
            )

    @property
    def is_available(self) -> bool:
        return self._available

    def extract_with_confidence(
        self, image: np.ndarray
    ) -> Tuple[Optional[str], float]:
        """
        Run OCR using OCR.Space API.
        
        Returns:
            (plate_text, confidence) - confidence is 0.94 for OCR.Space
        """
        if not self._available or image is None or image.size == 0:
            return None, 0.0

        try:
            import requests

            # Preprocess: upscale small crops
            h, w = image.shape[:2]
            if h < 60 or w < 120:
                scale = max(60 / h, 120 / w)
                image = cv2.resize(
                    image,
                    (int(w * scale), int(h * scale)),
                    interpolation=cv2.INTER_CUBIC,
                )

            # Convert to bytes
            ok, buf = cv2.imencode(".png", image)
            if not ok:
                return None, 0.0

            # OCR.Space API call
            url = "https://api.ocr.space/parse/image"
            
            files = {
                'file': ('plate.png', buf.tobytes(), 'image/png')
            }
            
            data = {
                'apikey': self._api_key,
                'language': 'eng',
                'isOverlayRequired': 'false',
                'OCREngine': '2',  # Use Engine 2 for better accuracy
                'isTable': 'false',
                'scale': 'true'
            }

            response = requests.post(url, files=files, data=data, timeout=15)
            response.raise_for_status()

            result = response.json()
            
            if result.get('IsErroredOnProcessing', True):
                error_msg = result.get('ErrorMessage', ['Unknown error'])
                logger.warning(f"OCR.Space error: {error_msg}")
                return None, 0.0

            # Extract text from response
            parsed_results = result.get('ParsedResults', [])
            if not parsed_results:
                return None, 0.0

            all_text = []
            for pr in parsed_results:
                parsed_text = pr.get('ParsedText', '')
                if parsed_text:
                    # Split into words
                    words = re.split(r'[\s\n\r\t]+', parsed_text.strip())
                    all_text.extend(words)

            if all_text:
                plate = _best_plate_candidate(all_text)
                if plate:
                    logger.debug(f"OCR.Space plate: {plate}")
                    return plate, 0.94
            
            return None, 0.0

        except Exception as e:
            logger.warning(f"OCR.Space API call failed: {e}")
            return None, 0.0

    def extract_text_raw(self, image: np.ndarray) -> str:
        """Return full raw text from OCR.Space API."""
        if not self._available or image is None:
            return ""
        try:
            import requests
            
            ok, buf = cv2.imencode(".png", image)
            if not ok:
                return ""
            
            files = {'file': ('plate.png', buf.tobytes(), 'image/png')}
            data = {
                'apikey': self._api_key,
                'language': 'eng',
                'OCREngine': '2'
            }
            
            response = requests.post(
                "https://api.ocr.space/parse/image", 
                files=files, data=data, timeout=15
            )
            result = response.json()
            
            if not result.get('IsErroredOnProcessing', True):
                parsed_results = result.get('ParsedResults', [])
                if parsed_results:
                    return parsed_results[0].get('ParsedText', '')
            
            return ""
            
        except Exception as e:
            logger.warning(f"OCR.Space raw text failed: {e}")
            return ""