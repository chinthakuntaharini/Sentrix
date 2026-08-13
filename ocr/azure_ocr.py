"""
Microsoft Azure Computer Vision OCR for Licence Plate Recognition

Azure OCR is often superior to Google Vision for license plates.
Free tier: 5,000 calls/month.

Setup:
1. Go to https://portal.azure.com
2. Create "Computer Vision" resource
3. Get API key and endpoint URL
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


def _looks_like_plate(text: str) -> bool:
    t = re.sub(r'\s+', '', text).upper()
    return any(p.match(t) for p in _PLATE_PATTERNS)


def _best_plate_candidate(texts: list[str]) -> Optional[str]:
    """Pick the text fragment that most looks like a plate."""
    # Prefer exact pattern matches first
    for t in texts:
        clean = re.sub(r'[^A-Z0-9]', '', t.upper())
        if len(clean) >= 4 and _looks_like_plate(clean):
            return clean
    # Fallback: concatenate all tokens and return if long enough
    combined = re.sub(r'[^A-Z0-9]', '', ''.join(texts).upper())
    return combined if len(combined) >= 4 else None


class AzureOCR:
    """
    Microsoft Azure Computer Vision OCR for license plate recognition.
    
    Often more accurate than Google Vision for license plates.
    Free tier: 5,000 calls/month (vs Google's 1,000).
    """

    def __init__(self, api_key: str = None, endpoint: str = None):
        self._api_key = None
        self._endpoint = None
        self._available = False

        # Get credentials
        self._api_key = (
            api_key 
            or os.environ.get("AZURE_VISION_API_KEY", "")
        )
        
        self._endpoint = (
            endpoint 
            or os.environ.get("AZURE_VISION_ENDPOINT", "")
        )

        if self._api_key and self._endpoint:
            # Validate format
            if len(self._api_key) >= 32 and self._endpoint.startswith("https://"):
                self._available = True
                logger.info("Azure OCR ready")
            else:
                logger.warning("Invalid Azure OCR credentials format")
        else:
            logger.warning(
                "Azure OCR credentials not found. "
                "Set AZURE_VISION_API_KEY and AZURE_VISION_ENDPOINT environment variables. "
                "Get free credentials at https://portal.azure.com (5000 calls/month free)."
            )

    @property
    def is_available(self) -> bool:
        return self._available

    def extract_with_confidence(
        self, image: np.ndarray
    ) -> Tuple[Optional[str], float]:
        """
        Run OCR on the image using Azure Computer Vision.
        
        Returns:
            (plate_text, confidence) - confidence is 0.97 for Azure OCR
        """
        if not self._available or image is None or image.size == 0:
            return None, 0.0

        try:
            import requests
            import base64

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

            # Azure OCR API call
            url = f"{self._endpoint}/vision/v3.2/ocr"
            
            headers = {
                'Ocp-Apim-Subscription-Key': self._api_key,
                'Content-Type': 'application/octet-stream'
            }
            
            params = {
                'language': 'en',
                'detectOrientation': 'true'
            }

            response = requests.post(url, headers=headers, params=params, 
                                   data=buf.tobytes(), timeout=10)
            response.raise_for_status()

            result = response.json()
            
            # Extract text from Azure response
            all_text = []
            if 'regions' in result:
                for region in result['regions']:
                    for line in region.get('lines', []):
                        for word in line.get('words', []):
                            all_text.append(word.get('text', ''))

            if all_text:
                plate = _best_plate_candidate(all_text)
                if plate:
                    logger.debug(f"Azure OCR plate: {plate}")
                    return plate, 0.97
            
            return None, 0.0

        except Exception as e:
            logger.warning(f"Azure OCR call failed: {e}")
            return None, 0.0

    def extract_text_raw(self, image: np.ndarray) -> str:
        """Return full raw text from Azure OCR (for debugging)."""
        if not self._available or image is None:
            return ""
        try:
            import requests
            
            ok, buf = cv2.imencode(".png", image)
            if not ok:
                return ""
            
            url = f"{self._endpoint}/vision/v3.2/ocr"
            headers = {
                'Ocp-Apim-Subscription-Key': self._api_key,
                'Content-Type': 'application/octet-stream'
            }
            
            response = requests.post(url, headers=headers, data=buf.tobytes(), timeout=10)
            result = response.json()
            
            all_text = []
            if 'regions' in result:
                for region in result['regions']:
                    for line in region.get('lines', []):
                        for word in line.get('words', []):
                            all_text.append(word.get('text', ''))
            
            return ' '.join(all_text)
            
        except Exception as e:
            logger.warning(f"Azure raw text failed: {e}")
            return ""