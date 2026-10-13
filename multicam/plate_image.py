"""
Plate crop localisation and image preparation for OCR.

Builds on the existing `detection.plate_detector.PlateDetector` for candidate
regions and adds perspective/skew correction, upscaling and contrast
enhancement before the crop is handed to an OCR engine.
"""

import logging
from typing import List, Optional, Tuple

import cv2
import numpy as np

logger = logging.getLogger(__name__)


def sharpness(image: np.ndarray) -> float:
    """Variance of the Laplacian; higher means sharper (less motion blur)."""
    if image is None or image.size == 0:
        return 0.0
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY) if image.ndim == 3 else image
    if gray.shape[0] > 160:                       # cheap and scale-stable enough for ranking
        scale = 160.0 / gray.shape[0]
        gray = cv2.resize(gray, (max(1, int(gray.shape[1] * scale)), 160), interpolation=cv2.INTER_AREA)
    return float(cv2.Laplacian(gray, cv2.CV_64F).var())


def _order_quad(pts: np.ndarray) -> np.ndarray:
    """Order 4 points as top-left, top-right, bottom-right, bottom-left."""
    pts = pts.reshape(4, 2).astype(np.float32)
    s = pts.sum(axis=1)
    d = np.diff(pts, axis=1).ravel()
    return np.array([pts[np.argmin(s)], pts[np.argmin(d)], pts[np.argmax(s)], pts[np.argmax(d)]],
                    dtype=np.float32)


def rectify_plate(crop: np.ndarray) -> Tuple[np.ndarray, str]:
    """Correct perspective or skew of a plate crop when a plate outline is found.

    Returns (image, method) where method is 'perspective', 'deskew' or 'none'.
    The input is returned unchanged whenever no confident correction exists.
    """
    if crop is None or crop.size == 0 or crop.shape[0] < 12 or crop.shape[1] < 30:
        return crop, "none"

    h, w = crop.shape[:2]
    gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY) if crop.ndim == 3 else crop
    blurred = cv2.bilateralFilter(gray, 5, 40, 40)
    edges = cv2.Canny(blurred, 40, 140)
    edges = cv2.dilate(edges, cv2.getStructuringElement(cv2.MORPH_RECT, (3, 3)), iterations=1)
    contours, _ = cv2.findContours(edges, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)

    # 1. A clear four-sided plate outline -> perspective warp.
    for cnt in sorted(contours, key=cv2.contourArea, reverse=True)[:4]:
        area = cv2.contourArea(cnt)
        if area < 0.30 * h * w:
            break
        approx = cv2.approxPolyDP(cnt, 0.03 * cv2.arcLength(cnt, True), True)
        if len(approx) != 4 or not cv2.isContourConvex(approx):
            continue
        quad = _order_quad(approx)
        out_w = int(max(np.linalg.norm(quad[1] - quad[0]), np.linalg.norm(quad[2] - quad[3])))
        out_h = int(max(np.linalg.norm(quad[3] - quad[0]), np.linalg.norm(quad[2] - quad[1])))
        if out_h < 10 or out_w < 30 or not 1.3 <= out_w / float(out_h) <= 7.0:
            continue
        dst = np.array([[0, 0], [out_w - 1, 0], [out_w - 1, out_h - 1], [0, out_h - 1]], dtype=np.float32)
        warped = cv2.warpPerspective(crop, cv2.getPerspectiveTransform(quad, dst), (out_w, out_h),
                                     flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)
        return warped, "perspective"

    # 2. Otherwise estimate the text baseline angle and rotate small skews away.
    lines = cv2.HoughLinesP(edges, 1, np.pi / 180, threshold=max(20, w // 5),
                            minLineLength=max(15, w // 3), maxLineGap=max(4, w // 20))
    if lines is not None:
        angles = []
        for x1, y1, x2, y2 in lines.reshape(-1, 4):
            angle = np.degrees(np.arctan2(y2 - y1, x2 - x1))
            if abs(angle) <= 25:
                angles.append((angle, np.hypot(x2 - x1, y2 - y1)))
        if angles:
            total = sum(length for _, length in angles)
            mean_angle = sum(a * length for a, length in angles) / total
            if 2.0 <= abs(mean_angle) <= 25.0:
                matrix = cv2.getRotationMatrix2D((w / 2.0, h / 2.0), mean_angle, 1.0)
                rotated = cv2.warpAffine(crop, matrix, (w, h), flags=cv2.INTER_CUBIC,
                                         borderMode=cv2.BORDER_REPLICATE)
                return rotated, "deskew"

    return crop, "none"


def enhance_plate(crop: np.ndarray, target_height: int = 64, max_width: int = 420) -> np.ndarray:
    """Upscale small crops and apply local contrast enhancement. Returns a BGR image."""
    if crop is None or crop.size == 0:
        return crop
    h, w = crop.shape[:2]
    if h < target_height:
        scale = min(target_height / float(h), max_width / float(w), 4.0)
        if scale > 1.05:
            crop = cv2.resize(crop, (int(w * scale), int(h * scale)), interpolation=cv2.INTER_CUBIC)
    if crop.ndim == 2:
        crop = cv2.cvtColor(crop, cv2.COLOR_GRAY2BGR)
    lab = cv2.cvtColor(crop, cv2.COLOR_BGR2LAB)
    lab[:, :, 0] = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(4, 4)).apply(lab[:, :, 0])
    return cv2.cvtColor(lab, cv2.COLOR_LAB2BGR)


def prepare_plate(crop: np.ndarray) -> Tuple[np.ndarray, str]:
    """Rectify then enhance a plate candidate."""
    rectified, method = rectify_plate(crop)
    return enhance_plate(rectified), method


def locate_plate_candidates(vehicle_crop: np.ndarray, plate_detector=None,
                            max_candidates: int = 2) -> List[Tuple[np.ndarray, float]]:
    """Ranked (plate_crop, score) candidates inside a vehicle crop.

    Uses the existing PlateDetector; when it finds nothing the lower part of the
    vehicle is offered as a low-score fallback so OCR can still try.
    """
    if vehicle_crop is None or vehicle_crop.size == 0:
        return []
    results: List[Tuple[np.ndarray, float]] = []
    if plate_detector is not None:
        try:
            for crop, _bbox, score in plate_detector.detect_plate_candidates(
                    vehicle_crop, max_candidates=max_candidates):
                if crop is not None and crop.size > 0:
                    results.append((crop, float(score)))
        except Exception as e:
            logger.debug(f"PlateDetector error: {e}")
    if not results:
        h = vehicle_crop.shape[0]
        fallback = vehicle_crop[int(h * 0.45):, :]
        if fallback.size > 0:
            results.append((fallback, 0.3))
    return results
