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

    # Internal queue capacity
    _QUEUE_MAXSIZE = 5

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

        # Frame queue — maxsize=5; oldest frame dropped when full
        self._frame_queue = queue.Queue(maxsize=self._QUEUE_MAXSIZE)

        # Stop control
        self._stop_event = threading.Event()
        self._is_running = False

        # Camera source string for record tagging (set by MainWindow)
        self.camera_source: str = "unknown"
        
        # Vehicle capture system
        self._init_vehicle_capture()

        logger.info("DetectionThread created")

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
        """Run the full pipeline on a single frame."""
        try:
            annotated = frame.copy()

            # 1. Vehicle detection
            vehicles = []
            if self.vehicle_detector:
                try:
                    vehicles = self.vehicle_detector.detect_vehicles(frame)
                except Exception as e:
                    logger.error(f"Vehicle detection error: {e}")

            # 2. Per-vehicle pipeline
            for vehicle in vehicles:
                try:
                    x1, y1, x2, y2, vconf, vtype = vehicle
                    crop = frame[y1:y2, x1:x2]
                    if crop is None or crop.size == 0:
                        continue

                    record = self._build_record(x1, y1, x2, y2, vconf, vtype)

                    # 3. Plate detection and OCR (Enhanced multi-method approach)
                    plate_text, plate_conf, ocr_method = None, 0.0, None
                    
                    # Skip OCR if vehicle region is too small (saves time)
                    vehicle_area = (x2 - x1) * (y2 - y1)
                    if vehicle_area < 2000:  # Reduced threshold for better coverage
                        logger.debug(f"Skipping OCR for small vehicle: {vehicle_area} pixels")
                        plate_text, plate_conf, ocr_method = None, 0.0, "skipped (small)"
                    else:
                        try:
                            # Method 1: Use YOLO plate detector first (if available)
                            yolo_plates_found = False
                            if hasattr(self, '_yolo_plate_detector') or True:  # Initialize on first use
                                if not hasattr(self, '_yolo_plate_detector'):
                                    from detection.yolo_plate_detector import YOLOPlateDetector
                                    self._yolo_plate_detector = YOLOPlateDetector(confidence_threshold=0.2)  # Lower threshold
                                    logger.info("YOLO plate detection system initialized")
                                
                                if self._yolo_plate_detector.is_available:
                                    yolo_plates = self._yolo_plate_detector.detect_all_plates(crop)
                                    
                                    for yolo_plate in yolo_plates[:3]:  # Try top 3 plates
                                        if yolo_plate.size > 0:
                                            h, w = yolo_plate.shape[:2]
                                            if h >= 15 and w >= 30:  # Reduced minimum size check
                                                plate_text, plate_conf, ocr_method = self._run_ocr(yolo_plate)
                                                if plate_text:
                                                    ocr_method = f"{ocr_method} (YOLO)"
                                                    yolo_plates_found = True
                                                    break
                            
                            # Method 2: Fallback to original plate detector (more aggressive)
                            if not yolo_plates_found and self.plate_detector:
                                # Try multiple detection methods
                                detection_attempts = []
                                
                                # Original single plate detection
                                plate_region = self.plate_detector.detect_plate(crop)
                                if plate_region is not None and plate_region.size > 0:
                                    detection_attempts.append(plate_region)
                                
                                # Multiple plates detection
                                if vehicle_area > 8000:  # For larger vehicles
                                    multiple_plates = self.plate_detector.detect_multiple_plates(crop)
                                    detection_attempts.extend(multiple_plates[:2])
                                
                                # Try OCR on each detected plate region
                                for plate_region in detection_attempts:
                                    if plate_region.size > 0:
                                        h, w = plate_region.shape[:2]
                                        if h >= 10 and w >= 20:  # Very generous minimum size
                                            # Enhance small plates
                                            if h < 40 or w < 80:
                                                scale = max(40/h, 80/w, 1.5)
                                                new_h, new_w = int(h * scale), int(w * scale)
                                                plate_region = cv2.resize(plate_region, (new_w, new_h), interpolation=cv2.INTER_CUBIC)
                                            
                                            plate_text, plate_conf, ocr_method = self._run_ocr(plate_region)
                                            if plate_text:  # Stop at first success
                                                break
                            
                            # Method 3: Direct OCR on whole vehicle crop (last resort)
                            if not plate_text and vehicle_area > 15000 and vconf > 0.6:
                                logger.debug("Trying direct OCR on whole vehicle crop")
                                plate_text, plate_conf, ocr_method = self._run_ocr(crop)
                                if plate_text:
                                    ocr_method = f"{ocr_method} (whole vehicle)"
                        
                        except Exception as e:
                            logger.warning(f"Enhanced plate detection error: {e}")
                            # Emergency fallback - try basic OCR on vehicle crop
                            if vconf > 0.7 and vehicle_area > 10000:
                                try:
                                    plate_text, plate_conf, ocr_method = self._run_ocr(crop)
                                    if plate_text:
                                        ocr_method = f"{ocr_method} (emergency)"
                                except Exception as e2:
                                    logger.warning(f"Emergency OCR error: {e2}")

                    # Update record with OCR results
                    record['plate_number']     = plate_text
                    record['plate_confidence'] = plate_conf
                    record['ocr_method']       = ocr_method

                    # 4. Always run other classifiers (they're fast)
                    if self.settings.get('color_detection_enabled', True):
                        try:
                            record['color'] = self.color_classifier.predict_color(crop)
                        except Exception as e:
                            logger.warning(f"Colour classification error: {e}")

                    # 5. Make/model
                    if self.settings.get('make_model_enabled', True):
                        try:
                            make, model = self.make_model_classifier.predict_make_model(crop)
                            record['make']  = make
                            record['model'] = model
                        except Exception as e:
                            logger.warning(f"Make/model classification error: {e}")

                    # 6. Vehicle capture (capture ALL vehicles locally - plate detection not required)
                    if self.vehicle_capture_system:
                        try:
                            # Capture every vehicle, regardless of plate detection
                            captured_paths = self.vehicle_capture_system.process_detections(frame, [record])
                            if captured_paths:
                                plate_info = f" [{plate_text}]" if plate_text else " [NO PLATE]"
                                logger.info(f"📸 VEHICLE CAPTURED:{plate_info} -> {os.path.basename(captured_paths[0])}")
                                print(f"🔵 Vehicle saved locally:{plate_info}")
                        except Exception as e:
                            logger.warning(f"Vehicle capture error: {e}")

                    # 7. Save to DB or handle offline mode
                    try:
                        if self.db_manager:
                            # Online mode - save to database
                            detection_id = self.db_manager.save_detection(record)
                            record['detection_id'] = detection_id
                        else:
                            # Offline mode - generate local ID and log detection
                            detection_id = str(uuid.uuid4())
                            record['detection_id'] = detection_id
                            logger.info(f"OFFLINE DETECTION: {record.get('plate_number', 'No Plate')} - "
                                       f"{record.get('vehicle_type', 'Unknown')} ({record.get('vehicle_confidence', 0):.1%}) - "
                                       f"Method: {record.get('ocr_method', 'N/A')}")
                    except Exception as e:
                        logger.error(f"DB save error: {e}")
                        record['detection_id'] = str(uuid.uuid4())

                    # 8. Watchlist check (skip if offline or no db)
                    try:
                        if self.db_manager:
                            watchlist = self.db_manager.get_watchlist()
                            hit = self.alert_engine.check_watchlist(record, watchlist)
                            if hit is not None:
                                record['watchlist_hit'] = True
                                self.watchlist_hit.emit(hit)
                                try:
                                    self.db_manager.save_alert(
                                        record['detection_id'], 'watchlist_hit', hit.get('message', ''))
                                except Exception as e:
                                    logger.warning(f"Alert save error: {e}")
                        else:
                            # Offline mode - skip watchlist check
                            logger.debug("Offline mode: skipping watchlist check")
                    except Exception as e:
                        logger.warning(f"Watchlist check error: {e}")

                    # 9. Legacy alerts (skip if offline)
                    try:
                        if self.db_manager:
                            legacy = self.alert_engine.check_alerts(record)
                            if legacy:
                                try:
                                    self.db_manager.save_alert(
                                        record['detection_id'],
                                        legacy.get('type', 'alert'),
                                        legacy.get('message', ''))
                                except Exception as e:
                                    logger.warning(f"Legacy alert save error: {e}")
                        else:
                            # Offline mode - skip legacy alerts
                            logger.debug("Offline mode: skipping legacy alerts")
                    except Exception as e:
                        logger.warning(f"Legacy alert check error: {e}")

                    # 10. Emit detection
                    self.detection_saved.emit(record)

                    # 11. Draw overlay
                    annotated = self._draw_overlay(annotated, record)

                except Exception as e:
                    logger.error(f"Per-vehicle pipeline error: {e}", exc_info=True)

            # 12. Emit annotated frame
            self.annotated_frame_ready.emit(annotated)

        except Exception as e:
            logger.error(f"_process_frame error: {e}", exc_info=True)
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
    
    def _preprocess_plate_for_ocr(self, plate_region: np.ndarray) -> np.ndarray:
        """Preprocess license plate image for better OCR accuracy."""
        try:
            # Convert to grayscale
            if len(plate_region.shape) == 3:
                gray = cv2.cvtColor(plate_region, cv2.COLOR_BGR2GRAY)
            else:
                gray = plate_region.copy()
            
            # Resize if too small (minimum 60x120)
            h, w = gray.shape
            if h < 60 or w < 120:
                scale = max(60/h, 120/w, 2.0)
                new_h, new_w = int(h * scale), int(w * scale)
                gray = cv2.resize(gray, (new_w, new_h), interpolation=cv2.INTER_CUBIC)
            
            # Improve contrast
            clahe = cv2.createCLAHE(clipLimit=3.0, tileGridSize=(8,8))
            enhanced = clahe.apply(gray)
            
            # Apply threshold to make text clearer
            _, thresh = cv2.threshold(enhanced, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
            
            return thresh
            
        except Exception as e:
            logger.warning(f"Plate preprocessing error: {e}")
            return plate_region

    def _draw_overlay(self, frame: np.ndarray, record: Dict[str, Any]) -> np.ndarray:
        """Draw bounding box and label on frame."""
        try:
            overlay_mode = self.settings.get('overlay_mode', 'boxes')
            if overlay_mode == 'off':
                return frame

            x1, y1, x2, y2 = record.get('bbox', [0, 0, 0, 0])

            # Colour: red for watchlist hit, green otherwise
            colour = (0, 0, 255) if record.get('watchlist_hit') else (0, 255, 0)

            cv2.rectangle(frame, (x1, y1), (x2, y2), colour, 2)

            if overlay_mode == 'boxes':
                plate  = record.get('plate_number') or 'No plate'
                vtype  = record.get('vehicle_type', '')
                method = record.get('ocr_method', '')
                
                label  = f"{vtype} | {plate}"
                if method == "Azure OCR":
                    label += " | 🥇AZ"      # Azure indicator (best)
                elif method == "OCR.Space":
                    label += " | 🚀OS"     # OCR.Space indicator (easy)
                elif method == "Google Vision":
                    label += " | 🌟GV"     # Google Vision indicator
                elif method == "Hugging Face":
                    label += " | 🤗HF"     # Hugging Face indicator (free)
                elif method == "PaddleOCR":
                    label += " | 🏓PO"     # PaddleOCR indicator (offline)
                elif method == "EasyOCR":
                    label += " | 📖EO"     # EasyOCR indicator (fallback)
                    
                if record.get('color'):
                    label += f" | {record['color']}"

                label_size, _ = cv2.getTextSize(label, cv2.FONT_HERSHEY_SIMPLEX, 0.5, 1)
                lw, lh = label_size
                cv2.rectangle(frame, (x1, y1 - lh - 8), (x1 + lw + 4, y1), colour, -1)
                cv2.putText(frame, label, (x1 + 2, y1 - 4),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 0, 0), 1)
        except Exception as e:
            logger.warning(f"Overlay draw error: {e}")
        return frame
