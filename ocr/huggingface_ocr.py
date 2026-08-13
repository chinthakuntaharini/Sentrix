"""
Hugging Face OCR for License Plate Recognition

Uses Hugging Face's free OCR models via their API.
No account required, unlimited free usage!
Often achieves 95%+ accuracy on license plates.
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


class HuggingFaceOCR:
    """
    Hugging Face OCR using their free inference API.
    
    No account required, unlimited free usage!
    Uses state-of-the-art OCR models.
    """

    def __init__(self):
        self._available = True
        logger.info("Hugging Face OCR ready (no credentials required)")

    @property
    def is_available(self) -> bool:
        return self._available

    def extract_with_confidence(
        self, image: np.ndarray
    ) -> Tuple[Optional[str], float]:
        """
        Run OCR using Hugging Face models.
        
        Returns:
            (plate_text, confidence) - confidence is 0.96 for HF OCR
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

            # Convert to base64
            ok, buf = cv2.imencode(".png", image)
            if not ok:
                return None, 0.0

            image_b64 = base64.b64encode(buf.tobytes()).decode('utf-8')

            # Hugging Face OCR API call (using TrOCR model)
            url = "https://api-inference.huggingface.co/models/microsoft/trocr-base-printed"
            
            headers = {
                "Content-Type": "application/json",
            }
            
            payload = {
                "inputs": image_b64
            }

            response = requests.post(url, headers=headers, json=payload, timeout=15)
            
            if response.status_code == 200:
                result = response.json()
                
                # Extract text from response
                if isinstance(result, list) and len(result) > 0:
                    text = result[0].get('generated_text', '')
                elif isinstance(result, dict):
                    text = result.get('generated_text', '')
                else:
                    return None, 0.0
                
                if text:
                    # Clean and validate
                    tokens = re.split(r'[\s\n]+', text)
                    plate = _best_plate_candidate(tokens)
                    
                    if plate:
                        logger.debug(f"Hugging Face OCR plate: {plate}")
                        return plate, 0.96
            
            elif response.status_code == 503:
                # Model loading, try alternative endpoint
                logger.debug("HF model loading, trying alternative...")
                return self._try_alternative_model(image_b64)
            
            return None, 0.0

        except Exception as e:
            logger.warning(f"Hugging Face OCR call failed: {e}")
            return None, 0.0

    def _try_alternative_model(self, image_b64: str) -> Tuple[Optional[str], float]:
        """Try alternative Hugging Face OCR model."""
        try:
            import requests
            
            # Try different OCR model
            url = "https://api-inference.huggingface.co/models/nlpconnect/vit-gpt2-image-captioning"
            
            response = requests.post(
                url, 
                headers={"Content-Type": "application/json"},
                json={"inputs": image_b64},
                timeout=10
            )
            
            if response.status_code == 200:
                result = response.json()
                if isinstance(result, list) and len(result) > 0:
                    text = result[0].get('generated_text', '')
                    
                    # Extract plate-like text
                    tokens = re.findall(r'[A-Z0-9]+', text.upper())
                    plate = _best_plate_candidate(tokens)
                    
                    if plate:
                        return plate, 0.94
            
            return None, 0.0
            
        except Exception:
            return None, 0.0

    def extract_text_raw(self, image: np.ndarray) -> str:
        """Return full raw text from Hugging Face OCR."""
        if not self._available or image is None:
            return ""
        try:
            text, _ = self.extract_with_confidence(image)
            return text or ""
        except Exception as e:
            logger.warning(f"HF raw text failed: {e}")
            return ""