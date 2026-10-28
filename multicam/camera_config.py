"""
Camera configuration and registry.

Camera definitions are persisted to ~/.Sentrix/cameras.json next to the existing
settings.json. Stream passwords are never written to that file: they are split
out of the URL and kept in the OS keychain (the `keyring` package Sentrix already
uses for login tokens). Use `redact_source()` for anything that is logged or shown.
"""

import json
import logging
import re
import threading
import uuid
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union
from urllib.parse import urlsplit, urlunsplit, quote, unquote

from multicam.timeutil import utc_iso

logger = logging.getLogger(__name__)

# role -> what a zone crossing means on that camera
ROLES = ("observation", "entry", "exit", "gate", "junction", "parking")
ROLE_LABELS = {
    "observation": "Observation only",
    "entry": "Entry",
    "exit": "Exit",
    "gate": "Gate (entry + exit)",
    "junction": "Junction",
    "parking": "Parking area",
}
ZONE_TYPES = ("line", "polygon")
ZONE_DIRECTIONS = ("any", "forward", "reverse")

_SENSITIVE_QUERY_KEYS = re.compile(r"(pass(word)?|pwd|token|key|secret|auth)=([^&]*)", re.IGNORECASE)
_KEYRING_SERVICE = "Sentrix"


# ----------------------------------------------------------------------
# Credential handling
# ----------------------------------------------------------------------

def is_url(source: str) -> bool:
    return "://" in str(source)


def split_credentials(source: str) -> Tuple[str, str]:
    """Split 'rtsp://user:pass@host/x' into ('rtsp://user@host/x', 'pass')."""
    source = str(source).strip()
    if not is_url(source):
        return source, ""
    try:
        parts = urlsplit(source)
        if parts.password is None:
            return source, ""
        host = parts.hostname or ""
        if ":" in host:                      # IPv6 literal
            host = f"[{host}]"
        netloc = host
        if parts.port:
            netloc += f":{parts.port}"
        if parts.username:
            netloc = f"{quote(unquote(parts.username), safe='')}@{netloc}"
        clean = urlunsplit((parts.scheme, netloc, parts.path, parts.query, parts.fragment))
        return clean, unquote(parts.password)
    except ValueError:
        return source, ""


def inject_password(source: str, password: str) -> str:
    """Inverse of split_credentials."""
    if not password or not is_url(source):
        return source
    try:
        parts = urlsplit(source)
        if not parts.username:
            return source
        userinfo = f"{quote(unquote(parts.username), safe='')}:{quote(password, safe='')}"
        hostport = parts.netloc.rsplit("@", 1)[-1]
        return urlunsplit((parts.scheme, f"{userinfo}@{hostport}", parts.path, parts.query, parts.fragment))
    except ValueError:
        return source


def redact_source(source: Any) -> str:
    """Version of a camera source that is safe to log or display."""
    text = str(source)
    if not is_url(text):
        return text
    text = re.sub(r"(://[^/@:\s]*):[^@/\s]*@", r"\1:***@", text)
    return _SENSITIVE_QUERY_KEYS.sub(lambda m: f"{m.group(1)}=***", text)


def redact_text(message: Any) -> str:
    """Redact any stream URLs embedded in a free-form message (e.g. an exception)."""
    return re.sub(r"\b[a-zA-Z][a-zA-Z0-9+.\-]*://\S+", lambda m: redact_source(m.group(0)), str(message))


class SecretStore:
    """Stream passwords in the OS keychain. Falls back to memory-only if unavailable."""

    def __init__(self):
        self._memory: Dict[str, str] = {}
        self._keyring = None
        try:
            import keyring
            self._keyring = keyring
        except Exception as e:                                   # pragma: no cover
            logger.warning(f"keyring unavailable, camera passwords will not persist: {e}")

    @staticmethod
    def _key(camera_id: str) -> str:
        return f"camera_{camera_id}"

    def set(self, camera_id: str, password: str) -> None:
        self._memory[camera_id] = password
        if self._keyring:
            try:
                self._keyring.set_password(_KEYRING_SERVICE, self._key(camera_id), password)
            except Exception as e:
                logger.warning(f"Could not store camera password in keychain: {e}")

    def get(self, camera_id: str) -> str:
        if camera_id in self._memory:
            return self._memory[camera_id]
        if self._keyring:
            try:
                value = self._keyring.get_password(_KEYRING_SERVICE, self._key(camera_id)) or ""
                self._memory[camera_id] = value
                return value
            except Exception as e:
                logger.warning(f"Could not read camera password from keychain: {e}")
        return ""

    def delete(self, camera_id: str) -> None:
        self._memory.pop(camera_id, None)
        if self._keyring:
            try:
                self._keyring.delete_password(_KEYRING_SERVICE, self._key(camera_id))
            except Exception:
                pass

    def has(self, camera_id: str) -> bool:
        return bool(self.get(camera_id))

    def invalidate(self) -> None:
        """Forget cached passwords so the next read comes from the keychain again."""
        if self._keyring:
            self._memory.clear()


class MemorySecretStore(SecretStore):
    """In-memory secret store (tests, or environments without a keychain)."""

    def __init__(self):
        self._memory = {}
        self._keyring = None


# ----------------------------------------------------------------------
# Camera config
# ----------------------------------------------------------------------

def new_camera_id() -> str:
    return f"cam_{uuid.uuid4().hex[:8]}"


def validate_zone(zone: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Return a cleaned zone dict, or None when the zone is absent/invalid."""
    if not zone or not isinstance(zone, dict):
        return None
    ztype = zone.get("type")
    if ztype not in ZONE_TYPES:
        return None
    try:
        points = [[min(1.0, max(0.0, float(p[0]))), min(1.0, max(0.0, float(p[1])))]
                  for p in zone.get("points", [])]
    except (TypeError, ValueError, IndexError):
        return None
    if ztype == "line" and len(points) != 2:
        return None
    if ztype == "polygon" and len(points) < 3:
        return None
    direction = zone.get("direction", "any")
    if direction not in ZONE_DIRECTIONS:
        direction = "any"
    return {"type": ztype, "points": points, "direction": direction}


@dataclass
class CameraConfig:
    name: str
    source: str                                  # "0", rtsp://user@host/..., file path
    camera_id: str = field(default_factory=new_camera_id)
    location: str = ""
    role: str = "observation"
    enabled: bool = True
    zone: Optional[Dict[str, Any]] = None        # see validate_zone()
    inference_interval_ms: int = 250             # minimum gap between AI passes
    fps_limit: int = 15                          # capture / preview frame rate cap
    ocr_enabled: bool = True
    show_overlays: bool = True
    tile_index: Optional[int] = None             # dashboard tile, None = auto
    created_at: str = field(default_factory=utc_iso)

    def __post_init__(self):
        self.name = str(self.name).strip() or "Camera"
        self.source = str(self.source).strip()
        if self.role not in ROLES:
            self.role = "observation"
        self.zone = validate_zone(self.zone)
        self.inference_interval_ms = max(50, min(60_000, int(self.inference_interval_ms)))
        self.fps_limit = max(1, min(60, int(self.fps_limit)))
        if self.tile_index is not None:
            self.tile_index = max(0, int(self.tile_index))

    @property
    def display_source(self) -> str:
        return redact_source(self.source)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "CameraConfig":
        known = {f for f in cls.__dataclass_fields__}
        return cls(**{k: v for k, v in data.items() if k in known})


class CameraRegistry:
    """Persistent, thread-safe collection of camera configurations."""

    def __init__(self, path: Optional[Union[str, Path]] = None,
                 secrets: Optional[SecretStore] = None):
        if path is None:
            from desktop.settings import get_settings_path
            path = get_settings_path().parent / "cameras.json"
        self.path = Path(path)
        self.secrets = secrets if secrets is not None else SecretStore()
        self._lock = threading.RLock()
        self._cameras: Dict[str, CameraConfig] = {}
        self._loaded_signature: Optional[Tuple[int, int]] = None
        self.load()

    # -- persistence ----------------------------------------------------

    def _file_signature(self) -> Optional[Tuple[int, int]]:
        try:
            stat = self.path.stat()
            return stat.st_mtime_ns, stat.st_size
        except OSError:
            return None

    def reload_if_changed(self) -> bool:
        """Re-read cameras.json if another process changed it. Returns True when it did.

        The desktop app and the web dashboard both edit the same file; each calls
        this before reading or changing the configuration so neither works on (or
        writes back) a stale copy.
        """
        with self._lock:
            if self._file_signature() == self._loaded_signature:
                return False
            self.load()
            self.secrets.invalidate()        # a password may have been changed there too
            return True

    def load(self) -> None:
        with self._lock:
            self._cameras = {}
            self._loaded_signature = self._file_signature()
            if not self.path.exists():
                return
            try:
                data = json.loads(self.path.read_text(encoding="utf-8"))
                for raw in data.get("cameras", []):
                    try:
                        cam = CameraConfig.from_dict(raw)
                        self._cameras[cam.camera_id] = cam
                    except Exception as e:
                        logger.warning(f"Skipping invalid camera entry: {e}")
            except (OSError, ValueError) as e:
                logger.error(f"Could not read {self.path}: {e}")

    def save(self) -> bool:
        with self._lock:
            payload = {"version": 1, "cameras": [c.to_dict() for c in self._cameras.values()]}
            tmp = self.path.with_suffix(".json.tmp")
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
                tmp.replace(self.path)
                self._loaded_signature = self._file_signature()
                return True
            except OSError as e:
                logger.error(f"Could not save camera configuration: {e}")
                return False

    # -- CRUD -----------------------------------------------------------

    def list(self) -> List[CameraConfig]:
        """All cameras in the order they were added (also the order kept on disk)."""
        with self._lock:
            return list(self._cameras.values())

    def enabled(self) -> List[CameraConfig]:
        return [c for c in self.list() if c.enabled]

    def get(self, camera_id: str) -> Optional[CameraConfig]:
        with self._lock:
            return self._cameras.get(camera_id)

    def name_of(self, camera_id: str) -> str:
        cam = self.get(camera_id)
        return cam.name if cam else camera_id

    def _store_source(self, cam: CameraConfig) -> None:
        """Move any password out of cam.source into the secret store."""
        clean, password = split_credentials(cam.source)
        if password:
            self.secrets.set(cam.camera_id, password)
            cam.source = clean

    def add(self, cam: CameraConfig) -> CameraConfig:
        with self._lock:
            self.reload_if_changed()
            if cam.camera_id in self._cameras:
                raise ValueError(f"Camera ID already exists: {cam.camera_id}")
            self._store_source(cam)
            self._cameras[cam.camera_id] = cam
            self.save()
            logger.info(f"Camera added: {cam.name} ({cam.camera_id}) source={cam.display_source}")
            return cam

    def update(self, cam: CameraConfig) -> CameraConfig:
        with self._lock:
            self.reload_if_changed()
            if cam.camera_id not in self._cameras:
                raise KeyError(cam.camera_id)
            cam.__post_init__()
            self._store_source(cam)
            self._cameras[cam.camera_id] = cam
            self.save()
            return cam

    def remove(self, camera_id: str) -> bool:
        with self._lock:
            self.reload_if_changed()
            if self._cameras.pop(camera_id, None) is None:
                return False
            self.secrets.delete(camera_id)
            self.save()
            return True

    def set_enabled(self, camera_id: str, enabled: bool) -> None:
        with self._lock:
            self.reload_if_changed()
            cam = self._cameras.get(camera_id)
            if cam and cam.enabled != enabled:
                cam.enabled = enabled
                self.save()

    def set_password(self, camera_id: str, password: str) -> None:
        self.secrets.set(camera_id, password)

    # -- helpers --------------------------------------------------------

    def resolve_source(self, cam: CameraConfig) -> Union[int, str]:
        """The value to hand to OpenCV: webcam index, or URL with its password restored."""
        src = cam.source
        if src.isdigit():
            return int(src)
        if is_url(src):
            return inject_password(src, self.secrets.get(cam.camera_id))
        return src

    def assign_tile(self, camera_id: str, tile_index: Optional[int]) -> None:
        """Put a camera on a dashboard tile, evicting whichever camera was there."""
        with self._lock:
            self.reload_if_changed()
            for cam in self._cameras.values():
                if tile_index is not None and cam.tile_index == tile_index and cam.camera_id != camera_id:
                    cam.tile_index = None
            cam = self._cameras.get(camera_id)
            if cam:
                cam.tile_index = tile_index
            self.save()

    def tile_layout(self, tile_count: int) -> Dict[int, str]:
        """Map tile index -> camera_id for a grid with `tile_count` tiles.

        Explicit assignments win; remaining cameras fill free tiles in creation order.
        """
        with self._lock:
            layout: Dict[int, str] = {}
            unplaced: List[CameraConfig] = []
            for cam in self.list():
                idx = cam.tile_index
                if idx is not None and idx < tile_count and idx not in layout:
                    layout[idx] = cam.camera_id
                else:
                    unplaced.append(cam)
            free = (i for i in range(tile_count) if i not in layout)
            for cam, idx in zip(unplaced, free):
                layout[idx] = cam.camera_id
            return layout
