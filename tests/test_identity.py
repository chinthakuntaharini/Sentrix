import shutil
import tempfile
import unittest
from pathlib import Path

import numpy as np

from multicam.identity import IdentityResolver, ObservationFeatures, colours_compatible
from multicam.reid import AppearanceEmbedder, histogram_embedding
from multicam.store import HistoryStore, STATE_CONFIRMED, STATE_PROBABLE, STATE_UNRESOLVED
from tests.helpers import make_frame

T0 = 1_800_000_000.0


def unit(*values):
    vec = np.array(values, dtype=np.float32)
    return vec / np.linalg.norm(vec)


RED_CAR = unit(1, 0, 0, 0.05)
RED_CAR_OTHER_VIEW = unit(0.97, 0.1, 0, 0.1)
BLUE_CAR = unit(0, 1, 0, 0.05)


class IdentityTests(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="sentrix_id_"))
        self.store = HistoryStore(self.dir / "h.db", self.dir / "evidence")
        self.resolver = IdentityResolver(self.store)

    def tearDown(self):
        self.store.close()
        shutil.rmtree(self.dir, ignore_errors=True)

    def obs(self, camera, t, plate="", conf=0.0, reliable=None, vtype="car", color="red", emb=RED_CAR):
        return ObservationFeatures(camera_id=camera, timestamp=T0 + t, vehicle_type=vtype, color=color,
                                   plate_norm=plate, plate_display=plate, plate_confidence=conf,
                                   plate_reliable=bool(plate and conf >= 0.6) if reliable is None else reliable,
                                   embedding=emb)

    # -- confirmed ------------------------------------------------------

    def test_reliable_plate_confirms_across_cameras(self):
        first = self.resolver.resolve(self.obs("gate1", 0, "TS09AB1234", 0.9))
        self.assertTrue(first.is_new_identity)
        self.assertEqual(first.state, STATE_CONFIRMED)

        second = self.resolver.resolve(self.obs("north", 120, "TS09AB1234", 0.85, emb=RED_CAR_OTHER_VIEW))
        self.assertFalse(second.is_new_identity)
        self.assertEqual(second.vehicle_id, first.vehicle_id)
        self.assertEqual(second.state, STATE_CONFIRMED)
        self.assertEqual(second.previous_cameras, ["gate1"])
        self.assertEqual(second.evidence["plate_match"], "exact")
        self.assertGreater(second.confidence, 0.8)

    def test_plate_match_survives_restart(self):
        first = self.resolver.resolve(self.obs("gate1", 0, "TS09AB1234", 0.9))
        self.store.close()
        self.store = HistoryStore(self.dir / "h.db", self.dir / "evidence")
        resolver = IdentityResolver(self.store)                    # fresh process, empty gallery
        again = resolver.resolve(self.obs("exit", 5 * 3600, "TS09AB1234", 0.9))
        self.assertEqual(again.vehicle_id, first.vehicle_id)
        self.assertEqual(again.state, STATE_CONFIRMED)

    def test_colour_disagreement_lowers_but_does_not_veto_a_plate_match(self):
        first = self.resolver.resolve(self.obs("gate1", 0, "TS09AB1234", 0.9, color="red"))
        night = self.resolver.resolve(self.obs("north", 60, "TS09AB1234", 0.9, color="blue", emb=BLUE_CAR))
        self.assertEqual(night.vehicle_id, first.vehicle_id)
        self.assertIn("colour_mismatch", night.evidence)
        self.assertLess(night.confidence, 0.9)

    # -- false-match prevention ----------------------------------------

    def test_same_colour_and_type_alone_never_merges(self):
        a = self.resolver.resolve(self.obs("gate1", 0))
        b = self.resolver.resolve(self.obs("north", 60, emb=RED_CAR_OTHER_VIEW))
        self.assertNotEqual(a.vehicle_id, b.vehicle_id)             # separate identities
        self.assertEqual(b.state, STATE_PROBABLE)                   # ...linked only as a suggestion
        self.assertEqual(b.candidate_vehicle_id, a.vehicle_id)
        self.assertLess(b.confidence, 0.9)
        self.assertIsNone(self.store.get_vehicle(b.vehicle_id).get("merged_into"))

    def test_different_looking_vehicles_are_unresolved(self):
        a = self.resolver.resolve(self.obs("gate1", 0, color="red", emb=RED_CAR))
        b = self.resolver.resolve(self.obs("north", 60, color="blue", emb=BLUE_CAR))
        self.assertNotEqual(a.vehicle_id, b.vehicle_id)
        self.assertEqual(b.state, STATE_UNRESOLVED)
        self.assertIsNone(b.candidate_vehicle_id)

    def test_incompatible_colour_blocks_appearance_match(self):
        self.resolver.resolve(self.obs("gate1", 0, color="red"))
        b = self.resolver.resolve(self.obs("north", 60, color="green"))   # same embedding, wrong colour
        self.assertEqual(b.state, STATE_UNRESOLVED)

    def test_motorcycle_never_matches_a_car(self):
        self.resolver.resolve(self.obs("gate1", 0, vtype="car"))
        b = self.resolver.resolve(self.obs("north", 60, vtype="motorcycle"))
        self.assertEqual(b.state, STATE_UNRESOLVED)

    def test_same_plate_text_on_different_vehicle_class_is_not_confirmed(self):
        car = self.resolver.resolve(self.obs("gate1", 0, "TS09AB1234", 0.9, vtype="car"))
        bike = self.resolver.resolve(self.obs("north", 60, "TS09AB1234", 0.9, vtype="motorcycle"))
        self.assertNotEqual(bike.vehicle_id, car.vehicle_id)
        self.assertEqual(bike.state, STATE_PROBABLE)
        self.assertEqual(bike.evidence["conflict"], "vehicle_type")

    def test_two_lookalikes_make_the_match_ambiguous(self):
        self.resolver.resolve(self.obs("gate1", 0))
        self.resolver.resolve(self.obs("gate2", 5))                # an identical-looking second car
        c = self.resolver.resolve(self.obs("north", 60))
        self.assertEqual(c.state, STATE_UNRESOLVED)                 # cannot say which one it is
        self.assertIn("similar-looking", c.evidence["note"])

    def test_implausible_timing_blocks_match(self):
        resolver = IdentityResolver(self.store, travel_times={("gate1", "north"): (60.0, 600.0)})
        resolver.resolve(self.obs("gate1", 0))
        too_fast = resolver.resolve(self.obs("north", 5))           # 5 s for a 60 s+ route
        self.assertEqual(too_fast.state, STATE_UNRESOLVED)

    def test_outside_time_window_is_not_matched(self):
        resolver = IdentityResolver(self.store, window_seconds=600)
        resolver.resolve(self.obs("gate1", 0))
        late = resolver.resolve(self.obs("north", 3600))
        self.assertEqual(late.state, STATE_UNRESOLVED)

    def test_weak_conflicting_plate_reading_blocks_appearance_match(self):
        self.resolver.resolve(self.obs("gate1", 0, "TS09AB1234", 0.9))
        other = self.resolver.resolve(self.obs("north", 60, "KA51MM9087", 0.45, reliable=False,
                                               emb=RED_CAR_OTHER_VIEW))
        self.assertEqual(other.state, STATE_UNRESOLVED)

    # -- probable -------------------------------------------------------

    def test_near_plate_is_flagged_not_merged(self):
        a = self.resolver.resolve(self.obs("gate1", 0, "TS09AB1234", 0.9))
        b = self.resolver.resolve(self.obs("north", 60, "TS09AB1284", 0.8, emb=RED_CAR_OTHER_VIEW))
        self.assertNotEqual(a.vehicle_id, b.vehicle_id)
        self.assertEqual(b.state, STATE_PROBABLE)
        self.assertEqual(b.candidate_vehicle_id, a.vehicle_id)
        self.assertEqual(b.evidence["plate_match"], "near")

    def test_partial_plate_supports_an_appearance_match(self):
        a = self.resolver.resolve(self.obs("gate1", 0, "TS09AB1234", 0.9))
        b = self.resolver.resolve(self.obs("north", 60, "TS09AB1234", 0.4, reliable=False,
                                           emb=RED_CAR_OTHER_VIEW))
        self.assertNotEqual(b.vehicle_id, a.vehicle_id)             # weak read: not confirmed
        self.assertEqual(b.state, STATE_PROBABLE)
        self.assertEqual(b.candidate_vehicle_id, a.vehicle_id)

    # -- upgrade & review ----------------------------------------------

    def test_late_plate_read_joins_the_known_identity(self):
        known = self.resolver.resolve(self.obs("gate1", 0, "TS09AB1234", 0.9))
        anon = self.resolver.resolve(self.obs("north", 60, color="blue", emb=BLUE_CAR))
        self.assertNotEqual(anon.vehicle_id, known.vehicle_id)
        self.store.add_observation({"vehicle_id": anon.vehicle_id, "camera_id": "north", "camera_name": "North"})

        upgraded = self.resolver.upgrade_with_plate(
            anon.vehicle_id, self.obs("north", 63, "TS09AB1234", 0.88, color="blue", emb=BLUE_CAR))
        self.assertEqual(upgraded.vehicle_id, known.vehicle_id)
        self.assertEqual(upgraded.state, STATE_CONFIRMED)
        self.assertEqual(upgraded.merged_from, anon.vehicle_id)
        self.assertEqual(self.store.resolve_vehicle_id(anon.vehicle_id), known.vehicle_id)
        self.assertEqual(len(self.store.observations_for_vehicle(known.vehicle_id)), 1)

    def test_late_plate_read_anchors_a_new_identity(self):
        anon = self.resolver.resolve(self.obs("north", 0))
        upgraded = self.resolver.upgrade_with_plate(anon.vehicle_id, self.obs("north", 2, "KA05MB9102", 0.9))
        self.assertEqual(upgraded.vehicle_id, anon.vehicle_id)
        self.assertEqual(upgraded.state, STATE_CONFIRMED)
        self.assertEqual(self.store.get_vehicle(anon.vehicle_id)["plate_norm"], "KA05MB9102")

    def test_review_accept_merges_and_reject_keeps_separate(self):
        a = self.resolver.resolve(self.obs("gate1", 0))
        b = self.resolver.resolve(self.obs("north", 60, emb=RED_CAR_OTHER_VIEW))
        obs_id = self.store.add_observation({"vehicle_id": b.vehicle_id, "camera_id": "north",
                                             "camera_name": "North", "association_state": b.state})
        assoc = self.store.add_association(vehicle_id=b.vehicle_id, candidate_vehicle_id=a.vehicle_id,
                                           state=STATE_PROBABLE, confidence=b.confidence, observation_id=obs_id)
        self.assertEqual(len(self.store.associations_for(a.vehicle_id, [STATE_PROBABLE])), 1)

        self.assertEqual(self.store.review_association(assoc, accept=True, reviewer="operator"), a.vehicle_id)
        self.assertEqual(self.store.resolve_vehicle_id(b.vehicle_id), a.vehicle_id)
        self.assertEqual(self.store.get_observation(obs_id)["association_state"], STATE_CONFIRMED)
        self.assertEqual(self.store.get_association(assoc)["reviewed_by"], "operator")
        self.assertIsNone(self.store.review_association(assoc, accept=True))      # already reviewed

        c = self.resolver.resolve(self.obs("exit", 600, color="blue", emb=BLUE_CAR))
        d = self.resolver.resolve(self.obs("exit", 700, color="blue", emb=BLUE_CAR))
        assoc2 = self.store.add_association(vehicle_id=d.vehicle_id, candidate_vehicle_id=c.vehicle_id,
                                            state=STATE_PROBABLE, confidence=0.8)
        self.assertIsNone(self.store.review_association(assoc2, accept=False))
        self.assertEqual(self.store.resolve_vehicle_id(d.vehicle_id), d.vehicle_id)
        self.assertIn((d.vehicle_id, c.vehicle_id), self.store.rejected_pairs())


class AppearanceTests(unittest.TestCase):
    def crop(self, colour, size=(140, 90)):
        frame = make_frame([(100, 100, 100 + size[0], 100 + size[1], colour)])
        return frame[100:100 + size[1], 100:100 + size[0]]

    def test_same_colour_scores_higher_than_different_colour(self):
        embedder = AppearanceEmbedder("histogram")
        red, red2 = embedder.embed(self.crop("red")), embedder.embed(self.crop("red", (160, 100)))
        blue = embedder.embed(self.crop("blue"))
        self.assertAlmostEqual(float(np.linalg.norm(red)), 1.0, places=4)
        self.assertGreater(embedder.similarity(red, red2), 0.9)
        self.assertLess(embedder.similarity(red, blue), embedder.similarity(red, red2) - 0.2)

    def test_missing_or_tiny_crops(self):
        embedder = AppearanceEmbedder("histogram")
        self.assertIsNone(embedder.embed(None))
        self.assertIsNone(embedder.embed(np.zeros((4, 4, 3), dtype=np.uint8)))
        self.assertEqual(embedder.similarity(None, histogram_embedding(self.crop("red"))), 0.0)

    def test_deep_backend_falls_back_when_model_missing(self):
        embedder = AppearanceEmbedder("mobilenet", make_model_classifier=None)
        self.assertEqual(embedder.backend, "histogram")            # stated fallback, still functional
        self.assertIsNotNone(embedder.embed(self.crop("red")))

    def test_colour_compatibility_table(self):
        self.assertTrue(colours_compatible("white", "silver"))
        self.assertTrue(colours_compatible("red", "unknown"))
        self.assertTrue(colours_compatible(None, "blue"))
        self.assertFalse(colours_compatible("red", "blue"))


if __name__ == "__main__":
    unittest.main()
