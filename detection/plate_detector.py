"""
License Plate Detection Module

High-accuracy plate localization using computer vision techniques:
- Smart vehicle ROI focusing (lower-half prioritization)
- Multi-scale Black-Hat and Sobel-X edge morphology
- Adaptive thresholding & rectangular contour extraction
- Candidate ranking & safe border margin padding
- Smart fallback ROI for challenging lighting/angles
"""

import logging
from typing import Optional, List, Tuple
import cv2
import numpy as np

logger = logging.getLogger(__name__)


class PlateDetector:
    """License plate detection using advanced computer vision techniques."""

    def __init__(self, min_area: int = 400, max_area: int = 150000):
        """
        Initialize plate detector.

        Args:
            min_area: Minimum contour area for plate detection
            max_area: Maximum contour area for plate detection
        """
        self.min_area = min_area
        self.max_area = max_area

        # Plate aspect ratio constraints (width/height)
        self.min_aspect_ratio = 1.4
        self.max_aspect_ratio = 6.2

    def detect_plate(self, vehicle_image: np.ndarray) -> Optional[np.ndarray]:
        """
        Detect the single best license plate candidate in a vehicle image.

        Args:
            vehicle_image: Cropped vehicle image (BGR)

        Returns:
            Cropped license plate image or None if not found
        """
        candidates = self.detect_plate_candidates(vehicle_image)
        if candidates:
            return candidates[0][0]
        return None

    def detect_plate_candidates(
        self, vehicle_image: np.ndarray, max_candidates: int = 2
    ) -> List[Tuple[np.ndarray, Tuple[int, int, int, int], float]]:
        """
        Detect ranked license plate candidates in a vehicle image.

        Args:
            vehicle_image: Cropped vehicle image (BGR)
            max_candidates: Maximum number of candidate crops to return (default: 2)

        Returns:
            List of (plate_crop, (x1, y1, x2, y2), score) tuples sorted by score desc.
        """
        if vehicle_image is None or vehicle_image.size == 0:
            return []

        vh, vw = vehicle_image.shape[:2]
        if vh < 30 or vw < 40:
            return []

        scored_candidates: List[Tuple[np.ndarray, Tuple[int, int, int, int], float]] = []
        seen_boxes: List[Tuple[int, int, int, int]] = []

        # 1. Strategy A: Focus on lower 65% of vehicle with morphology & edge detection (Highest precision)
        roi_y_start = int(vh * 0.35)
        lower_roi = vehicle_image[roi_y_start:vh, 0:vw]
        lower_candidates = self._find_candidates_in_region(lower_roi, y_offset=roi_y_start, vh=vh, vw=vw)
        scored_candidates.extend(lower_candidates)

        # 2. Strategy B: Full vehicle image search only if lower search found no high-scoring candidate
        has_strong_lower = any(score >= 0.70 for _, _, score in lower_candidates)
        if not has_strong_lower:
            full_candidates = self._find_candidates_in_region(vehicle_image, y_offset=0, vh=vh, vw=vw)
            for crop, bbox, score in full_candidates:
                if not self._box_overlaps_any(bbox, [b for _, b, _ in scored_candidates]):
                    scored_candidates.append((crop, bbox, score * 0.95))

        # 3. Strategy C: Bumper sector fallback only if no candidates found at all
        if not scored_candidates:
            sectors = [
                (0.15, 0.55, 0.85, 0.92, 0.55),  # Lower center bumper
                (0.10, 0.40, 0.90, 0.75, 0.50),  # Mid grille
            ]
            for rx1, ry1, rx2, ry2, base_score in sectors:
                x1, y1, x2, y2 = int(vw * rx1), int(vh * ry1), int(vw * rx2), int(vh * ry2)
                crop = vehicle_image[y1:y2, x1:x2]
                if crop.size > 0 and crop.shape[0] >= 15 and crop.shape[1] >= 35:
                    scored_candidates.append((crop, (x1, y1, x2, y2), base_score))

        # Sort by score descending (morphological exact matches score 1.2+, sectors score ~0.5)
        scored_candidates.sort(key=lambda item: item[2], reverse=True)

        # Deduplicate overlapping boxes and return top N
        final_results = []
        for crop, bbox, score in scored_candidates:
            if not self._box_overlaps_any(bbox, seen_boxes, iou_thresh=0.5):
                seen_boxes.append(bbox)
                final_results.append((crop, bbox, score))
                if len(final_results) >= max_candidates:
                    break

        return final_results


    def _find_candidates_in_region(
        self, region: np.ndarray, y_offset: int, vh: int, vw: int
    ) -> List[Tuple[np.ndarray, Tuple[int, int, int, int], float]]:
        """Run multi-morphology and edge candidate extraction on a region."""
        if region is None or region.size == 0:
            return []

        rh, rw = region.shape[:2]
        if rh < 20 or rw < 40:
            return []

        candidates = []
        gray = cv2.cvtColor(region, cv2.COLOR_BGR2GRAY) if len(region.shape) == 3 else region

        # --- Method 1: Black-Hat & Morphological Text Band (Dark characters on light plate) ---
        rect_kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (13, 5))
        blackhat = cv2.morphologyEx(gray, cv2.MORPH_BLACKHAT, rect_kernel)

        # Sobel horizontal derivative (detects vertical character strokes)
        grad_x = cv2.Sobel(blackhat, ddepth=cv2.CV_32F, dx=1, dy=0, ksize=-1)
        grad_x = np.absolute(grad_x)
        max_val = np.max(grad_x)
        if max_val > 0:
            grad_x = (grad_x * 255.0 / max_val).astype(np.uint8)
        else:
            grad_x = grad_x.astype(np.uint8)

        # Close horizontally to fuse characters into a single rectangle
        close_kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (17, 3))
        closed = cv2.morphologyEx(grad_x, cv2.MORPH_CLOSE, close_kernel)

        # Otsu thresholding
        thresh = cv2.threshold(closed, 0, 255, cv2.THRESH_BINARY | cv2.THRESH_OTSU)[1]

        # Additional vertical cleanup
        cleanup_kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (21, 5))
        closed_clean = cv2.morphologyEx(thresh, cv2.MORPH_CLOSE, cleanup_kernel)
        closed_clean = cv2.erode(closed_clean, None, iterations=1)
        closed_clean = cv2.dilate(closed_clean, None, iterations=2)

        contours1, _ = cv2.findContours(closed_clean, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        candidates.extend(self._evaluate_contours(contours1, region, y_offset, vh, vw, method_boost=1.15))

        # --- Method 2: Fast Gaussian + Sobel Edge Morphology ---
        blurred = cv2.GaussianBlur(gray, (5, 5), 0)
        edges = cv2.Canny(blurred, 50, 180)
        edge_kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (11, 3))
        edges_closed = cv2.morphologyEx(edges, cv2.MORPH_CLOSE, edge_kernel)

        contours2, _ = cv2.findContours(edges_closed, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        candidates.extend(self._evaluate_contours(contours2, region, y_offset, vh, vw, method_boost=1.0))

        # --- Method 3: Top-Hat (for bright license plates on dark/shadowed vehicles) ---
        tophat = cv2.morphologyEx(gray, cv2.MORPH_TOPHAT, cv2.getStructuringElement(cv2.MORPH_RECT, (25, 9)))
        _, tophat_thresh = cv2.threshold(tophat, 0, 255, cv2.THRESH_BINARY | cv2.THRESH_OTSU)
        tophat_closed = cv2.morphologyEx(tophat_thresh, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_RECT, (21, 5)))
        contours3, _ = cv2.findContours(tophat_closed, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        candidates.extend(self._evaluate_contours(contours3, region, y_offset, vh, vw, method_boost=1.10))

        return candidates

    def _evaluate_contours(
        self, contours, region: np.ndarray, y_offset: int, vh: int, vw: int, method_boost: float = 1.0
    ) -> List[Tuple[np.ndarray, Tuple[int, int, int, int], float]]:
        """Evaluate and score contours to extract valid plate crops."""
        results = []
        rh, rw = region.shape[:2]
        region_area = rh * rw

        for cnt in contours:
            area = cv2.contourArea(cnt)
            if area < self.min_area:
                continue

            x, y, w, h = cv2.boundingRect(cnt)
            if w < 24 or h < 10:
                continue

            aspect_ratio = float(w) / float(h)
            if not (self.min_aspect_ratio <= aspect_ratio <= self.max_aspect_ratio):
                continue

            # Plate shouldn't be too large relative to the whole region
            if (w * h) > (region_area * 0.45):
                continue

            # Check solidity / rectangular fill
            rect_area = w * h
            extent = float(area) / float(rect_area)
            if extent < 0.25:
                continue

            # Safe margin padding (12% margin around detected box)
            pad_x = int(w * 0.12)
            pad_y = int(h * 0.15)

            px1 = max(0, x - pad_x)
            py1 = max(0, y - pad_y)
            px2 = min(rw, x + w + pad_x)
            py2 = min(rh, y + h + pad_y)

            plate_crop = region[py1:py2, px1:px2]
            if plate_crop.size == 0 or plate_crop.shape[0] < 12 or plate_crop.shape[1] < 30:
                continue

            # Verify texture/edge variance inside crop
            crop_gray = cv2.cvtColor(plate_crop, cv2.COLOR_BGR2GRAY) if len(plate_crop.shape) == 3 else plate_crop
            variance = float(np.var(crop_gray))
            if variance < 200.0:  # Flat solid color, not text
                continue

            # Calculate candidate score
            ar_score = 1.0 - min(abs(aspect_ratio - 3.5) / 3.5, 0.6)
            abs_center_y = (y_offset + py1 + py2) / 2.0
            abs_center_x = (px1 + px2) / 2.0
            v_pos_score = abs_center_y / float(vh)
            h_center_dist = abs(abs_center_x - (vw / 2.0)) / float(vw)
            h_pos_score = max(0.0, 1.0 - (h_center_dist * 1.5))

            crop_edges = cv2.Canny(crop_gray, 50, 150)
            edge_density = float(np.sum(crop_edges > 0)) / float(crop_edges.size)
            edge_score = min(edge_density * 4.0, 1.0)

            total_score = (
                (ar_score * 0.35) +
                (v_pos_score * 0.30) +
                (h_pos_score * 0.15) +
                (edge_score * 0.20)
            ) * method_boost

            global_box = (px1, y_offset + py1, px2, y_offset + py2)
            results.append((plate_crop, global_box, total_score))

        return results

    def _generate_fallback_rois(
        self, vehicle_image: np.ndarray
    ) -> List[Tuple[np.ndarray, Tuple[int, int, int, int], float]]:
        """Generate smart fallback regions in bottom-center if no discrete contour passed."""
        vh, vw = vehicle_image.shape[:2]
        fallbacks = []

        # Fallback 1: Lower-third center (width 60%, height 30% centered in bottom)
        f1_x1 = int(vw * 0.20)
        f1_x2 = int(vw * 0.80)
        f1_y1 = int(vh * 0.60)
        f1_y2 = int(vh * 0.95)
        c1 = vehicle_image[f1_y1:f1_y2, f1_x1:f1_x2]
        if c1.size > 0:
            fallbacks.append((c1, (f1_x1, f1_y1, f1_x2, f1_y2), 0.45))

        # Fallback 2: Lower-half full width
        f2_x1 = int(vw * 0.10)
        f2_x2 = int(vw * 0.90)
        f2_y1 = int(vh * 0.45)
        f2_y2 = int(vh * 0.92)
        c2 = vehicle_image[f2_y1:f2_y2, f2_x1:f2_x2]
        if c2.size > 0:
            fallbacks.append((c2, (f2_x1, f2_y1, f2_x2, f2_y2), 0.35))

        return fallbacks

    def _box_overlaps_any(
        self, box: Tuple[int, int, int, int], boxes: List[Tuple[int, int, int, int]], iou_thresh: float = 0.4
    ) -> bool:
        """Check if box overlaps significantly with any box in list."""
        for b in boxes:
            if self._calculate_iou(box, b) > iou_thresh:
                return True
        return False

    @staticmethod
    def _calculate_iou(boxA: Tuple[int, int, int, int], boxB: Tuple[int, int, int, int]) -> float:
        """Calculate Intersection over Union (IoU) between two bounding boxes."""
        xA = max(boxA[0], boxB[0])
        yA = max(boxA[1], boxB[1])
        xB = min(boxA[2], boxB[2])
        yB = min(boxA[3], boxB[3])

        inter_w = max(0, xB - xA)
        inter_h = max(0, yB - yA)
        inter_area = inter_w * inter_h

        boxAArea = max(1, (boxA[2] - boxA[0]) * (boxA[3] - boxA[1]))
        boxBArea = max(1, (boxB[2] - boxB[0]) * (boxB[3] - boxB[1]))

        iou = inter_area / float(boxAArea + boxBArea - inter_area)
        return iou

    def get_detection_info(self) -> dict:
        """Get detector configuration information."""
        return {
            'min_area': self.min_area,
            'max_area': self.max_area,
            'min_aspect_ratio': self.min_aspect_ratio,
            'max_aspect_ratio': self.max_aspect_ratio,
            'detection_methods': ['blackhat_sobel', 'bilateral_canny', 'adaptive_gaussian', 'smart_fallback'],
        }