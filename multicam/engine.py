"""
Multi-camera engine.

Ties the pieces together and keeps three kinds of work apart:

    capture   one CameraStream thread per camera, latest-frame only
    preview   the UI polls get_frame()/get_overlays(); no AI in that path
    AI        ONE inference thread shares the vehicle detector across all
              cameras (scheduled by InferenceScheduler); ONE analysis thread
              runs OCR, colour/make-model and embeddings from a bounded queue

Per camera the inference thread runs detection -> ByteTracker -> per-track
bookkeeping. A track becomes an *observation* once (when its plate is reliable,
or after a short delay, or when it ends), is resolved to a cross-camera vehicle
identity, and may raise entry/exit events. Everything is written to the local
HistoryStore; CloudMirror copies it to DynamoDB in the background.

The engine has no Qt dependency. Callbacks (`on_event`, `on_observation`,
`on_camera_status`, `on_watchlist_hit`) are invoked from worker threads; the
desktop app bridges them to Qt signals.
"""

import json
import logging
import queue
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Callable, Deque, Dict, List, Optional, Tuple

import numpy as np

from multicam.camera_config import CameraConfig, CameraRegistry, redact_text
from multicam.capture import (CameraStream, STATUS_CONNECTING, STATUS_OFFLINE, STATUS_ONLINE,
                              STATUS_RECONNECTING, STATUS_STOPPED)
from multicam.cloud_sync import CloudMirror
from multicam.identity import AssociationDecision, IdentityResolver, ObservationFeatures
from multicam.ocr_cascade import OCRCascade
from multicam.plate_image import locate_plate_candidates, sharpness
from multicam.plate_text import PlateAggregator, PlateConsensus, normalize_plate
from multicam.reid import AppearanceEmbedder
from multicam.scheduler import InferenceScheduler, ResourceMonitor
from multicam.store import (HistoryStore, MOVEMENT_EVENTS, STATE_CONFIRMED, STATE_PROBABLE,
                            STATE_UNRESOLVED, new_id)
from multicam.timeutil import to_epoch, utc_iso
from multicam.tracker import ByteTracker, Detection, EVENT_ENDED, Track, classes_compatible, iou
from multicam.zones import EventDeduplicator, MovementCandidate, ZoneMonitor

logger = logging.getLogger(__name__)

STATUS_DISABLED = "disabled"
STATUS_UNKNOWN = "unassigned"


@dataclass
class PipelineComponents:
    """The AI components the desktop app already loads; any of them may be None."""
    vehicle_detector: Any = None
    plate_detector: Any = None
    ocr_reader: Any = None
    color_classifier: Any = None
    make_model_classifier: Any = None
    alert_engine: Any = None


@dataclass
class TrackContext:
    """Everything the engine knows about one camera-local track."""
    key: Tuple[str, int]
    track_uid: str
    camera_id: str
    camera_name: str
    local_id: int
    first_seen: float
    last_seen: float
    aggregator: PlateAggregator
    vehicle_type: str = ""
    detection_confidence: float = 0.0
    bbox: Tuple[int, int, int, int] = (0, 0, 0, 0)
    first_bbox: Tuple[int, int, int, int] = (0, 0, 0, 0)
    best_crop: Optional[np.ndarray] = None
    best_score: float = 0.0
    evidence_score: float = 0.0
    evidence_id: Optional[str] = None
    evidence_path: Optional[str] = None
    attrs_requested: bool = False
    attrs_ready: bool = False
    color: str = ""
    make: str = ""
    model: str = ""
    embedding: Optional[np.ndarray] = None
    ocr_pending: bool = False
    ocr_passes: int = 0
    last_ocr_ts: float = 0.0
    last_ocr_score: float = 0.0
    cloud_offered: bool = False
    observation_id: Optional[str] = None
    vehicle_id: Optional[str] = None
    association_state: str = STATE_UNRESOLVED
    association_confidence: float = 0.0
    committed_plate: str = ""
    committed_confidence: float = 0.0
    reliable_plate: str = ""              # plate the identity is anchored to (sticky)
    reliable_display: str = ""
    low_conf_reported: bool = False
    ui_emitted: bool = False
    watchlist_hit: bool = False
    continued: bool = False               # continues an observation of a track that just ended here
    next_create_attempt: float = 0.0
    pending: Optional[tuple] = None       # (decision, observation_id, plate_reliable) awaiting storage
    movement_events: Dict[str, Tuple[str, float]] = field(default_factory=dict)   # type -> (event_id, ts)


class MultiCameraEngine:
    OBSERVATION_DELAY_S = 1.5          # wait this long for a plate before logging a plate-less observation
    MIN_HITS_FOR_OBSERVATION = 3       # shorter tracks are treated as detector noise
    MIN_OCR_AREA = 2500                # px^2 of the vehicle box
    MIN_ATTR_AREA = 1600
    OCR_MIN_INTERVAL_S = 0.3
    CONTINUATION_WINDOW_S = 60.0       # same spot, same camera: flicker, not a new vehicle
    MAX_CROP_SIDE = 640
    JOB_QUEUE_SIZE = 24
    _QUEUE_MAXSIZE = JOB_QUEUE_SIZE    # read by the existing PerformanceWidget

    def __init__(self, registry: CameraRegistry, store: HistoryStore,
                 settings: Optional[Dict[str, Any]] = None,
                 components: Optional[PipelineComponents] = None,
                 db_manager: Any = None,
                 capture_factory: Optional[Callable[[Any], Any]] = None,
                 username: str = "", synchronous: bool = False):
        self.registry = registry
        self.store = store
        self.settings: Dict[str, Any] = dict(settings or {})
        self.components = components or PipelineComponents()
        self.db_manager = db_manager
        self.username = username
        self.synchronous = synchronous          # run analysis jobs inline (tests, tools)
        self._capture_factory = capture_factory

        # Callbacks; invoked from worker threads.
        self.on_event: Optional[Callable[[Dict[str, Any]], None]] = None
        self.on_observation: Optional[Callable[[Dict[str, Any]], None]] = None
        self.on_camera_status: Optional[Callable[[str, str, str], None]] = None
        self.on_watchlist_hit: Optional[Callable[[Dict[str, Any]], None]] = None
        self.on_cameras_changed: Optional[Callable[[], None]] = None    # config changed outside this process

        self._state_lock = threading.RLock()
        self._streams: Dict[str, CameraStream] = {}
        self._stream_signature: Dict[str, tuple] = {}
        self._zone_signature: Dict[str, str] = {}
        self._camera_names: Dict[str, str] = {}
        self._trackers: Dict[str, ByteTracker] = {}
        self._zones: Dict[str, ZoneMonitor] = {}
        self._contexts: Dict[Tuple[str, int], TrackContext] = {}
        self._overlays: Dict[str, Dict[str, Any]] = {}
        self._recent_ended: Dict[str, Deque[Dict[str, Any]]] = {}
        self._last_plate: Dict[str, Tuple[str, float]] = {}
        self._ever_online: set = set()

        self._jobs: "queue.Queue" = queue.Queue(maxsize=self.JOB_QUEUE_SIZE)
        self._io_jobs: "queue.Queue" = queue.Queue(maxsize=400)
        self._results: "queue.Queue" = queue.Queue()
        self._frame_queue = self._jobs          # PerformanceWidget compatibility

        self._stop = threading.Event()
        self._analysis_stop = threading.Event()
        self._inference_thread: Optional[threading.Thread] = None
        self._analysis_thread: Optional[threading.Thread] = None
        self._is_running = False
        self._prepared = False
        self._frames_processed = 0
        self._latencies: Deque[float] = deque(maxlen=200)
        self._last_periodic = 0.0
        self._last_retention = 0.0
        self._last_error: Dict[tuple, float] = {}

        self.embedder: AppearanceEmbedder = AppearanceEmbedder("histogram")
        self.ocr: OCRCascade = OCRCascade()
        self.resolver: Optional[IdentityResolver] = None
        self.dedup: Optional[EventDeduplicator] = None
        self.scheduler = InferenceScheduler()
        self.monitor: Optional[ResourceMonitor] = None
        self.mirror: Optional[CloudMirror] = None
        self.bridge = None                      # LiveBridge for the local web dashboard

    # ==================================================================
    # Lifecycle
    # ==================================================================

    def prepare(self) -> None:
        """Build the pipeline helpers from current settings. Safe to call repeatedly."""
        if self._prepared:
            return
        self.monitor = ResourceMonitor()
        self.mirror = CloudMirror(self.db_manager, self.store)
        self._apply_settings()
        self._prepared = True

    def _apply_settings(self) -> None:
        s = self.settings
        self.embedder = AppearanceEmbedder(s.get("reid_backend", "histogram"),
                                           self.components.make_model_classifier)
        if s.get("ocr_enabled", True) and self.components.ocr_reader is not None:
            self.ocr = OCRCascade.from_reader(self.components.ocr_reader, s)
        else:
            self.ocr = OCRCascade()
        window = float(s.get("reid_window_minutes", 120)) * 60.0
        self.resolver = IdentityResolver(
            self.store, window_seconds=window,
            probable_threshold=float(s.get("reid_probable_threshold", 0.78)),
            min_appearance=float(s.get("reid_min_appearance", 0.80)),
            travel_times=self._parse_travel_times(window))
        self.dedup = EventDeduplicator(float(s.get("event_cooldown_seconds", 120)),
                                       last_event_lookup=self._last_event_epoch)
        self._max_ocr_passes = int(s.get("ocr_max_passes_per_track", 8))
        self._plate_reliable_conf = float(s.get("plate_reliable_confidence", 0.6))
        self._plate_min_conf = float(s.get("plate_min_confidence", 0.30))

    def update_settings(self, settings: Dict[str, Any]) -> None:
        """Apply changed settings to a running engine."""
        with self._state_lock:
            self.settings = dict(settings)
            if self._prepared:
                self._apply_settings()
        if self._prepared:
            self.sync_cameras(start_streams=self._is_running)

    def _parse_travel_times(self, window: float) -> Dict[Tuple[str, str], Tuple[float, float]]:
        out = {}
        for item in self.settings.get("camera_travel_times") or []:
            try:
                out[(str(item["from"]), str(item["to"]))] = (float(item.get("min_s", 0.0)),
                                                             float(item.get("max_s", window)))
            except (KeyError, TypeError, ValueError):
                continue
        return out

    def _last_event_epoch(self, key: str) -> Optional[float]:
        iso = self.store.last_event_time(key)
        return to_epoch(iso) if iso else None

    def start(self) -> None:
        if self._is_running:
            return
        self.prepare()
        self._stop.clear()
        self._analysis_stop.clear()
        self._is_running = True
        self.mirror.start()
        if not self.synchronous:
            self._analysis_thread = threading.Thread(target=self._analysis_loop,
                                                     name="SentrixAnalysis", daemon=True)
            self._inference_thread = threading.Thread(target=self._inference_loop,
                                                      name="SentrixInference", daemon=True)
            self._analysis_thread.start()
            self._inference_thread.start()
        self.sync_cameras()
        self._submit_io(("retention",))
        self._start_bridge()
        logger.info("Multi-camera engine started")

    def _start_bridge(self) -> None:
        """Offer status and previews to the web dashboard on this computer (loopback only)."""
        if not self.settings.get("web_bridge_enabled", False) or self.bridge is not None:
            return
        try:
            from multicam.live_bridge import LiveBridge
            bridge = LiveBridge(self, self.registry.path.parent / "live")
            if bridge.start():
                self.bridge = bridge
        except Exception as e:
            logger.warning(f"Web dashboard bridge unavailable: {redact_text(e)}")

    def reload_cameras(self, force: bool = False) -> bool:
        """Apply camera changes that another process (the web dashboard) saved to cameras.json."""
        changed = self.registry.reload_if_changed() or force
        if changed:
            self.sync_cameras(start_streams=self._is_running)
            self._callback(self.on_cameras_changed)
        return changed

    def stop(self) -> None:
        if not self._is_running and not self._streams:
            return
        self._stop.set()
        streams = list(self._streams.values())
        for stream in streams:                 # signal everything first so the joins overlap
            stream._stop.set()
        # One shared time budget: healthy streams exit in milliseconds, and streams hung in
        # a network connect (daemon threads) must not make closing take a second each.
        deadline = time.time() + 3.0
        for stream in streams:
            stream.stop(timeout=max(0.05, deadline - time.time()))
        if self._inference_thread and self._inference_thread.is_alive():
            self._inference_thread.join(10.0)
        self._inference_thread = None

        with self._state_lock:                 # close every open track so nothing is lost
            for camera_id, tracker in list(self._trackers.items()):
                for _kind, track in tracker.flush():
                    self._finalize_track(camera_id, track)
            self._streams.clear()
            self._stream_signature.clear()
            self._overlays.clear()

        self._analysis_stop.set()
        if self._analysis_thread and self._analysis_thread.is_alive():
            self._analysis_thread.join(10.0)
        self._analysis_thread = None
        if self.mirror:
            self.mirror.stop()
        if self.bridge is not None:
            self.bridge.stop()
            self.bridge = None
        self._is_running = False
        logger.info("Multi-camera engine stopped")

    # ==================================================================
    # Camera management
    # ==================================================================

    def sync_cameras(self, start_streams: bool = True) -> None:
        """Bring streams, trackers and zones in line with the registry.

        Call after any camera is added, edited, removed, enabled or disabled.
        """
        self.prepare()
        cameras = {c.camera_id: c for c in self.registry.list()}
        enabled = {cid: c for cid, c in cameras.items() if c.enabled}
        max_width = int(self.settings.get("multicam_max_frame_width", 1280))
        to_stop: List[CameraStream] = []
        to_start: List[CameraStream] = []

        with self._state_lock:
            self._camera_names.update({cid: c.name for cid, c in cameras.items()})

            for camera_id in list(self._trackers):
                if camera_id not in enabled:
                    stream = self._remove_camera_locked(camera_id)
                    if stream:
                        to_stop.append(stream)

            for camera_id, cam in enabled.items():
                tracker = self._trackers.get(camera_id)
                if tracker is None:
                    tracker = self._trackers[camera_id] = ByteTracker()
                # Only detections at or above the configured confidence may start a track;
                # weaker ones can still continue an existing track.
                tracker.high_thresh = float(self.settings.get("confidence_threshold", 0.5))
                tracker.max_lost_seconds = float(self.settings.get("track_max_lost_seconds", 3.0))
                zone_sig = json.dumps([cam.role, cam.zone], sort_keys=True)
                if self._zone_signature.get(camera_id) != zone_sig:
                    self._zones[camera_id] = ZoneMonitor(cam.role, cam.zone)
                    self._zone_signature[camera_id] = zone_sig

                fps = self.monitor.capture_fps_for(cam.fps_limit, len(enabled))
                source = self.registry.resolve_source(cam)
                signature = (source, fps, max_width)
                stream = self._streams.get(camera_id)
                if stream is not None and self._stream_signature.get(camera_id) != signature:
                    to_stop.append(stream)
                    stream = None
                if stream is None:
                    stream = CameraStream(camera_id, source, name=cam.name, fps_limit=fps,
                                          max_width=max_width, capture_factory=self._capture_factory,
                                          on_status=self._on_stream_status)
                    self._streams[camera_id] = stream
                    self._stream_signature[camera_id] = signature
                    to_start.append(stream)
                else:
                    stream.name = cam.name

            self.scheduler.set_cameras({cid: cam.inference_interval_ms / 1000.0
                                        for cid, cam in enabled.items()})

        for stream in to_stop:
            stream.stop(timeout=0.5)          # never freeze the UI on a hung RTSP connect
        if start_streams:
            for stream in to_start:
                stream.start()

    def _remove_camera_locked(self, camera_id: str) -> Optional[CameraStream]:
        tracker = self._trackers.pop(camera_id, None)
        if tracker:
            for _kind, track in tracker.flush():
                self._finalize_track(camera_id, track)
        for key in [k for k in self._contexts if k[0] == camera_id]:
            self._contexts.pop(key, None)
        self._zones.pop(camera_id, None)
        self._zone_signature.pop(camera_id, None)
        self._overlays.pop(camera_id, None)
        self._stream_signature.pop(camera_id, None)
        return self._streams.pop(camera_id, None)

    def set_priority_camera(self, camera_id: Optional[str]) -> None:
        """The enlarged/selected camera gets AI passes far more often."""
        self.scheduler.priority_camera = camera_id

    # ==================================================================
    # Read-only API for the UI (no AI work happens here)
    # ==================================================================

    def get_frame(self, camera_id: str) -> Tuple[Optional[np.ndarray], int, float]:
        stream = self._streams.get(camera_id)
        return stream.read_latest() if stream else (None, -1, 0.0)

    def get_overlays(self, camera_id: str) -> Optional[Dict[str, Any]]:
        return self._overlays.get(camera_id)

    def camera_status(self, camera_id: str) -> Dict[str, Any]:
        cam = self.registry.get(camera_id)
        if cam is None:
            return {"status": STATUS_UNKNOWN, "message": "", "name": ""}
        stream = self._streams.get(camera_id)
        plate, plate_ts = self._last_plate.get(camera_id, ("", 0.0))
        info = {"name": cam.name, "role": cam.role, "status": STATUS_DISABLED, "message": "",
                "fps": 0.0, "ai_fps": 0.0, "last_frame_time": 0.0, "reconnects": 0,
                "last_plate": plate, "last_plate_time": plate_ts}
        if not cam.enabled or stream is None:
            return info
        info.update(status=stream.status, message=stream.last_error, fps=stream.fps,
                    ai_fps=self.scheduler.achieved_fps(camera_id),
                    last_frame_time=stream.read_latest()[2], reconnects=stream.reconnect_count)
        return info

    def get_stats(self) -> Dict[str, Any]:
        streams = list(self._streams.values())
        monitor = self.monitor
        return {
            "cameras_configured": len(self.registry.list()),
            "cameras_enabled": len(streams),
            "cameras_online": sum(1 for s in streams if s.status == STATUS_ONLINE),
            "ai_fps_total": self.scheduler.total_fps(),
            "inference_ms": self.scheduler.mean_duration * 1000.0,
            "tracked_vehicles": len(self._contexts),
            "job_queue": self._jobs.qsize(),
            "load_factor": self.scheduler.load_factor,
            "cpu_percent": monitor.cpu_percent if monitor else 0.0,
            "memory_percent": monitor.memory_percent if monitor else 0.0,
            "recommended_max_cameras": monitor.recommended_max_cameras() if monitor else 0,
            "memory_low": monitor.memory_is_low() if monitor else False,
            "cpu_count": monitor.cpu_count if monitor else 0,
            "has_gpu": monitor.has_gpu if monitor else False,
            "reid_backend": self.embedder.backend,
            "ocr_engines": self.ocr.engine_names,
            "cloud_synced": self.mirror.synced_count if self.mirror else 0,
            "cloud_failed": self.mirror.failed_count if self.mirror else 0,
            "frames_processed": self._frames_processed,
            "latency_ms": (sum(self._latencies) / len(self._latencies) * 1000.0) if self._latencies else 0.0,
        }

    def get_performance_stats(self) -> Dict[str, Any]:
        """Shape expected by the existing PerformanceWidget."""
        return {
            "avg_processing_time": self.scheduler.mean_duration,
            "max_processing_time": self.scheduler.max_duration,
            "cache_size": self._jobs.qsize(),
            "tracked_vehicles": len(self._contexts),
            "frames_processed": self._frames_processed,
        }

    def review_association(self, association_id: str, accept: bool) -> Optional[str]:
        """Confirm (merge identities) or reject a probable cross-camera match."""
        assoc = self.store.get_association(association_id)
        if not assoc:
            return None
        target = self.store.review_association(association_id, accept, reviewer=self.username)
        with self._state_lock:
            if target:
                for ctx in self._contexts.values():
                    if ctx.vehicle_id == assoc["vehicle_id"]:
                        ctx.vehicle_id = target
                        ctx.association_state = STATE_CONFIRMED
            if self.resolver:
                self.resolver.invalidate()
        verdict = "confirmed" if accept else "rejected"
        reviewer = self.username or "operator"
        self._emit_event("association_reviewed", "association", "", "", time.time(),
                         f"Probable match {verdict} by {reviewer}",
                         vehicle_id=target or assoc["vehicle_id"],
                         details={"association_id": association_id, "accepted": accept,
                                  "vehicle_id": assoc["vehicle_id"],
                                  "candidate_vehicle_id": assoc["candidate_vehicle_id"]})
        return target

    # ==================================================================
    # Worker threads
    # ==================================================================

    def _frame_seq(self, camera_id: str) -> int:
        stream = self._streams.get(camera_id)
        return stream.read_latest()[1] if stream else -1

    def _inference_loop(self) -> None:
        while not self._stop.is_set():
            try:
                camera_id = self.scheduler.next_camera(self._frame_seq)
                if camera_id is None:
                    self._drain_results()
                    self._periodic()
                    self._stop.wait(0.005)
                    continue
                stream = self._streams.get(camera_id)
                frame, seq, ts = stream.read_latest() if stream else (None, -1, 0.0)
                started = time.perf_counter()
                if frame is not None:
                    try:
                        self.process_frame(camera_id, frame, ts)
                    except Exception as e:
                        self._report_error("processing_error", e, camera_id)
                self.scheduler.record(camera_id, seq, time.perf_counter() - started)
                self._drain_results()
                self._periodic()
            except Exception as e:                     # the loop itself must never die
                logger.error(f"Inference loop error: {e}", exc_info=True)
                self._stop.wait(0.2)

    def _analysis_loop(self) -> None:
        while True:
            try:
                job = self._io_jobs.get_nowait()
            except queue.Empty:
                if self._analysis_stop.is_set():
                    break
                try:
                    job = self._jobs.get(timeout=0.1)
                except queue.Empty:
                    continue
            try:
                self._run_job(job)
            except Exception as e:
                logger.warning(f"Analysis job '{job[0]}' failed: {redact_text(e)}")

    def _submit_job(self, job: tuple) -> bool:
        if self.synchronous:
            self._run_job(job)
            return True
        try:
            self._jobs.put_nowait(job)
            return True
        except queue.Full:
            return False                               # busy: the caller simply tries again later

    def _submit_io(self, job: tuple) -> None:
        if self.synchronous:
            self._run_job(job)
            return
        try:
            self._io_jobs.put_nowait(job)
        except queue.Full:
            logger.warning("Evidence queue full; dropping one snapshot write")

    def _periodic(self) -> None:
        now = time.time()
        if now - self._last_periodic < 2.0:
            return
        self._last_periodic = now
        if self.monitor:
            self.scheduler.load_factor = self.monitor.sample()
        try:
            self.reload_cameras()                 # cheap: one stat() unless the file changed
        except Exception as e:
            self._report_error("processing_error", e)
        with self._state_lock:
            self._flush_stale_tracks(now)
        if now - self._last_retention > 600.0:
            self._last_retention = now
            self._submit_io(("retention",))

    def _flush_stale_tracks(self, now: float) -> None:
        """Close tracks on cameras that stopped delivering frames."""
        limit = float(self.settings.get("track_max_lost_seconds", 3.0)) + 2.0
        for camera_id, tracker in self._trackers.items():
            if not tracker.tracks:
                continue
            stream = self._streams.get(camera_id)
            last_frame = stream.read_latest()[2] if stream else 0.0
            if now - last_frame > limit:
                for _kind, track in tracker.flush():
                    self._finalize_track(camera_id, track)
                self._overlays.pop(camera_id, None)

    # ==================================================================
    # Analysis jobs (OCR, attributes, evidence I/O)
    # ==================================================================

    def _run_job(self, job: tuple) -> None:
        kind = job[0]
        if kind == "attrs":
            _, key, crop, vehicle_type = job
            color, make, model, embedding = self._compute_attributes(crop, vehicle_type, True)
            self._results.put(("attrs", key, color, make, model, embedding))
        elif kind == "ocr":
            _, key, crop, timestamp, allow_cloud = job
            readings: List[Tuple[Any, float]] = []
            try:
                for plate_crop, _score in locate_plate_candidates(crop, self.components.plate_detector, 2):
                    results = self.ocr.read(plate_crop, allow_cloud=allow_cloud)
                    quality = sharpness(plate_crop)
                    readings.extend((r, quality) for r in results)
                    if any(r.confidence >= 0.6 for r in results):
                        break
            finally:
                # Always answer, or the track would wait for this OCR pass forever.
                self._results.put(("ocr", key, readings, timestamp))
        elif kind == "evidence":
            _, evidence_id, path, image = job
            self._write_evidence(evidence_id, path, image)
        elif kind == "retention":
            removed = self.store.apply_retention(int(self.settings.get("evidence_retention_days", 30)),
                                                 int(self.settings.get("evidence_max_mb", 2048)))
            if removed:
                logger.info(f"Evidence retention removed {removed} snapshot(s)")

    def _compute_attributes(self, crop: np.ndarray, vehicle_type: str, include_make_model: bool
                            ) -> Tuple[str, str, str, Optional[np.ndarray]]:
        color = make = model = ""
        comp = self.components
        if self.settings.get("color_detection_enabled", True) and comp.color_classifier is not None:
            try:
                color = comp.color_classifier.predict_color(crop) or ""
            except Exception:
                color = ""
        # The existing classifier only knows passenger-car models, so it is not asked
        # about buses, trucks or motorcycles.
        if (include_make_model and self.settings.get("make_model_enabled", True)
                and comp.make_model_classifier is not None and vehicle_type == "car"):
            try:
                make, model = comp.make_model_classifier.predict_make_model(crop)
            except Exception:
                make = model = ""
        clean = lambda v: "" if not v or str(v).lower() == "unknown" else str(v)
        return clean(color), clean(make), clean(model), self.embedder.embed(crop)

    def _write_evidence(self, evidence_id: str, path: str, image: np.ndarray) -> None:
        import os
        import cv2
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            if cv2.imwrite(path, image, [cv2.IMWRITE_JPEG_QUALITY, 88]):
                self.store.set_evidence_size(evidence_id, os.path.getsize(path))
        except Exception as e:
            self._report_error("storage_error", f"Could not save evidence snapshot: {e}")

    # ==================================================================
    # Per-frame pipeline (inference thread)
    # ==================================================================

    def process_frame(self, camera_id: str, frame: np.ndarray, timestamp: float) -> None:
        """Run detection + tracking for one frame of one camera."""
        detector = self.components.vehicle_detector
        raw = detector.detect_vehicles(frame) if detector is not None else []
        detections = [Detection.from_tuple(d) for d in raw]
        self._frames_processed += 1

        with self._state_lock:
            tracker = self._trackers.get(camera_id)
            cam = self.registry.get(camera_id)
            if tracker is None or cam is None:
                return
            updated, events = tracker.update(detections, timestamp)
            for track in updated:
                if track.is_confirmed:
                    self._update_track(cam, track, frame, timestamp)
            for kind, track in events:
                if kind == EVENT_ENDED:
                    self._finalize_track(camera_id, track)
            self._publish_overlays(cam, tracker, frame, timestamp)
            # Capture-to-result latency (only meaningful for live wall-clock timestamps)
            self._latencies.append(time.time() - timestamp)

        if self.synchronous:
            self._drain_results()

    def _context_for(self, cam: CameraConfig, track: Track) -> TrackContext:
        key = (cam.camera_id, track.track_id)
        ctx = self._contexts.get(key)
        if ctx is None:
            ctx = TrackContext(key=key, track_uid=new_id("trk"), camera_id=cam.camera_id,
                               camera_name=cam.name, local_id=track.track_id,
                               first_seen=track.first_seen, last_seen=track.last_seen,
                               aggregator=PlateAggregator(self._plate_reliable_conf))
            self._contexts[key] = ctx
            self._store_call(self.store.save_track, ctx.track_uid, camera_id=cam.camera_id,
                             local_track_id=track.track_id, first_seen=utc_iso(track.first_seen),
                             last_seen=utc_iso(track.last_seen), vehicle_type=track.cls, status="active")
        return ctx

    def _update_track(self, cam: CameraConfig, track: Track, frame: np.ndarray, ts: float) -> None:
        fh, fw = frame.shape[:2]
        x1, y1 = max(0, int(track.bbox[0])), max(0, int(track.bbox[1]))
        x2, y2 = min(fw, int(track.bbox[2])), min(fh, int(track.bbox[3]))
        if x2 - x1 < 8 or y2 - y1 < 8:
            return
        ctx = self._context_for(cam, track)
        ctx.last_seen = ts
        ctx.camera_name = cam.name
        ctx.vehicle_type = track.cls
        ctx.detection_confidence = max(ctx.detection_confidence, track.confidence)
        ctx.bbox = (x1, y1, x2, y2)
        if ctx.first_bbox == (0, 0, 0, 0):
            ctx.first_bbox = ctx.bbox

        crop = frame[y1:y2, x1:x2]
        area = (x2 - x1) * (y2 - y1)
        score = area * (0.4 + min(1.0, sharpness(crop) / 150.0))
        if score > ctx.best_score * 1.05:
            ctx.best_score = score
            ctx.best_crop = self._bounded_copy(crop)

        if not ctx.attrs_requested and area >= self.MIN_ATTR_AREA:
            ctx.attrs_requested = self._submit_job(("attrs", ctx.key, crop.copy(), track.cls))

        if self._wants_ocr(cam, ctx, area, score, ts):
            # Cloud engines get one chance per vehicle, after local OCR has had two tries.
            allow_cloud = ctx.ocr_passes >= 2 and not ctx.cloud_offered
            if self._submit_job(("ocr", ctx.key, crop.copy(), ts, allow_cloud)):
                ctx.ocr_pending = not self.synchronous
                ctx.last_ocr_ts = ts
                ctx.last_ocr_score = score
                ctx.cloud_offered = ctx.cloud_offered or allow_cloud

        zone = self._zones.get(cam.camera_id)
        if zone is not None:
            ax, ay = track.anchor
            candidate = zone.update(track.track_id, (ax / fw, ay / fh), track.mean_confidence)
            if candidate:
                self._handle_movement(cam, ctx, track, candidate, ts)

        if ctx.observation_id is None and ts >= ctx.next_create_attempt:
            age = ts - ctx.first_seen
            consensus = self._consensus(ctx)
            waited = age >= self.OBSERVATION_DELAY_S and (ctx.attrs_ready or age >= 2 * self.OBSERVATION_DELAY_S)
            if consensus.reliable or waited:
                self._create_observation(cam, ctx, track, ts)

    def _bounded_copy(self, crop: np.ndarray) -> np.ndarray:
        """Copy a crop (never keep a view: it would pin the whole frame in memory)."""
        h, w = crop.shape[:2]
        longest = max(h, w)
        if longest > self.MAX_CROP_SIDE:
            import cv2
            scale = self.MAX_CROP_SIDE / float(longest)
            return cv2.resize(crop, (max(1, int(w * scale)), max(1, int(h * scale))),
                              interpolation=cv2.INTER_AREA)
        return crop.copy()

    def _wants_ocr(self, cam: CameraConfig, ctx: TrackContext, area: int, score: float, ts: float) -> bool:
        if not (self.settings.get("ocr_enabled", True) and cam.ocr_enabled and self.ocr.available):
            return False
        if ctx.ocr_pending or area < self.MIN_OCR_AREA or ctx.ocr_passes >= self._max_ocr_passes:
            return False
        if ts - ctx.last_ocr_ts < self.OCR_MIN_INTERVAL_S:
            return False
        consensus = ctx.aggregator.consensus()
        if consensus.reliable and consensus.confidence >= 0.8 and consensus.agreeing >= 2:
            return False                      # confirmed by repeated readings: stop spending OCR on it
        if ctx.ocr_passes >= 3 and score < ctx.last_ocr_score * 1.15:
            return False                      # after three tries, only retry on a clearly better crop
        return True

    def _publish_overlays(self, cam: CameraConfig, tracker: ByteTracker, frame: np.ndarray, ts: float) -> None:
        items = []
        for track in tracker.tracks.values():
            if not (track.updated and track.is_confirmed):
                continue
            ctx = self._contexts.get((cam.camera_id, track.track_id))
            consensus = self._consensus(ctx) if ctx else PlateConsensus()
            items.append({
                "bbox": [int(v) for v in track.bbox],
                "track_id": track.track_id,
                "vehicle_type": track.cls,
                "confidence": float(track.confidence),
                "plate": consensus.display,
                "plate_reliable": consensus.reliable,
                "plate_confidence": consensus.confidence,
                "vehicle_id": ctx.vehicle_id if ctx else None,
                "state": ctx.association_state if ctx and ctx.vehicle_id else None,
                "watchlist_hit": bool(ctx and ctx.watchlist_hit),
            })
        self._overlays[cam.camera_id] = {"timestamp": ts, "frame_size": (frame.shape[1], frame.shape[0]),
                                         "items": items}

    # ==================================================================
    # Results from the analysis thread
    # ==================================================================

    def _drain_results(self) -> None:
        while True:
            try:
                item = self._results.get_nowait()
            except queue.Empty:
                return
            with self._state_lock:
                try:
                    self._apply_result(item)
                except Exception as e:
                    self._report_error("processing_error", e)

    def _apply_result(self, item: tuple) -> None:
        kind, key = item[0], item[1]
        ctx = self._contexts.get(key)
        if ctx is None:
            return                                     # the track ended before the answer arrived
        if kind == "attrs":
            _, _, color, make, model, embedding = item
            ctx.color = color or ctx.color
            ctx.make = make or ctx.make
            ctx.model = model or ctx.model
            if embedding is not None:
                ctx.embedding = embedding
            ctx.attrs_ready = True
            if ctx.observation_id:
                self._store_call(self.store.update_observation, ctx.observation_id,
                                 color=ctx.color or None, make=ctx.make or None, model=ctx.model or None)
        elif kind == "ocr":
            _, _, readings, ts = item
            ctx.ocr_pending = False
            ctx.ocr_passes += 1
            added = False
            # Two candidate crops of the same frame giving the same text are one piece of
            # evidence, not two: keep the stronger per (engine, text) for this pass.
            unique: Dict[Tuple[str, str], Tuple[Any, float]] = {}
            for result, quality in readings:
                slot = (result.engine, normalize_plate(result.text_raw))
                if slot not in unique or result.confidence > unique[slot][0].confidence:
                    unique[slot] = (result, quality)
            for result, quality in unique.values():
                reading = ctx.aggregator.add_reading(result.text_raw, result.confidence,
                                                     result.engine, quality, ts)
                if reading is None:
                    continue
                added = True
                # Every reading is kept as read; the consensus never overwrites it.
                self._store_call(self.store.add_plate_read, observation_id=ctx.observation_id,
                                 track_uid=ctx.track_uid, camera_id=ctx.camera_id,
                                 text_raw=reading.text_raw, text_norm=reading.text_norm,
                                 confidence=reading.confidence, engine=reading.engine,
                                 quality=quality, timestamp=utc_iso(ts))
            cam = self.registry.get(ctx.camera_id)
            if added and ctx.observation_id and cam is not None:
                self._commit_plate(cam, ctx, ts)

    # ==================================================================
    # Observations and identity
    # ==================================================================

    def _consensus(self, ctx: TrackContext) -> PlateConsensus:
        """The track's plate consensus, or an empty one when it is too weak to call a plate.

        OCR also fires on signage, stickers and bumper text. Below the minimum
        confidence the text is not attached to the observation as "its plate"
        (the individual readings are still stored for audit).
        """
        consensus = ctx.aggregator.consensus()
        if consensus and not consensus.reliable and consensus.confidence < self._plate_min_conf:
            return PlateConsensus()
        return consensus

    def _features(self, ctx: TrackContext, consensus: PlateConsensus, ts: float) -> ObservationFeatures:
        return ObservationFeatures(
            camera_id=ctx.camera_id, timestamp=ts, vehicle_type=ctx.vehicle_type, color=ctx.color,
            make=ctx.make, model=ctx.model, plate_norm=consensus.text_norm, plate_display=consensus.display,
            plate_confidence=consensus.confidence, plate_reliable=consensus.reliable,
            embedding=ctx.embedding)

    @staticmethod
    def _best_reading(ctx: TrackContext, consensus: PlateConsensus) -> Tuple[str, str]:
        """(raw text, engine) of the reading that best supports the consensus."""
        readings = ctx.aggregator.readings
        if not readings or not consensus:
            return "", ""
        agreeing = [r for r in readings if r.text_norm == consensus.text_norm] or readings
        best = max(agreeing, key=lambda r: r.weight)
        return best.text_raw, best.engine

    def _find_continuation(self, ctx: TrackContext, consensus: PlateConsensus, ts: float
                           ) -> Optional[Dict[str, Any]]:
        """A track that ended moments ago in the same spot is the same (stationary) vehicle."""
        recent = self._recent_ended.get(ctx.camera_id)
        if not recent:
            return None
        for entry in reversed(recent):
            if ts - entry["end_ts"] > self.CONTINUATION_WINDOW_S:
                continue
            if not classes_compatible(entry["vehicle_type"], ctx.vehicle_type):
                continue
            if iou(entry["bbox"], ctx.first_bbox) < 0.5:
                continue
            if consensus.reliable and entry["plate"] and entry["plate"] != consensus.text_norm:
                continue
            recent.remove(entry)
            return entry
        return None

    def _create_observation(self, cam: CameraConfig, ctx: TrackContext, track: Track, ts: float) -> None:
        try:
            self._create_observation_unsafe(cam, ctx, track, ts)
        except Exception as e:
            ctx.next_create_attempt = ts + 5.0         # storage trouble: retry shortly, keep running
            self._report_error("storage_error", e, cam.camera_id)

    def _create_observation_unsafe(self, cam: CameraConfig, ctx: TrackContext, track: Track, ts: float) -> None:
        consensus = self._consensus(ctx)
        if not ctx.attrs_ready and ctx.best_crop is not None:
            # Colour and embedding are cheap; make/model is left to the analysis thread.
            color, _, _, embedding = self._compute_attributes(ctx.best_crop, ctx.vehicle_type, False)
            ctx.color = ctx.color or color
            if ctx.embedding is None:
                ctx.embedding = embedding

        previous = self._find_continuation(ctx, consensus, ts)
        if previous is not None:
            ctx.observation_id = previous["observation_id"]
            ctx.vehicle_id = previous["vehicle_id"]
            ctx.association_state = previous["association_state"]
            ctx.association_confidence = previous["association_confidence"]
            ctx.committed_plate = previous["plate"]
            ctx.reliable_plate = previous["reliable_plate"]
            ctx.reliable_display = previous["reliable_display"]
            ctx.evidence_id, ctx.evidence_path = previous["evidence_id"], previous["evidence_path"]
            ctx.evidence_score = previous["evidence_score"]
            ctx.watchlist_hit = previous["watchlist_hit"]
            ctx.ui_emitted = previous["ui_emitted"]
            ctx.low_conf_reported = previous["low_conf_reported"]
            ctx.continued = True
            self.store.save_track(ctx.track_uid, vehicle_id=ctx.vehicle_id)
            self.store.attach_reads_to_observation(ctx.track_uid, ctx.observation_id)
            self.store.update_observation(ctx.observation_id, last_seen=utc_iso(ts))
            if consensus:
                self._commit_plate(cam, ctx, ts)
            return

        first_seen_iso = utc_iso(ctx.first_seen)
        if ctx.pending is None:
            # Decide the identity once. If the write below fails and is retried later, the same
            # identity and observation ID are reused instead of creating duplicates.
            decision = self.resolver.resolve(self._features(ctx, consensus, ts))
            observation_id = new_id("obs")
            self._save_evidence(ctx, observation_id, first_seen_iso)
            ctx.pending = (decision, observation_id, consensus.reliable)
        decision, observation_id, reliable_when_decided = ctx.pending
        raw_text, engine = self._best_reading(ctx, consensus)

        self.store.add_observation({
            "observation_id": observation_id,
            "vehicle_id": decision.vehicle_id,
            "track_uid": ctx.track_uid,
            "local_track_id": ctx.local_id,
            "camera_id": cam.camera_id,
            "camera_name": cam.name,
            "timestamp": first_seen_iso,
            "last_seen": utc_iso(ts),
            "vehicle_type": ctx.vehicle_type,
            "color": ctx.color or None,
            "make": ctx.make or None,
            "model": ctx.model or None,
            "detection_confidence": round(ctx.detection_confidence, 4),
            "tracking_confidence": round(track.mean_confidence, 4),
            "plate_raw": raw_text or None,
            "plate_norm": consensus.text_norm or None,
            "plate_display": consensus.display or None,
            "ocr_confidence": consensus.confidence,
            "ocr_engine": engine or None,
            "plate_reliable": 1 if consensus.reliable else 0,
            "association_state": decision.state,
            "association_confidence": decision.confidence,
            "association_evidence": decision.evidence,
            "evidence_id": ctx.evidence_id,
            "bbox": list(ctx.bbox),
        })
        ctx.observation_id = observation_id
        ctx.pending = None
        ctx.committed_plate = consensus.text_norm
        ctx.committed_confidence = consensus.confidence
        self.store.attach_reads_to_observation(ctx.track_uid, observation_id)
        self.store.save_track(ctx.track_uid, vehicle_id=decision.vehicle_id)

        subject = consensus.text_norm if consensus.reliable else decision.vehicle_id
        if self.dedup.should_emit(self.dedup.key("vehicle_observed", cam.camera_id, subject), ts):
            self._emit_event("vehicle_observed", "observation", cam.camera_id, cam.name, ctx.first_seen,
                             f"{(ctx.vehicle_type or 'vehicle').capitalize()} observed", ctx=ctx,
                             vehicle_id=decision.vehicle_id, confidence=ctx.detection_confidence,
                             plate=consensus if consensus.reliable else None)

        self._apply_decision(cam, ctx, decision, ts, created=True)
        if consensus.reliable:
            if reliable_when_decided:
                self._on_reliable_plate(cam, ctx, consensus, ts)
            else:
                # The plate became reliable between deciding and (re)storing: anchor the identity now.
                self._commit_plate(cam, ctx, ts)
        self.mirror.submit_observation(observation_id)

    def _save_evidence(self, ctx: TrackContext, observation_id: str, timestamp_iso: str) -> None:
        if ctx.best_crop is None:
            return
        path = self.store.evidence_path_for(ctx.camera_id, f"{observation_id}_vehicle.jpg", timestamp_iso)
        ctx.evidence_id = self.store.add_evidence(path=path, kind="vehicle", camera_id=ctx.camera_id,
                                                  observation_id=observation_id, timestamp=timestamp_iso)
        ctx.evidence_path = str(path)
        ctx.evidence_score = ctx.best_score
        self._submit_io(("evidence", ctx.evidence_id, ctx.evidence_path, ctx.best_crop))

    def _apply_decision(self, cam: CameraConfig, ctx: TrackContext, decision: AssociationDecision,
                        ts: float, created: bool) -> None:
        ctx.vehicle_id = decision.vehicle_id
        ctx.association_state = decision.state
        ctx.association_confidence = decision.confidence
        if not created:
            self.store.update_observation(ctx.observation_id, vehicle_id=decision.vehicle_id,
                                          association_state=decision.state,
                                          association_confidence=decision.confidence,
                                          association_evidence=decision.evidence)
            self.store.save_track(ctx.track_uid, vehicle_id=decision.vehicle_id)

        plate = self._consensus(ctx)
        plate = plate if plate.reliable else None
        if decision.candidate_vehicle_id:
            # Uncertain: recorded as a reviewable link, the identities stay separate.
            self.store.add_association(vehicle_id=decision.vehicle_id,
                                       candidate_vehicle_id=decision.candidate_vehicle_id,
                                       state=STATE_PROBABLE, confidence=decision.confidence,
                                       evidence=decision.evidence, observation_id=ctx.observation_id)
            self._emit_event("possible_match", "association", cam.camera_id, cam.name, ts,
                             f"Possible match with vehicle {decision.candidate_vehicle_id} "
                             f"({decision.confidence:.0%}) - needs review", ctx=ctx,
                             vehicle_id=decision.vehicle_id, confidence=decision.confidence, plate=plate,
                             details={"candidate_vehicle_id": decision.candidate_vehicle_id,
                                      **decision.evidence})
        elif (decision.state == STATE_CONFIRMED and decision.previous_cameras
              and cam.camera_id not in decision.previous_cameras):
            names = [self._camera_names.get(c, c) for c in decision.previous_cameras]
            self._emit_event("additional_camera", "association", cam.camera_id, cam.name, ts,
                             f"Vehicle previously seen at {', '.join(names)} now at {cam.name}", ctx=ctx,
                             vehicle_id=decision.vehicle_id, confidence=decision.confidence, plate=plate,
                             details={"previous_cameras": decision.previous_cameras})

    def _commit_plate(self, cam: CameraConfig, ctx: TrackContext, ts: float) -> None:
        """Push the current plate consensus of a track into its stored observation."""
        consensus = self._consensus(ctx)
        if not consensus:
            return
        try:
            if (consensus.text_norm != ctx.committed_plate
                    or abs(consensus.confidence - ctx.committed_confidence) >= 0.02):
                raw_text, engine = self._best_reading(ctx, consensus)
                self.store.update_observation(
                    ctx.observation_id, plate_raw=raw_text or None, plate_norm=consensus.text_norm,
                    plate_display=consensus.display, ocr_confidence=consensus.confidence,
                    ocr_engine=engine or None)
                ctx.committed_plate = consensus.text_norm
                ctx.committed_confidence = consensus.confidence

            if consensus.reliable:
                if not ctx.reliable_plate:
                    decision = self.resolver.upgrade_with_plate(ctx.vehicle_id,
                                                                self._features(ctx, consensus, ts))
                    self._apply_decision(cam, ctx, decision, ts, created=False)
                    self._on_reliable_plate(cam, ctx, consensus, ts)
                elif consensus.text_norm != ctx.reliable_plate:
                    # The identity stays anchored to the first reliable plate; a later change of
                    # the vote is surfaced for a human instead of silently re-assigning history.
                    previous_display = ctx.reliable_display
                    ctx.reliable_plate, ctx.reliable_display = consensus.text_norm, consensus.display
                    self._emit_event("plate_revised", "plate", cam.camera_id, cam.name, ts,
                                     f"Plate reading changed from {previous_display} to "
                                     f"{consensus.display} - please review", ctx=ctx,
                                     vehicle_id=ctx.vehicle_id, confidence=consensus.confidence,
                                     plate=consensus)
            self.mirror.submit_observation(ctx.observation_id)
        except Exception as e:
            self._report_error("storage_error", e, cam.camera_id)

    def _on_reliable_plate(self, cam: CameraConfig, ctx: TrackContext, consensus: PlateConsensus, ts: float) -> None:
        ctx.reliable_plate, ctx.reliable_display = consensus.text_norm, consensus.display
        self._last_plate[cam.camera_id] = (consensus.display, ts)
        self.store.update_observation(ctx.observation_id, plate_reliable=1)
        self.store.set_event_plates(ctx.observation_id, consensus.text_norm, consensus.display)
        # Movement events raised before the plate was known now also de-duplicate by plate.
        for event_type, (event_id, when) in ctx.movement_events.items():
            key = self.dedup.key(event_type, cam.camera_id, consensus.text_norm)
            self.dedup.mark(key, when)
            self.store.update_event(event_id, dedup_key=key)

        if self.dedup.should_emit(self.dedup.key("plate_recognized", cam.camera_id, consensus.text_norm), ts):
            self._emit_event("plate_recognized", "plate", cam.camera_id, cam.name, ts,
                             f"Plate recognised: {consensus.display} ({consensus.confidence:.0%})", ctx=ctx,
                             vehicle_id=ctx.vehicle_id, confidence=consensus.confidence, plate=consensus,
                             details={"readings": consensus.readings, "agreeing": consensus.agreeing,
                                      "format": consensus.format, "corrected": consensus.corrected})
        self._check_watchlist(cam, ctx, consensus, ts)
        self._emit_ui(ctx)

    # ==================================================================
    # Movement events, watchlist, UI records
    # ==================================================================

    def _handle_movement(self, cam: CameraConfig, ctx: TrackContext, track: Track,
                         candidate: MovementCandidate, ts: float) -> None:
        if ctx.observation_id is None:
            self._create_observation(cam, ctx, track, ts)      # the event needs a vehicle to refer to
            if ctx.observation_id is None:
                return
        subject = ctx.reliable_plate or ctx.vehicle_id
        key = self.dedup.key(candidate.event_type, cam.camera_id, subject)
        if not self.dedup.should_emit(key, ts):
            return
        label = {"entry": "Entry", "exit": "Exit", "zone_crossing": "Zone crossing"}[candidate.event_type]
        basis = {"line": "crossed the configured line",
                 "polygon": "entered the configured zone",
                 "camera_role": f"seen on {cam.role} camera (no zone configured, lower confidence)"}[candidate.basis]
        consensus = self._consensus(ctx)
        event = self._emit_event(candidate.event_type, "movement", cam.camera_id, cam.name, ts,
                                 f"{label}: vehicle {basis}", ctx=ctx, vehicle_id=ctx.vehicle_id,
                                 confidence=candidate.confidence, dedup_key=key,
                                 plate=consensus if ctx.reliable_plate else None,
                                 details={"basis": candidate.basis, "direction": candidate.direction,
                                          "camera_role": cam.role})
        ctx.movement_events[candidate.event_type] = (event["event_id"], ts)

    def _check_watchlist(self, cam: CameraConfig, ctx: TrackContext, consensus: PlateConsensus, ts: float) -> None:
        if ctx.watchlist_hit or not self.mirror:
            return
        entries = self.mirror.watchlist()
        if not entries:
            return
        # Compare on the normalised form so spacing differences cannot hide a match.
        record = {"plate_number": consensus.text_norm, "color": ctx.color, "vehicle_type": ctx.vehicle_type,
                  "camera_source": cam.name, "detection_id": ctx.observation_id}
        normalised = [{**e, "plate_number": e.get("plate_norm", "")} for e in entries]
        hit = None
        try:
            alert_engine = self.components.alert_engine
            if alert_engine is not None and hasattr(alert_engine, "check_watchlist"):
                hit = alert_engine.check_watchlist(record, normalised)
            else:
                match = next((e for e in normalised if e["plate_number"] == consensus.text_norm), None)
                if match:
                    hit = {"type": "watchlist_hit", "severity": "high", "label": match.get("label", "")}
        except Exception as e:
            logger.debug(f"Watchlist check failed: {e}")
        if not hit:
            return
        ctx.watchlist_hit = True
        label = hit.get("label") or "Watchlist vehicle"
        message = f"{label} seen at {cam.name}. Plate: {consensus.display}"
        hit = {**hit, "plate": consensus.display, "message": message, "camera_name": cam.name,
               "camera_id": cam.camera_id, "vehicle_id": ctx.vehicle_id}
        self._emit_event("watchlist_hit", "alert", cam.camera_id, cam.name, ts, message, ctx=ctx,
                         vehicle_id=ctx.vehicle_id, confidence=consensus.confidence, plate=consensus)
        self.mirror.submit_alert(ctx.observation_id, "watchlist_hit", message)
        self._callback(self.on_watchlist_hit, hit)

    def _legacy_record(self, ctx: TrackContext) -> Dict[str, Any]:
        """A record in the shape the original single-camera pipeline produced."""
        consensus = self._consensus(ctx)
        reliable = bool(ctx.reliable_plate)
        _, engine = self._best_reading(ctx, consensus)
        return {
            "detection_id": ctx.observation_id,
            "timestamp": utc_iso(ctx.first_seen),
            "plate_number": ctx.reliable_display if reliable else None,
            "plate_confidence": consensus.confidence if consensus else 0.0,
            "plate_candidate": consensus.display if consensus and not reliable else None,
            "ocr_method": ("Temporal Consensus" if consensus.readings > 1 else engine) if consensus else "none",
            "vehicle_type": ctx.vehicle_type,
            "vehicle_confidence": float(ctx.detection_confidence),
            "color": ctx.color or None,
            "make": ctx.make or None,
            "model": ctx.model or None,
            "camera_source": ctx.camera_name,
            "camera_id": ctx.camera_id,
            "vehicle_id": ctx.vehicle_id,
            "track_id": ctx.local_id,
            "association_state": ctx.association_state,
            "bbox": list(ctx.bbox),
            "synced": "false",
            "watchlist_hit": ctx.watchlist_hit,
        }

    def _emit_ui(self, ctx: TrackContext) -> None:
        """Hand one finished record per observation to the detections table and legacy cloud table."""
        if ctx.ui_emitted or not ctx.observation_id:
            return
        ctx.ui_emitted = True
        record = self._legacy_record(ctx)
        self._callback(self.on_observation, record)
        if record["plate_number"] and self.mirror:
            # Only reliable plates feed the original Sentrix-detections table / web dashboard.
            legacy = {k: v for k, v in record.items() if k != "plate_candidate"}
            self.mirror.submit_legacy_detection(legacy)

    # ==================================================================
    # Track end
    # ==================================================================

    def _finalize_track(self, camera_id: str, track: Track) -> None:
        zone = self._zones.get(camera_id)
        if zone is not None:
            zone.forget(track.track_id)
        ctx = self._contexts.pop((camera_id, track.track_id), None)
        if ctx is None:
            return
        ts = ctx.last_seen
        cam = self.registry.get(camera_id)
        if (ctx.observation_id is None and cam is not None and ctx.best_crop is not None
                and track.hits >= self.MIN_HITS_FOR_OBSERVATION):
            self._create_observation(cam, ctx, track, ts)

        self._store_call(self.store.save_track, ctx.track_uid, last_seen=utc_iso(ts), status="ended",
                         hits=track.hits, tracking_confidence=round(track.mean_confidence, 4),
                         vehicle_type=ctx.vehicle_type)
        if ctx.observation_id is None:
            return

        self._store_call(self.store.update_observation, ctx.observation_id, last_seen=utc_iso(ts),
                         tracking_confidence=round(track.mean_confidence, 4),
                         detection_confidence=round(ctx.detection_confidence, 4))

        consensus = self._consensus(ctx)
        if consensus and not ctx.reliable_plate and not ctx.low_conf_reported:
            ctx.low_conf_reported = True
            self._emit_event("low_confidence_plate", "plate", camera_id, ctx.camera_name, ts,
                             f"Low-confidence plate reading '{consensus.display}' "
                             f"({consensus.confidence:.0%}, {consensus.readings} reading(s)) - not confirmed",
                             ctx=ctx, vehicle_id=ctx.vehicle_id, confidence=consensus.confidence,
                             plate=consensus)

        if ctx.best_crop is not None and ctx.evidence_path and ctx.best_score > ctx.evidence_score * 1.2:
            # A clearly better view turned up later: keep that as the representative snapshot.
            ctx.evidence_score = ctx.best_score
            self._submit_io(("evidence", ctx.evidence_id, ctx.evidence_path, ctx.best_crop))

        self._emit_ui(ctx)
        if self.mirror:
            self.mirror.submit_observation(ctx.observation_id)

        self._recent_ended.setdefault(camera_id, deque(maxlen=50)).append({
            "end_ts": ts, "bbox": ctx.bbox, "vehicle_type": ctx.vehicle_type,
            "observation_id": ctx.observation_id, "vehicle_id": ctx.vehicle_id,
            "association_state": ctx.association_state,
            "association_confidence": ctx.association_confidence,
            "plate": ctx.committed_plate, "reliable_plate": ctx.reliable_plate,
            "reliable_display": ctx.reliable_display, "evidence_id": ctx.evidence_id,
            "evidence_path": ctx.evidence_path, "evidence_score": ctx.evidence_score,
            "watchlist_hit": ctx.watchlist_hit, "ui_emitted": ctx.ui_emitted,
            "low_conf_reported": ctx.low_conf_reported,
        })

    # ==================================================================
    # Events, health, errors
    # ==================================================================

    def _callback(self, callback: Optional[Callable], *args) -> None:
        if callback is None:
            return
        try:
            callback(*args)
        except Exception as e:
            logger.debug(f"Engine callback error: {e}")

    def _store_call(self, fn: Callable, *args, **kwargs) -> Any:
        """Run a non-critical store write; a failure is reported, not raised."""
        try:
            return fn(*args, **kwargs)
        except Exception as e:
            self._report_error("storage_error", e)
            return None

    def _emit_event(self, event_type: str, category: str, camera_id: str, camera_name: str,
                    timestamp: float, message: str, *, ctx: Optional[TrackContext] = None,
                    vehicle_id: Optional[str] = None, confidence: Optional[float] = None,
                    plate: Optional[PlateConsensus] = None, details: Optional[Dict[str, Any]] = None,
                    dedup_key: Optional[str] = None) -> Dict[str, Any]:
        event = {
            "event_id": new_id("evt"),
            "event_type": event_type,
            "category": category,
            "camera_id": camera_id or None,
            "camera_name": camera_name or None,
            "vehicle_id": vehicle_id or (ctx.vehicle_id if ctx else None),
            "plate_norm": plate.text_norm if plate else None,
            "plate_display": plate.display if plate else None,
            "timestamp": utc_iso(timestamp),
            "confidence": round(float(confidence), 4) if confidence is not None else None,
            "message": message,
            "observation_id": ctx.observation_id if ctx else None,
            "evidence_id": ctx.evidence_id if ctx else None,
            "details": details or {},
            "dedup_key": dedup_key,
        }
        try:
            self.store.add_event(event)
            if event_type in MOVEMENT_EVENTS and self.mirror:
                self.mirror.submit_event(event["event_id"])
        except Exception as e:
            # Still shown live even if it could not be persisted.
            logger.error(f"Could not store event: {redact_text(e)}")
        self._callback(self.on_event, event)
        return event

    def _on_stream_status(self, camera_id: str, status: str, message: str) -> None:
        """Camera health transitions (called from capture threads)."""
        name = self._camera_names.get(camera_id, camera_id)
        now = time.time()
        try:
            self.store.add_camera_health(camera_id, name, status, message, utc_iso(now))
        except Exception as e:
            logger.debug(f"Could not store camera health: {e}")

        if status == STATUS_ONLINE:
            reconnected = camera_id in self._ever_online
            self._ever_online.add(camera_id)
            self._emit_event("camera_online", "camera", camera_id, name, now,
                             "Camera reconnected" if reconnected else "Camera connected")
        elif status == STATUS_RECONNECTING:
            self._emit_event("camera_disconnected", "camera", camera_id, name, now,
                             f"Camera connection lost: {message or 'no frames'}")
        elif status == STATUS_OFFLINE:
            self._emit_event("camera_offline", "camera", camera_id, name, now,
                             f"Camera offline: {message or 'cannot connect'}")
        self._callback(self.on_camera_status, camera_id, status, message)

    def _report_error(self, event_type: str, error: Any, camera_id: Optional[str] = None) -> None:
        """Rate-limited error reporting to the log and the event feed."""
        now = time.time()
        key = (event_type, camera_id)
        if now - self._last_error.get(key, 0.0) < 30.0:
            return
        self._last_error[key] = now
        message = redact_text(error)
        label = "Storage error" if event_type == "storage_error" else "Processing error"
        logger.error(f"{label}: {message}")
        self._emit_event(event_type, "system", camera_id or "", self._camera_names.get(camera_id, ""),
                         now, f"{label}: {message}")
