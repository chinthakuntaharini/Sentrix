"""
End-to-end tests of the multi-camera pipeline on simulated cameras.

The vehicles here are drawn rectangles and the plate readings are scripted (see
tests/helpers.py). These tests prove the pipeline logic - tracking, history,
identity, events, persistence, failure handling - not recognition accuracy.
"""

import os
import sqlite3
import threading
import time
import unittest

from multicam.engine import MultiCameraEngine, PipelineComponents
from multicam.store import STATE_CONFIRMED, STATE_PROBABLE, STATE_UNRESOLVED
from multicam.timeutil import to_epoch
from tests.helpers import (FakeCapture, FakeColorClassifier, FakeDetector, FakeDynamo, FakeOCRReader,
                           RectangleDetector, Workspace, clear_camera, drive_vehicle, make_frame)
from tests.test_capture import wait_for

T0 = 1_800_000_000.0
ENTRY_LINE = {"type": "line", "points": [[0.0, 0.6], [1.0, 0.6]], "direction": "any"}


class EngineTestCase(unittest.TestCase):
    def setUp(self):
        self.ws = Workspace()
        self.det = FakeDetector()
        self.ocr = FakeOCRReader()
        self.components = PipelineComponents(vehicle_detector=self.det, ocr_reader=self.ocr,
                                             color_classifier=FakeColorClassifier())

    def tearDown(self):
        self.ws.cleanup()

    def engine(self, **kwargs):
        return self.ws.engine(self.components, **kwargs)


class TrackingAndObservationTests(EngineTestCase):
    def test_one_observation_per_visible_vehicle(self):
        cam = self.ws.add_camera("Gate 1")
        engine = self.engine()
        self.ocr.next = ("TS09AB1234", 0.9)
        drive_vehicle(engine, self.det, cam.camera_id, start=T0, steps=40, dt=0.1)   # 4 s in view

        stats = self.ws.store.stats()
        self.assertEqual(stats["observations"], 1)        # not one record per frame
        self.assertEqual(stats["vehicles"], 1)
        self.assertEqual(self.ws.event_types().count("vehicle_observed"), 1)
        self.assertEqual(len(self.ws.observations), 1)    # one row for the detections table

        obs = self.ws.store.unsynced_observations()[0]
        self.assertEqual(obs["camera_name"], "Gate 1")
        self.assertEqual(obs["vehicle_type"], "car")
        self.assertEqual(obs["color"], "red")
        self.assertEqual(obs["local_track_id"], 1)
        self.assertEqual(to_epoch(obs["timestamp"]), T0)
        self.assertGreater(to_epoch(obs["last_seen"]), T0 + 3)
        track = self.ws.store.get_track(obs["track_uid"])
        self.assertEqual((track["status"], track["vehicle_id"]), ("ended", obs["vehicle_id"]))

    def test_plate_not_required(self):
        cam = self.ws.add_camera("North Road")
        engine = self.engine()
        self.ocr.next = None                                # plate never readable
        drive_vehicle(engine, self.det, cam.camera_id, start=T0, vehicle_type="motorcycle", colour="blue")

        obs = self.ws.store.unsynced_observations()
        self.assertEqual(len(obs), 1)
        self.assertIsNone(obs[0]["plate_norm"])
        self.assertEqual(obs[0]["vehicle_type"], "motorcycle")
        self.assertEqual(obs[0]["association_state"], STATE_UNRESOLVED)
        self.assertEqual(self.ws.observations[0]["plate_number"], None)
        self.assertEqual(self.ws.store.search_vehicles(vehicle_type="motorcycle")[0]["identity_state"],
                         STATE_UNRESOLVED)

    def test_detector_noise_is_not_recorded(self):
        cam = self.ws.add_camera("Gate 1")
        engine = self.engine()
        self.det.current = [(100, 100, 240, 190, 0.9, "car")]
        engine.process_frame(cam.camera_id, make_frame([(100, 100, 240, 190, "red")]), T0)   # one frame only
        clear_camera(engine, self.det, cam.camera_id, T0 + 0.2)
        self.assertEqual(self.ws.store.stats()["observations"], 0)
        self.assertEqual(self.ws.events, [])

    def test_stationary_vehicle_flicker_is_one_observation(self):
        cam = self.ws.add_camera("Parking Area", role="parking")
        engine = self.engine()
        self.ocr.next = None
        spot = ((300, 200), (300, 200))                      # parked: does not move
        t = T0
        for _ in range(4):                                   # the detector loses it and finds it again
            t = drive_vehicle(engine, self.det, cam.camera_id, start=t, path=spot, steps=10)
        self.assertEqual(self.ws.store.stats()["observations"], 1)
        self.assertEqual(self.ws.store.stats()["vehicles"], 1)
        self.assertEqual(self.ws.event_types().count("vehicle_observed"), 1)

    def test_evidence_snapshot_is_saved_and_linked(self):
        cam = self.ws.add_camera("Gate 1")
        engine = self.engine()
        self.ocr.next = ("TS09AB1234", 0.9)
        drive_vehicle(engine, self.det, cam.camera_id, start=T0)
        obs = self.ws.store.unsynced_observations()[0]
        evidence = self.ws.store.get_evidence(obs["evidence_id"])
        self.assertTrue(os.path.exists(evidence["path"]))
        self.assertGreater(evidence["bytes"], 0)
        self.assertEqual(evidence["observation_id"], obs["observation_id"])
        self.assertIn(cam.camera_id, evidence["path"])
        # One representative image per observation, not one per frame.
        self.assertEqual(self.ws.store.stats()["evidence"], 1)

    def test_overlays_carry_track_and_plate(self):
        cam = self.ws.add_camera("Gate 1")
        engine = self.engine()
        self.ocr.next = ("TS09AB1234", 0.9)
        drive_vehicle(engine, self.det, cam.camera_id, start=T0, end_track=False)
        overlay = engine.get_overlays(cam.camera_id)
        self.assertEqual(overlay["frame_size"], (640, 360))
        item = overlay["items"][0]
        self.assertEqual((item["track_id"], item["plate"], item["plate_reliable"]), (1, "TS 09 AB 1234", True))
        self.assertEqual(item["state"], STATE_CONFIRMED)
        self.assertTrue(item["vehicle_id"].startswith("veh_"))


class PlateRecognitionTests(EngineTestCase):
    def test_low_confidence_plate_is_reported_but_not_confirmed(self):
        cam = self.ws.add_camera("Gate 1")
        engine = self.engine()
        self.ocr.next = ("TS09AB1234", 0.30)
        drive_vehicle(engine, self.det, cam.camera_id, start=T0)

        self.assertNotIn("plate_recognized", self.ws.event_types())
        self.assertIn("low_confidence_plate", self.ws.event_types())
        obs = self.ws.store.unsynced_observations()[0]
        self.assertEqual(obs["plate_norm"], "TS09AB1234")              # the reading is kept...
        self.assertLess(obs["ocr_confidence"], 0.6)
        self.assertEqual(obs["association_state"], STATE_UNRESOLVED)   # ...but identifies nothing
        self.assertIsNone(self.ws.store.find_vehicle_by_plate("TS09AB1234"))
        record = self.ws.observations[0]
        self.assertIsNone(record["plate_number"])
        self.assertEqual(record["plate_candidate"], "TS 09 AB 1234")

    def test_very_weak_text_is_not_recorded_as_a_plate(self):
        cam = self.ws.add_camera("Gate 1")
        engine = self.engine()
        self.ocr.next = ("EMSES", 0.12)                      # OCR firing on signage / bumper text
        drive_vehicle(engine, self.det, cam.camera_id, start=T0)

        obs = self.ws.store.unsynced_observations()[0]
        self.assertIsNone(obs["plate_norm"])                 # not attached to the vehicle as "its plate"
        self.assertIsNone(obs["plate_raw"])
        self.assertEqual(obs["plate_reliable"], 0)
        self.assertEqual(self.ws.store.search_vehicles(plate="EMSES"), [])
        self.assertNotIn("low_confidence_plate", self.ws.event_types())
        self.assertIsNone(self.ws.observations[0]["plate_candidate"])
        # The raw readings are still kept for audit.
        reads = self.ws.store.get_plate_reads(obs["observation_id"])
        self.assertTrue(reads and all(r["text_raw"] == "EMSES" for r in reads))

    def test_repeated_readings_confirm_a_plate(self):
        cam = self.ws.add_camera("Gate 1")
        engine = self.engine()
        self.ocr.next = ("TS09AB1234", 0.62)                           # mediocre on its own
        drive_vehicle(engine, self.det, cam.camera_id, start=T0)

        obs = self.ws.store.unsynced_observations()[0]
        reads = self.ws.store.get_plate_reads(obs["observation_id"])
        self.assertGreaterEqual(len(reads), 2)
        self.assertGreater(obs["ocr_confidence"], 0.62)                # agreement raised it
        self.assertEqual(obs["association_state"], STATE_CONFIRMED)
        self.assertEqual(self.ws.event_types().count("plate_recognized"), 1)   # no duplicate plate events

    def test_original_ocr_output_is_never_overwritten(self):
        cam = self.ws.add_camera("Gate 1")
        engine = self.engine()
        answers = iter([("TSO9AB1234", 0.55), ("TS09AB1234", 0.85), ("TS09AB1234", 0.85)])
        self.ocr.next = lambda image: next(answers, ("TS09AB1234", 0.85))
        drive_vehicle(engine, self.det, cam.camera_id, start=T0)

        obs = self.ws.store.unsynced_observations()[0]
        raw = [r["text_raw"] for r in self.ws.store.get_plate_reads(obs["observation_id"])]
        self.assertEqual(raw[0], "TSO9AB1234")                         # the misread is still on record
        self.assertEqual(obs["plate_norm"], "TS09AB1234")
        self.assertEqual(obs["plate_display"], "TS 09 AB 1234")

    def test_ocr_work_is_bounded(self):
        cam = self.ws.add_camera("Gate 1")
        engine = self.engine()
        self.ocr.next = ("TS09AB1234", 0.9)
        drive_vehicle(engine, self.det, cam.camera_id, start=T0, steps=120, dt=0.1)   # 12 s in view
        self.assertLessEqual(self.ocr.calls, 3)            # stops once confirmed, despite 120 frames

        self.ocr.calls, self.ocr.next = 0, None            # unreadable plate, stationary crop
        drive_vehicle(engine, self.det, cam.camera_id, start=T0 + 100, steps=120, dt=0.1,
                      path=((300, 100), (300, 100)), colour="blue")
        self.assertLessEqual(self.ocr.calls, 2 * engine._max_ocr_passes)   # 2 candidate crops per pass

    def test_ocr_can_be_disabled_per_camera(self):
        cam = self.ws.add_camera("Gate 1", ocr_enabled=False)
        engine = self.engine()
        self.ocr.next = ("TS09AB1234", 0.9)
        drive_vehicle(engine, self.det, cam.camera_id, start=T0)
        self.assertEqual(self.ocr.calls, 0)
        self.assertEqual(self.ws.store.stats()["observations"], 1)


class CrossCameraTests(EngineTestCase):
    def test_plate_search_shows_chronological_history_across_cameras(self):
        gate = self.ws.add_camera("Gate 1", role="entry", zone=ENTRY_LINE)
        road = self.ws.add_camera("North Road")
        exit_cam = self.ws.add_camera("Exit Gate", role="exit", zone=ENTRY_LINE)
        engine = self.engine()
        self.ocr.next = ("TS09AB1234", 0.9)
        t = drive_vehicle(engine, self.det, gate.camera_id, start=T0)
        t = drive_vehicle(engine, self.det, road.camera_id, start=t + 150)
        drive_vehicle(engine, self.det, exit_cam.camera_id, start=t + 3600)

        results = self.ws.store.search_vehicles(plate="TS09AB1234", exact=True)
        self.assertEqual(len(results), 1)                              # one identity across 3 cameras
        vehicle = results[0]
        self.assertEqual(vehicle["identity_state"], STATE_CONFIRMED)
        self.assertEqual(vehicle["observation_count"], 3)

        timeline = self.ws.store.vehicle_timeline(vehicle["vehicle_id"])
        self.assertEqual([(r["camera_name"], r["event"]) for r in timeline], [
            ("Gate 1", "Vehicle first observed"),
            ("Gate 1", "Entry event"),
            ("North Road", "Vehicle observed (new camera)"),
            ("Exit Gate", "Vehicle observed (new camera)"),
            ("Exit Gate", "Exit event"),
        ])
        stamps = [r["timestamp"] for r in timeline]
        self.assertEqual(stamps, sorted(stamps))
        for row in timeline:
            self.assertEqual(row["vehicle_id"], vehicle["vehicle_id"])
            self.assertEqual(row["plate_display"], "TS 09 AB 1234")
        observations = [r for r in timeline if r["kind"] == "observation"]
        self.assertEqual({o["association_state"] for o in observations}, {STATE_CONFIRMED})
        self.assertEqual(self.ws.event_types().count("additional_camera"), 2)
        # Partial search finds it too.
        self.assertEqual(len(self.ws.store.search_vehicles(plate="09AB12")), 1)

    def test_similar_unplated_vehicles_are_not_merged(self):
        cam_a, cam_b = self.ws.add_camera("Gate 1"), self.ws.add_camera("North Road")
        engine = self.engine()
        self.ocr.next = None
        t = drive_vehicle(engine, self.det, cam_a.camera_id, start=T0, colour="red")
        drive_vehicle(engine, self.det, cam_b.camera_id, start=t + 60, colour="red")

        vehicles = self.ws.store.search_vehicles()
        self.assertEqual(len(vehicles), 2)                             # kept as separate identities
        states = {o["association_state"] for v in vehicles
                  for o in self.ws.store.observations_for_vehicle(v["vehicle_id"])}
        self.assertEqual(states, {STATE_UNRESOLVED, STATE_PROBABLE})
        self.assertEqual(self.ws.event_types().count("possible_match"), 1)
        newer, older = vehicles[0], vehicles[1]
        links = self.ws.store.associations_for(older["vehicle_id"], [STATE_PROBABLE])
        self.assertEqual(len(links), 1)
        self.assertEqual(links[0]["vehicle_id"], newer["vehicle_id"])
        self.assertLess(links[0]["confidence"], 0.9)
        self.assertIn("appearance_similarity", links[0]["evidence"])

    def test_different_colour_vehicles_get_no_link(self):
        cam_a, cam_b = self.ws.add_camera("Gate 1"), self.ws.add_camera("North Road")
        engine = self.engine()
        self.ocr.next = None
        t = drive_vehicle(engine, self.det, cam_a.camera_id, start=T0, colour="red")
        drive_vehicle(engine, self.det, cam_b.camera_id, start=t + 60, colour="blue")
        self.assertEqual(len(self.ws.store.search_vehicles()), 2)
        self.assertNotIn("possible_match", self.ws.event_types())

    def test_reviewer_can_confirm_a_probable_match(self):
        cam_a, cam_b = self.ws.add_camera("Gate 1"), self.ws.add_camera("North Road")
        engine = self.engine(username="operator")
        self.ocr.next = None
        t = drive_vehicle(engine, self.det, cam_a.camera_id, start=T0)
        drive_vehicle(engine, self.det, cam_b.camera_id, start=t + 60)
        newer, older = self.ws.store.search_vehicles()
        link = self.ws.store.associations_for(older["vehicle_id"], [STATE_PROBABLE])[0]

        survivor = engine.review_association(link["association_id"], accept=True)
        self.assertEqual(survivor, older["vehicle_id"])
        self.assertEqual(len(self.ws.store.search_vehicles()), 1)
        timeline = self.ws.store.vehicle_timeline(survivor)
        self.assertEqual([r["camera_name"] for r in timeline], ["Gate 1", "North Road"])
        self.assertEqual(self.ws.store.get_association(link["association_id"])["reviewed_by"], "operator")
        self.assertIn("association_reviewed", self.ws.event_types())

    def test_plate_read_late_in_a_track_joins_the_known_vehicle(self):
        cam_a, cam_b = self.ws.add_camera("Gate 1"), self.ws.add_camera("North Road")
        engine = self.engine()
        self.ocr.next = ("TS09AB1234", 0.9)
        t = drive_vehicle(engine, self.det, cam_a.camera_id, start=T0)

        # On camera B the plate is unreadable for the first 3 seconds, then becomes clear.
        self.ocr.next = None
        t = drive_vehicle(engine, self.det, cam_b.camera_id, start=t + 60, steps=12, colour="blue",
                          path=((60, 60), (200, 60)), end_track=False)
        self.assertEqual(len(self.ws.store.search_vehicles()), 2)      # logged plate-less meanwhile
        self.ocr.next = ("TS09AB1234", 0.9)
        drive_vehicle(engine, self.det, cam_b.camera_id, start=t, steps=12, colour="blue",
                      path=((200, 60), (420, 200)), size=(180, 120))

        vehicles = self.ws.store.search_vehicles()
        self.assertEqual(len(vehicles), 1)                             # folded into the plated identity
        self.assertEqual(vehicles[0]["plate_norm"], "TS09AB1234")
        self.assertEqual(vehicles[0]["observation_count"], 2)
        self.assertEqual(len(self.ws.store.vehicle_timeline(vehicles[0]["vehicle_id"])), 2)


class MovementEventTests(EngineTestCase):
    def test_entry_event_fires_once_per_vehicle(self):
        gate = self.ws.add_camera("Gate 1", role="entry", zone=ENTRY_LINE)
        engine = self.engine()
        self.ocr.next = ("TS09AB1234", 0.9)
        drive_vehicle(engine, self.det, gate.camera_id, start=T0, steps=60, dt=0.1)     # lingers after crossing
        entries = [e for e in self.ws.events if e["event_type"] == "entry"]
        self.assertEqual(len(entries), 1)
        event = entries[0]
        self.assertEqual((event["camera_name"], event["category"]), ("Gate 1", "movement"))
        self.assertTrue(event["vehicle_id"].startswith("veh_"))
        self.assertEqual(event["details"]["basis"], "line")
        self.assertGreater(event["confidence"], 0.7)
        self.assertIsNotNone(event["evidence_id"])

    def test_same_vehicle_crossing_again_within_cooldown_is_deduplicated(self):
        gate = self.ws.add_camera("Gate 1", role="entry", zone=ENTRY_LINE)
        engine = self.engine(settings={"event_cooldown_seconds": 300})
        self.ocr.next = ("TS09AB1234", 0.9)
        t = drive_vehicle(engine, self.det, gate.camera_id, start=T0)
        t = drive_vehicle(engine, self.det, gate.camera_id, start=t + 20)      # reverses and comes back
        self.assertEqual(self.ws.event_types().count("entry"), 1)
        drive_vehicle(engine, self.det, gate.camera_id, start=t + 400)         # a genuinely later visit
        self.assertEqual(self.ws.event_types().count("entry"), 2)

    def test_event_cooldown_survives_restart(self):
        gate = self.ws.add_camera("Gate 1", role="entry", zone=ENTRY_LINE)
        engine = self.engine(settings={"event_cooldown_seconds": 300})
        self.ocr.next = ("TS09AB1234", 0.9)
        t = drive_vehicle(engine, self.det, gate.camera_id, start=T0)
        engine.stop()
        self.ws.reopen_store()
        self.ws.events.clear()
        engine2 = self.engine(settings={"event_cooldown_seconds": 300})        # fresh process
        drive_vehicle(engine2, self.det, gate.camera_id, start=t + 30)
        self.assertNotIn("entry", self.ws.event_types())

    def test_observation_camera_raises_no_entry_or_exit(self):
        road = self.ws.add_camera("North Road", role="observation")
        engine = self.engine()
        self.ocr.next = ("TS09AB1234", 0.9)
        drive_vehicle(engine, self.det, road.camera_id, start=T0)
        self.assertEqual(self.ws.event_types("movement"), [])

    def test_role_only_entry_is_marked_low_confidence(self):
        gate = self.ws.add_camera("Gate 2", role="entry")                      # no zone drawn
        engine = self.engine()
        self.ocr.next = None
        drive_vehicle(engine, self.det, gate.camera_id, start=T0)
        entry, = [e for e in self.ws.events if e["event_type"] == "entry"]
        self.assertEqual(entry["details"]["basis"], "camera_role")
        self.assertLessEqual(entry["confidence"], 0.5)
        self.assertIn("lower confidence", entry["message"])

    def test_entry_before_plate_read_gets_the_plate_later(self):
        gate = self.ws.add_camera("Gate 1", role="entry", zone=ENTRY_LINE)
        engine = self.engine()
        self.ocr.next = None
        t = drive_vehicle(engine, self.det, gate.camera_id, start=T0, end_track=False)   # crossed, no plate yet
        self.assertEqual(self.ws.event_types().count("entry"), 1)
        self.ocr.next = ("TS09AB1234", 0.9)
        drive_vehicle(engine, self.det, gate.camera_id, start=t, path=((100, 250), (260, 250)),
                      size=(180, 100))
        vehicle = self.ws.store.search_vehicles(plate="TS09AB1234", exact=True)[0]
        timeline = self.ws.store.vehicle_timeline(vehicle["vehicle_id"])
        entry = [r for r in timeline if r["kind"] == "event"][0]
        self.assertEqual(entry["plate_norm"], "TS09AB1234")


class WatchlistTests(EngineTestCase):
    def test_watchlist_hit_matches_regardless_of_spacing(self):
        cam = self.ws.add_camera("Gate 1")
        cloud = FakeDynamo(watchlist=[{"entry_id": "w1", "plate_number": "TS09AB1234", "label": "Stolen car"}])
        engine = self.ws.engine(self.components, db_manager=cloud)
        engine.mirror._refresh_watchlist()                  # normally done by the mirror thread
        self.ocr.next = ("TS 09 AB 1234", 0.9)
        drive_vehicle(engine, self.det, cam.camera_id, start=T0)

        self.assertEqual(len(self.ws.watchlist_hits), 1)
        hit = self.ws.watchlist_hits[0]
        self.assertEqual((hit["label"], hit["camera_name"]), ("Stolen car", "Gate 1"))
        self.assertIn("Gate 1", hit["message"])
        self.assertEqual(self.ws.event_types("alert"), ["watchlist_hit"])
        self.assertTrue(self.ws.observations[0]["watchlist_hit"])

    def test_no_hit_for_other_plates(self):
        cam = self.ws.add_camera("Gate 1")
        cloud = FakeDynamo(watchlist=[{"entry_id": "w1", "plate_number": "KA05MB9102", "label": "x"}])
        engine = self.ws.engine(self.components, db_manager=cloud)
        engine.mirror._refresh_watchlist()
        self.ocr.next = ("TS09AB1234", 0.9)
        drive_vehicle(engine, self.det, cam.camera_id, start=T0)
        self.assertEqual(self.ws.watchlist_hits, [])


class PersistenceAndFailureTests(EngineTestCase):
    def test_history_and_identity_survive_restart(self):
        gate = self.ws.add_camera("Gate 1")
        engine = self.engine()
        self.ocr.next = ("TS09AB1234", 0.9)
        t = drive_vehicle(engine, self.det, gate.camera_id, start=T0)
        first_id = self.ws.store.search_vehicles(plate="TS09AB1234")[0]["vehicle_id"]
        engine.stop()

        store = self.ws.reopen_store()                               # "restart the application"
        self.assertEqual([c.name for c in self.ws.registry.list()], ["Gate 1"])
        self.assertEqual(store.search_vehicles(plate="TS09AB1234")[0]["vehicle_id"], first_id)
        self.assertEqual(len(store.vehicle_timeline(first_id)), 1)

        engine2 = self.engine()
        drive_vehicle(engine2, self.det, gate.camera_id, start=t + 86400)      # same car, next day
        vehicles = store.search_vehicles(plate="TS09AB1234")
        self.assertEqual([v["vehicle_id"] for v in vehicles], [first_id])      # same identity, no duplicate
        self.assertEqual(len(store.vehicle_timeline(first_id)), 2)

    def test_open_tracks_are_saved_on_shutdown(self):
        gate = self.ws.add_camera("Gate 1")
        engine = self.engine()
        self.ocr.next = None
        drive_vehicle(engine, self.det, gate.camera_id, start=T0, steps=4, end_track=False)
        self.assertEqual(self.ws.store.stats()["observations"], 0)       # still within the wait window
        engine._is_running = True
        engine.stop()
        self.assertEqual(self.ws.store.stats()["observations"], 1)       # not lost when the app closes

    def test_cloud_outage_does_not_stop_detection_and_syncs_later(self):
        gate = self.ws.add_camera("Gate 1", role="entry", zone=ENTRY_LINE)
        cloud = FakeDynamo(fail=True)
        engine = self.ws.engine(self.components, db_manager=cloud)
        mirror = engine.mirror
        self.ocr.next = ("TS09AB1234", 0.9)
        drive_vehicle(engine, self.det, gate.camera_id, start=T0)

        while not mirror._queue.empty():                    # run the mirror's queue on this thread
            mirror._handle(mirror._queue.get_nowait())
        self.assertEqual(self.ws.store.stats()["observations"], 1)       # local history is intact
        self.assertEqual(len(self.ws.store.unsynced_observations()), 1)
        self.assertEqual(cloud.observations, {})
        self.assertGreater(mirror.failed_count, 0)

        cloud.fail = False                                  # connectivity returns
        mirror._backoff_until = 0.0
        mirror._last_sweep = 0.0
        mirror._housekeeping()
        self.assertEqual(self.ws.store.unsynced_observations(), [])
        self.assertEqual(len(cloud.observations), 1)
        self.assertEqual(len(cloud.events), 1)                           # the entry event
        mirrored = next(iter(cloud.observations.values()))
        self.assertEqual((mirrored["plate_norm"], mirrored["camera_name"]), ("TS09AB1234", "Gate 1"))
        self.assertNotIn("synced", mirrored)
        # The original detections table still gets its record for the web dashboard.
        self.assertEqual([d["plate_number"] for d in cloud.detections], ["TS 09 AB 1234"])
        self.assertEqual(cloud.detections[0]["camera_source"], "Gate 1")

    def test_no_database_manager_at_all(self):
        gate = self.ws.add_camera("Gate 1")
        engine = self.ws.engine(self.components, db_manager=None)        # offline mode
        self.ocr.next = ("TS09AB1234", 0.9)
        drive_vehicle(engine, self.det, gate.camera_id, start=T0)
        self.assertEqual(len(self.ws.store.search_vehicles(plate="TS09AB1234")), 1)

    def test_local_storage_failure_is_reported_not_fatal(self):
        gate = self.ws.add_camera("Gate 1")
        engine = self.engine()
        self.ocr.next = ("TS09AB1234", 0.9)
        original = self.ws.store.add_observation
        failures = {"left": 1}

        def flaky(obs):
            if failures["left"] > 0:
                failures["left"] -= 1
                raise sqlite3.OperationalError("disk I/O error")
            return original(obs)

        self.ws.store.add_observation = flaky
        drive_vehicle(engine, self.det, gate.camera_id, start=T0, steps=40, dt=0.25)   # must not raise
        self.assertIn("storage_error", self.ws.event_types("system"))
        self.assertEqual(self.ws.store.stats()["observations"], 1)       # retried once storage recovered
        self.assertEqual(self.ws.store.stats()["vehicles"], 1)           # ...without a duplicate identity
        self.assertEqual(self.ws.store.stats()["evidence"], 1)

    def test_detector_failure_is_contained(self):
        class Broken:
            def detect_vehicles(self, frame):
                raise RuntimeError("model crashed")

        gate = self.ws.add_camera("Gate 1")
        engine = self.ws.engine(PipelineComponents(vehicle_detector=Broken()))
        with self.assertRaises(RuntimeError):
            engine.process_frame(gate.camera_id, make_frame(), T0)
        engine._report_error("processing_error", "model crashed", gate.camera_id)
        engine._report_error("processing_error", "model crashed", gate.camera_id)      # rate-limited
        self.assertEqual(self.ws.event_types("system"), ["processing_error"])

    def test_raw_feed_mode_without_detector(self):
        gate = self.ws.add_camera("Gate 1")
        engine = self.ws.engine(PipelineComponents())                    # model unavailable
        engine.process_frame(gate.camera_id, make_frame([(100, 100, 240, 190, "red")]), T0)
        self.assertEqual(self.ws.store.stats()["observations"], 0)
        self.assertEqual(engine.get_overlays(gate.camera_id)["items"], [])


class LiveStreamTests(unittest.TestCase):
    """The threaded path: real CameraStream threads on simulated capture devices."""

    def setUp(self):
        self.ws = Workspace()
        self.sources = {}

    def tearDown(self):
        self.ws.cleanup()

    def moving_vehicle(self, colour):
        def frame_fn(i):
            y = 40 + (i * 4) % 220
            return make_frame([(200, y, 340, y + 90, colour)])
        return frame_fn

    def factory(self, source):
        return self.sources[source]()

    def start(self, detector=None, ocr=None):
        components = PipelineComponents(vehicle_detector=detector or RectangleDetector(),
                                        ocr_reader=ocr or FakeOCRReader("TS09AB1234", 0.9),
                                        color_classifier=FakeColorClassifier())
        engine = self.ws.engine(components, synchronous=False, capture_factory=self.factory)
        engine.start()
        return engine

    def test_multiple_cameras_run_concurrently_and_one_failure_is_isolated(self):
        good_a = self.ws.add_camera("Gate 1", "10", inference_interval_ms=50)
        good_b = self.ws.add_camera("North Road", "11", inference_interval_ms=50)
        dead = self.ws.add_camera("Exit Gate", "rtsp://admin:pw@10.0.0.9/live", inference_interval_ms=50)
        self.sources = {10: lambda: FakeCapture(self.moving_vehicle("red")),
                        11: lambda: FakeCapture(self.moving_vehicle("blue")),
                        "rtsp://admin:pw@10.0.0.9/live": lambda: FakeCapture(opened=False)}
        engine = self.start()

        self.assertTrue(wait_for(lambda: engine.camera_status(good_a.camera_id)["status"] == "online"
                                 and engine.camera_status(good_b.camera_id)["status"] == "online"))
        self.assertTrue(wait_for(lambda: engine.camera_status(dead.camera_id)["status"] == "offline"))
        # Both healthy cameras produce frames, overlays and observations despite the dead one.
        self.assertTrue(wait_for(lambda: all(
            engine.get_overlays(c.camera_id) and engine.get_overlays(c.camera_id)["items"]
            for c in (good_a, good_b)), timeout=10))
        self.assertTrue(wait_for(lambda: self.ws.store.stats()["observations"] >= 2, timeout=10))
        self.assertIsNone(engine.get_frame(dead.camera_id)[0])
        self.assertIsNotNone(engine.get_frame(good_a.camera_id)[0])

        offline = [e for e in self.ws.events if e["event_type"] == "camera_offline"]
        self.assertEqual([e["camera_name"] for e in offline], ["Exit Gate"])
        self.assertTrue(all("pw" not in e["message"] for e in self.ws.events))     # no credentials leak
        self.assertEqual(self.ws.store.camera_health(dead.camera_id)[0]["status"], "offline")
        stats = engine.get_stats()
        self.assertEqual((stats["cameras_enabled"], stats["cameras_online"]), (3, 2))
        self.assertGreater(stats["ai_fps_total"], 0)

    def test_camera_recovery_raises_disconnect_and_reconnect_events(self):
        cam = self.ws.add_camera("Gate 1", "10", inference_interval_ms=50)
        opens = []

        def source():
            opens.append(1)
            return FakeCapture(self.moving_vehicle("red"), fail_after=8 if len(opens) == 1 else None)

        self.sources = {10: source}
        engine = self.start()
        self.assertTrue(wait_for(lambda: "camera_disconnected" in self.ws.event_types("camera"), timeout=10))
        self.assertTrue(wait_for(lambda: self.ws.event_types("camera").count("camera_online") >= 2, timeout=10))
        messages = [e["message"] for e in self.ws.events if e["event_type"] == "camera_online"]
        self.assertEqual(messages[:2], ["Camera connected", "Camera reconnected"])
        self.assertEqual(engine.camera_status(cam.camera_id)["status"], "online")

    def test_enable_disable_add_remove_at_runtime(self):
        cam_a = self.ws.add_camera("Gate 1", "10", inference_interval_ms=50)
        self.sources = {10: lambda: FakeCapture(self.moving_vehicle("red")),
                        11: lambda: FakeCapture(self.moving_vehicle("blue"))}
        engine = self.start()
        self.assertTrue(wait_for(lambda: engine.camera_status(cam_a.camera_id)["status"] == "online"))

        cam_b = self.ws.add_camera("North Road", "11", inference_interval_ms=50)      # add while running
        engine.sync_cameras()
        self.assertTrue(wait_for(lambda: engine.camera_status(cam_b.camera_id)["status"] == "online"))

        self.ws.registry.set_enabled(cam_a.camera_id, False)                          # disable
        engine.sync_cameras()
        self.assertEqual(engine.camera_status(cam_a.camera_id)["status"], "disabled")
        self.assertIsNone(engine.get_frame(cam_a.camera_id)[0])
        self.assertEqual(engine.get_stats()["cameras_enabled"], 1)

        self.ws.registry.set_enabled(cam_a.camera_id, True)                           # enable again
        engine.sync_cameras()
        self.assertTrue(wait_for(lambda: engine.camera_status(cam_a.camera_id)["status"] == "online"))

        self.ws.registry.remove(cam_b.camera_id)                                      # remove
        engine.sync_cameras()
        self.assertEqual(engine.camera_status(cam_b.camera_id)["status"], "unassigned")
        self.assertEqual(engine.get_stats()["cameras_enabled"], 1)

    def test_shutdown_stops_every_worker_thread(self):
        for i in range(6):
            self.ws.add_camera(f"Cam {i}", str(20 + i), inference_interval_ms=50)
        self.sources = {20 + i: (lambda: FakeCapture(self.moving_vehicle("red"))) for i in range(6)}
        before = {t.name for t in threading.enumerate()}
        engine = self.start()
        self.assertTrue(wait_for(lambda: engine.get_stats()["cameras_online"] == 6))
        self.assertTrue(wait_for(lambda: engine.get_stats()["frames_processed"] > 12))
        started = time.time()
        engine.stop()
        self.assertLess(time.time() - started, 10)
        leftover = {t.name for t in threading.enumerate() if t.name.startswith("Sentrix")} - before
        self.assertEqual(leftover, set())
        self.assertFalse(engine._is_running)

    def test_many_cameras_share_one_detector(self):
        detector = RectangleDetector()
        n = 16
        for i in range(n):
            self.ws.add_camera(f"Cam {i}", str(40 + i), inference_interval_ms=200)
        self.sources = {40 + i: (lambda: FakeCapture(self.moving_vehicle("red"))) for i in range(n)}
        engine = self.start(detector=detector)
        self.assertTrue(wait_for(lambda: engine.get_stats()["cameras_online"] == n, timeout=10))
        calls_before = detector.calls
        time.sleep(2.0)
        ai_passes = detector.calls - calls_before
        frames_captured = sum(engine.get_frame(c.camera_id)[1] for c in self.ws.registry.list())
        # Capture runs freely on every camera; AI is rationed by the per-camera interval:
        # 16 cameras x 2 s / 0.2 s = at most ~160 passes, far fewer than the frames captured.
        self.assertLessEqual(ai_passes, 190)
        self.assertGreater(ai_passes, 20)
        self.assertGreater(frames_captured, ai_passes)
        # Every camera got its share - none starved.
        self.assertTrue(wait_for(lambda: all(engine.camera_status(c.camera_id)["ai_fps"] > 0
                                             for c in self.ws.registry.list())))

    def test_selected_camera_gets_priority(self):
        slow = [self.ws.add_camera(f"Cam {i}", str(60 + i), inference_interval_ms=1000) for i in range(4)]
        self.sources = {60 + i: (lambda: FakeCapture(self.moving_vehicle("red"))) for i in range(4)}
        engine = self.start()
        self.assertTrue(wait_for(lambda: engine.get_stats()["cameras_online"] == 4))
        engine.set_priority_camera(slow[0].camera_id)
        time.sleep(2.5)
        chosen = engine.camera_status(slow[0].camera_id)["ai_fps"]
        other = engine.camera_status(slow[1].camera_id)["ai_fps"]
        self.assertGreater(chosen, other * 2)


if __name__ == "__main__":
    unittest.main()
