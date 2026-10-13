import os
import shutil
import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np

from multicam.store import HistoryStore, STATE_CONFIRMED, STATE_UNRESOLVED
from multicam.timeutil import format_local, local_to_utc_iso, parse_iso, to_epoch, utc_iso

T0 = 1_800_000_000.0


class StoreTestCase(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="sentrix_store_"))
        self.db = self.dir / "history.db"
        self.store = HistoryStore(self.db, self.dir / "evidence")

    def tearDown(self):
        self.store.close()
        shutil.rmtree(self.dir, ignore_errors=True)

    def reopen(self):
        self.store.close()
        self.store = HistoryStore(self.db, self.dir / "evidence")
        return self.store

    def vehicle(self, plate="", **kw):
        return self.store.create_vehicle(plate_norm=plate, plate_display=plate, plate_confidence=0.9 if plate else 0,
                                         identity_state=STATE_CONFIRMED if plate else STATE_UNRESOLVED,
                                         timestamp=utc_iso(T0), **kw)

    def observe(self, vehicle_id, camera, offset, plate="", **kw):
        return self.store.add_observation({
            "vehicle_id": vehicle_id, "camera_id": camera, "camera_name": camera.title(),
            "timestamp": utc_iso(T0 + offset), "vehicle_type": kw.pop("vehicle_type", "car"),
            "plate_norm": plate or None, "plate_display": plate or None,
            "detection_confidence": kw.pop("detection_confidence", 0.9),
            "ocr_confidence": kw.pop("ocr_confidence", 0.9 if plate else 0.0), **kw})


class HistoryTests(StoreTestCase):
    def test_timeline_is_chronological_across_cameras(self):
        vid = self.vehicle("TS09AB1234", vehicle_type="car", color="red")
        # Inserted out of order on purpose.
        self.observe(vid, "north road", 156, "TS09AB1234")
        self.observe(vid, "gate 1", 0, "TS09AB1234")
        self.observe(vid, "exit gate", 5239, "TS09AB1234")
        self.store.add_event({"event_type": "entry", "category": "movement", "camera_id": "parking",
                              "camera_name": "Parking Entrance", "vehicle_id": vid,
                              "timestamp": utc_iso(T0 + 294), "confidence": 0.8, "message": "Entry"})
        self.store.add_event({"event_type": "exit", "category": "movement", "camera_id": "exit gate",
                              "camera_name": "Exit Gate", "vehicle_id": vid,
                              "timestamp": utc_iso(T0 + 5240), "confidence": 0.8, "message": "Exit"})
        self.store.add_event({"event_type": "plate_recognized", "category": "plate", "vehicle_id": vid,
                              "timestamp": utc_iso(T0 + 1), "message": "not a movement event"})

        timeline = self.store.vehicle_timeline(vid)
        self.assertEqual([(r["camera_name"], r["event"]) for r in timeline], [
            ("Gate 1", "Vehicle first observed"),
            ("North Road", "Vehicle observed (new camera)"),
            ("Parking Entrance", "Entry event"),
            ("Exit Gate", "Vehicle observed (new camera)"),
            ("Exit Gate", "Exit event"),
        ])
        stamps = [r["timestamp"] for r in timeline]
        self.assertEqual(stamps, sorted(stamps))

    def test_search_exact_and_partial_plate(self):
        a = self.vehicle("TS09AB1234")
        b = self.vehicle("TS09AB9999")
        c = self.vehicle("KA05MB9102")
        for vid, plate in ((a, "TS09AB1234"), (b, "TS09AB9999"), (c, "KA05MB9102")):
            self.observe(vid, "gate 1", 0, plate)

        exact = self.store.search_vehicles(plate="ts 09 ab 1234", exact=True)       # spacing/case ignored
        self.assertEqual([v["vehicle_id"] for v in exact], [a])
        partial = self.store.search_vehicles(plate="TS09AB")
        self.assertEqual({v["vehicle_id"] for v in partial}, {a, b})
        self.assertEqual({v["vehicle_id"] for v in self.store.search_vehicles(plate="9102")}, {c})
        self.assertEqual(self.store.search_vehicles(plate="ZZ99"), [])
        self.assertEqual(self.store.search_vehicles(plate="TS09AB123", exact=True), [])

    def test_search_filters(self):
        car = self.vehicle("TS09AB1234")
        bike = self.vehicle("KA05MB9102")
        anon = self.vehicle("")
        self.observe(car, "gate1", 0, "TS09AB1234", color="red", detection_confidence=0.95)
        self.observe(car, "north", 600, "TS09AB1234", color="red")
        self.observe(bike, "gate1", 7200, "KA05MB9102", vehicle_type="motorcycle", color="black",
                     ocr_confidence=0.65)
        self.observe(anon, "north", 100, "", color="blue", detection_confidence=0.55)

        ids = lambda **kw: {v["vehicle_id"] for v in self.store.search_vehicles(**kw)}
        self.assertEqual(ids(camera_ids=["north"]), {car, anon})
        self.assertEqual(ids(vehicle_type="motorcycle"), {bike})
        self.assertEqual(ids(color="blu"), {anon})
        self.assertEqual(ids(min_confidence=0.93), {car})
        self.assertEqual(ids(min_confidence=0.8, confidence_field="ocr_confidence"), {car})
        self.assertEqual(ids(date_from=utc_iso(T0 + 3600)), {bike})
        self.assertEqual(ids(date_to=utc_iso(T0 + 50)), {car})
        self.assertEqual(ids(date_from=utc_iso(T0 + 50), date_to=utc_iso(T0 + 700)), {car, anon})
        self.assertEqual(ids(vehicle_id=anon), {anon})
        self.assertEqual(ids(vehicle_id=anon[:8]), {anon})                # ID prefix
        self.assertEqual(ids(plate="TS09", camera_ids=["gate1"], vehicle_type="car"), {car})
        # An unknown field name is never interpolated into SQL; it falls back to detection confidence.
        self.assertEqual(ids(confidence_field="; DROP TABLE vehicles", min_confidence=0.93), {car})
        self.assertEqual(len(ids()), 3)

    def test_first_and_last_seen_are_tracked(self):
        vid = self.vehicle("TS09AB1234", camera_id="gate1")
        self.observe(vid, "gate1", 0, "TS09AB1234")
        self.observe(vid, "exit", 900, "TS09AB1234")
        row = self.store.search_vehicles(plate="TS09AB1234")[0]
        self.assertEqual(row["first_seen"], utc_iso(T0))
        self.assertEqual(row["last_seen"], utc_iso(T0 + 900))
        self.assertEqual(row["last_camera_id"], "exit")
        self.assertEqual(row["observation_count"], 2)
        self.assertEqual(set(row["cameras"].split(",")), {"Gate1", "Exit"})

    def test_plate_reads_are_kept_alongside_the_consensus(self):
        vid = self.vehicle("TS09AB1234")
        obs = self.observe(vid, "gate1", 0, "TS09AB1234", plate_raw="TS09AB1234")
        for raw, conf in (("TSO9AB1234", 0.5), ("TS09AB1234", 0.8), ("TS09A81234", 0.4)):
            self.store.add_plate_read(observation_id=obs, track_uid="trk1", camera_id="gate1", text_raw=raw,
                                      text_norm=raw, confidence=conf, engine="EasyOCR")
        self.store.update_observation(obs, plate_norm="TS09AB1234", ocr_confidence=0.9)
        reads = self.store.get_plate_reads(obs)
        self.assertEqual([r["text_raw"] for r in reads], ["TSO9AB1234", "TS09AB1234", "TS09A81234"])
        self.assertEqual(self.store.get_observation(obs)["ocr_confidence"], 0.9)

    def test_merge_keeps_every_observation(self):
        a, b = self.vehicle("TS09AB1234", camera_id="gate1"), self.vehicle("", camera_id="north")
        self.observe(a, "gate1", 0, "TS09AB1234")
        self.observe(b, "north", 300)
        self.store.add_event({"event_type": "entry", "category": "movement", "vehicle_id": b,
                              "camera_id": "north", "timestamp": utc_iso(T0 + 301)})
        self.assertTrue(self.store.merge_vehicles(b, a))
        self.assertFalse(self.store.merge_vehicles(b, a))                  # already merged
        self.assertEqual(self.store.resolve_vehicle_id(b), a)
        self.assertEqual(len(self.store.observations_for_vehicle(b)), 2)   # old ID still resolves
        self.assertEqual(len(self.store.vehicle_timeline(a)), 3)
        merged = self.store.get_vehicle(a)
        self.assertEqual(merged["observation_count"], 2)
        self.assertEqual(merged["last_camera_id"], "north")
        self.assertEqual([v["vehicle_id"] for v in self.store.search_vehicles()], [a])


class PersistenceTests(StoreTestCase):
    def test_history_survives_restart(self):
        vid = self.vehicle("TS09AB1234", embedding=np.array([0.6, 0.8], dtype=np.float32))
        obs = self.observe(vid, "gate1", 0, "TS09AB1234", association_evidence={"plate_match": "exact"},
                           bbox=[1, 2, 3, 4])
        self.store.add_event({"event_type": "entry", "category": "movement", "vehicle_id": vid,
                              "camera_id": "gate1", "timestamp": utc_iso(T0 + 1), "details": {"basis": "line"},
                              "dedup_key": "entry|gate1|TS09AB1234"})
        self.store.add_camera_health("gate1", "Gate 1", "offline", "Cannot open")

        store = self.reopen()
        vehicle = store.find_vehicle_by_plate("TS09AB1234")
        self.assertEqual(vehicle["vehicle_id"], vid)
        np.testing.assert_allclose(vehicle["embedding"], [0.6, 0.8], rtol=1e-6)
        stored = store.get_observation(obs)
        self.assertEqual(stored["association_evidence"], {"plate_match": "exact"})
        self.assertEqual(stored["bbox"], [1, 2, 3, 4])
        self.assertEqual(store.list_events()[0]["details"], {"basis": "line"})
        self.assertEqual(to_epoch(store.last_event_time("entry|gate1|TS09AB1234")), T0 + 1)
        self.assertEqual(store.camera_health("gate1")[0]["status"], "offline")
        self.assertEqual(len(store.vehicle_timeline(vid)), 2)

    def test_reopening_does_not_reset_or_duplicate(self):
        vid = self.vehicle("TS09AB1234")
        self.observe(vid, "gate1", 0, "TS09AB1234")
        for _ in range(3):
            self.reopen()
        self.assertEqual(self.store.stats()["vehicles"], 1)
        self.assertEqual(self.store.stats()["observations"], 1)

    def test_stable_identifiers(self):
        vid = self.vehicle("TS09AB1234")
        obs = self.observe(vid, "gate1", 0, "TS09AB1234")
        self.store.update_observation(obs, color="red")
        self.assertEqual(self.store.get_observation(obs)["observation_id"], obs)
        self.assertEqual(self.reopen().get_observation(obs)["vehicle_id"], vid)

    def test_sync_flags(self):
        vid = self.vehicle("TS09AB1234")
        obs = self.observe(vid, "gate1", 0, "TS09AB1234")
        self.assertEqual([o["observation_id"] for o in self.store.unsynced_observations()], [obs])
        self.store.mark_synced("observations", obs)
        self.assertEqual(self.store.unsynced_observations(), [])
        self.store.update_observation(obs, color="red")           # changed again -> needs re-upload
        self.assertEqual(len(self.store.unsynced_observations()), 1)

    def test_unknown_fields_are_ignored_not_fatal(self):
        vid = self.vehicle("TS09AB1234")
        obs = self.store.add_observation({"vehicle_id": vid, "camera_id": "gate1", "not_a_column": 1})
        self.assertIsNotNone(self.store.get_observation(obs))

    def test_closed_database_raises_a_catchable_error(self):
        self.store.close()
        with self.assertRaises(sqlite3.Error):
            self.store.add_event({"event_type": "x", "category": "system"})
        self.store = HistoryStore(self.db, self.dir / "evidence")


class RetentionTests(StoreTestCase):
    def _evidence(self, name, age_days, size=1000):
        ts = (datetime.now(timezone.utc) - timedelta(days=age_days)).isoformat(timespec="milliseconds")
        path = self.store.evidence_path_for("gate1", name, ts)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x" * size)
        return self.store.add_evidence(path=path, kind="vehicle", camera_id="gate1", timestamp=ts,
                                       size_bytes=size), path

    def test_old_evidence_is_deleted_but_records_remain(self):
        vid = self.vehicle("TS09AB1234")
        old_id, old_path = self._evidence("old.jpg", 45)
        new_id, new_path = self._evidence("new.jpg", 1)
        obs = self.observe(vid, "gate1", 0, "TS09AB1234", evidence_id=old_id)

        self.assertEqual(self.store.apply_retention(max_age_days=30, max_total_mb=0), 1)
        self.assertFalse(old_path.exists())
        self.assertTrue(new_path.exists())
        self.assertIsNone(self.store.get_evidence(old_id))
        self.assertIsNotNone(self.store.get_evidence(new_id))
        self.assertIsNotNone(self.store.get_observation(obs))      # history itself is never pruned

    def test_size_cap_drops_oldest_first(self):
        ids = [self._evidence(f"{i}.jpg", age_days=10 - i, size=600 * 1024) for i in range(4)]
        removed = self.store.apply_retention(max_age_days=0, max_total_mb=1)
        self.assertEqual(removed, 3)                               # only the newest fits in 1 MB
        self.assertTrue(ids[3][1].exists())
        self.assertFalse(ids[0][1].exists())

    def test_retention_tolerates_missing_files(self):
        _, path = self._evidence("gone.jpg", 45)
        os.remove(path)
        self.assertEqual(self.store.apply_retention(max_age_days=30), 1)


class TimeTests(unittest.TestCase):
    def test_utc_storage_and_local_display(self):
        iso = utc_iso(T0)
        self.assertTrue(iso.endswith("+00:00"))
        self.assertEqual(parse_iso(iso).timestamp(), T0)
        self.assertEqual(parse_iso("2027-01-15T08:00:00Z").timestamp(), T0)
        self.assertEqual(parse_iso("2027-01-15T08:00:00").timestamp(), T0)     # naive is taken as UTC
        self.assertIsNone(parse_iso("not a date"))
        try:
            from zoneinfo import ZoneInfo
            ZoneInfo("Asia/Kolkata")
        except Exception:
            self.skipTest("no timezone database on this machine")
        self.assertEqual(format_local(iso, "Asia/Kolkata"), "2027-01-15 13:30:00")
        self.assertEqual(format_local(iso, "UTC"), "2027-01-15 08:00:00")
        self.assertEqual(local_to_utc_iso(datetime(2027, 1, 15, 13, 30), "Asia/Kolkata"), iso)

    def test_unknown_timezone_falls_back_to_system_local(self):
        self.assertNotEqual(format_local(utc_iso(T0), "Mars/Olympus"), "")

    def test_iso_strings_sort_chronologically(self):
        stamps = [utc_iso(T0 + d) for d in (5.25, 0, 3600, 0.001, 86400)]
        self.assertEqual(sorted(stamps), [utc_iso(T0 + d) for d in (0, 0.001, 5.25, 3600, 86400)])


if __name__ == "__main__":
    unittest.main()
