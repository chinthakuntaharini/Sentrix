"""
YOLOv8 License Plate Detector

Locates number plates with a YOLOv8 model trained for that one class
(`models/koushim_plate.pt`, class 0 = 'license_plate'). It is far more reliable
than the classical edge/morphology search in `plate_detector.PlateDetector`,
which is kept as the fallback when the model is missing or finds nothing.

Both expose `detect_plate_candidates(vehicle_image, max_candidates)` returning
ranked `(plate_crop, (x1, y1, x2, y2), score)` tuples, so the multi-camera
pipeline can use either.
"""

import logging
import threading
from pathlib import Path
from typing import List, Optional, Tuple

import numpy as np

logger = logging.getLogger(__name__)

DEFAULT_MODEL = Path(__file__).resolve().parent.parent / "models" / "koushim_plate.pt"

Candidate = Tuple[np.ndarray, Tuple[int, int, int, int], float]


class YOLOPlateDetector:
    """Plate localisation with a dedicated YOLOv8 plate model."""

    PAD_X = 0.08          # keep the outermost characters whole
    PAD_Y = 0.16

    def __init__(self, model_path: Optional[str] = None, confidence_threshold: float = 0.15,
                 device: Optional[str] = None, imgsz: int = 640):
        self.confidence_threshold = confidence_threshold
        self.imgsz = imgsz
        self.model = None
        self.device = device
        self._lock = threading.Lock()          # one inference at a time per model instance
        path = Path(model_path) if model_path else DEFAULT_MODEL
        try:
            if not path.exists():
                raise FileNotFoundError(f"plate model not found: {path}")
            import torch
            from ultralytics import YOLO
            if self.device is None:
                self.device = "cuda" if torch.cuda.is_available() else "cpu"
            if self.device == "cpu":
                try:
                    num_threads = min(4, max(1, (os.cpu_count() or 4) // 2))
                    torch.set_num_threads(num_threads)
                except Exception:
                    pass
            model = YOLO(str(path))
            names = {str(v).lower() for v in getattr(model, "names", {}).values()}
            if not any("plate" in n for n in names):
                # A generic detector (e.g. COCO yolov8n) would call bumpers and signs plates.
                raise ValueError(f"{path.name} is not a number-plate model (classes: {sorted(names)})")
            model.to(self.device)
            self.model = model
            logger.info(f"YOLO plate detector loaded: {path.name} on {self.device}")
        except Exception as e:
            logger.warning(f"YOLO plate detector unavailable: {e}")

    @property
    def is_available(self) -> bool:
        return self.model is not None

    def detect_plates(self, image: np.ndarray) -> List[Tuple[int, int, int, int, float]]:
        """Plate boxes as (x1, y1, x2, y2, confidence), most confident first."""
        if self.model is None or image is None or image.size == 0:
            return []
        h, w = image.shape[:2]
        # Preserve small plate detail by using at least 384px resolution
        eval_imgsz = min(self.imgsz, max(384, int(round(max(h, w) / 32.0) * 32)))
        try:
            with self._lock:
                result = self.model(image, conf=self.confidence_threshold, imgsz=eval_imgsz,
                                    device=self.device, verbose=False)[0]
        except Exception as e:
            logger.debug(f"YOLO plate detection error: {e}")
            return []
        boxes = []
        if result.boxes is not None and len(result.boxes):
            for (x1, y1, x2, y2), conf in zip(result.boxes.xyxy.cpu().numpy(), result.boxes.conf.cpu().numpy()):
                x1, y1 = max(0, int(x1)), max(0, int(y1))
                x2, y2 = min(w, int(x2)), min(h, int(y2))
                if x2 - x1 >= 10 and y2 - y1 >= 5:
                    boxes.append((x1, y1, x2, y2, float(conf)))
        boxes.sort(key=lambda b: b[4], reverse=True)
        return boxes

    def detect_plate_candidates(self, vehicle_image: np.ndarray, max_candidates: int = 2) -> List[Candidate]:
        """Ranked plate crops inside a vehicle crop.

        A vehicle crop can also show part of the next vehicle (and its plate), so
        the ranking favours plates near the bottom centre of this vehicle.
        """
        if vehicle_image is None or vehicle_image.size == 0:
            return []
        vh, vw = vehicle_image.shape[:2]
        ranked = []
        for x1, y1, x2, y2, conf in self.detect_plates(vehicle_image):
            cx, cy = (x1 + x2) / 2.0 / vw, (y1 + y2) / 2.0 / vh
            position = (1.0 - min(1.0, abs(cx - 0.5) * 1.2)) * (0.6 + 0.4 * cy)
            ranked.append((conf * (0.5 + 0.5 * position), (x1, y1, x2, y2)))
        ranked.sort(key=lambda item: item[0], reverse=True)

        out: List[Candidate] = []
        for score, (x1, y1, x2, y2) in ranked[:max_candidates]:
            px, py = max(2, int((x2 - x1) * self.PAD_X)), max(2, int((y2 - y1) * self.PAD_Y))
            box = (max(0, x1 - px), max(0, y1 - py), min(vw, x2 + px), min(vh, y2 + py))
            crop = vehicle_image[box[1]:box[3], box[0]:box[2]]
            if crop.size:
                out.append((crop, box, float(score)))
        return out


class PlateLocator:
    """The trained detector first; the classical detector when it finds nothing.

    `locate()` also says how far each crop can be trusted to really be a plate:
    the classical search also fires on grilles, stickers and signs, so text read
    from its crops counts for less (see multicam.plate_image.locate_plate_candidates).
    """

    TRUST_TRAINED = 1.0
    TRUST_CLASSICAL = 0.75

    def __init__(self, primary: Optional[YOLOPlateDetector] = None, fallback=None):
        self.primary = primary if primary is not None and primary.is_available else None
        self.fallback = fallback

    @property
    def is_available(self) -> bool:
        return self.primary is not None or self.fallback is not None

    @property
    def name(self) -> str:
        return "YOLO plate model" if self.primary is not None else "classical"

    def locate(self, vehicle_image: np.ndarray, max_candidates: int = 2) -> List[Tuple[np.ndarray, float, float]]:
        """Ranked (plate_crop, score, trust) candidates."""
        if self.primary is not None:
            found = self.primary.detect_plate_candidates(vehicle_image, max_candidates)
            if found:
                return [(crop, score, self.TRUST_TRAINED) for crop, _box, score in found]
        if self.fallback is not None:
            return [(crop, score, self.TRUST_CLASSICAL) for crop, _box, score in
                    self.fallback.detect_plate_candidates(vehicle_image, max_candidates=max_candidates)]
        return []

    def detect_plate_candidates(self, vehicle_image: np.ndarray, max_candidates: int = 2) -> List[Candidate]:
        if self.primary is not None:
            found = self.primary.detect_plate_candidates(vehicle_image, max_candidates)
            if found:
                return found
        if self.fallback is not None:
            return self.fallback.detect_plate_candidates(vehicle_image, max_candidates=max_candidates)
        return []


def build_plate_locator(model_path: Optional[str] = None) -> PlateLocator:
    """The best plate locator this installation supports."""
    from detection.plate_detector import PlateDetector
    yolo = YOLOPlateDetector(model_path)
    return PlateLocator(yolo if yolo.is_available else None, PlateDetector())
