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


MIN_PLATE_HEIGHT = 20                # px, located crop including its margin
MIN_PLATE_WIDTH = 56


def plate_readable(crop: np.ndarray) -> bool:
    """Whether a located plate crop has enough pixels for OCR to have a chance.

    Characters fill roughly half the height of a located crop, and under ~10 px they
    are read wrong as often as right however the crop is enlarged - and two wrong
    readings that happen to agree get published as a plate. Reading such crops costs
    as much as reading a good one.
    """
    return (crop is not None and crop.size > 0
            and crop.shape[0] >= MIN_PLATE_HEIGHT and crop.shape[1] >= MIN_PLATE_WIDTH)


FrameEdges = Tuple[bool, bool, bool, bool]      # image borders that are also borders of the camera frame:
                                                # left, top, right, bottom


def _slice_offset(parent: np.ndarray, child: np.ndarray) -> Optional[Tuple[int, int]]:
    """(x, y) of `child` inside `parent` when it is a slice of it, else None."""
    try:
        if not np.shares_memory(parent, child):
            return None
        offset = child.__array_interface__["data"][0] - parent.__array_interface__["data"][0]
        if offset < 0 or parent.strides[0] <= 0 or parent.strides[1] <= 0:
            return None
        y, rest = divmod(offset, parent.strides[0])
        return int(rest // parent.strides[1]), int(y)
    except Exception:
        return None


def plate_cut_off(image: np.ndarray, plate_crop: np.ndarray, frame_edges: Optional[FrameEdges],
                  margin: int = 2) -> bool:
    """Whether a plate located in `image` runs into the border of the camera frame.

    A vehicle entering or leaving the picture shows part of its plate. The visible
    part reads cleanly, frame after frame, as a shorter registration ('MP04ED60' of
    'MP04ED6066') - which is exactly what an agreed, confident, wrong result looks
    like. Such a plate is not read until it is whole.
    """
    if not frame_edges or not any(frame_edges) or image is None or plate_crop is None:
        return False
    offset = _slice_offset(image, plate_crop)
    if offset is None:
        return False
    x, y = offset
    h, w = plate_crop.shape[:2]
    ih, iw = image.shape[:2]
    left, top, right, bottom = frame_edges
    return bool((left and x <= margin) or (top and y <= margin)
                or (right and x + w >= iw - margin) or (bottom and y + h >= ih - margin))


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


def pad_plate(crop: np.ndarray, fraction: float = 0.2) -> np.ndarray:
    """Surround a plate with its own background colour.

    Text detectors merge a plate's frame into the text box when the characters
    touch the image edge; a margin keeps the frame from being read as 'I' or '1'.
    """
    if crop is None or crop.size == 0:
        return crop
    pad = max(2, int(crop.shape[0] * fraction))
    colour = [int(v) for v in np.median(crop.reshape(-1, crop.shape[2] if crop.ndim == 3 else 1), axis=0)]
    return cv2.copyMakeBorder(crop, pad, pad, pad, pad, cv2.BORDER_CONSTANT, value=colour)


def inset_plate(crop: np.ndarray, fx: float = 0.04, fy: float = 0.10) -> np.ndarray:
    """Trim the outer margin of a plate crop (frame, screw heads, hologram edge)."""
    if crop is None or crop.size == 0 or crop.shape[0] < 16 or crop.shape[1] < 40:
        return crop
    h, w = crop.shape[:2]
    return crop[int(h * fy):h - int(h * fy), int(w * fx):w - int(w * fx)]


def snapshot_variants(crop: np.ndarray) -> List[Tuple[str, np.ndarray]]:
    """Preparations of one plate crop for a careful (once per vehicle) reading."""
    if crop is None or crop.size == 0:
        return []
    variants = [("as_captured", crop), ("enhanced", enhance_plate(crop, target_height=96, max_width=640)),
                ("trimmed", pad_plate(enhance_plate(inset_plate(crop), target_height=64)))]
    rectified, method = rectify_plate(crop)
    if method != "none":
        variants.append(("rectified", enhance_plate(rectified, target_height=96, max_width=640)))
    return variants


FALLBACK_REGION_TRUST = 0.6          # "somewhere in the lower half": OCR there often reads stickers


def locate_plate_candidates(vehicle_crop: np.ndarray, plate_detector=None,
                            max_candidates: int = 2, with_trust: bool = False) -> List[tuple]:
    """Ranked (plate_crop, score) candidates inside a vehicle crop.

    Uses the plate detector (a `PlateLocator` with the trained model, or the
    classical `PlateDetector`); when it finds nothing the lower part of the
    vehicle is offered as a low-score fallback so OCR can still try.

    With `with_trust` each candidate is (plate_crop, score, trust), where trust
    (0-1) says how likely the crop really is a plate; OCR confidence is scaled by it.
    """
    if vehicle_crop is None or vehicle_crop.size == 0:
        return []
    results: List[Tuple[np.ndarray, float, float]] = []
    if plate_detector is not None:
        try:
            if hasattr(plate_detector, "locate"):
                found = plate_detector.locate(vehicle_crop, max_candidates)
            else:
                found = [(crop, score, 0.75) for crop, _bbox, score in
                         plate_detector.detect_plate_candidates(vehicle_crop, max_candidates=max_candidates)]
            for crop, score, trust in found:
                if crop is not None and crop.size > 0:
                    results.append((crop, float(score), float(trust)))
        except Exception as e:
            logger.debug(f"PlateDetector error: {e}")
    if not results:
        h = vehicle_crop.shape[0]
        fallback = vehicle_crop[int(h * 0.45):, :]
        if fallback.size > 0:
            # Only distrusted when a detector looked and found no plate there.
            trust = FALLBACK_REGION_TRUST if plate_detector is not None else 1.0
            results.append((fallback, 0.3, trust))
    return results if with_trust else [(crop, score) for crop, score, _trust in results]
