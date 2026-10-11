"""
Vehicle Color Classification Module

Uses LAB color space with a reference palette for robust colour detection.
Works reliably on Indian road footage including top-down camera angles.
"""

import cv2
import numpy as np
from typing import Tuple, List, Dict


class ColorClassifier:
    """
    Classifies vehicle colour using LAB colour space nearest-neighbour matching.

    Improvement over the previous KMeans approach:
    - Works on the lower-centre body region (avoids roof/shadow/windscreen)
    - Uses LAB space where perceptual distance is more uniform
    - No random-state dependency -> consistent results
    """

    # Reference colours in BGR
    _PALETTE: Dict[str, np.ndarray] = {
        "white":  np.array([240, 240, 240], dtype=np.float32),
        "black":  np.array([20,  20,  20],  dtype=np.float32),
        "silver": np.array([192, 192, 192], dtype=np.float32),
        "gray":   np.array([128, 128, 128], dtype=np.float32),
        "red":    np.array([30,  30,  200], dtype=np.float32),
        "blue":   np.array([200, 80,  30],  dtype=np.float32),
        "green":  np.array([40,  160, 40],  dtype=np.float32),
        "yellow": np.array([30,  220, 220], dtype=np.float32),
        "orange": np.array([30,  140, 230], dtype=np.float32),
        "brown":  np.array([30,  75,  130], dtype=np.float32),
        "purple": np.array([160, 40,  160], dtype=np.float32),
        "beige":  np.array([200, 220, 240], dtype=np.float32),
        "maroon": np.array([20,  20,  100], dtype=np.float32),
    }

    def __init__(self):
        # Pre-convert palette to LAB
        self._lab_palette: Dict[str, np.ndarray] = {}
        for name, bgr in self._PALETTE.items():
            pixel = bgr.reshape(1, 1, 3).astype(np.uint8)
            lab = cv2.cvtColor(pixel, cv2.COLOR_BGR2LAB)[0, 0].astype(np.float32)
            self._lab_palette[name] = lab

    def predict_color(self, vehicle_image: np.ndarray) -> str:
        """
        Predict vehicle colour from a cropped vehicle image.

        Focuses on the lower-centre body region to avoid:
        - Roof (sky reflection, shadows)
        - Windscreen (reflections)
        - Wheels / road
        """
        try:
            if vehicle_image is None or vehicle_image.size == 0:
                return "unknown"

            h, w = vehicle_image.shape[:2]
            if h < 20 or w < 20:
                return "unknown"

            # Sample the central body band: rows 40-75%, cols 15-85%
            r0 = int(h * 0.40);  r1 = int(h * 0.75)
            c0 = int(w * 0.15);  c1 = int(w * 0.85)
            roi = vehicle_image[r0:r1, c0:c1]

            if roi.size == 0:
                roi = vehicle_image

            # Convert to LAB and compute median (robust to outliers)
            lab = cv2.cvtColor(roi, cv2.COLOR_BGR2LAB).reshape(-1, 3).astype(np.float32)
            median_lab = np.median(lab, axis=0)

            # Nearest neighbour in LAB space
            best_name  = "unknown"
            best_dist  = float("inf")
            for name, ref_lab in self._lab_palette.items():
                dist = float(np.linalg.norm(median_lab - ref_lab))
                if dist < best_dist:
                    best_dist = dist
                    best_name = name

            return best_name

        except Exception as e:
            return "unknown"

    def predict_color_with_confidence(
        self, vehicle_image: np.ndarray
    ) -> Tuple[str, float]:
        """Returns (colour_name, confidence 0-1)."""
        try:
            if vehicle_image is None or vehicle_image.size == 0:
                return "unknown", 0.0

            h, w = vehicle_image.shape[:2]
            r0 = int(h * 0.40);  r1 = int(h * 0.75)
            c0 = int(w * 0.15);  c1 = int(w * 0.85)
            roi = vehicle_image[r0:r1, c0:c1]
            if roi.size == 0:
                roi = vehicle_image

            lab  = cv2.cvtColor(roi, cv2.COLOR_BGR2LAB).reshape(-1, 3).astype(np.float32)
            med  = np.median(lab, axis=0)

            distances = {n: float(np.linalg.norm(med - r))
                         for n, r in self._lab_palette.items()}
            sorted_d  = sorted(distances.items(), key=lambda x: x[1])
            best_name, best_dist = sorted_d[0]
            second_dist          = sorted_d[1][1] if len(sorted_d) > 1 else best_dist + 1

            # Confidence: how much better best is vs second-best
            margin     = max(second_dist - best_dist, 0)
            confidence = min(1.0, margin / max(second_dist, 1))

            return best_name, round(confidence, 2)

        except Exception:
            return "unknown", 0.0

    def get_classifier_info(self) -> dict:
        return {
            "method":           "LAB nearest-neighbour",
            "supported_colors": list(self._PALETTE.keys()),
            "total_colors":     len(self._PALETTE),
        }
