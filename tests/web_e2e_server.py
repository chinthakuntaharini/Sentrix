"""
The complete Sentrix website on a local port, fed entirely with test fixtures,
for the browser tests in tests/test_web_e2e.py.

    python -m tests.web_e2e_server [port]

Nothing here talks to AWS, opens a camera, or touches ~/.Sentrix or the system
keychain: the database is the in-memory stand-in from tests/web_fixtures.py, the
"desktop engine" behind the live bridge draws synthetic test frames, and the
local history is produced by the scripted detector from tests/helpers.py.

Besides the real application routes the script serves a few POST /__test__/...
switches with which a test can break things on purpose (database outage, engine
stopped, access token set, ...). Those switches exist only in this script.
"""

import copy
import logging
import os
import shutil
import socket
import sys
import threading
import time

import cv2
from flask import jsonify, request

from tests.helpers import (FakeColorClassifier, FakeDetector, FakeOCRReader, Workspace, drive_vehicle,
                           make_frame)
from tests.test_web_api import load_web_app
from tests.web_fixtures import LEGACY_DETECTIONS, FakeWebDynamo, _det

# Text that would run as script if any page inserted it as HTML
HOSTILE_MAKE = '<img src=x onerror="window.__xss=1">'
HOSTILE_MODEL = "<script>window.__xss=1</script>"
HOSTILE_CAMERA = '"><svg onload="window.__xss=1">'

CAMERAS = [
    {"name": "Gate 1", "source": "0", "role": "entry", "location": "Front gate",
     "zone": {"type": "line", "points": [[0.1, 0.6], [0.9, 0.6]], "direction": "any"}},
    {"name": "Exit Gate", "source": "1", "role": "exit", "location": "Rear gate"},
    {"name": "North Road", "source": "2", "role": "observation"},
    {"name": "Parking Area", "source": "3", "role": "parking"},
    {"name": "Dead", "source": "rtsp://viewer:hunter2@10.0.0.9:554/ch1", "role": "observation"},
    {"name": "Spare", "source": "5", "role": "observation", "enabled": False},
] + [{"name": f"Camera {n:02d}", "source": str(n), "role": "observation"} for n in range(7, 21)]


def build_detections():
    """The 12 fixture detections plus enough further vehicles to need a second page."""
    records = copy.deepcopy(LEGACY_DETECTIONS)
    cameras = ["Gate 1", "Exit Gate", "North Road", "Parking Area"]
    for n in range(1, 31):
        day = 5 + (n % 7)
        records.append(_det(f"x{n:02d}", f"2026-10-{day:02d}T{6 + n % 12:02d}:{n:02d}:00+00:00",
                            f"DL{n % 9 + 1}CAB{1000 + n}", "car" if n % 3 else "suv",
                            "Hyundai" if n % 2 else None, "Creta" if n % 2 else None,
                            "grey" if n % 4 else None, cameras[n % 4], f"0.{70 + n % 25}"))
    records.append(_det("xss1", "2026-10-12T02:00:00+00:00", "XS55XS5555", "car",
                        HOSTILE_MAKE, HOSTILE_MODEL, "black", HOSTILE_CAMERA, "0.90"))
    return records


class SimulatedEngine:
    """Stands in for the desktop engine behind the live bridge: synthetic frames, no AI."""

    def __init__(self, registry):
        self.registry = registry
        self.reloads = 0

    def _box(self, camera_id):
        step = int(time.time() * 5)
        x = 30 + (step * 14 + sum(map(ord, camera_id)) * 7) % 440
        return step, (x, 130, x + 150, 220)

    def get_frame(self, camera_id):
        cam = self.registry.get(camera_id)
        if cam is None or not cam.enabled or cam.name == "Dead":
            return None, -1, 0.0
        step, box = self._box(camera_id)
        frame = make_frame([(*box, "red")])
        cv2.putText(frame, f"TEST PATTERN - {cam.name}", (16, 30), cv2.FONT_HERSHEY_SIMPLEX, 0.7,
                    (200, 200, 200), 2, cv2.LINE_AA)
        return frame, step, time.time()

    def get_overlays(self, camera_id):
        _step, box = self._box(camera_id)
        return {"timestamp": time.time(), "frame_size": (640, 360), "items": [
            {"bbox": list(box), "track_id": 3, "vehicle_type": "car", "plate": "TS 09 AB 1234",
             "plate_reliable": True, "state": "confirmed"}]}

    def camera_status(self, camera_id):
        cam = self.registry.get(camera_id)
        if cam is None:
            return {"status": "unassigned", "message": "", "name": ""}
        info = {"name": cam.name, "role": cam.role, "status": "disabled", "message": "", "fps": 0.0,
                "ai_fps": 0.0, "last_frame_time": 0.0, "reconnects": 0, "last_plate": "", "last_plate_time": 0.0}
        if not cam.enabled:
            return info
        if cam.name == "Dead":
            info.update(status="offline", message="Cannot reach 10.0.0.9:554 (timed out)")
            return info
        info.update(status="online", fps=12.5, ai_fps=2.0, last_frame_time=time.time(),
                    last_plate="TS 09 AB 1234", last_plate_time=time.time())
        return info

    def get_stats(self):
        cameras = self.registry.list()
        enabled = [c for c in cameras if c.enabled]
        return {"cameras_configured": len(cameras), "cameras_enabled": len(enabled),
                "cameras_online": sum(1 for c in enabled if c.name != "Dead"), "ai_fps_total": 2.0,
                "inference_ms": 30.0, "load_factor": 1.0, "cpu_percent": 20.0, "memory_percent": 50.0}

    def reload_cameras(self, force=False):
        self.reloads += 1
        self.registry.reload_if_changed()
        return True


class Site:
    """The application wired to fixtures, with switches for the tests."""

    def __init__(self):
        from multicam.camera_config import CameraConfig, CameraRegistry, MemorySecretStore
        from multicam.engine import PipelineComponents
        from web.camera_gateway import CameraGateway
        from web.local_history import LocalHistory

        self.web = load_web_app()
        self.home = self.web.DATA_DIR
        self.registry = CameraRegistry(self.home / "cameras.json", secrets=MemorySecretStore())
        gateway = CameraGateway(self.home, enabled=True)
        gateway._registry = self.registry
        self.web.cameras = gateway
        self.engine = SimulatedEngine(self.registry)
        self.bridge = None

        # A small local history: one plated vehicle through an entry line and past a second
        # camera, then a look-alike vehicle whose plate could not be read.
        self.ws = Workspace()
        detector, ocr = FakeDetector(), FakeOCRReader("TS09AB1234", 0.9)
        gate = self.ws.add_camera("Gate 1", role="entry",
                                  zone={"type": "line", "points": [[0.0, 0.6], [1.0, 0.6]], "direction": "any"})
        road = self.ws.add_camera("North Road")
        engine = self.ws.engine(PipelineComponents(vehicle_detector=detector, ocr_reader=ocr,
                                                   color_classifier=FakeColorClassifier()))
        start = time.time() - 3 * 3600
        end = drive_vehicle(engine, detector, gate.camera_id, start=start)
        end = drive_vehicle(engine, detector, road.camera_id, start=end + 120)
        ocr.next = None
        end = drive_vehicle(engine, detector, gate.camera_id, start=end + 600, colour="blue")
        drive_vehicle(engine, detector, road.camera_id, start=end + 60, colour="blue")
        engine.stop()
        self.ws.store.close()
        history = LocalHistory(self.ws.dir, enabled=True)
        history.db_path = self.ws.dir / "history.db"
        history.evidence_dir = self.ws.dir / "evidence"
        self.web.local_history = history

        self.reset()

    # -- switches -------------------------------------------------------

    def reset(self):
        from multicam.camera_config import CameraConfig
        web = self.web
        current = [(c.name, c.source, c.enabled, c.zone, c.tile_index) for c in self.registry.list()]
        wanted = [(c.name, c.source, c.enabled, c.zone, c.tile_index)
                  for c in (CameraConfig(**spec) for spec in CAMERAS)]
        if [c[:1] + c[2:] for c in current] != [c[:1] + c[2:] for c in wanted] or len(current) != len(wanted):
            for cam in self.registry.list():
                self.registry.remove(cam.camera_id)
            for spec in CAMERAS:
                self.registry.add(CameraConfig(**spec))
        self.db = FakeWebDynamo(detections=build_detections())
        web.db_manager = self.db
        web.policy.token = ""
        web.policy._failures.clear()
        web.policy.__dict__.pop("is_local_request", None)
        web.local_history.enabled = True
        web._version_cache.update(stamp=0.0, value="")
        web.invalidate_data_cache()
        web.invalidate_watchlist_cache()
        self.set_engine(True)

    def set_engine(self, running: bool):
        from multicam.live_bridge import LiveBridge
        if running and self.bridge is None:
            self.bridge = LiveBridge(self.engine, self.home / "live")
            self.bridge.start()
        elif not running and self.bridge is not None:
            self.bridge.stop()
            self.bridge = None
        with self.web.cameras._lock:
            self.web.cameras._status_cache = (0.0, None)

    def register(self):
        app, web = self.web.app, self.web

        def body():
            return request.get_json(silent=True) or {}

        @app.route("/__test__/reset", methods=["POST"])
        def _reset():
            self.reset()
            return jsonify(ok=True)

        @app.route("/__test__/db", methods=["POST"])
        def _db():
            self.db.fail = bool(body().get("fail"))
            web.invalidate_data_cache()
            web.invalidate_watchlist_cache()
            return jsonify(ok=True)

        @app.route("/__test__/local-history", methods=["POST"])
        def _local_history():
            web.local_history.enabled = bool(body().get("enabled"))
            web.invalidate_data_cache()
            return jsonify(ok=True)

        @app.route("/__test__/engine", methods=["POST"])
        def _engine():
            self.set_engine(bool(body().get("running")))
            return jsonify(ok=True)

        @app.route("/__test__/detection", methods=["POST"])
        def _detection():
            data = body()
            record = _det(data.get("id") or f"live-{time.time():.3f}",
                          time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime()),
                          data.get("plate", "TS09ZZ9999"), data.get("type", "car"), data.get("make"),
                          data.get("model"), data.get("color"), data.get("camera", "Gate 1"), "0.93",
                          bool(data.get("watchlist_hit")))
            self.db.detections.append(record)
            web.invalidate_data_cache()
            return jsonify(ok=True, id=record["detection_id"])

        @app.route("/__test__/token", methods=["POST"])
        def _token():
            web.policy.token = str(body().get("value") or "")
            web.policy._failures.clear()
            return jsonify(ok=True)

        @app.route("/__test__/local", methods=["POST"])
        def _local():
            # Pretend the browser is (not) on the monitoring computer
            if body().get("value", True):
                web.policy.__dict__.pop("is_local_request", None)
            else:
                web.policy.is_local_request = lambda: False
            return jsonify(ok=True)

        @app.route("/__test__/version", methods=["POST"])
        def _version():
            # As if a static file had been changed by an update of the application
            web._version_cache.update(stamp=time.time() + 3600, value=str(body().get("value") or "e2eversion01"))
            return jsonify(ok=True, version=web.asset_version())

        @app.route("/__test__/shutdown", methods=["POST"])
        def _shutdown():
            # Leave nothing behind (temporary folders), then end the process
            def stop():
                time.sleep(0.2)
                self.close()
                shutil.rmtree(self.home, ignore_errors=True)
                os._exit(0)
            threading.Thread(target=stop, daemon=True).start()
            return jsonify(ok=True)

        @app.route("/__test__/state")
        def _state():
            secrets = self.registry.secrets
            return jsonify(watchlist=self.db.watchlist, reloads=self.engine.reloads,
                           cameras=[{"name": c.name, "source": c.source, "enabled": c.enabled, "zone": c.zone,
                                     "tile_index": c.tile_index, "has_password": secrets.has(c.camera_id)}
                                    for c in self.registry.list()])

    def close(self):
        self.set_engine(False)
        store = self.web.local_history._store
        if store is not None:
            store.close()
        self.ws.cleanup()


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def main() -> None:
    port = int(sys.argv[1]) if len(sys.argv) > 1 else free_port()
    logging.getLogger("werkzeug").setLevel(logging.ERROR)
    site = Site()
    site.register()
    print(f"READY {port}", flush=True)
    try:
        site.web.app.run(host="127.0.0.1", port=port, threaded=True, use_reloader=False, debug=False)
    finally:
        site.close()


if __name__ == "__main__":
    main()
