"""
Plate Recognizer API Client

Free tier: 2,500 calls/month at https://platerecognizer.com
Sign up -> get API token -> add to settings or environment variable.

Set your token via:
  - Environment variable: PLATE_RECOGNIZER_TOKEN=your_token
  - Or pass token= to PlateRecognizerOCR()
"""

import logging
import os
import base64
from typing import Optional, Tuple

import cv2
import numpy as np

logger = logging.getLogger(__name__)


class PlateRecognizerOCR:
    """
    Uses the Plate Recognizer ALPR API to extract licence plate text.
    Falls back to None if the API is unavailable or token is not set.
    """

    API_URL = "https://api.platerecognizer.com/v1/plate-reader/"

    def __init__(self, token: str = None, region: str = "in"):
        """
        Args:
            token:  Plate Recognizer API token. If None, reads from
                    environment variable PLATE_RECOGNIZER_TOKEN.
            region: Two-letter country code for better accuracy.
                    'in' = India, 'us' = USA, 'gb' = UK, etc.
        """
        self.token  = token or os.environ.get("PLATE_RECOGNIZER_TOKEN", "")
        self.region = region
        self._available = bool(self.token)
        if not self._available:
            logger.warning(
                "Plate Recognizer token not set. "
                "Set PLATE_RECOGNIZER_TOKEN env var or pass token= to PlateRecognizerOCR(). "
                "Get a free token at https://platerecognizer.com"
            )

    @property
    def is_available(self) -> bool:
        return self._available

    def extract_with_confidence(
        self, vehicle_image: np.ndarray
    ) -> Tuple[Optional[str], float]:
        """
        Send vehicle crop (or plate crop) to Plate Recognizer API.

        Returns:
            (plate_text, confidence)  or  (None, 0.0) on failure
        """
        if not self._available or vehicle_image is None or vehicle_image.size == 0:
            return None, 0.0

        try:
            import requests

            # Encode image as JPEG bytes
            ok, buf = cv2.imencode(".jpg", vehicle_image, [cv2.IMWRITE_JPEG_QUALITY, 90])
            if not ok:
                return None, 0.0

            response = requests.post(
                self.API_URL,
                headers={"Authorization": f"Token {self.token}"},
                files={"upload": ("plate.jpg", buf.tobytes(), "image/jpeg")},
                data={"regions": self.region, "config": '{"mode":"fast"}'},
                timeout=5,
            )

            if response.status_code == 201:
                data = response.json()
                results = data.get("results", [])
                if results:
                    best = results[0]
                    plate = best.get("plate", "").upper().strip()
                    score = float(best.get("score", 0.0))
                    if plate:
                        logger.debug(f"PlateRecognizer: {plate} ({score:.2f})")
                        return plate, score
            elif response.status_code == 429:
                logger.warning("Plate Recognizer rate limit reached (2500/month)")
            else:
                logger.warning(
                    f"Plate Recognizer API error {response.status_code}: {response.text[:100]}"
                )

        except Exception as e:
            logger.warning(f"Plate Recognizer request failed: {e}")

        return None, 0.0
