"""
Sentrix PWA Web Application & Analytics Backend Server

Features:
- Live incoming vehicle stream directly from AWS DynamoDB / local database
- 3-Consecutive-Day Known Car Recognition Algorithm
- License Plate State Detection Engine (30+ Indian & Regional state codes)
- Hourly Peak Traffic Density Analytics & Heatmap Aggregator
- Watchlist Management & Real-time Alerting
- PWA Manifest & Service Worker routing

Dashboard additions (see web/dashboard_api.py for the newer endpoints):
- Overview, searchable vehicle records and vehicle history
- Camera configuration and live previews through the desktop app's camera registry
- Optional access token; explicit, labelled demonstration data

Every route and response field that existed before is still served unchanged;
newer information is only ever added as extra fields or behind new parameters.
"""

import os
import sys
import json
import urllib.parse
import hashlib
import logging
import re
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, List, Any, Optional
from collections import defaultdict

from flask import Flask, jsonify, request, render_template, send_from_directory, Response

# Add project root to sys.path
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from desktop.settings import load_settings, get_settings_path
from database.dynamodb_manager import DynamoDBManager
from web.security import AccessPolicy, SCOPE_READ, SCOPE_WRITE
from web.camera_gateway import CameraGateway
from web.local_history import LocalHistory
from multicam.site_map import SiteMapStore
from web import dashboard_api, map_api

logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(name)s - %(levelname)s - %(message)s")
logger = logging.getLogger("sentrix.web")

WEB_DIR = Path(__file__).resolve().parent

app = Flask(
    __name__,
    template_folder="templates",
    static_folder="static"
)

settings = load_settings()
db_manager = DynamoDBManager(
    region=settings.get("aws_region", "us-east-1"),
    aws_access_key_id=settings.get("aws_access_key_id", ""),
    aws_secret_access_key=settings.get("aws_secret_access_key", ""),
    aws_session_token=settings.get("aws_session_token", ""),
    database_mode=settings.get("database_mode", "cloud"),
    detections_table=settings.get("aws_dynamodb_detections_table", "Sentrix-detections"),
    watchlist_table=settings.get("aws_dynamodb_watchlist_table", "Sentrix-watchlist"),
    alerts_table=settings.get("aws_dynamodb_alerts_table", "Sentrix-alerts"),
    vehicles_table=settings.get("aws_dynamodb_vehicles_table", "sentrix-vehicles"),
    observations_table=settings.get("aws_dynamodb_observations_table", "Sentrix-observations"),
    events_table=settings.get("aws_dynamodb_events_table", "Sentrix-events"),
    s3_bucket=settings.get("aws_s3_bucket", "")
)

# Folder the desktop app keeps its data in (~/.Sentrix); shared when both run on one computer
DATA_DIR = get_settings_path().parent

# Access control (open as before unless a token is configured; see web/security.py)
policy = AccessPolicy(os.environ.get("SENTRIX_WEB_TOKEN") or str(settings.get("web_access_token", "") or ""))
app.secret_key = policy.session_secret()
app.config.update(
    SESSION_COOKIE_NAME="sentrix_session",
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Strict",
    SESSION_COOKIE_SECURE=os.environ.get("SENTRIX_WEB_SECURE_COOKIE", "").lower() in ("1", "true", "yes"),
    PERMANENT_SESSION_LIFETIME=timedelta(hours=12),
    MAX_CONTENT_LENGTH=256 * 1024,
)

# Cameras and local history of the monitoring computer (both report "unavailable" in the cloud)
cameras = CameraGateway(DATA_DIR)
local_history = LocalHistory(DATA_DIR)
# Site map with camera points, paths and the speed limit (see multicam/site_map.py)
site_map = SiteMapStore(DATA_DIR)

# =====================================================================
# State Detection Reference Data (Indian & Standard RTO Codes)
# =====================================================================

INDIAN_STATES: Dict[str, Dict[str, str]] = {
    "MH": {"name": "Maharashtra", "zone": "West", "color": "#00f2fe"},
    "DL": {"name": "Delhi NCR", "zone": "North", "color": "#ff007f"},
    "KA": {"name": "Karnataka", "zone": "South", "color": "#10b981"},
    "TS": {"name": "Telangana", "zone": "South", "color": "#f59e0b"},
    "TG": {"name": "Telangana", "zone": "South", "color": "#f59e0b"},     # Telangana's code since 2024
    "AP": {"name": "Andhra Pradesh", "zone": "South", "color": "#6366f1"},
    "TN": {"name": "Tamil Nadu", "zone": "South", "color": "#ec4899"},
    "HR": {"name": "Haryana", "zone": "North", "color": "#3b82f6"},
    "UP": {"name": "Uttar Pradesh", "zone": "North", "color": "#8b5cf6"},
    "GJ": {"name": "Gujarat", "zone": "West", "color": "#14b8a6"},
    "RJ": {"name": "Rajasthan", "zone": "North", "color": "#f97316"},
    "KL": {"name": "Kerala", "zone": "South", "color": "#06b6d4"},
    "WB": {"name": "West Bengal", "zone": "East", "color": "#eab308"},
    "MP": {"name": "Madhya Pradesh", "zone": "Central", "color": "#84cc16"},
    "PB": {"name": "Punjab", "zone": "North", "color": "#a855f7"},
    "CH": {"name": "Chandigarh", "zone": "North", "color": "#64748b"},
    "OD": {"name": "Odisha", "zone": "East", "color": "#0284c7"},
    "OR": {"name": "Odisha", "zone": "East", "color": "#0284c7"},
    "BR": {"name": "Bihar", "zone": "East", "color": "#d97706"},
    "UK": {"name": "Uttarakhand", "zone": "North", "color": "#059669"},
    "UA": {"name": "Uttarakhand", "zone": "North", "color": "#059669"},
    "HP": {"name": "Himachal Pradesh", "zone": "North", "color": "#0284c7"},
    "GA": {"name": "Goa", "zone": "West", "color": "#e11d48"},
    "JH": {"name": "Jharkhand", "zone": "East", "color": "#9333ea"},
    "AS": {"name": "Assam", "zone": "North-East", "color": "#16a34a"},
    "CG": {"name": "Chhattisgarh", "zone": "Central", "color": "#65a30d"},
    "JK": {"name": "Jammu & Kashmir", "zone": "North", "color": "#7c3aed"},
    "LA": {"name": "Ladakh", "zone": "North", "color": "#7c3aed"},
    "AR": {"name": "Arunachal Pradesh", "zone": "North-East", "color": "#16a34a"},
    "ML": {"name": "Meghalaya", "zone": "North-East", "color": "#16a34a"},
    "MN": {"name": "Manipur", "zone": "North-East", "color": "#16a34a"},
    "MZ": {"name": "Mizoram", "zone": "North-East", "color": "#16a34a"},
    "NL": {"name": "Nagaland", "zone": "North-East", "color": "#16a34a"},
    "SK": {"name": "Sikkim", "zone": "North-East", "color": "#16a34a"},
    "TR": {"name": "Tripura", "zone": "North-East", "color": "#16a34a"},
    "PY": {"name": "Puducherry", "zone": "South", "color": "#ec4899"},
    "AN": {"name": "Andaman & Nicobar", "zone": "South", "color": "#0891b2"},
    "LD": {"name": "Lakshadweep", "zone": "South", "color": "#0891b2"},
    "DD": {"name": "Dadra & Nagar Haveli and Daman & Diu", "zone": "West", "color": "#14b8a6"},
    "DN": {"name": "Dadra & Nagar Haveli and Daman & Diu", "zone": "West", "color": "#14b8a6"},
    "BH": {"name": "Bharat Series (All-India)", "zone": "National", "color": "#f43f5e"},
}


def detect_state_from_plate(plate_number: Optional[str]) -> Dict[str, str]:
    """Extract State / Regional info from license plate prefix."""
    if not plate_number:
        return {"code": "UNKNOWN", "name": "Unregistered / Unknown", "zone": "Other", "color": "#94a3b8"}

    clean_plate = re.sub(r'[^A-Z0-9]', '', str(plate_number).upper())

    # Check 2-letter prefix
    prefix = clean_plate[:2]
    if prefix in INDIAN_STATES:
        info = INDIAN_STATES[prefix]
        return {
            "code": prefix,
            "name": info["name"],
            "zone": info["zone"],
            "color": info["color"]
        }

    # Check Bharat Series format e.g. 21BH...
    if len(clean_plate) >= 4 and clean_plate[2:4] == "BH":
        return {
            "code": "BH",
            "name": "Bharat Series (All-India)",
            "zone": "National",
            "color": "#f43f5e"
        }

    return {"code": "OTHER", "name": "Other State / Private", "zone": "General", "color": "#64748b"}


_NO_PLATE = {"NOPLATE", "NONE", "NA", "UNKNOWN"}


def normalise_plate(plate: Any) -> str:
    """Letters and digits only, upper case: 'ka 02-mn 1826' and 'KA02MN1826' are the same plate.

    Placeholders such as 'No plate' are not a plate: they must not group every
    unread vehicle into one pretend vehicle.
    """
    norm = re.sub(r'[^A-Z0-9]', '', str(plate or "").upper())
    return "" if norm in _NO_PLATE else norm


# =====================================================================
# 3-Day Consecutive Known Car Recognition Algorithm
# =====================================================================

def analyze_vehicle_consecutive_days(plate: str, timestamps: List[str]) -> Dict[str, Any]:
    """
    Determines if a vehicle has entered for 3 consecutive days.
    Returns streak information, known status, and loyalty classification.
    """
    if not timestamps:
        return {
            "is_known": False,
            "streak_days": 0,
            "total_distinct_days": 0,
            "total_visits": 0,
            "tier": "Visitor",
            "dates": []
        }

    # Extract distinct calendar dates (YYYY-MM-DD)
    date_set = set()
    for ts in timestamps:
        try:
            # Handle ISO string or common timestamp formats
            cleaned_ts = ts.replace("Z", "+00:00")
            dt = datetime.fromisoformat(cleaned_ts)
            date_set.add(dt.date())
        except Exception:
            try:
                date_set.add(datetime.strptime(ts[:10], "%Y-%m-%d").date())
            except Exception:
                pass

    if not date_set:
        return {
            "is_known": False,
            "streak_days": 1,
            "total_distinct_days": 1,
            "total_visits": len(timestamps),
            "tier": "Visitor",
            "dates": []
        }

    sorted_dates = sorted(list(date_set))

    # Check maximum consecutive days streak
    max_streak = 1
    current_streak = 1
    has_3_consecutive = False

    for i in range(1, len(sorted_dates)):
        diff = (sorted_dates[i] - sorted_dates[i-1]).days
        if diff == 1:
            current_streak += 1
            if current_streak >= 3:
                has_3_consecutive = True
            if current_streak > max_streak:
                max_streak = current_streak
        elif diff > 1:
            current_streak = 1

    # Active streak (up to the most recent date)
    active_streak = 1
    for i in range(len(sorted_dates)-1, 0, -1):
        if (sorted_dates[i] - sorted_dates[i-1]).days == 1:
            active_streak += 1
        else:
            break

    # Determine loyalty tier
    if has_3_consecutive or max_streak >= 3 or len(sorted_dates) >= 4:
        tier = "Known Resident (3+ Days)"
        is_known = True
    elif len(sorted_dates) == 2:
        tier = "Frequent Visitor (2 Days)"
        is_known = False
    else:
        tier = "New Visitor"
        is_known = False

    return {
        "is_known": is_known,
        "streak_days": max_streak,
        "active_streak": active_streak,
        "total_distinct_days": len(sorted_dates),
        "total_visits": len(timestamps),
        "tier": tier,
        "dates": [d.strftime("%Y-%m-%d") for d in sorted_dates]
    }


# =====================================================================
# Rich Seed Generator (Provides instant realistic data if DynamoDB has few entries)
# =====================================================================

def generate_realistic_seed_data() -> List[Dict[str, Any]]:
    """Generates rich, multi-day historical data if DynamoDB has few records."""
    sample_vehicles = [
        {"plate": "MH12DE1433", "type": "Car", "make": "Honda", "model": "City", "color": "Pearl White", "state": "MH", "days_back": [0, 1, 2, 3]},
        {"plate": "DL3CAB8821", "type": "SUV", "make": "Hyundai", "model": "Creta", "color": "Phantom Black", "state": "DL", "days_back": [0, 1, 2]},
        {"plate": "KA05MB9102", "type": "Car", "make": "Toyota", "model": "Innova", "color": "Silver Metallic", "state": "KA", "days_back": [0, 1, 2, 4]},
        {"plate": "TS09FA4040", "type": "SUV", "make": "Tata", "model": "Harrier", "color": "Calypso Red", "state": "TS", "days_back": [0, 1, 2]},
        {"plate": "HR26DQ5511", "type": "Car", "make": "Maruti", "model": "Baleno", "color": "Nexa Blue", "state": "HR", "days_back": [0, 2]},
        {"plate": "TN07CE9988", "type": "SUV", "make": "Mahindra", "model": "XUV700", "color": "Midnight Black", "state": "TN", "days_back": [0, 1, 2]},
        {"plate": "GJ01KM3210", "type": "Car", "make": "Kia", "model": "Seltos", "color": "Gravity Grey", "state": "GJ", "days_back": [0]},
        {"plate": "RJ14CA7744", "type": "Two-Wheeler", "make": "Royal Enfield", "model": "Classic 350", "color": "Stealth Black", "state": "RJ", "days_back": [0, 1, 2]},
        {"plate": "UP16BT6060", "type": "SUV", "make": "MG", "model": "Hector", "color": "Starry Sky Blue", "state": "UP", "days_back": [0, 1]},
        {"plate": "KL07BH1234", "type": "Car", "make": "Volkswagen", "model": "Virtus", "color": "Wild Cherry Red", "state": "KL", "days_back": [0, 1, 2]},
        {"plate": "WB02AE9090", "type": "Van / Commercial", "make": "Force", "model": "Traveller", "color": "White", "state": "WB", "days_back": [0]},
        {"plate": "BH22A5544B", "type": "SUV", "make": "Skoda", "model": "Kushaq", "color": "Candy White", "state": "BH", "days_back": [0, 1, 2, 3]},
    ]

    records = []
    now = datetime.now(timezone.utc)

    # Spread timestamps across morning rush (8-10 AM), afternoon, and evening peak (5-8 PM)
    peak_hours = [8, 9, 10, 12, 14, 17, 18, 19, 20]

    for v in sample_vehicles:
        for day_offset in v["days_back"]:
            for h in [8, 18] if day_offset < 2 else [9]:
                ts = (now - timedelta(days=day_offset)).replace(hour=h, minute=int((hash(v["plate"]) + h*7) % 55), second=12)
                records.append({
                    "detection_id": f"seed-{v['plate']}-{day_offset}-{h}",
                    "timestamp": ts.isoformat(),
                    "plate_number": v["plate"],
                    "plate_confidence": 0.94,
                    "vehicle_type": v["type"],
                    "vehicle_confidence": 0.96,
                    "make": v["make"],
                    "model": v["model"],
                    "color": v["color"],
                    "camera_source": "Main Gate Cam 01",
                    "synced": "true",
                    "watchlist_hit": (v["plate"] == "HR26DQ5511"),
                    # Marked so that no client can mistake these for real observations
                    "is_demo": True
                })

    records.sort(key=lambda r: r["timestamp"], reverse=True)
    return records


DEMO_WATCHLIST: List[Dict[str, Any]] = [
    {"entry_id": "w1", "plate_number": "HR26DQ5511", "reason": "Security Flagged / Parking Restriction", "created_at": "2026-08-25T10:00:00Z", "is_demo": True},
    {"entry_id": "w2", "plate_number": "DL3CAB8821", "reason": "VIP / Priority Access", "created_at": "2026-08-26T12:30:00Z", "is_demo": True},
]


# =====================================================================
# Core Data Fetcher & Aggregator
# =====================================================================

# Records read from the database per load: all of them unless SENTRIX_WEB_RECORD_LIMIT caps it.
# (Earlier versions stopped at 300, which also hid newer records because a Scan has no order.)
DETECTION_LIMIT: Optional[int] = int(os.environ.get("SENTRIX_WEB_RECORD_LIMIT", "0") or 0) or None
_LOCAL_LIMIT = 100000
_CACHE_OK_SECONDS = 20.0        # every page reads all records: share one read for a while (writes clear it)
_CACHE_FAIL_SECONDS = 15.0      # an unreachable database is not retried on every request
_cache_lock = threading.Lock()
_real_cache: Dict[str, Any] = {"expires": 0.0, "value": None, "owner": None}


class DetectionData:
    """Detection records plus where they came from."""

    def __init__(self, records: List[Dict[str, Any]], state: str, source: str, message: str = "",
                 demo: bool = False):
        self.records = records
        self.state = state          # connected | local | unavailable | demo
        self.source = source        # dynamodb | local | demo | none
        self.message = message
        self.demo = demo

    def meta(self) -> Dict[str, Any]:
        """Extra response fields describing the data (added next to the original fields)."""
        return {
            "demo": self.demo,
            "demo_records": sum(1 for r in self.records if r.get("is_demo")),
            "database": {"state": self.state, "source": self.source, "message": self.message,
                         "record_limit": DETECTION_LIMIT, "records_loaded": len(self.records)},
        }


def short_error(error: Exception) -> str:
    """A database error as one short line that is safe to show (no credentials are ever in these)."""
    text = str(error).strip().splitlines()[0] if str(error).strip() else error.__class__.__name__
    return text[:200]


def demo_requested() -> Optional[bool]:
    """
    The `demo` query parameter.

    demo=1  -> demonstration records only (clearly flagged, never mixed with real data)
    demo=0  -> real records only, even if there are none
    absent  -> behaviour of earlier versions: real records, topped up with (flagged)
               demonstration records while fewer than 10 real ones exist
    """
    value = request.args.get("demo")
    if value is None:
        return None
    return value.strip().lower() in ("1", "true", "yes", "on")


def _load_real_detections() -> DetectionData:
    """Real records: DynamoDB first; the monitoring computer's local history if that is unreachable."""
    now = time.time()
    with _cache_lock:
        if _real_cache["value"] is not None and now < _real_cache["expires"] and _real_cache["owner"] is db_manager:
            cached = _real_cache["value"]
            return DetectionData(list(cached.records), cached.state, cached.source, cached.message)

    message = ""
    result = None
    prefer_local = os.environ.get("SENTRIX_WEB_DATA_SOURCE", "auto").strip().lower() == "local"
    if not prefer_local:
        try:
            if db_manager is None:
                raise RuntimeError("No database is configured")
            if hasattr(db_manager, "get_recent_detections_strict"):
                items = db_manager.get_recent_detections_strict(limit=DETECTION_LIMIT)
            else:
                items = db_manager.get_recent_detections(limit=DETECTION_LIMIT)
            result = DetectionData(list(items), "connected", "dynamodb")
        except Exception as e:
            message = short_error(e)
            logger.warning(f"Failed to query DynamoDB: {message}")

    if result is None:
        local_records = local_history.detection_records(DETECTION_LIMIT or _LOCAL_LIMIT) if local_history.available else None
        if local_records is not None:
            note = "Showing the local history of this computer."
            result = DetectionData(local_records, "local", "local",
                                   f"Cloud database unavailable ({message}). {note}" if message else note)
        else:
            result = DetectionData([], "unavailable", "none", message or "The database could not be reached.")

    ttl = _CACHE_OK_SECONDS if result.state != "unavailable" else _CACHE_FAIL_SECONDS
    with _cache_lock:
        _real_cache.update(expires=now + ttl, value=result, owner=db_manager)
    return DetectionData(list(result.records), result.state, result.source, result.message)


def invalidate_data_cache() -> None:
    with _cache_lock:
        _real_cache.update(expires=0.0, value=None, owner=None)


def load_detections(demo: Optional[bool] = None) -> DetectionData:
    """Detection records, newest first, for the requested mode (see demo_requested)."""
    if demo is True:
        return DetectionData(generate_realistic_seed_data(), "demo", "demo",
                             "Demonstration data - not real observations.", demo=True)

    data = _load_real_detections()
    db_items = data.records

    # Behaviour of earlier versions, kept for callers that send no `demo` parameter:
    # if few records exist, supplement with the sample dataset (now flagged as is_demo).
    if demo is None and len(db_items) < 10:
        seed_data = generate_realistic_seed_data()
        existing_plates = {d.get("plate_number") for d in db_items if d.get("plate_number")}
        for s in seed_data:
            if s["plate_number"] not in existing_plates:
                db_items.append(s)

    # Sort newest first
    db_items.sort(key=lambda x: str(x.get("timestamp", "")), reverse=True)
    return data


def get_all_detection_records() -> List[Dict[str, Any]]:
    """Fetch detections from DynamoDB and combine with seed fallback if sparse."""
    return load_detections(None).records


def as_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def group_timestamps(records: List[Dict[str, Any]]) -> Dict[str, List[str]]:
    """Timestamps per plate (as stored), used for the consecutive-day analysis."""
    plate_timestamps = defaultdict(list)
    for r in records:
        plate = r.get("plate_number")
        if plate:
            plate_timestamps[plate].append(r.get("timestamp", ""))
    return plate_timestamps


def enrich_record(r: Dict[str, Any], plate_timestamps: Dict[str, List[str]]) -> Dict[str, Any]:
    """One detection record decorated with state, known-vehicle and watchlist information."""
    plate = r.get("plate_number", "")
    state_info = detect_state_from_plate(plate)
    known_analysis = analyze_vehicle_consecutive_days(plate, plate_timestamps.get(plate, []))

    enriched = {
        "detection_id": r.get("detection_id"),
        "timestamp": r.get("timestamp"),
        "plate_number": plate or "NO PLATE",
        "plate_confidence": float(r.get("plate_confidence", 0.90)),
        "vehicle_type": r.get("vehicle_type", "Car"),
        "vehicle_confidence": float(r.get("vehicle_confidence", 0.92)),
        "make": r.get("make") or "Unknown",
        "model": r.get("model") or "Vehicle",
        "color": r.get("color") or "Metallic",
        "camera_source": r.get("camera_source", "Gate-01"),
        "watchlist_hit": bool(r.get("watchlist_hit", False)),
        # State info
        "state_code": state_info["code"],
        "state_name": state_info["name"],
        "state_zone": state_info["zone"],
        "state_color": state_info["color"],
        # 3-Day Known Recognition info
        "is_known": known_analysis["is_known"],
        "streak_days": known_analysis["streak_days"],
        "tier": known_analysis["tier"],
        "total_visits": known_analysis["total_visits"],
        "distinct_days": known_analysis["total_distinct_days"]
    }
    # Additional fields (absent in earlier versions)
    enriched["is_demo"] = bool(r.get("is_demo", False))
    enriched["has_make_model"] = bool(r.get("make") or r.get("model"))
    enriched["has_color"] = bool(r.get("color"))
    # The original fields above fall back to fixed values when the record has none
    # (0.90, "Car", "Gate-01"); these say whether the value was really recorded.
    enriched["has_plate_confidence"] = r.get("plate_confidence") is not None
    enriched["has_vehicle_type"] = bool(r.get("vehicle_type"))
    enriched["has_camera"] = bool(r.get("camera_source"))
    if r.get("camera_id"):
        enriched["camera_id"] = r.get("camera_id")
    if r.get("vehicle_id"):
        enriched["vehicle_id"] = r.get("vehicle_id")
    det_id = str(r.get("detection_id") or r.get("id") or "")
    enriched["has_snapshot"] = bool(r.get("image_data") or r.get("check_in_image") or r.get("evidence_id") or det_id)
    # A real photo of the vehicle (otherwise the snapshot endpoint draws the plate)
    enriched["has_photo"] = bool(r.get("snapshot_key") or r.get("image_data") or r.get("check_in_image"))
    for key in ("last_seen", "plate_verification", "track_id", "plate_candidate"):
        if r.get(key) not in (None, ""):
            enriched["record_" + key if key == "last_seen" else key] = r.get(key)
    quoted_plate = urllib.parse.quote(plate) if plate else ""
    enriched["snapshot_url"] = f"/api/detections/{det_id}/snapshot?plate={quoted_plate}" if det_id else None
    return enriched


def parse_timestamp(ts: Any) -> Optional[datetime]:
    try:
        return datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
    except Exception:
        return None


def timezone_offset_minutes() -> Optional[int]:
    """The `tz` query parameter: minutes east of UTC to report hours and days in (None = as stored)."""
    raw = request.args.get("tz")
    if raw is None:
        return None
    try:
        return max(-720, min(840, int(raw)))
    except ValueError:
        return None


def to_report_time(dt: datetime, tz_minutes: Optional[int]) -> datetime:
    if tz_minutes is None:
        return dt
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone(timedelta(minutes=tz_minutes)))


def compute_analytics(records: List[Dict[str, Any]], tz_minutes: Optional[int] = None) -> Dict[str, Any]:
    """
    Computes comprehensive analytics:
    - Hourly Density & Peak Rush Hours (00:00 to 23:00)
    - State Distribution breakdown
    - Vehicle Type & Color breakdown
    - Known Car ratio (3+ Consecutive Days)
    """
    # 1. Hourly Density (0 to 23)
    hourly_counts = [0] * 24
    daily_counts: Dict[str, int] = defaultdict(int)
    for r in records:
        dt = parse_timestamp(r.get("timestamp", ""))
        if dt is None:
            continue
        dt = to_report_time(dt, tz_minutes)
        hourly_counts[dt.hour] += 1
        daily_counts[dt.strftime("%Y-%m-%d")] += 1

    # Find peak hours
    max_hour_count = max(hourly_counts) if hourly_counts else 0
    peak_hours = [h for h, c in enumerate(hourly_counts) if c == max_hour_count and c > 0]
    peak_morning = max(hourly_counts[7:12]) if sum(hourly_counts[7:12]) > 0 else 0
    peak_evening = max(hourly_counts[16:21]) if sum(hourly_counts[16:21]) > 0 else 0

    # 2. State Distribution
    state_counter = defaultdict(int)
    for r in records:
        plate = r.get("plate_number")
        if plate:
            state_info = detect_state_from_plate(plate)
            state_counter[state_info["name"]] += 1

    total_valid_plates = sum(state_counter.values()) or 1
    state_distribution = []
    for state_name, count in sorted(state_counter.items(), key=lambda x: x[1], reverse=True):
        code = next((c for c, s in INDIAN_STATES.items() if s["name"] == state_name), "OTH")
        color = INDIAN_STATES.get(code, {}).get("color", "#64748b")
        pct = round((count / total_valid_plates) * 100, 1)
        state_distribution.append({
            "code": code,
            "state": state_name,
            "count": count,
            "percentage": pct,
            "color": color
        })

    # 3. 3-Day Known Cars Analysis
    plate_timestamps = group_timestamps(records)

    known_count = 0
    visitor_count = 0
    frequent_vehicles = []

    for plate, t_list in plate_timestamps.items():
        analysis = analyze_vehicle_consecutive_days(plate, t_list)
        state_info = detect_state_from_plate(plate)

        vehicle_summary = {
            "plate_number": plate,
            "state_code": state_info["code"],
            "state_name": state_info["name"],
            "is_known": analysis["is_known"],
            "streak_days": analysis["streak_days"],
            "total_visits": analysis["total_visits"],
            "tier": analysis["tier"],
            "dates": analysis["dates"]
        }

        if analysis["is_known"]:
            known_count += 1
            frequent_vehicles.append(vehicle_summary)
        else:
            visitor_count += 1

    frequent_vehicles.sort(key=lambda v: (v["streak_days"], v["total_visits"]), reverse=True)

    # 4. Vehicle Type Breakdown
    type_counter = defaultdict(int)
    for r in records:
        vtype = r.get("vehicle_type") or "Car"
        type_counter[vtype] += 1

    # 5. Color Breakdown
    color_counter = defaultdict(int)
    for r in records:
        c = r.get("color") or "Unknown"
        color_counter[c] += 1

    # 6. Activity per camera and per day (additions)
    camera_counter: Dict[str, Dict[str, Any]] = {}
    for r in records:
        name = str(r.get("camera_source") or "").strip()
        if not name:
            continue
        entry = camera_counter.setdefault(name, {"camera": name, "count": 0, "last_seen": ""})
        entry["count"] += 1
        entry["last_seen"] = max(entry["last_seen"], str(r.get("timestamp", "")))
    watchlist_alerts = sum(1 for r in records if r.get("watchlist_hit"))

    return {
        "summary": {
            "total_detections": len(records),
            "unique_vehicles": len(plate_timestamps),
            "known_residents": known_count,
            "visitors": visitor_count,
            "known_ratio_pct": round((known_count / max(1, len(plate_timestamps))) * 100, 1),
            "peak_hour": f"{peak_hours[0]:02d}:00" if peak_hours else "09:00",
            "peak_morning_volume": peak_morning,
            "peak_evening_volume": peak_evening,
            # Additions: nothing is reported as a peak when there is no data
            "has_peak": bool(peak_hours),
            "watchlist_alerts": watchlist_alerts
        },
        "hourly_density": {
            "labels": [f"{h:02d}:00" for h in range(24)],
            "counts": hourly_counts
        },
        "state_distribution": state_distribution,
        "frequent_vehicles": frequent_vehicles,
        "vehicle_types": [{"type": k, "count": v} for k, v in type_counter.items()],
        "vehicle_colors": [{"color": k, "count": v} for k, v in color_counter.items()],
        "daily_volume": [{"date": day, "count": daily_counts[day]} for day in sorted(daily_counts)][-31:],
        "camera_activity": sorted(camera_counter.values(), key=lambda c: c["count"], reverse=True),
        "timezone_offset_minutes": tz_minutes
    }


_watch_cache: Dict[str, Any] = {"expires": 0.0, "value": None, "owner": None}


def invalidate_watchlist_cache() -> None:
    with _cache_lock:
        _watch_cache.update(expires=0.0, value=None, owner=None)


def _load_real_watchlist() -> Dict[str, Any]:
    now = time.time()
    with _cache_lock:
        if _watch_cache["value"] is not None and now < _watch_cache["expires"] and _watch_cache["owner"] is db_manager:
            cached = _watch_cache["value"]
            return {"items": [dict(w) for w in cached["items"]], "state": cached["state"],
                    "message": cached["message"]}
    items: List[Dict[str, Any]] = []
    state, message = "connected", ""
    try:
        if db_manager is None:
            raise RuntimeError("No database is configured")
        if hasattr(db_manager, "get_watchlist_strict"):
            items = db_manager.get_watchlist_strict()
        else:
            items = db_manager.get_watchlist()
    except Exception as e:
        state, message = "unavailable", short_error(e)
    result = {"items": [dict(w) for w in items], "state": state, "message": message}
    with _cache_lock:
        _watch_cache.update(expires=now + (5.0 if state == "connected" else _CACHE_FAIL_SECONDS),
                            value=result, owner=db_manager)
    return {"items": [dict(w) for w in items], "state": state, "message": message}


def load_watchlist(demo: Optional[bool] = None) -> Dict[str, Any]:
    """Watchlist entries and whether they could actually be read from the database."""
    if demo is True:
        return {"items": [dict(w) for w in DEMO_WATCHLIST], "state": "demo", "message": ""}
    loaded = _load_real_watchlist()
    if demo is None and not loaded["items"]:
        # Behaviour of earlier versions (the entries are now flagged as demonstration data)
        loaded["items"] = [dict(w) for w in DEMO_WATCHLIST]
    return loaded


# =====================================================================
# Static asset versioning (keeps installed PWAs from running stale files)
# =====================================================================

_version_cache = {"stamp": 0.0, "value": ""}


def asset_version() -> str:
    """Short fingerprint of the static files and templates; changes whenever one of them does."""
    now = time.time()
    if now - _version_cache["stamp"] < 2.0 and _version_cache["value"]:
        return _version_cache["value"]
    digest = hashlib.sha256()
    for folder in ("static", "templates"):
        root = WEB_DIR / folder
        for path in sorted(root.rglob("*")):
            if path.is_file():
                stat = path.stat()
                digest.update(f"{path.relative_to(WEB_DIR).as_posix()}:{stat.st_mtime_ns}:{stat.st_size};".encode())
    _version_cache.update(stamp=now, value=digest.hexdigest()[:12])
    return _version_cache["value"]


PRECACHE_FILES = [
    "css/style.css",
    "js/pwa.js",
    "js/state_detector.js",
    "js/core.js",
    "js/analytics.js",
    "js/cameras.js",
    "js/sitemap.js",
    "js/app.js",
    "icons/icon-192.png",
    "icons/icon-512.png",
    "brand/sentrix-emblem.png",
    "brand/sentrix-wordmark.png",
    "brand/sentrix-logo.png",
    "brand/favicon.png",
]


@app.after_request
def add_security_headers(response):
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "same-origin")
    response.headers.setdefault("X-Frame-Options", "DENY")
    if response.mimetype == "text/html":
        # Everything is served from this origin; no inline scripts or styles are used.
        response.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; img-src 'self' data: blob:; style-src 'self'; script-src 'self'; "
            "connect-src 'self'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'")
    if request.path.startswith("/api/"):
        response.headers.setdefault("Cache-Control", "no-store")
    return response


# =====================================================================
# API Endpoints
# =====================================================================

@app.route("/")
def serve_index():
    """Serve the single-page PWA dashboard."""
    return render_template("index.html", asset_version=asset_version())


@app.route("/manifest.json")
def serve_manifest():
    """Serve PWA manifest."""
    return send_from_directory("static", "manifest.json", mimetype="application/manifest+json")


@app.route("/sw.js")
def serve_sw():
    """Serve PWA Service Worker."""
    version = asset_version()
    source = (WEB_DIR / "static" / "sw.js").read_text(encoding="utf-8")
    precache = ["/"] + [f"/static/{name}?v={version}" for name in PRECACHE_FILES] + ["/manifest.json"]
    source = source.replace("__ASSET_VERSION__", version).replace("__PRECACHE_URLS__", json.dumps(precache))
    response = Response(source, mimetype="application/javascript")
    response.headers["Service-Worker-Allowed"] = "/"
    response.headers["Cache-Control"] = "no-cache"
    return response


@app.route("/api/live-feed")
@policy.require(SCOPE_READ)
def get_live_feed():
    """
    Returns live incoming vehicle feed decorated with:
    - State detection
    - 3-day consecutive known car recognition
    - Watchlist status
    """
    data = load_detections(demo_requested())
    raw_records = data.records

    # Group timestamps by plate to compute streaks
    plate_timestamps = group_timestamps(raw_records)

    try:
        limit = max(1, min(DETECTION_LIMIT or 1000, int(request.args.get("limit", 60))))
    except ValueError:
        limit = 60

    enriched_feed = [enrich_record(r, plate_timestamps) for r in raw_records[:limit]]

    return jsonify({
        "status": "success",
        "count": len(enriched_feed),
        "vehicles": enriched_feed,
        **data.meta()
    })


@app.route("/api/analytics")
@policy.require(SCOPE_READ)
def get_analytics():
    """
    Computes comprehensive analytics:
    - Hourly Density & Peak Rush Hours (00:00 to 23:00)
    - State Distribution breakdown
    - Vehicle Type & Color breakdown
    - Known Car ratio (3+ Consecutive Days)
    """
    data = load_detections(demo_requested())
    return jsonify({
        "status": "success",
        **compute_analytics(data.records, timezone_offset_minutes()),
        **data.meta()
    })


@app.route("/api/vehicle/<plate>")
@policy.require(SCOPE_READ)
def get_vehicle_details(plate: str):
    """Get complete historical logs, dates, and streak metrics for a vehicle."""
    data = load_detections(demo_requested())
    records = data.records
    # Compared without spaces or punctuation, so 'KA02MN1826' also finds 'KA 02 MN 1826'
    wanted = normalise_plate(plate)
    matched = [r for r in records if normalise_plate(r.get("plate_number", "")) == wanted]

    timestamps = [r.get("timestamp", "") for r in matched]
    analysis = analyze_vehicle_consecutive_days(plate, timestamps)
    state_info = detect_state_from_plate(plate)

    return jsonify({
        "status": "success",
        "plate_number": plate.upper(),
        "state": state_info,
        "analysis": analysis,
        "history": matched[:30],
        **data.meta()
    })


@app.route("/api/known-vehicles")
@policy.require(SCOPE_READ)
def get_known_vehicles():
    """List all vehicles flagged with >= 3 consecutive days entry."""
    data = load_detections(demo_requested())
    records = data.records
    plate_timestamps = defaultdict(list)
    plate_meta = {}

    for r in records:
        plate = r.get("plate_number")
        if plate:
            plate_timestamps[plate].append(r.get("timestamp", ""))
            if plate not in plate_meta:
                plate_meta[plate] = r

    known_list = []
    for plate, t_list in plate_timestamps.items():
        analysis = analyze_vehicle_consecutive_days(plate, t_list)
        if analysis["is_known"]:
            meta = plate_meta.get(plate, {})
            state_info = detect_state_from_plate(plate)
            known_list.append({
                "plate_number": plate,
                "state": state_info,
                "make": meta.get("make", "Unknown"),
                "model": meta.get("model", "Vehicle"),
                "color": meta.get("color", "Metallic"),
                "streak_days": analysis["streak_days"],
                "total_visits": analysis["total_visits"],
                "tier": analysis["tier"],
                "dates": analysis["dates"],
                "last_seen": t_list[0] if t_list else "",
                "is_demo": bool(meta.get("is_demo", False)),
                # Additions: the type, and whether make/model/colour were really recorded
                "vehicle_type": meta.get("vehicle_type") or "",
                "has_make_model": bool(meta.get("make") or meta.get("model")),
                "has_color": bool(meta.get("color"))
            })

    known_list.sort(key=lambda x: x["streak_days"], reverse=True)
    return jsonify({"status": "success", "count": len(known_list), "known_vehicles": known_list, **data.meta()})


@app.route("/api/watchlist", methods=["GET", "POST", "DELETE"])
@policy.require(SCOPE_READ)
def handle_watchlist():
    """Manage watchlist plates."""
    demo = demo_requested()

    if request.method == "GET":
        loaded = load_watchlist(demo)
        items = loaded["items"]

        # Additions: where and when each flagged plate was actually observed
        if demo is not None:
            sightings: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
            for r in load_detections(demo).records:
                sightings[normalise_plate(r.get("plate_number"))].append(r)
            for entry in items:
                seen = sightings.get(normalise_plate(entry.get("plate_number")), [])
                entry["sightings"] = len(seen)
                entry["last_seen"] = seen[0].get("timestamp") if seen else None
                entry["last_camera"] = seen[0].get("camera_source") if seen else None

        return jsonify({"status": "success", "watchlist": items,
                        "database": {"state": loaded["state"], "message": loaded["message"]},
                        "demo": demo is True})

    refused = policy.denial(SCOPE_WRITE)
    if refused is not None:
        return refused
    if demo is True:
        return jsonify({"status": "error", "code": "demo_mode",
                        "message": "Demonstration data cannot be changed. Switch demonstration data off first."}), 409

    if request.method == "POST":
        data = request.get_json(silent=True) or {}
        plate = str(data.get("plate_number", "") or "").strip().upper()
        reason = str(data.get("reason") or "Manual addition").strip()
        if not plate:
            return jsonify({"status": "error", "message": "Plate number is required"}), 400
        plate_norm = normalise_plate(plate)
        if not 2 <= len(plate_norm) <= 12:
            return jsonify({"status": "error", "code": "invalid_plate",
                            "message": "Enter a number plate of 2 to 12 letters and digits."}), 400
        if len(reason) > 200:
            return jsonify({"status": "error", "code": "invalid_reason",
                            "message": "Keep the reason under 200 characters."}), 400

        try:
            if db_manager is None:
                raise RuntimeError("No database is configured")
            if hasattr(db_manager, "save_watchlist_entry_strict"):
                existing = db_manager.get_watchlist_strict()
                if any(normalise_plate(w.get("plate_number")) == plate_norm for w in existing):
                    return jsonify({"status": "error", "code": "duplicate",
                                    "message": f"{plate} is already on the watchlist."}), 409
                entry_id = db_manager.save_watchlist_entry_strict({"plate_number": plate, "reason": reason})
            else:
                entry_id = db_manager.save_watchlist_entry({"plate_number": plate, "reason": reason})
            invalidate_watchlist_cache()
        except Exception as e:
            logger.error(f"Watchlist entry could not be saved: {short_error(e)}")
            return jsonify({"status": "error", "code": "database_unavailable",
                            "message": f"The watchlist entry could not be saved: {short_error(e)}"}), 503
        return jsonify({"status": "success", "entry_id": entry_id or "local-added", "message": f"Added {plate} to watchlist"})

    elif request.method == "DELETE":
        plate = request.args.get("plate", "").strip().upper()
        entry_id = request.args.get("entry_id", "").strip()
        if not plate and not entry_id:
            return jsonify({"status": "error", "message": "Plate number is required"}), 400
        plate_norm = normalise_plate(plate)

        try:
            if db_manager is None:
                raise RuntimeError("No database is configured")
            strict = hasattr(db_manager, "delete_watchlist_entry_strict")
            existing = db_manager.get_watchlist_strict() if strict else db_manager.get_watchlist()
            matches = [w for w in existing
                       if (entry_id and w.get("entry_id") == entry_id)
                       or (plate_norm and normalise_plate(w.get("plate_number")) == plate_norm)]
            if not matches:
                return jsonify({"status": "error", "code": "not_found",
                                "message": f"{plate or entry_id} is not on the watchlist."}), 404
            for match in matches:
                if strict:
                    db_manager.delete_watchlist_entry_strict(match["entry_id"])
                else:
                    db_manager.delete_watchlist_entry(match["entry_id"])
            invalidate_watchlist_cache()
        except Exception as e:
            logger.error(f"Watchlist entry could not be removed: {short_error(e)}")
            return jsonify({"status": "error", "code": "database_unavailable",
                            "message": f"The watchlist entry could not be removed: {short_error(e)}"}), 503
        label = plate or matches[0].get("plate_number", entry_id)
        return jsonify({"status": "success", "message": f"Removed {label} from watchlist", "removed": len(matches)})


@app.route("/api/health")
def health_check():
    """System health check & cloud status."""
    is_online = db_manager.is_online() if db_manager else False
    return jsonify({
        "status": "healthy",
        "cloud_database": "connected" if is_online else "local_fallback",
        "region": settings.get("aws_region", "us-east-1"),
        "timestamp": datetime.now(timezone.utc).isoformat(),
        # Additions
        "version": asset_version(),
        "auth_required": policy.token_required
    })


# Overview, records, history, cameras, session and system endpoints
dashboard_api.register(app, sys.modules[__name__])
# Site map, camera points, paths, journeys and speed alarms
map_api.register(app, sys.modules[__name__])


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    logger.info(f"Starting Sentrix PWA Web Application on port {port}...")
    app.run(host="0.0.0.0", port=port, debug=False)
