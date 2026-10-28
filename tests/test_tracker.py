import unittest

from multicam.tracker import (ByteTracker, Detection, EVENT_APPEARED, EVENT_ENDED, EVENT_LOST,
                              EVENT_REAPPEARED, classes_compatible, iou)


def det(x, y, w=100, h=60, conf=0.9, cls="car"):
    return Detection((float(x), float(y), float(x + w), float(y + h)), conf, cls)


class TrackerTests(unittest.TestCase):
    def test_one_track_for_a_vehicle_that_stays_visible(self):
        tracker = ByteTracker()
        ids, appeared = set(), 0
        for i in range(30):
            active, events = tracker.update([det(50 + i * 8, 100)], i * 0.1)
            ids.update(t.track_id for t in active)
            appeared += sum(1 for kind, _ in events if kind == EVENT_APPEARED)
        self.assertEqual(len(ids), 1)            # not a new vehicle every frame
        self.assertEqual(appeared, 1)

    def test_two_vehicles_keep_separate_ids(self):
        tracker = ByteTracker()
        seen = {}
        for i in range(20):
            active, _ = tracker.update([det(40 + i * 6, 60), det(400 - i * 6, 220, cls="motorcycle")], i * 0.1)
            for t in active:
                seen.setdefault(t.cls, set()).add(t.track_id)
        self.assertEqual(len(seen["car"]), 1)
        self.assertEqual(len(seen["motorcycle"]), 1)
        self.assertNotEqual(seen["car"], seen["motorcycle"])

    def test_crossing_vehicles_do_not_swap_ids(self):
        tracker = ByteTracker()
        first = {}
        switches = 0
        for i in range(40):
            a = det(20 + i * 12, 100)               # left -> right
            b = det(500 - i * 12, 190)              # right -> left, different lane
            active, _ = tracker.update([a, b], i * 0.1)
            for t in active:
                lane = "top" if t.bbox[1] < 150 else "bottom"
                if lane in first and first[lane] != t.track_id:
                    switches += 1
                first.setdefault(lane, t.track_id)
        self.assertEqual(switches, 0)

    def test_lifecycle_lost_reappear_end(self):
        tracker = ByteTracker(max_lost_seconds=1.0)
        kinds = []
        t = 0.0
        for _ in range(5):
            _, events = tracker.update([det(100, 100)], t)
            kinds += [k for k, _ in events]
            t += 0.1
        _, events = tracker.update([], t)                     # briefly occluded
        kinds += [k for k, _ in events]
        t += 0.3
        _, events = tracker.update([det(110, 100)], t)        # back within the timeout
        kinds += [k for k, _ in events]
        self.assertEqual(kinds, [EVENT_APPEARED, EVENT_LOST, EVENT_REAPPEARED])
        track_id = next(iter(tracker.tracks))

        _, events = tracker.update([], t + 0.2)
        _, events2 = tracker.update([], t + 2.0)              # gone for longer than the timeout
        ended = [tr for k, tr in events + events2 if k == EVENT_ENDED]
        self.assertEqual([tr.track_id for tr in ended], [track_id])
        self.assertEqual(tracker.tracks, {})

        active, _ = tracker.update([det(110, 100)], t + 5.0)
        active, _ = tracker.update([det(112, 100)], t + 5.1)
        self.assertNotEqual(active[0].track_id, track_id)     # a later visit is a new local track

    def test_single_spurious_detection_never_becomes_a_track(self):
        tracker = ByteTracker()
        _, events = tracker.update([det(300, 200)], 0.0)
        _, events2 = tracker.update([], 0.1)
        _, events3 = tracker.update([], 5.0)
        self.assertEqual(events + events2 + events3, [])
        self.assertEqual(tracker.tracks, {})

    def test_low_confidence_continues_but_never_starts_a_track(self):
        tracker = ByteTracker(high_thresh=0.5, low_thresh=0.1)
        tracker.update([det(100, 100, conf=0.3)], 0.0)
        self.assertEqual(tracker.tracks, {})                  # weak detection alone: no track
        tracker.update([det(100, 100, conf=0.9)], 0.1)
        tracker.update([det(104, 100, conf=0.9)], 0.2)
        active, events = tracker.update([det(108, 100, conf=0.3)], 0.3)   # blurred frame
        self.assertEqual(len(active), 1)
        self.assertEqual(events, [])
        self.assertEqual(len(tracker.tracks), 1)

    def test_low_frame_rate_uses_distance_fallback(self):
        tracker = ByteTracker()
        ids = set()
        # ~1 AI pass per second: the box no longer overlaps its previous position.
        for i in range(6):
            active, _ = tracker.update([det(20 + i * 110, 100)], float(i))
            ids.update(t.track_id for t in active)
        self.assertEqual(len(ids), 1)

    def test_class_gating(self):
        self.assertTrue(classes_compatible("car", "truck"))
        self.assertFalse(classes_compatible("car", "motorcycle"))
        tracker = ByteTracker()
        tracker.update([det(100, 100, cls="car")], 0.0)
        car, = tracker.update([det(100, 100, cls="car")], 0.1)[0]
        active, _ = tracker.update([det(100, 100, cls="motorcycle")], 0.2)
        # A motorcycle is not that car: the car track is not continued, a new one starts.
        self.assertFalse(car.updated)
        self.assertEqual([t.cls for t in active], ["motorcycle"])
        self.assertNotEqual(active[0].track_id, car.track_id)
        self.assertFalse(active[0].is_confirmed)

    def test_iou(self):
        self.assertAlmostEqual(iou((0, 0, 10, 10), (0, 0, 10, 10)), 1.0)
        self.assertEqual(iou((0, 0, 10, 10), (20, 20, 30, 30)), 0.0)
        self.assertAlmostEqual(iou((0, 0, 10, 10), (5, 0, 15, 10)), 1 / 3, places=4)


if __name__ == "__main__":
    unittest.main()
