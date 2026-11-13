"""
Live bridge: lets the web dashboard on the same computer see camera status and
preview frames from the running desktop engine.

The web dashboard is a separate process (Flask) and has no cameras of its own.
While the desktop app runs, this module serves a tiny HTTP endpoint that

- listens on 127.0.0.1 only (never reachable from the network),
- requires a random token written to ~/.Sentrix/live/bridge.json, which only
  processes of the same user can read, and
- answers three requests: /status, /frame/<camera_id> and /reload.

Frames are encoded on demand, so nothing is produced when nobody is watching.
Capture and AI stay in the desktop engine; the browser only ever receives
finished JPEG previews through the web backend.
"""

import hmac
import json
import logging
import os
import secrets
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, Optional, Tuple
from urllib.parse import parse_qs, unquote, urlsplit

logger = logging.getLogger(__name__)

BRIDGE_FILE = "bridge.json"
TOKEN_HEADER = "X-Sentrix-Bridge"
MIN_WIDTH, MAX_WIDTH = 160, 1920
OVERLAY_MAX_AGE_S = 2.5

# BGR, same meaning as on the desktop tiles
_COLOUR_WATCHLIST = (0, 0, 255)
_COLOUR_PLATE = (0, 230, 115)
_COLOUR_PROBABLE = (7, 193, 255)
_COLOUR_VEHICLE = (255, 175, 0)


def read_bridge_file(directory: Path) -> Optional[Dict[str, Any]]:
    """The connection details a running bridge published, or None."""
    try:
        data = json.loads((Path(directory) / BRIDGE_FILE).read_text(encoding="utf-8"))
        if isinstance(data, dict) and data.get("port") and data.get("token"):
            return data
    except (OSError, ValueError):
        pass
    return None


def draw_overlays(image, overlay: Optional[Dict[str, Any]], scale: float) -> None:
    """Draw detection boxes and labels onto a (resized) preview image, in place."""
    import cv2

    if not overlay or not overlay.get("items"):
        return
    if time.time() - float(overlay.get("timestamp", 0.0)) > OVERLAY_MAX_AGE_S:
        return                                   # boxes this old no longer match the picture
    height, width = image.shape[:2]
    font_scale = 0.5 if width >= 640 else 0.38
    for item in overlay["items"]:
        x1, y1, x2, y2 = (int(round(v * scale)) for v in item["bbox"])
        if item.get("watchlist_hit"):
            colour = _COLOUR_WATCHLIST
        elif item.get("state") == "probable":
            colour = _COLOUR_PROBABLE
        else:
            colour = (0, 255, 64)       # Neon green

        # Subtle rectangle + corner reticles (from reference video)
        cv2.rectangle(image, (x1, y1), (x2, y2), colour, 1, cv2.LINE_AA)
        corner_len = min(20, max(6, (x2 - x1) // 4, (y2 - y1) // 4))
        cv2.line(image, (x1, y1), (x1 + corner_len, y1), colour, 2, cv2.LINE_AA)
        cv2.line(image, (x1, y1), (x1, y1 + corner_len), colour, 2, cv2.LINE_AA)
        cv2.line(image, (x2, y1), (x2 - corner_len, y1), colour, 2, cv2.LINE_AA)
        cv2.line(image, (x2, y1), (x2, y1 + corner_len), colour, 2, cv2.LINE_AA)
        cv2.line(image, (x1, y2), (x1 + corner_len, y2), colour, 2, cv2.LINE_AA)
        cv2.line(image, (x1, y2), (x1, y2 - corner_len), colour, 2, cv2.LINE_AA)
        cv2.line(image, (x2, y2), (x2 - corner_len, y2), colour, 2, cv2.LINE_AA)
        cv2.line(image, (x2, y2), (x2, y2 - corner_len), colour, 2, cv2.LINE_AA)

        plate_crop = item.get("plate_crop")
        if plate_crop is not None and hasattr(plate_crop, "shape") and plate_crop.size > 0:
            pch, pcw = plate_crop.shape[:2]
            ar = pcw / max(1.0, float(pch))
            popup_w = min(max(90, int((x2 - x1) * 0.75)), 240)
            popup_h = max(26, min(75, int(popup_w / max(1.5, ar))))
            popup_x1 = max(4, min(width - popup_w - 4, (x1 + x2) // 2 - popup_w // 2))
            popup_y1 = y1 - popup_h - 8
            if popup_y1 < 4:
                popup_y1 = min(height - popup_h - 4, y2 + 6)
            popup_x2 = popup_x1 + popup_w
            popup_y2 = popup_y1 + popup_h

            cv2.rectangle(image, (popup_x1, popup_y1), (popup_x2, popup_y2), (255, 255, 255), 2, cv2.LINE_AA)
            try:
                inner_w, inner_h = popup_x2 - popup_x1 - 4, popup_y2 - popup_y1 - 4
                if inner_w > 0 and inner_h > 0:
                    scaled_crop = cv2.resize(plate_crop, (inner_w, inner_h), interpolation=cv2.INTER_LINEAR)
                    image[popup_y1 + 2:popup_y2 - 2, popup_x1 + 2:popup_x2 - 2] = scaled_crop
            except Exception:
                pass

        plate = item.get("plate") or ""
        if plate and not item.get("plate_reliable"):
            plate += " ?"                        # read, but not confirmed
        label = f"#{item.get('track_id', '')} {str(item.get('vehicle_type', '')).upper()}"
        if plate:
            label += f" | {plate}"
        (text_w, text_h), baseline = cv2.getTextSize(label, cv2.FONT_HERSHEY_SIMPLEX, font_scale, 1)
        top = max(0, y1 - text_h - baseline - 4)
        right = min(width - 1, x1 + text_w + 6)
        cv2.rectangle(image, (x1, top), (right, top + text_h + baseline + 4),
                      tuple(int(c * 0.5) for c in colour), -1)
        cv2.putText(image, label, (x1 + 3, top + text_h + 2), cv2.FONT_HERSHEY_SIMPLEX, font_scale,
                    (255, 255, 255), 1, cv2.LINE_AA)


class LiveBridge:
    """Serves engine status and on-demand preview frames to local processes."""

    def __init__(self, engine: Any, directory: Path, jpeg_quality: int = 72):
        self.engine = engine
        self.directory = Path(directory)
        self.jpeg_quality = jpeg_quality
        self.token = secrets.token_urlsafe(24)
        self.port = 0
        self._server: Optional[ThreadingHTTPServer] = None
        self._thread: Optional[threading.Thread] = None
        self._cache: Dict[Tuple[str, int, bool], Tuple[int, float, bytes]] = {}
        self._cache_lock = threading.Lock()
        self.frames_served = 0

    # ------------------------------------------------------------------

    def start(self) -> bool:
        if self._server is not None:
            return True
        try:
            self._server = ThreadingHTTPServer(("127.0.0.1", 0), self._handler_class())
            self._server.daemon_threads = True
            self.port = self._server.server_address[1]
            self.directory.mkdir(parents=True, exist_ok=True)
            tmp = self.directory / (BRIDGE_FILE + ".tmp")
            tmp.write_text(json.dumps({"port": self.port, "token": self.token, "pid": os.getpid(),
                                       "started": time.time()}), encoding="utf-8")
            tmp.replace(self.directory / BRIDGE_FILE)
        except OSError as e:
            logger.warning(f"Live bridge for the web dashboard could not start: {e}")
            self._server = None
            return False
        self._thread = threading.Thread(target=self._server.serve_forever, kwargs={"poll_interval": 0.2},
                                        name="SentrixLiveBridge", daemon=True)
        self._thread.start()
        logger.info(f"Live bridge for the web dashboard listening on 127.0.0.1:{self.port}")
        return True

    def stop(self) -> None:
        server, self._server = self._server, None
        if server is None:
            return
        try:
            server.shutdown()
            server.server_close()
        except Exception as e:
            logger.debug(f"Live bridge shutdown: {e}")
        if self._thread and self._thread.is_alive():
            self._thread.join(2.0)
        self._thread = None
        try:
            current = read_bridge_file(self.directory)
            if current and current.get("token") == self.token:
                (self.directory / BRIDGE_FILE).unlink()
        except OSError:
            pass
        with self._cache_lock:
            self._cache.clear()

    @property
    def running(self) -> bool:
        return self._server is not None

    # ------------------------------------------------------------------

    def status(self) -> Dict[str, Any]:
        engine = self.engine
        cameras: Dict[str, Any] = {}
        for cam in engine.registry.list():
            info = dict(engine.camera_status(cam.camera_id))
            info["frame_seq"] = engine.get_frame(cam.camera_id)[1]
            cameras[cam.camera_id] = info
        stats = engine.get_stats()
        keep = ("cameras_configured", "cameras_enabled", "cameras_online", "ai_fps_total", "inference_ms",
                "tracked_vehicles", "load_factor", "cpu_percent", "memory_percent", "latency_ms")
        return {"running": True, "time": time.time(), "pid": os.getpid(),
                "engine": {k: stats.get(k) for k in keep}, "cameras": cameras}

    def frame(self, camera_id: str, width: int, overlay: bool) -> Optional[Tuple[bytes, int, float]]:
        """(jpeg bytes, frame sequence, capture time) for a camera's newest frame, or None."""
        import cv2

        frame, seq, captured = self.engine.get_frame(camera_id)
        if frame is None:
            return None
        width = max(MIN_WIDTH, min(MAX_WIDTH, int(width)))
        overlay_data = self.engine.get_overlays(camera_id) if overlay else None
        overlay_stamp = float(overlay_data.get("timestamp", 0.0)) if overlay_data else 0.0
        key = (camera_id, width, bool(overlay))
        with self._cache_lock:
            cached = self._cache.get(key)
            if cached and cached[0] == seq and cached[1] == overlay_stamp:
                return cached[2], seq, captured          # several viewers share one encode

        height, native_width = frame.shape[:2]
        scale = min(1.0, width / float(native_width))
        if scale < 1.0:
            image = cv2.resize(frame, (max(1, int(native_width * scale)), max(1, int(height * scale))),
                               interpolation=cv2.INTER_AREA)
        else:
            image = frame.copy() if overlay_data else frame      # never draw on the engine's frame
        if overlay_data:
            draw_overlays(image, overlay_data, scale)
        ok, encoded = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, self.jpeg_quality])
        if not ok:
            return None
        data = encoded.tobytes()
        with self._cache_lock:
            if len(self._cache) > 256:
                self._cache.clear()
            self._cache[key] = (seq, overlay_stamp, data)
        self.frames_served += 1
        return data, seq, captured

    # ------------------------------------------------------------------

    def _handler_class(self):
        bridge = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *_args):               # keep the desktop log quiet
                return

            def _authorised(self) -> bool:
                supplied = self.headers.get(TOKEN_HEADER, "")
                return hmac.compare_digest(supplied.encode("utf-8"), bridge.token.encode("utf-8"))

            def _send(self, status: int, body: bytes, content_type: str, extra: Optional[Dict[str, str]] = None):
                self.send_response(status)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                for key, value in (extra or {}).items():
                    self.send_header(key, value)
                self.end_headers()
                self.wfile.write(body)

            def _json(self, status: int, payload: Dict[str, Any]):
                self._send(status, json.dumps(payload, default=str).encode("utf-8"), "application/json")

            def _handle(self, method: str):
                if not self._authorised():
                    return self._json(403, {"error": "forbidden"})
                parts = urlsplit(self.path)
                query = parse_qs(parts.query)
                try:
                    if method == "GET" and parts.path == "/status":
                        return self._json(200, bridge.status())
                    if method == "GET" and parts.path.startswith("/frame/"):
                        camera_id = unquote(parts.path[len("/frame/"):])
                        width = int(query.get("w", ["480"])[0])
                        overlay = query.get("overlay", ["1"])[0] not in ("0", "false")
                        result = bridge.frame(camera_id, width, overlay)
                        if result is None:
                            return self._json(404, {"error": "no_frame"})
                        data, seq, captured = result
                        return self._send(200, data, "image/jpeg",
                                          {"X-Frame-Seq": str(seq), "X-Frame-Time": f"{captured:.3f}"})
                    if method == "POST" and parts.path == "/reload":
                        changed = bridge.engine.reload_cameras(force=True)
                        return self._json(200, {"reloaded": bool(changed)})
                    return self._json(404, {"error": "not_found"})
                except Exception as e:
                    logger.debug(f"Live bridge request failed: {e}")
                    return self._json(500, {"error": "internal"})

            def do_GET(self):
                self._handle("GET")

            def do_POST(self):
                length = int(self.headers.get("Content-Length") or 0)
                if length:
                    self.rfile.read(min(length, 65536))
                self._handle("POST")

        return Handler
