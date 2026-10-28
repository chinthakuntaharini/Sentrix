"""
Camera configuration and live previews for the web dashboard.

The website has no cameras of its own. On the monitoring computer it works with
the same pieces the desktop app uses:

* configuration is read from and written to the shared camera registry
  (~/.Sentrix/cameras.json, stream passwords in the OS keychain). The running
  desktop app picks changes up by itself;
* status and preview frames come from the desktop engine through its loopback
  bridge (multicam/live_bridge.py). Without the desktop app running there is no
  live picture, and the gateway says so instead of inventing one.

In cloud deployments (AWS Lambda, Vercel) there is no monitoring computer, so the
gateway reports itself as unavailable.
"""

import hashlib
import json
import logging
import math
import os
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote, urlsplit

logger = logging.getLogger("sentrix.web.cameras")

ALLOWED_SCHEMES = ("rtsp", "rtsps", "rtmp", "http", "https")
VIDEO_EXTENSIONS = (".mp4", ".avi", ".mov", ".mkv", ".wmv", ".flv", ".webm", ".m4v", ".ts")
_NOT_RUNNING = "The Sentrix desktop app is not running on this computer, so there is no live status or preview."


class CameraError(Exception):
    """A camera request that cannot be fulfilled; carries an HTTP status and a stable code."""

    def __init__(self, message: str, status: int = 400, code: str = "invalid", fields: Optional[Dict[str, str]] = None):
        super().__init__(message)
        self.message, self.status, self.code, self.fields = message, status, code, fields or {}

    def payload(self) -> Dict[str, Any]:
        body: Dict[str, Any] = {"status": "error", "code": self.code, "message": self.message}
        if self.fields:
            body["fields"] = self.fields
        return body


def _as_bool(value: Any, default: bool) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return default
    return str(value).strip().lower() in ("1", "true", "yes", "on")


class CameraGateway:
    def __init__(self, base_dir: Path, enabled: Optional[bool] = None):
        self.base_dir = Path(base_dir)
        self._lock = threading.RLock()
        self._registry = None
        self._status_cache: Tuple[float, Optional[Dict[str, Any]]] = (0.0, None)
        self.reason = ""
        self._config = None

        if enabled is None:
            flag = os.environ.get("SENTRIX_WEB_CAMERAS", "").strip().lower()
            if flag in ("0", "off", "false", "no"):
                enabled, self.reason = False, "Camera features are switched off (SENTRIX_WEB_CAMERAS=off)."
            elif os.environ.get("AWS_LAMBDA_FUNCTION_NAME") or os.environ.get("VERCEL"):
                enabled, self.reason = False, ("This dashboard runs in the cloud. Camera configuration and "
                                               "live previews are available when it runs on the monitoring "
                                               "computer next to the Sentrix desktop app.")
            else:
                enabled = True
        if enabled:
            try:
                from multicam import camera_config
                self._config = camera_config
            except Exception as e:                      # package not deployed with the website
                enabled, self.reason = False, f"The camera module is not installed with this website ({e})."
        self.enabled = bool(enabled)

    # ------------------------------------------------------------------
    # Registry
    # ------------------------------------------------------------------

    def _require(self) -> None:
        if not self.enabled:
            raise CameraError(self.reason or "Camera features are unavailable.", 503, "cameras_unavailable")

    @property
    def registry(self):
        """The shared camera registry, refreshed if the desktop app changed it."""
        self._require()
        with self._lock:
            if self._registry is None:
                self._registry = self._config.CameraRegistry(self.base_dir / "cameras.json")
            else:
                self._registry.reload_if_changed()
            return self._registry

    def describe(self, cam, status: Optional[Dict[str, Any]] = None, engine_running: bool = False) -> Dict[str, Any]:
        """A camera as the API returns it. Never contains the stream password or URL tokens."""
        source = cam.source
        kind = "webcam" if source.isdigit() else ("stream" if "://" in source else "file")
        return {
            "camera_id": cam.camera_id,
            "name": cam.name,
            "source": cam.display_source,                 # password and URL tokens masked
            "source_kind": kind,
            "has_password": kind == "stream" and self.registry.secrets.has(cam.camera_id),
            "location": cam.location,
            "role": cam.role,
            "role_label": self._config.ROLE_LABELS.get(cam.role, cam.role),
            "enabled": cam.enabled,
            "zone": cam.zone,
            "inference_interval_ms": cam.inference_interval_ms,
            "fps_limit": cam.fps_limit,
            "ocr_enabled": cam.ocr_enabled,
            "show_overlays": cam.show_overlays,
            "tile_index": cam.tile_index,
            "created_at": cam.created_at,
            "status": self._status(cam, status, engine_running),
        }

    @staticmethod
    def _status(cam, status: Optional[Dict[str, Any]], engine_running: bool) -> Dict[str, Any]:
        """One camera's live status. Without the engine it is 'unknown' - never a guess."""
        if status is None:
            if not cam.enabled:
                status = {"status": "disabled", "message": ""}
            elif engine_running:
                status = {"status": "connecting", "message": ""}
            else:
                status = {"status": "unknown", "message": _NOT_RUNNING}
        return {
            "state": status.get("status", "unknown"),
            "message": status.get("message") or "",
            "fps": round(float(status.get("fps") or 0.0), 1),
            "ai_fps": round(float(status.get("ai_fps") or 0.0), 1),
            "last_frame_time": status.get("last_frame_time") or None,
            "last_plate": status.get("last_plate") or "",
            "last_plate_time": status.get("last_plate_time") or None,
            "reconnects": int(status.get("reconnects") or 0),
            "frame_seq": status.get("frame_seq"),
        }

    def revision(self) -> str:
        """Changes whenever the camera configuration does, so clients reload it only then."""
        payload = json.dumps([cam.to_dict() for cam in self.registry.list()], sort_keys=True, default=str)
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:12]

    def live(self) -> Dict[str, Any]:
        """Status of every configured camera (light: polled by the Live Cameras page)."""
        registry = self.registry
        live = self.live_status()
        statuses = (live or {}).get("cameras", {})
        running = live is not None
        return {
            "engine_running": running,
            "engine": (live or {}).get("engine"),
            "engine_message": "" if running else _NOT_RUNNING,
            "revision": self.revision(),
            "cameras": {cam.camera_id: self._status(cam, statuses.get(cam.camera_id), running)
                        for cam in registry.list()},
        }

    def listing(self) -> Dict[str, Any]:
        registry = self.registry
        live = self.live_status()
        statuses = (live or {}).get("cameras", {})
        cameras = [self.describe(cam, statuses.get(cam.camera_id), engine_running=live is not None)
                   for cam in registry.list()]
        return {
            "cameras": cameras,
            "engine_running": live is not None,
            "engine": (live or {}).get("engine"),
            "engine_message": "" if live is not None else _NOT_RUNNING,
            "revision": self.revision(),
            "roles": [{"value": role, "label": self._config.ROLE_LABELS[role]} for role in self._config.ROLES],
            "directions": list(self._config.ZONE_DIRECTIONS),
        }

    def grid(self, tile_count: int) -> Dict[str, Any]:
        """Which camera sits on which tile of a grid with `tile_count` tiles per page.

        Uses the registry's own rule, so the website and the desktop grid always agree:
        a camera pinned to a tile stays there, the others fill the free tiles in order.
        """
        registry = self.registry
        cameras = registry.list()
        highest = max([c.tile_index for c in cameras if c.tile_index is not None] + [-1])
        pages = max(1, math.ceil(max(len(cameras), highest + 1, 1) / tile_count))
        layout = registry.tile_layout(pages * tile_count)
        return {"tile_count": tile_count, "pages": pages,
                "tiles": {str(index): camera_id for index, camera_id in sorted(layout.items())}}

    def summary(self) -> Dict[str, Any]:
        """Counts for the overview page; says explicitly when the status is not known."""
        if not self.enabled:
            return {"available": False, "reason": self.reason}
        try:
            cameras = self.registry.list()
        except Exception as e:
            return {"available": False, "reason": f"Camera configuration could not be read ({e})."}
        live = self.live_status()
        counts = {"available": True, "total": len(cameras), "enabled": sum(1 for c in cameras if c.enabled),
                  "status_known": live is not None, "online": None, "offline": None,
                  "reason": "" if live is not None else _NOT_RUNNING}
        if live is not None:
            states = [live["cameras"].get(c.camera_id, {}).get("status") for c in cameras if c.enabled]
            counts["online"] = sum(1 for s in states if s == "online")
            counts["offline"] = sum(1 for s in states if s != "online")
        return counts

    # ------------------------------------------------------------------
    # Validation and changes
    # ------------------------------------------------------------------

    def _validate(self, data: Dict[str, Any], existing=None) -> Tuple[Dict[str, Any], Optional[str]]:
        if not isinstance(data, dict):
            raise CameraError("Send the camera as a JSON object.")
        cfg = self._config
        registry = self.registry
        errors: Dict[str, str] = {}
        values: Dict[str, Any] = {}

        # -- name
        if "name" in data or existing is None:
            name = str(data.get("name") or "").strip()
            if not name:
                errors["name"] = "Give the camera a name."
            elif len(name) > 60:
                errors["name"] = "Use at most 60 characters."
            elif any(c.name.lower() == name.lower() and (existing is None or c.camera_id != existing.camera_id)
                     for c in registry.list()):
                errors["name"] = "Another camera already has this name."
            else:
                values["name"] = name

        # -- source (a masked source sent back unchanged means "keep the current one")
        source = str(data.get("source") or "").strip()
        if existing is not None and (not source or source == existing.display_source or source == existing.source):
            source = ""
        if source or existing is None:
            problem = self._check_source(source)
            if problem:
                errors["source"] = problem
            else:
                values["source"] = source

        password = data.get("password")
        if password is not None and not isinstance(password, str):
            errors["password"] = "The password must be text."
        elif password and len(password) > 200:
            errors["password"] = "Use at most 200 characters."

        # -- simple fields
        if "location" in data:
            location = str(data.get("location") or "").strip()
            if len(location) > 120:
                errors["location"] = "Use at most 120 characters."
            else:
                values["location"] = location
        if "role" in data:
            role = str(data.get("role") or "")
            if role not in cfg.ROLES:
                errors["role"] = "Choose one of: " + ", ".join(cfg.ROLES) + "."
            else:
                values["role"] = role
        for key, default in (("enabled", True), ("ocr_enabled", True), ("show_overlays", True)):
            if key in data:
                values[key] = _as_bool(data[key], default)
        for key, low, high, label in (("inference_interval_ms", 50, 60000, "AI interval"),
                                      ("fps_limit", 1, 60, "frame-rate limit")):
            if key in data:
                try:
                    number = int(data[key])
                    if not low <= number <= high:
                        raise ValueError
                    values[key] = number
                except (TypeError, ValueError):
                    errors[key] = f"The {label} must be a whole number from {low} to {high}."
        if "tile_index" in data:
            tile = data["tile_index"]
            if tile in (None, ""):
                values["tile_index"] = None
            else:
                try:
                    tile = int(tile)
                    if not 0 <= tile <= 999:
                        raise ValueError
                    values["tile_index"] = tile
                except (TypeError, ValueError):
                    errors["tile_index"] = "The tile must be empty or a number from 0 to 999."
        if "zone" in data:
            zone = data["zone"]
            if zone in (None, "", {}):
                values["zone"] = None
            else:
                cleaned = cfg.validate_zone(zone) if isinstance(zone, dict) else None
                if cleaned is None:
                    errors["zone"] = ("A line needs exactly 2 points and a zone at least 3, "
                                      "each as x,y fractions of the picture between 0 and 1.")
                else:
                    values["zone"] = cleaned

        if errors:
            raise CameraError("Please correct the highlighted fields.", 400, "validation", errors)
        return values, (password if isinstance(password, str) and password else None)

    @staticmethod
    def _check_source(source: str) -> Optional[str]:
        """None when the source is one the capture layer supports, else what is wrong with it."""
        if not source:
            return "Enter a webcam number, a stream address or a video file path."
        if len(source) > 500:
            return "The source is too long."
        if source.isdigit():
            return None if int(source) <= 99 else "Webcam numbers go from 0 to 99."
        if "://" in source:
            try:
                parts = urlsplit(source)
            except ValueError:
                return "This is not a valid address."
            if parts.scheme.lower() not in ALLOWED_SCHEMES:
                return "Unsupported stream type. Use rtsp://, rtsps://, rtmp://, http:// or https://."
            if not parts.hostname:
                return "The address has no host name."
            return None
        path = Path(source)
        if path.suffix.lower() not in VIDEO_EXTENSIONS:
            return "Unsupported source. Use a webcam number, a stream address, or a video file " \
                   "(" + ", ".join(VIDEO_EXTENSIONS) + ")."
        if not path.is_file():
            return "No such video file on the monitoring computer."
        return None

    def create(self, data: Dict[str, Any]) -> Dict[str, Any]:
        values, password = self._validate(data, None)
        cam = self.registry.add(self._config.CameraConfig(**values))
        self._after_change(cam, values, password)
        return self.describe(self.registry.get(cam.camera_id))

    def update(self, camera_id: str, data: Dict[str, Any]) -> Dict[str, Any]:
        existing = self.registry.get(camera_id)
        if existing is None:
            raise CameraError("This camera no longer exists.", 404, "not_found")
        values, password = self._validate(data, existing)
        merged = existing.to_dict()
        merged.update(values)
        cam = self.registry.update(self._config.CameraConfig.from_dict(merged))
        if _as_bool(data.get("clear_password"), False):
            self.registry.secrets.delete(camera_id)
        self._after_change(cam, values, password)
        return self.describe(self.registry.get(camera_id))

    def _after_change(self, cam, values: Dict[str, Any], password: Optional[str]) -> None:
        if password and "://" in cam.source:
            self.registry.set_password(cam.camera_id, password)
        if values.get("tile_index") is not None:
            self.registry.assign_tile(cam.camera_id, values["tile_index"])     # frees the tile for this camera
        self.notify_reload()

    def delete(self, camera_id: str) -> None:
        if not self.registry.remove(camera_id):
            raise CameraError("This camera no longer exists.", 404, "not_found")
        self.notify_reload()

    # ------------------------------------------------------------------
    # Desktop engine bridge
    # ------------------------------------------------------------------

    def _bridge_call(self, path: str, method: str = "GET", timeout: float = 1.5):
        from multicam.live_bridge import TOKEN_HEADER, read_bridge_file
        info = read_bridge_file(self.base_dir / "live")
        if not info:
            return None
        request = urllib.request.Request(f"http://127.0.0.1:{int(info['port'])}{path}", method=method,
                                         headers={TOKEN_HEADER: str(info["token"])},
                                         data=b"" if method == "POST" else None)
        # Never route a loopback call through a system proxy.
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            return opener.open(request, timeout=timeout)
        except urllib.error.HTTPError as e:
            return e
        except (urllib.error.URLError, OSError, ValueError):
            return None                                   # stale file: the app is not running

    def live_status(self) -> Optional[Dict[str, Any]]:
        """Status from the running desktop engine, or None when it is not running."""
        if not self.enabled:
            return None
        now = time.time()
        with self._lock:
            stamp, cached = self._status_cache
            if now - stamp < 0.5:
                return cached
        result = None
        response = self._bridge_call("/status")
        if response is not None and getattr(response, "status", 0) == 200:
            try:
                result = json.loads(response.read().decode("utf-8"))
            except (ValueError, OSError):
                result = None
        with self._lock:
            self._status_cache = (now, result)
        return result

    def snapshot(self, camera_id: str, width: int = 480, overlay: bool = True) -> Tuple[bytes, Dict[str, str]]:
        """A JPEG preview of the camera's newest frame, produced by the desktop engine."""
        self._require()
        if self.registry.get(camera_id) is None:
            raise CameraError("This camera no longer exists.", 404, "not_found")
        response = self._bridge_call(f"/frame/{quote(camera_id, safe='')}?w={int(width)}&overlay={1 if overlay else 0}",
                                     timeout=3.0)
        if response is None:
            raise CameraError(_NOT_RUNNING, 503, "engine_not_running")
        if getattr(response, "status", 0) != 200:
            raise CameraError("No picture is available from this camera right now.", 404, "no_frame")
        return response.read(), {"X-Frame-Seq": response.headers.get("X-Frame-Seq", ""),
                                 "X-Frame-Time": response.headers.get("X-Frame-Time", "")}

    def notify_reload(self) -> None:
        """Ask the running desktop app to apply the saved configuration now (it also polls)."""
        with self._lock:
            self._status_cache = (0.0, None)
        try:
            self._bridge_call("/reload", method="POST", timeout=3.0)
        except Exception as e:
            logger.debug(f"Reload notification failed: {e}")
