"""
Google Cloud Vision OCR for Licence Plate Recognition

Setup (one-time):
  1. Go to https://console.cloud.google.com
  2. Create a project -> enable "Cloud Vision API"
  3. Create a Service Account -> download the JSON key file
  4. In Sentrix Settings -> Detection tab -> paste the path to that JSON file
     (or set env var GOOGLE_APPLICATION_CREDENTIALS=/path/to/key.json)

Free tier: 1,000 text-detection calls/month forever (no credit card needed for free tier).
"""

import logging
import os
import re
from typing import Optional, Tuple

import cv2
import numpy as np

logger = logging.getLogger(__name__)

# Indian plate patterns -- used to pick the best candidate from Vision results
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


class GoogleVisionOCR:
    """
    Uses Google Cloud Vision TEXT_DETECTION to read licence plates.

    Supports multiple authentication methods:
    1. API Key (simplest) - pass api_key parameter or set GOOGLE_VISION_API_KEY
    2. Service Account JSON file - pass credentials_path
    3. Application Default Credentials - gcloud auth application-default login
    
    Falls back gracefully when credentials are missing.
    """

    def __init__(self, credentials_path: str = None, api_key: str = None):
        self._client = None
        self._available = False
        self._use_api_key = False
        self._api_key = None

        # Method 1: Try API Key first (simplest and most reliable)
        api_key_to_use = (
            api_key 
            or os.environ.get("GOOGLE_VISION_API_KEY", "")
        )
        
        if api_key_to_use and api_key_to_use != "PASTE_YOUR_API_KEY_HERE":
            try:
                # Validate API key format
                if api_key_to_use.startswith("AIzaSy") and len(api_key_to_use) >= 35:
                    self._api_key = api_key_to_use
                    self._use_api_key = True
                    self._available = True
                    logger.info("Google Vision OCR ready (using API Key)")
                    return
                else:
                    logger.debug("Invalid API key format")
            except Exception as e:
                logger.debug(f"API key method failed: {e}")

        # Method 2: Try Application Default Credentials
        try:
            from google.cloud import vision
            self._client = vision.ImageAnnotatorClient()
            self._available = True
            logger.info("Google Vision OCR ready (using Application Default Credentials)")
            return
        except Exception as adc_error:
            logger.debug(f"Application Default Credentials not available: {adc_error}")

        # Method 3: Fallback to service account key file
        creds_path = (
            credentials_path
            or os.environ.get("GOOGLE_APPLICATION_CREDENTIALS", "")
        )

        if creds_path and os.path.isfile(creds_path):
            try:
                from google.cloud import vision
                from google.oauth2 import service_account

                credentials = service_account.Credentials.from_service_account_file(
                    creds_path,
                    scopes=["https://www.googleapis.com/auth/cloud-vision"],
                )
                self._client = vision.ImageAnnotatorClient(credentials=credentials)
                self._available = True
                logger.info(f"Google Vision OCR ready (service account: {creds_path})")
                return
            except Exception as e:
                logger.debug(f"Service account method failed: {e}")

        # All methods failed
        logger.warning(
            "Google Vision credentials not found. Try one of:\n"
            "  1. Set API Key in Sentrix Settings or GOOGLE_VISION_API_KEY env var\n"
            "  2. Run 'gcloud auth application-default login'\n"
            "  3. Set service account JSON path in settings\n"
            "Get free credentials at https://console.cloud.google.com (1000 calls/month)"
        )

    @property
    def is_available(self) -> bool:
        return self._available

    def extract_with_confidence(
        self, image: np.ndarray
    ) -> Tuple[Optional[str], float]:
        """
        Run TEXT_DETECTION on the image (vehicle crop or plate crop).

        Returns:
            (plate_text, confidence)  -- confidence is always 0.95 when
            Vision finds a plate-like string.
        """
        if not self._available or image is None or image.size == 0:
            return None, 0.0

        try:
            # Preprocess: upscale small crops, convert to PNG bytes
            h, w = image.shape[:2]
            if h < 60 or w < 120:
                scale = max(60 / h, 120 / w)
                image = cv2.resize(
                    image,
                    (int(w * scale), int(h * scale)),
                    interpolation=cv2.INTER_CUBIC,
                )

            ok, buf = cv2.imencode(".png", image)
            if not ok:
                return None, 0.0

            if self._use_api_key:
                # Use REST API with API key
                return self._call_vision_api_rest(buf.tobytes())
            else:
                # Use gRPC client library
                return self._call_vision_api_client(buf.tobytes())

        except Exception as e:
            logger.warning(f"Google Vision OCR call failed: {e}")
            return None, 0.0

    def _call_vision_api_rest(self, image_bytes: bytes) -> Tuple[Optional[str], float]:
        """Call Vision API using REST with API key."""
        import requests
        import base64
        
        # The key goes in a header, not the URL: request errors quote the URL, and with it
        # the key would end up in the log file.
        url = "https://vision.googleapis.com/v1/images:annotate"
        
        # Encode image to base64
        image_b64 = base64.b64encode(image_bytes).decode('utf-8')
        
        payload = {
            "requests": [{
                "image": {"content": image_b64},
                "features": [{"type": "TEXT_DETECTION", "maxResults": 10}]
            }]
        }
        
        response = requests.post(url, json=payload, timeout=10,
                                 headers={"X-Goog-Api-Key": self._api_key})
        response.raise_for_status()
        
        result = response.json()
        
        if 'responses' in result and len(result['responses']) > 0:
            annotations = result['responses'][0].get('textAnnotations', [])
            if annotations:
                full_text = annotations[0]['description'].strip()
                tokens = re.split(r'[\s\n]+', full_text)
                plate = _best_plate_candidate(tokens)
                
                if plate:
                    logger.debug(f"Google Vision API plate: {plate}")
                    return plate, 0.95
        
        return None, 0.0

    def _call_vision_api_client(self, image_bytes: bytes) -> Tuple[Optional[str], float]:
        """Call Vision API using client library."""
        from google.cloud import vision as gvision

        gv_image = gvision.Image(content=image_bytes)
        response = self._client.text_detection(image=gv_image)

        if response.error.message:
            logger.warning(f"Vision API error: {response.error.message}")
            return None, 0.0

        annotations = response.text_annotations
        if not annotations:
            return None, 0.0

        # annotations[0] is the full detected text block
        full_text = annotations[0].description.strip()
        # Split into lines/words and look for plate candidates
        tokens = re.split(r'[\s\n]+', full_text)
        plate = _best_plate_candidate(tokens)

        if plate:
            logger.debug(f"Google Vision client plate: {plate}")
            return plate, 0.95
        return None, 0.0

    def extract_text_raw(self, image: np.ndarray) -> str:
        """Return full raw text from Vision API (for debugging)."""
        if not self._available or image is None:
            return ""
        try:
            ok, buf = cv2.imencode(".png", image)
            if not ok:
                return ""
                
            if self._use_api_key:
                # Use REST API
                import requests
                import base64
                
                url = "https://vision.googleapis.com/v1/images:annotate"
                image_b64 = base64.b64encode(buf.tobytes()).decode('utf-8')
                
                payload = {
                    "requests": [{
                        "image": {"content": image_b64},
                        "features": [{"type": "TEXT_DETECTION"}]
                    }]
                }
                
                response = requests.post(url, json=payload, timeout=10,
                                         headers={"X-Goog-Api-Key": self._api_key})
                result = response.json()
                
                if 'responses' in result and result['responses'][0].get('textAnnotations'):
                    return result['responses'][0]['textAnnotations'][0]['description'].strip()
                return ""
            else:
                # Use client library
                from google.cloud import vision as gvision
                gv_image    = gvision.Image(content=buf.tobytes())
                response    = self._client.text_detection(image=gv_image)
                annotations = response.text_annotations
                return annotations[0].description.strip() if annotations else ""
        except Exception as e:
            logger.warning(f"Vision raw text failed: {e}")
            return ""
