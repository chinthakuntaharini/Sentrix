"""
The snapshot check that decides a vehicle's one published plate (multicam.plate_verify).

The readings are scripted: these tests prove the decision rules, not OCR accuracy.
"""

import unittest

import numpy as np

from multicam.ocr_cascade import OCRCascade, OCRResult
from multicam.plate_image import plate_cut_off, plate_readable
from multicam.plate_text import PlateAggregator
from multicam.plate_verify import (VERIFY_MATCH, VERIFY_NONE, VERIFY_SNAPSHOT, VERIFY_VIDEO, decide,
                                   verify_plate, video_only)
from ocr.multi_path_plate_extractor import MultiPathPlateExtractor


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


class PlateStub:
    """Plate detector that 'finds' one fixed box in whatever image it is given."""

    def __init__(self, box):
        self.box = box

    def locate(self, image, max_candidates=2):
        x1, y1, x2, y2 = self.box
        return [(image[y1:y2, x1:x2], 0.9, 1.0)]

    def detect_plate_candidates(self, image, max_candidates=2):
        x1, y1, x2, y2 = self.box
        return [(image[y1:y2, x1:x2], self.box, 0.9)]


class ReadableViewTests(unittest.TestCase):
    """Only plates that can be read correctly are read at all."""

    SNAPSHOT = np.full((240, 320, 3), 128, dtype=np.uint8)

    def read(self, box, edges=None):
        cascade = ScriptedCascade([("TS09AB1234", 0.95, "PaddleOCR")])
        result = verify_plate(vote(), [], [self.SNAPSHOT], cascade, PlateStub(box),
                              snapshot_edges=[edges] if edges else None)
        return result, cascade

    def test_a_plate_with_too_few_pixels_is_not_read(self):
        self.assertTrue(plate_readable(np.zeros((30, 110, 3), np.uint8)))
        self.assertFalse(plate_readable(np.zeros((12, 40, 3), np.uint8)))
        result, cascade = self.read((100, 150, 140, 162))            # 40 x 12 px
        self.assertEqual((result.outcome, cascade.crops), (VERIFY_NONE, []))

    def test_a_plate_inside_the_picture_is_read(self):
        result, cascade = self.read((100, 150, 220, 185), edges=(False, False, True, False))
        self.assertEqual(result.consensus.text_norm, "TS09AB1234")
        self.assertEqual(len(cascade.crops), 1)

    def test_a_plate_cut_off_by_the_frame_border_is_not_read(self):
        # The vehicle is still entering from the right: the visible part of its plate would
        # read, cleanly and repeatedly, as a shorter registration.
        box = (210, 150, 320, 185)
        self.assertTrue(plate_cut_off(self.SNAPSHOT, self.SNAPSHOT[150:185, 210:320], (False, False, True, False)))
        result, cascade = self.read(box, edges=(False, False, True, False))
        self.assertEqual((result.outcome, cascade.crops), (VERIFY_NONE, []))
        # The same box at a border that is not the frame's (the next car hides the rest) is still read.
        result, cascade = self.read(box, edges=(True, False, False, False))
        self.assertEqual(len(cascade.crops), 1)


class ExtractorTests(unittest.TestCase):
    """The on-demand second look returns registrations only, in a bounded number of OCR calls."""

    class Reader:
        def __init__(self, text, conf=0.9):
            self.text, self.conf, self.calls = text, conf, 0

        def extract_with_confidence(self, image):
            self.calls += 1
            return self.text, self.conf

    def extract(self, text):
        reader = self.Reader(text)
        extractor = MultiPathPlateExtractor(reader, PlateStub((100, 150, 220, 185)))
        return extractor.extract(np.full((240, 320, 3), 128, dtype=np.uint8)), reader

    def test_a_registration_is_returned(self):
        (display, norm, confidence, _method), reader = self.extract("TS09AB1234")
        self.assertEqual((display, norm), ("TS 09 AB 1234", "TS09AB1234"))
        self.assertGreaterEqual(confidence, 0.6)
        self.assertLessEqual(reader.calls, 4)

    def test_other_text_on_a_vehicle_is_not_a_plate(self):
        (display, norm, confidence, _method), reader = self.extract("SVKMSCHOOL22")
        self.assertEqual((display, norm, confidence), (None, None, 0.0))
        self.assertLessEqual(reader.calls, 4)


if __name__ == "__main__":
    unittest.main()
