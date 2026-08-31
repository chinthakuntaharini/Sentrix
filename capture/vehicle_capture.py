"""
Vehicle Capture System

Captures clear images of vehicles when license plates are detected.
Avoids duplicate captures using intelligent vehicle tracking.
Includes AWS cloud processing for enhanced vehicle analysis.
"""

import os
import cv2
import numpy as np
import logging
import time
import uuid
from datetime import datetime
from typing import Dict, List, Tuple, Optional
from dataclasses import dataclass

# Import AWS processor (optional dependency)
try:
    from cloud.aws_vehicle_processor import AWSVehicleProcessor
    AWS_AVAILABLE = True
except ImportError:
    AWS_AVAILABLE = False
    AWSVehicleProcessor = None

logger = logging.getLogger(__name__)

@dataclass
class VehicleTracker:
    """Track a vehicle across frames to avoid duplicate captures."""
    vehicle_id: str
    first_seen_frame: int
    last_seen_frame: int
    bbox_history: List[Tuple[int, int, int, int]]  # (x1, y1, x2, y2) history
    best_detection: Optional[Dict] = None
    captured: bool = False
    capture_path: Optional[str] = None

class VehicleCaptureSystem:
    """
    Smart vehicle capture system that saves clear images when plates are detected.
    """
    
    def __init__(self, capture_dir: str = None, enable_aws_processing: bool = True):
        # Create local capture directory with better organization
        if capture_dir is None:
            timestamp = datetime.now().strftime("%Y%m%d")
            capture_dir = f"captured_vehicles/{timestamp}"
        
        self.capture_dir = os.path.abspath(capture_dir)  # Full local path
        self.vehicle_trackers: Dict[str, VehicleTracker] = {}
        self.frame_count = 0
        
        # Asynchronous Disk I/O executor to prevent thread freezing
        from concurrent.futures import ThreadPoolExecutor
        self._io_executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="SentrixCaptureIO")
        
        # AWS Cloud Processing
        self.enable_aws_processing = enable_aws_processing and AWS_AVAILABLE
        self.aws_processor = None
        
        if self.enable_aws_processing:
            try:
                self.aws_processor = AWSVehicleProcessor()
                if self.aws_processor.aws_available:
                    logger.info("AWS cloud processing enabled for enhanced vehicle analysis")
                else:
                    logger.info("AWS credentials not configured, using local-only mode")
                    self.enable_aws_processing = False
            except Exception as e:
                logger.warning(f"AWS processor initialization failed: {e}")
                self.enable_aws_processing = False
        
        # Tracking parameters - MORE AGGRESSIVE CAPTURE
        self.max_distance_threshold = 100  # Max pixels between same vehicle
        self.min_confidence_for_capture = 0.5  # Lower threshold for more captures
        self.min_plate_confidence = 0.3  # Lower threshold for plates
        self.tracker_timeout_frames = 50  # Shorter timeout for faster processing
        
        # Create local directory structure
        os.makedirs(self.capture_dir, exist_ok=True)
        os.makedirs(os.path.join(self.capture_dir, "with_plates"), exist_ok=True)
        os.makedirs(os.path.join(self.capture_dir, "no_plates"), exist_ok=True)
        os.makedirs(os.path.join(self.capture_dir, "all_vehicles"), exist_ok=True)  # New: all vehicles
        
        logger.info(f"LOCAL vehicle capture initialized: {self.capture_dir}")
        print(f"[CAPTURED] ALL VEHICLES will be captured locally to: {self.capture_dir}")
        print(f"[CAPTURED] Capture Mode: EVERY VEHICLE (plate detection not required)")
        
        if self.enable_aws_processing:
            print(f"   AWS Cloud Processing: ENABLED (enhanced vehicle analysis)")
        else:
            print(f"  AWS Cloud Processing: DISABLED (local-only mode)")
    
    def process_detections(self, frame: np.ndarray, detections: List[Dict]) -> List[str]:
        """
        Process vehicle detections and capture clear images when appropriate.
        
        Args:
            frame: Current video frame
            detections: List of detection records with vehicle and plate info
            
        Returns:
            List of paths to newly captured images
        """
        self.frame_count += 1
        captured_paths = []
        
        # Update existing trackers
        self._update_trackers()
        
        # Process each detection
        for detection in detections:
            if not self._should_process_detection(detection):
                continue
            
            # Find or create tracker for this vehicle
            tracker = self._find_or_create_tracker(detection)
            
            # Update tracker with current detection
            self._update_tracker(tracker, detection)
            
            # Check if we should capture this vehicle
            if self._should_capture_vehicle(tracker, detection):
                capture_path = self._capture_vehicle_image(frame, detection, tracker)
                if capture_path:
                    captured_paths.append(capture_path)
                    tracker.captured = True
                    tracker.capture_path = capture_path
                    logger.info(f"Vehicle captured: {capture_path}")
        
        return captured_paths
    
    def _should_process_detection(self, detection: Dict) -> bool:
        """Check if detection meets minimum requirements for processing."""
        bbox = detection.get('bbox', [])
        if len(bbox) != 4:
            return False
        
        vehicle_conf = detection.get('vehicle_confidence', 0)
        if vehicle_conf < self.min_confidence_for_capture:
            return False
        
        # Must have a reasonable vehicle size
        x1, y1, x2, y2 = bbox
        area = (x2 - x1) * (y2 - y1)
        if area < 5000:  # Minimum vehicle area
            return False
        
        return True
    
    def _find_or_create_tracker(self, detection: Dict) -> VehicleTracker:
        """Find existing tracker for vehicle or create new one."""
        bbox = detection['bbox']
        x1, y1, x2, y2 = bbox
        center_x = (x1 + x2) // 2
        center_y = (y1 + y2) // 2
        
        # Look for existing tracker with similar position
        for tracker in self.vehicle_trackers.values():
            if self._is_same_vehicle(tracker, center_x, center_y):
                return tracker
        
        # Create new tracker
        vehicle_id = str(uuid.uuid4())[:8]
        tracker = VehicleTracker(
            vehicle_id=vehicle_id,
            first_seen_frame=self.frame_count,
            last_seen_frame=self.frame_count,
            bbox_history=[bbox],
            captured=False
        )
        
        self.vehicle_trackers[vehicle_id] = tracker
        logger.debug(f"New vehicle tracker created: {vehicle_id}")
        return tracker
    
    def _is_same_vehicle(self, tracker: VehicleTracker, center_x: int, center_y: int) -> bool:
        """Check if current position matches existing tracker."""
        if not tracker.bbox_history:
            return False
        
        # Get last known position
        last_bbox = tracker.bbox_history[-1]
        last_center_x = (last_bbox[0] + last_bbox[2]) // 2
        last_center_y = (last_bbox[1] + last_bbox[3]) // 2
        
        # Calculate distance
        distance = np.sqrt((center_x - last_center_x) ** 2 + (center_y - last_center_y) ** 2)
        
        return distance < self.max_distance_threshold
    
    def _update_tracker(self, tracker: VehicleTracker, detection: Dict):
        """Update tracker with new detection information."""
        tracker.last_seen_frame = self.frame_count
        tracker.bbox_history.append(detection['bbox'])
        
        # Keep only recent history (last 10 positions)
        if len(tracker.bbox_history) > 10:
            tracker.bbox_history = tracker.bbox_history[-10:]
        
        # Update best detection if current is better
        if self._is_better_detection(tracker.best_detection, detection):
            tracker.best_detection = detection.copy()
    
    def _is_better_detection(self, current_best: Optional[Dict], new_detection: Dict) -> bool:
        """Determine if new detection is better than current best."""
        if current_best is None:
            return True
        
        # Prioritize detections with license plates
        current_has_plate = current_best.get('plate_number') is not None
        new_has_plate = new_detection.get('plate_number') is not None
        
        if new_has_plate and not current_has_plate:
            return True
        elif current_has_plate and not new_has_plate:
            return False
        
        # If both have plates, compare OCR confidence
        if current_has_plate and new_has_plate:
            current_plate_conf = current_best.get('plate_confidence', 0)
            new_plate_conf = new_detection.get('plate_confidence', 0)
            if new_plate_conf > current_plate_conf:
                return True
        
        # Compare vehicle confidence
        current_vehicle_conf = current_best.get('vehicle_confidence', 0)
        new_vehicle_conf = new_detection.get('vehicle_confidence', 0)
        
        return new_vehicle_conf > current_vehicle_conf
    
    def _should_capture_vehicle(self, tracker: VehicleTracker, detection: Dict) -> bool:
        """Determine if vehicle should be captured now - capture ALL vehicles once detected."""
        # Already captured this vehicle
        if tracker.captured:
            return False
        
        # Vehicle must be tracked for at least 2 frames (stability check)
        frames_tracked = self.frame_count - tracker.first_seen_frame
        if frames_tracked < 2:
            return False
        
        # Vehicle must meet minimum confidence threshold
        vehicle_confidence = detection.get('vehicle_confidence', 0)
        if vehicle_confidence < self.min_confidence_for_capture:
            return False
        
        # Capture ALL vehicles that meet basic criteria
        # No license plate detection required!
        return True
    
    def _capture_vehicle_image(self, frame: np.ndarray, detection: Dict, tracker: VehicleTracker) -> Optional[str]:
        """Capture and save vehicle image locally with metadata in optimized format."""
        try:
            bbox = detection['bbox']
            x1, y1, x2, y2 = bbox
            
            # Add smart padding around vehicle (adaptive based on vehicle size)
            h, w = frame.shape[:2]
            vehicle_w, vehicle_h = x2 - x1, y2 - y1
            padding = min(max(vehicle_w // 10, vehicle_h // 10, 20), 50)  # Adaptive padding
            
            x1 = max(0, x1 - padding)
            y1 = max(0, y1 - padding)
            x2 = min(w, x2 + padding)
            y2 = min(h, y2 + padding)
            
            # Extract vehicle image
            vehicle_image = frame[y1:y2, x1:x2]
            
            if vehicle_image.size == 0:
                return None
            
            # Create optimized filename with better structure
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")[:-3]  # Include milliseconds
            plate_number = detection.get('plate_number', '')
            vehicle_type = detection.get('vehicle_type', 'vehicle')
            confidence = detection.get('plate_confidence', 0)
            vehicle_conf = detection.get('vehicle_confidence', 0)
            
            # Improved filename format: YYYYMMDD_HHMMSS_mmm_TYPE_CONF_ID_PLATE
            base_filename_parts = [
                timestamp,
                vehicle_type,
                f"c{vehicle_conf*100:.0f}",  # Vehicle confidence as c85
                tracker.vehicle_id[:8]        # Short ID
            ]
            
            if plate_number and len(plate_number) >= 4:
                # Clean plate number for filename
                safe_plate = ''.join(c for c in plate_number if c.isalnum())
                base_filename_parts.append(f"p{safe_plate}")  # p for plate
                categorized_subdir = "with_plates"
                
                # Categorized filename: DATE_PLATE_TYPE_CONF_ID
                categorized_filename = f"{timestamp}_{safe_plate}_{vehicle_type}_c{confidence:.0f}_{tracker.vehicle_id[:8]}.jpg"
            else:
                base_filename_parts.append("noplate")
                categorized_subdir = "no_plates"
                categorized_filename = f"{timestamp}_{vehicle_type}_noplate_{tracker.vehicle_id[:8]}.jpg"
            
            # Create main filename
            base_filename = "_".join(base_filename_parts) + ".jpg"
            
            # File paths
            main_filepath = os.path.join(self.capture_dir, "all_vehicles", base_filename)
            categorized_filepath = os.path.join(self.capture_dir, categorized_subdir, categorized_filename)
            
            # Optimize image quality vs file size
            encode_params = [cv2.IMWRITE_JPEG_QUALITY, 85]  # Good quality, reasonable size
            
            # Dispatch disk write and metadata saving to background I/O executor
            def _async_save(v_img, det_copy, trk_id, frame_num, main_fp, cat_fp, enable_aws, aws_proc):
                try:
                    encode_params = [cv2.IMWRITE_JPEG_QUALITY, 85]
                    cv2.imwrite(main_fp, v_img, encode_params)
                    cv2.imwrite(cat_fp, v_img, encode_params)
                    
                    main_meta_fp = main_fp.replace('.jpg', '_info.json')
                    cat_meta_fp = cat_fp.replace('.jpg', '_info.json')
                    self._save_metadata_json(main_meta_fp, det_copy, tracker, main_fp)
                    self._save_metadata_json(cat_meta_fp, det_copy, tracker, cat_fp)

                    if enable_aws and aws_proc:
                        try:
                            aws_meta = {
                                'vehicle_id': trk_id,
                                'plate_number': det_copy.get('plate_number', ''),
                                'plate_confidence': det_copy.get('plate_confidence', 0),
                                'ocr_method': det_copy.get('ocr_method', 'unknown'),
                                'vehicle_type': det_copy.get('vehicle_type', 'vehicle'),
                                'vehicle_confidence': det_copy.get('vehicle_confidence', 0),
                                'color': det_copy.get('color'),
                                'make': det_copy.get('make'),
                                'model': det_copy.get('model'),
                                'bbox': det_copy.get('bbox', []),
                                'capture_time': datetime.now().isoformat(),
                                'frame_number': frame_num
                            }
                            enh = aws_proc.process_captured_image(main_fp, aws_meta)
                            if enh:
                                enh_fp = main_fp.replace('.jpg', '_aws_enhanced.json')
                                import json
                                with open(enh_fp, 'w', encoding='utf-8') as f:
                                    json.dump(enh, f, indent=2, default=str)
                        except Exception as e:
                            logger.warning(f"AWS processing failed for {os.path.basename(main_fp)}: {e}")
                except Exception as err:
                    logger.error(f"Async capture save error: {err}")

            if hasattr(self, '_io_executor') and self._io_executor:
                self._io_executor.submit(
                    _async_save,
                    vehicle_image.copy(),
                    detection.copy(),
                    tracker.vehicle_id,
                    self.frame_count,
                    main_filepath,
                    categorized_filepath,
                    self.enable_aws_processing,
                    self.aws_processor
                )
            else:
                _async_save(
                    vehicle_image,
                    detection,
                    tracker.vehicle_id,
                    self.frame_count,
                    main_filepath,
                    categorized_filepath,
                    self.enable_aws_processing,
                    self.aws_processor
                )

            return main_filepath
            
            # AWS Cloud Processing (if enabled)
            if self.enable_aws_processing and self.aws_processor:
                try:
                    # Prepare metadata for AWS processing
                    aws_metadata = {
                        'vehicle_id': tracker.vehicle_id,
                        'plate_number': plate_number,
                        'plate_confidence': detection.get('plate_confidence', 0),
                        'ocr_method': detection.get('ocr_method', 'unknown'),
                        'vehicle_type': detection.get('vehicle_type', 'vehicle'),
                        'vehicle_confidence': detection.get('vehicle_confidence', 0),
                        'color': detection.get('color'),
                        'make': detection.get('make'),
                        'model': detection.get('model'),
                        'bbox': detection.get('bbox', []),
                        'capture_time': datetime.now().isoformat(),
                        'frame_number': self.frame_count,
                        'tracking_duration': self.frame_count - tracker.first_seen_frame
                    }
                    
                    # Process with AWS (async/background)
                    enhanced_metadata = self.aws_processor.process_captured_image(
                        main_filepath, 
                        aws_metadata
                    )
                    
                    if enhanced_metadata:
                        # Save enhanced metadata locally as JSON
                        enhanced_metadata_path = main_filepath.replace('.jpg', '_aws_enhanced.json')
                        import json
                        with open(enhanced_metadata_path, 'w', encoding='utf-8') as f:
                            json.dump(enhanced_metadata, f, indent=2, default=str)
                        
                        logger.info(f"   AWS Enhanced: {filename} (Rekognition analysis complete)")
                        
                        # Extract AWS insights for logging
                        aws_colors = enhanced_metadata.get('aws_rekognition', {}).get('vehicle_details', {}).get('detected_colors', [])
                        aws_faces = enhanced_metadata.get('enhanced_details', {}).get('privacy_flags', {}).get('faces_detected', 0)
                        
                        if aws_colors:
                            best_color = max(aws_colors, key=lambda x: x['confidence'])
                            logger.info(f"  AWS Color: {best_color['color']} ({best_color['confidence']:.1f}%)")
                        
                        if aws_faces > 0:
                            logger.warning(f"  [WARN]  Privacy: {aws_faces} faces detected")
                    
                except Exception as e:
                    logger.warning(f"AWS processing failed for {filename}: {e}")
            
            return main_filepath
            
        except Exception as e:
            logger.error(f"Error capturing vehicle image locally: {e}")
            return None
    
    def _save_metadata_json(self, metadata_path: str, detection: Dict, tracker: VehicleTracker, image_path: str):
        """Save detection metadata as JSON for better parsing and processing."""
        try:
            import json
            
            metadata = {
                "capture_info": {
                    "timestamp": datetime.now().isoformat(),
                    "image_path": image_path,
                    "file_size_kb": round(os.path.getsize(image_path) / 1024, 1),
                    "vehicle_id": tracker.vehicle_id,
                    "frame_number": self.frame_count,
                    "tracking_duration_frames": self.frame_count - tracker.first_seen_frame
                },
                "vehicle_detection": {
                    "plate_number": detection.get('plate_number'),
                    "plate_confidence": round(detection.get('plate_confidence', 0), 3),
                    "ocr_method": detection.get('ocr_method'),
                    "vehicle_type": detection.get('vehicle_type'),
                    "vehicle_confidence": round(detection.get('vehicle_confidence', 0), 3),
                    "color": detection.get('color'),
                    "make": detection.get('make'),
                    "model": detection.get('model'),
                    "bounding_box": detection.get('bbox', [])
                },
                "storage_info": {
                    "storage_type": "LOCAL",
                    "directory": os.path.dirname(image_path),
                    "aws_processing_enabled": self.enable_aws_processing,
                    "capture_system_version": "2.0"
                }
            }
            
            with open(metadata_path, 'w', encoding='utf-8') as f:
                json.dump(metadata, f, indent=2)
                
        except Exception as e:
            logger.warning(f"Error saving JSON metadata: {e}")
            # Fallback to text format
            self._save_metadata_local(metadata_path.replace('.json', '.txt'), detection, tracker, image_path)
    
    def _save_metadata_local(self, metadata_path: str, detection: Dict, tracker: VehicleTracker, image_path: str):
        """Save detection metadata to local text file."""
        try:
            with open(metadata_path, 'w', encoding='utf-8') as f:
                f.write("SENTRIX VEHICLE CAPTURE - LOCAL STORAGE\n")
                f.write("=" * 45 + "\n")
                f.write(f"Capture Time: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n")
                f.write(f"Local Image Path: {image_path}\n")
                f.write(f"Vehicle ID: {tracker.vehicle_id}\n")
                f.write(f"Frame Number: {self.frame_count}\n")
                f.write(f"Tracking Duration: {self.frame_count - tracker.first_seen_frame} frames\n")
                f.write(f"\nVEHICLE DETECTION:\n")
                f.write(f"   License Plate: {detection.get('plate_number', 'Not Detected')}\n")
                f.write(f"   Plate Confidence: {detection.get('plate_confidence', 0):.1%}\n")
                f.write(f"   OCR Method: {detection.get('ocr_method', 'N/A')}\n")
                f.write(f"   Vehicle Type: {detection.get('vehicle_type', 'Unknown')}\n")
                f.write(f"   Vehicle Confidence: {detection.get('vehicle_confidence', 0):.1%}\n")
                f.write(f"   Color: {detection.get('color', 'Unknown')}\n")
                f.write(f"   Make: {detection.get('make', 'Unknown')}\n")
                f.write(f"   Model: {detection.get('model', 'Unknown')}\n")
                f.write(f"   Bounding Box: {detection.get('bbox', [])}\n")
                f.write(f"\nSTORAGE INFO:\n")
                f.write(f"   Storage Type: LOCAL (No Cloud Upload)\n")
                f.write(f"   Directory: {os.path.dirname(image_path)}\n")
                f.write(f"   File Size: {os.path.getsize(image_path) / 1024:.1f} KB\n")
                
        except Exception as e:
            logger.warning(f"Error saving local metadata: {e}")
    
    def _update_trackers(self):
        """Remove old trackers and update status."""
        # Remove trackers that haven't been seen recently
        expired_trackers = []
        for vehicle_id, tracker in self.vehicle_trackers.items():
            frames_since_seen = self.frame_count - tracker.last_seen_frame
            if frames_since_seen > self.tracker_timeout_frames:
                expired_trackers.append(vehicle_id)
        
        for vehicle_id in expired_trackers:
            tracker = self.vehicle_trackers.pop(vehicle_id)
            logger.debug(f"Tracker expired: {vehicle_id} (captured: {tracker.captured})")
    
    def get_capture_stats(self) -> Dict:
        """Get statistics about captured vehicles."""
        total_trackers = len(self.vehicle_trackers)
        captured_count = sum(1 for t in self.vehicle_trackers.values() if t.captured)
        
        stats = {
            'total_vehicles_tracked': total_trackers,
            'vehicles_captured': captured_count,
            'capture_rate': captured_count / max(1, total_trackers),
            'frames_processed': self.frame_count,
            'aws_processing_enabled': self.enable_aws_processing
        }
        
        # Add AWS stats if available
        if self.enable_aws_processing and self.aws_processor:
            aws_stats = self.aws_processor.get_processing_stats()
            stats['aws_stats'] = aws_stats
        
        return stats
    
    def reprocess_with_aws(self) -> Dict:
        """
        Reprocess all existing captured images with AWS analysis.
        
        Returns:
            Processing statistics
        """
        if not self.enable_aws_processing or not self.aws_processor:
            logger.warning("AWS processing not available for reprocessing")
            return {'error': 'AWS processing not available'}
        
        logger.info(f"Starting AWS reprocessing of existing images in: {self.capture_dir}")
        
        # Reprocess existing images
        stats = self.aws_processor.reprocess_existing_images(self.capture_dir)
        
        logger.info(f"AWS reprocessing complete: {stats}")
        return stats
    
    def query_vehicles_by_date(self, date: str) -> List[Dict]:
        """
        Query vehicles captured on a specific date from AWS DynamoDB.
        
        Args:
            date: Date in YYYY-MM-DD format
            
        Returns:
            List of vehicle records with enhanced metadata
        """
        if not self.enable_aws_processing or not self.aws_processor:
            logger.warning("AWS processing not available for querying")
            return []
        
        return self.aws_processor.query_vehicles_by_date(date)
    
    def get_aws_enhanced_metadata(self, image_path: str) -> Optional[Dict]:
        """
        Get AWS enhanced metadata for a specific image if it exists.
        
        Args:
            image_path: Path to the image file
            
        Returns:
            Enhanced metadata dictionary or None
        """
        enhanced_metadata_path = image_path.replace('.jpg', '_aws_enhanced.json')
        
        if os.path.exists(enhanced_metadata_path):
            try:
                import json
                with open(enhanced_metadata_path, 'r', encoding='utf-8') as f:
                    return json.load(f)
            except Exception as e:
                logger.error(f"Error reading enhanced metadata: {e}")
        
        return None
    
    def cleanup(self):
        """Cleanup resources."""
        stats = self.get_capture_stats()
        logger.info(f"Vehicle capture system cleanup: {stats}")
        self.vehicle_trackers.clear()


if __name__ == "__main__":
    # Test the capture system
    capture_system = VehicleCaptureSystem("test_captures")
    
    # Create dummy detections for testing
    test_detections = [
        {
            'bbox': [100, 100, 300, 200],
            'vehicle_confidence': 0.8,
            'vehicle_type': 'car',
            'plate_number': 'MH12AB1234',
            'plate_confidence': 0.9,
            'ocr_method': 'EasyOCR'
        }
    ]
    
    # Create dummy frame
    test_frame = np.ones((480, 640, 3), dtype=np.uint8) * 128
    
    # Test capture
    captured = capture_system.process_detections(test_frame, test_detections)
    print(f"Captured images: {captured}")
    
    stats = capture_system.get_capture_stats()
    print(f"Stats: {stats}")