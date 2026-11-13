"""
Vehicle Detection Module using YOLOv8
"""

import cv2
import numpy as np
from ultralytics import YOLO
import torch
from typing import List, Tuple
import os
from pathlib import Path

class VehicleDetector:
    """Vehicle detection using YOLOv8 model"""
    
    # COCO vehicle class IDs
    VEHICLE_CLASSES = {
        2: 'car',
        3: 'motorcycle', 
        5: 'bus',
        7: 'truck'
    }
    
    def __init__(self, model_path: str = None, confidence_threshold: float = 0.5, 
                 device: str = None):
        """
        Initialize vehicle detector
        
        Args:
            model_path: Path to YOLOv8 model file
            confidence_threshold: Minimum confidence for detections
            device: Device to run inference on ('cpu', 'cuda', or None for auto)
        """
        self.confidence_threshold = confidence_threshold
        self.device = self._get_device(device)
        if self.device == 'cpu':
            try:
                num_threads = min(4, max(1, (os.cpu_count() or 4) // 2))
                torch.set_num_threads(num_threads)
            except Exception:
                pass
        self.model = self._load_model(model_path)
        
        print(f"Vehicle detector initialized on {self.device}")
    
    def _get_device(self, device: str = None) -> str:
        """Determine the best available device"""
        if device:
            return device
        elif torch.cuda.is_available():
            return 'cuda'
        elif hasattr(torch.backends, 'mps') and torch.backends.mps.is_available():
            return 'mps'  # Apple Silicon
        else:
            return 'cpu'
    
    def _load_model(self, model_path: str = None) -> YOLO:
        """Load YOLOv8 model"""
        try:
            if model_path and os.path.exists(model_path):
                print(f"Loading custom model from {model_path}")
                model = YOLO(model_path)
            else:
                # Try to load from models directory
                project_root = Path(__file__).parent.parent
                default_path = project_root / 'models' / 'yolov8n.pt'
                
                if default_path.exists():
                    print(f"Loading model from {default_path}")
                    model = YOLO(str(default_path))
                else:
                    # Download pre-trained model
                    print("Downloading YOLOv8 nano model...")
                    model = YOLO('yolov8n.pt')
                    
                    # Save to models directory
                    os.makedirs(project_root / 'models', exist_ok=True)
                    model.save(str(default_path))
            
            # Move model to device
            model.to(self.device)
            return model
            
        except Exception as e:
            print(f"Error loading model: {e}")
            # Fallback to nano model
            return YOLO('yolov8n.pt')
    
    def detect_vehicles(self, frame: np.ndarray) -> List[Tuple[int, int, int, int, float, str]]:
        """
        Detect vehicles in frame with fast filtered inference.
        
        Args:
            frame: Input image as numpy array
            
        Returns:
            List of detections as (x1, y1, x2, y2, confidence, vehicle_type)
        """
        if frame is None or frame.size == 0:
            return []

        try:
            # Run inference with hardware acceleration, imgsz=480 for 2x speedup on CPU, and class filtering
            # The tracker makes use of weak boxes to keep a track alive, but below 0.10 they
            # are noise: hundreds of them per frame only cost time in suppression and tracking.
            target_conf = max(0.10, min(0.30, float(self.confidence_threshold)))
            with torch.inference_mode():
                results = self.model(
                    frame,
                    conf=target_conf,
                    iou=0.45,
                    imgsz=480,
                    classes=list(self.VEHICLE_CLASSES.keys()),
                    # One box per vehicle: per-class suppression lets the same vehicle come
                    # back as both 'car' and 'truck', and each box becomes its own track.
                    agnostic_nms=True,
                    device=self.device,
                    verbose=False
                )
            
            detections = []
            for result in results:
                boxes = result.boxes
                if boxes is not None and len(boxes) > 0:
                    xyxy = boxes.xyxy.cpu().numpy()
                    confs = boxes.conf.cpu().numpy()
                    clss = boxes.cls.cpu().numpy().astype(int)

                    for (x1, y1, x2, y2), conf, cls_id in zip(xyxy, confs, clss):
                        if cls_id in self.VEHICLE_CLASSES and conf >= target_conf:
                            vehicle_type = self.VEHICLE_CLASSES[cls_id]
                            detections.append((
                                int(x1), int(y1), int(x2), int(y2),
                                float(conf), vehicle_type
                            ))
            
            return detections
            
        except Exception as e:
            print(f"Error in vehicle detection: {e}")
            return []
    
    def detect_and_annotate(self, frame: np.ndarray, 
                           show_confidence: bool = True) -> Tuple[np.ndarray, List]:
        """
        Detect vehicles and return annotated frame
        
        Args:
            frame: Input image
            show_confidence: Whether to show confidence scores
            
        Returns:
            Tuple of (annotated_frame, detections)
        """
        detections = self.detect_vehicles(frame)
        annotated_frame = frame.copy()
        
        for detection in detections:
            x1, y1, x2, y2, conf, vehicle_type = detection
            
            # Choose color based on vehicle type
            colors = {
                'car': (0, 255, 0),        # Green
                'motorcycle': (255, 0, 0),  # Blue
                'bus': (0, 0, 255),        # Red
                'truck': (255, 255, 0)     # Cyan
            }
            color = colors.get(vehicle_type, (255, 255, 255))
            
            # Draw bounding box
            cv2.rectangle(annotated_frame, (x1, y1), (x2, y2), color, 2)
            
            # Prepare label
            if show_confidence:
                label = f"{vehicle_type} {conf:.2f}"
            else:
                label = vehicle_type
            
            # Draw label background
            label_size = cv2.getTextSize(label, cv2.FONT_HERSHEY_SIMPLEX, 0.6, 2)[0]
            cv2.rectangle(annotated_frame, (x1, y1-30), (x1 + label_size[0], y1), color, -1)
            
            # Draw label text
            cv2.putText(annotated_frame, label, (x1, y1-10), 
                       cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 0, 0), 2)
        
        return annotated_frame, detections
    
    def set_confidence_threshold(self, threshold: float):
        """Update confidence threshold"""
        self.confidence_threshold = max(0.0, min(1.0, threshold))
        print(f"Confidence threshold updated to {self.confidence_threshold}")
    
    def get_model_info(self) -> dict:
        """Get model information"""
        return {
            'model_type': 'YOLOv8',
            'device': self.device,
            'confidence_threshold': self.confidence_threshold,
            'supported_classes': list(self.VEHICLE_CLASSES.values()),
            'model_loaded': self.model is not None
        }
    
    def benchmark_performance(self, frame: np.ndarray, iterations: int = 10) -> dict:
        """Benchmark detection performance"""
        import time
        
        times = []
        
        # Warm up
        for _ in range(3):
            self.detect_vehicles(frame)
        
        # Benchmark
        for _ in range(iterations):
            start_time = time.time()
            detections = self.detect_vehicles(frame)
            end_time = time.time()
            times.append(end_time - start_time)
        
        avg_time = np.mean(times)
        fps = 1.0 / avg_time if avg_time > 0 else 0
        
        return {
            'average_inference_time': avg_time,
            'fps': fps,
            'iterations': iterations,
            'device': self.device,
            'frame_size': frame.shape[:2]
        }

# Test function
def test_vehicle_detection():
    """Test vehicle detection with webcam"""
    import sys
    sys.path.append('..')
    from camera.webcam import WebcamCapture
    
    detector = VehicleDetector()
    camera = WebcamCapture()
    
    print("Testing vehicle detection...")
    print("Model info:", detector.get_model_info())
    
    frame_count = 0
    detection_count = 0
    
    try:
        while True:
            frame = camera.get_frame()
            if frame is not None:
                # Detect and annotate
                annotated_frame, detections = detector.detect_and_annotate(frame)
                
                frame_count += 1
                detection_count += len(detections)
                
                # Add stats to frame
                stats_text = f"Frames: {frame_count} | Detections: {detection_count}"
                cv2.putText(annotated_frame, stats_text, (10, 30), 
                           cv2.FONT_HERSHEY_SIMPLEX, 0.7, (255, 255, 255), 2)
                
                cv2.imshow('Sentrix Vehicle Detection Test', annotated_frame)
                
                if cv2.waitKey(1) & 0xFF == ord('q'):
                    break
                    
                # Benchmark every 100 frames
                if frame_count % 100 == 0:
                    perf = detector.benchmark_performance(frame)
                    print(f"Performance: {perf['fps']:.1f} FPS, "
                          f"{perf['average_inference_time']*1000:.1f}ms avg")
    
    except KeyboardInterrupt:
        pass
    
    finally:
        cv2.destroyAllWindows()
        camera.release()
        print(f"\nTest completed: {detection_count} vehicles detected in {frame_count} frames")

if __name__ == "__main__":
    test_vehicle_detection()