"""The multi-camera additions to DynamoDBManager, exercised against an in-memory stand-in for boto3."""

import os
import unittest
from decimal import Decimal

from database.dynamodb_manager import DynamoDBManager


class FakeTable:
    def __init__(self, name):
        self.name = name
        self.items = []
        self.queries = []

    def put_item(self, Item):
        self.items.append(Item)

    def query(self, **kwargs):
        self.queries.append(kwargs)
        return {"Items": list(self.items)}

    def scan(self, **kwargs):
        return {"Items": list(self.items)}


class FakeResource:
    def __init__(self, existing=()):
        self._tables = {name: FakeTable(name) for name in existing}
        self.created = []

    @property
    def tables(self):
        resource = self

        class _All:
            def all(self_inner):
                return list(resource._tables.values())
        return _All()

    def create_table(self, **kwargs):
        self.created.append(kwargs)
        self._tables[kwargs["TableName"]] = FakeTable(kwargs["TableName"])

    def Table(self, name):
        return self._tables.setdefault(name, FakeTable(name))


# boto3 probes the EC2 metadata service when no credentials are configured, which
# makes every client construction take several seconds. Tests never talk to AWS.
_ENV = {"AWS_EC2_METADATA_DISABLED": "true", "AWS_ACCESS_KEY_ID": "test", "AWS_SECRET_ACCESS_KEY": "test"}
_shared = {}


def manager(resource, **kwargs):
    """A DynamoDBManager wired to a fake resource. The default one is built once and reused."""
    if kwargs:
        db = DynamoDBManager(database_mode="local", local_endpoint="http://localhost:1", **kwargs)
    else:
        if "db" not in _shared:
            _shared["db"] = DynamoDBManager(database_mode="local", local_endpoint="http://localhost:1")
        db = _shared["db"]
        db._buffer.clear()
    db._get_active_dynamodb = lambda: resource
    return db


class DynamoExtensionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._saved_env = {k: os.environ.get(k) for k in _ENV}
        os.environ.update(_ENV)

    @classmethod
    def tearDownClass(cls):
        for key, value in cls._saved_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        _shared.clear()

    def test_existing_constructor_signature_still_works(self):
        db = DynamoDBManager(region="us-east-1", database_mode="local", detections_table="D",
                             watchlist_table="W", alerts_table="A", vehicles_table="V")
        self.assertEqual(db.detections_table_name, "D")
        self.assertEqual(db.observations_table_name, "Sentrix-observations")     # new, defaulted
        self.assertEqual(db.events_table_name, "Sentrix-events")

    def test_new_tables_are_created_alongside_the_original_ones(self):
        resource = FakeResource()
        manager(resource).ensure_tables_exist()
        created = {t["TableName"]: t for t in resource.created}
        self.assertEqual(set(created), {"Sentrix-detections", "Sentrix-watchlist", "Sentrix-alerts",
                                        "sentrix-vehicles", "Sentrix-observations", "Sentrix-events"})
        obs = created["Sentrix-observations"]
        self.assertEqual(obs["KeySchema"], [{"AttributeName": "observation_id", "KeyType": "HASH"}])
        indexes = {i["IndexName"]: i["KeySchema"] for i in obs["GlobalSecondaryIndexes"]}
        self.assertEqual(indexes["PlateIndex"][0]["AttributeName"], "plate_norm")
        self.assertEqual(indexes["VehicleIndex"][0]["AttributeName"], "vehicle_id")
        self.assertEqual(indexes["PlateIndex"][1], {"AttributeName": "timestamp", "KeyType": "RANGE"})
        # Every key attribute is declared exactly once.
        declared = [a["AttributeName"] for a in obs["AttributeDefinitions"]]
        self.assertEqual(sorted(declared), ["observation_id", "plate_norm", "timestamp", "vehicle_id"])
        self.assertIn("ProvisionedThroughput", obs)                # DynamoDB Local needs it

    def test_existing_tables_are_left_alone(self):
        existing = ["Sentrix-detections", "Sentrix-watchlist", "Sentrix-alerts", "sentrix-vehicles"]
        resource = FakeResource(existing)
        manager(resource).ensure_tables_exist()
        self.assertEqual([t["TableName"] for t in resource.created], ["Sentrix-observations", "Sentrix-events"])
        resource.created.clear()
        manager(resource).ensure_tables_exist()                    # second run: nothing to do
        self.assertEqual(resource.created, [])

    def test_custom_table_names(self):
        resource = FakeResource()
        db = manager(resource, observations_table="site-obs", events_table="site-events")
        db.save_observation({"observation_id": "obs_1", "timestamp": "2027-01-15T08:00:00.000+00:00"})
        self.assertEqual(len(resource.Table("site-obs").items), 1)

    def test_observation_is_serialised_for_dynamodb(self):
        resource = FakeResource()
        db = manager(resource)
        db.save_observation({
            "observation_id": "obs_1", "timestamp": "2027-01-15T08:00:00.000+00:00",
            "vehicle_id": "veh_1", "camera_name": "Gate 1", "plate_norm": "", "color": None,
            "ocr_confidence": 0.8731, "bbox": [1, 2, 3, 4],
            "association_evidence": {"plate_match": "exact", "appearance_similarity": 0.91, "note": None},
        })
        item = resource.Table("Sentrix-observations").items[0]
        self.assertNotIn("plate_norm", item)         # empty index key dropped -> sparse PlateIndex
        self.assertNotIn("color", item)
        self.assertEqual(item["ocr_confidence"], Decimal("0.8731"))
        self.assertEqual(item["association_evidence"],
                         {"plate_match": "exact", "appearance_similarity": Decimal("0.91")})
        self.assertEqual(item["bbox"], [1, 2, 3, 4])

    def test_failures_raise_so_the_mirror_can_retry(self):
        db = manager(None)                           # no reachable database
        with self.assertRaises(RuntimeError):
            db.save_observation({"observation_id": "obs_1", "timestamp": "t"})
        with self.assertRaises(RuntimeError):
            db.save_movement_event({"event_id": "evt_1", "timestamp": "t"})
        with self.assertRaises(ValueError):
            manager(FakeResource()).save_observation({"vehicle_id": "veh_1"})
        self.assertEqual(db.query_observations_by_plate("TS09AB1234"), [])       # reads degrade to empty

    def test_history_queries_use_the_indexes(self):
        resource = FakeResource()
        db = manager(resource)
        db.save_observation({"observation_id": "obs_1", "timestamp": "2027-01-15T08:00:00.000+00:00",
                             "plate_norm": "TS09AB1234", "vehicle_id": "veh_1"})
        db.save_movement_event({"event_id": "evt_1", "timestamp": "2027-01-15T08:00:01.000+00:00",
                                "vehicle_id": "veh_1", "event_type": "entry"})
        self.assertEqual(len(db.query_observations_by_plate("ts 09 ab 1234")), 1)
        self.assertEqual(len(db.query_observations_by_vehicle("veh_1")), 1)
        self.assertEqual(len(db.query_events_by_vehicle("veh_1")), 1)
        queries = resource.Table("Sentrix-observations").queries
        self.assertEqual([q["IndexName"] for q in queries], ["PlateIndex", "VehicleIndex"])
        self.assertTrue(all(q["ScanIndexForward"] for q in queries))             # chronological

    def test_original_detection_path_is_unchanged(self):
        resource = FakeResource()
        db = manager(resource)
        detection_id = db.save_detection({"plate_number": "TS 09 AB 1234", "vehicle_confidence": 0.9,
                                          "timestamp": "2027-01-15T08:00:00+00:00", "color": None})
        stored = resource.Table("Sentrix-detections").items[0]
        self.assertEqual(stored["detection_id"], detection_id)
        self.assertEqual(stored["plate_number"], "TS 09 AB 1234")
        self.assertEqual(db.get_recent_detections(10)[0]["detection_id"], detection_id)


if __name__ == "__main__":
    unittest.main()
