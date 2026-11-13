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
import re
from collections import Counter, defaultdict
from datetime import datetime, timezone
from typing import Optional, Dict, Any, Tuple, List

import cv2
import numpy as np
from PyQt6.QtCore import QThread, pyqtSignal

logger = logging.getLogger(__name__)


class DetectionThread(QThread):
    """
    Thread for running the full AI detection pipeline on frames.

    Pipeline: vehicle detection -> plate detection -> OCR -> colour classification
              -> make/model classification -> watchlist check -> alert check -> DB save
    """

    # Signals
    annotated_frame_ready = pyqtSignal(object)   # np.ndarray
    detections_updated    = pyqtSignal(list)     # list of active detection dicts
    detection_saved       = pyqtSignal(dict)      # DetectionRecord
    watchlist_hit         = pyqtSignal(dict)      # alert dict
    pipeline_error        = pyqtSignal(str)       # error message

    # Internal queue capacity and performance settings
    _QUEUE_MAXSIZE = 2  # Keep low to always process latest frames
    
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

        # Frame queue -- non-blocking
        self._frame_queue = queue.Queue(maxsize=self._QUEUE_MAXSIZE)

        # Stop control
        self._stop_event = threading.Event()
        self._is_running = False

        # Camera source string for record tagging (set by MainWindow)
        self.camera_source: str = "unknown"
        
        # Performance optimization: Smart processing intervals
        self._frame_counter = 0
        self._last_full_processing_time = 0
        self._processing_interval = 2  # Responsive interval
        self._last_detection_time = {}  # Track vehicles to avoid duplicates
        self._vehicle_plate_history: Dict[str, Dict[str, Any]] = {}  # Track best recognized plate per vehicle
        self._temporal_buffers: Dict[str, Dict[str, Any]] = {}  # Multi-frame temporal consensus buffer
        
        # Performance stats
        self._processing_times = []
        self._ocr_cache = {}  # Cache OCR results for similar plate regions
        self._cache_cleanup_counter = 0
        
        # Vehicle capture system
        self._init_vehicle_capture()

        logger.info("DetectionThread initialized with multi-frame temporal consensus engine")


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
        """Main detection loop -- dequeue frames and process them."""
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
        Run the optimized AI pipeline on a single frame.
        """
        try:
            start_time = time.time()
            annotated = frame.copy()
            self._frame_counter += 1
            active_overlays = []

            # 1. Vehicle detection
            raw_vehicles = []
            if self.vehicle_detector:
                try:
                    raw_vehicles = self.vehicle_detector.detect_vehicles(frame)
                except Exception as e:
                    logger.error(f"Vehicle detection error: {e}")

            # 2. Strict 1-to-1 Vehicle Tracking (Prevents two cars from sharing the same ID/plate)
            tracked_vehicles = self._track_vehicles_in_frame(raw_vehicles)

            should_run_ocr = (
                self._frame_counter % self._processing_interval == 0 or
                len(tracked_vehicles) != len(self._last_detection_time)
            )

            # 3. Per-vehicle pipeline
            for vehicle_id, vehicle in tracked_vehicles:
                try:
                    x1, y1, x2, y2, vconf, vtype = vehicle
                    
                    # Accept smaller/distant moving vehicles (min area 1200)
                    vehicle_area = (x2 - x1) * (y2 - y1)
                    if vehicle_area < 1200:
                        continue

                    crop = frame[y1:y2, x1:x2]
                    if crop is None or crop.size == 0:
                        continue

                    # Measure crop sharpness for best snapshot selection
                    gray_crop = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY) if len(crop.shape) == 3 else crop
                    sharpness = float(cv2.Laplacian(gray_crop, cv2.CV_64F).var())

                    vehicle_center = ((x1 + x2) // 2, (y1 + y2) // 2)

                    record = self._build_record(x1, y1, x2, y2, vconf, vtype)
                    record['vehicle_id'] = vehicle_id

                    # Initialize or update temporal buffer for this vehicle
                    if vehicle_id not in self._temporal_buffers:
                        self._temporal_buffers[vehicle_id] = {
                            'readings': [],
                            'best_crop': crop.copy(),
                            'best_frame': frame.copy(),
                            'max_sharpness': sharpness,
                            'max_area': vehicle_area,
                            'first_seen': time.time(),
                            'last_seen': time.time(),
                            'saved_to_db': False,
                            'vtype': vtype,
                            'consensus_plate': None,
                            'consensus_conf': 0.0,
                            'ocr_passes': 0,
                            'color': None,
                            'make': None,
                            'model': None
                        }
                    
                    t_buf = self._temporal_buffers[vehicle_id]
                    t_buf['last_seen'] = time.time()
                    
                    is_significantly_closer = (vehicle_area > t_buf.get('max_area', 0) * 1.30)
                    is_significantly_sharper = (sharpness > t_buf.get('max_sharpness', 0) * 1.30)

                    if vehicle_area > t_buf.get('max_area', 0):
                        t_buf['max_area'] = vehicle_area
                    if sharpness > t_buf['max_sharpness']:
                        t_buf['max_sharpness'] = sharpness
                        t_buf['best_crop'] = crop.copy()
                        t_buf['best_frame'] = frame.copy()

                    # 3. Smart Multi-frame OCR accumulation:
                    # Run OCR on newly seen vehicles and re-trigger when approaching closer/sharper
                    has_strong_plate = bool(t_buf['consensus_plate'] and t_buf['consensus_conf'] >= 0.65)
                    should_run_vehicle_ocr = (
                        (not has_strong_plate and t_buf['ocr_passes'] < 6) or
                        (not has_strong_plate and (is_significantly_closer or is_significantly_sharper))
                    )

                    if should_run_vehicle_ocr and vconf > 0.30:
                        t_buf['ocr_passes'] += 1
                        raw_text, ocr_conf, ocr_method = self._run_optimized_ocr(crop, vehicle_area)
                        if raw_text and len(raw_text) >= 4 and ocr_conf >= 0.20:
                            t_buf['readings'].append((raw_text, ocr_conf, sharpness))
                            
                            # Run Multi-Frame Consensus Voting across accumulated readings
                            cons_plate, cons_conf = self._compute_temporal_consensus(t_buf['readings'])
                            if cons_plate:
                                t_buf['consensus_plate'] = cons_plate
                                t_buf['consensus_conf'] = max(cons_conf, t_buf['consensus_conf'])

                    plate_text = t_buf['consensus_plate']
                    plate_conf = t_buf['consensus_conf']
                    ocr_method = "Temporal Consensus" if len(t_buf['readings']) > 1 else "EasyOCR"

                    # Update record with verified OCR results
                    record['plate_number']     = plate_text
                    record['plate_confidence'] = plate_conf
                    record['ocr_method']       = ocr_method if plate_text else "none"

                    # 4. Fast classifiers (Computed once per tracked vehicle)
                    if (plate_text or vconf > 0.60):
                        if self.settings.get('color_detection_enabled', True):
                            if t_buf['color'] is None and self.color_classifier:
                                try:
                                    t_buf['color'] = self.color_classifier.predict_color(crop)
                                except Exception:
                                    t_buf['color'] = "unknown"
                            record['color'] = t_buf['color']

                        # 5. Make/model (Computed once per tracked vehicle)
                        if self.settings.get('make_model_enabled', True) and vconf > 0.70:
                            if t_buf['make'] is None and self.make_model_classifier:
                                try:
                                    make, model = self.make_model_classifier.predict_make_model(crop)
                                    t_buf['make'] = make
                                    t_buf['model'] = model
                                except Exception:
                                    t_buf['make'] = "unknown"
                                    t_buf['model'] = "unknown"
                            record['make']  = t_buf['make']
                            record['model'] = t_buf['model']

                    # 6. Intelligent Database & Capture Persistence (Deduplicated)
                    # Trigger capture when plate is confirmed
                    tracking_duration = time.time() - t_buf['first_seen']
                    should_persist = (
                        not t_buf['saved_to_db'] and (
                            (plate_text and plate_conf >= 0.25) or
                            (tracking_duration >= 1.5 and plate_text)
                        )
                    )

                    if should_persist:
                        # Capture sharpest snapshot
                        if self.vehicle_capture_system:
                            try:
                                captured_paths = self.vehicle_capture_system.process_detections(t_buf['best_frame'], [record])
                                if captured_paths:
                                    logger.info(f"Captured vehicle {vehicle_id}: [{plate_text}]")
                            except Exception:
                                pass

                        # Save to database
                        try:
                            if self.db_manager:
                                detection_id = self.db_manager.save_detection(record)
                                record['detection_id'] = detection_id
                            else:
                                record['detection_id'] = str(uuid.uuid4())
                        except Exception:
                            record['detection_id'] = str(uuid.uuid4())

                        # Alerts check
                        if plate_text and self.db_manager:
                            try:
                                watchlist = self.db_manager.get_watchlist()
                                hit = self.alert_engine.check_watchlist(record, watchlist)
                                if hit is not None:
                                    record['watchlist_hit'] = True
                                    self.watchlist_hit.emit(hit)
                            except Exception:
                                pass

                        # Emit single deduplicated record to DataPane
                        self.detection_saved.emit(record)
                        t_buf['saved_to_db'] = True

                    # 7. Update tracking timestamps
                    current_time = time.time()
                    self._last_detection_time[vehicle_id] = (current_time, vehicle_center, vtype)

                    # 8. Add to active overlays list for smooth UI rendering at 30 FPS
                    active_overlays.append({
                        'vehicle_id': vehicle_id,
                        'bbox': [x1, y1, x2, y2],
                        'vehicle_type': vtype,
                        'vehicle_confidence': float(vconf),
                        'plate_number': plate_text,
                        'plate_confidence': plate_conf,
                        'ocr_method': ocr_method,
                        'color': record.get('color'),
                        'make': record.get('make'),
                        'model': record.get('model'),
                        'watchlist_hit': record.get('watchlist_hit', False),
                        'timestamp': time.time()
                    })

                    # Draw overlay on annotated frame for fallback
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

            # 9. Emit active overlays for real-time smooth compositor & annotated frame
            self.detections_updated.emit(active_overlays)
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
            'synced':            'false',
            'watchlist_hit':     False,
        }

    def _track_vehicles_in_frame(self, vehicles: List[Tuple]) -> List[Tuple[str, Tuple]]:
        """
        Strict 1-to-1 Centroid & IoU tracking for all vehicles in current frame.
        Prevents two cars in the same frame from sharing the same ID or license plate.
        """
        if not vehicles:
            return []

        now = time.time()
        # Clean up stale tracks (> 2.5 seconds) to prevent merging separate vehicles
        active_tracks = {
            vid: data for vid, data in self._last_detection_time.items()
            if now - data[0] < 2.5
        }

        current_dets = []
        for v in vehicles:
            x1, y1, x2, y2, vconf, vtype = v
            cx = (x1 + x2) // 2
            cy = (y1 + y2) // 2
            current_dets.append({
                'center': (cx, cy),
                'bbox': (x1, y1, x2, y2),
                'vtype': vtype,
                'det': v
            })

        assigned_tracks = set()
        assigned_dets = set()
        matched_pairs = []

        # Find best candidate matches based on Euclidean distance
        candidates = []
        for det_idx, det in enumerate(current_dets):
            cx, cy = det['center']
            vtype = det['vtype']
            for track_id, (last_time, last_center, last_type, *rest) in active_tracks.items():
                if last_type == vtype or (last_type in ('car', 'truck', 'bus') and vtype in ('car', 'truck', 'bus')):
                    dist = ((cx - last_center[0]) ** 2 + (cy - last_center[1]) ** 2) ** 0.5
                    # Max displacement threshold for moving vehicles
                    if dist < 120.0:
                        candidates.append((dist, det_idx, track_id))

        # Sort candidate matches by smallest distance first (Greedy 1-to-1 bipartite matching)
        candidates.sort(key=lambda x: x[0])

        for dist, det_idx, track_id in candidates:
            if det_idx not in assigned_dets and track_id not in assigned_tracks:
                assigned_dets.add(det_idx)
                assigned_tracks.add(track_id)
                matched_pairs.append((track_id, current_dets[det_idx]['det']))

        # Create new unique track IDs for unassigned detections in current frame
        for det_idx, det in enumerate(current_dets):
            if det_idx not in assigned_dets:
                cx, cy = det['center']
                vtype = det['vtype']
                new_track_id = f"{vtype}_{cx}_{cy}_{int(time.time() * 1000) % 10000}"
                matched_pairs.append((new_track_id, det['det']))

        return matched_pairs
    
    def _run_optimized_ocr(self, crop: np.ndarray, vehicle_area: int) -> Tuple[Optional[str], float, Optional[str]]:
        """
        Fast local OCR with candidate plate localization and caching.
        """
        try:
            if not self.settings.get('ocr_enabled', True) or not self.ocr_reader:
                return None, 0.0, "disabled"

            # Skip OCR for microscopic crops
            if vehicle_area < 1500 or crop is None or crop.size == 0:
                return None, 0.0, "skipped (small)"

            # Generate cache key for crop
            cache_key = hash(cv2.resize(crop, (48, 48)).tobytes()) % 100000
            if cache_key in self._ocr_cache:
                cached = self._ocr_cache[cache_key]
                return cached[0], cached[1], f"{cached[2]} (cached)"

            # Step 1: Extract candidate plate regions using PlateDetector
            candidate_crops = []
            if self.plate_detector:
                try:
                    candidate_tuples = self.plate_detector.detect_plate_candidates(crop, max_candidates=2)
                    candidate_crops = [item[0] for item in candidate_tuples]
                except Exception as pd_err:
                    logger.debug(f"PlateDetector error: {pd_err}")

            # Fallback to lower half if no candidate found
            if not candidate_crops:
                ch, cw = crop.shape[:2]
                candidate_crops = [crop[int(ch * 0.4):, :]]

            # Step 2: Run local EasyOCR directly and pick best candidate
            best_cand_text, best_cand_conf = None, 0.0
            for cand_img in candidate_crops:
                if cand_img is None or cand_img.size == 0:
                    continue

                try:
                    text, conf = self.ocr_reader.extract_with_confidence(cand_img)
                    if text and len(text) >= 4 and conf > best_cand_conf:
                        best_cand_text = text
                        best_cand_conf = float(conf)
                        # Immediate early stop if confident plate found
                        if conf >= 0.45:
                            break
                except Exception:
                    pass

            if best_cand_text and best_cand_conf >= 0.45:
                self._ocr_cache[cache_key] = (best_cand_text, best_cand_conf, "EasyOCR")
                return best_cand_text, best_cand_conf, "EasyOCR"

            # Multi-Path Plate Extractor fallback
            try:
                from ocr.multi_path_plate_extractor import get_multi_path_extractor
                extractor = get_multi_path_extractor(ocr_reader=self.ocr_reader, plate_locator=self.plate_detector)
                p_disp, p_norm, p_conf, p_method = extractor.extract(crop)
                if p_disp and p_norm and p_conf >= 0.35:
                    self._ocr_cache[cache_key] = (p_disp, p_conf, f"MultiPath ({p_method})")
                    return p_disp, p_conf, f"MultiPath ({p_method})"
            except Exception as mp_err:
                logger.debug(f"MultiPath fallback error: {mp_err}")

            if best_cand_text and best_cand_conf >= 0.20:
                self._ocr_cache[cache_key] = (best_cand_text, best_cand_conf, "EasyOCR")
                return best_cand_text, best_cand_conf, "EasyOCR"

        except Exception as e:
            logger.warning(f"Optimized OCR error: {e}")
        return None, 0.0, "failed"

    def _compute_temporal_consensus(self, readings: List[Tuple[str, float, float]]) -> Tuple[Optional[str], float]:
        """
        Compute multi-frame consensus across buffered readings (text, conf, sharpness).
        Extracts consensus plate, disambiguates characters, and formats with spaces: KA 02 MN 1826.
        """
        if not readings:
            return None, 0.0

        from collections import Counter, defaultdict
        INDIAN_STATE_CODES = [
            'AP', 'AR', 'AS', 'BR', 'CG', 'CH', 'DD', 'DL', 'DN', 'GA', 'GJ', 'HP',
            'HR', 'JH', 'JK', 'KA', 'KL', 'LA', 'LD', 'MH', 'ML', 'MN', 'MP', 'MZ',
            'NL', 'OD', 'PB', 'PY', 'RJ', 'SK', 'TG', 'TN', 'TR', 'TS', 'UK', 'UP', 'WB'
        ]
        DIGIT_TO_LETTER = {'0': 'O', '1': 'I', '2': 'Z', '3': 'E', '4': 'A', '5': 'S', '6': 'G', '7': 'T', '8': 'B', '9': 'P'}
        LETTER_TO_DIGIT = {'O': '0', 'I': '1', 'Z': '2', 'E': '3', 'A': '4', 'S': '5', 'G': '6', 'T': '7', 'B': '8', 'P': '9', 'Q': '0', 'D': '0', 'L': '1'}

        valid_candidates = []
        for raw_text, conf, sharpness in readings:
            if not raw_text:
                continue
            cleaned = re.sub(r'[^A-Z0-9]', '', raw_text.upper())
            if cleaned.startswith('IND') and len(cleaned) > 5:
                cleaned = cleaned[3:]
            elif (cleaned.startswith('I') or cleaned.startswith('1')) and len(cleaned) in (10, 11) and any(cleaned[1:3].startswith(sc) for sc in INDIAN_STATE_CODES):
                cleaned = cleaned[1:]

            if len(cleaned) >= 4:
                weight = conf * (1.0 + min(2.0, sharpness / 100.0))
                valid_candidates.append((cleaned, weight, conf))

        if not valid_candidates:
            return None, 0.0

        # Filter for full 9-10 char Indian plates
        full_plates = [(c, w, cf) for c, w, cf in valid_candidates if len(c) in (9, 10) and any(c.startswith(sc) for sc in INDIAN_STATE_CODES)]
        
        if full_plates:
            target_len = Counter(len(c) for c, _, _ in full_plates).most_common(1)[0][0]
            aligned = [(c, w) for c, w, _ in full_plates if len(c) == target_len]
            
            final_chars = []
            for pos in range(target_len):
                char_scores = defaultdict(float)
                for text, w in aligned:
                    char_scores[text[pos]] += w
                
                best_char = max(char_scores.items(), key=lambda x: x[1])[0]
                
                if target_len == 10:
                    if pos in (0, 1) and best_char in DIGIT_TO_LETTER:
                        best_char = DIGIT_TO_LETTER[best_char]
                    elif pos in (2, 3) and best_char in LETTER_TO_DIGIT:
                        best_char = LETTER_TO_DIGIT[best_char]
                    elif pos in (4, 5) and best_char in DIGIT_TO_LETTER:
                        best_char = DIGIT_TO_LETTER[best_char]
                    elif pos >= 6 and best_char in LETTER_TO_DIGIT:
                        best_char = LETTER_TO_DIGIT[best_char]
                
                final_chars.append(best_char)
                
            plate_str = ''.join(final_chars)
            formatted = self._format_plate_spaced(plate_str)
            consensus_conf = min(0.99, max(cf for _, _, cf in full_plates) + 0.05)
            return formatted, consensus_conf
        else:
            best_candidate, best_weight, best_cf = max(valid_candidates, key=lambda x: x[1])
            formatted = self._format_plate_spaced(best_candidate)
            return formatted, best_cf

    def _format_plate_spaced(self, text: str) -> str:
        """Format standard Indian plate with spaces: SS DD SS NNNN (e.g. KA 02 MN 1826)."""
        cleaned = re.sub(r'[^A-Z0-9]', '', text.upper())
        if cleaned.startswith('IND') and len(cleaned) > 5:
            cleaned = cleaned[3:]
        elif (cleaned.startswith('I') or cleaned.startswith('1')) and len(cleaned) in (10, 11):
            cleaned = cleaned[1:]

        m1 = re.match(r'^([A-Z]{2})([0-9]{2})([A-Z]{1,3})([0-9]{4})$', cleaned)
        if m1:
            s, d, ser, num = m1.groups()
            return f"{s} {d} {ser} {num}"

        m2 = re.match(r'^([A-Z]{2})([0-9]{2})([0-9]{4})$', cleaned)
        if m2:
            s, d, num = m2.groups()
            return f"{s} {d} {num}"

        if len(cleaned) == 10:
            return f"{cleaned[:2]} {cleaned[2:4]} {cleaned[4:6]} {cleaned[6:]}"
        elif len(cleaned) == 9:
            return f"{cleaned[:2]} {cleaned[2:4]} {cleaned[4:5]} {cleaned[5:]}"
            
        return cleaned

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
            if vid in self._vehicle_plate_history:
                del self._vehicle_plate_history[vid]
            if vid in self._temporal_buffers:
                del self._temporal_buffers[vid]
        
        # Clean OCR cache periodically
        self._cache_cleanup_counter += 1
        if self._cache_cleanup_counter > 80:
            if len(self._ocr_cache) > 60:
                cache_items = list(self._ocr_cache.items())
                self._ocr_cache = dict(cache_items[-30:])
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
                    label += " | [API]"
                elif "EasyOCR" in method:
                    label += " | [OCR]"
                elif "cached" in method:
                    label += " | [FAST]"
                    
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
