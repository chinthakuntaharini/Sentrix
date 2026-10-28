import unittest

from multicam.zones import (EVENT_ENTRY, EVENT_EXIT, EVENT_ZONE, EventDeduplicator, ZoneMonitor,
                            crossing_direction, point_in_polygon)

LINE = {"type": "line", "points": [[0.0, 0.5], [1.0, 0.5]], "direction": "any"}
SQUARE = {"type": "polygon", "points": [[0.3, 0.3], [0.7, 0.3], [0.7, 0.7], [0.3, 0.7]], "direction": "any"}


def walk(monitor, track_id, points):
    return [c for c in (monitor.update(track_id, p) for p in points) if c]


class GeometryTests(unittest.TestCase):
    def test_crossing_direction(self):
        a, b = (0.0, 0.5), (1.0, 0.5)
        self.assertEqual(crossing_direction((0.5, 0.3), (0.5, 0.7), a, b), "forward")
        self.assertEqual(crossing_direction((0.5, 0.7), (0.5, 0.3), a, b), "reverse")
        self.assertIsNone(crossing_direction((0.5, 0.1), (0.5, 0.4), a, b))       # never reached the line
        self.assertIsNone(crossing_direction((0.1, 0.3), (0.9, 0.3), a, b))       # moved parallel to it

    def test_short_line_is_not_crossed_outside_its_ends(self):
        a, b = (0.4, 0.5), (0.6, 0.5)
        self.assertIsNone(crossing_direction((0.9, 0.3), (0.9, 0.7), a, b))

    def test_point_in_polygon(self):
        square = [tuple(p) for p in SQUARE["points"]]
        self.assertTrue(point_in_polygon((0.5, 0.5), square))
        self.assertFalse(point_in_polygon((0.1, 0.5), square))


class ZoneMonitorTests(unittest.TestCase):
    def test_entry_fires_once_while_vehicle_stays_in_view(self):
        monitor = ZoneMonitor("entry", LINE)
        points = [(0.5, 0.2 + i * 0.05) for i in range(14)]          # crosses y=0.5 once, keeps moving
        events = walk(monitor, 1, points)
        self.assertEqual([e.event_type for e in events], [EVENT_ENTRY])
        self.assertEqual(events[0].basis, "line")

    def test_vehicle_jittering_on_the_line_fires_once(self):
        monitor = ZoneMonitor("entry", LINE)
        events = walk(monitor, 1, [(0.5, 0.48), (0.5, 0.52), (0.5, 0.48), (0.5, 0.52), (0.5, 0.49)])
        self.assertEqual(len(events), 1)

    def test_no_event_without_crossing(self):
        monitor = ZoneMonitor("entry", LINE)
        self.assertEqual(walk(monitor, 1, [(0.5, 0.1), (0.5, 0.2), (0.5, 0.3), (0.5, 0.4)]), [])

    def test_configured_direction_is_respected(self):
        inbound = dict(LINE, direction="forward")
        monitor = ZoneMonitor("entry", inbound)
        self.assertEqual(walk(monitor, 1, [(0.5, 0.7), (0.5, 0.3)]), [])          # leaving: not an entry
        self.assertEqual([e.event_type for e in walk(monitor, 2, [(0.5, 0.3), (0.5, 0.7)])], [EVENT_ENTRY])

    def test_gate_camera_distinguishes_entry_and_exit(self):
        monitor = ZoneMonitor("gate", LINE)
        self.assertEqual([e.event_type for e in walk(monitor, 1, [(0.5, 0.3), (0.5, 0.7)])], [EVENT_ENTRY])
        self.assertEqual([e.event_type for e in walk(monitor, 2, [(0.5, 0.7), (0.5, 0.3)])], [EVENT_EXIT])
        flipped = ZoneMonitor("gate", dict(LINE, direction="reverse"))
        self.assertEqual([e.event_type for e in walk(flipped, 1, [(0.5, 0.3), (0.5, 0.7)])], [EVENT_EXIT])

    def test_exit_role_and_observation_role(self):
        self.assertEqual([e.event_type for e in walk(ZoneMonitor("exit", LINE), 1, [(0.5, 0.3), (0.5, 0.7)])],
                         [EVENT_EXIT])
        self.assertEqual([e.event_type for e in walk(ZoneMonitor("junction", LINE), 1, [(0.5, 0.3), (0.5, 0.7)])],
                         [EVENT_ZONE])

    def test_polygon_needs_an_outside_to_inside_move(self):
        monitor = ZoneMonitor("entry", SQUARE)
        events = walk(monitor, 1, [(0.1, 0.5), (0.2, 0.5), (0.4, 0.5), (0.5, 0.5), (0.6, 0.5)])
        self.assertEqual([(e.event_type, e.basis) for e in events], [(EVENT_ENTRY, "polygon")])
        # A vehicle that is first seen already inside gives no crossing evidence.
        self.assertEqual(walk(ZoneMonitor("entry", SQUARE), 1, [(0.5, 0.5), (0.52, 0.5), (0.55, 0.5)]), [])

    def test_observation_camera_without_zone_never_reports_entry_or_exit(self):
        for role in ("observation", "junction", "parking", "gate"):
            monitor = ZoneMonitor(role, None)
            self.assertEqual(walk(monitor, 1, [(0.5, 0.1 * i) for i in range(10)]), [], role)

    def test_role_only_entry_is_low_confidence_and_single(self):
        monitor = ZoneMonitor("entry", None)
        events = walk(monitor, 1, [(0.5, 0.1 * i) for i in range(10)])
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0].basis, "camera_role")
        line_event = walk(ZoneMonitor("entry", LINE), 1, [(0.5, 0.3), (0.5, 0.7)])[0]
        self.assertLess(events[0].confidence, line_event.confidence)
        # ...and not on the very first sighting.
        self.assertEqual(walk(ZoneMonitor("entry", None), 1, [(0.5, 0.1)]), [])

    def test_forget_releases_track_state(self):
        monitor = ZoneMonitor("entry", LINE)
        walk(monitor, 7, [(0.5, 0.3), (0.5, 0.7)])
        monitor.forget(7)
        self.assertEqual((monitor._prev, monitor._fired, monitor._updates), ({}, {}, {}))


class DeduplicatorTests(unittest.TestCase):
    def test_cooldown(self):
        dedup = EventDeduplicator(cooldown_seconds=60)
        key = dedup.key("entry", "gate1", "TS09AB1234")
        self.assertTrue(dedup.should_emit(key, 1000.0))
        self.assertFalse(dedup.should_emit(key, 1030.0))
        self.assertTrue(dedup.should_emit(key, 1061.0))

    def test_keys_are_independent(self):
        dedup = EventDeduplicator(cooldown_seconds=60)
        self.assertTrue(dedup.should_emit(dedup.key("entry", "gate1", "A"), 0))
        self.assertTrue(dedup.should_emit(dedup.key("exit", "gate1", "A"), 1))
        self.assertTrue(dedup.should_emit(dedup.key("entry", "gate2", "A"), 2))
        self.assertTrue(dedup.should_emit(dedup.key("entry", "gate1", "B"), 3))

    def test_persistent_lookup_survives_restart(self):
        stored = {"entry|gate1|A": 1000.0}
        dedup = EventDeduplicator(cooldown_seconds=60, last_event_lookup=stored.get)   # fresh process
        self.assertFalse(dedup.should_emit("entry|gate1|A", 1030.0))
        self.assertTrue(dedup.should_emit("entry|gate1|A", 1100.0))

    def test_mark(self):
        dedup = EventDeduplicator(cooldown_seconds=60)
        dedup.mark("entry|gate1|PLATE", 500.0)
        self.assertFalse(dedup.should_emit("entry|gate1|PLATE", 520.0))


if __name__ == "__main__":
    unittest.main()
