"""
PaddleOCR text-line recogniser for number plates (offline).

The plate is already located by the plate detector, so only PaddleOCR's
*recognition* model is needed - no page detection, orientation or unwarping
models. On a CPU that is roughly 45 ms per plate crop, and on plates it reads
markedly better than EasyOCR (it handles the plate border, the hologram and
the HSRP font that EasyOCR often turns into nothing or into 'U'/'Z' noise).

Loading the model takes several seconds, so `start_loading()` does it on a
background thread; `is_available` stays False until the model is ready and the
rest of the pipeline simply works without it in the meantime. Works with
PaddleOCR 3.x (`paddleocr.TextRecognition`); with anything older, or without
PaddleOCR, it reports itself unavailable.
"""

import logging
import os
import re
import threading
from pathlib import Path
from typing import Optional, Tuple

import numpy as np

logger = logging.getLogger(__name__)

# Preferred recognition models, best first. A model already in the local PaddleX
# cache is used without any download.
PREFERRED_MODELS = ("PP-OCRv6_medium_rec", "PP-OCRv5_server_rec", "PP-OCRv5_mobile_rec",
                    "en_PP-OCRv5_mobile_rec")
_CACHE_DIR = Path.home() / ".paddlex" / "official_models"
_PLATE_CHARS = re.compile(r"[^A-Z0-9]")
_HARMLESS = re.compile(r"[\s\-.·•:]")


def cached_model_name() -> Optional[str]:
    """The best preferred model that is already downloaded, if any."""
    for name in PREFERRED_MODELS:
        if (_CACHE_DIR / name).is_dir():
            return name
    return None


class PaddleTextRecognizer:
    """`extract_with_confidence(plate_crop)` -> (text, confidence) using PaddleOCR recognition."""

    def __init__(self, model_name: Optional[str] = None, lazy: bool = False):
        self.model_name = model_name or cached_model_name() or PREFERRED_MODELS[0]
        self.error = ""
        self._model = None
        self._loading = False
        self._lock = threading.Lock()
        if not lazy:
            self._load()

    @property
    def is_available(self) -> bool:
        return self._model is not None

    @property
    def is_loading(self) -> bool:
        return self._loading

    def start_loading(self) -> None:
        """Load the model on a background thread (returns at once)."""
        if self._model is not None or self._loading:
            return
        self._loading = True
        threading.Thread(target=self._load, name="SentrixPaddleLoad", daemon=True).start()

    def _load(self) -> None:
        self._loading = True
        try:
            # Skip PaddleX's start-up check of every model host; the model is local or downloaded once.
            os.environ.setdefault("PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK", "True")
            from paddleocr import TextRecognition
            model = TextRecognition(model_name=self.model_name)
            self._predict(model, np.full((48, 200, 3), 255, dtype=np.uint8))   # warm-up
            self._model = model
            logger.info(f"PaddleOCR plate recogniser ready ({self.model_name})")
        except Exception as e:
            self.error = str(e)[:200]
            logger.warning(f"PaddleOCR plate recogniser unavailable: {self.error}")
        finally:
            self._loading = False

    @staticmethod
    def _predict(model, image: np.ndarray) -> Tuple[str, float]:
        for result in model.predict(image):
            return str(result["rec_text"] or ""), float(result["rec_score"] or 0.0)
        return "", 0.0

    def extract_with_confidence(self, image: np.ndarray) -> Tuple[Optional[str], float]:
        model = self._model
        if model is None or image is None or image.size == 0:
            return None, 0.0
        if image.ndim == 2:
            image = np.repeat(image[:, :, None], 3, axis=2)
        try:
            with self._lock:
                raw, score = self._predict(model, image)
        except Exception as e:
            logger.debug(f"PaddleOCR recognition failed: {e}")
            return None, 0.0
        text = raw.upper()
        # A glyph the model could not map to a plate character means a character is missing
        # from the cleaned text, which would shift every later position: trust it far less.
        if _PLATE_CHARS.sub("", _HARMLESS.sub("", text)) != _HARMLESS.sub("", text):
            score *= 0.5
        text = _PLATE_CHARS.sub("", text)
        if len(text) < 4:
            return None, 0.0
        return text, min(0.97, score)
