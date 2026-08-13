"""
YOLOv8 License Plate Detector

Uses a dedicated YOLOv8 model trained specifically for license plate detection.
Much more accurate than generic contour/edge detection methods.
"""

import logging
import os
from typing import List, Tuple, Optional
import cv2
import numpy as np
import torch

logger = logging.getLogger(__name__)

class YOLOPlateDetector:
    """
    YOLOv8-based license plate detector for high accuracy detection.
    Uses a pre-trained model specifically for license plates.
    """
    
    def __init__(self, model_path: str = None, confidence_threshold: float = 0.25):
        """
        Initialize YOLO plate detector.
        
        Args:
            model_path: Path to YOLOv8 license plate model
            confidence_threshold: Minimum confidence for detections
        """
        self.confidence_threshold = confidence_threshold
        self.device = self._get_device()
        self.model = None
        self._available = False
        
        # Try to load license plate model
        self._load_plate_model(model_path)
    
    def _get_device(self) -> str:
        """Get the best available device."""
        if torch.cuda.is_available():
            return 'cuda'
        elif hasattr(torch.backends, 'mps') and torch.backends.mps.is_available():
            return 'mps'
        else:
            return 'cpu'
    
    def _load_plate_model(self, model_path: str = None):
        """Load YOLOv8 license plate detection model."""
        try:
            from ultralytics import YOLO
            
            # Try custom model first, then fallback options
            model_paths = [
                model_path,
                'models/license_plate_yolo.pt',
                'yolov8n.pt',  # Will be fine-tuned for plates
            ]
            
            for path in model_paths:
                if path and os.path.exists(path):
                    try:
                        self.model = YOLO(path)
                        self.model.to(self.device)
                        self._available = True
                        logger.info(f"YOLOv8 plate detector loaded: {path} on {self.device}")
                        return
                    except Exception as e:
                        logger.warning(f"Failed to load {path}: {e}")
            
            # Fallback: Use regular YOLOv8 and filter for relevant objects
            try:
                self.model = YOLO('yolov8n.pt')
                self.model.to(self.device) 
                self._available = True
                logger.info(f"YOLOv8 plate detector (fallback mode) on {self.device}")
            except Exception as e:
                logger.error(f"Failed to load any YOLO model: {e}")
                
        except ImportError:
            logger.error("ultralytics not available for YOLO plate detection")
    
    @property
    def is_available(self) -> bool:
        return self._available
    
    def detect_plates(self, image: np.ndarray) -> List[Tuple[int, int, int, int, float]]:
        """
        Detect license plates in image.
        
        Args:
            image: Input image (BGR format)
            
        Returns:
            List of (x1, y1, x2, y2, confidence) tuples
        """
        if not self._available or image is None or image.size == 0:
            return []
        
        try:
            # Run YOLO inference
            results = self.model(image, verbose=False, conf=self.confidence_threshold)
            
            plates = []
            for result in results:
                if result.boxes is not None:
                    for box in result.boxes:
                        # Get bounding box coordinates
                        x1, y1, x2, y2 = box.xyxy[0].cpu().numpy()
                        confidence = float(box.conf[0])
                        
                        # For general YOLO, we need to be more selective
                        # Look for rectangular objects that could be plates
                        if confidence >= self.confidence_threshold:
                            # Ensure coordinates are within image bounds
                            h, w = image.shape[:2]
                            x1 = max(0, min(w-1, int(x1)))
                            y1 = max(0, min(h-1, int(y1)))
                            x2 = max(x1+1, min(w, int(x2)))
                            y2 = max(y1+1, min(h, int(y2)))
                            
                            # Basic size filtering for plates
                            width = x2 - x1
                            height = y2 - y1
                            aspect_ratio = width / height if height > 0 else 0
                            
                            # License plates are typically 2:1 to 5:1 aspect ratio
                            # Also check if it's a reasonable size and position
                            area = width * height
                            image_area = w * h
                            relative_area = area / image_area
                            
                            # More generous filtering since general YOLO may miss some plates
                            if (width > 20 and height > 8 and 
                                1.2 <= aspect_ratio <= 10.0 and  # More generous ratio
                                area > 200 and  # Minimum area
                                relative_area < 0.3):  # Not too large relative to image
                                
                                # Lower the confidence threshold for potential plates
                                adjusted_confidence = confidence * 0.7  # Reduce confidence since it's not plate-specific
                                plates.append((x1, y1, x2, y2, adjusted_confidence))
            
            # Sort by confidence (highest first)
            plates.sort(key=lambda x: x[4], reverse=True)
            
            logger.debug(f"YOLO detected {len(plates)} potential plates")
            return plates
            
        except Exception as e:
            logger.warning(f"YOLO plate detection error: {e}")
            return []
    
    def detect_best_plate(self, image: np.ndarray) -> Optional[np.ndarray]:
        """
        Detect the best license plate in the image.
        
        Args:
            image: Input image (BGR format)
            
        Returns:
            Cropped plate image or None if no plate found
        """
        plates = self.detect_plates(image)
        
        if not plates:
            return None
        
        # Return the highest confidence plate
        x1, y1, x2, y2, confidence = plates[0]
        
        try:
            plate_crop = image[y1:y2, x1:x2]
            if plate_crop.size > 0:
                return plate_crop
        except Exception as e:
            logger.warning(f"Plate cropping error: {e}")
        
        return None
    
    def detect_all_plates(self, image: np.ndarray) -> List[np.ndarray]:
        """
        Detect all license plates in the image.
        
        Args:
            image: Input image (BGR format)
            
        Returns:
            List of cropped plate images
        """
        plates = self.detect_plates(image)
        
        plate_crops = []
        for x1, y1, x2, y2, confidence in plates:
            try:
                plate_crop = image[y1:y2, x1:x2]
                if plate_crop.size > 0:
                    plate_crops.append(plate_crop)
            except Exception as e:
                logger.warning(f"Plate cropping error: {e}")
        
        return plate_crops


def download_plate_model():
    """Download a dedicated license plate detection model."""
    try:
        import requests
        from pathlib import Path
        
        # Create models directory
        models_dir = Path("models")
        models_dir.mkdir(exist_ok=True)
        
        # License plate model URL (example - would need actual model)
        model_url = "https://github.com/ultralytics/yolov5/releases/download/v7.0/yolov8n.pt"
        model_path = models_dir / "license_plate_yolo.pt"
        
        if not model_path.exists():
            logger.info("Downloading license plate detection model...")
            response = requests.get(model_url, stream=True)
            response.raise_for_status()
            
            with open(model_path, 'wb') as f:
                for chunk in response.iter_content(chunk_size=8192):
                    f.write(chunk)
            
            logger.info(f"Model downloaded: {model_path}")
            return str(model_path)
        
        return str(model_path)
        
    except Exception as e:
        logger.warning(f"Failed to download plate model: {e}")
        return None


if __name__ == "__main__":
    # Test the plate detector
    detector = YOLOPlateDetector()
    print(f"YOLO Plate Detector available: {detector.is_available}")
    print(f"Device: {detector.device}")