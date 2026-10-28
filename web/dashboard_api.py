"""
Dashboard API: the endpoints added for the redesigned website.

    GET            /api/session                 who the caller is and what they may do
    POST, DELETE   /api/session                 sign in with the access token / sign out
    GET            /api/system                  data source, capabilities and versions (no secrets)
    GET            /api/overview                summary figures and recent activity
    GET            /api/records                 searchable, sortable, paginated vehicle records
    GET            /api/history                 chronological history of one number plate
    GET            /api/evidence/<id>           evidence snapshot kept on the monitoring computer
    GET, POST      /api/cameras                 list / add cameras
    PUT, DELETE    /api/cameras/<id>            edit / remove a camera
    GET            /api/cameras/live            status of every camera (light, for polling)
    GET            /api/cameras/<id>/snapshot   JPEG preview from the running desktop engine

The original endpoints stay in web/app.py. This module receives that module as
`ctx` and looks its objects up at request time (so they can be replaced in tests).

Unlike the original endpoints these never mix demonstration records into real
data: `demo=1` returns demonstration data only, anything else real data only.
"""

import base64
import html
import math
import re
import urllib.parse
from collections import OrderedDict
from typing import Any, Dict, List, Optional, Tuple

from flask import Blueprint, Response, jsonify, request

from web.camera_gateway import CameraError
from web.security import SCOPE_CAMERAS, SCOPE_READ

MOVEMENT_LABELS = {"entry": "Entry", "exit": "Exit", "zone_crossing": "Zone crossing"}
GRID_TILE_COUNTS = (4, 16, 36)          # 2x2, 4x4 and 6x6, as in the desktop app


_STATE_CODES = set(("AN AP AR AS BR CG CH DD DL DN GA GJ HP HR JH JK KA KL LA LD MH ML MN MP MZ NL OD OR PB "
                     "PY RJ SK TG TN TR TS UA UK UP WB").split())


def format_plate_text(text: str) -> str:
    """Registration spacing, as on the plate: 'TS09AB1234' -> 'TS 09 AB 1234' (others as read)."""
    raw = str(text or "").strip()
    norm = re.sub(r"[^A-Z0-9]", "", raw.upper())
    m = re.match(r"^([A-Z]{2})(\d{1,2})([A-Z]{0,3})(\d{4})$", norm)
    if m and m.group(1) in _STATE_CODES:
        return " ".join(g for g in m.groups() if g)
    m = re.match(r"^(\d{2})(BH)(\d{4})([A-Z]{1,2})$", norm)
    if m:
        return " ".join(m.groups())
    return raw.upper()


def generate_plate_svg(plate_text: str) -> bytes:
    clean_plate = html.escape(format_plate_text(plate_text) or "IND VEHICLE")
    svg = f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 320 100" width="320" height="100">
  <defs>
    <linearGradient id="plateGrad" x1="0%" y1="0%" x2="0%" y2="100%">
      <stop offset="0%" stop-color="#ffffff"/>
      <stop offset="100%" stop-color="#f8fafc"/>
    </linearGradient>
    <linearGradient id="blueStrip" x1="0%" y1="0%" x2="0%" y2="100%">
      <stop offset="0%" stop-color="#0284c7"/>
      <stop offset="100%" stop-color="#0369a1"/>
    </linearGradient>
  </defs>
  <rect width="320" height="100" rx="10" fill="#090d16"/>
  <rect x="6" y="6" width="308" height="88" rx="8" fill="url(#plateGrad)" stroke="#1e293b" stroke-width="3"/>
  <path d="M 6 14 A 8 8 0 0 1 14 6 L 38 6 L 38 94 L 14 94 A 8 8 0 0 1 6 86 Z" fill="url(#blueStrip)"/>
  <text x="22" y="45" fill="#ffffff" font-family="-apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif" font-size="11" font-weight="900" text-anchor="middle" letter-spacing="1">IND</text>
  <circle cx="22" cy="62" r="6" fill="none" stroke="#ffffff" stroke-width="1.5" stroke-dasharray="2,1"/>
  <circle cx="22" cy="62" r="2" fill="#ffffff"/>
  <text x="175" y="58" fill="#0f172a" font-family="'Consolas', 'Courier New', monospace, sans-serif" font-size="{28 if len(clean_plate) <= 11 else 23}" font-weight="900" letter-spacing="2" text-anchor="middle">{clean_plate}</text>
  <text x="175" y="80" fill="#64748b" font-family="-apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif" font-size="9" font-weight="700" letter-spacing="1.5" text-anchor="middle">SENTRIX AI CAPTURE</text>
</svg>"""
    return svg.encode("utf-8")


def _int_arg(name: str, default: int, low: int, high: int) -> int:
    try:
        return max(low, min(high, int(request.args.get(name, default))))
    except (TypeError, ValueError):
        return default


def register(app, ctx) -> None:
    bp = Blueprint("dashboard", __name__)
    policy = ctx.policy

    def demo_mode() -> bool:
        return ctx.demo_requested() is True

    def watch_index(demo: bool) -> Dict[str, Dict[str, Any]]:
        """Watchlist entries by normalised plate."""
        return {ctx.normalise_plate(w.get("plate_number")): w for w in ctx.load_watchlist(demo)["items"]}

    # ------------------------------------------------------------------
    # Session and system
    # ------------------------------------------------------------------

    @bp.route("/api/session", methods=["GET", "POST", "DELETE"])
    def session_endpoint():
        if request.method == "POST":
            if not policy.same_origin():
                return jsonify({"status": "error", "code": "cross_origin",
                                "message": "Requests from other sites are not accepted."}), 403
            if not policy.token_required:
                return jsonify({"status": "error", "code": "no_token_configured",
                                "message": "No access token is configured on this server."}), 400
            wait = policy.locked_out()
            if wait > 0:
                return jsonify({"status": "error", "code": "locked_out",
                                "message": f"Too many attempts. Try again in {int(math.ceil(wait))} seconds."}), 429
            body = request.get_json(silent=True) or {}
            if not policy.login(str(body.get("token") or "")):
                return jsonify({"status": "error", "code": "invalid_token",
                                "message": "That access token is not correct."}), 401
        elif request.method == "DELETE":
            policy.logout()
        return jsonify({"status": "success", "access": policy.describe()})

    @bp.route("/api/system")
    @policy.require(SCOPE_READ)
    def system_info():
        data = ctx.load_detections(False)
        settings = ctx.settings
        manager = ctx.db_manager
        live = ctx.cameras.live_status() if ctx.cameras.enabled else None
        if ctx.os.environ.get("AWS_LAMBDA_FUNCTION_NAME"):
            deployment = "AWS Lambda"
        elif ctx.os.environ.get("VERCEL"):
            deployment = "Vercel"
        else:
            deployment = "This computer"
        return jsonify({
            "status": "success",
            "version": ctx.asset_version(),
            "deployment": deployment,
            "access": policy.describe(),
            "database": {
                "mode": settings.get("database_mode", "cloud"),
                "region": settings.get("aws_region", "us-east-1"),
                "detections_table": getattr(manager, "detections_table_name", ""),
                "watchlist_table": getattr(manager, "watchlist_table_name", ""),
                "state": data.state, "source": data.source, "message": data.message,
                "record_limit": ctx.DETECTION_LIMIT,
            },
            "local_history": {"available": ctx.local_history.available,
                              "stats": ctx.local_history.stats() if ctx.local_history.available else None},
            "cameras": {"available": ctx.cameras.enabled, "reason": ctx.cameras.reason,
                        "engine_running": live is not None, "engine": (live or {}).get("engine")},
        })

    # ------------------------------------------------------------------
    # Overview
    # ------------------------------------------------------------------

    @bp.route("/api/overview")
    @policy.require(SCOPE_READ)
    def overview():
        demo = demo_mode()
        data = ctx.load_detections(demo)
        records = data.records
        analytics = ctx.compute_analytics(records, ctx.timezone_offset_minutes())
        plate_timestamps = ctx.group_timestamps(records)
        summary = dict(analytics["summary"])
        summary["unique_plates"] = len({ctx.normalise_plate(r.get("plate_number")) for r in records
                                        if r.get("plate_number")})
        if not summary.get("has_peak"):
            summary["peak_hour"] = None                 # nothing invented when there is no data
        return jsonify({
            "status": "success",
            "summary": summary,
            "recent": [ctx.enrich_record(r, plate_timestamps) for r in records[:12]],
            "recent_alerts": [ctx.enrich_record(r, plate_timestamps)
                              for r in records if r.get("watchlist_hit")][:8],
            "hourly_density": analytics["hourly_density"],
            "state_distribution": analytics["state_distribution"][:6],
            "vehicle_types": analytics["vehicle_types"],
            "cameras": ctx.cameras.summary(),
            **data.meta(),
        })

    # ------------------------------------------------------------------
    # Vehicle records
    # ------------------------------------------------------------------

    def vehicle_rows(records: List[Dict[str, Any]], watch: Dict[str, Dict[str, Any]]) -> List[Dict[str, Any]]:
        """One row per number plate, built from its detections (records are newest first)."""
        groups: "OrderedDict[str, List[Dict[str, Any]]]" = OrderedDict()
        for r in records:
            norm = ctx.normalise_plate(r.get("plate_number"))
            if norm:
                groups.setdefault(norm, []).append(r)
        rows = []
        for norm, items in groups.items():
            newest = items[0]
            pictured = next((i for i in items if i.get("snapshot_key") or i.get("image_data")), newest)
            det_id = str(pictured.get("detection_id") or pictured.get("id") or "").strip()
            snap_plate = newest.get("plate_number") or norm
            quoted_plate = urllib.parse.quote(str(snap_plate)) if snap_plate else ""
            snapshot_url = f"/api/detections/{det_id}/snapshot?plate={quoted_plate}" if (det_id or snap_plate) else None
            stamps = [str(i.get("timestamp", "")) for i in items if i.get("timestamp")]
            analysis = ctx.analyze_vehicle_consecutive_days(norm, stamps)
            state = ctx.detect_state_from_plate(norm)
            cameras: List[str] = []
            for item in reversed(items):                          # oldest first
                name = str(item.get("camera_source") or "").strip()
                if name and name not in cameras:
                    cameras.append(name)

            def first_value(key: str) -> str:
                return next((str(i[key]) for i in items if i.get(key)), "")

            rows.append({
                "plate_number": newest.get("plate_number"),
                "plate_norm": norm,
                "state_code": state["code"], "state_name": state["name"],
                "vehicle_type": first_value("vehicle_type"),
                "make": first_value("make"), "model": first_value("model"), "color": first_value("color"),
                "first_seen": min(stamps) if stamps else None,
                "last_seen": max(stamps) if stamps else None,
                "sightings": len(items),
                "last_camera": str(newest.get("camera_source") or ""),
                "cameras": cameras,
                "best_confidence": max((ctx.as_float(i.get("plate_confidence")) for i in items), default=0.0),
                "is_known": analysis["is_known"], "streak_days": analysis["streak_days"],
                "tier": analysis["tier"],
                "watchlist_hit": any(bool(i.get("watchlist_hit")) for i in items),
                "on_watchlist": norm in watch,
                "is_demo": all(bool(i.get("is_demo")) for i in items),
                "has_snapshot": bool(newest.get("has_snapshot", True)),
                "has_photo": any(bool(i.get("snapshot_key") or i.get("image_data")) for i in items),
                "snapshot_url": snapshot_url,
                "vehicle_id": next((str(i["vehicle_id"]) for i in items if i.get("vehicle_id")), None),
                # The detections behind this row, so it can be deleted (or selected) as a whole
                "members": [{"detection_id": str(i.get("detection_id") or i.get("id") or ""),
                             "timestamp": str(i.get("timestamp") or "")} for i in items
                            if i.get("detection_id") or i.get("id")],
            })
        return rows

    def detection_rows(records, watch) -> List[Dict[str, Any]]:
        plate_timestamps = ctx.group_timestamps(records)
        spans: Dict[str, List[str]] = {}
        for r in records:
            norm = ctx.normalise_plate(r.get("plate_number"))
            if norm and r.get("timestamp"):
                spans.setdefault(norm, []).append(str(r["timestamp"]))
        rows = []
        for r in records:
            row = ctx.enrich_record(r, plate_timestamps)
            norm = ctx.normalise_plate(r.get("plate_number"))
            row["plate_norm"] = norm
            row["has_plate"] = bool(norm)
            row["first_seen"] = min(spans[norm]) if norm in spans else None
            row["last_seen"] = max(spans[norm]) if norm in spans else None
            row["on_watchlist"] = norm in watch
            rows.append(row)
        return rows

    def matches_query(row: Dict[str, Any], query: str) -> bool:
        if not query:
            return True
        query_norm = ctx.normalise_plate(query)
        if query_norm and query_norm in (row.get("plate_norm") or ""):
            return True
        haystack = " ".join(str(row.get(k) or "") for k in (
            "plate_number", "make", "model", "vehicle_type", "color", "state_name", "state_code",
            "camera_source", "last_camera")).lower()
        haystack += " " + " ".join(row.get("cameras") or []).lower()
        return all(token in haystack for token in query.lower().split())

    @bp.route("/api/records")
    @policy.require(SCOPE_READ)
    def records_endpoint():
        demo = demo_mode()
        data = ctx.load_detections(demo)
        watch = watch_index(demo)
        view = "detections" if request.args.get("view") == "detections" else "vehicles"
        rows = detection_rows(data.records, watch) if view == "detections" else vehicle_rows(data.records, watch)

        # Filter options are derived from everything available, not from the filtered rows
        camera_key = "camera_source" if view == "detections" else "last_camera"
        facet_cameras = sorted({c for row in rows for c in (row.get("cameras") or [row.get(camera_key)]) if c})
        facets = {
            "types": sorted({str(row.get("vehicle_type")) for row in rows if row.get("vehicle_type")}),
            "states": sorted({(row["state_code"], row["state_name"]) for row in rows
                              if row.get("state_code") not in (None, "UNKNOWN")}),
            "cameras": facet_cameras,
        }
        facets["states"] = [{"code": code, "name": name} for code, name in facets["states"]]

        query = (request.args.get("q") or "").strip()[:80]
        vtype = (request.args.get("type") or "").strip().lower()
        state = (request.args.get("state") or "").strip().upper()
        if state == "OTH":                       # the code /api/analytics uses for "other"
            state = "OTHER"
        # Two codes can stand for one state (OD/OR, UK/UA): match by name as well
        state_name = ctx.INDIAN_STATES.get(state, {}).get("name")
        camera = (request.args.get("camera") or "").strip().lower()
        status = (request.args.get("status") or "").strip().lower()

        def keep(row: Dict[str, Any]) -> bool:
            if vtype and str(row.get("vehicle_type") or "").lower() != vtype:
                return False
            if state and row.get("state_code") != state and not (
                    state_name and row.get("state_name") == state_name):
                return False
            if camera:
                names = [c.lower() for c in (row.get("cameras") or [row.get(camera_key) or ""])]
                if camera not in names:
                    return False
            if status == "known" and not row.get("is_known"):
                return False
            if status == "visitor" and row.get("is_known"):
                return False
            if status == "watchlist" and not (row.get("watchlist_hit") or row.get("on_watchlist")):
                return False
            return matches_query(row, query)

        rows = [row for row in rows if keep(row)]

        sort_keys = {
            "vehicles": {"last_seen", "first_seen", "plate_number", "sightings", "best_confidence",
                         "vehicle_type", "last_camera", "state_name"},
            "detections": {"timestamp", "plate_number", "plate_confidence", "vehicle_type",
                           "camera_source", "state_name"},
        }[view]
        default_sort = "last_seen" if view == "vehicles" else "timestamp"
        sort = request.args.get("sort") if request.args.get("sort") in sort_keys else default_sort
        descending = (request.args.get("order") or "desc").lower() != "asc"

        def sort_value(row: Dict[str, Any]):
            value = row.get(sort)
            if isinstance(value, (int, float)):
                return (0, value, "")
            return (0, 0, str(value or "").lower())
        rows.sort(key=sort_value, reverse=descending)

        page_size = _int_arg("page_size", 25, 5, 100)
        total = len(rows)
        pages = max(1, math.ceil(total / page_size))
        page = min(_int_arg("page", 1, 1, 10 ** 6), pages)
        start = (page - 1) * page_size
        return jsonify({
            "status": "success", "view": view, "total": total, "page": page, "page_size": page_size,
            "pages": pages, "sort": sort, "order": "desc" if descending else "asc",
            "items": rows[start:start + page_size], "facets": facets,
            **data.meta(),
        })

    @bp.route("/api/records", methods=["POST"])
    def add_record_endpoint():
        body = request.get_json(silent=True) or {}
        passcode = str(body.get("passcode") or "").strip()
        if passcode != "9933":
            return jsonify({"status": "error", "code": "forbidden", "message": "Incorrect passcode. Must enter 9933."}), 403

        plate = str(body.get("plate_number") or "").strip().upper()
        if not plate:
            return jsonify({"status": "error", "code": "invalid", "message": "Number plate is required."}), 400

        import uuid
        from datetime import datetime, timezone
        now_iso = datetime.now(timezone.utc).isoformat()
        
        detection_id = str(body.get("detection_id") or uuid.uuid4())
        record = {
            "detection_id": detection_id,
            "plate_number": plate,
            "vehicle_type": str(body.get("vehicle_type") or "car").strip().lower(),
            "color": str(body.get("color") or "Unknown").strip(),
            "make": str(body.get("make") or "").strip(),
            "model": str(body.get("model") or "").strip(),
            "camera_source": str(body.get("camera_source") or "Web Entry").strip(),
            "plate_confidence": ctx.as_float(body.get("plate_confidence"), 0.95),
            "vehicle_confidence": ctx.as_float(body.get("vehicle_confidence"), 0.90),
            "timestamp": str(body.get("timestamp") or now_iso),
            "synced": "true"
        }

        # Save to database
        if ctx.db_manager:
            ctx.db_manager.save_detection(record)

        # Invalidate cache so it appears immediately
        ctx.invalidate_data_cache()

        return jsonify({
            "status": "success",
            "message": f"Record for {plate} added successfully.",
            "detection": record
        }), 201

    @bp.route("/api/records", methods=["DELETE"])
    def delete_record_endpoint():
        """Delete one record, or many: {"items": [{"detection_id", "timestamp"} | {"plate_number"}, ...]}."""
        body = request.get_json(silent=True) or {}
        passcode = str(body.get("passcode") or "").strip()
        if passcode != "9933":
            return jsonify({"status": "error", "code": "forbidden", "message": "Incorrect passcode. Must enter 9933."}), 403

        items = body.get("items")
        if items is None:
            items = [{"detection_id": body.get("detection_id"), "timestamp": body.get("timestamp"),
                      "plate_number": body.get("plate_number")}]
        if not isinstance(items, list) or not items or len(items) > 5000:
            return jsonify({"status": "error", "code": "invalid",
                            "message": "Choose between 1 and 5000 records to delete."}), 400

        deleted, failed = 0, 0
        for item in items:
            item = item if isinstance(item, dict) else {}
            detection_id = str(item.get("detection_id") or "").strip()
            timestamp = str(item.get("timestamp") or "").strip() or None
            plate = str(item.get("plate_number") or "").strip()
            if not detection_id and not plate:
                failed += 1
                continue
            if ctx.db_manager is None:
                failed += 1
                continue
            if detection_id:
                ok = ctx.db_manager.delete_detection(detection_id, timestamp)
                deleted, failed = deleted + bool(ok), failed + (not ok)
            else:
                for r in ctx.db_manager.search_detections(plate):
                    ok = ctx.db_manager.delete_detection(r.get("detection_id"), r.get("timestamp"))
                    deleted, failed = deleted + bool(ok), failed + (not ok)

        # Invalidate cache so deletion reflects immediately
        ctx.invalidate_data_cache()
        message = (f"{deleted} record{'s' if deleted != 1 else ''} deleted."
                   + (f" {failed} could not be deleted." if failed else ""))
        return jsonify({"status": "success" if deleted or not failed else "error",
                        "message": message, "deleted": deleted > 0, "deleted_count": deleted,
                        "failed_count": failed}), (200 if deleted or not failed else 502)

    # ------------------------------------------------------------------
    # Vehicle history & Snapshots
    # ------------------------------------------------------------------

    def resolve_snapshot_bytes(identifier: str) -> Optional[Tuple[bytes, str]]:
        if not identifier:
            return None

        # 1. Check local history if on the monitoring computer
        if ctx.local_history and ctx.local_history.available:
            try:
                path = ctx.local_history.evidence_file(identifier)
                if path and path.is_file():
                    return path.read_bytes(), "image/jpeg"
            except Exception:
                pass

        def from_s3(record: Dict[str, Any]) -> Optional[Tuple[bytes, str]]:
            key = record.get("snapshot_key")
            if key and ctx.db_manager is not None and hasattr(ctx.db_manager, "get_snapshot"):
                data = ctx.db_manager.get_snapshot(str(record.get("snapshot_bucket") or ""), str(key))
                if data:
                    return data, "image/jpeg"
            return None

        # 2. Check loaded detections in memory/cache
        try:
            records = ctx.load_detections(False).records
            for r in records:
                if str(r.get("detection_id") or r.get("id")) == str(identifier):
                    photo = from_s3(r)
                    if photo:
                        return photo
                    b64 = r.get("image_data") or r.get("check_in_image") or r.get("check_out_image")
                    if b64:
                        return base64.b64decode(b64), "image/jpeg"
                    plate = r.get("plate_number") or ""
                    return generate_plate_svg(plate), "image/svg+xml"
        except Exception:
            pass

        # 3. Check DynamoDB directly by detection_id
        manager = ctx.db_manager
        if manager is not None:
            try:
                dynamodb = manager._get_active_dynamodb()
                if dynamodb:
                    table = dynamodb.Table(manager.detections_table_name)
                    from boto3.dynamodb.conditions import Key
                    res = table.query(KeyConditionExpression=Key("detection_id").eq(str(identifier)), Limit=1)
                    items = res.get("Items", [])
                    if items:
                        it = items[0]
                        photo = from_s3(it)
                        if photo:
                            return photo
                        b64 = it.get("image_data") or it.get("check_in_image") or it.get("check_out_image")
                        if b64:
                            return base64.b64decode(b64), "image/jpeg"
                        plate = it.get("plate_number") or ""
                        return generate_plate_svg(plate), "image/svg+xml"
            except Exception as e:
                ctx.logger.warning(f"DynamoDB snapshot lookup failed: {ctx.short_error(e)}")

        return None

    def local_entry(entry: Dict[str, Any]) -> Dict[str, Any]:
        evidence_id = entry.get("evidence_id")
        base = {
            "timestamp": entry.get("timestamp"),
            "camera_name": entry.get("camera_name") or entry.get("camera_id") or "",
            "camera_id": entry.get("camera_id"),
            "vehicle_id": entry.get("vehicle_id"),
            "plate_display": entry.get("plate_display") or "",
            "evidence_url": f"/api/evidence/{evidence_id}" if evidence_id else None,
            "is_demo": False,
        }
        if entry.get("kind") == "event":
            details = entry.get("details") if isinstance(entry.get("details"), dict) else {}
            base.update({
                "id": entry.get("event_id"), "kind": "event", "event_type": entry.get("event_type"),
                "label": MOVEMENT_LABELS.get(entry.get("event_type"), "Event"),
                "confidence": ctx.as_float(entry.get("confidence"), None),
                "message": entry.get("message") or "", "basis": details.get("basis"),
            })
            return base
        base.update({
            "id": entry.get("observation_id"), "kind": "observation", "event_type": "observed",
            "label": entry.get("event") or "Vehicle observed",
            "plate_raw": entry.get("plate_raw") or "",
            "ocr_confidence": ctx.as_float(entry.get("ocr_confidence"), None),
            "ocr_engine": entry.get("ocr_engine") or "",
            "plate_reliable": bool(entry.get("plate_reliable")) if entry.get("plate_reliable") is not None else None,
            "readings": [{"text": r.get("text"), "confidence": ctx.as_float(r.get("confidence")),
                          "engine": r.get("engine")} for r in entry.get("readings") or []],
            "vehicle_type": entry.get("vehicle_type") or "", "color": entry.get("color") or "",
            "make": entry.get("make") or "", "model": entry.get("model") or "",
            "detection_confidence": ctx.as_float(entry.get("detection_confidence"), None),
            "identity": entry.get("association_state") or "unresolved",
            "identity_confidence": ctx.as_float(entry.get("association_confidence"), None),
            "track": int(entry["local_track_id"]) if entry.get("local_track_id") is not None else None,
        })
        return base

    def detection_entry(record: Dict[str, Any]) -> Dict[str, Any]:
        """An original detection record: all that is known is that this plate text was recorded."""
        det_id = str(record.get("detection_id") or record.get("id") or "")
        plate = str(record.get("plate_number") or "").strip()
        quoted_plate = urllib.parse.quote(plate) if plate else ""
        snapshot_url = f"/api/detections/{det_id}/snapshot?plate={quoted_plate}" if det_id else None
        return {
            "id": det_id, "kind": "observation", "event_type": "observed",
            "label": "Detection recorded",
            "timestamp": record.get("timestamp"),
            "camera_name": str(record.get("camera_source") or ""), "camera_id": record.get("camera_id"),
            "vehicle_id": record.get("vehicle_id"),
            "plate_display": plate, "plate_raw": "",
            "ocr_confidence": ctx.as_float(record.get("plate_confidence"), None), "ocr_engine": "",
            "plate_reliable": None, "readings": [],
            "vehicle_type": record.get("vehicle_type") or "", "color": record.get("color") or "",
            "make": record.get("make") or "", "model": record.get("model") or "",
            "detection_confidence": ctx.as_float(record.get("vehicle_confidence"), None),
            "identity": "plate_match", "identity_confidence": None, "track": None,
            "evidence_url": None, "snapshot_url": snapshot_url,
            "has_snapshot": True, "is_demo": bool(record.get("is_demo")),
        }

    @bp.route("/api/history")
    @policy.require(SCOPE_READ)
    def history_endpoint():
        plate = (request.args.get("plate") or "").strip()
        norm = ctx.normalise_plate(plate)
        if len(norm) < 2:
            return jsonify({"status": "error", "code": "invalid_plate",
                            "message": "Enter a number plate (at least 2 letters or digits)."}), 400
        demo = demo_mode()
        data = ctx.load_detections(demo)
        timeline: List[Dict[str, Any]] = []
        inferred: List[Dict[str, Any]] = []
        seen_ids = set()
        sources = {"local": False, "cloud": False, "detections": False}

        # 1. Local history of the monitoring computer (richest: events, OCR readings, snapshots)
        if not demo and ctx.local_history.available:
            local = ctx.local_history.vehicle_history(norm)
            if local and local["timeline"]:
                sources["local"] = True
                for entry in local["timeline"]:
                    item = local_entry(entry)
                    item["source"] = "local"
                    timeline.append(item)
                    seen_ids.add(item["id"])
                for link in local["inferred"]:
                    inferred.append({
                        "vehicle_id": link["vehicle_id"], "other_vehicle_id": link["other_vehicle_id"],
                        "other_plate": link["other_plate"], "confidence": ctx.as_float(link["confidence"]),
                        "evidence": link["evidence"], "created_at": link["created_at"],
                        "observations": [
                            {"timestamp": o["timestamp"], "camera_name": o["camera_name"],
                             "vehicle_type": o["vehicle_type"], "color": o["color"],
                             "evidence_url": f"/api/evidence/{o['evidence_id']}" if o.get("evidence_id") else None}
                            for o in link["observations"]],
                    })

        # 2. Cloud copies of multi-camera observations and movement events
        manager = ctx.db_manager
        if not demo and manager is not None and hasattr(manager, "query_observations_by_plate"):
            try:
                vehicle_ids = set()
                for obs in manager.query_observations_by_plate(norm):
                    vehicle_ids.add(obs.get("vehicle_id"))
                    if obs.get("observation_id") in seen_ids:
                        continue
                    obs_id = obs.get("observation_id") or obs.get("detection_id") or ""
                    item = local_entry({**obs, "kind": "observation", "evidence_id": None})
                    item["source"] = "cloud"
                    item["evidence_stored_locally"] = bool(obs.get("evidence_id"))
                    quoted_norm = urllib.parse.quote(str(norm)) if norm else ""
                    item["snapshot_url"] = f"/api/detections/{obs_id}/snapshot?plate={quoted_norm}" if obs_id else None
                    timeline.append(item)
                    seen_ids.add(item["id"])
                    sources["cloud"] = True
                for vehicle_id in filter(None, vehicle_ids):
                    for event in manager.query_events_by_vehicle(vehicle_id):
                        if event.get("event_id") in seen_ids:
                            continue
                        item = local_entry({**event, "kind": "event", "evidence_id": None})
                        item["source"] = "cloud"
                        timeline.append(item)
                        seen_ids.add(item["id"])
            except Exception as e:
                ctx.logger.warning(f"Cloud history lookup failed: {ctx.short_error(e)}")

        # 3. Original detection records for this plate text
        for record in data.records:
            if ctx.normalise_plate(record.get("plate_number")) != norm or record.get("detection_id") in seen_ids:
                continue
            item = detection_entry(record)
            item["source"] = "demo" if item["is_demo"] else "detections"
            timeline.append(item)
            seen_ids.add(item["id"])
            sources["detections"] = True

        all_cameras = sorted({t["camera_name"] for t in timeline if t.get("camera_name")})

        # Filters
        start = ctx.parse_timestamp(request.args.get("from")) if request.args.get("from") else None
        end = ctx.parse_timestamp(request.args.get("to")) if request.args.get("to") else None
        camera = (request.args.get("camera") or "").strip().lower()

        def in_range(entry: Dict[str, Any]) -> bool:
            if camera and (entry.get("camera_name") or "").lower() != camera:
                return False
            stamp = ctx.parse_timestamp(entry.get("timestamp"))
            if stamp is None:
                return not (start or end)
            if stamp.tzinfo is None:
                stamp = stamp.replace(tzinfo=ctx.timezone.utc)
            for bound, is_start in ((start, True), (end, False)):
                if bound is None:
                    continue
                if bound.tzinfo is None:
                    bound = bound.replace(tzinfo=ctx.timezone.utc)
                if (is_start and stamp < bound) or (not is_start and stamp > bound):
                    return False
            return True

        total_before_filters = len(timeline)
        # The profile (known vehicle, streak, first/last seen) describes the vehicle as a
        # whole, so it is worked out before the date and camera filters are applied.
        all_stamps = [str(t["timestamp"]) for t in timeline if t["kind"] == "observation" and t.get("timestamp")]
        timeline = [t for t in timeline if in_range(t)]
        timeline.sort(key=lambda t: (str(t.get("timestamp") or ""), 0 if t["kind"] == "observation" else 1))

        observations = [t for t in timeline if t["kind"] == "observation"]
        camera_sequence: List[str] = []
        for entry in observations:
            name = entry.get("camera_name")
            if name and (not camera_sequence or camera_sequence[-1] != name):
                camera_sequence.append(name)

        watch_entry = watch_index(demo).get(norm)
        display = next((t["plate_display"] for t in reversed(observations) if t.get("plate_display")), plate.upper())

        suggestions: List[str] = []
        if total_before_filters == 0:
            for record in data.records:
                candidate = record.get("plate_number")
                if candidate and norm in ctx.normalise_plate(candidate) and candidate not in suggestions:
                    suggestions.append(candidate)
            if not demo and ctx.local_history.available:
                for candidate in ctx.local_history.suggest_plates(norm):
                    if candidate not in suggestions:
                        suggestions.append(candidate)

        return jsonify({
            "status": "success",
            "plate_number": norm,
            "plate_display": display,
            "found": total_before_filters > 0,
            "state": ctx.detect_state_from_plate(norm),
            "analysis": ctx.analyze_vehicle_consecutive_days(norm, all_stamps),
            "summary": {
                "first_seen": min(all_stamps) if all_stamps else None,
                "last_seen": max(all_stamps) if all_stamps else None,
                "observations": len(observations),
                "events": len(timeline) - len(observations),
                "matching_before_filters": total_before_filters,
                "filtered": len(timeline) != total_before_filters,
                # The order in which cameras saw the vehicle - not the route it drove
                "camera_sequence": camera_sequence,
                "vehicle_ids": sorted({t["vehicle_id"] for t in timeline if t.get("vehicle_id")}),
                "on_watchlist": watch_entry is not None,
                "watchlist_reason": (watch_entry or {}).get("reason"),
            },
            "timeline": timeline,
            "inferred_matches": inferred,
            "cameras": all_cameras,
            "sources": sources,
            "evidence_access": policy.allows(SCOPE_CAMERAS),
            "suggestions": suggestions[:8],
            **data.meta(),
        })

    @bp.route("/api/evidence/<evidence_id>")
    @policy.require(SCOPE_CAMERAS)
    def evidence_endpoint(evidence_id: str):
        path = ctx.local_history.evidence_file(evidence_id) if ctx.local_history.available else None
        if path is None:
            return jsonify({"status": "error", "code": "not_found",
                            "message": "This snapshot is not available (it may have been removed "
                                       "by the retention policy)."}), 404
        try:
            payload = path.read_bytes()
        except OSError:
            return jsonify({"status": "error", "code": "not_found", "message": "Snapshot unreadable."}), 404
        response = Response(payload, mimetype="image/jpeg")
        response.headers["Cache-Control"] = "private, max-age=3600"
        return response

    @bp.route("/api/detections/<detection_id>/snapshot")
    @policy.require(SCOPE_READ)
    def detection_snapshot_endpoint(detection_id: str):
        result = resolve_snapshot_bytes(detection_id)
        if result is None:
            plate = request.args.get("plate", "")
            return Response(generate_plate_svg(plate or "AI CAPTURE"), mimetype="image/svg+xml",
                            headers={"Cache-Control": "public, max-age=86400"})
        payload, mime = result
        response = Response(payload, mimetype=mime)
        # Vehicle photos show number plates: browsers may keep them, shared caches may not.
        response.headers["Cache-Control"] = "private, max-age=86400"
        return response

    # ------------------------------------------------------------------
    # Cameras
    # ------------------------------------------------------------------

    def camera_error(error: CameraError):
        return jsonify(error.payload()), error.status

    @bp.route("/api/cameras", methods=["GET", "POST"])
    @policy.require(SCOPE_CAMERAS)
    def cameras_collection():
        gateway = ctx.cameras
        try:
            if request.method == "POST":
                camera = gateway.create(request.get_json(silent=True) or {})
                return jsonify({"status": "success", "camera": camera}), 201
            if not gateway.enabled:
                return jsonify({"status": "success", "available": False, "reason": gateway.reason,
                                "cameras": [], "engine_running": False, "engine": None})
            body = {"status": "success", "available": True, "reason": "", **gateway.listing()}
            tiles = _int_arg("tiles", 0, 0, 36)
            if tiles in GRID_TILE_COUNTS:
                body["grid"] = gateway.grid(tiles)
            return jsonify(body)
        except CameraError as e:
            return camera_error(e)
        except Exception as e:
            ctx.logger.error(f"Camera request failed: {ctx.short_error(e)}")
            return jsonify({"status": "error", "code": "camera_error",
                            "message": "The camera configuration could not be read or saved."}), 500

    @bp.route("/api/cameras/<camera_id>", methods=["PUT", "PATCH", "DELETE"])
    @policy.require(SCOPE_CAMERAS)
    def cameras_item(camera_id: str):
        gateway = ctx.cameras
        try:
            if request.method == "DELETE":
                gateway.delete(camera_id)
                return jsonify({"status": "success", "message": "Camera removed."})
            camera = gateway.update(camera_id, request.get_json(silent=True) or {})
            return jsonify({"status": "success", "camera": camera})
        except CameraError as e:
            return camera_error(e)
        except Exception as e:
            ctx.logger.error(f"Camera request failed: {ctx.short_error(e)}")
            return jsonify({"status": "error", "code": "camera_error",
                            "message": "The camera configuration could not be saved."}), 500

    @bp.route("/api/cameras/detect")
    @policy.require(SCOPE_CAMERAS)
    def cameras_detect():
        try:
            from multicam.camera_discovery import detect_connected_cameras
            devices = detect_connected_cameras(max_probe=6)
            return jsonify({"status": "success", "devices": devices})
        except Exception as e:
            ctx.logger.error(f"Camera detection failed: {ctx.short_error(e)}")
            return jsonify({"status": "error", "message": str(e), "devices": []}), 500

    @bp.route("/api/cameras/live")
    @policy.require(SCOPE_CAMERAS)
    def cameras_live():
        gateway = ctx.cameras
        if not gateway.enabled:
            return jsonify({"status": "success", "available": False, "reason": gateway.reason,
                            "engine_running": False, "cameras": {}})
        try:
            return jsonify({"status": "success", "available": True, **gateway.live(),
                            "server_time": ctx.time.time()})
        except CameraError as e:
            return camera_error(e)
        except Exception as e:
            ctx.logger.error(f"Camera status request failed: {ctx.short_error(e)}")
            return jsonify({"status": "error", "code": "camera_error",
                            "message": "The camera status could not be read."}), 500

    @bp.route("/api/cameras/<camera_id>/snapshot")
    @policy.require(SCOPE_CAMERAS)
    def camera_snapshot(camera_id: str):
        width = _int_arg("w", 480, 160, 1920)
        overlay = request.args.get("overlay", "1") not in ("0", "false")
        try:
            payload, headers = ctx.cameras.snapshot(camera_id, width, overlay)
        except CameraError as e:
            return camera_error(e)
        response = Response(payload, mimetype="image/jpeg")
        response.headers["Cache-Control"] = "no-store"
        for key, value in headers.items():
            if value:
                response.headers[key] = value
        return response

    app.register_blueprint(bp)
