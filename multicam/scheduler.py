"""
AI inference scheduling and resource budgeting.

Capture and preview run per camera, but all cameras share ONE detector and one
inference thread. The scheduler decides which camera gets the next AI pass:

- every camera has a minimum interval between passes (its configured interval,
  multiplied by a global load factor);
- among cameras that are due and have a new frame, the most overdue one (relative
  to its own interval) goes first, so under overload every camera degrades
  proportionally instead of the last ones starving;
- the selected (enlarged) camera gets a much shorter interval and extra weight.

So a 36-camera grid costs 36 decode loops but still only one inference at a time.
"""

import os
import sys
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Callable, Deque, Dict, List, Optional


@dataclass
class _CameraSlot:
    interval: float
    last_run: float = 0.0
    last_seq: int = -1
    seen_seq: int = -1               # newest frame number seen, analysed or not
    last_new_frame: float = 0.0      # when that frame turned up: tells a live camera from a dead one
    runs: Deque[float] = field(default_factory=lambda: deque(maxlen=20))


class InferenceScheduler:
    PRIORITY_INTERVAL = 0.033        # seconds between passes for the selected camera (supports up to 30 FPS)
    # Without a GPU a detection pass takes 40-50 ms: at 30 passes a second detection alone
    # would keep the CPU busy and leave nothing for reading plates. Tracking is as good at 10.
    CPU_PRIORITY_INTERVAL = 0.10
    PRIORITY_WEIGHT = 3.0
    LIVE_WINDOW_S = 3.0              # a camera with no new frame for this long is not delivering

    def __init__(self, clock: Callable[[], float] = time.time):
        self._clock = clock
        self.priority_interval = self.PRIORITY_INTERVAL
        self._live = 0                  # cameras currently delivering frames
        self._lock = threading.Lock()   # cameras are added/removed from the UI thread
        self._slots: Dict[str, _CameraSlot] = {}
        self.priority_camera: Optional[str] = None
        self.load_factor = 1.0      # >1 stretches every interval (system under pressure)
        self._durations: Deque[float] = deque(maxlen=50)

    def set_cameras(self, intervals: Dict[str, float]) -> None:
        """Replace the scheduled set. `intervals` maps camera_id -> minimum seconds between passes."""
        with self._lock:
            for camera_id in list(self._slots):
                if camera_id not in intervals:
                    del self._slots[camera_id]
            for camera_id, interval in intervals.items():
                slot = self._slots.get(camera_id)
                if slot:
                    slot.interval = max(0.02, interval)
                else:
                    self._slots[camera_id] = _CameraSlot(interval=max(0.02, interval))

    def _effective_interval(self, camera_id: str, slot: _CameraSlot) -> float:
        if camera_id == self.priority_camera:
            return min(slot.interval, self.priority_interval)
        if self.priority_camera is None:
            # With no camera selected, the AI budget (one pass per priority interval) is
            # shared by the cameras that are delivering frames. One live camera gets all of
            # it - also when other cameras are configured but offline - and a full wall
            # falls back to each camera's own interval.
            shared = self.priority_interval * max(1, self._live)
            if shared < slot.interval:
                return shared
        return slot.interval * min(2.0, self.load_factor)

    def effective_interval(self, camera_id: str) -> float:
        with self._lock:
            return self._effective_interval(camera_id, self._slots[camera_id])

    def next_camera(self, frame_seq: Callable[[str], int]) -> Optional[str]:
        """The camera that should run next, or None when nothing is due."""
        now = self._clock()
        best, best_urgency = None, 1.0
        with self._lock:
            slots = list(self._slots.items())
        seqs = {}
        for camera_id, slot in slots:
            seq = seqs[camera_id] = frame_seq(camera_id)
            if seq != slot.seen_seq:
                slot.seen_seq, slot.last_new_frame = seq, now
        self._live = sum(1 for _camera_id, slot in slots if now - slot.last_new_frame < self.LIVE_WINDOW_S)
        for camera_id, slot in slots:
            if seqs[camera_id] == slot.last_seq:
                continue                                    # nothing new to look at
            urgency = (now - slot.last_run) / self._effective_interval(camera_id, slot)
            if camera_id == self.priority_camera:
                urgency *= self.PRIORITY_WEIGHT
            if urgency >= best_urgency:
                best, best_urgency = camera_id, urgency
        return best

    def record(self, camera_id: str, seq: int, duration: float) -> None:
        with self._lock:
            slot = self._slots.get(camera_id)
            if slot is None:
                return
            now = self._clock()
            slot.last_run = now
            slot.last_seq = seq
            slot.runs.append(now)
            self._durations.append(duration)

    def achieved_fps(self, camera_id: str) -> float:
        with self._lock:
            slot = self._slots.get(camera_id)
            runs = list(slot.runs) if slot else []
        if len(runs) < 2:
            return 0.0
        span = runs[-1] - runs[0]
        if span <= 0 or self._clock() - runs[-1] > 5.0:
            return 0.0
        return (len(runs) - 1) / span

    @property
    def mean_duration(self) -> float:
        durations = list(self._durations)
        return sum(durations) / len(durations) if durations else 0.0

    @property
    def max_duration(self) -> float:
        durations = list(self._durations)
        return max(durations) if durations else 0.0

    def total_fps(self) -> float:
        with self._lock:
            camera_ids = list(self._slots)
        return sum(self.achieved_fps(c) for c in camera_ids)


class ResourceMonitor:
    """Samples CPU/memory and turns pressure into a scheduler load factor."""

    def __init__(self):
        try:
            import psutil
            self._psutil = psutil
            psutil.cpu_percent(interval=None)          # prime the counter
        except Exception:
            self._psutil = None
        self.cpu_count = os.cpu_count() or 2
        self.has_gpu = self._detect_gpu()
        self.gpu_name = self._gpu_name() if self.has_gpu else ""
        # An NVIDIA card with the CPU build of PyTorch installed: the AI runs several times
        # slower than it could. Install_Sentrix.bat installs the GPU build.
        self.gpu_unused = not self.has_gpu and self._nvidia_present()
        self.cpu_percent = 0.0
        self.memory_percent = 0.0
        self.load_factor = 1.0

    @staticmethod
    def _detect_gpu() -> bool:
        # Only consult torch if the app already loaded it: on Windows it must be
        # imported before Qt (see main.py), so it is never imported from here.
        torch = sys.modules.get("torch")
        try:
            return bool(torch is not None and torch.cuda.is_available())
        except Exception:
            return False

    @staticmethod
    def _gpu_name() -> str:
        try:
            return str(sys.modules["torch"].cuda.get_device_name(0))
        except Exception:
            return ""

    @staticmethod
    def _nvidia_present() -> bool:
        """Whether an NVIDIA driver is installed (its nvidia-smi tool exists); starts nothing."""
        import shutil
        if shutil.which("nvidia-smi"):
            return True
        return os.path.exists(os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "nvidia-smi.exe"))

    @property
    def ai_device(self) -> str:
        return f"GPU ({self.gpu_name})" if self.has_gpu and self.gpu_name else ("GPU" if self.has_gpu else "CPU")

    def available_memory_mb(self) -> float:
        if self._psutil:
            return self._psutil.virtual_memory().available / (1024 * 1024)
        return 4096.0

    def sample(self) -> float:
        """Update readings and return the new load factor (1.0 = no throttling)."""
        if self._psutil:
            self.cpu_percent = self._psutil.cpu_percent(interval=None)
            self.memory_percent = self._psutil.virtual_memory().percent
        # Only CPU load stretches the AI intervals: running AI less often frees CPU, but it
        # does not free memory, so memory pressure is reported (see recommended_max_cameras)
        # rather than used to slow detection down.
        if self.cpu_percent > 90.0:
            self.load_factor = min(2.0, self.load_factor * 1.2)
        elif self.cpu_percent < 75.0:
            self.load_factor = max(1.0, self.load_factor / 1.25)
        return self.load_factor

    LOW_MEMORY_MB = 1536.0

    def memory_is_low(self) -> bool:
        return self.available_memory_mb() < self.LOW_MEMORY_MB

    def recommended_max_cameras(self, frame_megapixels: float = 0.92) -> int:
        """Rough estimate of how many streams this machine decodes comfortably right now.

        A heuristic from free memory and CPU cores, meant as a hint for the camera
        list - not a limit that is enforced.
        """
        per_stream_mb = 45.0 + frame_megapixels * 3 * 4          # decoder + a few frame copies
        by_memory = int((self.available_memory_mb() - 512.0) / per_stream_mb)
        by_cpu = self.cpu_count * (4 if self.has_gpu else 3)
        return max(4, min(64, by_memory, by_cpu))

    def capture_fps_for(self, configured_fps: int, active_cameras: int) -> int:
        """Per-camera decode rate so total decode work stays within the CPU budget."""
        budget = self.cpu_count * 15                              # decoded frames/s the CPU can spare
        if active_cameras <= 0:
            return configured_fps
        return int(max(3, min(configured_fps, budget // active_cameras)))
