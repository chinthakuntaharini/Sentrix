"""
Read-only access to the desktop app's local vehicle history for the web dashboard.

When the website runs on the monitoring computer, the SQLite history written by
the multi-camera engine (~/.Sentrix/sentrix_history.db) is the richest source:
every observation, the original OCR readings, entry/exit events, cross-camera
links and evidence snapshots. This module only ever reads it.

In cloud deployments the file does not exist (and numpy, which the store module
needs, is not installed); `available` is then False and callers fall back to
DynamoDB.
"""

import logging
import os
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger("sentrix.web.history")


class LocalHistory:
    def __init__(self, base_dir: Path, enabled: Optional[bool] = None):
        self.base_dir = Path(base_dir)
        self.db_path = self.base_dir / "sentrix_history.db"
        self.evidence_dir = self.base_dir / "evidence"
        self._lock = threading.RLock()
        self._store = None
        self._store_module = None
        if enabled is None:
            flag = os.environ.get("SENTRIX_WEB_LOCAL_HISTORY", "").strip().lower()
            enabled = flag not in ("0", "off", "false", "no") and not (
                os.environ.get("AWS_LAMBDA_FUNCTION_NAME") or os.environ.get("VERCEL"))
        if enabled:
            try:
                from multicam import store as store_module
                self._store_module = store_module
            except Exception as e:
                logger.info(f"Local history not available in this deployment: {e}")
                enabled = False
        self.enabled = bool(enabled)

    @property
    def available(self) -> bool:
        return self.enabled and self.db_path.is_file()

    def _open(self):
        with self._lock:
            if self._store is None:
                self._store = self._store_module.HistoryStore(self.db_path, self.evidence_dir, read_only=True)
            return self._store

    def _run(self, fn, default):
        """Run a read; on any database problem drop the connection and return `default`."""
        if not self.available:
            return default
        try:
            return fn(self._open())
        except Exception as e:
            logger.warning(f"Local history read failed: {e}")
            with self._lock:
                try:
                    if self._store is not None:
                        self._store.close()
                except Exception:
                    pass
                self._store = None
            return default

    # ------------------------------------------------------------------

    def stats(self) -> Optional[Dict[str, int]]:
        return self._run(lambda s: s.stats(), None)

    def detection_records(self, limit: int = 300) -> Optional[List[Dict[str, Any]]]:
        """Reliable-plate observations in the shape of the original detection records.

        Returns None when the local history cannot be read (as opposed to an empty list).
        """
        def read(store):
            hits = store.observation_ids_with_event("watchlist_hit")
            records = []
            for obs in store.recent_observations(limit, reliable_plates_only=False):
                if obs.get("result_state") == "pending":
                    continue                       # still in view: its one result is not decided yet
                plate = obs.get("plate_display") or obs.get("plate_norm")
                if not plate and obs.get("plate_raw"):
                    plate = f"{obs.get('plate_raw')} ?"
                records.append({
                    "detection_id": obs["observation_id"],
                    "timestamp": obs["timestamp"],
                    "plate_number": plate or "No plate",
                    "plate_confidence": obs.get("ocr_confidence") or 0.0,
                    "vehicle_type": (obs.get("vehicle_type") or "vehicle").capitalize(),
                    "vehicle_confidence": obs.get("detection_confidence") or 0.0,
                    "make": obs.get("make") or "Unknown",
                    "model": obs.get("model") or "Unknown",
                    "color": obs.get("color") or "Unknown",
                    "camera_source": obs.get("camera_name") or obs.get("camera_id") or "Camera",
                    "camera_id": obs.get("camera_id"),
                    "vehicle_id": obs.get("vehicle_id"),
                    "synced": "true" if obs.get("synced") else "false",
                    "watchlist_hit": obs["observation_id"] in hits,
                })
            return records
        return self._run(read, None)

    def vehicle_history(self, plate_norm: str) -> Optional[Dict[str, Any]]:
        """Everything recorded locally for a plate: identities, timeline and unconfirmed links."""
        def read(store):
            vehicles = store.search_vehicles(plate=plate_norm, exact=True, limit=20)
            if not vehicles:
                return {"vehicles": [], "timeline": [], "inferred": []}
            timeline: List[Dict[str, Any]] = []
            inferred: List[Dict[str, Any]] = []
            seen_links = set()
            for vehicle in vehicles:
                vehicle_id = vehicle["vehicle_id"]
                for entry in store.vehicle_timeline(vehicle_id):
                    if entry["kind"] == "observation":
                        entry = dict(entry)
                        entry["readings"] = [
                            {"text": r["text_raw"], "confidence": r["confidence"], "engine": r["engine"]}
                            for r in store.get_plate_reads(entry["observation_id"])[:12]]
                    timeline.append(entry)
                for link in store.associations_for(vehicle_id, ["probable"]):
                    if link["association_id"] in seen_links:
                        continue
                    seen_links.add(link["association_id"])
                    other_id = (link["candidate_vehicle_id"] if link["vehicle_id"] == vehicle_id
                                else link["vehicle_id"])
                    other_id = store.resolve_vehicle_id(other_id)
                    other = store.get_vehicle(other_id) or {}
                    inferred.append({
                        "association_id": link["association_id"],
                        "vehicle_id": vehicle_id,
                        "other_vehicle_id": other_id,
                        "other_plate": other.get("plate_display") or "",
                        "confidence": link.get("confidence") or 0.0,
                        "evidence": link.get("evidence") if isinstance(link.get("evidence"), dict) else {},
                        "created_at": link.get("created_at"),
                        "observations": [
                            {"timestamp": o["timestamp"], "camera_name": o.get("camera_name") or "",
                             "vehicle_type": o.get("vehicle_type") or "", "color": o.get("color") or "",
                             "evidence_id": o.get("evidence_id")}
                            for o in store.observations_for_vehicle(other_id)[:10]],
                    })
            return {"vehicles": vehicles, "timeline": timeline, "inferred": inferred}
        return self._run(read, None)

    def suggest_plates(self, fragment: str, limit: int = 8) -> List[str]:
        def read(store):
            rows = store.search_vehicles(plate=fragment, exact=False, limit=limit * 3)
            plates = []
            for row in rows:
                plate = row.get("plate_display") or row.get("plate_norm")
                if plate and plate not in plates:
                    plates.append(plate)
            return plates[:limit]
        return self._run(read, []) or []

    def evidence_file(self, evidence_id: str) -> Optional[Path]:
        """Path of a stored snapshot, only if it really lies inside the evidence folder."""
        def read(store):
            row = store.get_evidence(evidence_id)
            if not row:
                return None
            path = Path(row["path"]).resolve()
            root = self.evidence_dir.resolve()
            if root not in path.parents or not path.is_file():
                return None
            return path
        return self._run(read, None)
