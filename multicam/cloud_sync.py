"""
Background mirror from the local history store to DynamoDB.

All DynamoDB I/O for the multi-camera pipeline happens on this thread so a slow
or unreachable cloud never stalls detection. The local store is the source of
truth: anything that fails to upload stays flagged unsynced there and is retried
on the next sweep, including after an application restart.

It also keeps a cached copy of the watchlist, so plate checks never hit the
network from the detection path.
"""

import logging
import queue
import threading
import time
from typing import Any, Callable, Dict, List, Optional

from multicam.plate_text import normalize_plate
from multicam.store import HistoryStore

logger = logging.getLogger(__name__)

_DROP_FIELDS = ("synced",)


def _clean(row: Dict[str, Any]) -> Dict[str, Any]:
    return {k: v for k, v in row.items() if k not in _DROP_FIELDS and v is not None}


class CloudMirror:
    def __init__(self, db_manager: Any, store: HistoryStore, retry_interval_s: float = 60.0,
                 watchlist_ttl_s: float = 30.0, clock: Callable[[], float] = time.time):
        self.db = db_manager
        self.store = store
        self.retry_interval_s = retry_interval_s
        self.watchlist_ttl_s = watchlist_ttl_s
        self._clock = clock
        self._queue: "queue.Queue" = queue.Queue(maxsize=1000)
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._backoff_until = 0.0
        self._last_sweep = 0.0
        self._last_watchlist = 0.0
        self._watchlist: List[Dict[str, Any]] = []
        self.synced_count = 0
        self.failed_count = 0
        self.last_error = ""

    @property
    def enabled(self) -> bool:
        return self.db is not None

    # ------------------------------------------------------------------

    def start(self) -> None:
        if not self.enabled or (self._thread and self._thread.is_alive()):
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="SentrixCloudMirror", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        self._stop.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout)
        self._thread = None

    def _submit(self, job: tuple) -> None:
        if not self.enabled:
            return
        try:
            self._queue.put_nowait(job)
        except queue.Full:
            pass          # still flagged unsynced locally; the sweep will pick it up

    def submit_observation(self, observation_id: str) -> None:
        self._submit(("observation", observation_id))

    def submit_event(self, event_id: str) -> None:
        self._submit(("event", event_id))

    def submit_legacy_detection(self, record: Dict[str, Any]) -> None:
        """Write to the original Sentrix-detections table (keeps the web dashboard fed)."""
        self._submit(("legacy", dict(record)))

    def submit_alert(self, detection_id: str, alert_type: str, message: str) -> None:
        self._submit(("alert", detection_id, alert_type, message))

    def watchlist(self) -> List[Dict[str, Any]]:
        """Cached watchlist entries with an added normalised 'plate_norm' field."""
        return self._watchlist

    # ------------------------------------------------------------------

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                job = self._queue.get(timeout=1.0)
            except queue.Empty:
                job = None
            try:
                if job:
                    self._handle(job)
                self._housekeeping()
            except Exception as e:                      # never let the mirror thread die
                logger.debug(f"Cloud mirror error: {e}")
        # Best effort: flush what is already queued, without waiting on a dead network.
        deadline = time.time() + 3.0
        while time.time() < deadline:
            try:
                self._handle(self._queue.get_nowait())
            except queue.Empty:
                break
            except Exception:
                break

    def _housekeeping(self) -> None:
        now = self._clock()
        if now - self._last_watchlist >= self.watchlist_ttl_s:
            self._last_watchlist = now
            self._refresh_watchlist()
        if now - self._last_sweep >= self.retry_interval_s and now >= self._backoff_until:
            self._last_sweep = now
            for obs in self.store.unsynced_observations(50):
                if not self._push_observation(obs):
                    return
            for event in self.store.unsynced_events(50):
                if not self._push_event(event):
                    return

    def _refresh_watchlist(self) -> None:
        try:
            entries = self.db.get_watchlist() or []
            self._watchlist = [{**e, "plate_norm": normalize_plate(e.get("plate_number"))} for e in entries]
        except Exception as e:
            logger.debug(f"Watchlist refresh failed: {e}")

    def _handle(self, job: tuple) -> None:
        kind = job[0]
        if kind == "legacy":
            self.db.save_detection(job[1])               # buffers internally on failure
        elif kind == "alert":
            self.db.save_alert(job[1], job[2], job[3])
        elif self._clock() < self._backoff_until:
            return                                       # cloud recently failed; leave for the sweep
        elif kind == "observation":
            obs = self.store.get_observation(job[1])
            if obs:
                self._push_observation(obs)
        elif kind == "event":
            rows = [e for e in self.store.unsynced_events(200) if e["event_id"] == job[1]]
            if rows:
                self._push_event(rows[0])

    def _failed(self, error: Exception) -> bool:
        self.failed_count += 1
        self.last_error = str(error)[:200]
        self._backoff_until = self._clock() + self.retry_interval_s
        logger.debug(f"Cloud mirror write failed, will retry: {self.last_error}")
        return False

    def _push_observation(self, obs: Dict[str, Any]) -> bool:
        try:
            self.db.save_observation(_clean(obs))
            self.store.mark_synced("observations", obs["observation_id"])
            self.synced_count += 1
            return True
        except Exception as e:
            return self._failed(e)

    def _push_event(self, event: Dict[str, Any]) -> bool:
        try:
            self.db.save_movement_event(_clean(event))
            self.store.mark_synced("events", event["event_id"])
            self.synced_count += 1
            return True
        except Exception as e:
            return self._failed(e)
