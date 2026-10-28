"""
Website backend tests (Flask test client, no browser, no AWS).

`web.app` is imported once with its storage folder redirected to a temporary
directory, and its database replaced by the in-memory stand-in from
tests/web_fixtures.py. Regression tests compare the original endpoints against
tests/fixtures/web_api_legacy.json, which was recorded from the website BEFORE
the redesign.
"""

import json
import os
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

from tests.web_fixtures import FakeWebDynamo

ROOT = Path(__file__).resolve().parent.parent
GOLDEN = json.loads((ROOT / "tests" / "fixtures" / "web_api_legacy.json").read_text(encoding="utf-8"))
_ENV = {"AWS_EC2_METADATA_DISABLED": "true", "AWS_ACCESS_KEY_ID": "test", "AWS_SECRET_ACCESS_KEY": "test"}
LOCAL = {"REMOTE_ADDR": "127.0.0.1"}                 # a request made on the monitoring computer itself
REMOTE = {"REMOTE_ADDR": "192.168.1.50"}             # e.g. a phone on the same Wi-Fi

_state = {}


def load_web_app():
    """Import web.app once, with ~/.Sentrix redirected to a temp folder."""
    if "module" not in _state:
        home = Path(tempfile.mkdtemp(prefix="sentrix_web_"))
        saved = {k: os.environ.get(k) for k in _ENV}
        os.environ.update(_ENV)
        os.environ.pop("SENTRIX_WEB_TOKEN", None)
        patcher = mock.patch("desktop.settings.get_settings_path", return_value=home / "settings.json")
        patcher.start()
        sys.modules.pop("web.app", None)
        import web.app as module
        patcher.stop()
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        _state.update(module=module, home=home)
    return _state["module"]


def tearDownModule():
    home = _state.get("home")
    if home:
        shutil.rmtree(home, ignore_errors=True)


def subset(expected, actual, path="$"):
    """Problems that make `actual` NOT contain everything in `expected` (extra keys are allowed)."""
    problems = []
    if isinstance(expected, dict):
        if not isinstance(actual, dict):
            return [f"{path}: expected an object"]
        for key, value in expected.items():
            if key not in actual:
                problems.append(f"{path}.{key}: missing")
            else:
                problems += subset(value, actual[key], f"{path}.{key}")
    elif isinstance(expected, list):
        if not isinstance(actual, list) or len(actual) != len(expected):
            return [f"{path}: expected a list of {len(expected)} items"]
        for i, (e, a) in enumerate(zip(expected, actual)):
            problems += subset(e, a, f"{path}[{i}]")
    elif expected != actual:
        problems.append(f"{path}: expected {expected!r}, got {actual!r}")
    return problems


class WebTestCase(unittest.TestCase):
    def setUp(self):
        self.web = load_web_app()
        self.db = FakeWebDynamo()
        self.web.db_manager = self.db
        self.web.policy.token = ""
        self.web.invalidate_data_cache()
        self.web.invalidate_watchlist_cache()
        self.client = self.web.app.test_client()

    def fresh(self):
        self.web.invalidate_data_cache()
        self.web.invalidate_watchlist_cache()

    def get(self, url, **kwargs):
        return self.client.get(url, environ_base=kwargs.pop("env", LOCAL), **kwargs)


class LegacyCompatibilityTests(WebTestCase):
    """Every original route still answers with (at least) everything it returned before."""

    def check(self, name, response, drop=()):
        golden = GOLDEN[name]
        self.assertEqual(response.status_code, golden["status"], name)
        body = response.get_json()
        problems = subset({k: v for k, v in golden["json"].items() if k not in drop}, body)
        self.assertEqual(problems, [], f"{name} changed")

    def test_live_feed(self):
        self.check("live_feed", self.get("/api/live-feed"))

    def test_analytics(self):
        self.check("analytics", self.get("/api/analytics"))

    def test_vehicle_details(self):
        self.check("vehicle_exact", self.get("/api/vehicle/MH12DE1433"))
        self.check("vehicle_spaced", self.get("/api/vehicle/KA%2002%20MN%201826"))
        self.check("vehicle_unknown", self.get("/api/vehicle/ZZ00ZZ0000"))

    def test_known_vehicles(self):
        self.check("known_vehicles", self.get("/api/known-vehicles"))

    def test_watchlist_flow(self):
        self.check("watchlist_get", self.get("/api/watchlist"))
        self.check("watchlist_post_missing", self.client.post("/api/watchlist", json={}))
        self.check("watchlist_post", self.client.post("/api/watchlist",
                                                      json={"plate_number": "dl 3c ab 8821", "reason": "Test flag"}))
        self.check("watchlist_delete", self.client.delete("/api/watchlist?plate=dl3cab8821"))

    def test_health(self):
        self.check("health", self.get("/api/health"))

    def test_static_routes(self):
        golden = GOLDEN["static"]
        manifest = self.get("/manifest.json")
        self.assertEqual((manifest.status_code, manifest.mimetype),
                         (golden["manifest_status"], golden["manifest_type"]))
        data = json.loads(manifest.data)
        for key in ("id", "start_url", "scope", "display", "icons"):         # what installation depends on
            self.assertEqual(data[key], golden["manifest_json"][key], key)
        sw = self.get("/sw.js")
        self.assertEqual((sw.status_code, sw.mimetype), (golden["sw_status"], golden["sw_type"]))
        for header, value in golden["sw_headers"].items():
            self.assertEqual(sw.headers.get(header), value)
        index = self.get("/")
        self.assertEqual((index.status_code, index.mimetype), (golden["index_status"], golden["index_type"]))

    def test_legacy_seed_fallback_is_kept_but_flagged(self):
        self.db.detections = self.db.detections[:2]            # fewer than 10 real records
        self.fresh()
        body = self.get("/api/live-feed").get_json()
        demo = [v for v in body["vehicles"] if v["is_demo"]]
        real = [v for v in body["vehicles"] if not v["is_demo"]]
        self.assertTrue(demo and real)                         # old behaviour: topped up...
        self.assertEqual(body["demo_records"], len([r for r in body["vehicles"] if r["is_demo"]]) or body["demo_records"])
        self.assertGreater(body["demo_records"], 0)            # ...but no longer silently
        self.assertTrue(all(v["detection_id"].startswith("seed-") for v in demo))


class DataIntegrityTests(WebTestCase):
    def test_real_mode_never_contains_demo_records(self):
        self.db.detections = self.db.detections[:2]
        self.fresh()
        for url in ("/api/live-feed?demo=0", "/api/overview", "/api/records?view=detections"):
            body = self.get(url).get_json()
            self.assertEqual(body["demo_records"], 0, url)
            self.assertFalse(body["demo"], url)
        self.assertEqual(self.get("/api/live-feed?demo=0").get_json()["count"], 2)
        analytics = self.get("/api/analytics?demo=0").get_json()
        self.assertEqual(analytics["summary"]["total_detections"], 2)

    def test_empty_database_gives_empty_results_not_invented_ones(self):
        self.db.detections, self.db.watchlist = [], []
        self.fresh()
        overview = self.get("/api/overview").get_json()
        self.assertEqual(overview["summary"]["total_detections"], 0)
        self.assertEqual(overview["summary"]["unique_plates"], 0)
        self.assertIsNone(overview["summary"]["peak_hour"])              # no invented "09:00" peak
        self.assertEqual(overview["recent"], [])
        self.assertEqual(overview["database"]["state"], "connected")
        self.assertEqual(self.get("/api/watchlist?demo=0").get_json()["watchlist"], [])
        self.assertEqual(self.get("/api/records").get_json()["total"], 0)

    def test_demo_mode_is_explicit_and_pure(self):
        body = self.get("/api/live-feed?demo=1").get_json()
        self.assertTrue(body["demo"])
        self.assertEqual(body["database"]["state"], "demo")
        self.assertTrue(body["vehicles"] and all(v["is_demo"] for v in body["vehicles"]))
        self.assertNotIn("get_recent_detections_strict", self.db.calls)   # the database is not even asked
        watchlist = self.get("/api/watchlist?demo=1").get_json()
        self.assertTrue(watchlist["demo"] and all(w["is_demo"] for w in watchlist["watchlist"]))
        overview = self.get("/api/overview?demo=1").get_json()
        self.assertTrue(overview["demo"])
        self.assertEqual(overview["demo_records"], overview["summary"]["total_detections"])

    def test_demo_mode_is_read_only(self):
        response = self.client.post("/api/watchlist?demo=1", json={"plate_number": "TS09AB1234"})
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.get_json()["code"], "demo_mode")
        self.assertEqual(len(self.db.watchlist), 1)

    def test_database_outage_is_reported(self):
        self.db.fail = True
        self.fresh()
        body = self.get("/api/overview").get_json()
        self.assertEqual(body["status"], "success")
        self.assertEqual(body["database"]["state"], "unavailable")
        self.assertIn("Could not connect", body["database"]["message"])
        self.assertEqual(body["summary"]["total_detections"], 0)
        self.assertEqual(body["demo_records"], 0)                         # no demo data sneaks in
        watchlist = self.get("/api/watchlist?demo=0").get_json()
        self.assertEqual(watchlist["database"]["state"], "unavailable")
        self.assertEqual(watchlist["watchlist"], [])

    def test_outage_is_not_retried_on_every_request(self):
        self.db.fail = True
        self.fresh()
        for _ in range(5):
            self.get("/api/overview")
        self.assertEqual(self.db.calls.count("get_recent_detections_strict"), 1)

    def test_one_page_load_scans_the_table_once(self):
        for url in ("/api/overview", "/api/live-feed?demo=0", "/api/analytics?demo=0", "/api/records"):
            self.get(url)
        self.assertEqual(self.db.calls.count("get_recent_detections_strict"), 1)


class OverviewAndAnalyticsTests(WebTestCase):
    def test_overview_figures_come_from_the_records(self):
        body = self.get("/api/overview").get_json()
        summary = body["summary"]
        self.assertEqual(summary["total_detections"], 12)
        self.assertEqual(summary["unique_plates"], 6)
        self.assertEqual((summary["known_residents"], summary["visitors"]), (1, 5))
        self.assertEqual(summary["watchlist_alerts"], 2)
        self.assertEqual(len(body["recent"]), 12)
        newest = body["recent"][0]
        self.assertEqual((newest["plate_number"], newest["camera_source"]), ("RJ14CA7744", "Gate 1"))
        self.assertAlmostEqual(newest["plate_confidence"], 0.91)
        self.assertEqual([a["plate_number"] for a in body["recent_alerts"]], ["HR26DQ5511", "HR26DQ5511"])
        stamps = [r["timestamp"] for r in body["recent"]]
        self.assertEqual(stamps, sorted(stamps, reverse=True))

    def test_missing_attributes_are_flagged_rather_than_invented(self):
        truck = next(r for r in self.get("/api/overview").get_json()["recent"] if r["plate_number"] == "TS09FA4040")
        self.assertFalse(truck["has_make_model"])        # legacy placeholders "Unknown"/"Vehicle" stay...
        self.assertEqual((truck["make"], truck["model"]), ("Unknown", "Vehicle"))
        self.assertTrue(truck["has_color"])              # ...but the UI can tell they are placeholders

    def test_peak_hours_in_the_viewers_timezone(self):
        utc = self.get("/api/analytics?demo=0").get_json()
        ist = self.get("/api/analytics?demo=0&tz=330").get_json()
        self.assertEqual(utc["summary"]["peak_hour"], "03:00")
        self.assertEqual(ist["summary"]["peak_hour"], "08:00")            # 03:xx UTC is 08:xx/09:xx IST
        self.assertEqual(sum(ist["hourly_density"]["counts"]), 12)
        self.assertEqual(ist["timezone_offset_minutes"], 330)

    def test_volume_over_time_and_camera_activity(self):
        body = self.get("/api/analytics?demo=0").get_json()
        self.assertEqual([d["date"] for d in body["daily_volume"]],
                         ["2026-10-09", "2026-10-10", "2026-10-11", "2026-10-12"])
        self.assertEqual(sum(d["count"] for d in body["daily_volume"]), 12)
        cameras = {c["camera"]: c["count"] for c in body["camera_activity"]}
        self.assertEqual(cameras, {"Gate 1": 7, "Exit Gate": 2, "North Road": 2, "Parking Area": 1})
        self.assertEqual(body["camera_activity"][0]["camera"], "Gate 1")

    def test_fallback_values_of_the_original_fields_are_flagged(self):
        self.db.detections.append({"detection_id": "bare", "timestamp": "2026-10-12T13:00:00+00:00",
                                   "plate_number": "GJ01AA0001"})
        self.fresh()
        bare = self.get("/api/overview").get_json()["recent"][0]
        self.assertEqual((bare["plate_confidence"], bare["vehicle_type"], bare["camera_source"]), (0.9, "Car", "Gate-01"))
        self.assertEqual((bare["has_plate_confidence"], bare["has_vehicle_type"], bare["has_camera"]),
                         (False, False, False))
        full = self.get("/api/overview").get_json()["recent"][1]
        self.assertTrue(full["has_plate_confidence"] and full["has_vehicle_type"] and full["has_camera"])

    def test_responses_say_how_many_records_were_loaded(self):
        database = self.get("/api/overview").get_json()["database"]
        # Every stored record is loaded: there is no load limit any more.
        self.assertEqual((database["records_loaded"], database["record_limit"]), (12, None))

    def test_camera_status_is_reported_as_unknown_when_the_engine_is_not_running(self):
        cameras = self.get("/api/overview").get_json()["cameras"]
        self.assertTrue(cameras["available"])
        self.assertFalse(cameras["status_known"])
        self.assertIsNone(cameras["online"])             # not "0 online": simply not known
        self.assertIn("not running", cameras["reason"])


class RecordsTests(WebTestCase):
    def records(self, query=""):
        return self.get("/api/records" + (("?" + query) if query else "")).get_json()

    def test_vehicle_view_groups_by_plate(self):
        body = self.records()
        self.assertEqual((body["view"], body["total"]), ("vehicles", 6))
        honda = next(v for v in body["items"] if v["plate_norm"] == "MH12DE1433")
        self.assertEqual(honda["sightings"], 4)
        self.assertEqual((honda["first_seen"][:10], honda["last_seen"][:10]), ("2026-10-09", "2026-10-11"))
        self.assertEqual(honda["cameras"], ["Gate 1", "Exit Gate"])
        self.assertEqual((honda["make"], honda["model"], honda["color"]), ("Honda", "City", "white"))
        self.assertTrue(honda["is_known"])
        self.assertAlmostEqual(honda["best_confidence"], 0.95)
        flagged = next(v for v in body["items"] if v["plate_norm"] == "HR26DQ5511")
        self.assertTrue(flagged["on_watchlist"] and flagged["watchlist_hit"])

    def test_search_by_full_and_partial_plate(self):
        self.assertEqual([v["plate_norm"] for v in self.records("q=KA02MN1826")["items"]], ["KA02MN1826"])
        self.assertEqual([v["plate_norm"] for v in self.records("q=ka%2002%20mn")["items"]], ["KA02MN1826"])
        self.assertEqual({v["plate_norm"] for v in self.records("q=09FA")["items"]}, {"TS09FA4040"})
        self.assertEqual(self.records("q=ZZZZ")["total"], 0)

    def test_search_by_make_model_type_state_and_camera(self):
        self.assertEqual([v["plate_norm"] for v in self.records("q=innova")["items"]], ["KA02MN1826"])
        self.assertEqual([v["plate_norm"] for v in self.records("q=royal%20enfield")["items"]], ["RJ14CA7744"])
        self.assertEqual({v["plate_norm"] for v in self.records("type=truck")["items"]}, {"TS09FA4040"})
        self.assertEqual({v["plate_norm"] for v in self.records("state=MH")["items"]}, {"MH12DE1433"})
        self.assertEqual({v["plate_norm"] for v in self.records("q=maharashtra")["items"]}, {"MH12DE1433"})
        self.assertEqual({v["plate_norm"] for v in self.records("camera=Parking%20Area")["items"]}, {"22BH1234AA"})
        self.assertEqual({v["plate_norm"] for v in self.records("camera=north%20road")["items"]},
                         {"KA02MN1826", "HR26DQ5511"})

    def test_state_filter_accepts_the_codes_used_by_analytics(self):
        self.db.detections.append({"detection_id": "zz", "timestamp": "2026-10-12T13:00:00+00:00",
                                   "plate_number": "ZZ99ZZ9999", "vehicle_type": "car"})
        self.db.detections.append({"detection_id": "or", "timestamp": "2026-10-12T13:01:00+00:00",
                                   "plate_number": "OR02AB1234", "vehicle_type": "car"})
        self.fresh()
        self.assertEqual({v["plate_norm"] for v in self.records("state=OTH")["items"]}, {"ZZ99ZZ9999"})
        self.assertEqual({v["plate_norm"] for v in self.records("state=OD")["items"]}, {"OR02AB1234"})   # OD and OR: Odisha

    def test_unread_plates_are_not_grouped_into_a_pretend_vehicle(self):
        for i in range(3):
            self.db.detections.append({"detection_id": f"np{i}", "timestamp": f"2026-10-12T13:0{i}:00+00:00",
                                       "plate_number": "No plate", "vehicle_type": "car"})
        self.fresh()
        vehicles = self.records()
        self.assertNotIn("NOPLATE", {v["plate_norm"] for v in vehicles["items"]})
        self.assertEqual(vehicles["total"], 6)                       # the six real plates only
        rows = self.records("view=detections&page_size=100")["items"]
        self.assertEqual(sum(1 for r in rows if not r["has_plate"]), 3)   # still listed as sightings

    def test_every_stored_record_is_loaded(self):
        for i in range(450):                                    # more than the old 300-record cap
            self.db.detections.append({"detection_id": f"bulk{i}", "timestamp": f"2026-10-13T{i // 60:02d}:{i % 60:02d}:00+00:00",
                                       "plate_number": f"KA01AB{1000 + i}", "vehicle_type": "car"})
        self.fresh()
        body = self.records("view=detections&page_size=100")
        self.assertEqual(body["total"], 462)
        self.assertIsNone(body["database"]["record_limit"])

    def delete(self, body):
        return self.client.delete("/api/records", json=body, environ_base=LOCAL)

    def test_several_records_are_deleted_at_once(self):
        ids = [(d["detection_id"], d["timestamp"]) for d in self.db.detections[:3]]
        res = self.delete({"passcode": "9933", "items": [{"detection_id": i, "timestamp": t} for i, t in ids]})
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.get_json()["deleted_count"], 3)
        self.assertEqual(len(self.db.detections), 9)
        self.assertEqual(self.delete({"passcode": "1111", "items": [{"detection_id": "x"}]}).status_code, 403)
        self.assertEqual(self.delete({"passcode": "9933", "items": []}).status_code, 400)

    def test_a_vehicle_row_carries_its_detections_for_deleting(self):
        honda = next(v for v in self.records()["items"] if v["plate_norm"] == "MH12DE1433")
        self.assertEqual(len(honda["members"]), 4)
        self.delete({"passcode": "9933", "items": honda["members"]})
        self.fresh()
        self.assertNotIn("MH12DE1433", {v["plate_norm"] for v in self.records()["items"]})

    def test_uploaded_snapshot_is_served_and_described(self):
        self.db.detections.append({"detection_id": "obs_photo", "timestamp": "2026-10-12T14:00:00+00:00",
                                   "plate_number": "TG 06 BA 3838", "vehicle_type": "car",
                                   "snapshot_bucket": "b", "snapshot_key": "snapshots/2026/10/12/obs_photo.jpg",
                                   "last_seen": "2026-10-12T14:00:42+00:00", "plate_verification": "match"})
        self.db.snapshots[("b", "snapshots/2026/10/12/obs_photo.jpg")] = b"\xff\xd8JPEG"
        self.fresh()
        res = self.get("/api/detections/obs_photo/snapshot")
        self.assertEqual((res.status_code, res.mimetype, res.data), (200, "image/jpeg", b"\xff\xd8JPEG"))
        self.assertIn("private", res.headers["Cache-Control"])
        row = next(r for r in self.records("view=detections&page_size=100")["items"] if r["detection_id"] == "obs_photo")
        self.assertTrue(row["has_photo"])
        self.assertEqual((row["record_last_seen"], row["plate_verification"]), ("2026-10-12T14:00:42+00:00", "match"))
        # A record without an uploaded photo still gets a picture: its plate, drawn.
        self.assertEqual(self.get("/api/detections/d1/snapshot").mimetype, "image/svg+xml")

    def test_telangana_tg_plates_get_their_state(self):
        self.db.detections.append({"detection_id": "tg", "timestamp": "2026-10-12T13:00:00+00:00",
                                   "plate_number": "TG 06 BA 3838", "vehicle_type": "car"})
        self.fresh()
        tg = next(v for v in self.records()["items"] if v["plate_norm"] == "TG06BA3838")
        self.assertEqual((tg["state_code"], tg["state_name"]), ("TG", "Telangana"))

    def test_status_filters(self):
        self.assertEqual({v["plate_norm"] for v in self.records("status=known")["items"]}, {"MH12DE1433"})
        self.assertEqual(self.records("status=visitor")["total"], 5)
        self.assertEqual({v["plate_norm"] for v in self.records("status=watchlist")["items"]}, {"HR26DQ5511"})

    def test_sorting_and_pagination(self):
        by_plate = self.records("sort=plate_number&order=asc&page_size=5")
        plates = [v["plate_number"] for v in by_plate["items"]]
        self.assertEqual(plates, sorted(plates, key=str.lower))
        self.assertEqual((by_plate["pages"], by_plate["page"], len(by_plate["items"])), (2, 1, 5))
        second = self.records("sort=plate_number&order=asc&page_size=5&page=2")
        self.assertEqual(len(second["items"]), 1)
        self.assertEqual(self.records("page=99&page_size=5")["page"], 2)             # clamped
        busiest = self.records("sort=sightings&order=desc")["items"][0]
        self.assertEqual(busiest["plate_norm"], "MH12DE1433")
        self.assertEqual(self.records("sort=;drop%20table")["sort"], "last_seen")    # unknown key ignored

    def test_detection_view_and_facets(self):
        body = self.records("view=detections&page_size=100")
        self.assertEqual((body["view"], body["total"]), ("detections", 12))
        first = body["items"][0]
        for key in ("plate_number", "vehicle_type", "make", "model", "color", "timestamp", "camera_source",
                    "plate_confidence", "watchlist_hit", "first_seen", "last_seen", "on_watchlist"):
            self.assertIn(key, first)
        self.assertEqual(body["facets"]["cameras"], ["Exit Gate", "Gate 1", "North Road", "Parking Area"])
        self.assertEqual(body["facets"]["types"], ["car", "motorcycle", "truck"])
        self.assertIn({"code": "BH", "name": "Bharat Series (All-India)"}, body["facets"]["states"])
        gate = self.records("view=detections&camera=Exit%20Gate")
        self.assertEqual(gate["total"], 2)


class WatchlistTests(WebTestCase):
    def test_entries_show_where_the_plate_was_seen(self):
        entry = self.get("/api/watchlist?demo=0").get_json()["watchlist"][0]
        self.assertEqual(entry["plate_number"], "HR26DQ5511")
        self.assertEqual((entry["sightings"], entry["last_camera"]), (2, "North Road"))
        self.assertEqual(entry["last_seen"][:10], "2026-10-12")
        self.assertEqual(entry["reason"], "Parking restriction")

    def test_add_validates_and_rejects_duplicates(self):
        post = lambda body: self.client.post("/api/watchlist?demo=0", json=body)
        self.assertEqual(post({"plate_number": "!!"}).status_code, 400)
        self.assertEqual(post({"plate_number": "A" * 20}).get_json()["code"], "invalid_plate")
        self.assertEqual(post({"plate_number": "TS09AB1234", "reason": "x" * 300}).get_json()["code"], "invalid_reason")
        duplicate = post({"plate_number": "hr 26 dq 5511"})
        self.assertEqual((duplicate.status_code, duplicate.get_json()["code"]), (409, "duplicate"))
        self.assertEqual(len(self.db.watchlist), 1)
        ok = post({"plate_number": "ts 09 ab 1234", "reason": "Unpaid dues"})
        self.assertEqual(ok.status_code, 200)
        self.assertEqual(self.db.watchlist[-1]["plate_number"], "TS09AB1234")
        self.assertEqual(self.db.watchlist[-1]["reason"], "Unpaid dues")
        listed = self.get("/api/watchlist?demo=0").get_json()["watchlist"]         # visible immediately
        self.assertEqual({w["plate_number"] for w in listed}, {"HR26DQ5511", "TS09AB1234"})

    def test_remove_really_removes(self):
        response = self.client.delete("/api/watchlist?plate=hr%2026%20dq%205511")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["removed"], 1)
        self.assertEqual(self.db.watchlist, [])
        self.assertEqual(self.get("/api/watchlist?demo=0").get_json()["watchlist"], [])
        missing = self.client.delete("/api/watchlist?plate=HR26DQ5511")
        self.assertEqual((missing.status_code, missing.get_json()["code"]), (404, "not_found"))

    def test_remove_by_entry_id(self):
        self.assertEqual(self.client.delete("/api/watchlist?entry_id=w-1").status_code, 200)
        self.assertEqual(self.db.watchlist, [])

    def test_failures_are_reported_not_hidden(self):
        self.db.fail = True
        self.fresh()
        add = self.client.post("/api/watchlist?demo=0", json={"plate_number": "TS09AB1234"})
        self.assertEqual((add.status_code, add.get_json()["code"]), (503, "database_unavailable"))
        self.assertEqual(add.get_json()["status"], "error")
        remove = self.client.delete("/api/watchlist?plate=HR26DQ5511")
        self.assertEqual((remove.status_code, remove.get_json()["code"]), (503, "database_unavailable"))
        self.db.fail = False
        self.assertEqual(len(self.db.watchlist), 1)                               # nothing was changed


class HistoryTests(WebTestCase):
    def history(self, query):
        return self.get("/api/history?" + query).get_json()

    def test_chronological_history_from_detection_records(self):
        body = self.history("plate=mh12de1433")
        self.assertTrue(body["found"])
        self.assertEqual(body["plate_number"], "MH12DE1433")
        self.assertEqual(body["state"]["name"], "Maharashtra")
        stamps = [t["timestamp"] for t in body["timeline"]]
        self.assertEqual(stamps, sorted(stamps))
        self.assertEqual(len(body["timeline"]), 4)
        self.assertEqual([t["camera_name"] for t in body["timeline"]], ["Gate 1", "Gate 1", "Gate 1", "Exit Gate"])
        first = body["timeline"][0]
        self.assertEqual((first["kind"], first["identity"], first["source"]), ("observation", "plate_match", "detections"))
        self.assertAlmostEqual(first["ocr_confidence"], 0.91)
        self.assertIsNone(first["plate_reliable"])                 # unknown for old records: not claimed
        self.assertEqual(body["summary"]["camera_sequence"], ["Gate 1", "Exit Gate"])
        self.assertEqual(body["summary"]["observations"], 4)
        self.assertTrue(body["analysis"]["is_known"])
        self.assertEqual(body["inferred_matches"], [])
        self.assertEqual(body["sources"], {"local": False, "cloud": False, "detections": True})

    def test_spacing_does_not_matter(self):
        self.assertEqual(len(self.history("plate=KA02MN1826")["timeline"]), 2)
        self.assertEqual(len(self.history("plate=ka%2002%20mn%201826")["timeline"]), 2)

    def test_date_and_camera_filters(self):
        self.assertEqual(len(self.history("plate=MH12DE1433&camera=exit%20gate")["timeline"]), 1)
        ranged = self.history("plate=MH12DE1433&from=2026-10-10T00:00:00Z&to=2026-10-11T06:00:00Z")
        self.assertEqual([t["timestamp"][:10] for t in ranged["timeline"]], ["2026-10-10", "2026-10-11"])
        self.assertEqual(ranged["summary"]["matching_before_filters"], 4)
        self.assertEqual(ranged["cameras"], ["Exit Gate", "Gate 1"])      # filter options stay complete
        # A filter narrows the timeline, not what is known about the vehicle
        self.assertTrue(ranged["summary"]["filtered"])
        self.assertTrue(ranged["analysis"]["is_known"])
        self.assertEqual(ranged["summary"]["first_seen"][:10], "2026-10-09")
        one_camera = self.history("plate=MH12DE1433&camera=exit%20gate")
        self.assertTrue(one_camera["analysis"]["is_known"])
        self.assertFalse(self.history("plate=MH12DE1433")["summary"]["filtered"])

    def test_unknown_plate_offers_suggestions(self):
        body = self.history("plate=TS09")
        self.assertFalse(body["found"])
        self.assertEqual(body["timeline"], [])
        self.assertEqual(body["suggestions"], ["TS09FA4040"])
        self.assertEqual(self.get("/api/history?plate=").status_code, 400)

    def test_watchlist_status_in_history(self):
        summary = self.history("plate=HR26DQ5511")["summary"]
        self.assertTrue(summary["on_watchlist"])
        self.assertEqual(summary["watchlist_reason"], "Parking restriction")

    def test_cloud_copies_add_events_and_identity_state(self):
        self.db.observations = [{
            "observation_id": "obs_1", "vehicle_id": "veh_1", "camera_id": "cam_1", "camera_name": "Gate 1",
            "timestamp": "2026-10-12T08:00:00.000+00:00", "plate_norm": "TS09AB1234",
            "plate_display": "TS 09 AB 1234", "plate_raw": "TSO9AB1234", "ocr_confidence": 0.87,
            "plate_reliable": 1, "association_state": "confirmed", "association_confidence": 0.9,
            "vehicle_type": "car", "color": "red", "detection_confidence": 0.93, "evidence_id": "evd_1"}]
        self.db.events = [{"event_id": "evt_1", "vehicle_id": "veh_1", "event_type": "entry", "camera_name": "Gate 1",
                           "timestamp": "2026-10-12T08:00:02.000+00:00", "confidence": 0.82,
                           "message": "Entry: vehicle crossed the configured line", "details": {"basis": "line"}}]
        body = self.history("plate=TS09AB1234")
        self.assertEqual([t["label"] for t in body["timeline"]], ["Vehicle observed", "Entry"])
        obs, event = body["timeline"]
        self.assertEqual((obs["identity"], obs["plate_reliable"], obs["source"]), ("confirmed", True, "cloud"))
        self.assertEqual(obs["plate_raw"], "TSO9AB1234")                  # original OCR output preserved
        self.assertIsNone(obs["evidence_url"])                            # the image is not in the cloud
        self.assertTrue(obs["evidence_stored_locally"])
        self.assertEqual((event["kind"], event["event_type"], event["basis"]), ("event", "entry", "line"))
        self.assertAlmostEqual(event["confidence"], 0.82)


class LocalHistoryTests(WebTestCase):
    """The monitoring computer's own history (SQLite) as a data source for the website."""

    def setUp(self):
        super().setUp()
        from multicam.engine import PipelineComponents
        from tests.helpers import (FakeColorClassifier, FakeDetector, FakeOCRReader, Workspace, drive_vehicle)
        self.ws = Workspace()
        det, ocr = FakeDetector(), FakeOCRReader("TS09AB1234", 0.9)
        gate = self.ws.add_camera("Gate 1", role="entry",
                                  zone={"type": "line", "points": [[0.0, 0.6], [1.0, 0.6]], "direction": "any"})
        road = self.ws.add_camera("North Road")
        engine = self.ws.engine(PipelineComponents(vehicle_detector=det, ocr_reader=ocr,
                                                   color_classifier=FakeColorClassifier()))
        t = drive_vehicle(engine, det, gate.camera_id, start=1_800_000_000.0)
        t = drive_vehicle(engine, det, road.camera_id, start=t + 120)
        ocr.next = None                                               # two look-alike vehicles, no plate
        t = drive_vehicle(engine, det, gate.camera_id, start=t + 600, colour="blue")
        drive_vehicle(engine, det, road.camera_id, start=t + 60, colour="blue")
        engine.stop()
        from web.local_history import LocalHistory
        self.saved_history = self.web.local_history
        self.web.local_history = LocalHistory(self.ws.dir, enabled=True)
        # the store file is called history.db in the test workspace
        self.web.local_history.db_path = self.ws.dir / "history.db"
        self.web.local_history.evidence_dir = self.ws.dir / "evidence"

    def tearDown(self):
        store = self.web.local_history._store
        if store is not None:
            store.close()
        self.web.local_history = self.saved_history
        self.ws.cleanup()

    def test_history_from_local_store_with_events_readings_and_evidence(self):
        body = self.get("/api/history?plate=TS09AB1234").get_json()
        self.assertTrue(body["sources"]["local"])
        labels = [(t["camera_name"], t["label"]) for t in body["timeline"]]
        self.assertEqual(labels, [("Gate 1", "Vehicle first observed"), ("Gate 1", "Entry"),
                                  ("North Road", "Vehicle observed (new camera)")])
        first = body["timeline"][0]
        self.assertEqual((first["identity"], first["plate_reliable"], first["source"]), ("confirmed", True, "local"))
        self.assertEqual(first["plate_raw"], "TS09AB1234")
        self.assertTrue(first["readings"] and first["readings"][0]["text"] == "TS09AB1234")
        self.assertTrue(first["evidence_url"].startswith("/api/evidence/evd_"))
        self.assertEqual(body["summary"]["camera_sequence"], ["Gate 1", "North Road"])
        self.assertEqual(len(body["summary"]["vehicle_ids"]), 1)

        image = self.get(first["evidence_url"])
        self.assertEqual((image.status_code, image.mimetype), (200, "image/jpeg"))
        self.assertEqual(image.data[:2], b"\xff\xd8")                       # a real JPEG
        self.assertEqual(self.get("/api/evidence/evd_doesnotexist").status_code, 404)

    def test_evidence_is_not_served_to_other_devices(self):
        url = self.get("/api/history?plate=TS09AB1234").get_json()["timeline"][0]["evidence_url"]
        response = self.get(url, env=REMOTE)
        self.assertEqual((response.status_code, response.get_json()["code"]), (403, "local_only"))

    def test_local_history_is_used_when_the_cloud_is_unreachable(self):
        self.db.fail = True
        self.fresh()
        body = self.get("/api/overview").get_json()
        self.assertEqual(body["database"]["state"], "local")
        self.assertEqual(body["database"]["source"], "local")
        self.assertIn("local history", body["database"]["message"])
        self.assertEqual(body["summary"]["total_detections"], 2)            # the two plated sightings
        self.assertEqual({r["camera_source"] for r in body["recent"]}, {"Gate 1", "North Road"})
        self.assertEqual(body["summary"]["unique_plates"], 1)
        records = self.get("/api/records").get_json()
        self.assertEqual([v["plate_norm"] for v in records["items"]], ["TS09AB1234"])

    def test_the_local_database_is_opened_read_only(self):
        self.get("/api/history?plate=TS09AB1234")
        store = self.web.local_history._store
        self.assertTrue(store.read_only)
        import sqlite3
        with self.assertRaises(sqlite3.OperationalError):
            store.add_event({"event_type": "x", "category": "system"})


class AccessControlTests(WebTestCase):
    def test_existing_endpoints_stay_open_without_a_token(self):
        for url in ("/api/live-feed", "/api/analytics", "/api/known-vehicles", "/api/watchlist",
                    "/api/overview", "/api/records", "/api/history?plate=MH12DE1433", "/api/system"):
            self.assertEqual(self.get(url, env=REMOTE).status_code, 200, url)

    def test_camera_endpoints_are_local_only_without_a_token(self):
        self.assertEqual(self.get("/api/cameras").status_code, 200)
        for url in ("/api/cameras", "/api/cameras/live", "/api/cameras/cam_x/snapshot"):
            response = self.get(url, env=REMOTE)
            self.assertEqual((response.status_code, response.get_json()["code"]), (403, "local_only"), url)
        blocked = self.client.post("/api/cameras", json={"name": "X", "source": "0"}, environ_base=REMOTE)
        self.assertEqual(blocked.status_code, 403)

    def test_proxied_and_rebound_requests_are_not_treated_as_local(self):
        proxied = self.client.get("/api/cameras", environ_base=LOCAL, headers={"X-Forwarded-For": "203.0.113.9"})
        self.assertEqual(proxied.status_code, 403)
        rebound = self.client.get("/api/cameras", environ_base=LOCAL, headers={"Host": "evil.example:5000"})
        self.assertEqual(rebound.status_code, 403)                 # loopback address, foreign host name

    def test_cross_site_writes_are_rejected(self):
        response = self.client.post("/api/watchlist", json={"plate_number": "TS09AB1234"},
                                    headers={"Origin": "https://evil.example"})
        self.assertEqual((response.status_code, response.get_json()["code"]), (403, "cross_origin"))
        self.assertEqual(len(self.db.watchlist), 1)
        same = self.client.post("/api/watchlist", json={"plate_number": "TS09AB1234"},
                                headers={"Origin": "http://localhost"})
        self.assertEqual(same.status_code, 200)

    def test_token_protects_everything_and_session_cookie_signs_in(self):
        self.web.policy.token = "correct horse battery"
        for url in ("/api/live-feed", "/api/overview", "/api/records", "/api/cameras", "/api/watchlist"):
            response = self.get(url)                              # even from the local machine
            self.assertEqual((response.status_code, response.get_json()["code"]), (401, "auth_required"), url)
        self.assertEqual(self.get("/api/health").status_code, 200)                 # stays open
        self.assertEqual(self.get("/").status_code, 200)                           # the sign-in page loads

        session = self.get("/api/session").get_json()["access"]
        self.assertEqual((session["auth_required"], session["authenticated"]), (True, False))
        wrong = self.client.post("/api/session", json={"token": "guess"})
        self.assertEqual((wrong.status_code, wrong.get_json()["code"]), (401, "invalid_token"))

        ok = self.client.post("/api/session", json={"token": "correct horse battery"}, environ_base=REMOTE)
        self.assertEqual(ok.status_code, 200)
        cookie = ok.headers.get("Set-Cookie", "")
        self.assertIn("HttpOnly", cookie)
        self.assertIn("SameSite=Strict", cookie)
        self.assertNotIn("correct horse", cookie)
        # Signed in: a remote device may now use everything, cameras included
        self.assertEqual(self.get("/api/overview", env=REMOTE).status_code, 200)
        self.assertEqual(self.get("/api/cameras", env=REMOTE).status_code, 200)
        self.client.delete("/api/session")
        self.assertEqual(self.get("/api/overview", env=REMOTE).status_code, 401)

    def test_bearer_token_for_scripts(self):
        self.web.policy.token = "s3cret"
        ok = self.client.get("/api/records", headers={"Authorization": "Bearer s3cret"})
        bad = self.client.get("/api/records", headers={"Authorization": "Bearer nope"})
        self.assertEqual((ok.status_code, bad.status_code), (200, 401))

    def test_repeated_wrong_tokens_are_locked_out(self):
        self.web.policy.token = "s3cret"
        self.web.policy._failures.clear()
        for _ in range(5):
            self.client.post("/api/session", json={"token": "wrong"})
        locked = self.client.post("/api/session", json={"token": "s3cret"})
        self.assertEqual((locked.status_code, locked.get_json()["code"]), (429, "locked_out"))
        self.web.policy._failures.clear()

    def test_system_info_contains_no_secrets(self):
        self.web.settings["aws_secret_access_key"] = "SUPERSECRETKEY"
        self.web.settings["aws_access_key_id"] = "AKIAEXAMPLEKEY"
        text = self.get("/api/system").get_data(as_text=True)
        self.assertNotIn("SUPERSECRETKEY", text)
        self.assertNotIn("AKIAEXAMPLEKEY", text)
        body = json.loads(text)
        self.assertEqual(body["database"]["detections_table"], "Sentrix-detections")
        self.assertEqual(body["access"]["can_use_cameras"], True)

    def test_security_headers(self):
        page = self.get("/")
        csp = page.headers["Content-Security-Policy"]
        self.assertIn("script-src 'self'", csp)
        self.assertNotIn("unsafe-inline", csp)
        self.assertEqual(page.headers["X-Content-Type-Options"], "nosniff")
        self.assertEqual(self.get("/api/overview").headers["Cache-Control"], "no-store")


class CameraApiTests(WebTestCase):
    """Camera management through the shared registry, and previews through the engine bridge."""

    def setUp(self):
        super().setUp()
        from multicam.camera_config import CameraRegistry, MemorySecretStore
        from web.camera_gateway import CameraGateway
        self.home = Path(tempfile.mkdtemp(prefix="sentrix_cams_"))
        self.secrets = MemorySecretStore()
        self.saved_gateway = self.web.cameras
        gateway = CameraGateway(self.home, enabled=True)
        gateway._registry = CameraRegistry(self.home / "cameras.json", secrets=self.secrets)
        self.web.cameras = gateway
        self.bridge = None

    def tearDown(self):
        if self.bridge is not None:
            self.bridge.stop()
        self.web.cameras = self.saved_gateway
        shutil.rmtree(self.home, ignore_errors=True)

    def post(self, body):
        return self.client.post("/api/cameras", json=body, environ_base=LOCAL)

    def desktop_registry(self):
        """The registry as the desktop app (another process) would load it."""
        from multicam.camera_config import CameraRegistry
        return CameraRegistry(self.home / "cameras.json", secrets=self.secrets)

    def test_add_edit_disable_remove(self):
        created = self.post({"name": "Gate 1", "source": "0", "role": "entry", "location": "Front"})
        self.assertEqual(created.status_code, 201)
        camera = created.get_json()["camera"]
        self.assertEqual((camera["name"], camera["role"], camera["role_label"], camera["source_kind"]),
                         ("Gate 1", "entry", "Entry", "webcam"))
        self.assertEqual(camera["status"]["state"], "unknown")             # the engine is not running
        camera_id = camera["camera_id"]
        self.assertEqual([c.name for c in self.desktop_registry().list()], ["Gate 1"])   # really persisted

        edited = self.client.put(f"/api/cameras/{camera_id}", json={
            "name": "Main Entrance", "role": "gate", "inference_interval_ms": 400,
            "zone": {"type": "line", "points": [[0.1, 0.6], [0.9, 0.6]], "direction": "forward"}},
            environ_base=LOCAL).get_json()["camera"]
        self.assertEqual((edited["name"], edited["role"], edited["inference_interval_ms"]), ("Main Entrance", "gate", 400))
        self.assertEqual(edited["zone"]["direction"], "forward")
        self.assertEqual(edited["source"], "0")                            # untouched fields are kept

        disabled = self.client.put(f"/api/cameras/{camera_id}", json={"enabled": False}, environ_base=LOCAL)
        self.assertFalse(disabled.get_json()["camera"]["enabled"])
        self.assertEqual(disabled.get_json()["camera"]["status"]["state"], "disabled")
        self.assertEqual(self.desktop_registry().get(camera_id).name, "Main Entrance")

        self.assertEqual(self.client.delete(f"/api/cameras/{camera_id}", environ_base=LOCAL).status_code, 200)
        self.assertEqual(self.desktop_registry().list(), [])
        gone = self.client.delete(f"/api/cameras/{camera_id}", environ_base=LOCAL)
        self.assertEqual((gone.status_code, gone.get_json()["code"]), (404, "not_found"))

    def test_credentials_never_leave_the_backend(self):
        created = self.post({"name": "Exit Gate", "source": "rtsp://admin:hunter2@10.0.0.9:554/ch1?token=abc123"})
        camera = created.get_json()["camera"]
        self.assertNotIn("hunter2", created.get_data(as_text=True))
        self.assertNotIn("abc123", created.get_data(as_text=True))
        self.assertEqual(camera["source"], "rtsp://admin@10.0.0.9:554/ch1?token=***")
        self.assertTrue(camera["has_password"])
        listing = self.get("/api/cameras").get_data(as_text=True)
        self.assertNotIn("hunter2", listing)
        self.assertNotIn("hunter2", (self.home / "cameras.json").read_text(encoding="utf-8"))
        # ...while the capture layer still gets the working address
        registry = self.desktop_registry()
        self.assertIn("hunter2", registry.resolve_source(registry.list()[0]))

    def test_masked_source_sent_back_keeps_the_real_one(self):
        camera = self.post({"name": "Exit Gate", "source": "rtsp://admin:hunter2@10.0.0.9/ch1?token=abc123"}).get_json()["camera"]
        self.client.put(f"/api/cameras/{camera['camera_id']}",
                        json={"name": "Exit Gate 2", "source": camera["source"], "password": "newpass"},
                        environ_base=LOCAL)
        registry = self.desktop_registry()
        resolved = registry.resolve_source(registry.list()[0])
        self.assertIn("token=abc123", resolved)                           # the real URL was not overwritten
        self.assertIn("newpass", resolved)                                # the password was replaced
        self.assertEqual(registry.list()[0].name, "Exit Gate 2")

    def test_validation_on_the_backend(self):
        self.post({"name": "Gate 1", "source": "0"})
        cases = [
            ({"name": "", "source": "0"}, "name"),
            ({"name": "gate 1", "source": "1"}, "name"),                      # duplicate (case-insensitive)
            ({"name": "A", "source": ""}, "source"),
            ({"name": "A", "source": "ftp://host/video"}, "source"),          # unsupported stream type
            ({"name": "A", "source": "rtsp:///nohost"}, "source"),
            ({"name": "A", "source": "C:/nope/missing.mp4"}, "source"),       # file does not exist
            ({"name": "A", "source": "notes.txt"}, "source"),
            ({"name": "A", "source": "0", "role": "spaceship"}, "role"),
            ({"name": "A", "source": "0", "inference_interval_ms": 5}, "inference_interval_ms"),
            ({"name": "A", "source": "0", "fps_limit": "fast"}, "fps_limit"),
            ({"name": "A", "source": "0", "zone": {"type": "line", "points": [[0.1, 0.2]]}}, "zone"),
            ({"name": "A", "source": "0", "tile_index": -3}, "tile_index"),
        ]
        for body, field in cases:
            response = self.post(body)
            self.assertEqual(response.status_code, 400, body)
            self.assertIn(field, response.get_json()["fields"], body)
        self.assertEqual(len(self.desktop_registry().list()), 1)             # nothing invalid was saved
        self.assertEqual(self.client.put("/api/cameras/cam_missing", json={"name": "x"},
                                         environ_base=LOCAL).status_code, 404)

    def test_video_file_source_must_exist(self):
        clip = self.home / "gate.mp4"
        clip.write_bytes(b"\x00")
        self.assertEqual(self.post({"name": "Recorded", "source": str(clip)}).status_code, 201)

    def test_tile_assignment_is_shared_with_the_desktop_grid(self):
        a = self.post({"name": "A", "source": "0", "tile_index": 0}).get_json()["camera"]
        b = self.post({"name": "B", "source": "1", "tile_index": 0}).get_json()["camera"]
        registry = self.desktop_registry()
        self.assertEqual(registry.get(b["camera_id"]).tile_index, 0)
        self.assertIsNone(registry.get(a["camera_id"]).tile_index)           # evicted, not duplicated

    def test_grid_layout_follows_the_shared_tile_rule(self):
        ids = [self.post({"name": f"Cam {n}", "source": str(n)}).get_json()["camera"]["camera_id"] for n in range(6)]
        self.client.put(f"/api/cameras/{ids[5]}", json={"tile_index": 0}, environ_base=LOCAL)
        body = self.get("/api/cameras?tiles=4").get_json()
        grid = body["grid"]
        self.assertEqual((grid["tile_count"], grid["pages"]), (4, 2))
        self.assertEqual(grid["tiles"]["0"], ids[5])                         # pinned camera keeps its tile
        self.assertEqual([grid["tiles"][str(i)] for i in range(1, 6)], ids[:5])
        registry = self.desktop_registry()
        self.assertEqual({str(k): v for k, v in registry.tile_layout(8).items()}, grid["tiles"])   # same as the desktop
        self.assertEqual(self.get("/api/cameras?tiles=36").get_json()["grid"]["pages"], 1)
        self.assertNotIn("grid", self.get("/api/cameras?tiles=5").get_json())  # only 2x2, 4x4, 6x6
        first = self.get("/api/cameras").get_json()["revision"]
        self.client.put(f"/api/cameras/{ids[0]}", json={"location": "Yard"}, environ_base=LOCAL)
        self.assertNotEqual(self.get("/api/cameras/live").get_json()["revision"], first)

    def test_changes_made_in_the_desktop_app_are_seen(self):
        from multicam.camera_config import CameraConfig
        self.post({"name": "Gate 1", "source": "0"})
        time.sleep(0.02)
        self.desktop_registry().add(CameraConfig(name="Added on desktop", source="1"))
        names = [c["name"] for c in self.get("/api/cameras").get_json()["cameras"]]
        self.assertEqual(names, ["Gate 1", "Added on desktop"])
        # and a web edit does not wipe out the desktop's addition
        camera_id = self.get("/api/cameras").get_json()["cameras"][0]["camera_id"]
        self.client.put(f"/api/cameras/{camera_id}", json={"location": "Front"}, environ_base=LOCAL)
        self.assertEqual(len(self.desktop_registry().list()), 2)

    def test_no_preview_is_invented_when_the_desktop_app_is_not_running(self):
        camera = self.post({"name": "Gate 1", "source": "0"}).get_json()["camera"]
        listing = self.get("/api/cameras").get_json()
        self.assertFalse(listing["engine_running"])
        self.assertIn("not running", listing["engine_message"])
        snapshot = self.get(f"/api/cameras/{camera['camera_id']}/snapshot")
        self.assertEqual((snapshot.status_code, snapshot.get_json()["code"]), (503, "engine_not_running"))
        live = self.get("/api/cameras/live").get_json()
        self.assertFalse(live["engine_running"])
        status = live["cameras"][camera["camera_id"]]
        self.assertEqual((status["state"], status["last_frame_time"], status["frame_seq"]), ("unknown", None, None))
        self.assertIn("not running", status["message"])

    def start_bridge(self):
        """A real LiveBridge in front of a simulated engine (synthetic frames, no AI)."""
        from multicam.live_bridge import LiveBridge
        from tests.helpers import make_frame
        registry = self.web.cameras._registry
        test = self

        class SimulatedEngine:
            reloads = 0

            def __init__(self):
                self.registry = registry

            def get_frame(self, camera_id):
                cam = registry.get(camera_id)
                if cam is None or not cam.enabled or cam.name == "Dead":
                    return None, -1, 0.0
                return make_frame([(200, 100, 340, 190, "red")]), 7, time.time()

            def get_overlays(self, camera_id):
                return {"timestamp": time.time(), "frame_size": (640, 360), "items": [
                    {"bbox": [200, 100, 340, 190], "track_id": 3, "vehicle_type": "car",
                     "plate": "TS 09 AB 1234", "plate_reliable": True, "state": "confirmed"}]}

            def camera_status(self, camera_id):
                cam = registry.get(camera_id)
                dead = cam.name == "Dead"
                return {"name": cam.name, "role": cam.role, "status": "offline" if dead else "online",
                        "message": "Cannot reach 10.0.0.9:554 (timed out)" if dead else "",
                        "fps": 0.0 if dead else 12.5, "ai_fps": 0.0 if dead else 2.0,
                        "last_frame_time": 0.0 if dead else time.time(), "reconnects": 0,
                        "last_plate": "" if dead else "TS 09 AB 1234", "last_plate_time": time.time()}

            def get_stats(self):
                return {"cameras_configured": 2, "cameras_enabled": 2, "cameras_online": 1, "ai_fps_total": 2.0,
                        "inference_ms": 30.0, "load_factor": 1.0, "cpu_percent": 20.0, "memory_percent": 50.0}

            def reload_cameras(self, force=False):
                SimulatedEngine.reloads += 1
                registry.reload_if_changed()
                return True

        self.engine = SimulatedEngine()
        self.bridge = LiveBridge(self.engine, self.home / "live")
        self.assertTrue(self.bridge.start())
        return SimulatedEngine

    def test_live_status_and_preview_through_the_bridge(self):
        good = self.post({"name": "Gate 1", "source": "0"}).get_json()["camera"]
        dead = self.post({"name": "Dead", "source": "rtsp://admin:pw@10.0.0.9/live"}).get_json()["camera"]
        engine_class = self.start_bridge()

        listing = self.get("/api/cameras").get_json()
        self.assertTrue(listing["engine_running"])
        states = {c["name"]: c["status"] for c in listing["cameras"]}
        self.assertEqual(states["Gate 1"]["state"], "online")
        self.assertEqual(states["Gate 1"]["last_plate"], "TS 09 AB 1234")
        self.assertGreater(states["Gate 1"]["last_frame_time"], time.time() - 5)
        self.assertEqual(states["Dead"]["state"], "offline")
        self.assertIn("Cannot reach", states["Dead"]["message"])
        self.assertNotIn("pw", states["Dead"]["message"])

        snapshot = self.get(f"/api/cameras/{good['camera_id']}/snapshot?w=320")
        self.assertEqual((snapshot.status_code, snapshot.mimetype), (200, "image/jpeg"))
        self.assertEqual(snapshot.headers["Cache-Control"], "no-store")
        self.assertEqual(snapshot.headers["X-Frame-Seq"], "7")
        import cv2
        image = cv2.imdecode(np.frombuffer(snapshot.data, dtype=np.uint8), cv2.IMREAD_COLOR)
        self.assertEqual(image.shape[1], 320)                               # resized by the engine side
        plain = self.get(f"/api/cameras/{good['camera_id']}/snapshot?w=320&overlay=0")
        self.assertNotEqual(plain.data, snapshot.data)                      # boxes are drawn on request

        no_frame = self.get(f"/api/cameras/{dead['camera_id']}/snapshot")
        self.assertEqual((no_frame.status_code, no_frame.get_json()["code"]), (404, "no_frame"))
        self.assertEqual(self.get("/api/cameras/cam_unknown/snapshot").status_code, 404)

        overview = self.get("/api/overview").get_json()["cameras"]
        self.assertEqual((overview["status_known"], overview["online"], overview["offline"]), (True, 1, 1))

        before = engine_class.reloads
        self.post({"name": "Parking", "source": "2"})
        self.assertEqual(engine_class.reloads, before + 1)                  # the running app is told at once

    def test_bridge_refuses_callers_without_its_token(self):
        import urllib.error
        import urllib.request
        self.start_bridge()
        with self.assertRaises(urllib.error.HTTPError) as caught:
            urllib.request.urlopen(f"http://127.0.0.1:{self.bridge.port}/status", timeout=3)
        self.assertEqual(caught.exception.code, 403)
        self.assertEqual(self.bridge._server.server_address[0], "127.0.0.1")   # never on the network

    def test_stale_bridge_file_means_not_running(self):
        (self.home / "live").mkdir()
        (self.home / "live" / "bridge.json").write_text(json.dumps({"port": 1, "token": "x"}), encoding="utf-8")
        self.assertFalse(self.get("/api/cameras").get_json()["engine_running"])

    def test_cloud_deployment_reports_cameras_unavailable(self):
        from web.camera_gateway import CameraGateway
        with mock.patch.dict(os.environ, {"AWS_LAMBDA_FUNCTION_NAME": "sentrix-web"}):
            self.web.cameras = CameraGateway(self.home)
        body = self.get("/api/cameras").get_json()
        self.assertFalse(body["available"])
        self.assertIn("monitoring computer", body["reason"])
        self.assertEqual(self.post({"name": "X", "source": "0"}).status_code, 503)
        overview = self.get("/api/overview").get_json()["cameras"]
        self.assertFalse(overview["available"])


class PwaTests(WebTestCase):
    def test_service_worker_is_versioned_with_the_assets(self):
        sw = self.get("/sw.js").get_data(as_text=True)
        version = self.web.asset_version()
        self.assertIn(version, sw)
        self.assertNotIn("__ASSET_VERSION__", sw)
        self.assertNotIn("__PRECACHE_URLS__", sw)
        page = self.get("/").get_data(as_text=True)
        self.assertIn(f"style.css?v={version}", page)
        for name in self.web.PRECACHE_FILES:
            self.assertIn(f"/static/{name}?v={version}", sw)
            with self.get(f"/static/{name}?v={version}") as response:
                self.assertEqual(response.status_code, 200, name)

    def test_version_changes_when_an_asset_changes(self):
        before = self.web.asset_version()
        css = self.web.WEB_DIR / "static" / "css" / "style.css"
        stat = css.stat()
        try:
            os.utime(css, ns=(stat.st_atime_ns, stat.st_mtime_ns + 5_000_000_000))
            self.web._version_cache["stamp"] = 0.0
            self.assertNotEqual(self.web.asset_version(), before)
        finally:
            os.utime(css, ns=(stat.st_atime_ns, stat.st_mtime_ns))
            self.web._version_cache["stamp"] = 0.0

    def test_page_has_no_inline_code_or_third_party_assets(self):
        page = self.get("/").get_data(as_text=True)
        self.assertNotIn("onclick=", page)
        self.assertNotIn("<script>", page)
        self.assertNotIn(" style=", page)
        for host in ("googleapis", "gstatic", "jsdelivr", "cdn."):
            self.assertNotIn(host, page)
        self.assertIn('rel="manifest"', page)

    def test_lambda_adapter_passes_session_cookies(self):
        from web import lambda_handler
        self.web.policy.token = "s3cret"
        login = lambda_handler.handler({
            "version": "2.0", "rawPath": "/api/session", "rawQueryString": "",
            "requestContext": {"http": {"method": "POST"}},
            "headers": {"content-type": "application/json"}, "body": json.dumps({"token": "s3cret"})}, None)
        self.assertEqual(login["statusCode"], 200)
        cookie = login["headers"]["Set-Cookie"].split(";")[0]
        event = {"version": "2.0", "rawPath": "/api/overview", "rawQueryString": "",
                 "requestContext": {"http": {"method": "GET"}}, "headers": {}}
        self.assertEqual(lambda_handler.handler(dict(event), None)["statusCode"], 401)
        self.assertEqual(lambda_handler.handler({**event, "cookies": [cookie]}, None)["statusCode"], 200)


if __name__ == "__main__":
    unittest.main()
