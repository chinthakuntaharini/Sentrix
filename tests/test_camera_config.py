import json
import shutil
import tempfile
import unittest
from pathlib import Path

from multicam.camera_config import (CameraConfig, CameraRegistry, MemorySecretStore, inject_password,
                                    redact_source, redact_text, split_credentials, validate_zone)


class CredentialTests(unittest.TestCase):
    def test_split_and_inject_roundtrip(self):
        clean, password = split_credentials("rtsp://admin:s3cr%40t@192.168.1.10:554/stream1?x=1")
        self.assertEqual(clean, "rtsp://admin@192.168.1.10:554/stream1?x=1")
        self.assertEqual(password, "s3cr@t")
        self.assertEqual(inject_password(clean, password), "rtsp://admin:s3cr%40t@192.168.1.10:554/stream1?x=1")

    def test_non_url_sources_untouched(self):
        self.assertEqual(split_credentials("0"), ("0", ""))
        self.assertEqual(split_credentials(r"C:\videos\gate.mp4"), (r"C:\videos\gate.mp4", ""))

    def test_redaction_hides_password_and_tokens(self):
        self.assertEqual(redact_source("rtsp://admin:hunter2@cam.local/live"), "rtsp://admin:***@cam.local/live")
        self.assertNotIn("abc123", redact_source("http://cam.local/video?token=abc123&res=hd"))
        message = redact_text("Failed to open rtsp://admin:hunter2@cam.local/live after 3 tries")
        self.assertNotIn("hunter2", message)
        self.assertIn("cam.local", message)


class RegistryTests(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="sentrix_cfg_"))
        self.secrets = MemorySecretStore()
        self.path = self.dir / "cameras.json"
        self.registry = CameraRegistry(self.path, secrets=self.secrets)

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_multiple_independent_cameras_persist(self):
        gate = self.registry.add(CameraConfig(name="Gate 1", source="0", role="entry", location="Front"))
        road = self.registry.add(CameraConfig(name="North Road", source="rtsp://10.0.0.5/live",
                                              inference_interval_ms=250, ocr_enabled=False))
        self.assertNotEqual(gate.camera_id, road.camera_id)

        reloaded = CameraRegistry(self.path, secrets=self.secrets)
        self.assertEqual([c.name for c in reloaded.list()], ["Gate 1", "North Road"])
        self.assertEqual(reloaded.get(gate.camera_id).role, "entry")
        self.assertEqual(reloaded.get(road.camera_id).inference_interval_ms, 250)
        self.assertFalse(reloaded.get(road.camera_id).ocr_enabled)
        self.assertEqual(reloaded.resolve_source(reloaded.get(gate.camera_id)), 0)

    def test_password_never_written_to_disk(self):
        cam = self.registry.add(CameraConfig(name="Exit Gate", source="rtsp://admin:topsecret@10.0.0.9/ch1"))
        on_disk = self.path.read_text(encoding="utf-8")
        self.assertNotIn("topsecret", on_disk)
        self.assertEqual(cam.source, "rtsp://admin@10.0.0.9/ch1")
        self.assertNotIn("topsecret", cam.display_source)
        # ...but the capture layer still gets the working URL.
        self.assertEqual(self.registry.resolve_source(cam), "rtsp://admin:topsecret@10.0.0.9/ch1")

    def test_edit_enable_disable_remove(self):
        cam = self.registry.add(CameraConfig(name="Parking", source="2"))
        cam.name, cam.role = "Parking Area", "parking"
        self.registry.update(cam)
        self.registry.set_enabled(cam.camera_id, False)
        reloaded = CameraRegistry(self.path, secrets=self.secrets)
        self.assertEqual(reloaded.get(cam.camera_id).name, "Parking Area")
        self.assertEqual(reloaded.enabled(), [])
        self.assertTrue(self.registry.remove(cam.camera_id))
        self.assertEqual(CameraRegistry(self.path, secrets=self.secrets).list(), [])

    def test_invalid_values_are_sanitised(self):
        cam = CameraConfig(name="  ", source="0", role="spaceship", inference_interval_ms=1, fps_limit=999,
                           zone={"type": "line", "points": [[0.1, 0.2]]})
        self.assertEqual(cam.name, "Camera")
        self.assertEqual(cam.role, "observation")
        self.assertEqual(cam.inference_interval_ms, 50)
        self.assertEqual(cam.fps_limit, 60)
        self.assertIsNone(cam.zone)
        self.assertEqual(validate_zone({"type": "line", "points": [[-1, 0.5], [2, 0.5]], "direction": "x"}),
                         {"type": "line", "points": [[0.0, 0.5], [1.0, 0.5]], "direction": "any"})

    def test_corrupt_file_does_not_crash(self):
        self.path.write_text("{not json", encoding="utf-8")
        self.assertEqual(CameraRegistry(self.path, secrets=self.secrets).list(), [])

    def test_tile_layout_explicit_and_automatic(self):
        cams = [self.registry.add(CameraConfig(name=f"Cam {i}", source=str(i))) for i in range(5)]
        self.registry.assign_tile(cams[4].camera_id, 0)
        layout = self.registry.tile_layout(4)
        self.assertEqual(layout[0], cams[4].camera_id)             # explicit assignment wins
        self.assertEqual(len(layout), 4)                           # 5 cameras, only 4 tiles
        self.assertEqual(len(set(layout.values())), 4)
        # Moving another camera onto the same tile evicts the first one.
        self.registry.assign_tile(cams[1].camera_id, 0)
        self.assertEqual(self.registry.tile_layout(4)[0], cams[1].camera_id)
        self.assertIsNone(self.registry.get(cams[4].camera_id).tile_index)
        self.assertEqual(len(self.registry.tile_layout(36)), 5)    # big grid: every camera placed


if __name__ == "__main__":
    unittest.main()
