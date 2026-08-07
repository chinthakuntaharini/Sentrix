"""
Detection Thread

Consumes frames from a queue, runs the full AI pipeline, persists results,
and emits signals back to the UI.
"""

import logging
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

        logger.info("DetectionThread created")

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

                    # 3. Plate detection
                    plate_region = None
                    if self.plate_detector:
                        try:
                            plate_region = self.plate_detector.detect_plate(crop)
                        except Exception as e:
                            logger.warning(f"Plate detection error: {e}")

                    if plate_region is not None and plate_region.size > 0:
                        # 4. OCR
                        plate_text, plate_conf = self._run_ocr(plate_region)
                        record['plate_number']     = plate_text
                        record['plate_confidence'] = plate_conf

                        # 5. Colour
                        if self.settings.get('color_detection_enabled', True):
                            try:
                                record['color'] = self.color_classifier.predict_color(crop)
                            except Exception as e:
                                logger.warning(f"Colour classification error: {e}")

                        # 6. Make/model
                        if self.settings.get('make_model_enabled', True):
                            try:
                                make, model = self.make_model_classifier.predict_make_model(crop)
                                record['make']  = make
                                record['model'] = model
                            except Exception as e:
                                logger.warning(f"Make/model classification error: {e}")

                        # 7. Save to DB
                        try:
                            detection_id = self.db_manager.save_detection(record)
                            record['detection_id'] = detection_id
                        except Exception as e:
                            logger.error(f"DB save error: {e}")
                            record['detection_id'] = str(uuid.uuid4())

                        # 8. Watchlist check
                        try:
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
                        except Exception as e:
                            logger.warning(f"Watchlist check error: {e}")

                        # 9. Legacy alerts
                        try:
                            legacy = self.alert_engine.check_alerts(record)
                            if legacy:
                                try:
                                    self.db_manager.save_alert(
                                        record['detection_id'],
                                        legacy.get('type', 'alert'),
                                        legacy.get('message', ''))
                                except Exception as e:
                                    logger.warning(f"Legacy alert save error: {e}")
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
        """Run OCR with exception handling; returns (text, confidence)."""
        try:
            if self.settings.get('ocr_enabled', True) and self.ocr_reader:
                text, conf = self.ocr_reader.extract_with_confidence(plate_region)
                if text:
                    return text, float(conf)
        except Exception as e:
            logger.warning(f"OCR error: {e}")
        return None, 0.0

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
                label  = f"{vtype} | {plate}"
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
