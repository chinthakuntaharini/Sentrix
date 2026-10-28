"""
Background mirror from the local history store to DynamoDB.

All DynamoDB I/O for the multi-camera pipeline happens on this thread so a slow
or unreachable cloud never stalls detection. The local store is the source of
truth: anything that fails to upload stays flagged unsynced there and is retried
on the next sweep, including after an application restart.

It also keeps a cached copy of the watchlist, so plate checks never hit the
network from the detection path, and uploads each published vehicle's snapshot
(to the private S3 bucket the web dashboard reads) before its record.
"""

import logging
import os
import queue
import threading
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

from multicam.plate_text import normalize_plate
from multicam.store import HistoryStore

logger = logging.getLogger(__name__)

_DROP_FIELDS = ("synced",)


def _clean(row: Dict[str, Any]) -> Dict[str, Any]:
    return {k: v for k, v in row.items() if k not in _DROP_FIELDS and v is not None}


class CloudMirror:
    SNAPSHOT_WAIT_ATTEMPTS = 5          # the snapshot file is written on another thread: wait for it
    SNAPSHOT_WAIT_S = 2.0

    def __init__(self, db_manager: Any, store: HistoryStore, retry_interval_s: float = 60.0,
                 watchlist_ttl_s: float = 30.0, clock: Callable[[], float] = time.time,
                 upload_snapshots: bool = True):
        self.db = db_manager
        self.store = store
        self.retry_interval_s = retry_interval_s
        self.watchlist_ttl_s = watchlist_ttl_s
        self.upload_snapshots = upload_snapshots
        self._clock = clock
        self._deferred: List[Tuple[float, tuple]] = []      # (not before, job)
        self._deferred_lock = threading.Lock()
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
        """Write to the original Sentrix-detections table (keeps the web dashboard fed).

        An 'evidence_path' in the record is the vehicle's snapshot on this computer: it is
        uploaded first and the record then points to the uploaded copy.
        """
        self._submit(("legacy", dict(record), 0))

    def submit_snapshot(self, detection_id: str, timestamp: str, path: str, delay: float = 3.0) -> None:
        """Replace an uploaded snapshot with a better view (written to `path` shortly)."""
        if self.enabled:
            self._defer(("snapshot", detection_id, timestamp, path), delay)

    def _defer(self, job: tuple, delay: float) -> None:
        with self._deferred_lock:
            self._deferred.append((self._clock() + delay, job))

    def _due_jobs(self, everything: bool = False) -> List[tuple]:
        now = self._clock()
        with self._deferred_lock:
            due = [job for when, job in self._deferred if everything or when <= now]
            self._deferred = [] if everything else [(w, j) for w, j in self._deferred if w > now]
        return due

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
        for job in self._due_jobs(everything=True):
            self._queue_put(job)
        while time.time() < deadline:
            try:
                self._handle(self._queue.get_nowait(), final=True)
            except queue.Empty:
                break
            except Exception:
                break

    def _queue_put(self, job: tuple) -> None:
        try:
            self._queue.put_nowait(job)
        except queue.Full:
            pass

    def _housekeeping(self) -> None:
        for job in self._due_jobs():
            self._handle(job)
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

    def _handle(self, job: tuple, final: bool = False) -> None:
        kind = job[0]
        if kind == "legacy":
            record, attempts = dict(job[1]), job[2] if len(job) > 2 else 0
            path = record.pop("evidence_path", None)
            if path and self._can_upload():
                if not os.path.isfile(path) and attempts < self.SNAPSHOT_WAIT_ATTEMPTS and not final:
                    self._defer(("legacy", {**record, "evidence_path": path}, attempts + 1), self.SNAPSHOT_WAIT_S)
                    return
                uploaded = self._upload(record.get("detection_id", ""), record.get("timestamp", ""), path)
                if uploaded:
                    record["snapshot_bucket"], record["snapshot_key"] = uploaded
            self.db.save_detection(record)               # buffers internally on failure
        elif kind == "snapshot":
            if self._can_upload():
                self._upload(job[1], job[2], job[3])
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

    def _can_upload(self) -> bool:
        return self.upload_snapshots and hasattr(self.db, "upload_snapshot")

    def _upload(self, detection_id: str, timestamp: str, path: str) -> Optional[Tuple[str, str]]:
        """Upload one snapshot; None when it is missing or the upload failed (the record goes anyway)."""
        try:
            with open(path, "rb") as f:
                data = f.read()
            return self.db.upload_snapshot(detection_id, data, timestamp)
        except Exception as e:
            self.last_error = f"Snapshot upload failed: {str(e)[:160]}"
            logger.debug(self.last_error)
            return None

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
