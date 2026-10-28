import unittest

import cv2
import numpy as np

from multicam.ocr_cascade import OCRCascade
from multicam.plate_image import enhance_plate, prepare_plate, rectify_plate, sharpness
from multicam.plate_text import (FORMAT_BHARAT, FORMAT_INDIAN, FORMAT_INVALID, FORMAT_OTHER,
                                 PlateAggregator, classify_format, format_display, normalize_plate,
                                 plate_distance, plate_similarity)


class NormalisationTests(unittest.TestCase):
    def test_normalize(self):
        self.assertEqual(normalize_plate(" ts 09-ab 1234 "), "TS09AB1234")
        self.assertEqual(normalize_plate("IND TS09AB1234"), "TS09AB1234")
        self.assertEqual(normalize_plate(None), "")

    def test_formats(self):
        self.assertEqual(classify_format("TS09AB1234"), FORMAT_INDIAN)
        self.assertEqual(classify_format("MH12A1234"), FORMAT_INDIAN)
        self.assertEqual(classify_format("22BH1234AA"), FORMAT_BHARAT)
        self.assertEqual(classify_format("XX09AB1234"), FORMAT_OTHER)     # XX is not a state code
        self.assertEqual(classify_format("77CD1234"), FORMAT_OTHER)       # special registration kept
        self.assertEqual(classify_format("ABCDEF"), FORMAT_INVALID)       # no digits
        self.assertEqual(classify_format("A1"), FORMAT_INVALID)
        self.assertEqual(classify_format("0000"), FORMAT_INVALID)         # a bay number, not a plate
        self.assertEqual(classify_format("8197"), FORMAT_INVALID)         # half a plate

    def test_display(self):
        self.assertEqual(format_display("TS09AB1234"), "TS 09 AB 1234")
        self.assertEqual(format_display("22BH1234AA"), "22 BH 1234 AA")
        self.assertEqual(format_display("77CD1234"), "77CD1234")

    def test_distance_weights_ocr_confusions(self):
        self.assertEqual(plate_distance("TS09AB1234", "TS09AB1234"), 0.0)
        self.assertEqual(plate_distance("TS09AB1234", "TSO9AB1234"), 0.5)    # O/0 confusion
        self.assertEqual(plate_distance("TS09AB1234", "TS09AB1235"), 1.0)    # a real difference
        self.assertGreater(plate_similarity("TS09AB1234", "TSO9AB1234"),
                           plate_similarity("TS09AB1234", "TS09AB1235"))


class AggregatorTests(unittest.TestCase):
    def test_repeated_readings_raise_confidence(self):
        agg = PlateAggregator()
        agg.add_reading("TS09AB1234", 0.62, "EasyOCR", 100, 0)
        single = agg.consensus()
        self.assertFalse(single.reliable)                    # one mediocre reading is not certain
        agg.add_reading("TS09AB1234", 0.60, "EasyOCR", 100, 1)
        agg.add_reading("TS 09 AB 1234", 0.65, "EasyOCR", 100, 2)
        multi = agg.consensus()
        self.assertEqual(multi.text_norm, "TS09AB1234")
        self.assertGreater(multi.confidence, single.confidence)
        self.assertTrue(multi.reliable)
        self.assertEqual(multi.agreeing, 3)

    def test_low_confidence_is_not_treated_as_certain(self):
        agg = PlateAggregator()
        agg.add_reading("TS09AB1234", 0.30, "EasyOCR", 20, 0)
        result = agg.consensus()
        self.assertEqual(result.text_norm, "TS09AB1234")
        self.assertFalse(result.reliable)
        self.assertLess(result.confidence, 0.5)

    def test_vote_outvotes_a_misread_without_overwriting_history(self):
        agg = PlateAggregator()
        agg.add_reading("TS09AB1284", 0.55, "EasyOCR", 40, 0)       # blurred frame, 3 read as 8
        agg.add_reading("TS09AB1234", 0.80, "EasyOCR", 160, 1)
        agg.add_reading("TS09AB1234", 0.78, "EasyOCR", 150, 2)
        self.assertEqual(agg.consensus().text_norm, "TS09AB1234")
        # The original outputs are all still there, as read.
        self.assertEqual([r.text_raw for r in agg.readings], ["TS09AB1284", "TS09AB1234", "TS09AB1234"])

    def test_evidence_decides_o_versus_zero(self):
        agg = PlateAggregator()
        agg.add_reading("TSO9AB1234", 0.6, "EasyOCR", 100, 0)       # letter O in a digit slot
        agg.add_reading("TS09AB1234", 0.8, "EasyOCR", 100, 1)
        agg.add_reading("TS09AB1234", 0.8, "EasyOCR", 100, 2)
        result = agg.consensus()
        self.assertEqual(result.text_norm, "TS09AB1234")
        self.assertFalse(result.corrected)                   # settled by the readings, not by a rule

    def test_format_correction_is_flagged_and_scored_lower(self):
        agg = PlateAggregator()
        agg.add_reading("TSO9AB1234", 0.9, "EasyOCR", 100, 0)
        result = agg.consensus()
        self.assertEqual(result.text_norm, "TS09AB1234")     # only valid as an Indian plate with 0
        self.assertTrue(result.corrected)
        self.assertLess(result.confidence, 0.9)
        self.assertEqual(agg.readings[0].text_raw, "TSO9AB1234")

    def test_nonstandard_plates_are_left_as_read(self):
        agg = PlateAggregator()
        for i in range(3):
            agg.add_reading("CD77X0O1", 0.9, "EasyOCR", 100, i)
        result = agg.consensus()
        self.assertEqual(result.text_norm, "CD77X0O1")        # no blind O->0 replacement
        self.assertEqual(result.format, FORMAT_OTHER)
        self.assertFalse(result.corrected)
        self.assertTrue(result.reliable)                      # agreement makes it usable

    def test_too_many_swaps_means_not_an_indian_plate(self):
        agg = PlateAggregator()
        agg.add_reading("7509A81Z3A", 0.9, "EasyOCR", 100, 0)
        result = agg.consensus()
        self.assertEqual(result.text_norm, "7509A81Z3A")
        self.assertFalse(result.corrected)

    def test_garbage_is_rejected(self):
        agg = PlateAggregator()
        self.assertIsNone(agg.add_reading("A1", 0.9))
        self.assertIsNone(agg.add_reading("", 0.9))
        self.assertIsNone(agg.add_reading("ABCDEFGHIJKLMNOP", 0.9))
        self.assertFalse(agg.consensus())

    def test_history_is_bounded(self):
        agg = PlateAggregator(max_readings=10)
        for i in range(50):
            agg.add_reading("TS09AB1234", 0.5 + (i % 5) / 10.0, "EasyOCR", 100, i)
        self.assertEqual(len(agg.readings), 10)


class LayoutDecodingTests(unittest.TestCase):
    """Readings recorded by Sentrix on real footage (plate_reads), with the true plate."""

    def consensus(self, *readings):
        agg = PlateAggregator()
        for i, (text, conf) in enumerate(readings):
            agg.add_reading(text, conf, "EasyOCR", 100, i)
        return agg.consensus()

    def test_one_frame_settles_a_slot_others_misread(self):
        # DL 7C Q 1939: a single-digit Delhi district, Q read as 0 in most frames.
        result = self.consensus(("DLZCQ1939", 0.76), ("DLZC01939", 0.43), ("DL7C01939", 0.81))
        self.assertEqual(result.text_norm, "DL7CQ1939")
        self.assertEqual(result.display, "DL 7 CQ 1939")

    def test_state_code_confusions(self):
        self.assertEqual(self.consensus(("TGO6BA3838", 0.69), ("ICO6BA3838", 0.92)).text_norm, "TG06BA3838")
        self.assertEqual(self.consensus(("TCO6BA3838", 0.8)).text_norm, "TG06BA3838")
        self.assertEqual(self.consensus(("1S29C8197", 0.69), ("IS29C8197", 0.39)).text_norm, "TS29C8197")

    def test_series_letters_are_never_i_or_o(self):
        result = self.consensus(("MPO4EO6066", 0.84))
        self.assertEqual(result.text_norm, "MP04ED6066")
        self.assertTrue(result.corrected)

    def test_single_digit_districts_only_in_delhi(self):
        # 'TS 1 SEC 6516' would be a valid shape, but only Delhi has one-digit districts.
        self.assertEqual(self.consensus(("TSISEC6516", 0.62)).text_norm, "TS15EC6516")
        self.assertEqual(self.consensus(("HROZAL9917", 0.74)).text_norm, "HR02AL9917")
        self.assertEqual(classify_format("HR00AB1234"), FORMAT_OTHER)        # district 00 does not exist

    def test_readings_with_a_stray_character_at_either_end(self):
        # Plate border read as P in one frame, as a trailing 1 in the next.
        result = self.consensus(("TGO2BA15601", 0.72), ("PTGO2BA1560", 0.40))
        self.assertEqual(result.text_norm, "TG02BA1560")

    def test_fragments_do_not_outvote_the_whole_plate(self):
        result = self.consensus(("TS29C8197", 0.9), ("8197", 1.0), ("HR6824", 1.0))
        self.assertEqual(result.text_norm, "TS29C8197")


class PlateImageTests(unittest.TestCase):
    def _plate(self, angle=0.0):
        img = np.full((60, 220, 3), 235, dtype=np.uint8)
        cv2.putText(img, "TS09AB1234", (8, 42), cv2.FONT_HERSHEY_SIMPLEX, 1.0, (10, 10, 10), 2)
        canvas = np.full((140, 300, 3), 40, dtype=np.uint8)
        canvas[40:100, 40:260] = img
        if angle:
            matrix = cv2.getRotationMatrix2D((150, 70), angle, 1.0)
            canvas = cv2.warpAffine(canvas, matrix, (300, 140), borderValue=(40, 40, 40))
        return canvas

    def test_rotated_plate_is_straightened(self):
        fixed, method = rectify_plate(self._plate(angle=12))
        self.assertIn(method, ("perspective", "deskew"))
        # After correction the text rows are horizontal again: row sums vary more sharply.
        def row_contrast(image):
            gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY).astype(np.float32)
            return float(np.std(gray.mean(axis=1)))
        self.assertGreater(row_contrast(fixed), row_contrast(self._plate(angle=12)) * 0.9)

    def test_no_correction_on_blank_or_tiny_input(self):
        blank = np.full((40, 120, 3), 128, dtype=np.uint8)
        out, method = rectify_plate(blank)
        self.assertEqual(method, "none")
        self.assertIs(out, blank)
        tiny = np.zeros((5, 10, 3), dtype=np.uint8)
        self.assertEqual(rectify_plate(tiny)[1], "none")

    def test_enhance_upscales_small_crops(self):
        small = cv2.resize(self._plate(), (90, 28))
        out = enhance_plate(small)
        self.assertGreaterEqual(out.shape[0], 60)
        self.assertEqual(out.ndim, 3)
        prepared, _ = prepare_plate(small)
        self.assertGreaterEqual(prepared.shape[0], 28)

    def test_sharpness_ranks_blur_lower(self):
        sharp = self._plate()
        blurred = cv2.GaussianBlur(sharp, (15, 15), 6)
        self.assertGreater(sharpness(sharp), sharpness(blurred) * 3)


class _Engine:
    def __init__(self, text, conf, available=True):
        self.text, self.conf, self.is_available, self.calls = text, conf, available, 0

    def extract_with_confidence(self, image):
        self.calls += 1
        return self.text, self.conf


class CascadeTests(unittest.TestCase):
    def setUp(self):
        self.crop = np.full((40, 140, 3), 200, dtype=np.uint8)

    def test_confident_local_result_skips_other_engines(self):
        local, paddle, cloud = _Engine("TS09AB1234", 0.9), _Engine("X", 0.9), _Engine("Y", 0.94)
        cascade = OCRCascade(local, [("PaddleOCR", paddle)], [("OCR.Space", cloud)])
        results = cascade.read(self.crop, allow_cloud=True)
        self.assertEqual([(r.text_raw, r.engine) for r in results], [("TS09AB1234", "EasyOCR")])
        self.assertEqual((paddle.calls, cloud.calls), (0, 0))       # no duplicate OCR calls

    def test_weak_result_escalates_only_when_allowed(self):
        local, cloud = _Engine("TS09AB12", 0.3), _Engine("TS09AB1234", 0.94)
        cascade = OCRCascade(local, [], [("OCR.Space", cloud)], cloud_min_interval_s=0)
        self.assertEqual(len(cascade.read(self.crop, allow_cloud=False)), 1)
        self.assertEqual(cloud.calls, 0)
        results = cascade.read(self.crop, allow_cloud=True)
        self.assertEqual([r.engine for r in results], ["EasyOCR", "OCR.Space"])
        # A cloud engine's fixed score is capped so one answer alone is not "certain".
        self.assertLessEqual(results[1].confidence, 0.80)

    def test_cloud_calls_are_rate_limited(self):
        now = [100.0]
        local, cloud = _Engine(None, 0.0), _Engine("TS09AB1234", 0.94)
        cascade = OCRCascade(local, [], [("OCR.Space", cloud)], cloud_min_interval_s=2.0, clock=lambda: now[0])
        cascade.read(self.crop, allow_cloud=True)
        cascade.read(self.crop, allow_cloud=True)
        self.assertEqual(cloud.calls, 1)
        now[0] += 3.0
        cascade.read(self.crop, allow_cloud=True)
        self.assertEqual(cloud.calls, 2)

    def test_from_reader_respects_cloud_mode(self):
        class Reader:
            ocrspace_ocr = _Engine("A", 0.9)
            azure_ocr = _Engine("B", 0.9, available=False)
            google_vision_ocr = None
            huggingface_ocr = _Engine("C", 0.9)
            paddle_ocr = None

            def extract_with_confidence(self, image):
                return None, 0.0

        self.assertEqual(OCRCascade.from_reader(Reader(), {"ocr_cloud_fallback": "keyed"}).engine_names,
                         ["EasyOCR", "OCR.Space"])            # keyless Hugging Face stays opt-in
        self.assertEqual(OCRCascade.from_reader(Reader(), {"ocr_cloud_fallback": "all"}).engine_names,
                         ["EasyOCR", "OCR.Space", "Hugging Face"])
        self.assertEqual(OCRCascade.from_reader(Reader(), {"ocr_cloud_fallback": "off"}).engine_names,
                         ["EasyOCR"])

    def test_working_local_fallback_gives_a_second_opinion(self):
        local, paddle = _Engine("TS09AB12", 0.3), _Engine("TS09AB1234", 0.8)
        cascade = OCRCascade(local, [("PaddleOCR", paddle)], [])
        results = cascade.read(self.crop)
        self.assertEqual([r.engine for r in results], ["EasyOCR", "PaddleOCR"])

    def test_broken_local_engine_is_dropped_after_self_test(self):
        dead = _Engine(None, 0.0)                 # imports fine but never answers (version mismatch)
        cascade = OCRCascade(_Engine(None, 0.0), [("PaddleOCR", dead)], [])
        for _ in range(6):
            cascade.read(self.crop)
        self.assertEqual(dead.calls, 1)           # only the one-off self-test, never again
        self.assertEqual(cascade.engine_names, ["EasyOCR"])
        self.assertIn("PaddleOCR", cascade.disabled)

    def test_silent_cloud_engine_is_paused_then_retried(self):
        now = [0.0]
        cloud = _Engine(None, 0.0)                # e.g. wrong API key: never returns text
        cascade = OCRCascade(_Engine(None, 0.0), [], [("OCR.Space", cloud)], cloud_min_interval_s=0,
                             clock=lambda: now[0])
        for _ in range(9):
            now[0] += 1.0
            cascade.read(self.crop, allow_cloud=True)
        self.assertEqual(cloud.calls, OCRCascade.CLOUD_MAX_MISSES)        # then left alone
        now[0] += OCRCascade.CLOUD_PAUSE_SECONDS + 1
        cascade.read(self.crop, allow_cloud=True)
        self.assertEqual(cloud.calls, OCRCascade.CLOUD_MAX_MISSES + 1)    # given another chance later

    def test_engine_failure_is_contained(self):
        class Broken:
            is_available = True

            def extract_with_confidence(self, image):
                raise RuntimeError("network down")

        cascade = OCRCascade(_Engine(None, 0.0), [], [("OCR.Space", Broken())], cloud_min_interval_s=0)
        self.assertEqual(cascade.read(self.crop, allow_cloud=True), [])


if __name__ == "__main__":
    unittest.main()
