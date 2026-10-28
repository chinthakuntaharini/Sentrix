"""
The snapshot check that decides a vehicle's one published plate (multicam.plate_verify).

The readings are scripted: these tests prove the decision rules, not OCR accuracy.
"""

import unittest

import numpy as np

from multicam.ocr_cascade import OCRCascade, OCRResult
from multicam.plate_text import PlateAggregator
from multicam.plate_verify import (VERIFY_MATCH, VERIFY_NONE, VERIFY_SNAPSHOT, VERIFY_VIDEO, decide,
                                   verify_plate, video_only)


def vote(*readings):
    agg = PlateAggregator()
    for i, (text, conf) in enumerate(readings):
        agg.add_reading(text, conf, "EasyOCR", 100, i)
    return agg.consensus()


class ScriptedCascade(OCRCascade):
    """Answers every careful (snapshot) reading with the scripted results."""

    def __init__(self, answers):
        super().__init__(primary=object())
        self.answers, self.crops = answers, []

    def read_thorough(self, plate_crop, allow_cloud=False):
        self.crops.append(plate_crop.shape)
        return [OCRResult(text, conf, engine) for text, conf, engine in self.answers]


class DecisionTests(unittest.TestCase):
    def test_agreement_is_published_with_more_confidence(self):
        video = vote(("TS09AB1234", 0.7), ("TS09AB1234", 0.72))
        snapshot = vote(("TS09AB1234", 0.95), ("TS09AB1234", 0.9))
        result, outcome = decide(video, snapshot)
        self.assertEqual((result.text_norm, outcome), ("TS09AB1234", VERIFY_MATCH))
        self.assertTrue(result.reliable)
        self.assertGreater(result.confidence, max(video.confidence, snapshot.confidence))

    def test_snapshot_settles_an_ocr_confusion(self):
        # The video kept reading Q as 0; the sharper snapshot shows the Q.
        video = vote(("DL7C01939", 0.81), ("DL7C01939", 0.73))
        snapshot = vote(("DL7CQ1939", 0.95), ("DL7CQ1939", 0.93))
        result, outcome = decide(video, snapshot)
        self.assertEqual((result.text_norm, outcome), ("DL7CQ1939", VERIFY_MATCH))

    def test_credible_snapshot_wins_a_disagreement(self):
        video = vote(("TS07HR6824", 0.45))                       # weak and wrong
        snapshot = vote(("TS67HR6824", 0.96), ("TS67HR6824", 0.94))
        result, outcome = decide(video, snapshot)
        self.assertEqual((result.text_norm, outcome), ("TS67HR6824", VERIFY_SNAPSHOT))
        self.assertTrue(result.reliable)

    def test_weak_snapshot_does_not_overturn_a_reliable_video_result(self):
        video = vote(("TS09AB1234", 0.85), ("TS09AB1234", 0.88), ("TS09AB1234", 0.86))
        snapshot = vote(("KA05MB9102", 0.5))                     # e.g. the next car's plate, barely read
        result, outcome = decide(video, snapshot)
        self.assertEqual((result.text_norm, outcome), ("TS09AB1234", VERIFY_VIDEO))

    def test_nothing_readable_means_no_plate(self):
        result, outcome = decide(vote(), vote())
        self.assertFalse(result)
        self.assertEqual(outcome, VERIFY_NONE)

    def test_two_weak_results_never_make_a_sure_one(self):
        video = vote(("TS09AB1234", 0.3), ("TS09AB1234", 0.3))
        snapshot = vote(("TS09AB1234", 0.3), ("TS09AB1234", 0.3), ("TS09AB1234", 0.3))
        result, _ = decide(video, snapshot)
        self.assertFalse(result.reliable)
        self.assertLessEqual(result.confidence, 0.55 + 1e-9)


class VerifyPlateTests(unittest.TestCase):
    def setUp(self):
        self.plate = np.full((40, 140, 3), 220, dtype=np.uint8)

    def test_reads_the_kept_plate_views_and_keeps_every_reading(self):
        cascade = ScriptedCascade([("TS09AB1234", 0.95, "PaddleOCR"), ("TSO9AB1234", 0.6, "EasyOCR")])
        video = vote(("TS09AB1284", 0.55))
        result = verify_plate(video, [(self.plate, 1.0), (self.plate, 1.0), (self.plate, 1.0)], [], cascade,
                              max_crops=2)
        self.assertEqual(len(cascade.crops), 2)                  # bounded work per vehicle
        self.assertEqual(result.consensus.text_norm, "TS09AB1234")
        self.assertEqual(result.outcome, VERIFY_SNAPSHOT)
        self.assertEqual(len(result.readings), 4)               # audit trail: every snapshot reading

    def test_crops_that_may_not_be_plates_count_for_less(self):
        cascade = ScriptedCascade([("TS09AB1234", 0.9, "PaddleOCR")])
        trusted = verify_plate(vote(), [(self.plate, 1.0)], [], cascade)
        doubtful = verify_plate(vote(), [(self.plate, 0.6)], [], cascade)
        self.assertGreater(trusted.snapshot.confidence, doubtful.snapshot.confidence)

    def test_without_ocr_the_video_result_stands(self):
        video = vote(("TS09AB1234", 0.9), ("TS09AB1234", 0.9))
        result = verify_plate(video, [(self.plate, 1.0)], [], None)
        self.assertEqual((result.consensus.text_norm, result.outcome), ("TS09AB1234", VERIFY_VIDEO))
        self.assertEqual(video_only(vote(("EMSES", 0.12))).outcome, VERIFY_NONE)


if __name__ == "__main__":
    unittest.main()
