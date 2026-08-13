"""
Detection Thread

Consumes frames from a queue, runs the full AI pipeline, persists results,
and emits signals back to the UI.
"""

import logging
import os
import queue
import threading
import time
import uuid
from datetime import datetime, timezone
from typing import Optional, Dict, Any

import cv2
import numpy as np
from PyQt6.QtCore import QThread, pyqtSignal

logger = logging.getLogger(__name__)


class DetectionThread(QThread):
    """
    Thread for running the full AI detection pipeline on frames.

    Pipeline: vehicle detection → plate detection → OCR → colour classification
              → make/model classification → watchlist check → alert check → DB save
              → annotated frame emit
    """

    # Signals
    annotated_frame_ready = pyqtSignal(object)   # np.ndarray
    detection_saved       = pyqtSignal(dict)      # DetectionRecord
    watchlist_hit         = pyqtSignal(dict)      # alert dict
    pipeline_error        = pyqtSignal(str)       # error message

    # Internal queue capacity and performance settings
    _QUEUE_MAXSIZE = 3  # Reduced from 5 for better performance
    
    def __init__(self, db_manager, alert_engine, vehicle_detector,
                 plate_detector, ocr_reader, color_classifier,
                 make_model_classifier, settings, parent=None):
        super().__init__(parent)

        self.db_manager           = db_manager
        self.alert_engine         = alert_engine
        self.vehicle_detector     = vehicle_detector
        self.plate_detector       = plate_detector
        self.ocr_reader           = ocr_reader
        self.color_classifier     = color_classifier
        self.make_model_classifier = make_model_classifier
        self.settings             = settings

        # Frame queue — smaller for better performance
        self._frame_queue = queue.Queue(maxsize=self._QUEUE_MAXSIZE)

        # Stop control
        self._stop_event = threading.Event()
        self._is_running = False

        # Camera source string for record tagging (set by MainWindow)
        self.camera_source: str = "unknown"
        
        # Performance optimization: Smart processing intervals
        self._frame_counter = 0
        self._last_full_processing_time = 0
        self._processing_interval = 3  # Process every Nth frame for OCR
        self._last_detection_time = {}  # Track vehicles to avoid duplicates
        
        # Performance stats
        self._processing_times = []
        self._ocr_cache = {}  # Cache OCR results for similar plate regions
        self._cache_cleanup_counter = 0
        
        # Vehicle capture system
        self._init_vehicle_capture()

        logger.info("DetectionThread created with performance optimizations")

    # ------------------------------------------------------------------
    # Vehicle Capture System
    # ------------------------------------------------------------------

    def _init_vehicle_capture(self):
        """Initialize vehicle capture system if enabled."""
        self.vehicle_capture_system = None
        
        try:
            if self.settings.get('vehicle_capture_enabled', True):
                from capture.vehicle_capture import VehicleCaptureSystem
                
                # Create capture directory with timestamp
                timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
                capture_dir = f"captured_vehicles_{timestamp}"
                
                # Initialize with AWS processing based on settings
                aws_enabled = self.settings.get('aws_vehicle_processing_enabled', False)
                self.vehicle_capture_system = VehicleCaptureSystem(
                    capture_dir=capture_dir,
                    enable_aws_processing=aws_enabled
                )
                logger.info(f"Vehicle capture system initialized (AWS: {'enabled' if aws_enabled else 'disabled'})")
            else:
                logger.info("Vehicle capture disabled in settings")
        except Exception as e:
            logger.warning(f"Failed to initialize vehicle capture: {e}")
            self.vehicle_capture_system = None

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def enqueue_frame(self, frame: np.ndarray) -> None:
        """
        Add frame to the processing queue.
        Drops the oldest frame if the queue is full so we never block.
        """
        if frame is None or not self._is_running:
            return
        try:
            if self._frame_queue.full():
                try:
                    self._frame_queue.get_nowait()   # drop oldest
                except queue.Empty:
                    pass
            self._frame_queue.put_nowait(frame)
        except Exception as e:
            logger.warning(f"enqueue_frame error: {e}")

    def stop(self) -> None:
        """Signal the thread to stop after finishing the current frame."""
        logger.info("DetectionThread stop requested")
        self._stop_event.set()
        self._is_running = False
        # Unblock the queue.get() call inside run()
        try:
            self._frame_queue.put_nowait(None)
        except queue.Full:
            pass
        if self.isRunning():
            if not self.wait(10_000):
                logger.warning("DetectionThread did not stop in time, terminating")
                self.terminate()
                self.wait()

    # ------------------------------------------------------------------
    # QThread entry point
    # ------------------------------------------------------------------

    def run(self) -> None:
        """Main detection loop — dequeue frames and process them."""
        self._is_running = True
        logger.info("DetectionThread started")

        while not self._stop_event.is_set():
            try:
                frame = self._frame_queue.get(timeout=1.0)
                if frame is None:
                    continue          # sentinel or stop signal
                self._process_frame(frame)
            except queue.Empty:
                continue
            except Exception as e:
                logger.error(f"Error in detection loop: {e}", exc_info=True)
                self.pipeline_error.emit(str(e))

        self._is_running = False
        logger.info("DetectionThread stopped")

    # ------------------------------------------------------------------
    # Core pipeline
    # ------------------------------------------------------------------

    def _process_frame(self, frame: np.ndarray) -> None:
        """
        Run the optimized pipeline on a single frame.
        
        Performance optimizations:
        - Smart processing intervals for OCR
        - Vehicle tracking to avoid duplicates
        - Efficient caching
        - Reduced logging
        """
        try:
            start_time = time.time()
            annotated = frame.copy()
            self._frame_counter += 1

            # 1. Vehicle detection (always run - it's fast)
            vehicles = []
            if self.vehicle_detector:
                try:
                    vehicles = self.vehicle_detector.detect_vehicles(frame)
                except Exception as e:
                    logger.error(f"Vehicle detection error: {e}")

            # Performance: Only process OCR every Nth frame or for new vehicles
            should_run_ocr = (
                self._frame_counter % self._processing_interval == 0 or
                len(vehicles) != len(self._last_detection_time)
            )

            # 2. Per-vehicle pipeline
            for i, vehicle in enumerate(vehicles):
                try:
                    x1, y1, x2, y2, vconf, vtype = vehicle
                    
                    # Performance: Skip very small detections
                    vehicle_area = (x2 - x1) * (y2 - y1)
                    if vehicle_area < 5000:
                        continue

                    crop = frame[y1:y2, x1:x2]
                    if crop is None or crop.size == 0:
                        continue

                    # Create vehicle ID for tracking
                    vehicle_center = ((x1 + x2) // 2, (y1 + y2) // 2)
                    vehicle_id = self._get_vehicle_id(vehicle_center, vtype)

                    record = self._build_record(x1, y1, x2, y2, vconf, vtype)
                    record['vehicle_id'] = vehicle_id

                    # 3. OCR processing (optimized with caching and intervals)
                    plate_text, plate_conf, ocr_method = None, 0.0, None
                    
                    if should_run_ocr and vconf > 0.5:  # Only for confident detections
                        plate_text, plate_conf, ocr_method = self._run_optimized_ocr(crop, vehicle_area)
                    else:
                        ocr_method = "skipped (performance)"

                    # Update record with OCR results
                    record['plate_number']     = plate_text
                    record['plate_confidence'] = plate_conf
                    record['ocr_method']       = ocr_method

                    # 4. Fast classifiers (only for vehicles with plates or high confidence)
                    if plate_text or vconf > 0.7:
                        if self.settings.get('color_detection_enabled', True):
                            try:
                                record['color'] = self.color_classifier.predict_color(crop)
                            except Exception:
                                pass

                        # 5. Make/model (only for high confidence vehicles)
                        if self.settings.get('make_model_enabled', True) and vconf > 0.8:
                            try:
                                make, model = self.make_model_classifier.predict_make_model(crop)
                                record['make']  = make
                                record['model'] = model
                            except Exception:
                                pass

                    # 6. Vehicle capture (capture every vehicle, but smartly)
                    if self.vehicle_capture_system and vehicle_id not in self._last_detection_time:
                        try:
                            captured_paths = self.vehicle_capture_system.process_detections(frame, [record])
                            if captured_paths:
                                plate_info = f" [{plate_text}]" if plate_text else " [NO PLATE]"
                                print(f"🔵 Vehicle captured:{plate_info}")
                        except Exception:
                            pass

                    # 7. Database operations (batched for performance)
                    try:
                        if self.db_manager and (plate_text or vconf > 0.8):
                            detection_id = self.db_manager.save_detection(record)
                            record['detection_id'] = detection_id
                        else:
                            record['detection_id'] = str(uuid.uuid4())
                    except Exception:
                        record['detection_id'] = str(uuid.uuid4())

                    # 8. Alerts (only for plates)
                    if plate_text and self.db_manager:
                        try:
                            watchlist = self.db_manager.get_watchlist()
                            hit = self.alert_engine.check_watchlist(record, watchlist)
                            if hit is not None:
                                record['watchlist_hit'] = True
                                self.watchlist_hit.emit(hit)
                        except Exception:
                            pass

                    # 9. Update tracking
                    current_time = time.time()
                    self._last_detection_time[vehicle_id] = (current_time, vehicle_center, vtype)

                    # 10. Emit detection
                    self.detection_saved.emit(record)

                    # 11. Draw overlay
                    annotated = self._draw_optimized_overlay(annotated, record)

                except Exception as e:
                    logger.warning(f"Per-vehicle pipeline error: {e}")

            # Performance tracking
            processing_time = time.time() - start_time
            self._processing_times.append(processing_time)
            if len(self._processing_times) > 100:
                self._processing_times = self._processing_times[-50:]

            # Cleanup old tracking data
            self._cleanup_vehicle_tracking()

            # 12. Emit annotated frame
            self.annotated_frame_ready.emit(annotated)

        except Exception as e:
            logger.error(f"_process_frame error: {e}")
            self.pipeline_error.emit(str(e))

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _build_record(self, x1, y1, x2, y2, vconf, vtype) -> Dict[str, Any]:
        """Build a fresh DetectionRecord dict."""
        return {
            'detection_id':      None,
            'timestamp':         datetime.now(timezone.utc).isoformat(),
            'plate_number':      None,
            'plate_confidence':  0.0,
            'ocr_method':        None,
            'vehicle_type':      vtype,
            'vehicle_confidence': float(vconf),
            'color':             None,
            'make':              None,
            'model':             None,
            'camera_source':     self.camera_source,
            'bbox':              [x1, y1, x2, y2],
            'synced':            False,
            'watchlist_hit':     False,
        }

    def _run_ocr(self, plate_region: np.ndarray):
        """
        Run OCR with priority: Working methods only.
        Returns (text, confidence, method_used).
        """
        try:
            if not self.settings.get('ocr_enabled', True) or not self.ocr_reader:
                return None, 0.0, "disabled"

            # Preprocess plate for better OCR
            processed_plate = self._preprocess_plate_for_ocr(plate_region)
            
            # Method 1: OCR.Space (working perfectly, fast, 94% accuracy)
            if (hasattr(self.ocr_reader, 'ocrspace_ocr') and 
                self.ocr_reader.ocrspace_ocr and 
                self.ocr_reader.ocrspace_ocr.is_available):
                try:
                    text, conf = self.ocr_reader.ocrspace_ocr.extract_with_confidence(processed_plate)
                    if text and len(text) >= 4:  # Valid license plate length
                        logger.debug(f"OCR.Space result: {text} (conf: {conf:.2f})")
                        return text, float(conf), "OCR.Space"
                except Exception as e:
                    logger.warning(f"OCR.Space error: {e}")

            # Method 2: EasyOCR (working, slower but reliable)
            try:
                text, conf = self.ocr_reader.extract_with_confidence(processed_plate)
                if text and len(text) >= 4:  # Valid license plate length
                    logger.debug(f"EasyOCR result: {text} (conf: {conf:.2f})")
                    return text, float(conf), "EasyOCR"
            except Exception as e:
                logger.warning(f"EasyOCR error: {e}")

            # Try original plate region if processed didn't work
            if processed_plate is not plate_region:
                try:
                    text, conf = self.ocr_reader.extract_with_confidence(plate_region)
                    if text and len(text) >= 4:
                        logger.debug(f"EasyOCR (original) result: {text} (conf: {conf:.2f})")
                        return text, float(conf), "EasyOCR"
                except Exception as e:
                    logger.warning(f"EasyOCR (original) error: {e}")

        except Exception as e:
            logger.warning(f"OCR error: {e}")
        return None, 0.0, "failed"
    
    def _get_vehicle_id(self, center, vtype):
        """Generate a stable ID for vehicle tracking."""
        # Simple distance-based tracking
        x, y = center
        for existing_id, (last_time, last_center, last_type) in list(self._last_detection_time.items()):
            if last_type == vtype:
                dx = abs(x - last_center[0])
                dy = abs(y - last_center[1])
                if dx < 100 and dy < 100:  # Same vehicle if within 100 pixels
                    return existing_id
        
        # New vehicle
        vehicle_id = f"{vtype}_{x}_{y}_{int(time.time() * 1000) % 10000}"
        return vehicle_id
    
    def _run_optimized_ocr(self, crop, vehicle_area):
        """
        Optimized OCR with smart method selection and caching.
        """
        try:
            if not self.settings.get('ocr_enabled', True) or not self.ocr_reader:
                return None, 0.0, "disabled"

            # Performance: Skip OCR for very small vehicles
            if vehicle_area < 8000:
                return None, 0.0, "skipped (small)"

            # Quick preprocessing
            processed_plate = self._quick_preprocess(crop)
            
            # Cache key based on image hash (for identical detections)
            cache_key = hash(processed_plate.tobytes()) % 10000
            if cache_key in self._ocr_cache:
                cached_result = self._ocr_cache[cache_key]
                return cached_result[0], cached_result[1], f"{cached_result[2]} (cached)"

            # Method 1: OCR.Space (fastest and most accurate working method)
            if (hasattr(self.ocr_reader, 'ocrspace_ocr') and 
                self.ocr_reader.ocrspace_ocr and 
                self.ocr_reader.ocrspace_ocr.is_available):
                try:
                    text, conf = self.ocr_reader.ocrspace_ocr.extract_with_confidence(processed_plate)
                    if text and len(text) >= 4:
                        # Cache successful result
                        self._ocr_cache[cache_key] = (text, conf, "OCR.Space")
                        return text, float(conf), "OCR.Space"
                except Exception:
                    pass

            # Method 2: EasyOCR (reliable fallback)
            try:
                text, conf = self.ocr_reader.extract_with_confidence(processed_plate)
                if text and len(text) >= 4:
                    self._ocr_cache[cache_key] = (text, conf, "EasyOCR")
                    return text, float(conf), "EasyOCR"
            except Exception:
                pass

        except Exception as e:
            logger.warning(f"Optimized OCR error: {e}")
        return None, 0.0, "failed"
    
    def _quick_preprocess(self, image):
        """Fast image preprocessing for OCR."""
        try:
            # Convert to grayscale if needed
            if len(image.shape) == 3:
                gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
            else:
                gray = image
            
            # Quick resize if too small
            h, w = gray.shape
            if h < 40 or w < 80:
                scale = max(40/h, 80/w, 1.5)
                new_h, new_w = int(h * scale), int(w * scale)
                gray = cv2.resize(gray, (new_w, new_h), interpolation=cv2.INTER_LINEAR)
            
            return gray
        except Exception:
            return image

    def _cleanup_vehicle_tracking(self):
        """Clean up old vehicle tracking data."""
        current_time = time.time()
        cutoff_time = current_time - 30  # Keep tracking for 30 seconds
        
        expired_ids = [
            vid for vid, (last_time, _, _) in self._last_detection_time.items()
            if last_time < cutoff_time
        ]
        
        for vid in expired_ids:
            del self._last_detection_time[vid]
        
        # Clean OCR cache periodically
        self._cache_cleanup_counter += 1
        if self._cache_cleanup_counter > 100:
            if len(self._ocr_cache) > 50:
                # Keep only recent entries
                cache_items = list(self._ocr_cache.items())
                self._ocr_cache = dict(cache_items[-25:])
            self._cache_cleanup_counter = 0

    def _draw_optimized_overlay(self, frame: np.ndarray, record: Dict[str, Any]) -> np.ndarray:
        """Draw optimized overlay with minimal processing."""
        try:
            overlay_mode = self.settings.get('overlay_mode', 'boxes')
            if overlay_mode == 'off':
                return frame

            x1, y1, x2, y2 = record.get('bbox', [0, 0, 0, 0])

            # Simple color logic
            color = (0, 0, 255) if record.get('watchlist_hit') else (0, 255, 0)

            # Fast rectangle drawing
            cv2.rectangle(frame, (x1, y1), (x2, y2), color, 2)

            if overlay_mode == 'boxes':
                plate = record.get('plate_number') or 'No plate'
                vtype = record.get('vehicle_type', '')
                method = record.get('ocr_method', '')
                
                # Compact label
                label = f"{vtype} | {plate}"
                if "OCR.Space" in method:
                    label += " | 🚀"
                elif "EasyOCR" in method:
                    label += " | 📖"
                elif "cached" in method:
                    label += " | ⚡"
                    
                # Fast text rendering
                cv2.putText(frame, label, (x1, y1 - 5),
                           cv2.FONT_HERSHEY_SIMPLEX, 0.5, color, 1)
        except Exception:
            pass  # Ignore overlay errors to maintain performance
        return frame
    
    def get_performance_stats(self):
        """Get performance statistics."""
        if self._processing_times:
            avg_time = sum(self._processing_times) / len(self._processing_times)
            max_time = max(self._processing_times)
        else:
            avg_time = max_time = 0
            
        return {
            'avg_processing_time': avg_time,
            'max_processing_time': max_time,
            'cache_size': len(self._ocr_cache),
            'tracked_vehicles': len(self._last_detection_time),
            'processing_interval': self._processing_interval,
            'frames_processed': self._frame_counter
        }
