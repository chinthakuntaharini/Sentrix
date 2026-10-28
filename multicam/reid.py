"""
Vehicle appearance embeddings for cross-camera re-identification.

Two backends:

- "histogram" (default, no model needed): banded HSV colour histograms plus a
  coarse gradient-orientation descriptor. Cheap enough for any hardware. It
  separates vehicles by colour and rough shape; it cannot tell apart two
  vehicles of the same colour and body style.
- "mobilenet": deep features from the MobileNetV3 network the existing
  make/model classifier already loads. These are generic ImageNet features, not
  a model trained for vehicle re-identification, so similarity thresholds must
  be calibrated on your own footage (see tools/evaluate.py) before relying on it.

Either way an embedding match is only ever supporting evidence. The identity
resolver never confirms an identity from appearance alone.
"""

import logging
from typing import Any, Optional

import cv2
import numpy as np

logger = logging.getLogger(__name__)

BACKENDS = ("histogram", "mobilenet")


def _l2(vec: np.ndarray) -> np.ndarray:
    norm = float(np.linalg.norm(vec))
    return vec / norm if norm > 1e-9 else vec


def histogram_embedding(crop: np.ndarray) -> np.ndarray:
    """Colour + coarse shape descriptor, L2-normalised float32."""
    img = cv2.resize(crop, (96, 96), interpolation=cv2.INTER_AREA)
    # Trim the border: it is mostly road and background.
    img = img[8:88, 8:88]
    hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)

    blocks = []
    band_h = hsv.shape[0] // 3
    for i in range(3):
        band = hsv[i * band_h:(i + 1) * band_h]
        chroma_mask = ((band[:, :, 1] > 40) & (band[:, :, 2] > 40)).astype(np.uint8)
        hue_sat = cv2.calcHist([band], [0, 1], chroma_mask, [12, 3], [0, 180, 40, 256]).ravel()
        # Achromatic pixels (white/silver/grey/black cars) are described by brightness.
        grey_mask = (1 - chroma_mask).astype(np.uint8)
        value = cv2.calcHist([band], [2], grey_mask, [6], [0, 256]).ravel()
        total = float(hue_sat.sum() + value.sum()) or 1.0
        blocks.append(np.concatenate([hue_sat, value]) / total)
    colour = _l2(np.concatenate(blocks).astype(np.float32))

    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY).astype(np.float32)
    gx = cv2.Sobel(gray, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(gray, cv2.CV_32F, 0, 1, ksize=3)
    magnitude = np.hypot(gx, gy)
    orientation = (np.degrees(np.arctan2(gy, gx)) % 180.0)
    cells = []
    half = gray.shape[0] // 2
    for r in range(2):
        for c in range(2):
            sl = (slice(r * half, (r + 1) * half), slice(c * half, (c + 1) * half))
            hist, _ = np.histogram(orientation[sl], bins=9, range=(0, 180), weights=magnitude[sl])
            cells.append(hist)
    shape = _l2(np.concatenate(cells).astype(np.float32))

    # Colour dominates: it is the more view-stable of the two cues.
    return _l2(np.concatenate([colour * 0.8, shape * 0.6])).astype(np.float32)


class AppearanceEmbedder:
    def __init__(self, backend: str = "histogram", make_model_classifier: Any = None):
        self.backend = "histogram"
        self._model = None
        self._transform = None
        if backend == "mobilenet":
            model = getattr(make_model_classifier, "model", None)
            transform = getattr(make_model_classifier, "transform", None)
            if model is not None and transform is not None and hasattr(model, "features"):
                self._model, self._transform = model, transform
                self._device = getattr(make_model_classifier, "device", "cpu")
                self.backend = "mobilenet"
            else:
                logger.warning("Re-ID backend 'mobilenet' unavailable (model not loaded); "
                               "falling back to colour/shape histograms")
        elif backend not in BACKENDS:
            logger.warning(f"Unknown re-ID backend '{backend}', using 'histogram'")

    @property
    def is_deep(self) -> bool:
        return self.backend == "mobilenet"

    def embed(self, crop: np.ndarray) -> Optional[np.ndarray]:
        if crop is None or crop.size == 0 or crop.shape[0] < 16 or crop.shape[1] < 16:
            return None
        try:
            if self.is_deep:
                return self._deep_embedding(crop)
            return histogram_embedding(crop)
        except Exception as e:
            logger.debug(f"Embedding failed: {e}")
            return None

    def _deep_embedding(self, crop: np.ndarray) -> np.ndarray:
        import torch
        rgb = cv2.cvtColor(crop, cv2.COLOR_BGR2RGB)
        tensor = self._transform(rgb).unsqueeze(0).to(self._device)
        with torch.inference_mode():
            feats = self._model.features(tensor)
            feats = torch.nn.functional.adaptive_avg_pool2d(feats, 1).flatten(1)
        return _l2(feats[0].cpu().numpy().astype(np.float32))

    @staticmethod
    def similarity(a: Optional[np.ndarray], b: Optional[np.ndarray]) -> float:
        """Cosine similarity mapped to [0, 1]; 0 when either embedding is missing."""
        if a is None or b is None or a.shape != b.shape:
            return 0.0
        return float(max(0.0, min(1.0, float(np.dot(a, b)))))

    @staticmethod
    def merge(mean: Optional[np.ndarray], count: int, new: Optional[np.ndarray]) -> Optional[np.ndarray]:
        """Running mean of embeddings for one vehicle."""
        if new is None:
            return mean
        if mean is None or mean.shape != new.shape:
            return new
        return _l2((mean * count + new) / float(count + 1)).astype(np.float32)
