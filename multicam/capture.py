"""
Camera stream worker.

One background thread per camera. The thread keeps only the *latest* frame, so
memory stays bounded however slow the consumers are, and preview/AI consumers
never block capture. A lost source is retried forever with exponential backoff
while the camera stays enabled; one failing camera never affects the others.
"""

import logging
import os
import socket
import sys
import threading
import time
from typing import Any, Callable, Optional, Tuple, Union
from urllib.parse import urlsplit

import numpy as np

from multicam.camera_config import redact_source, redact_text

logger = logging.getLogger(__name__)

STATUS_CONNECTING = "connecting"
STATUS_ONLINE = "online"
STATUS_RECONNECTING = "reconnecting"
STATUS_OFFLINE = "offline"
STATUS_STOPPED = "stopped"

_VIDEO_EXTENSIONS = {'.mp4', '.avi', '.mov', '.mkv', '.wmv', '.flv', '.webm', '.m4v', '.ts'}


def is_video_file(source: Any) -> bool:
    if isinstance(source, int):
        return False
    return os.path.splitext(str(source))[1].lower() in _VIDEO_EXTENSIONS


_NETWORK_PORTS = {"rtsp": 554, "rtsps": 322, "rtmp": 1935, "http": 80, "https": 443}
NETWORK_OPEN_TIMEOUT_MS = 8000
NETWORK_READ_TIMEOUT_MS = 8000


def probe_network_source(source: Any, timeout: float = 3.0) -> Optional[str]:
    """Quick TCP reachability check for a network stream.

    Returns an error message when the camera's host/port cannot be reached, or
    None when it can (or when the source is not a TCP network stream).

    Why: OpenCV's FFmpeg backend opens streams under a process-wide lock, and an
    unreachable RTSP camera blocks inside that open for a long time. Without this
    check one dead camera would stop every other camera from (re)connecting.
    """
    if isinstance(source, int) or "://" not in str(source):
        return None
    try:
        parts = urlsplit(str(source))
        scheme = (parts.scheme or "").lower()
        host = parts.hostname
        if scheme not in _NETWORK_PORTS or not host:
            return None
        port = parts.port or _NETWORK_PORTS[scheme]
    except ValueError:
        return None
    try:
        socket.create_connection((host, port), timeout=timeout).close()
        return None
    except OSError as e:
        reason = "timed out" if isinstance(e, socket.timeout) else (e.strerror or e.__class__.__name__)
        return f"Cannot reach {host}:{port} ({reason})"


def default_capture_factory(source: Union[int, str]):
    """Open an OpenCV capture the same way the single-camera CaptureThread does."""
    import cv2
    src = int(source) if (isinstance(source, int) or (isinstance(source, str) and str(source).strip().isdigit())) else source
    if isinstance(src, int):
        # DirectShow avoids MSMF failures with virtual cameras (Iriun, OBS, ...)
        cap = cv2.VideoCapture(src, cv2.CAP_DSHOW) if sys.platform == "win32" else cv2.VideoCapture(src)
    elif "://" in str(src):
        # Bound how long a stalled network stream may block connect and read.
        params = []
        for prop, value in (("CAP_PROP_OPEN_TIMEOUT_MSEC", NETWORK_OPEN_TIMEOUT_MS),
                            ("CAP_PROP_READ_TIMEOUT_MSEC", NETWORK_READ_TIMEOUT_MS)):
            if hasattr(cv2, prop):
                params += [getattr(cv2, prop), value]
        try:
            cap = cv2.VideoCapture(str(source), cv2.CAP_FFMPEG, params) if params else cv2.VideoCapture(str(source))
        except Exception:
            cap = cv2.VideoCapture(str(source))
    else:
        cap = cv2.VideoCapture(str(source))
    try:
        cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
    except Exception:
        pass
    return cap


class CameraStream:
    """Background reader for one camera source."""

    def __init__(self, camera_id: str, source: Union[int, str], name: str = "",
                 fps_limit: int = 15, max_width: int = 1920,
                 capture_factory: Optional[Callable[[Any], Any]] = None,
                 on_status: Optional[Callable[[str, str, str], None]] = None,
                 loop_files: bool = True,
                 reconnect_initial_s: float = 1.0, reconnect_max_s: float = 30.0):
        self.camera_id = camera_id
        self.source = source
        self.name = name or camera_id
        self.fps_limit = max(1, int(fps_limit))
        self.max_width = int(max_width)
        self.loop_files = loop_files
        self._factory = capture_factory or default_capture_factory
        self._probe_network = capture_factory is None     # only real OpenCV captures need it
        self._open_error = ""
        self._on_status = on_status
        self._reconnect_initial = reconnect_initial_s
        self._reconnect_max = reconnect_max_s
        self._is_file = is_video_file(source)

        self._lock = threading.Lock()
        self._frame: Optional[np.ndarray] = None
        self._seq = 0
        self._frame_time = 0.0

        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._cap = None

        self.status = STATUS_STOPPED
        self.last_error = ""
        self.reconnect_count = 0
        self.fps = 0.0
        self._fps_window_start = 0.0
        self._fps_window_frames = 0

    # ------------------------------------------------------------------
    # Control
    # ------------------------------------------------------------------

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name=f"SentrixCam-{self.camera_id}", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 3.0) -> None:
        self._stop.set()
        thread = self._thread
        if thread and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout)
            if thread.is_alive():
                # Typically blocked inside an RTSP connect; it is a daemon thread and
                # exits by itself once OpenCV returns.
                logger.warning(f"Camera '{self.name}' capture thread still closing")
        self._thread = None
        self._set_status(STATUS_STOPPED, "")

    def is_running(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    # ------------------------------------------------------------------
    # Consumers
    # ------------------------------------------------------------------

    def read_latest(self) -> Tuple[Optional[np.ndarray], int, float]:
        """Latest (frame, sequence number, capture time). Frames are never mutated in place."""
        with self._lock:
            return self._frame, self._seq, self._frame_time

    # ------------------------------------------------------------------
    # Worker
    # ------------------------------------------------------------------

    def _set_status(self, status: str, message: str = "") -> None:
        message = redact_text(message) if message else ""
        changed = status != self.status
        self.status = status
        self.last_error = message if status in (STATUS_RECONNECTING, STATUS_OFFLINE) else ""
        if changed and self._on_status:
            try:
                self._on_status(self.camera_id, status, message)
            except Exception as e:
                logger.debug(f"status callback error: {e}")

    def _open(self) -> bool:
        self._open_error = f"Cannot open {redact_source(self.source)}"
        try:
            if self._probe_network:
                unreachable = probe_network_source(self.source)
                if unreachable:
                    self._open_error = unreachable
                    return False
            cap = self._factory(self.source)
            if cap is None or not cap.isOpened():
                self._release(cap)
                return False
            if self._is_file:
                try:
                    import cv2
                    fps = float(cap.get(cv2.CAP_PROP_FPS))
                    if 1.0 <= fps <= 120.0:
                        self.fps_limit = max(self.fps_limit, int(round(fps)))
                except Exception:
                    pass
            ok, frame = cap.read()
            if not ok or frame is None:
                self._release(cap)
                self._open_error = f"Connected to {redact_source(self.source)} but received no video"
                return False
            self._cap = cap
            self._publish(frame)
            return True
        except Exception as e:
            logger.warning(f"Camera '{self.name}' open failed: {redact_text(e)}")
            return False

    @staticmethod
    def _release(cap) -> None:
        try:
            if cap is not None:
                cap.release()
        except Exception:
            pass

    def _publish(self, frame: np.ndarray) -> None:
        if self.max_width and frame.shape[1] > self.max_width:
            import cv2
            scale = self.max_width / float(frame.shape[1])
            frame = cv2.resize(frame, (self.max_width, max(1, int(frame.shape[0] * scale))),
                               interpolation=cv2.INTER_LINEAR)
        now = time.time()
        with self._lock:
            self._frame = frame
            self._seq += 1
            self._frame_time = now
        self._fps_window_frames += 1
        if now - self._fps_window_start >= 2.0:
            if self._fps_window_start:
                self.fps = self._fps_window_frames / (now - self._fps_window_start)
            self._fps_window_start = now
            self._fps_window_frames = 0

    def _native_interval(self) -> float:
        """Seconds per frame for a video file (0 for live sources)."""
        if not self._is_file or self._cap is None:
            return 0.0
        try:
            import cv2
            fps = float(self._cap.get(cv2.CAP_PROP_FPS))
        except Exception:
            fps = 0.0
        return 1.0 / fps if 1.0 <= fps <= 240.0 else 1.0 / 25.0

    def _grab(self) -> bool:
        cap = self._cap
        if hasattr(cap, "grab"):
            return bool(cap.grab())
        return True

    def _retrieve(self) -> Tuple[bool, Optional[np.ndarray]]:
        cap = self._cap
        if hasattr(cap, "grab") and hasattr(cap, "retrieve"):
            return cap.retrieve()
        return cap.read()

    def _run(self) -> None:
        backoff = self._reconnect_initial
        first = True
        logger.info(f"Camera '{self.name}' starting: {redact_source(self.source)}")
        while not self._stop.is_set():
            if first:
                self._set_status(STATUS_CONNECTING, "")
            if not self._open():
                first = False
                # Stays "offline" across retries so a dead camera raises one health event, not many.
                self._set_status(STATUS_OFFLINE, self._open_error)
                if self._stop.wait(backoff):
                    break
                backoff = min(backoff * 2, self._reconnect_max)
                continue

            first = False
            backoff = self._reconnect_initial
            self._set_status(STATUS_ONLINE, "")
            reason = self._read_loop()
            self._release(self._cap)
            self._cap = None
            if self._stop.is_set() or reason == "finished":
                break
            self.reconnect_count += 1
            self.last_error = reason
            logger.warning(f"Camera '{self.name}' lost: {reason}")
            self._set_status(STATUS_RECONNECTING, reason)
            if self._stop.wait(backoff):
                break

        self._release(self._cap)
        self._cap = None
        if self.status != STATUS_STOPPED:
            self._set_status(STATUS_STOPPED, "")
        logger.info(f"Camera '{self.name}' stopped")

    def _read_loop(self) -> str:
        """Read until the source fails. Returns the failure reason."""
        publish_interval = 1.0 / self.fps_limit
        native_interval = self._native_interval()
        last_publish = 0.0

        if self._is_file:
            next_frame_time = time.perf_counter() + (native_interval or 0.033)
            while not self._stop.is_set():
                try:
                    ok, frame = self._cap.read()
                    if not ok or frame is None:
                        if self.loop_files:
                            import cv2
                            self._cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
                            ok, frame = self._cap.read()
                            if not ok or frame is None:
                                return "finished"
                        else:
                            return "finished"
                    self._publish(frame)
                except Exception as e:
                    return f"Capture error: {redact_text(e)}"

                if native_interval:
                    now = time.perf_counter()
                    remaining = next_frame_time - now
                    if remaining > 0.001:
                        if self._stop.wait(remaining):
                            break
                    elif remaining < -0.1:
                        next_frame_time = now
                    next_frame_time += native_interval
            return "stopped"

        while not self._stop.is_set():
            loop_start = time.perf_counter()
            try:
                # grab() every frame keeps live streams from buffering stale video;
                # the (expensive) decode in retrieve() only happens at fps_limit.
                if not self._grab():
                    return "Stream stopped delivering frames"
                now = time.perf_counter()
                if now - last_publish >= publish_interval:
                    ok, frame = self._retrieve()
                    if not ok or frame is None:
                        return "Stream stopped delivering frames"
                    self._publish(frame)
                    last_publish = now
                elif not native_interval and self._stop.wait(0.002):
                    break
            except Exception as e:
                return f"Capture error: {redact_text(e)}"

            if native_interval:
                remaining = native_interval - (time.perf_counter() - loop_start)
                if remaining > 0.001 and self._stop.wait(remaining):
                    break
        return "stopped"
