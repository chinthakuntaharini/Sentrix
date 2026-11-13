"""
Site map API: the map picture, camera points, paths, sightings, journeys and speed alarms.

    GET            /api/map                    the map: points, paths and the speed limit
    GET            /api/map/image              the map picture
    GET            /api/map/locations          history by location: sightings per camera point
    GET            /api/map/sightings          sightings, newest first (?point=, plate=, from=, to=)
    GET            /api/map/journeys           vehicles seen on the map, or one plate's trips (?plate=)
    GET            /api/map/alarms             speed alarms (?state=open|all)
    POST           /api/map/alarms/ack         acknowledge alarms ({"ids": [...]} or {"all": true})

The map, its camera points, paths and the speed limit are set up in the
desktop app only; the website shows them. The logic lives in multicam/site_map.py. As in dashboard_api, `demo=1` gives
demonstration sightings only (generated along the drawn paths), anything else
real detections only.
"""

import threading
from typing import Any, Dict, List, Optional, Tuple

from flask import Blueprint, Response, jsonify, request

from web.security import SCOPE_READ, SCOPE_WRITE
from multicam.site_map import MapError, analyse, demo_sightings, match_sightings, parse_time


def register(app, ctx) -> None:
    bp = Blueprint("site_map", __name__)
    policy = ctx.policy
    cache_lock = threading.Lock()
    cache: Dict[str, Any] = {"key": None, "value": None}

    def store():
        return ctx.site_map

    def demo_mode() -> bool:
        return ctx.demo_requested() is True

    def map_error(error: MapError):
        return jsonify(error.payload()), error.status

    def registry_cameras() -> Tuple[Dict[str, Dict[str, Any]], bool]:
        """Cameras of the shared registry by id (name and live state), and whether it could be read."""
        gateway = ctx.cameras
        if not gateway.enabled:
            return {}, False
        try:
            cameras = gateway.registry.list()
            live = gateway.live_status()
        except Exception as e:
            ctx.logger.warning(f"Camera registry unavailable for the site map: {ctx.short_error(e)}")
            return {}, False
        statuses = (live or {}).get("cameras", {})
        result = {}
        for cam in cameras:
            state = (statuses.get(cam.camera_id) or {}).get("status")
            if state is None:
                state = "disabled" if not cam.enabled else ("connecting" if live is not None else "unknown")
            result[cam.camera_id] = {"name": cam.name, "enabled": cam.enabled, "state": state}
        return result, True

    def describe_map(data: Dict[str, Any]) -> Dict[str, Any]:
        cameras, registry_ok = registry_cameras()
        points = []
        for point in data["points"]:
            item = dict(point)
            camera_id = point.get("camera_id")
            if camera_id:
                camera = cameras.get(camera_id)
                item["camera"] = {"camera_id": camera_id,
                                  "name": camera["name"] if camera else point.get("camera_name") or "",
                                  "exists": bool(camera) if registry_ok else None,
                                  "state": camera["state"] if camera else "unknown"}
            else:
                item["camera"] = None
            points.append(item)
        image = data.get("image")
        return {
            "configured": bool(image),
            "revision": data.get("revision") or "",
            "image": ({"url": "/api/map/image?v=" + image["file"].split(".")[0], "type": image["type"],
                       "bytes": image["bytes"], "uploaded_at": image["uploaded_at"]} if image else None),
            "points": points,
            "paths": data["paths"],
            "settings": data["settings"],
            "cameras_available": registry_ok,
        }

    def analysis(demo: bool) -> Dict[str, Any]:
        """Sightings, journeys and alarms for the current map (shared while nothing changes)."""
        data = store().load()
        if demo:
            records: List[Dict[str, Any]] = []
            camera_names: Dict[str, str] = {}
            key: Optional[Tuple] = ("demo", data.get("revision"), int(ctx.time.time() // 30))
        else:
            records = ctx.load_detections(False).records
            cameras, _ = registry_cameras()
            camera_names = {camera_id: cam["name"] for camera_id, cam in cameras.items()}
            stamps = (str(records[0].get("timestamp")), str(records[-1].get("timestamp"))) if records else ("", "")
            key = ("real", data.get("revision"), len(records), stamps, tuple(sorted(camera_names.items())))
        with cache_lock:
            if cache["key"] == key:
                return cache["value"]
        if demo:
            sightings = demo_sightings(data["points"], data["paths"])
        else:
            sightings = match_sightings(records, data["points"], camera_names)
        value = analyse(data, sightings)
        with cache_lock:
            cache.update(key=key, value=value)
        return value

    def clear_cache() -> None:
        with cache_lock:
            cache.update(key=None, value=None)

    def int_arg(name: str, default: int, low: int, high: int) -> int:
        try:
            return max(low, min(high, int(request.args.get(name, default))))
        except (TypeError, ValueError):
            return default

    # ------------------------------------------------------------------
    # Map and picture (read only: they are set up in the desktop app)
    # ------------------------------------------------------------------

    @bp.route("/api/map")
    @policy.require(SCOPE_READ)
    def map_endpoint():
        return jsonify({"status": "success", **describe_map(store().load())})

    @bp.route("/api/map/image")
    @policy.require(SCOPE_READ)
    def map_image():
        found = store().image_file()
        if found is None:
            return jsonify({"status": "error", "code": "not_found", "message": "No map has been uploaded."}), 404
        path, mime = found
        response = Response(path.read_bytes(), mimetype=mime)
        response.headers["Cache-Control"] = "private, max-age=31536000, immutable"   # the URL changes with the picture
        return response

    @bp.route("/api/map/locations")
    @policy.require(SCOPE_READ)
    def locations_endpoint():
        """History by location: per camera point, how many sightings, of how many vehicles, and when last."""
        demo = demo_mode()
        sightings = analysis(demo)["sightings"]
        summary: Dict[str, Dict[str, Any]] = {}
        for s in sightings:
            entry = summary.setdefault(s["point_id"], {"sightings": 0, "plates": set(), "last_seen": None,
                                                       "last_plate": ""})
            entry["sightings"] += 1
            entry["plates"].add(s["plate_norm"])
            entry["last_seen"], entry["last_plate"] = s["time"].isoformat(), s["plate"]   # sightings are oldest first
        locations = []
        for point in store().load()["points"]:
            entry = summary.get(point["point_id"], {"sightings": 0, "plates": set(), "last_seen": None,
                                                    "last_plate": ""})
            locations.append({"point_id": point["point_id"], "name": point["name"],
                              "camera_name": point.get("camera_name") or "", "has_camera": bool(point.get("camera_id")),
                              "sightings": entry["sightings"], "vehicles": len(entry["plates"]),
                              "last_seen": entry["last_seen"], "last_plate": entry["last_plate"]})
        return jsonify({"status": "success", "demo": demo, "locations": locations})

    # ------------------------------------------------------------------
    # Sightings, journeys and alarms
    # ------------------------------------------------------------------

    @bp.route("/api/map/sightings")
    @policy.require(SCOPE_READ)
    def sightings_endpoint():
        demo = demo_mode()
        point = (request.args.get("point") or "").strip()
        plate = ctx.normalise_plate(request.args.get("plate"))
        start = parse_time(request.args.get("from")) if request.args.get("from") else None
        end = parse_time(request.args.get("to")) if request.args.get("to") else None

        def keep(s: Dict[str, Any]) -> bool:
            return ((not point or s["point_id"] == point) and (not plate or plate in s["plate_norm"])
                    and (start is None or s["time"] >= start) and (end is None or s["time"] <= end))
        items = [s for s in analysis(demo)["sightings"] if keep(s)][::-1]
        total = len(items)
        items = items[:int_arg("limit", 50, 1, 500)]
        return jsonify({"status": "success", "demo": demo, "total": total, "sightings": [
            {"detection_id": s["detection_id"], "plate": s["plate"], "plate_norm": s["plate_norm"],
             "point_id": s["point_id"], "location": s["point_name"], "camera_name": s["camera_name"],
             "timestamp": s["time"].isoformat(), "last_seen": s["left"].isoformat(), "is_demo": s["is_demo"]}
            for s in items]})

    @bp.route("/api/map/journeys")
    @policy.require(SCOPE_READ)
    def journeys_endpoint():
        demo = demo_mode()
        result = analysis(demo)
        journeys = result["journeys"]
        plate = ctx.normalise_plate(request.args.get("plate"))
        if plate:
            journey = journeys.get(plate)
            if journey is None:
                return jsonify({"status": "error", "code": "not_found",
                                "message": "This vehicle has not been seen by the cameras on the map."}), 404
            return jsonify({"status": "success", "demo": demo, "limit_kmh": result["limit"], "journey": journey})
        query = ctx.normalise_plate(request.args.get("q"))
        vehicles = [dict(j, trips=len(j["trips"])) for j in journeys.values()
                    if not query or query in j["plate_norm"]]
        vehicles.sort(key=lambda v: v["last_seen"], reverse=True)
        return jsonify({"status": "success", "demo": demo, "limit_kmh": result["limit"], "total": len(vehicles),
                        "vehicles": vehicles[:int_arg("limit", 100, 1, 1000)]})

    @bp.route("/api/map/alarms")
    @policy.require(SCOPE_READ)
    def alarms_endpoint():
        demo = demo_mode()
        result = analysis(demo)
        alarms = result["alarms"]
        open_alarms = [a for a in alarms if not a["acknowledged"]]
        shown = alarms if request.args.get("state") == "all" else open_alarms
        return jsonify({"status": "success", "demo": demo, "limit_kmh": result["limit"],
                        "configured": bool(store().load().get("image")),
                        "open_count": len(open_alarms), "total": len(alarms),
                        "alarms": shown[:int_arg("limit", 50, 1, 1000)]})

    @bp.route("/api/map/alarms/ack", methods=["POST"])
    @policy.require(SCOPE_READ)
    def acknowledge_alarms():
        refused = policy.denial(SCOPE_WRITE)
        if refused is not None:
            return refused
        if demo_mode():
            return jsonify({"status": "error", "code": "demo_mode",
                            "message": "Demonstration alarms cannot be acknowledged. Switch demonstration data off first."}), 409
        body = request.get_json(silent=True) or {}
        if body.get("all"):
            ids = [a["alarm_id"] for a in analysis(False)["alarms"] if not a["acknowledged"]]
        else:
            ids = body.get("ids") if isinstance(body.get("ids"), list) else []
        try:
            count = store().acknowledge(ids[:5000])
        except MapError as e:
            return map_error(e)
        clear_cache()
        return jsonify({"status": "success", "acknowledged": count})

    app.register_blueprint(bp)
