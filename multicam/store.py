"""
Persistent vehicle history store (SQLite).

Why SQLite next to DynamoDB: the existing DynamoDB layer only keeps an in-memory
buffer when the cloud is unreachable, cannot do partial plate search, and loses
unsynced data on restart. The history store is therefore the local source of
truth (stdlib `sqlite3`, no new dependency); `multicam.cloud_sync` mirrors
observations and events to DynamoDB when it is available.

Logical records (one table each): vehicles (persistent identities), tracks
(camera-local), observations, plate_reads (every OCR reading, never
overwritten), associations (cross-camera links and their review state), events,
evidence (image references), camera_health.

All timestamps are UTC ISO-8601 strings (see multicam.timeutil).
"""

import json
import logging
import os
import sqlite3
import threading
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple, Union

try:
    import numpy as np
except ImportError:
    np = None

from multicam.timeutil import utc_iso

logger = logging.getLogger(__name__)

SCHEMA_VERSION = 1

STATE_CONFIRMED = "confirmed"
STATE_PROBABLE = "probable"
STATE_UNRESOLVED = "unresolved"
STATE_REJECTED = "rejected"

MOVEMENT_EVENTS = ("entry", "exit", "zone_crossing")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);

CREATE TABLE IF NOT EXISTS vehicles (
    vehicle_id TEXT PRIMARY KEY,
    plate_norm TEXT,
    plate_display TEXT,
    plate_confidence REAL DEFAULT 0,
    identity_state TEXT NOT NULL DEFAULT 'unresolved',
    vehicle_type TEXT,
    color TEXT,
    make TEXT,
    model TEXT,
    first_seen TEXT,
    last_seen TEXT,
    first_camera_id TEXT,
    last_camera_id TEXT,
    observation_count INTEGER DEFAULT 0,
    embedding BLOB,
    embedding_count INTEGER DEFAULT 0,
    merged_into TEXT,
    created_at TEXT,
    updated_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_vehicles_plate ON vehicles(plate_norm);
CREATE INDEX IF NOT EXISTS idx_vehicles_last_seen ON vehicles(last_seen);

CREATE TABLE IF NOT EXISTS tracks (
    track_uid TEXT PRIMARY KEY,
    camera_id TEXT NOT NULL,
    local_track_id INTEGER,
    vehicle_id TEXT,
    first_seen TEXT,
    last_seen TEXT,
    vehicle_type TEXT,
    tracking_confidence REAL,
    hits INTEGER DEFAULT 0,
    status TEXT DEFAULT 'active'
);
CREATE INDEX IF NOT EXISTS idx_tracks_vehicle ON tracks(vehicle_id);

CREATE TABLE IF NOT EXISTS observations (
    observation_id TEXT PRIMARY KEY,
    vehicle_id TEXT NOT NULL,
    track_uid TEXT,
    local_track_id INTEGER,
    camera_id TEXT NOT NULL,
    camera_name TEXT,
    timestamp TEXT NOT NULL,
    last_seen TEXT,
    vehicle_type TEXT,
    color TEXT,
    make TEXT,
    model TEXT,
    detection_confidence REAL,
    tracking_confidence REAL,
    plate_raw TEXT,
    plate_norm TEXT,
    plate_display TEXT,
    ocr_confidence REAL DEFAULT 0,
    ocr_engine TEXT,
    plate_reliable INTEGER DEFAULT 0,
    association_state TEXT,
    association_confidence REAL DEFAULT 0,
    association_evidence TEXT,
    evidence_id TEXT,
    bbox TEXT,
    synced INTEGER DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_obs_plate ON observations(plate_norm, timestamp);
CREATE INDEX IF NOT EXISTS idx_obs_vehicle ON observations(vehicle_id, timestamp);
CREATE INDEX IF NOT EXISTS idx_obs_camera ON observations(camera_id, timestamp);
CREATE INDEX IF NOT EXISTS idx_obs_time ON observations(timestamp);

CREATE TABLE IF NOT EXISTS plate_reads (
    read_id INTEGER PRIMARY KEY AUTOINCREMENT,
    observation_id TEXT,
    track_uid TEXT,
    camera_id TEXT,
    timestamp TEXT,
    text_raw TEXT,
    text_norm TEXT,
    confidence REAL,
    engine TEXT,
    quality REAL
);
CREATE INDEX IF NOT EXISTS idx_reads_obs ON plate_reads(observation_id);
CREATE INDEX IF NOT EXISTS idx_reads_norm ON plate_reads(text_norm);

CREATE TABLE IF NOT EXISTS associations (
    association_id TEXT PRIMARY KEY,
    vehicle_id TEXT NOT NULL,
    candidate_vehicle_id TEXT NOT NULL,
    observation_id TEXT,
    state TEXT NOT NULL,
    confidence REAL,
    evidence TEXT,
    created_at TEXT,
    reviewed_by TEXT,
    reviewed_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_assoc_vehicle ON associations(vehicle_id);
CREATE INDEX IF NOT EXISTS idx_assoc_candidate ON associations(candidate_vehicle_id);

CREATE TABLE IF NOT EXISTS events (
    event_id TEXT PRIMARY KEY,
    event_type TEXT NOT NULL,
    category TEXT NOT NULL,
    camera_id TEXT,
    camera_name TEXT,
    vehicle_id TEXT,
    plate_norm TEXT,
    plate_display TEXT,
    timestamp TEXT NOT NULL,
    confidence REAL,
    message TEXT,
    observation_id TEXT,
    evidence_id TEXT,
    details TEXT,
    dedup_key TEXT,
    synced INTEGER DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_events_time ON events(timestamp);
CREATE INDEX IF NOT EXISTS idx_events_vehicle ON events(vehicle_id, timestamp);
CREATE INDEX IF NOT EXISTS idx_events_dedup ON events(dedup_key, timestamp);

CREATE TABLE IF NOT EXISTS evidence (
    evidence_id TEXT PRIMARY KEY,
    path TEXT NOT NULL,
    kind TEXT,
    camera_id TEXT,
    observation_id TEXT,
    timestamp TEXT,
    bytes INTEGER DEFAULT 0,
    deleted INTEGER DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_evidence_time ON evidence(timestamp);

CREATE TABLE IF NOT EXISTS camera_health (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    camera_id TEXT NOT NULL,
    camera_name TEXT,
    timestamp TEXT NOT NULL,
    status TEXT NOT NULL,
    message TEXT
);
CREATE INDEX IF NOT EXISTS idx_health_camera ON camera_health(camera_id, timestamp);
"""

_JSON_FIELDS = ("association_evidence", "details", "bbox", "evidence")
_CONFIDENCE_FIELDS = ("detection_confidence", "ocr_confidence", "association_confidence")


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


def _row_to_dict(row: Optional[sqlite3.Row]) -> Optional[Dict[str, Any]]:
    if row is None:
        return None
    data = dict(row)
    for key in _JSON_FIELDS:
        if key in data and isinstance(data[key], str) and data[key]:
            try:
                data[key] = json.loads(data[key])
            except ValueError:
                pass
    if "embedding" in data:
        blob = data["embedding"]
        data["embedding"] = (np.frombuffer(blob, dtype=np.float32).copy() if (np is not None and blob) else blob)
    return data


def _dumps(value: Any) -> Optional[str]:
    return None if value is None else json.dumps(value, default=str)


class HistoryStore:
    def __init__(self, db_path: Optional[Union[str, Path]] = None,
                 evidence_dir: Optional[Union[str, Path]] = None, read_only: bool = False):
        if db_path is None or evidence_dir is None:
            from desktop.settings import get_settings_path
            base = get_settings_path().parent
            db_path = db_path or base / "sentrix_history.db"
            evidence_dir = evidence_dir or base / "evidence"
        self.db_path = str(db_path)
        self.evidence_dir = Path(evidence_dir)
        self.read_only = read_only
        self._lock = threading.RLock()
        if read_only:
            # A second process (the web dashboard) reading the desktop app's history:
            # never creates, migrates or writes the database.
            uri = Path(self.db_path).resolve().as_uri() + "?mode=ro"
            self._conn = sqlite3.connect(uri, uri=True, check_same_thread=False, timeout=5.0)
            self._conn.row_factory = sqlite3.Row
            return
        if self.db_path != ":memory:":
            Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(self.db_path, check_same_thread=False, timeout=10.0)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            try:
                self._conn.execute("PRAGMA journal_mode=WAL")
                self._conn.execute("PRAGMA synchronous=NORMAL")
            except sqlite3.DatabaseError:
                pass
            self._migrate()

    def _migrate(self) -> None:
        self._conn.executescript(_SCHEMA)
        row = self._conn.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()
        if row is None:
            self._conn.execute("INSERT INTO meta(key, value) VALUES('schema_version', ?)",
                               (str(SCHEMA_VERSION),))
        # Backward-compatible upgrades: columns added after a database was first created.
        self._ensure_column("observations", "plate_reliable", "INTEGER DEFAULT 0")
        # 'pending' while the vehicle is in view, 'final' once its one result is published
        # (NULL on rows written before results were published once per vehicle).
        self._ensure_column("observations", "result_state", "TEXT")
        # How the published plate was checked against the vehicle's snapshots (plate_verify).
        self._ensure_column("observations", "plate_verification", "TEXT")
        self._conn.commit()

    def _ensure_column(self, table: str, column: str, declaration: str) -> None:
        existing = {r["name"] for r in self._conn.execute(f"PRAGMA table_info({table})")}
        if column not in existing:
            self._conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {declaration}")

    def close(self) -> None:
        with self._lock:
            try:
                self._conn.commit()
                self._conn.close()
            except sqlite3.Error:
                pass

    # ------------------------------------------------------------------
    # low-level helpers
    # ------------------------------------------------------------------

    def _execute(self, sql: str, params: Sequence = ()) -> sqlite3.Cursor:
        with self._lock:
            cur = self._conn.execute(sql, params)
            self._conn.commit()
            return cur

    def _query(self, sql: str, params: Sequence = ()) -> List[Dict[str, Any]]:
        with self._lock:
            return [_row_to_dict(r) for r in self._conn.execute(sql, params).fetchall()]

    def _one(self, sql: str, params: Sequence = ()) -> Optional[Dict[str, Any]]:
        with self._lock:
            return _row_to_dict(self._conn.execute(sql, params).fetchone())

    def _columns(self, table: str) -> set:
        cache = self.__dict__.setdefault("_column_cache", {})
        if table not in cache:
            with self._lock:
                cache[table] = {r["name"] for r in self._conn.execute(f"PRAGMA table_info({table})")}
        return cache[table]

    def _insert(self, table: str, data: Dict[str, Any]) -> None:
        known = self._columns(table)
        cols = [c for c in data if c in known]
        sql = f"INSERT OR REPLACE INTO {table} ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})"
        self._execute(sql, [data[c] for c in cols])

    def _update(self, table: str, key_col: str, key: str, fields: Dict[str, Any]) -> None:
        if not fields:
            return
        sets = ", ".join(f"{c} = ?" for c in fields)
        self._execute(f"UPDATE {table} SET {sets} WHERE {key_col} = ?", [*fields.values(), key])

    # ------------------------------------------------------------------
    # vehicles (persistent identities)
    # ------------------------------------------------------------------

    def create_vehicle(self, *, plate_norm: str = "", plate_display: str = "",
                       plate_confidence: float = 0.0, identity_state: str = STATE_UNRESOLVED,
                       vehicle_type: str = "", color: str = "", make: str = "", model: str = "",
                       timestamp: Optional[str] = None, camera_id: str = "",
                       embedding: Optional[np.ndarray] = None) -> str:
        vehicle_id = new_id("veh")
        ts = timestamp or utc_iso()
        self._insert("vehicles", {
            "vehicle_id": vehicle_id, "plate_norm": plate_norm or None,
            "plate_display": plate_display or None, "plate_confidence": plate_confidence,
            "identity_state": identity_state, "vehicle_type": vehicle_type or None,
            "color": color or None, "make": make or None, "model": model or None,
            "first_seen": ts, "last_seen": ts, "first_camera_id": camera_id, "last_camera_id": camera_id,
            "observation_count": 0,
            "embedding": embedding.astype(np.float32).tobytes() if embedding is not None else None,
            "embedding_count": 1 if embedding is not None else 0,
            "created_at": utc_iso(), "updated_at": utc_iso(),
        })
        return vehicle_id

    def update_vehicle(self, vehicle_id: str, **fields) -> None:
        if "embedding" in fields:
            emb = fields["embedding"]
            fields["embedding"] = emb.astype(np.float32).tobytes() if emb is not None else None
        fields["updated_at"] = utc_iso()
        self._update("vehicles", "vehicle_id", vehicle_id, fields)

    def get_vehicle(self, vehicle_id: str, follow_merges: bool = True) -> Optional[Dict[str, Any]]:
        row = self._one("SELECT * FROM vehicles WHERE vehicle_id = ?", (vehicle_id,))
        hops = 0
        while follow_merges and row and row.get("merged_into") and hops < 10:
            row = self._one("SELECT * FROM vehicles WHERE vehicle_id = ?", (row["merged_into"],))
            hops += 1
        return row

    def resolve_vehicle_id(self, vehicle_id: str) -> str:
        row = self.get_vehicle(vehicle_id)
        return row["vehicle_id"] if row else vehicle_id

    def find_vehicle_by_plate(self, plate_norm: str) -> Optional[Dict[str, Any]]:
        if not plate_norm:
            return None
        return self._one(
            "SELECT * FROM vehicles WHERE plate_norm = ? AND merged_into IS NULL "
            "ORDER BY plate_confidence DESC, last_seen DESC LIMIT 1", (plate_norm,))

    def recent_vehicles(self, since_iso: str, limit: int = 2000) -> List[Dict[str, Any]]:
        """Identities seen since `since_iso` (the re-identification gallery)."""
        return self._query(
            "SELECT * FROM vehicles WHERE merged_into IS NULL AND last_seen >= ? "
            "ORDER BY last_seen DESC LIMIT ?", (since_iso, limit))

    def merge_vehicles(self, source_id: str, target_id: str) -> bool:
        """Fold identity `source_id` into `target_id`. Observations and reads are kept."""
        source_id, target_id = self.resolve_vehicle_id(source_id), self.resolve_vehicle_id(target_id)
        if source_id == target_id:
            return False
        with self._lock:
            src = self.get_vehicle(source_id, follow_merges=False)
            dst = self.get_vehicle(target_id, follow_merges=False)
            if not src or not dst:
                return False
            for table in ("observations", "tracks", "events"):
                self._conn.execute(f"UPDATE {table} SET vehicle_id = ? WHERE vehicle_id = ?",
                                   (target_id, source_id))
            first, last = sorted([src, dst], key=lambda v: v["first_seen"] or "")[0], \
                sorted([src, dst], key=lambda v: v["last_seen"] or "")[-1]
            fields = {
                "first_seen": first["first_seen"], "first_camera_id": first["first_camera_id"],
                "last_seen": last["last_seen"], "last_camera_id": last["last_camera_id"],
                "observation_count": (src["observation_count"] or 0) + (dst["observation_count"] or 0),
                "updated_at": utc_iso(),
            }
            for attr in ("vehicle_type", "color", "make", "model"):
                if not dst.get(attr) and src.get(attr):
                    fields[attr] = src[attr]
            if not dst.get("plate_norm") and src.get("plate_norm"):
                fields.update(plate_norm=src["plate_norm"], plate_display=src["plate_display"],
                              plate_confidence=src["plate_confidence"], identity_state=src["identity_state"])
            sets = ", ".join(f"{c} = ?" for c in fields)
            self._conn.execute(f"UPDATE vehicles SET {sets} WHERE vehicle_id = ?", [*fields.values(), target_id])
            self._conn.execute("UPDATE vehicles SET merged_into = ?, updated_at = ? WHERE vehicle_id = ?",
                               (target_id, utc_iso(), source_id))
            self._conn.commit()
        return True

    # ------------------------------------------------------------------
    # tracks
    # ------------------------------------------------------------------

    def save_track(self, track_uid: str, **fields) -> None:
        with self._lock:
            exists = self._conn.execute("SELECT 1 FROM tracks WHERE track_uid = ?", (track_uid,)).fetchone()
        if exists:
            self._update("tracks", "track_uid", track_uid, fields)
        else:
            self._insert("tracks", {"track_uid": track_uid, **fields})

    def get_track(self, track_uid: str) -> Optional[Dict[str, Any]]:
        return self._one("SELECT * FROM tracks WHERE track_uid = ?", (track_uid,))

    # ------------------------------------------------------------------
    # observations and plate reads
    # ------------------------------------------------------------------

    def add_observation(self, obs: Dict[str, Any]) -> str:
        obs = dict(obs)
        obs.setdefault("observation_id", new_id("obs"))
        obs.setdefault("timestamp", utc_iso())
        obs.setdefault("last_seen", obs["timestamp"])
        for key in ("association_evidence", "bbox"):
            if key in obs and not isinstance(obs[key], (str, type(None))):
                obs[key] = _dumps(obs[key])
        with self._lock:
            self._insert("observations", obs)
            self._conn.execute(
                "UPDATE vehicles SET observation_count = observation_count + 1, "
                "last_seen = MAX(COALESCE(last_seen, ''), ?), last_camera_id = ?, updated_at = ? "
                "WHERE vehicle_id = ?",
                (obs["timestamp"], obs.get("camera_id"), utc_iso(), obs["vehicle_id"]))
            self._conn.commit()
        return obs["observation_id"]

    def update_observation(self, observation_id: str, **fields) -> None:
        for key in ("association_evidence", "bbox"):
            if key in fields and not isinstance(fields[key], (str, type(None))):
                fields[key] = _dumps(fields[key])
        fields.setdefault("synced", 0)
        self._update("observations", "observation_id", observation_id, fields)

    def get_observation(self, observation_id: str) -> Optional[Dict[str, Any]]:
        return self._one("SELECT * FROM observations WHERE observation_id = ?", (observation_id,))

    def add_plate_read(self, *, observation_id: Optional[str], track_uid: str, camera_id: str,
                       text_raw: str, text_norm: str, confidence: float, engine: str,
                       quality: float = 0.0, timestamp: Optional[str] = None) -> None:
        self._execute(
            "INSERT INTO plate_reads (observation_id, track_uid, camera_id, timestamp, text_raw, "
            "text_norm, confidence, engine, quality) VALUES (?,?,?,?,?,?,?,?,?)",
            (observation_id, track_uid, camera_id, timestamp or utc_iso(), text_raw, text_norm,
             float(confidence), engine, float(quality)))

    def attach_reads_to_observation(self, track_uid: str, observation_id: str) -> None:
        self._execute("UPDATE plate_reads SET observation_id = ? WHERE track_uid = ? AND observation_id IS NULL",
                      (observation_id, track_uid))

    def move_track_reads(self, track_uid: str, observation_id: str) -> None:
        """Every reading of one track now belongs to `observation_id`."""
        self._execute("UPDATE plate_reads SET observation_id = ? WHERE track_uid = ?", (observation_id, track_uid))

    def get_plate_reads(self, observation_id: str) -> List[Dict[str, Any]]:
        return self._query("SELECT * FROM plate_reads WHERE observation_id = ? ORDER BY timestamp",
                           (observation_id,))

    def unsynced_observations(self, limit: int = 50) -> List[Dict[str, Any]]:
        """Published observations not yet in the cloud (a vehicle still in view is not sent yet)."""
        return self._query("SELECT * FROM observations WHERE synced = 0 "
                           "AND COALESCE(result_state, 'final') = 'final' ORDER BY timestamp LIMIT ?", (limit,))

    def fold_observation(self, duplicate_id: str, into_id: str) -> bool:
        """Fold an observation that turned out to be the same sighting into another one.

        Happens when the tracker split one vehicle into two tracks (lost it for a
        moment, or the detector boxed it twice). Readings, snapshots and events move
        to `into_id`; the duplicate row goes away so the sighting is recorded once.
        """
        if duplicate_id == into_id:
            return False
        with self._lock:
            dup = _row_to_dict(self._conn.execute("SELECT * FROM observations WHERE observation_id = ?",
                                                  (duplicate_id,)).fetchone())
            into = _row_to_dict(self._conn.execute("SELECT * FROM observations WHERE observation_id = ?",
                                                   (into_id,)).fetchone())
            if not dup or not into:
                return False
            self._conn.execute("UPDATE plate_reads SET observation_id = ? WHERE observation_id = ?",
                               (into_id, duplicate_id))
            self._conn.execute("UPDATE evidence SET observation_id = ? WHERE observation_id = ?",
                               (into_id, duplicate_id))
            self._conn.execute("UPDATE events SET observation_id = ?, vehicle_id = ?, synced = 0 "
                               "WHERE observation_id = ?", (into_id, into["vehicle_id"], duplicate_id))
            self._conn.execute("UPDATE tracks SET vehicle_id = ? WHERE track_uid = ?",
                               (into["vehicle_id"], dup["track_uid"]))
            last_seen = max(dup.get("last_seen") or "", into.get("last_seen") or "")
            self._conn.execute("UPDATE observations SET last_seen = ?, synced = 0 WHERE observation_id = ?",
                               (last_seen, into_id))
            self._conn.execute("DELETE FROM observations WHERE observation_id = ?", (duplicate_id,))
            self._conn.execute("UPDATE vehicles SET observation_count = MAX(0, observation_count - 1) "
                               "WHERE vehicle_id = ?", (dup["vehicle_id"],))
            left = self._conn.execute("SELECT COUNT(*) FROM observations WHERE vehicle_id = ?",
                                      (dup["vehicle_id"],)).fetchone()[0]
            if not left and dup["vehicle_id"] != into["vehicle_id"]:
                # Its identity existed only for this sighting.
                self._conn.execute("UPDATE vehicles SET merged_into = ?, updated_at = ? WHERE vehicle_id = ?",
                                   (into["vehicle_id"], utc_iso(), dup["vehicle_id"]))
            self._conn.commit()
        return True

    def recent_observations(self, limit: int = 300, reliable_plates_only: bool = False) -> List[Dict[str, Any]]:
        """Newest observations first (optionally only those with a reliably read plate)."""
        where = "WHERE plate_reliable = 1 AND plate_norm IS NOT NULL " if reliable_plates_only else ""
        return self._query(f"SELECT * FROM observations {where}ORDER BY timestamp DESC LIMIT ?", (limit,))

    def observation_ids_with_event(self, event_type: str) -> set:
        """IDs of observations that raised an event of this type (e.g. 'watchlist_hit')."""
        rows = self._query("SELECT DISTINCT observation_id FROM events WHERE event_type = ? "
                           "AND observation_id IS NOT NULL", (event_type,))
        return {r["observation_id"] for r in rows}

    def mark_synced(self, table: str, key: str) -> None:
        if table == "observations":
            self._execute("UPDATE observations SET synced = 1 WHERE observation_id = ?", (key,))
        elif table == "events":
            self._execute("UPDATE events SET synced = 1 WHERE event_id = ?", (key,))

    # ------------------------------------------------------------------
    # associations (cross-camera links)
    # ------------------------------------------------------------------

    def add_association(self, *, vehicle_id: str, candidate_vehicle_id: str, state: str,
                        confidence: float, evidence: Optional[Dict[str, Any]] = None,
                        observation_id: Optional[str] = None) -> str:
        association_id = new_id("asc")
        self._insert("associations", {
            "association_id": association_id, "vehicle_id": vehicle_id,
            "candidate_vehicle_id": candidate_vehicle_id, "observation_id": observation_id,
            "state": state, "confidence": float(confidence), "evidence": _dumps(evidence or {}),
            "created_at": utc_iso(),
        })
        return association_id

    def get_association(self, association_id: str) -> Optional[Dict[str, Any]]:
        return self._one("SELECT * FROM associations WHERE association_id = ?", (association_id,))

    def associations_for(self, vehicle_id: str, states: Optional[Iterable[str]] = None) -> List[Dict[str, Any]]:
        sql = ("SELECT * FROM associations WHERE (vehicle_id = ? OR candidate_vehicle_id = ?)")
        params: List[Any] = [vehicle_id, vehicle_id]
        if states:
            states = list(states)
            sql += f" AND state IN ({', '.join('?' * len(states))})"
            params += states
        return self._query(sql + " ORDER BY created_at DESC", params)

    def review_association(self, association_id: str, accept: bool, reviewer: str = "") -> Optional[str]:
        """Confirm (merge the two identities) or reject a probable link.

        Returns the surviving vehicle_id when accepted, else None.
        """
        assoc = self.get_association(association_id)
        if not assoc or assoc["state"] != STATE_PROBABLE:
            return None
        self._update("associations", "association_id", association_id, {
            "state": STATE_CONFIRMED if accept else STATE_REJECTED,
            "reviewed_by": reviewer, "reviewed_at": utc_iso()})
        if not accept:
            return None
        target = self.resolve_vehicle_id(assoc["candidate_vehicle_id"])
        self.merge_vehicles(assoc["vehicle_id"], target)
        self._execute(
            "UPDATE observations SET association_state = ?, synced = 0 "
            "WHERE observation_id = ?", (STATE_CONFIRMED, assoc.get("observation_id")))
        return target

    def rejected_pairs(self) -> List[Tuple[str, str]]:
        rows = self._query("SELECT vehicle_id, candidate_vehicle_id FROM associations WHERE state = ?",
                           (STATE_REJECTED,))
        return [(r["vehicle_id"], r["candidate_vehicle_id"]) for r in rows]

    # ------------------------------------------------------------------
    # events
    # ------------------------------------------------------------------

    def add_event(self, event: Dict[str, Any]) -> Dict[str, Any]:
        event = dict(event)
        event.setdefault("event_id", new_id("evt"))
        event.setdefault("timestamp", utc_iso())
        event.setdefault("category", "observation")
        row = dict(event)
        row["details"] = _dumps(row.get("details")) if not isinstance(row.get("details"), str) else row["details"]
        self._insert("events", row)
        return event

    def update_event(self, event_id: str, **fields) -> None:
        self._update("events", "event_id", event_id, fields)

    def set_event_plates(self, observation_id: str, plate_norm: str, plate_display: str) -> None:
        """Fill in the plate on events raised before the plate had been read."""
        self._execute("UPDATE events SET plate_norm = ?, plate_display = ?, synced = 0 "
                      "WHERE observation_id = ? AND (plate_norm IS NULL OR plate_norm = '')",
                      (plate_norm, plate_display, observation_id))

    def last_event_time(self, dedup_key: str) -> Optional[str]:
        row = self._one("SELECT MAX(timestamp) AS ts FROM events WHERE dedup_key = ?", (dedup_key,))
        return row["ts"] if row else None

    def list_events(self, limit: int = 200, category: Optional[str] = None,
                    vehicle_id: Optional[str] = None, since_iso: Optional[str] = None) -> List[Dict[str, Any]]:
        sql, params = "SELECT * FROM events WHERE 1=1", []
        if category:
            sql += " AND category = ?"
            params.append(category)
        if vehicle_id:
            sql += " AND vehicle_id = ?"
            params.append(vehicle_id)
        if since_iso:
            sql += " AND timestamp >= ?"
            params.append(since_iso)
        return self._query(sql + " ORDER BY timestamp DESC LIMIT ?", [*params, limit])

    def unsynced_events(self, limit: int = 50) -> List[Dict[str, Any]]:
        placeholders = ", ".join("?" * len(MOVEMENT_EVENTS))
        return self._query(
            f"SELECT * FROM events WHERE synced = 0 AND event_type IN ({placeholders}) "
            "ORDER BY timestamp LIMIT ?", [*MOVEMENT_EVENTS, limit])

    # ------------------------------------------------------------------
    # evidence and retention
    # ------------------------------------------------------------------

    def evidence_path_for(self, camera_id: str, name: str, timestamp_iso: Optional[str] = None) -> Path:
        day = (timestamp_iso or utc_iso())[:10].replace("-", "")
        safe_camera = "".join(c for c in camera_id if c.isalnum() or c in "_-") or "camera"
        return self.evidence_dir / day / safe_camera / name

    def add_evidence(self, *, path: Union[str, Path], kind: str, camera_id: str,
                     observation_id: Optional[str] = None, timestamp: Optional[str] = None,
                     size_bytes: int = 0) -> str:
        evidence_id = new_id("evd")
        self._insert("evidence", {
            "evidence_id": evidence_id, "path": str(path), "kind": kind, "camera_id": camera_id,
            "observation_id": observation_id, "timestamp": timestamp or utc_iso(), "bytes": int(size_bytes),
        })
        return evidence_id

    def set_evidence_size(self, evidence_id: str, size_bytes: int) -> None:
        self._execute("UPDATE evidence SET bytes = ? WHERE evidence_id = ?", (int(size_bytes), evidence_id))

    def get_evidence(self, evidence_id: Optional[str]) -> Optional[Dict[str, Any]]:
        if not evidence_id:
            return None
        return self._one("SELECT * FROM evidence WHERE evidence_id = ? AND deleted = 0", (evidence_id,))

    def evidence_for_observation(self, observation_id: str) -> List[Dict[str, Any]]:
        return self._query("SELECT * FROM evidence WHERE observation_id = ? AND deleted = 0 ORDER BY kind DESC",
                           (observation_id,))

    def apply_retention(self, max_age_days: int = 30, max_total_mb: int = 2048) -> int:
        """Delete evidence images past the retention limits. Records are kept. Returns files removed."""
        doomed: List[Dict[str, Any]] = []
        if max_age_days and max_age_days > 0:
            cutoff = (datetime.now(timezone.utc) - timedelta(days=max_age_days)).isoformat(timespec="milliseconds")
            doomed += self._query("SELECT * FROM evidence WHERE deleted = 0 AND timestamp < ?", (cutoff,))
        if max_total_mb and max_total_mb > 0:
            doomed_ids = {d["evidence_id"] for d in doomed}
            remaining = [e for e in self._query(
                "SELECT * FROM evidence WHERE deleted = 0 ORDER BY timestamp DESC")
                if e["evidence_id"] not in doomed_ids]
            total = 0
            budget = max_total_mb * 1024 * 1024
            for ev in remaining:                      # newest first; drop the tail over budget
                total += ev["bytes"] or 0
                if total > budget:
                    doomed.append(ev)
        for ev in doomed:
            try:
                os.remove(ev["path"])
            except OSError:
                pass
            self._execute("UPDATE evidence SET deleted = 1 WHERE evidence_id = ?", (ev["evidence_id"],))
        cutoff_health = (datetime.now(timezone.utc) - timedelta(days=90)).isoformat(timespec="milliseconds")
        self._execute("DELETE FROM camera_health WHERE timestamp < ?", (cutoff_health,))
        return len(doomed)

    # ------------------------------------------------------------------
    # camera health
    # ------------------------------------------------------------------

    def add_camera_health(self, camera_id: str, camera_name: str, status: str, message: str = "",
                          timestamp: Optional[str] = None) -> None:
        self._execute("INSERT INTO camera_health (camera_id, camera_name, timestamp, status, message) "
                      "VALUES (?,?,?,?,?)", (camera_id, camera_name, timestamp or utc_iso(), status, message))

    def camera_health(self, camera_id: str, limit: int = 50) -> List[Dict[str, Any]]:
        return self._query("SELECT * FROM camera_health WHERE camera_id = ? ORDER BY timestamp DESC, id DESC LIMIT ?",
                           (camera_id, limit))

    # ------------------------------------------------------------------
    # history search
    # ------------------------------------------------------------------

    def search_vehicles(self, *, plate: str = "", exact: bool = False, vehicle_id: str = "",
                        date_from: Optional[str] = None, date_to: Optional[str] = None,
                        camera_ids: Optional[Sequence[str]] = None, vehicle_type: str = "",
                        color: str = "", min_confidence: float = 0.0,
                        confidence_field: str = "detection_confidence",
                        limit: int = 200) -> List[Dict[str, Any]]:
        """Vehicles having at least one observation that matches every filter."""
        from multicam.plate_text import normalize_plate

        where, params = ["v.merged_into IS NULL"], []
        plate_norm = normalize_plate(plate)
        if plate_norm:
            if exact:
                where.append("(o.plate_norm = ? OR v.plate_norm = ?)")
                params += [plate_norm, plate_norm]
            else:
                like = f"%{plate_norm}%"
                where.append("(o.plate_norm LIKE ? OR v.plate_norm LIKE ?)")
                params += [like, like]
        if vehicle_id:
            where.append("v.vehicle_id LIKE ?")
            params.append(f"{vehicle_id.strip()}%")
        if date_from:
            where.append("o.timestamp >= ?")
            params.append(date_from)
        if date_to:
            where.append("o.timestamp <= ?")
            params.append(date_to)
        if camera_ids:
            where.append(f"o.camera_id IN ({', '.join('?' * len(camera_ids))})")
            params += list(camera_ids)
        if vehicle_type:
            where.append("LOWER(o.vehicle_type) = ?")
            params.append(vehicle_type.lower())
        if color:
            where.append("LOWER(o.color) LIKE ?")
            params.append(f"%{color.lower()}%")
        if min_confidence and min_confidence > 0:
            if confidence_field not in _CONFIDENCE_FIELDS:
                confidence_field = "detection_confidence"
            where.append(f"o.{confidence_field} >= ?")
            params.append(float(min_confidence))

        sql = f"""
            SELECT v.vehicle_id, v.plate_norm, v.plate_display, v.plate_confidence, v.identity_state,
                   v.vehicle_type, v.color, v.make, v.model, v.first_seen, v.last_seen,
                   v.first_camera_id, v.last_camera_id, v.observation_count,
                   COUNT(o.observation_id) AS matching_observations,
                   GROUP_CONCAT(DISTINCT o.camera_name) AS cameras
            FROM vehicles v JOIN observations o ON o.vehicle_id = v.vehicle_id
            WHERE {' AND '.join(where)}
            GROUP BY v.vehicle_id
            ORDER BY v.last_seen DESC
            LIMIT ?"""
        return self._query(sql, [*params, limit])

    def observations_for_vehicle(self, vehicle_id: str) -> List[Dict[str, Any]]:
        return self._query("SELECT * FROM observations WHERE vehicle_id = ? ORDER BY timestamp, observation_id",
                           (self.resolve_vehicle_id(vehicle_id),))

    def vehicle_timeline(self, vehicle_id: str) -> List[Dict[str, Any]]:
        """Chronological observations and movement events for one identity."""
        vehicle_id = self.resolve_vehicle_id(vehicle_id)
        timeline: List[Dict[str, Any]] = []
        cameras_seen = set()
        for i, obs in enumerate(self.observations_for_vehicle(vehicle_id)):
            if i == 0:
                label = "Vehicle first observed"
            elif obs["camera_id"] not in cameras_seen:
                label = "Vehicle observed (new camera)"
            else:
                label = "Vehicle observed"
            cameras_seen.add(obs["camera_id"])
            timeline.append({**obs, "kind": "observation", "event": label})

        placeholders = ", ".join("?" * len(MOVEMENT_EVENTS))
        events = self._query(
            f"SELECT * FROM events WHERE vehicle_id = ? AND event_type IN ({placeholders}) ORDER BY timestamp",
            [vehicle_id, *MOVEMENT_EVENTS])
        labels = {"entry": "Entry event", "exit": "Exit event", "zone_crossing": "Zone crossing"}
        for ev in events:
            timeline.append({**ev, "kind": "event", "event": labels.get(ev["event_type"], ev["event_type"])})

        # Observations sort before events sharing the same timestamp.
        timeline.sort(key=lambda r: (r["timestamp"], 0 if r["kind"] == "observation" else 1))
        return timeline

    def stats(self) -> Dict[str, int]:
        out = {}
        for table in ("vehicles", "observations", "events", "plate_reads", "evidence"):
            row = self._one(f"SELECT COUNT(*) AS n FROM {table}")
            out[table] = row["n"] if row else 0
        return out
