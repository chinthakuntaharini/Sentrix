"""
Site map: a picture of the site with the cameras placed on it, the roads drawn
between them, and the speed check that uses both.

* The picture, the camera points, the paths and the speed limit are kept in
  ~/.Sentrix/site_map.json (the picture itself in ~/.Sentrix/site_map/).
* Sightings are not stored a second time: they are the detection records the
  cameras already save (plate, time and date, camera). A record belongs to a point
  when it carries the point's camera id, or - for records that only name their
  camera - the camera's name.
* A vehicle seen at point A and then at point B has driven at least the shortest
  drawn path between them. Covering that distance in less time than the speed
  limit allows (time < distance / limit) raises a speed alarm for its plate.
  Example: 1 km at 20 km/h takes at least 3 minutes; 1 km in 2 minutes is 30 km/h.

Everything in this module is plain Python (no Flask), so it can be tested alone.
"""

import copy
import hashlib
import heapq
import json
import math
import os
import random
import re
import threading
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

DEFAULT_SPEED_LIMIT_KMH = 20.0
SPEED_LIMIT_RANGE = (1.0, 300.0)
DISTANCE_RANGE_M = (1.0, 1_000_000.0)            # 1 m to 1000 km
MAX_IMAGE_BYTES = 15 * 1024 * 1024
MAX_POINTS = 200
MAX_WAYPOINTS = 200
MAX_ACKNOWLEDGED = 5000
TRIP_GAP_SECONDS = 2 * 3600                      # a longer pause starts a new trip

# Only raster pictures (an SVG could carry script), recognised by their first bytes
_IMAGE_SIGNATURES = (
    (b"\x89PNG\r\n\x1a\n", "png", "image/png"),
    (b"\xff\xd8\xff", "jpg", "image/jpeg"),
    (b"GIF87a", "gif", "image/gif"),
    (b"GIF89a", "gif", "image/gif"),
)


class MapError(Exception):
    """A site-map request that cannot be fulfilled; carries an HTTP status and a stable code."""

    def __init__(self, message: str, status: int = 400, code: str = "invalid", fields: Optional[Dict[str, str]] = None):
        super().__init__(message)
        self.message, self.status, self.code, self.fields = message, status, code, fields or {}

    def payload(self) -> Dict[str, Any]:
        body: Dict[str, Any] = {"status": "error", "code": self.code, "message": self.message}
        if self.fields:
            body["fields"] = self.fields
        return body


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def image_kind(payload: bytes) -> Optional[Tuple[str, str]]:
    """(extension, mime type) of a PNG, JPEG, GIF or WebP picture, else None."""
    for signature, ext, mime in _IMAGE_SIGNATURES:
        if payload.startswith(signature):
            return ext, mime
    if len(payload) >= 12 and payload[:4] == b"RIFF" and payload[8:12] == b"WEBP":
        return "webp", "image/webp"
    return None


def _fraction(value: Any) -> Optional[float]:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if math.isnan(number) or not 0.0 <= number <= 1.0:
        return None
    return round(number, 5)


def _clean_waypoints(raw: Any) -> Optional[List[List[float]]]:
    if raw in (None, ""):
        return []
    if not isinstance(raw, list) or len(raw) > MAX_WAYPOINTS:
        return None
    points = []
    for item in raw:
        if not isinstance(item, (list, tuple)) or len(item) != 2:
            return None
        x, y = _fraction(item[0]), _fraction(item[1])
        if x is None or y is None:
            return None
        points.append([x, y])
    return points


def _clean_distance(raw: Any) -> Optional[float]:
    try:
        number = float(raw)
    except (TypeError, ValueError):
        return None
    if math.isnan(number) or not DISTANCE_RANGE_M[0] <= number <= DISTANCE_RANGE_M[1]:
        return None
    return round(number, 1)


def _clean_limit(raw: Any) -> Optional[float]:
    try:
        number = float(raw)
    except (TypeError, ValueError):
        return None
    if math.isnan(number) or not SPEED_LIMIT_RANGE[0] <= number <= SPEED_LIMIT_RANGE[1]:
        return None
    return round(number, 1)


# =====================================================================
# Storage
# =====================================================================

def _empty() -> Dict[str, Any]:
    return {"version": 1, "revision": "", "image": None, "points": [], "paths": [],
            "settings": {"speed_limit_kmh": DEFAULT_SPEED_LIMIT_KMH}, "acknowledged": {}}


class SiteMapStore:
    """The site map of this computer, kept in one small JSON file (re-read when it changes)."""

    def __init__(self, base_dir: Path):
        self.base_dir = Path(base_dir)
        self.path = self.base_dir / "site_map.json"
        self.image_dir = self.base_dir / "site_map"
        self._lock = threading.RLock()
        self._cache: Tuple[Optional[int], Optional[Dict[str, Any]]] = (None, None)

    # -- reading and writing ---------------------------------------------

    def _read(self) -> Dict[str, Any]:
        with self._lock:
            try:
                stamp = self.path.stat().st_mtime_ns
            except OSError:
                return _empty()
            if self._cache[0] == stamp and self._cache[1] is not None:
                return self._cache[1]
            try:
                data = json.loads(self.path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                data = {}
            merged = _empty()
            if isinstance(data, dict):
                merged.update({k: v for k, v in data.items() if k in merged})
                merged["settings"] = {**_empty()["settings"], **(data.get("settings") or {})}
                if not isinstance(merged.get("acknowledged"), dict):
                    merged["acknowledged"] = {}
            self._cache = (stamp, merged)
            return merged

    def load(self) -> Dict[str, Any]:
        """A copy of the stored map (safe to change)."""
        return copy.deepcopy(self._read())

    def _write(self, data: Dict[str, Any]) -> Dict[str, Any]:
        data["revision"] = uuid.uuid4().hex[:12]
        self.base_dir.mkdir(parents=True, exist_ok=True)
        temp = self.path.with_suffix(".json.tmp")
        temp.write_text(json.dumps(data, indent=2), encoding="utf-8")
        os.replace(temp, self.path)
        self._cache = (None, None)
        return copy.deepcopy(data)

    def _change(self, fn: Callable[[Dict[str, Any]], Any]) -> Any:
        """Apply `fn` to a copy of the map and save it; returns what `fn` returns."""
        with self._lock:
            data = self.load()
            result = fn(data)
            try:
                self._write(data)
            except OSError as e:
                raise MapError(f"The site map could not be saved on this computer ({e}).", 503, "storage_unavailable")
            return result

    # -- picture -----------------------------------------------------------

    def set_image(self, payload: bytes) -> Dict[str, Any]:
        if not payload:
            raise MapError("Choose a picture of the map to upload.", 400, "no_image")
        if len(payload) > MAX_IMAGE_BYTES:
            raise MapError("The picture is too large. Use one under 15 MB.", 413, "image_too_large")
        kind = image_kind(payload)
        if kind is None:
            raise MapError("Upload a PNG, JPEG, GIF or WebP picture of the map.", 415, "unsupported_image")
        ext, mime = kind
        name = f"map-{uuid.uuid4().hex[:10]}.{ext}"
        try:
            self.image_dir.mkdir(parents=True, exist_ok=True)
            (self.image_dir / name).write_bytes(payload)
        except OSError as e:
            raise MapError(f"The picture could not be saved on this computer ({e}).", 503, "storage_unavailable")

        def apply(data):
            old = (data.get("image") or {}).get("file")
            data["image"] = {"file": name, "type": mime, "bytes": len(payload), "uploaded_at": _now_iso()}
            return old
        old = self._change(apply)
        if old and old != name:
            try:
                (self.image_dir / old).unlink()
            except OSError:
                pass
        return self.load()["image"]

    def image_file(self) -> Optional[Tuple[Path, str]]:
        image = self._read().get("image") or {}
        name = str(image.get("file") or "")
        if not re.fullmatch(r"map-[0-9a-f]{10}\.(png|jpg|gif|webp)", name):
            return None
        path = self.image_dir / name
        return (path, str(image.get("type") or "application/octet-stream")) if path.is_file() else None

    def reset(self) -> None:
        """Remove the picture, the points and the paths (the speed limit is kept)."""
        def apply(data):
            settings = data.get("settings")
            data.clear()
            data.update(_empty())
            data["settings"] = settings
        self._change(apply)
        if self.image_dir.is_dir():
            for path in self.image_dir.glob("map-*"):
                try:
                    path.unlink()
                except OSError:
                    pass

    # -- points ----------------------------------------------------------

    @staticmethod
    def _point(data: Dict[str, Any], point_id: str) -> Dict[str, Any]:
        for point in data["points"]:
            if point["point_id"] == point_id:
                return point
        raise MapError("This camera point no longer exists.", 404, "not_found")

    @staticmethod
    def _check_point(data: Dict[str, Any], body: Dict[str, Any], existing: Optional[Dict[str, Any]]) -> Dict[str, Any]:
        errors: Dict[str, str] = {}
        values: Dict[str, Any] = {}
        if "name" in body or existing is None:
            name = re.sub(r"\s+", " ", str(body.get("name") or "")).strip()
            if not name:
                errors["name"] = "Give this point a name, e.g. Gate or Hostel."
            elif len(name) > 40:
                errors["name"] = "Use at most 40 characters."
            elif any(p["name"].lower() == name.lower() and (existing is None or p["point_id"] != existing["point_id"])
                     for p in data["points"]):
                errors["name"] = "Another point already has this name."
            else:
                values["name"] = name
        for key in ("x", "y"):
            if key in body or existing is None:
                number = _fraction(body.get(key))
                if number is None:
                    errors[key] = "Place the point on the map."
                else:
                    values[key] = number
        if "camera_id" in body:
            camera_id = body.get("camera_id")
            values["camera_id"] = str(camera_id).strip()[:80] if camera_id else None
            values["camera_name"] = str(body.get("camera_name") or "").strip()[:60]
        if errors:
            raise MapError("Please correct the highlighted fields.", 400, "validation", errors)
        return values

    def add_point(self, body: Dict[str, Any]) -> Dict[str, Any]:
        def apply(data):
            if len(data["points"]) >= MAX_POINTS:
                raise MapError(f"A map can hold at most {MAX_POINTS} points.", 400, "too_many_points")
            values = self._check_point(data, body, None)
            point = {"point_id": "pt_" + uuid.uuid4().hex[:10], "name": values["name"], "x": values["x"],
                     "y": values["y"], "camera_id": values.get("camera_id"),
                     "camera_name": values.get("camera_name", ""), "created_at": _now_iso()}
            data["points"].append(point)
            return point
        return self._change(apply)

    def update_point(self, point_id: str, body: Dict[str, Any]) -> Dict[str, Any]:
        def apply(data):
            point = self._point(data, point_id)
            point.update(self._check_point(data, body, point))
            return dict(point)
        return self._change(apply)

    def delete_point(self, point_id: str) -> int:
        """Remove a point and the paths that end at it; returns how many paths went with it."""
        def apply(data):
            self._point(data, point_id)
            data["points"] = [p for p in data["points"] if p["point_id"] != point_id]
            before = len(data["paths"])
            data["paths"] = [p for p in data["paths"] if point_id not in (p["from"], p["to"])]
            return before - len(data["paths"])
        return self._change(apply)

    # -- paths -----------------------------------------------------------

    def add_path(self, body: Dict[str, Any]) -> Dict[str, Any]:
        def apply(data):
            ids = {p["point_id"] for p in data["points"]}
            start, end = str(body.get("from") or ""), str(body.get("to") or "")
            if start not in ids or end not in ids:
                raise MapError("A path has to start and end at camera points.", 400, "invalid_points")
            if start == end:
                raise MapError("A path has to connect two different points.", 400, "same_point")
            if any({p["from"], p["to"]} == {start, end} for p in data["paths"]):
                raise MapError("These two points are already connected. Edit that path instead.", 409, "duplicate")
            values = self._check_path(body, None)
            path = {"path_id": "pa_" + uuid.uuid4().hex[:10], "from": start, "to": end,
                    "distance_m": values["distance_m"], "waypoints": values.get("waypoints", []),
                    "created_at": _now_iso()}
            data["paths"].append(path)
            return path
        return self._change(apply)

    @staticmethod
    def _check_path(body: Dict[str, Any], existing: Optional[Dict[str, Any]]) -> Dict[str, Any]:
        errors: Dict[str, str] = {}
        values: Dict[str, Any] = {}
        if "distance_m" in body or existing is None:
            distance = _clean_distance(body.get("distance_m"))
            if distance is None:
                errors["distance_m"] = "Enter the distance along this path (1 m to 1000 km)."
            else:
                values["distance_m"] = distance
        if "waypoints" in body:
            waypoints = _clean_waypoints(body.get("waypoints"))
            if waypoints is None:
                errors["waypoints"] = "The drawn line could not be read."
            else:
                values["waypoints"] = waypoints
        if errors:
            raise MapError("Please correct the highlighted fields.", 400, "validation", errors)
        return values

    def update_path(self, path_id: str, body: Dict[str, Any]) -> Dict[str, Any]:
        def apply(data):
            for path in data["paths"]:
                if path["path_id"] == path_id:
                    path.update(self._check_path(body, path))
                    return dict(path)
            raise MapError("This path no longer exists.", 404, "not_found")
        return self._change(apply)

    def delete_path(self, path_id: str) -> None:
        def apply(data):
            before = len(data["paths"])
            data["paths"] = [p for p in data["paths"] if p["path_id"] != path_id]
            if len(data["paths"]) == before:
                raise MapError("This path no longer exists.", 404, "not_found")
        self._change(apply)

    # -- settings and acknowledged alarms -----------------------------------

    def update_settings(self, body: Dict[str, Any]) -> Dict[str, Any]:
        def apply(data):
            if "speed_limit_kmh" in body:
                limit = _clean_limit(body.get("speed_limit_kmh"))
                if limit is None:
                    raise MapError("Please correct the highlighted fields.", 400, "validation",
                                   {"speed_limit_kmh": "Enter a speed limit from 1 to 300 km/h."})
                data["settings"]["speed_limit_kmh"] = limit
            return dict(data["settings"])
        return self._change(apply)

    def acknowledge(self, alarm_ids: Iterable[str]) -> int:
        wanted = [str(a) for a in alarm_ids if re.fullmatch(r"[0-9a-f]{16}", str(a))]
        if not wanted:
            return 0

        def apply(data):
            acked = data["acknowledged"]
            stamp = _now_iso()
            added = 0
            for alarm_id in wanted:
                if alarm_id not in acked:
                    acked[alarm_id] = stamp
                    added += 1
            if len(acked) > MAX_ACKNOWLEDGED:                         # keep the newest
                keep = sorted(acked.items(), key=lambda item: item[1])[-MAX_ACKNOWLEDGED:]
                data["acknowledged"] = dict(keep)
            return added
        return self._change(apply)


# =====================================================================
# Routes between points
# =====================================================================

def shortest_routes(points: List[Dict[str, Any]], paths: List[Dict[str, Any]]) -> Dict[str, Dict[str, Dict[str, Any]]]:
    """For every pair of connected points: the shortest drawn route (paths work both ways).

    routes[a][b] = {"distance_m", "points": [a, ..., b], "paths": [path ids in order]}
    """
    graph: Dict[str, List[Tuple[str, float, str]]] = {p["point_id"]: [] for p in points}
    for path in paths:
        if path["from"] in graph and path["to"] in graph:
            graph[path["from"]].append((path["to"], float(path["distance_m"]), path["path_id"]))
            graph[path["to"]].append((path["from"], float(path["distance_m"]), path["path_id"]))
    routes: Dict[str, Dict[str, Dict[str, Any]]] = {}
    for source in graph:
        best: Dict[str, float] = {source: 0.0}
        previous: Dict[str, Tuple[str, str]] = {}
        queue = [(0.0, source)]
        while queue:
            distance, node = heapq.heappop(queue)
            if distance > best.get(node, math.inf):
                continue
            for neighbour, length, path_id in graph[node]:
                candidate = distance + length
                if candidate < best.get(neighbour, math.inf):
                    best[neighbour] = candidate
                    previous[neighbour] = (node, path_id)
                    heapq.heappush(queue, (candidate, neighbour))
        routes[source] = {}
        for target, distance in best.items():
            if target == source:
                continue
            chain, used, node = [target], [], target
            while node != source:
                node, path_id = previous[node]
                chain.append(node)
                used.append(path_id)
            routes[source][target] = {"distance_m": round(distance, 1), "points": chain[::-1], "paths": used[::-1]}
    return routes


# =====================================================================
# Sightings, journeys and speed alarms
# =====================================================================

def _plate_norm(value: Any) -> str:
    norm = re.sub(r"[^A-Z0-9]", "", str(value or "").upper())
    return "" if norm in ("NOPLATE", "NONE", "NA", "UNKNOWN") else norm


def parse_time(value: Any) -> Optional[datetime]:
    try:
        stamp = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return stamp if stamp.tzinfo else stamp.replace(tzinfo=timezone.utc)


def _name_key(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip().lower()


def match_sightings(records: Iterable[Dict[str, Any]], points: List[Dict[str, Any]],
                    camera_names: Optional[Dict[str, str]] = None) -> List[Dict[str, Any]]:
    """The detection records made by cameras on the map, as sightings at their points (oldest first).

    camera_names: camera id -> current name in the camera registry (when it can be read).
    """
    camera_names = camera_names or {}
    by_id: Dict[str, Dict[str, Any]] = {}
    by_name: Dict[str, Dict[str, Any]] = {}
    for point in points:
        camera_id = point.get("camera_id")
        if not camera_id:
            continue
        by_id[str(camera_id)] = point
        for name in (camera_names.get(camera_id), point.get("camera_name")):
            if name:
                by_name.setdefault(_name_key(name), point)

    sightings = []
    for record in records:
        plate = _plate_norm(record.get("plate_number"))
        if not plate:
            continue
        point = by_id.get(str(record.get("camera_id") or "")) or by_name.get(_name_key(record.get("camera_source")))
        if point is None:
            continue
        seen = parse_time(record.get("timestamp"))
        if seen is None:
            continue
        left = parse_time(record.get("last_seen"))
        sightings.append({
            "detection_id": str(record.get("detection_id") or record.get("id") or ""),
            "plate_norm": plate,
            "plate": str(record.get("plate_number") or plate),
            "point_id": point["point_id"],
            "point_name": point["name"],
            "camera_name": str(record.get("camera_source") or ""),
            "time": seen,
            "left": left if left and left >= seen else seen,
            "is_demo": bool(record.get("is_demo")),
        })
    sightings.sort(key=lambda s: s["time"])
    return sightings


def alarm_id(detection_a: str, detection_b: str) -> str:
    return hashlib.sha1(f"{detection_a}|{detection_b}".encode("utf-8")).hexdigest()[:16]


def _hop(a: Dict[str, Any], b: Dict[str, Any], routes, limit_kmh: float) -> Dict[str, Any]:
    seconds = (b["arrived"] - a["departed"]).total_seconds()
    route = routes.get(a["point_id"], {}).get(b["point_id"])
    hop = {
        "alarm_id": alarm_id(a["last_detection"], b["first_detection"]),
        "from_point": a["point_id"], "from_name": a["point_name"],
        "to_point": b["point_id"], "to_name": b["point_name"],
        "departed": a["departed"].isoformat(), "arrived": b["arrived"].isoformat(),
        "seconds": round(seconds, 1), "limit_kmh": limit_kmh,
        "distance_m": None, "min_seconds": None, "speed_kmh": None,
        "route_points": [a["point_id"], b["point_id"]], "route_paths": [],
        "overspeed": False, "status": "ok",
        "detections": [a["last_detection"], b["first_detection"]],
    }
    if route is None:
        hop["status"] = "no_path"              # no drawn path joins the two points: nothing to measure
        return hop
    distance = route["distance_m"]
    min_seconds = distance / (limit_kmh / 3.6)
    hop.update(distance_m=distance, min_seconds=round(min_seconds, 1),
               route_points=route["points"], route_paths=route["paths"])
    if seconds <= 0:
        hop["status"] = "invalid_time"         # seen at both at once: clocks or a misread plate
        return hop
    hop["speed_kmh"] = round(distance / seconds * 3.6, 1)
    if seconds < min_seconds:
        hop["overspeed"] = True
        hop["status"] = "overspeed"
    return hop


def build_journeys(sightings: List[Dict[str, Any]], routes, limit_kmh: float,
                   trip_gap_seconds: float = TRIP_GAP_SECONDS) -> Dict[str, Dict[str, Any]]:
    """Per plate: its trips across the map - the stops (one per visit to a point) and the hops between them."""
    by_plate: Dict[str, List[Dict[str, Any]]] = {}
    for sighting in sightings:
        by_plate.setdefault(sighting["plate_norm"], []).append(sighting)

    journeys: Dict[str, Dict[str, Any]] = {}
    for plate, items in by_plate.items():
        trips: List[List[Dict[str, Any]]] = []
        for s in items:
            last_stop = trips[-1][-1] if trips else None
            gap = (s["time"] - last_stop["departed"]).total_seconds() if last_stop else None
            if last_stop is None or gap > trip_gap_seconds:
                trips.append([])
                last_stop = None
            if last_stop is not None and last_stop["point_id"] == s["point_id"]:
                # Still at (or back at) the same camera: one longer stop
                last_stop["departed"] = max(last_stop["departed"], s["left"])
                last_stop["last_detection"] = s["detection_id"]
                last_stop["sightings"] += 1
                continue
            trips[-1].append({"point_id": s["point_id"], "point_name": s["point_name"],
                              "arrived": s["time"], "departed": s["left"], "sightings": 1,
                              "first_detection": s["detection_id"], "last_detection": s["detection_id"],
                              "camera_name": s["camera_name"]})

        out_trips = []
        for stops in trips:
            hops = [_hop(a, b, routes, limit_kmh) for a, b in zip(stops, stops[1:])]
            out_trips.append({
                "start": stops[0]["arrived"].isoformat(), "end": stops[-1]["departed"].isoformat(),
                "stops": [{"point_id": s["point_id"], "point_name": s["point_name"], "camera_name": s["camera_name"],
                           "arrived": s["arrived"].isoformat(), "departed": s["departed"].isoformat(),
                           "sightings": s["sightings"]} for s in stops],
                "hops": hops,
                "overspeed": sum(1 for h in hops if h["overspeed"]),
            })
        journeys[plate] = {
            "plate_norm": plate, "plate": items[-1]["plate"],
            "is_demo": all(s["is_demo"] for s in items),
            "sightings": len(items), "first_seen": items[0]["time"].isoformat(),
            "last_seen": items[-1]["time"].isoformat(), "last_point": items[-1]["point_name"],
            "points": sorted({s["point_name"] for s in items}),
            "trips": out_trips, "overspeed": sum(t["overspeed"] for t in out_trips),
        }
    return journeys


def speed_alarms(journeys: Dict[str, Dict[str, Any]], acknowledged: Dict[str, str]) -> List[Dict[str, Any]]:
    """Every hop driven faster than the limit, newest first."""
    alarms = []
    for journey in journeys.values():
        for index, trip in enumerate(journey["trips"]):
            for hop in trip["hops"]:
                if not hop["overspeed"]:
                    continue
                alarms.append({**{k: v for k, v in hop.items() if k not in ("route_points", "route_paths")},
                               "plate": journey["plate"], "plate_norm": journey["plate_norm"],
                               "trip_index": index, "trip_start": trip["start"],
                               "is_demo": journey["is_demo"],
                               "acknowledged": hop["alarm_id"] in acknowledged,
                               "acknowledged_at": acknowledged.get(hop["alarm_id"])})
    alarms.sort(key=lambda a: a["arrived"], reverse=True)
    return alarms


def records_from_observations(rows: Iterable[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Rows of the local vehicle history (HistoryStore.recent_observations) as detection records."""
    records = []
    for row in rows:
        plate = row.get("plate_display") or row.get("plate_norm")
        if not plate or not row.get("plate_reliable", 1):
            continue
        records.append({"detection_id": row.get("observation_id"), "timestamp": row.get("timestamp"),
                        "last_seen": row.get("last_seen"), "plate_number": plate,
                        "camera_id": row.get("camera_id"), "camera_source": row.get("camera_name") or ""})
    return records


def analyse(data: Dict[str, Any], sightings: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Routes, journeys and speed alarms for a stored map (SiteMapStore.load()) and its sightings."""
    limit = float(data["settings"]["speed_limit_kmh"])
    routes = shortest_routes(data["points"], data["paths"])
    journeys = build_journeys(sightings, routes, limit)
    return {"limit": limit, "routes": routes, "sightings": sightings, "journeys": journeys,
            "alarms": speed_alarms(journeys, data.get("acknowledged") or {})}


# =====================================================================
# Demonstration sightings
# =====================================================================

DEMO_PLATES = ["TS09AB1234", "KA05MB9102", "MH12DE1433", "AP28CK4410", "TG07EZ0099", "DL3CAB8821"]
DEMO_SPEEDS_KMH = [14.0, 32.0, 18.0, 45.0, 11.0, 24.0]


def demo_sightings(points: List[Dict[str, Any]], paths: List[Dict[str, Any]],
                   now: Optional[datetime] = None) -> List[Dict[str, Any]]:
    """Sample sightings across the drawn paths (clearly flagged), so a new map can be tried out.

    Some sample vehicles drive faster than 20 km/h on purpose. Nothing is generated
    until at least two points are connected by a path.
    """
    neighbours: Dict[str, List[Tuple[str, float]]] = {}
    names = {p["point_id"]: p["name"] for p in points}
    for path in paths:
        if path["from"] in names and path["to"] in names:
            neighbours.setdefault(path["from"], []).append((path["to"], float(path["distance_m"])))
            neighbours.setdefault(path["to"], []).append((path["from"], float(path["distance_m"])))
    if not neighbours:
        return []
    now = now or datetime.now(timezone.utc)
    rng = random.Random("|".join(sorted(p["path_id"] for p in paths)))
    starts = sorted(neighbours)
    sightings = []
    for index, plate in enumerate(DEMO_PLATES):
        speed = DEMO_SPEEDS_KMH[index] / 3.6
        clock = now - timedelta(minutes=12 + index * 23)
        node, previous = rng.choice(starts), None
        for stop in range(rng.randint(2, 4) + 1):
            dwell = timedelta(seconds=rng.randint(4, 40))
            detection = f"demo-map-{index}-{stop}"
            sightings.append({"detection_id": detection, "plate_norm": plate, "plate": plate,
                              "point_id": node, "point_name": names[node], "camera_name": names[node],
                              "time": clock, "left": clock + dwell, "is_demo": True})
            options = [n for n in neighbours.get(node, []) if n[0] != previous] or neighbours.get(node, [])
            if not options:
                break
            following, distance = rng.choice(options)
            clock = clock + dwell + timedelta(seconds=distance / speed)
            previous, node = node, following
            if clock > now:
                break
    sightings.sort(key=lambda s: s["time"])
    return sightings
