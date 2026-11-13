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
or after a short delay, or when it ends) and may raise entry/exit events.

One vehicle, one result: while a vehicle is in view its plate is read from the
video and voted on, but nothing is published. The result is decided once -
when the vehicle leaves, when repeated readings already agree strongly, or
after a maximum wait for vehicles that stay in view - by checking the video
vote against a careful reading of the vehicle's sharpest snapshots
(multicam.plate_verify). Only then is the vehicle resolved to a cross-camera
identity and handed to the detections table, the event feed and the cloud,
exactly once. A second track of the same vehicle on the same camera (the
tracker lost it for a moment, or the detector boxed it twice) is folded into
the record already published instead of producing another one.

Everything is written to the local HistoryStore; CloudMirror copies it to
DynamoDB in the background.

The engine has no Qt dependency. Callbacks (`on_event`, `on_observation`,
`on_camera_status`, `on_watchlist_hit`) are invoked from worker threads; the
desktop app bridges them to Qt signals.
"""

import json
import logging
import os
import queue
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any, Callable, Deque, Dict, List, Optional, Sequence, Tuple

import numpy as np

from multicam.camera_config import CameraConfig, CameraRegistry, redact_text
from multicam.capture import (CameraStream, STATUS_CONNECTING, STATUS_OFFLINE, STATUS_ONLINE,
                              STATUS_RECONNECTING, STATUS_STOPPED)
from multicam.cloud_sync import CloudMirror
from multicam.identity import AssociationDecision, IdentityResolver, ObservationFeatures
from multicam.ocr_cascade import OCRCascade
from multicam.plate_image import locate_plate_candidates, sharpness
from multicam.plate_text import (FORMAT_BHARAT, FORMAT_INDIAN, PlateAggregator, PlateConsensus,
                                 classify_format, consistent_reading, normalize_plate, plate_distance)
from multicam.plate_verify import (VERIFY_MATCH, VERIFY_SNAPSHOT, VerifiedPlate, plate_quality,
                                   verify_plate, video_only)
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


def _same_vehicle_plate(a: str, b: str) -> bool:
    """Two plate results on one camera, moments apart, that belong to one vehicle.

    Equal, equal up to OCR confusions, one ordinary character apart, or one a
    clipped part of the other (a plate half out of view).
    """
    if not a or not b:
        return False
    if a == b or consistent_reading(a, b):
        return True
    if len(a) == len(b) and len(a) >= 8 and plate_distance(a, b) <= 1.0:
        return True
    short, long_ = sorted((a, b), key=len)
    return len(short) >= 6 and short in long_


def _moved_together(a: Sequence[Tuple[float, Tuple[int, int, int, int]]],
                    b: Sequence[Tuple[float, Tuple[int, int, int, int]]]) -> bool:
    """Two tracks that boxed the same vehicle: at the moments both were seen, their boxes coincided.

    Comparing boxes from different moments is meaningless - a moving car passes
    the spot where a parked one stands - so only near-simultaneous samples count.
    """
    if not a or not b:
        return False
    paired = alike = 0
    for ts, box in a:
        other = min(b, key=lambda s: abs(s[0] - ts))
        if abs(other[0] - ts) > 0.15:
            continue
        paired += 1
        alike += _boxes_alike(box, other[1])
    return paired >= 2 and alike >= 0.6 * paired


def _boxes_alike(a: Tuple[int, int, int, int], b: Tuple[int, int, int, int]) -> bool:
    """Two boxes around the same vehicle: mostly overlapping, or one inside the other, same centre."""
    if iou(a, b) >= 0.5:
        return True
    ix = max(0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0, min(a[3], b[3]) - max(a[1], b[1]))
    areas = sorted(((a[2] - a[0]) * (a[3] - a[1]), (b[2] - b[0]) * (b[3] - b[1])))
    smaller = areas[0]
    # One box inside the other only counts when it is not much larger (then it spans two vehicles).
    if smaller <= 0 or ix * iy / smaller < 0.85 or areas[1] > 2.5 * smaller:
        return False
    big = max(a, b, key=lambda r: (r[2] - r[0]) * (r[3] - r[1]))
    dx = (a[0] + a[2] - b[0] - b[2]) / 2.0
    dy = (a[1] + a[3] - b[1] - b[3]) / 2.0
    return (dx * dx + dy * dy) ** 0.5 < 0.25 * (((big[2] - big[0]) ** 2 + (big[3] - big[1]) ** 2) ** 0.5)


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
    reliable_plate: str = ""              # the published, reliable plate (sticky)
    reliable_display: str = ""
    watchlist_hit: bool = False
    continued: bool = False               # continues an observation of a track that just ended here
    next_create_attempt: float = 0.0
    pending: Optional[tuple] = None       # (decision, observation_id) awaiting storage
    movement_events: Dict[str, Tuple[str, float]] = field(default_factory=dict)   # type -> (event_id, ts)
    snapshots: List[Tuple[float, float, np.ndarray]] = field(default_factory=list)   # (score, ts, crop)
    plate_crops: List[Tuple[float, float, np.ndarray, float]] = field(default_factory=list)  # (quality, ts, crop, trust)
    live_plate_crop: Optional[np.ndarray] = None          # live license plate crop image for preview HUD
    live_plate_bbox: Optional[Tuple[int, int, int, int]] = None
    last_plate_search_ts: float = 0.0
    last_plate_search_score: float = 0.0
    finalizing: bool = False              # the one result is being decided: no more OCR
    final: Optional[VerifiedPlate] = None
    published: bool = False
    progress: str = ""                    # last progress state shown: scanning / extracting / verifying
    box_history: Deque[Tuple[float, Tuple[int, int, int, int]]] = field(
        default_factory=lambda: deque(maxlen=80))                # (ts, bbox) to tell co-moving boxes apart

    @property
    def final_plate(self) -> PlateConsensus:
        return self.final.consensus if self.final is not None else PlateConsensus()


class MultiCameraEngine:
    OBSERVATION_DELAY_S = 1.5          # wait this long for a plate before logging a plate-less observation
    MIN_HITS_FOR_OBSERVATION = 3       # shorter tracks are treated as detector noise
    MIN_OCR_AREA = 2500                # px^2 of the vehicle box
    MIN_ATTR_AREA = 1600
    OCR_MIN_INTERVAL_S = 0.3
    CONTINUATION_WINDOW_S = 20.0       # same spot, same camera, soon after: flicker, not a new vehicle
    MAX_CROP_SIDE = 640
    SNAPSHOTS_KEPT = 3                 # sharpest whole-vehicle views kept for verification
    MAX_SNAPSHOT_SIDE = 960
    PLATE_CROPS_KEPT = 2               # best plate views found during tracking
    LOCK_MIN_AGE_S = 0.5               # a plate agreed on this early is still checked before publishing
    DUPLICATE_DETECTION_IOU = 0.6      # two boxes this alike in one frame are one vehicle
    JOB_QUEUE_SIZE = 48
    VERIFY_QUEUE_SIZE = 64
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
        # Live state of a vehicle whose result is not decided yet (same detection_id as the
        # record that follows; result_status 'merged' withdraws a row that turned out to be
        # part of another vehicle). For on-screen progress only: never sent to the cloud.
        self.on_progress: Optional[Callable[[Dict[str, Any]], None]] = None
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
        self._finalizing: Dict[str, TrackContext] = {}            # track_uid -> awaiting its verified result
        self._recent_results: Dict[str, Deque[Dict[str, Any]]] = {}   # camera -> recently published vehicles
        self._overlays: Dict[str, Dict[str, Any]] = {}
        self._recent_ended: Dict[str, Deque[Dict[str, Any]]] = {}
        self._last_plate: Dict[str, Tuple[str, float]] = {}
        self._ever_online: set = set()

        self._jobs: "queue.Queue" = queue.Queue(maxsize=self.JOB_QUEUE_SIZE)
        self._verify_jobs: "queue.Queue" = queue.Queue(maxsize=self.VERIFY_QUEUE_SIZE)
        self._io_jobs: "queue.Queue" = queue.Queue(maxsize=400)
        self._results: "queue.Queue" = queue.Queue()
        self._frame_queue = self._jobs          # PerformanceWidget compatibility

        self._stop = threading.Event()
        self._analysis_stop = threading.Event()
        self._inference_thread: Optional[threading.Thread] = None
        self._analysis_thread: Optional[threading.Thread] = None
        self._analysis_threads: List[threading.Thread] = []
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
        self.mirror = CloudMirror(self.db_manager, self.store,
                                  upload_snapshots=bool(self.settings.get("cloud_snapshots_enabled", True)))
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
        # One result per vehicle: when it is decided and how it is checked.
        self._result_max_wait = float(s.get("plate_result_max_wait_s", 10.0))
        self._early_lock = bool(s.get("plate_early_lock", True))
        self._verify_snapshots = bool(s.get("plate_snapshot_verification", True))
        self._verify_max_crops = int(s.get("plate_verify_max_crops", 2))
        self._duplicate_window = float(s.get("duplicate_window_s", 30.0))
        # Below this a detection may continue a track but never start one, whatever the
        # display threshold: near-noise boxes otherwise become extra "vehicles".
        self._track_min_start = float(s.get("track_min_start_confidence", 0.25))
        if self.mirror is not None:
            self.mirror.upload_snapshots = bool(s.get("cloud_snapshots_enabled", True))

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
            num_workers = min(2, max(1, (os.cpu_count() or 2) // 2))
            self._analysis_threads = [
                threading.Thread(target=self._analysis_loop,
                                 name=f"SentrixAnalysis-{i}", daemon=True)
                for i in range(num_workers)
            ]
            self._analysis_thread = self._analysis_threads[0]
            self._inference_thread = threading.Thread(target=self._inference_loop,
                                                      name="SentrixInference", daemon=True)
            for t in self._analysis_threads:
                t.start()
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

        # Give the snapshot checks of the vehicles still in view a moment to finish.
        deadline = time.time() + 5.0
        while (self._finalizing and time.time() < deadline
               and any(t.is_alive() for t in getattr(self, "_analysis_threads", (self._analysis_thread,) if self._analysis_thread else ()))):
            self._drain_results()
            self._stop.wait(0.02)
        self._analysis_stop.set()
        for t in getattr(self, "_analysis_threads", ()):
            if t.is_alive():
                t.join(5.0)
        self._analysis_threads = []
        if self._analysis_thread and self._analysis_thread.is_alive():
            self._analysis_thread.join(5.0)
        self._analysis_thread = None
        self._drain_results()
        with self._state_lock:                 # whatever is left is published on its video result
            for ctx in list(self._finalizing.values()):
                self._finalizing.pop(ctx.track_uid, None)
                self._publish(ctx, video_only(self._consensus(ctx), self._plate_min_conf))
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
        max_width = int(self.settings.get("multicam_max_frame_width", 1920))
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
                tracker.high_thresh = max(float(self.settings.get("confidence_threshold", 0.5)),
                                          self._track_min_start)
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
            "results_pending": len(self._finalizing),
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
                    # A finished vehicle's check comes before more reading of vehicles still in view.
                    job = self._verify_jobs.get_nowait()
                except queue.Empty:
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

    def _submit_verify(self, job: tuple) -> bool:
        if self.synchronous:
            self._run_job(job)
            return True
        try:
            self._verify_jobs.put_nowait(job)
            return True
        except queue.Full:
            return False                               # the caller publishes the video result instead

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
            key = job[1]
            crop = job[2]
            timestamp = job[3]
            allow_cloud = job[4]
            is_plate = len(job) > 5 and bool(job[5])
            readings: List[Tuple[Any, float, float]] = []
            best_plate = None
            best_candidate = None
            try:
                if is_plate and crop is not None and crop.size > 0:
                    candidates = [(crop, 1.0, 0.95)]
                else:
                    candidates = locate_plate_candidates(crop, self.components.plate_detector, 2, with_trust=True)
                for plate_crop, _score, trust in candidates:
                    quality = sharpness(plate_crop)
                    plate_q = plate_quality(plate_crop, trust)
                    if trust >= 0.70 and (best_candidate is None or plate_q > best_candidate[0]):
                        best_candidate = (plate_q, plate_crop.copy(), trust)
                    results = self.ocr.read(plate_crop, allow_cloud=allow_cloud)
                    readings.extend((r, quality, trust) for r in results)
                    if results:
                        if trust >= 0.70 and (best_plate is None or plate_q > best_plate[0]):
                            best_plate = (plate_q, plate_crop.copy(), trust)
                    if any(r.confidence >= 0.5 for r in results):
                        break
            finally:
                # If no OCR reading succeeded yet, still keep the best plate crop candidate if trust >= 0.70
                plate_to_save = best_plate if best_plate is not None else (best_candidate if best_candidate and len(best_candidate) > 2 and best_candidate[2] >= 0.70 else None)
                self._results.put(("ocr", key, readings, timestamp, plate_to_save))
        elif kind == "verify":
            _, track_uid, video, plate_crops, snapshots, allow_cloud = job
            verified = None
            try:
                verified = verify_plate(video, plate_crops, snapshots, self.ocr, self.components.plate_detector,
                                        max_crops=self._verify_max_crops, allow_cloud=allow_cloud,
                                        reliable_confidence=self._plate_reliable_conf,
                                        min_confidence=self._plate_min_conf)
            finally:
                # Always answer: a vehicle must never stay unpublished because a check failed.
                self._results.put(("verify", track_uid, verified or video_only(video, self._plate_min_conf)))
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
        detections = self._suppress_duplicate_boxes([Detection.from_tuple(d) for d in raw])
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

    def _suppress_duplicate_boxes(self, detections: List[Detection]) -> List[Detection]:
        """One box per vehicle per frame.

        Detectors suppress overlaps per class, so one vehicle can come back as both
        'car' and 'truck'; each box would otherwise start its own track and the
        vehicle would be reported twice.
        """
        kept: List[Detection] = []
        for det in sorted(detections, key=lambda d: d.confidence, reverse=True):
            if not any(classes_compatible(det.cls, k.cls) and iou(det.bbox, k.bbox) >= self.DUPLICATE_DETECTION_IOU
                       for k in kept):
                kept.append(det)
        return kept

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
        ctx.box_history.append((ts, ctx.bbox))
        if ctx.first_bbox == (0, 0, 0, 0):
            ctx.first_bbox = ctx.bbox

        crop = frame[y1:y2, x1:x2]
        area = (x2 - x1) * (y2 - y1)
        score = area * (0.4 + min(1.0, sharpness(crop) / 150.0))
        if score > ctx.best_score * 1.05:
            ctx.best_score = score
            ctx.best_crop = self._bounded_copy(crop)
        if not ctx.finalizing and area >= self.MIN_OCR_AREA:
            self._keep_snapshot(ctx, frame, (x1, y1, x2, y2), score, ts)

        # Extract live plate crop for real-time floating popup HUD
        consensus = ctx.aggregator.consensus()
        has_reliable = bool(consensus and (consensus.reliable or consensus.format in (FORMAT_INDIAN, FORMAT_BHARAT)))
        now_plate_search = False
        if not ctx.finalizing and not has_reliable:
            if ctx.live_plate_crop is None:
                now_plate_search = (ts - ctx.last_plate_search_ts >= 0.20 and area >= 800)
            elif ts - ctx.last_plate_search_ts >= 0.35 and (score > ctx.last_plate_search_score * 1.05 or area >= 1400):
                now_plate_search = True
        elif not ctx.finalizing and ctx.live_plate_crop is None and area >= 800:
            now_plate_search = (ts - ctx.last_plate_search_ts >= 0.30)

        if now_plate_search:
            ctx.last_plate_search_ts = ts
            ctx.last_plate_search_score = score
            pd = self.components.plate_detector
            if pd is not None and crop.size > 0:
                try:
                    candidates = pd.detect_plate_candidates(crop, max_candidates=1)
                    if candidates:
                        pcrop, pbox, _pscore = candidates[0]
                        if pcrop is not None and pcrop.size > 0:
                            ctx.live_plate_crop = self._bounded_copy(pcrop, 320)
                            ctx.live_plate_bbox = pbox
                            # Keep best plate crop for snapshot verification
                            self._keep_plate_crop(ctx, (_pscore, ctx.live_plate_crop.copy(), 0.85), ts)
                except Exception:
                    pass

        # Prioritize OCR job over attributes
        if self._wants_ocr(cam, ctx, area, score, ts):
            # Cloud engines get one chance per vehicle, after local OCR has had two tries.
            allow_cloud = ctx.ocr_passes >= 2 and not ctx.cloud_offered
            plate_target = ctx.live_plate_crop.copy() if ctx.live_plate_crop is not None else crop.copy()
            is_plate = ctx.live_plate_crop is not None
            if self._submit_job(("ocr", ctx.key, plate_target, ts, allow_cloud, is_plate)):
                ctx.ocr_pending = not self.synchronous
                ctx.last_ocr_ts = ts
                ctx.last_ocr_score = score
                ctx.cloud_offered = ctx.cloud_offered or allow_cloud

        if not ctx.attrs_requested and area >= self.MIN_ATTR_AREA:
            ctx.attrs_requested = self._submit_job(("attrs", ctx.key, crop.copy(), track.cls))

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
        if ctx.observation_id is not None:
            self._maybe_finish(cam, ctx, ts)

    def _bounded_copy(self, crop: np.ndarray, max_side: Optional[int] = None) -> np.ndarray:
        """Copy a crop (never keep a view: it would pin the whole frame in memory)."""
        max_side = max_side or self.MAX_CROP_SIDE
        h, w = crop.shape[:2]
        longest = max(h, w)
        if longest > max_side:
            import cv2
            scale = max_side / float(longest)
            return cv2.resize(crop, (max(1, int(w * scale)), max(1, int(h * scale))),
                              interpolation=cv2.INTER_AREA)
        return crop.copy()

    def _keep_snapshot(self, ctx: TrackContext, frame: np.ndarray, box: Tuple[int, int, int, int],
                       score: float, ts: float) -> None:
        """Keep the few sharpest, largest views of the vehicle for the plate check."""
        if len(ctx.snapshots) >= self.SNAPSHOTS_KEPT and score <= ctx.snapshots[-1][0]:
            return
        x1, y1, x2, y2 = box
        fh, fw = frame.shape[:2]
        mx, my = int((x2 - x1) * 0.03), int((y2 - y1) * 0.03)      # a plate on the box edge stays whole
        crop = frame[max(0, y1 - my):min(fh, y2 + my), max(0, x1 - mx):min(fw, x2 + mx)]
        # Consecutive frames are near-identical: a newer, better view replaces one close in time.
        ctx.snapshots = [s for s in ctx.snapshots if abs(s[1] - ts) >= 0.2 or s[0] > score]
        if any(abs(s[1] - ts) < 0.2 for s in ctx.snapshots):
            return
        ctx.snapshots.append((score, ts, self._bounded_copy(crop, self.MAX_SNAPSHOT_SIDE)))
        ctx.snapshots.sort(key=lambda s: s[0], reverse=True)
        del ctx.snapshots[self.SNAPSHOTS_KEPT:]

    def _keep_plate_crop(self, ctx: TrackContext, best_plate: Optional[tuple], ts: float) -> None:
        if best_plate is None or ctx.finalizing:
            return
        quality, crop, trust = best_plate
        ctx.plate_crops.append((quality, ts, crop, trust))
        ctx.plate_crops.sort(key=lambda p: p[0], reverse=True)
        del ctx.plate_crops[self.PLATE_CROPS_KEPT:]

    def _wants_ocr(self, cam: CameraConfig, ctx: TrackContext, area: int, score: float, ts: float) -> bool:
        if not (self.settings.get("ocr_enabled", True) and cam.ocr_enabled and self.ocr.available):
            return False
        if ctx.finalizing:
            if ctx.final is None or (ctx.final and ctx.final.reliable):
                return False                      # the result is decided with a reliable plate
        min_area = 700 if ctx.live_plate_crop is not None else self.MIN_OCR_AREA
        if ctx.ocr_pending or area < min_area:
            return False
        if ts - ctx.last_ocr_ts < self.OCR_MIN_INTERVAL_S:
            return False
        consensus = ctx.aggregator.consensus()
        if consensus.reliable and consensus.confidence >= 0.75 and consensus.agreeing >= 2:
            return False                      # confirmed by repeated readings: stop spending OCR on it
        if ctx.ocr_passes >= self._max_ocr_passes and score < ctx.last_ocr_score * 1.20:
            return False                      # after max passes, only retry on a significantly better/closer crop
        if ctx.ocr_passes >= 3 and score < ctx.last_ocr_score * 1.10:
            return False                      # after three tries, only retry on a clearly better crop
        return True

    def _publish_overlays(self, cam: CameraConfig, tracker: ByteTracker, frame: np.ndarray, ts: float) -> None:
        items = []
        for track in tracker.tracks.values():
            if not (track.updated and track.is_confirmed):
                continue
            ctx = self._contexts.get((cam.camera_id, track.track_id))
            # Until the vehicle's one result is decided its plate is shown as tentative ("?");
            # afterwards the published plate stays, whatever later frames read.
            final = bool(ctx and ctx.published)
            consensus = ctx.final_plate if final else (self._consensus(ctx) if ctx else PlateConsensus())
            if (not consensus or not consensus.display) and ctx and ctx.aggregator.readings:
                consensus = ctx.aggregator.consensus()
            plate_crop = None
            if ctx is not None:
                if ctx.live_plate_crop is not None:
                    plate_crop = ctx.live_plate_crop
                elif ctx.plate_crops:
                    plate_crop = ctx.plate_crops[0][2]
            items.append({
                "bbox": [int(v) for v in track.bbox],
                "track_id": track.track_id,
                "vehicle_type": track.cls,
                "confidence": float(track.confidence),
                "plate": consensus.display,
                "plate_reliable": (final and consensus.reliable) or (consensus and (consensus.reliable or (consensus.format in (FORMAT_INDIAN, FORMAT_BHARAT) and consensus.confidence >= 0.40))),
                "plate_final": final,
                "plate_confidence": consensus.confidence,
                "plate_crop": plate_crop,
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
        if kind == "verify":
            ctx = self._finalizing.pop(key, None)
            if ctx is not None:
                self._publish(ctx, item[2])
            return
        ctx = self._contexts.get(key)
        if ctx is None:
            for fctx in self._finalizing.values():
                if fctx.key == key:
                    ctx = fctx
                    break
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
            _, _, readings, ts, best_plate = item
            ctx.ocr_pending = False
            ctx.ocr_passes += 1
            if best_plate is not None and len(best_plate) > 2 and best_plate[2] >= 0.70:
                self._keep_plate_crop(ctx, best_plate, ts)
                if ctx.live_plate_crop is None or best_plate[0] >= 0.35:
                    ctx.live_plate_crop = best_plate[1]
            # Two candidate crops of the same frame giving the same text are one piece of
            # evidence, not two: keep the stronger per (engine, text) for this pass.
            unique: Dict[Tuple[str, str], Tuple[Any, float, float]] = {}
            for result, quality, trust in readings:
                slot = (result.engine, normalize_plate(result.text_raw))
                if slot not in unique or result.confidence * trust > unique[slot][0].confidence * unique[slot][2]:
                    unique[slot] = (result, quality, trust)
            for result, quality, trust in unique.values():
                # Text read from a crop that may not be a plate at all counts for less.
                reading = ctx.aggregator.add_reading(result.text_raw, result.confidence * trust,
                                                     result.engine, quality, ts)
                if reading is None:
                    continue
                # Every reading is kept as read; the consensus never overwrites it.
                self._store_call(self.store.add_plate_read, observation_id=ctx.observation_id,
                                 track_uid=ctx.track_uid, camera_id=ctx.camera_id,
                                 text_raw=reading.text_raw, text_norm=reading.text_norm,
                                 confidence=result.confidence, engine=reading.engine,
                                 quality=quality, timestamp=utc_iso(ts))
            cam = self.registry.get(ctx.camera_id)
            if ctx.observation_id and ctx.aggregator.readings:
                self._emit_progress(ctx, "extracting")
            if ctx.observation_id and cam is not None and not ctx.finalizing:
                self._maybe_finish(cam, ctx, ts)
            elif ctx.final is not None:
                new_video = self._consensus(ctx)
                was_reliable = bool(ctx.final_plate and ctx.final_plate.reliable)
                ctx.final = VerifiedPlate(new_video, new_video, ctx.final.snapshot, ctx.final.outcome, ctx.final.readings)
                if new_video.reliable and not was_reliable and cam is not None:
                    self._on_reliable_plate(cam, ctx, new_video, ts)
                    self._commit_result(cam, ctx, ts)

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
            if consensus.format in (FORMAT_INDIAN, FORMAT_BHARAT):
                return consensus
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
            if ctx.first_seen - entry["end_ts"] > self.CONTINUATION_WINDOW_S:
                continue
            if not classes_compatible(entry["vehicle_type"], ctx.vehicle_type):
                continue
            if iou(entry["bbox"], ctx.first_bbox) < 0.5:
                continue
            # At a gate the next vehicle stops on the very spot the last one left: the same
            # spot is only the same vehicle if it also looks the same.
            similarity = AppearanceEmbedder.similarity(entry.get("embedding"), ctx.embedding)
            if similarity and similarity < self.resolver.min_appearance:
                continue
            if consensus.reliable and entry["plate"] and not _same_vehicle_plate(entry["plate"], consensus.text_norm):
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
            ctx.reliable_plate = previous["reliable_plate"]
            ctx.reliable_display = previous["reliable_display"]
            ctx.evidence_id, ctx.evidence_path = previous["evidence_id"], previous["evidence_path"]
            ctx.evidence_score = previous["evidence_score"]
            ctx.watchlist_hit = previous["watchlist_hit"]
            ctx.continued = True
            self.store.save_track(ctx.track_uid, vehicle_id=ctx.vehicle_id)
            self.store.attach_reads_to_observation(ctx.track_uid, ctx.observation_id)
            self.store.update_observation(ctx.observation_id, last_seen=utc_iso(ts))
            return

        first_seen_iso = utc_iso(ctx.first_seen)
        if ctx.pending is None:
            # A provisional identity of its own: the real decision is made once, with the
            # vehicle's final plate. If the write below fails and is retried later, the same
            # identity and observation ID are reused instead of creating duplicates.
            decision = self.resolver.provisional(self._features(ctx, PlateConsensus(), ts))
            observation_id = new_id("obs")
            self._save_evidence(ctx, observation_id, first_seen_iso)
            ctx.pending = (decision, observation_id)
        decision, observation_id = ctx.pending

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
            "ocr_confidence": 0.0,
            "plate_reliable": 0,
            "association_state": decision.state,
            "association_confidence": decision.confidence,
            "association_evidence": decision.evidence,
            "evidence_id": ctx.evidence_id,
            "bbox": list(ctx.bbox),
            "result_state": "pending",          # the plate and identity are filled in when published
        })
        ctx.observation_id = observation_id
        ctx.pending = None
        ctx.vehicle_id = decision.vehicle_id
        ctx.association_state = decision.state
        ctx.association_confidence = decision.confidence
        self.store.attach_reads_to_observation(ctx.track_uid, observation_id)
        self.store.save_track(ctx.track_uid, vehicle_id=decision.vehicle_id)
        self._emit_progress(ctx, "extracting" if ctx.aggregator.readings else "scanning")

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

        plate = ctx.final_plate if ctx.final_plate.reliable else None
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

    # ==================================================================
    # One result per vehicle
    # ==================================================================

    def _maybe_finish(self, cam: CameraConfig, ctx: TrackContext, ts: float) -> None:
        """Decide the vehicle's result early when waiting cannot improve it."""
        if ctx.finalizing:
            return
        age = ts - ctx.first_seen
        consensus = ctx.aggregator.consensus()
        # Early lock when we have confirmed readings or a clear valid Indian registration
        has_valid_plate = bool(consensus and (
            (consensus.reliable and consensus.agreeing >= 2)
            or (consensus.format in (FORMAT_INDIAN, FORMAT_BHARAT) and consensus.confidence >= 0.45 and (age >= 1.0 or consensus.agreeing >= 1))
        ))
        locked = (self._early_lock and age >= self.LOCK_MIN_AGE_S and has_valid_plate)
        if locked or age >= self._result_max_wait:          # or a vehicle that stays in view
            self._finish(cam, ctx, ts)

    def _finish(self, cam: Optional[CameraConfig], ctx: TrackContext, ts: float) -> None:
        """Stop reading the plate from video and decide the one result (checked on snapshots)."""
        if ctx.finalizing or ctx.observation_id is None:
            return
        ctx.finalizing = True
        video = self._consensus(ctx)
        can_verify = (self._verify_snapshots and self.ocr.available and (ctx.plate_crops or ctx.snapshots or ctx.live_plate_crop is not None or ctx.best_crop is not None)
                      and self.settings.get("ocr_enabled", True) and (cam is None or cam.ocr_enabled))
        if not can_verify:
            self._publish(ctx, video_only(video, self._plate_min_conf))
            return
        # One cloud reading per vehicle at most, and only when the local result is not already sure.
        allow_cloud = not ctx.cloud_offered and not video.reliable
        ctx.cloud_offered = ctx.cloud_offered or allow_cloud
        plate_crops = [(crop, trust) for _q, _t, crop, trust in ctx.plate_crops]
        if ctx.live_plate_crop is not None and not any(p[0] is ctx.live_plate_crop for p in plate_crops):
            plate_crops.insert(0, (ctx.live_plate_crop, 0.95))
        vehicle_snaps = [crop for _s, _t, crop in ctx.snapshots]
        if ctx.best_crop is not None and not any(s is ctx.best_crop for s in vehicle_snaps):
            vehicle_snaps.insert(0, ctx.best_crop)
        job = ("verify", ctx.track_uid, video, plate_crops, vehicle_snaps, allow_cloud)
        self._finalizing[ctx.track_uid] = ctx
        if self._submit_verify(job):
            self._emit_progress(ctx, "verifying")
        else:
            self._finalizing.pop(ctx.track_uid, None)       # analysis backlog: publish what the video says
            self._publish(ctx, video_only(video, self._plate_min_conf))

    def _emit_progress(self, ctx: TrackContext, status: str) -> None:
        """Show a vehicle whose result is still being decided (on screen only, never published)."""
        if ctx.continued or ctx.published or not ctx.observation_id:
            return
        consensus = ctx.aggregator.consensus() if ctx.aggregator.readings else None
        plate_display = consensus.display if consensus else None
        if ctx.progress == status and getattr(ctx, "_last_emitted_plate", None) == plate_display:
            return
        ctx.progress = status
        ctx._last_emitted_plate = plate_display
        record = self._legacy_record(ctx)
        is_reliable = bool(consensus and (consensus.reliable or consensus.format in (FORMAT_INDIAN, FORMAT_BHARAT)))
        record.update(
            plate_number=plate_display if is_reliable else None,
            plate_candidate=plate_display if (plate_display and not is_reliable) else None,
            result_status=status
        )
        self._callback(self.on_progress, record)

    def _camera_for(self, ctx: TrackContext) -> Any:
        """The track's camera; a stand-in when it was removed while the result was being checked."""
        return self.registry.get(ctx.camera_id) or SimpleNamespace(
            camera_id=ctx.camera_id, name=ctx.camera_name, role="observation", ocr_enabled=True)

    def _publish(self, ctx: TrackContext, verified: VerifiedPlate) -> None:
        """The vehicle's one result: store it, decide its identity, tell everyone - once."""
        if ctx.published or ctx.observation_id is None:
            return
        ctx.published, ctx.finalizing = True, True
        ctx.final = verified
        ctx.snapshots, ctx.plate_crops = [], []             # memory: no longer needed
        cam = self._camera_for(ctx)
        ts = ctx.last_seen
        try:
            for reading in verified.readings:              # kept for audit, like the video readings
                self.store.add_plate_read(
                    observation_id=ctx.observation_id, track_uid=ctx.track_uid, camera_id=ctx.camera_id,
                    text_raw=reading.result.text_raw, text_norm=normalize_plate(reading.result.text_raw),
                    confidence=reading.result.confidence, engine=f"{reading.result.engine} (snapshot)",
                    quality=reading.quality, timestamp=utc_iso(ts))
            earlier = self._find_duplicate(ctx)
            if earlier is not None:
                self._fold_into(cam, ctx, earlier)
                return
            self._commit_result(cam, ctx, ts)
            self._recent_results.setdefault(ctx.camera_id, deque(maxlen=100)).append({
                "observation_id": ctx.observation_id, "plate": ctx.final_plate.text_norm,
                "first_ts": ctx.first_seen, "last_ts": ctx.last_seen,
                "history": ctx.box_history, "ctx": ctx})
        except Exception as e:
            self._report_error("storage_error", e, ctx.camera_id)

    def _commit_result(self, cam: Any, ctx: TrackContext, ts: float) -> None:
        """Write the decided plate and identity, raise the vehicle's event, hand out its record."""
        verified, final = ctx.final, ctx.final_plate
        raw_text, engine = self._result_reading(ctx)

        # Fail-safe: If final plate is empty or unconfirmed, run multi-path extractor on best vehicle crop
        if not final or not final.display:
            try:
                from ocr.multi_path_plate_extractor import get_multi_path_extractor
                extractor = get_multi_path_extractor(
                    ocr_reader=getattr(self.ocr, "easyocr", None),
                    plate_locator=getattr(self, "plate_detector", None)
                )
                img = ctx.best_crop
                if (img is None or getattr(img, "size", 0) == 0) and ctx.evidence_path and os.path.exists(ctx.evidence_path):
                    import cv2
                    img = cv2.imread(ctx.evidence_path)
                if img is not None and getattr(img, "size", 0) > 0:
                    p_disp, p_norm, p_conf, p_method = extractor.extract(img)
                    if p_disp and p_norm and p_conf >= 0.40:
                        fmt = classify_format(p_norm)
                        final = PlateConsensus(
                            text_norm=p_norm,
                            display=p_disp,
                            confidence=round(p_conf, 4),
                            format=fmt,
                            readings=1,
                            agreeing=1,
                            corrected=False,
                            reliable=True,
                            support=1.0,
                            best_reading=p_conf
                        )
                        verified = VerifiedPlate(final, "snapshot", [])
                        ctx.final = verified
                        engine = f"multi_path_{p_method}"
                        raw_text = p_norm
            except Exception as e:
                logger.debug("Multi-path extraction fallback error in _commit_result: %s", e)

        self.store.update_observation(
            ctx.observation_id, plate_raw=raw_text or None, plate_norm=final.text_norm or None,
            plate_display=final.display or None, ocr_confidence=final.confidence, ocr_engine=engine or None,
            plate_reliable=1 if final.reliable else 0, plate_verification=verified.outcome,
            result_state="final", last_seen=utc_iso(ctx.last_seen), color=ctx.color or None,
            make=ctx.make or None, model=ctx.model or None)

        if not ctx.continued:
            decision = self.resolver.finalize(ctx.vehicle_id, self._features(ctx, final, ts))
            self._apply_decision(cam, ctx, decision, ts, created=False)

        # Exactly one feed entry per vehicle: what was concluded about it.
        if final.reliable:
            self._on_reliable_plate(cam, ctx, final, ts)
        elif final:
            self._emit_event("low_confidence_plate", "plate", cam.camera_id, cam.name, ts,
                             f"{(ctx.vehicle_type or 'vehicle').capitalize()} - low-confidence plate reading "
                             f"'{final.display}' ({final.confidence:.0%}) - not confirmed",
                             ctx=ctx, vehicle_id=ctx.vehicle_id, confidence=final.confidence, plate=final,
                             details={"verification": verified.outcome})
        elif self.dedup.should_emit(self.dedup.key("vehicle_observed", cam.camera_id, ctx.vehicle_id), ts):
            self._emit_event("vehicle_observed", "observation", cam.camera_id, cam.name, ctx.first_seen,
                             f"{(ctx.vehicle_type or 'vehicle').capitalize()} observed", ctx=ctx,
                             vehicle_id=ctx.vehicle_id, confidence=ctx.detection_confidence)
        self._emit_ui(ctx)
        if self.mirror:
            self.mirror.submit_observation(ctx.observation_id)

    def _result_reading(self, ctx: TrackContext) -> Tuple[str, str]:
        """(raw text, engine label) of the reading behind the published plate."""
        verified, final = ctx.final, ctx.final_plate
        if not final:
            return "", ""
        if verified.outcome in (VERIFY_MATCH, VERIFY_SNAPSHOT) and verified.readings:
            agreeing = [r for r in verified.readings if normalize_plate(r.result.text_raw) == final.text_norm]
            if agreeing:
                best = max(agreeing, key=lambda r: r.confidence)
                suffix = "verified on snapshot" if verified.outcome == VERIFY_MATCH else "from snapshot"
                return best.result.text_raw, f"{best.result.engine} ({suffix})"
        return self._best_reading(ctx, final)

    def _find_duplicate(self, ctx: TrackContext) -> Optional[Dict[str, Any]]:
        """A vehicle already published on this camera that this track is really a part of."""
        final = ctx.final_plate
        for entry in reversed(self._recent_results.get(ctx.camera_id) or ()):
            if entry["observation_id"] == ctx.observation_id:
                if final.reliable and entry["plate"] and entry["ctx"].final_plate.reliable \
                        and not _same_vehicle_plate(final.text_norm, entry["plate"]):
                    # It took over a parked vehicle's spot, but its plate says it is another vehicle.
                    self._detach_continuation(ctx)
                    return None
                return entry                               # continues a stationary vehicle's observation
            if ctx.first_seen - entry["last_ts"] > self._duplicate_window:
                continue
            if final and entry["plate"]:
                if _same_vehicle_plate(final.text_norm, entry["plate"]):
                    return entry                           # the same plate moments ago: the same vehicle
                continue                                   # two different plates are two vehicles
            if (classes_compatible(ctx.vehicle_type, entry["ctx"].vehicle_type)
                    and _moved_together(ctx.box_history, entry["history"])):
                return entry                               # a second box around the same vehicle
        return None

    def _detach_continuation(self, ctx: TrackContext) -> None:
        """Give a track that was taken for a stationary vehicle's continuation its own observation."""
        observation_id = new_id("obs")
        decision = self.resolver.provisional(self._features(ctx, PlateConsensus(), ctx.last_seen))
        cam = self._camera_for(ctx)
        self.store.add_observation({
            "observation_id": observation_id, "vehicle_id": decision.vehicle_id, "track_uid": ctx.track_uid,
            "local_track_id": ctx.local_id, "camera_id": ctx.camera_id, "camera_name": cam.name,
            "timestamp": utc_iso(ctx.first_seen), "last_seen": utc_iso(ctx.last_seen),
            "vehicle_type": ctx.vehicle_type, "detection_confidence": round(ctx.detection_confidence, 4),
            "ocr_confidence": 0.0, "plate_reliable": 0, "association_state": decision.state,
            "association_confidence": decision.confidence, "association_evidence": decision.evidence,
            "bbox": list(ctx.bbox), "result_state": "pending"})
        self.store.move_track_reads(ctx.track_uid, observation_id)
        self.store.save_track(ctx.track_uid, vehicle_id=decision.vehicle_id)
        ctx.observation_id, ctx.vehicle_id, ctx.continued = observation_id, decision.vehicle_id, False
        ctx.association_state, ctx.association_confidence = decision.state, decision.confidence
        ctx.reliable_plate = ctx.reliable_display = ""
        ctx.watchlist_hit = False
        ctx.evidence_id = ctx.evidence_path = None

    def _fold_into(self, cam: Any, ctx: TrackContext, entry: Dict[str, Any]) -> None:
        """Record this track as part of an already published vehicle - no second record."""
        earlier: TrackContext = entry["ctx"]
        if ctx.observation_id != earlier.observation_id:
            self.store.fold_observation(ctx.observation_id, earlier.observation_id)
            if ctx.progress:                               # withdraw its in-progress row
                self._callback(self.on_progress, {"detection_id": ctx.observation_id, "result_status": "merged",
                                                  "merged_into": earlier.observation_id})
            ctx.observation_id = earlier.observation_id
        ctx.vehicle_id = self.store.resolve_vehicle_id(earlier.vehicle_id)
        self.store.save_track(ctx.track_uid, vehicle_id=ctx.vehicle_id)
        entry["last_ts"] = max(entry["last_ts"], ctx.last_seen)
        entry["history"] = deque(sorted([*entry["history"], *ctx.box_history]), maxlen=160)
        earlier.last_seen = max(earlier.last_seen, ctx.last_seen)
        self.store.update_observation(earlier.observation_id, last_seen=utc_iso(earlier.last_seen),
                                      result_state="final")

        # The published record changes only when this view settles a plate it did not have
        # (or had only from video, unchecked): the row is updated in place, never added again.
        new, old = ctx.final, earlier.final
        better = new.consensus.reliable and (
            not old.consensus.reliable or
            (new.outcome == VERIFY_MATCH and old.outcome != VERIFY_MATCH
             and new.consensus.confidence > old.consensus.confidence))
        if better and new.consensus.text_norm != old.consensus.text_norm:
            earlier.final = new
            earlier.aggregator = ctx.aggregator
            earlier.continued = False                      # decide its identity with the settled plate
            entry["plate"] = new.consensus.text_norm
            self._commit_result(cam, earlier, ctx.last_seen)
        elif self.mirror:
            self.mirror.submit_observation(earlier.observation_id)

        # From here on this track shows, and de-duplicates its movements by, the published plate.
        ctx.final = earlier.final
        ctx.vehicle_id = self.store.resolve_vehicle_id(earlier.vehicle_id)
        plate = earlier.final_plate
        if plate.reliable:
            ctx.reliable_plate, ctx.reliable_display = plate.text_norm, plate.display
            for event_type, (event_id, when) in ctx.movement_events.items():
                key = self.dedup.key(event_type, cam.camera_id, plate.text_norm)
                self.dedup.mark(key, when)
                self.store.update_event(event_id, dedup_key=key)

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
            outcome = ctx.final.outcome if ctx.final else ""
            checked = {VERIFY_MATCH: ", verified on snapshot", VERIFY_SNAPSHOT: ", read from snapshot"}.get(outcome, "")
            self._emit_event("plate_recognized", "plate", cam.camera_id, cam.name, ts,
                             f"{(ctx.vehicle_type or 'vehicle').capitalize()} {consensus.display} "
                             f"({consensus.confidence:.0%}{checked})", ctx=ctx,
                             vehicle_id=ctx.vehicle_id, confidence=consensus.confidence, plate=consensus,
                             details={"readings": consensus.readings, "agreeing": consensus.agreeing,
                                      "format": consensus.format, "corrected": consensus.corrected,
                                      "verification": outcome})
        self._check_watchlist(cam, ctx, consensus, ts)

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
        event = self._emit_event(candidate.event_type, "movement", cam.camera_id, cam.name, ts,
                                 f"{label}: vehicle {basis}", ctx=ctx, vehicle_id=ctx.vehicle_id,
                                 confidence=candidate.confidence, dedup_key=key,
                                 plate=ctx.final_plate if ctx.reliable_plate else None,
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
        """A record in the shape the original single-camera pipeline produced.

        plate_number holds a plate only when it is reliable; an unconfirmed reading
        is offered as plate_candidate (shown with '?'), never as the vehicle's plate.
        """
        consensus = ctx.final_plate
        if not consensus or not consensus.text_norm:
            alt = ctx.aggregator.consensus()
            if alt and alt.text_norm and (alt.reliable or alt.format in (FORMAT_INDIAN, FORMAT_BHARAT) or alt.confidence >= self._plate_min_conf):
                consensus = alt
        reliable = consensus.reliable
        _, engine = self._result_reading(ctx) if ctx.final else ("", "")

        is_plausible = consensus.reliable or consensus.format in (FORMAT_INDIAN, FORMAT_BHARAT) or consensus.confidence >= self._plate_min_conf
        plate_num = consensus.display if (reliable or is_plausible) else None
        plate_cand = consensus.display if (consensus and not reliable and not is_plausible and consensus.confidence >= 0.20) else None

        return {
            "detection_id": ctx.observation_id,
            "timestamp": utc_iso(ctx.first_seen),
            "last_seen": utc_iso(ctx.last_seen),
            "plate_number": plate_num,
            "plate_confidence": consensus.confidence if consensus else 0.0,
            "plate_candidate": plate_cand,
            "plate_verification": ctx.final.outcome if ctx.final else None,
            "result_status": "final" if ctx.published else (ctx.progress or "scanning"),
            "evidence_path": ctx.evidence_path,    # uploaded with the record (and stripped) by CloudMirror
            "ocr_method": engine or "none",
            "vehicle_type": (ctx.vehicle_type or "Car").capitalize(),
            "vehicle_confidence": float(ctx.detection_confidence),
            "color": ctx.color or "Unknown",
            "make": ctx.make or "Unknown",
            "model": ctx.model or "Unknown",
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
        """Hand the vehicle's record to the detections table and the legacy cloud table.

        Called once per vehicle when its result is published (and again, with the same
        detection_id, only if a later view settles a plate the record lacked).
        """
        if not ctx.observation_id:
            return
        record = self._legacy_record(ctx)
        self._callback(self.on_observation, record)
        if self.mirror:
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

        if ctx.best_crop is not None and ctx.evidence_path and ctx.best_score > ctx.evidence_score * 1.2:
            # A clearly better view turned up later: keep that as the representative snapshot.
            ctx.evidence_score = ctx.best_score
            self._submit_io(("evidence", ctx.evidence_id, ctx.evidence_path, ctx.best_crop))
            if ctx.published and self.mirror:              # its record was already sent: refresh the copy
                self.mirror.submit_snapshot(ctx.observation_id, utc_iso(ctx.first_seen), ctx.evidence_path)
        ctx.best_crop = None

        if ctx.published:
            # Decided earlier while it was still in view; the record only learns when it left.
            for entry in self._recent_results.get(camera_id) or ():
                if entry["observation_id"] == ctx.observation_id:
                    entry["last_ts"] = max(entry["last_ts"], ts)
            if self.mirror:
                self.mirror.submit_observation(ctx.observation_id)
        else:
            self._finish(cam, ctx, ts)                     # the vehicle left: decide its one result now

        plate = ctx.final_plate if ctx.final else self._consensus(ctx)
        self._recent_ended.setdefault(camera_id, deque(maxlen=50)).append({
            "end_ts": ts, "bbox": ctx.bbox, "vehicle_type": ctx.vehicle_type,
            "observation_id": ctx.observation_id, "vehicle_id": ctx.vehicle_id,
            "association_state": ctx.association_state,
            "association_confidence": ctx.association_confidence,
            "plate": plate.text_norm if plate.reliable else "", "reliable_plate": ctx.reliable_plate,
            "reliable_display": ctx.reliable_display, "evidence_id": ctx.evidence_id,
            "evidence_path": ctx.evidence_path, "evidence_score": ctx.evidence_score,
            "watchlist_hit": ctx.watchlist_hit, "embedding": ctx.embedding,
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
