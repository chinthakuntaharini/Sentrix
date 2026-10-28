"""
Fixed data and an in-memory stand-in for DynamoDB, used by the website tests.

The records imitate what DynamoDB returns (Decimal numbers, missing attributes).
They are test fixtures, never shown by the application.
"""

import copy
import threading
import uuid
from decimal import Decimal
from typing import Any, Dict, List, Optional


def _det(detection_id, timestamp, plate, vtype, make, model, color, camera, conf="0.91", hit=False):
    record = {
        "detection_id": detection_id, "timestamp": timestamp, "plate_number": plate,
        "plate_confidence": Decimal(conf), "vehicle_type": vtype, "vehicle_confidence": Decimal("0.93"),
        "camera_source": camera, "synced": "true", "watchlist_hit": hit,
    }
    for key, value in (("make", make), ("model", model), ("color", color)):
        if value is not None:
            record[key] = value
    return record


# 12 detections of 5 vehicles over several days (>= 10, so the legacy seed fallback stays inactive).
LEGACY_DETECTIONS: List[Dict[str, Any]] = [
    _det("d01", "2026-10-09T03:10:00+00:00", "MH12DE1433", "car", "Honda", "City", "white", "Gate 1"),
    _det("d02", "2026-10-10T03:12:00+00:00", "MH12DE1433", "car", "Honda", "City", "white", "Gate 1"),
    _det("d03", "2026-10-11T03:14:00+00:00", "MH12DE1433", "car", "Honda", "City", "white", "Gate 1", "0.95"),
    _det("d04", "2026-10-11T12:40:00+00:00", "MH12DE1433", "car", "Honda", "City", "white", "Exit Gate"),
    _det("d05", "2026-10-10T04:05:00+00:00", "KA 02 MN 1826", "car", "Toyota", "Innova", "silver", "Gate 1", "0.88"),
    _det("d06", "2026-10-11T04:02:00+00:00", "KA 02 MN 1826", "car", "Toyota", "Innova", "silver", "North Road"),
    _det("d07", "2026-10-11T09:30:00+00:00", "HR26DQ5511", "car", "Maruti", "Baleno", "blue", "Gate 1", "0.83", True),
    _det("d08", "2026-10-12T09:31:00+00:00", "HR26DQ5511", "car", "Maruti", "Baleno", "blue", "North Road", "0.86", True),
    _det("d09", "2026-10-12T03:20:00+00:00", "TS09FA4040", "truck", None, None, "red", "Gate 1", "0.79"),
    _det("d10", "2026-10-12T05:45:00+00:00", "22BH1234AA", "car", "Skoda", "Kushaq", "white", "Parking Area"),
    _det("d11", "2026-10-12T11:15:00+00:00", "TS09FA4040", "truck", None, None, "red", "Exit Gate", "0.81"),
    _det("d12", "2026-10-12T12:05:00+00:00", "RJ14CA7744", "motorcycle", "Royal Enfield", "Classic 350", None, "Gate 1"),
]

LEGACY_WATCHLIST: List[Dict[str, Any]] = [
    {"entry_id": "w-1", "plate_number": "HR26DQ5511", "reason": "Parking restriction",
     "created_at": "2026-10-08T10:00:00+00:00"},
]


class FakeWebDynamo:
    """In-memory replacement for DynamoDBManager as used by web/app.py."""

    detections_table_name = "Sentrix-detections"
    watchlist_table_name = "Sentrix-watchlist"
    observations_table_name = "Sentrix-observations"
    events_table_name = "Sentrix-events"
    region = "us-east-1"
    database_mode = "cloud"

    def __init__(self, detections: Optional[List[Dict[str, Any]]] = None,
                 watchlist: Optional[List[Dict[str, Any]]] = None, online: bool = True):
        self.detections = copy.deepcopy(LEGACY_DETECTIONS if detections is None else detections)
        self.snapshots: Dict[Any, bytes] = {}          # (bucket, key) -> JPEG bytes, an S3 stand-in
        self.watchlist = copy.deepcopy(LEGACY_WATCHLIST if watchlist is None else watchlist)
        self.observations: List[Dict[str, Any]] = []
        self.events: List[Dict[str, Any]] = []
        self.online = online
        self.fail = False                 # simulate an unreachable database
        self.calls: List[str] = []
        self._lock = threading.Lock()

    # -- behaviour of the original manager: swallow errors ---------------

    def is_online(self) -> bool:
        return self.online and not self.fail

    def get_recent_detections(self, limit: int = 100) -> List[Dict[str, Any]]:
        self.calls.append("get_recent_detections")
        if self.fail:
            return []
        items = sorted(copy.deepcopy(self.detections), key=lambda x: str(x.get("timestamp", "")), reverse=True)
        return items[:limit]

    def get_watchlist(self) -> List[Dict[str, Any]]:
        self.calls.append("get_watchlist")
        return [] if self.fail else copy.deepcopy(self.watchlist)

    def save_watchlist_entry(self, entry: Dict[str, Any]) -> str:
        self.calls.append("save_watchlist_entry")
        entry.setdefault("entry_id", str(uuid.uuid4()))
        if "plate_number" in entry:
            entry["plate_number"] = "".join(c for c in str(entry["plate_number"]).upper() if c.isalnum())[:12]
        entry.setdefault("created_at", "2026-10-12T12:30:00+00:00")
        if not self.fail:
            with self._lock:
                self.watchlist.append(dict(entry))
        return entry["entry_id"]

    def delete_watchlist_entry(self, entry_id: str) -> None:
        self.calls.append("delete_watchlist_entry")
        if not self.fail:
            with self._lock:
                self.watchlist = [w for w in self.watchlist if w.get("entry_id") != entry_id]

    # -- strict variants: raise instead of hiding failures ----------------

    def _check(self) -> None:
        if self.fail:
            raise RuntimeError("Could not connect to the endpoint URL")

    # snapshots (S3 stand-in, see self.snapshots) and deleting
    def get_snapshot(self, bucket: str, key: str) -> Optional[bytes]:
        return self.snapshots.get((bucket, key))

    def delete_detection(self, detection_id: str, timestamp: Optional[str] = None) -> bool:
        before = len(self.detections)
        gone = [d for d in self.detections if d.get("detection_id") == detection_id
                and (not timestamp or d.get("timestamp") == timestamp)]
        self.detections = [d for d in self.detections if d not in gone]
        for d in gone:
            self.snapshots.pop((d.get("snapshot_bucket"), d.get("snapshot_key")), None)
        return len(self.detections) < before

    def search_detections(self, plate: str) -> List[Dict[str, Any]]:
        return [d for d in self.detections if str(d.get("plate_number", "")).upper() == plate.strip().upper()]

    def get_recent_detections_strict(self, limit: int = 100) -> List[Dict[str, Any]]:
        self.calls.append("get_recent_detections_strict")
        self._check()
        items = sorted(copy.deepcopy(self.detections), key=lambda x: str(x.get("timestamp", "")), reverse=True)
        return items[:limit]

    def get_watchlist_strict(self) -> List[Dict[str, Any]]:
        self.calls.append("get_watchlist_strict")
        self._check()
        return copy.deepcopy(self.watchlist)

    def save_watchlist_entry_strict(self, entry: Dict[str, Any]) -> str:
        self._check()
        return self.save_watchlist_entry(entry)

    def delete_watchlist_entry_strict(self, entry_id: str) -> None:
        self._check()
        self.delete_watchlist_entry(entry_id)

    # -- multi-camera mirrors ---------------------------------------------

    def query_observations_by_plate(self, plate_norm: str, limit: int = 500) -> List[Dict[str, Any]]:
        if self.fail:
            return []
        norm = "".join(c for c in str(plate_norm).upper() if c.isalnum())
        return [copy.deepcopy(o) for o in self.observations if o.get("plate_norm") == norm][:limit]

    def query_events_by_vehicle(self, vehicle_id: str, limit: int = 500) -> List[Dict[str, Any]]:
        if self.fail:
            return []
        return [copy.deepcopy(e) for e in self.events if e.get("vehicle_id") == vehicle_id][:limit]
