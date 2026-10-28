"""
Test doubles and synthetic scenes.

Everything here is simulated: frames are drawn rectangles, the "detector" finds
those rectangles by colour, and OCR answers are scripted. Nothing in this module
is ever used by the application itself.
"""

import shutil
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

import cv2
import numpy as np

from multicam.camera_config import CameraConfig, CameraRegistry, MemorySecretStore
from multicam.engine import MultiCameraEngine, PipelineComponents
from multicam.store import HistoryStore

FRAME_W, FRAME_H = 640, 360

COLOURS = {
    "red": (30, 30, 200),
    "blue": (200, 80, 30),
    "green": (40, 160, 40),
    "white": (240, 240, 240),
    "yellow": (30, 220, 220),
}


def make_frame(boxes: Sequence[Tuple[int, int, int, int, str]] = ()) -> np.ndarray:
    """A dark frame with one filled rectangle per (x1, y1, x2, y2, colour_name)."""
    frame = np.full((FRAME_H, FRAME_W, 3), 25, dtype=np.uint8)
    for x1, y1, x2, y2, colour in boxes:
        cv2.rectangle(frame, (x1, y1), (x2, y2), COLOURS[colour], -1)
        # A little texture so sharpness/edge based code has something to measure.
        cv2.rectangle(frame, (x1 + 6, y1 + 6), (x2 - 6, y1 + 14), (10, 10, 10), -1)
    return frame


class FakeDetector:
    """Scripted vehicle detector: returns whatever `current` holds."""

    def __init__(self):
        self.current: List[Tuple[int, int, int, int, float, str]] = []
        self.calls = 0

    def detect_vehicles(self, frame):
        self.calls += 1
        return list(self.current)


class RectangleDetector:
    """Finds the bright rectangles drawn by make_frame (for threaded stream tests)."""

    def __init__(self, vehicle_type: str = "car"):
        self.vehicle_type = vehicle_type
        self.calls = 0

    def detect_vehicles(self, frame):
        self.calls += 1
        mask = (frame.max(axis=2) > 90).astype(np.uint8)
        contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        out = []
        for cnt in contours:
            x, y, w, h = cv2.boundingRect(cnt)
            if w * h >= 1500:
                out.append((x, y, x + w, y + h, 0.9, self.vehicle_type))
        return out


class FakeOCRReader:
    """Scripted OCR. `next` is a (text, confidence) pair, a callable(image), or None."""

    def __init__(self, text: Optional[str] = None, confidence: float = 0.9):
        self.next: Any = (text, confidence) if text else None
        self.calls = 0

    def extract_with_confidence(self, image):
        self.calls += 1
        answer = self.next(image) if callable(self.next) else self.next
        return answer if answer else (None, 0.0)


class FakeColorClassifier:
    """Names the dominant colour of a crop against the make_frame palette."""

    def predict_color(self, crop):
        if crop is None or crop.size == 0:
            return "unknown"
        mean = crop.reshape(-1, 3).mean(axis=0)
        return min(COLOURS, key=lambda name: float(np.linalg.norm(mean - np.array(COLOURS[name]))))


class FakeCapture:
    """Stand-in for cv2.VideoCapture."""

    def __init__(self, frame_fn: Optional[Callable[[int], Optional[np.ndarray]]] = None,
                 opened: bool = True, fail_after: Optional[int] = None, delay: float = 0.005):
        self._frame_fn = frame_fn or (lambda i: make_frame())
        self._opened = opened
        self._fail_after = fail_after
        self._delay = delay
        self.index = 0
        self.released = False

    def isOpened(self):
        return self._opened and not self.released

    def read(self):
        time.sleep(self._delay)
        if self._fail_after is not None and self.index >= self._fail_after:
            return False, None
        frame = self._frame_fn(self.index)
        self.index += 1
        return (frame is not None), frame

    def release(self):
        self.released = True

    def set(self, *_args):
        return True

    def get(self, *_args):
        return 0.0


class FakeDynamo:
    """Records writes; can be switched to fail like an unreachable cloud."""

    def __init__(self, fail: bool = False, watchlist: Optional[List[Dict[str, Any]]] = None):
        self.fail = fail
        self._watchlist = watchlist or []
        self.detections: List[Dict[str, Any]] = []
        self.observations: Dict[str, Dict[str, Any]] = {}
        self.events: Dict[str, Dict[str, Any]] = {}
        self.alerts: List[tuple] = []
        self.lock = threading.Lock()

    def save_detection(self, record):
        with self.lock:
            self.detections.append(dict(record))
        return record.get("detection_id", "")

    def save_observation(self, observation):
        if self.fail:
            raise RuntimeError("simulated cloud outage")
        with self.lock:
            self.observations[observation["observation_id"]] = dict(observation)
        return observation["observation_id"]

    def save_movement_event(self, event):
        if self.fail:
            raise RuntimeError("simulated cloud outage")
        with self.lock:
            self.events[event["event_id"]] = dict(event)
        return event["event_id"]

    def save_alert(self, detection_id, alert_type, message):
        with self.lock:
            self.alerts.append((detection_id, alert_type, message))
        return "alert"

    def get_watchlist(self):
        if self.fail:
            raise RuntimeError("simulated cloud outage")
        return list(self._watchlist)


class Workspace:
    """A throwaway directory holding a camera registry and a history store."""

    def __init__(self):
        self.dir = Path(tempfile.mkdtemp(prefix="sentrix_test_"))
        self.secrets = MemorySecretStore()
        self.registry = CameraRegistry(self.dir / "cameras.json", secrets=self.secrets)
        self.store = HistoryStore(self.dir / "history.db", self.dir / "evidence")
        self.events: List[Dict[str, Any]] = []
        self.observations: List[Dict[str, Any]] = []
        self.statuses: List[Tuple[str, str, str]] = []
        self.watchlist_hits: List[Dict[str, Any]] = []
        self.engines: List[MultiCameraEngine] = []

    def reopen_store(self) -> HistoryStore:
        """Simulate an application restart: close and reopen the same database."""
        self.store.close()
        self.store = HistoryStore(self.dir / "history.db", self.dir / "evidence")
        self.registry = CameraRegistry(self.dir / "cameras.json", secrets=self.secrets)
        return self.store

    def add_camera(self, name: str, source: str = "0", **kwargs) -> CameraConfig:
        return self.registry.add(CameraConfig(name=name, source=source, **kwargs))

    def engine(self, components: Optional[PipelineComponents] = None,
               settings: Optional[Dict[str, Any]] = None, synchronous: bool = True,
               **kwargs) -> MultiCameraEngine:
        base = {"ocr_enabled": True, "color_detection_enabled": True, "make_model_enabled": False,
                "confidence_threshold": 0.5}
        base.update(settings or {})
        engine = MultiCameraEngine(self.registry, self.store, base, components,
                                   synchronous=synchronous, **kwargs)
        engine.on_event = self.events.append
        engine.on_observation = self.observations.append
        engine.on_camera_status = lambda *a: self.statuses.append(a)
        engine.on_watchlist_hit = self.watchlist_hits.append
        engine.prepare()
        if synchronous:
            engine.sync_cameras(start_streams=False)
        self.engines.append(engine)
        return engine

    def event_types(self, category: Optional[str] = None) -> List[str]:
        return [e["event_type"] for e in self.events if category is None or e["category"] == category]

    def cleanup(self):
        for engine in self.engines:
            try:
                engine.stop()
            except Exception:
                pass
        try:
            self.store.close()
        except Exception:
            pass
        shutil.rmtree(self.dir, ignore_errors=True)


def drive_vehicle(engine: MultiCameraEngine, detector: FakeDetector, camera_id: str, *,
                  start: float, colour: str = "red", vehicle_type: str = "car",
                  path: Sequence[Tuple[int, int]] = ((100, 60), (100, 250)),
                  steps: int = 12, dt: float = 0.25, size: Tuple[int, int] = (140, 90),
                  confidence: float = 0.9, end_track: bool = True) -> float:
    """Move one synthetic vehicle along `path` on one camera. Returns the end time."""
    (x0, y0), (x1, y1) = path
    w, h = size
    ts = start
    for i in range(steps):
        f = i / float(max(1, steps - 1))
        x, y = int(x0 + (x1 - x0) * f), int(y0 + (y1 - y0) * f)
        box = (x, y, min(FRAME_W - 1, x + w), min(FRAME_H - 1, y + h))
        detector.current = [(*box, confidence, vehicle_type)]
        engine.process_frame(camera_id, make_frame([(*box, colour)]), ts)
        ts += dt
    if end_track:
        ts = clear_camera(engine, detector, camera_id, ts)
    return ts


def clear_camera(engine: MultiCameraEngine, detector: FakeDetector, camera_id: str, start: float,
                 seconds: float = 4.5, dt: float = 0.5) -> float:
    """Feed empty frames until every track on the camera has timed out."""
    detector.current = []
    ts = start
    for _ in range(int(seconds / dt) + 1):
        engine.process_frame(camera_id, make_frame(), ts)
        ts += dt
    return ts
