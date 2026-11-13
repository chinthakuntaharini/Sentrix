"""
Site map tests: routes, journeys and speed alarms (multicam/site_map.py), the
store, the read-only website endpoints, and the desktop Site Map window and
speed monitor (headless Qt).
"""

import os
import shutil
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from multicam.site_map import (MapError, SiteMapStore, analyse, build_journeys, demo_sightings,  # noqa: E402
                               image_kind, match_sightings, records_from_observations, shortest_routes)

T0 = datetime(2026, 10, 28, 8, 0, 0, tzinfo=timezone.utc)
PNG_1PX = (b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4"
           b"\x89\x00\x00\x00\rIDATx\x9cc\xf8\x0f\x00\x00\x01\x01\x00\x05\x18\xd8N\x00\x00\x00\x00IEND\xaeB`\x82")


def stamp(minutes: float) -> str:
    return (T0 + timedelta(minutes=minutes)).isoformat()


def record(det, plate, camera_id, minutes, left_minutes=None, name=""):
    return {"detection_id": det, "plate_number": plate, "camera_id": camera_id, "camera_source": name,
            "timestamp": stamp(minutes), "last_seen": stamp(left_minutes if left_minutes is not None else minutes)}


class Site:
    """Gate --1 km-- Hostel --500 m-- Sports, plus an unconnected Library."""

    def __init__(self, folder: Path):
        self.store = SiteMapStore(folder)
        self.store.set_image(PNG_1PX)
        self.gate = self.store.add_point({"name": "Gate", "x": 0.1, "y": 0.1, "camera_id": "cam_gate",
                                          "camera_name": "Gate Cam"})["point_id"]
        self.hostel = self.store.add_point({"name": "Hostel", "x": 0.5, "y": 0.5, "camera_id": "cam_hostel"})["point_id"]
        self.sports = self.store.add_point({"name": "Sports", "x": 0.9, "y": 0.5, "camera_id": "cam_sports"})["point_id"]
        self.library = self.store.add_point({"name": "Library", "x": 0.9, "y": 0.9, "camera_id": "cam_lib"})["point_id"]
        self.store.add_path({"from": self.gate, "to": self.hostel, "distance_m": 1000,
                             "waypoints": [[0.3, 0.1]]})
        self.store.add_path({"from": self.sports, "to": self.hostel, "distance_m": 500})

    def analyse(self, records):
        data = self.store.load()
        return analyse(data, match_sightings(records, data["points"]))


class LogicTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp(prefix="sentrix_map_"))
        self.site = Site(self.folder)

    def tearDown(self):
        shutil.rmtree(self.folder, ignore_errors=True)

    def test_routes_follow_the_drawn_paths(self):
        data = self.site.store.load()
        routes = shortest_routes(data["points"], data["paths"])
        route = routes[self.site.gate][self.site.sports]
        self.assertEqual(route["distance_m"], 1500)
        self.assertEqual(route["points"], [self.site.gate, self.site.hostel, self.site.sports])
        self.assertNotIn(self.site.library, routes[self.site.gate])

    def test_one_km_at_20_kmh_needs_three_minutes(self):
        result = self.site.analyse([
            record("a1", "TS09AB1234", "cam_gate", 0), record("a2", "TS09AB1234", "cam_hostel", 2),      # 30 km/h
            record("b1", "KA05MB9102", "cam_gate", 0), record("b2", "KA05MB9102", "cam_hostel", 4),      # 15 km/h
            record("c1", "MH12DE1433", "cam_gate", 0), record("c2", "MH12DE1433", "cam_hostel", 3),      # exactly 20
        ])
        alarms = result["alarms"]
        self.assertEqual([a["plate"] for a in alarms], ["TS09AB1234"])
        alarm = alarms[0]
        self.assertEqual((alarm["distance_m"], alarm["seconds"], alarm["min_seconds"], alarm["speed_kmh"]),
                         (1000, 120, 180, 30.0))
        self.assertEqual((alarm["from_name"], alarm["to_name"]), ("Gate", "Hostel"))
        self.assertFalse(alarm["acknowledged"])

    def test_time_is_counted_from_leaving_the_first_camera(self):
        # Seen at the gate from 0 to 2 min, at the hostel at 4 min: 2 minutes for 1 km is too fast
        result = self.site.analyse([record("a1", "TS09AB1234", "cam_gate", 0, 2),
                                    record("a2", "TS09AB1234", "cam_hostel", 4)])
        self.assertEqual(len(result["alarms"]), 1)
        self.assertEqual(result["alarms"][0]["seconds"], 120)

    def test_route_through_a_missed_camera(self):
        # Gate -> Sports is 1.5 km through the Hostel; 4 minutes is 22.5 km/h
        result = self.site.analyse([record("a1", "AP28CK4410", "cam_gate", 0),
                                    record("a2", "AP28CK4410", "cam_sports", 4)])
        hop = result["journeys"]["AP28CK4410"]["trips"][0]["hops"][0]
        self.assertEqual(hop["route_points"], [self.site.gate, self.site.hostel, self.site.sports])
        self.assertTrue(hop["overspeed"])
        self.assertEqual(hop["speed_kmh"], 22.5)

    def test_unconnected_points_and_trips(self):
        result = self.site.analyse([
            record("a1", "TG07EZ0099", "cam_gate", 0), record("a2", "TG07EZ0099", "cam_lib", 1),
            record("a3", "TG07EZ0099", "cam_gate", 300), record("a4", "TG07EZ0099", "cam_gate", 301),
        ])
        journey = result["journeys"]["TG07EZ0099"]
        self.assertEqual(len(journey["trips"]), 2)                       # five hours apart: two trips
        self.assertEqual(journey["trips"][0]["hops"][0]["status"], "no_path")
        self.assertEqual(len(journey["trips"][1]["stops"]), 1)           # the gate twice is one stop
        self.assertEqual(result["alarms"], [])

    def test_records_match_by_camera_name_too(self):
        data = self.site.store.load()
        sightings = match_sightings([{"detection_id": "x", "plate_number": "No plate", "camera_source": "Gate Cam",
                                      "timestamp": stamp(0)},
                                     {"detection_id": "y", "plate_number": "DL3CAB8821", "camera_source": "gate cam",
                                      "timestamp": stamp(0)}], data["points"])
        self.assertEqual([(s["plate_norm"], s["point_name"]) for s in sightings], [("DL3CAB8821", "Gate")])

    def test_acknowledged_alarms_stay_acknowledged(self):
        records = [record("a1", "TS09AB1234", "cam_gate", 0), record("a2", "TS09AB1234", "cam_hostel", 2)]
        alarm_id = self.site.analyse(records)["alarms"][0]["alarm_id"]
        self.assertEqual(self.site.store.acknowledge([alarm_id, "not-an-id"]), 1)
        self.assertTrue(self.site.analyse(records)["alarms"][0]["acknowledged"])

    def test_speed_limit_setting(self):
        records = [record("a1", "TS09AB1234", "cam_gate", 0), record("a2", "TS09AB1234", "cam_hostel", 2)]
        self.site.store.update_settings({"speed_limit_kmh": 40})
        self.assertEqual(self.site.analyse(records)["alarms"], [])
        with self.assertRaises(MapError):
            self.site.store.update_settings({"speed_limit_kmh": 0})

    def test_history_rows(self):
        rows = [{"observation_id": "o1", "plate_display": "TS 09 AB 1234", "plate_reliable": 1, "camera_id": "c",
                 "camera_name": "Gate", "timestamp": stamp(0), "last_seen": stamp(1)},
                {"observation_id": "o2", "plate_display": None, "plate_norm": None, "camera_id": "c",
                 "timestamp": stamp(0)}]
        self.assertEqual([r["detection_id"] for r in records_from_observations(rows)], ["o1"])

    def test_demo_sightings_drive_the_drawn_paths(self):
        data = self.site.store.load()
        sightings = demo_sightings(data["points"], data["paths"], now=T0)
        self.assertTrue(sightings and all(s["is_demo"] for s in sightings))
        self.assertTrue(analyse(data, sightings)["alarms"])              # some samples drive too fast


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp(prefix="sentrix_map_"))
        self.store = SiteMapStore(self.folder)

    def tearDown(self):
        shutil.rmtree(self.folder, ignore_errors=True)

    def test_only_pictures_are_accepted(self):
        self.assertEqual(image_kind(PNG_1PX), ("png", "image/png"))
        for payload in (b"", b"<svg xmlns='http://www.w3.org/2000/svg'/>", b"GIF8"):
            with self.assertRaises(MapError):
                self.store.set_image(payload)
        self.store.set_image(PNG_1PX)
        path, mime = self.store.image_file()
        self.assertEqual((path.read_bytes(), mime), (PNG_1PX, "image/png"))
        first = path.name
        self.store.set_image(PNG_1PX)
        self.assertFalse((self.folder / "site_map" / first).exists())    # the replaced picture is removed

    def test_points_and_paths_are_validated(self):
        gate = self.store.add_point({"name": "Gate", "x": 0.2, "y": 0.2})
        with self.assertRaises(MapError) as caught:
            self.store.add_point({"name": " gate ", "x": 0.5, "y": 0.5})
        self.assertIn("name", caught.exception.fields)
        with self.assertRaises(MapError):
            self.store.add_point({"name": "Out", "x": 1.5, "y": 0.5})
        hostel = self.store.add_point({"name": "Hostel", "x": 0.6, "y": 0.6})
        for body in ({"from": gate["point_id"], "to": gate["point_id"], "distance_m": 10},
                     {"from": gate["point_id"], "to": hostel["point_id"], "distance_m": 0},
                     {"from": gate["point_id"], "to": "pt_missing", "distance_m": 10}):
            with self.assertRaises(MapError):
                self.store.add_path(body)
        self.store.add_path({"from": gate["point_id"], "to": hostel["point_id"], "distance_m": 750})
        with self.assertRaises(MapError) as caught:
            self.store.add_path({"from": hostel["point_id"], "to": gate["point_id"], "distance_m": 10})
        self.assertEqual(caught.exception.code, "duplicate")
        self.assertEqual(self.store.delete_point(gate["point_id"]), 1)   # its path goes with it
        self.assertEqual(self.store.load()["paths"], [])

    def test_saved_for_other_processes(self):
        self.store.add_point({"name": "Gate", "x": 0.2, "y": 0.2})
        self.assertEqual([p["name"] for p in SiteMapStore(self.folder).load()["points"]], ["Gate"])


class WebMapApiTests(unittest.TestCase):
    """The website shows the map, history by location and journeys; it cannot change the map."""

    def setUp(self):
        from tests.test_web_api import LOCAL, load_web_app
        from tests.web_fixtures import FakeWebDynamo
        self.web = load_web_app()
        self.folder = Path(tempfile.mkdtemp(prefix="sentrix_map_"))
        self.site = Site(self.folder)
        self.saved = (self.web.site_map, self.web.db_manager)
        self.web.site_map = self.site.store
        self.web.db_manager = FakeWebDynamo(detections=[
            record("a1", "TS09AB1234", "cam_gate", 0), record("a2", "TS09AB1234", "cam_hostel", 2),
            record("b1", "KA05MB9102", "cam_hostel", 10)] + [
            record(f"pad{i}", "RJ14CA7744", "cam_other", 100 + i) for i in range(10)])
        self.web.policy.token = ""
        self.web.invalidate_data_cache()
        self.client = self.web.app.test_client()
        self.env = LOCAL

    def tearDown(self):
        self.web.site_map, self.web.db_manager = self.saved
        self.web.invalidate_data_cache()
        shutil.rmtree(self.folder, ignore_errors=True)

    def get(self, url):
        return self.client.get(url, environ_base=self.env)

    def test_map_and_picture(self):
        body = self.get("/api/map").get_json()
        self.assertTrue(body["configured"])
        self.assertEqual([p["name"] for p in body["points"]], ["Gate", "Hostel", "Sports", "Library"])
        picture = self.get(body["image"]["url"])
        self.assertEqual((picture.status_code, picture.mimetype, picture.data), (200, "image/png", PNG_1PX))

    def test_map_cannot_be_changed_from_the_website(self):
        for method, url in (("post", "/api/map/image"), ("post", "/api/map/points"), ("delete", "/api/map"),
                            ("put", f"/api/map/points/{self.site.gate}"), ("post", "/api/map/paths"),
                            ("put", "/api/map/settings")):
            response = getattr(self.client, method)(url, json={"name": "X"}, environ_base=self.env)
            self.assertIn(response.status_code, (404, 405), f"{method} {url}")
        self.assertEqual(len(self.site.store.load()["points"]), 4)

    def test_history_by_location(self):
        locations = {l["name"]: l for l in self.get("/api/map/locations?demo=0").get_json()["locations"]}
        self.assertEqual((locations["Hostel"]["sightings"], locations["Hostel"]["vehicles"]), (2, 2))
        self.assertEqual(locations["Hostel"]["last_plate"], "KA05MB9102")
        self.assertEqual(locations["Sports"]["sightings"], 0)
        at_gate = self.get(f"/api/map/sightings?demo=0&point={self.site.gate}").get_json()
        self.assertEqual([(s["plate"], s["location"]) for s in at_gate["sightings"]], [("TS09AB1234", "Gate")])
        newest_first = self.get("/api/map/sightings?demo=0").get_json()["sightings"]
        self.assertEqual([s["plate"] for s in newest_first], ["KA05MB9102", "TS09AB1234", "TS09AB1234"])

    def test_journeys_and_alarms(self):
        vehicles = self.get("/api/map/journeys?demo=0").get_json()["vehicles"]
        self.assertEqual({v["plate_norm"] for v in vehicles}, {"TS09AB1234", "KA05MB9102"})
        journey = self.get("/api/map/journeys?demo=0&plate=ts09ab1234").get_json()["journey"]
        self.assertEqual(journey["trips"][0]["hops"][0]["speed_kmh"], 30.0)
        alarms = self.get("/api/map/alarms?demo=0").get_json()
        self.assertEqual((alarms["open_count"], alarms["alarms"][0]["plate"]), (1, "TS09AB1234"))
        demo = self.get("/api/map/alarms?demo=1").get_json()
        self.assertTrue(demo["demo"] and all(a["is_demo"] for a in demo["alarms"]))


class DesktopSiteMapTests(unittest.TestCase):
    """The Site Map window and the speed monitor, headless."""

    @classmethod
    def setUpClass(cls):
        from PyQt6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from multicam.camera_config import CameraRegistry, MemorySecretStore
        self.folder = Path(tempfile.mkdtemp(prefix="sentrix_map_"))
        self.registry = CameraRegistry(self.folder / "cameras.json", secrets=MemorySecretStore())
        self.store = SiteMapStore(self.folder)
        self.rows = []
        history = self

        class FakeHistory:
            def recent_observations(self, limit, reliable_plates_only=False):
                return list(reversed(history.rows))[:limit]
        self.history = FakeHistory()

    def tearDown(self):
        shutil.rmtree(self.folder, ignore_errors=True)

    def pump(self, seconds=0.05):
        deadline = time.time() + seconds
        while time.time() < deadline:
            self.app.processEvents()
            time.sleep(0.005)

    def observe(self, obs_id, plate, camera, minutes):
        self.rows.append({"observation_id": obs_id, "plate_display": plate, "plate_reliable": 1,
                          "camera_id": camera.camera_id, "camera_name": camera.name,
                          "timestamp": stamp(minutes), "last_seen": stamp(minutes)})

    def test_build_a_map_and_replay_an_alarm(self):
        from PyQt6.QtGui import QColor, QPixmap
        from desktop.speed_monitor import SpeedMonitor
        from desktop.widgets.site_map_window import SiteMapWindow
        from multicam.camera_config import CameraConfig

        picture = QPixmap(400, 300)
        picture.fill(QColor("#335533"))
        picture_path = self.folder / "plan.png"
        picture.save(str(picture_path))
        self.store.set_image(picture_path.read_bytes())

        monitor = SpeedMonitor(self.store, self.history, self.registry)
        raised = []
        monitor.alarms_raised.connect(raised.append)
        window = SiteMapWindow(self.store, monitor, self.registry, {})
        window.show()
        self.pump()
        self.assertEqual(window.stack.currentIndex(), 1)                # the map is shown

        gate_cam = self.registry.add(CameraConfig(name="Gate", source="0"))
        hostel_cam = self.registry.add(CameraConfig(name="Hostel", source="1"))
        gate = self.store.add_point({"name": "Gate", "x": 0.1, "y": 0.2, "camera_id": gate_cam.camera_id})
        hostel = self.store.add_point({"name": "Hostel", "x": 0.8, "y": 0.7, "camera_id": hostel_cam.camera_id})
        self.store.add_path({"from": gate["point_id"], "to": hostel["point_id"], "distance_m": 1000,
                             "waypoints": [[0.5, 0.2]]})
        window._changed()
        self.assertEqual(set(window.canvas.markers), {gate["point_id"], hostel["point_id"]})
        self.assertEqual(window.path_table.rowCount(), 1)
        self.assertEqual(window.path_table.item(0, 3).text(), "3 min 0 s")   # 1 km at 20 km/h

        # The first refresh only counts what is already there; a new fast trip raises an alarm
        self.observe("o1", "TS 09 AB 1234", gate_cam, 0)
        self.observe("o2", "TS 09 AB 1234", hostel_cam, 2)
        monitor.on_observation({"plate_number": "TS 09 AB 1234", "result_status": "final"})
        self.pump(0.6)
        self.assertEqual(len(raised), 1)
        self.assertEqual(raised[0][0]["speed_kmh"], 30.0)
        self.assertEqual(window.alarm_table.rowCount(), 1)

        # History by location
        window.location_combo.setCurrentIndex(window.location_combo.findData(hostel["point_id"]))
        self.assertEqual(window.history_table.rowCount(), 1)
        self.assertIn("1 sighting(s) of 1 vehicle(s) at Hostel", window.history_summary.text())

        # Replay: the vehicle moves along the drawn path, the hop is flagged
        window.alarm_table.selectRow(0)
        window._replay_alarm()
        self.assertIsNotNone(window.replay)
        self.assertIn("OVER THE 20 km/h LIMIT", window.hop_list.item(0).text())
        window._seek(60)                                                   # half way
        self.assertTrue(window.canvas._replay)
        window._seek(window.replay["duration"])

        monitor.acknowledge([raised[0][0]["alarm_id"]])
        self.assertEqual(monitor.open_alarms(), [])
        window.close()

    def test_new_point_can_create_its_camera(self):
        from desktop.speed_monitor import SpeedMonitor
        from desktop.widgets.site_map_window import SiteMapWindow
        self.store.set_image(PNG_1PX)
        window = SiteMapWindow(self.store, SpeedMonitor(self.store, self.history, self.registry), self.registry, {})
        camera, created = window._camera_for({"camera": ("source", "rtsp://user@10.0.0.5/stream", "secret")}, "Gate")
        self.assertTrue(created)
        cam = self.registry.get(camera["camera_id"])
        self.assertEqual((cam.name, cam.location, cam.source), ("Gate", "Gate", "rtsp://user@10.0.0.5/stream"))
        camera2, _ = window._camera_for({"camera": ("device", {"source": "0"})}, "Gate")
        self.assertEqual(self.registry.get(camera2["camera_id"]).name, "Gate (2)")
        window.close()


if __name__ == "__main__":
    unittest.main()
