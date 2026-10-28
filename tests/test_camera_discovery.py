import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import numpy as np

from multicam.camera_config import CameraConfig, CameraRegistry, MemorySecretStore
from multicam.camera_discovery import (
    detect_connected_cameras, get_system_camera_names, match_with_registry
)


class CameraDiscoveryTests(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="sentrix_cam_disc_"))
        self.secrets = MemorySecretStore()
        self.path = self.dir / "cameras.json"
        self.registry = CameraRegistry(self.path, secrets=self.secrets)

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    @patch("multicam.camera_discovery.get_system_camera_names")
    @patch("cv2.VideoCapture")
    def test_detect_connected_cameras_mocked(self, mock_vc, mock_names):
        mock_names.return_value = ["Iriun Webcam", "HD Webcam"]

        # Device 0: Iriun (opens and active)
        cap0 = MagicMock()
        cap0.isOpened.return_value = True
        cap0.read.return_value = (True, np.zeros((1080, 1920, 3), dtype=np.uint8))
        cap0.get.side_effect = lambda prop: 1920 if prop == 3 else 1080 if prop == 4 else 30
        cap0.getBackendName.return_value = "DSHOW"

        # Device 1: HD Webcam (opens and active)
        cap1 = MagicMock()
        cap1.isOpened.return_value = True
        cap1.read.return_value = (True, np.zeros((720, 1280, 3), dtype=np.uint8))
        cap1.get.side_effect = lambda prop: 1280 if prop == 3 else 720 if prop == 4 else 30
        cap1.getBackendName.return_value = "DSHOW"

        # Device 2: Not opened
        cap2 = MagicMock()
        cap2.isOpened.return_value = False

        mock_vc.side_effect = [cap0, cap1, cap2, cap2]

        results = detect_connected_cameras(max_probe=3)
        self.assertEqual(len(results), 2)

        self.assertEqual(results[0]["index"], 0)
        self.assertEqual(results[0]["name"], "Iriun Webcam")
        self.assertEqual(results[0]["width"], 1920)
        self.assertEqual(results[0]["height"], 1080)
        self.assertTrue(results[0]["active"])

        self.assertEqual(results[1]["index"], 1)
        self.assertEqual(results[1]["name"], "HD Webcam")
        self.assertEqual(results[1]["width"], 1280)
        self.assertEqual(results[1]["height"], 720)
        self.assertTrue(results[1]["active"])

    def test_match_with_registry(self):
        # Register Camera 0
        cam0 = self.registry.add(CameraConfig(name="Main Iriun", source="0", tile_index=0))

        raw_devices = [
            {"index": 0, "source": "0", "name": "Iriun Webcam", "width": 1920, "height": 1080, "active": True},
            {"index": 1, "source": "1", "name": "USB Webcam", "width": 1280, "height": 720, "active": True},
        ]

        matched = match_with_registry(raw_devices, self.registry)
        self.assertEqual(len(matched), 2)

        # Device 0 is already registered
        self.assertTrue(matched[0]["already_registered"])
        self.assertEqual(matched[0]["camera_id"], cam0.camera_id)
        self.assertEqual(matched[0]["configured_name"], "Main Iriun")
        self.assertEqual(matched[0]["tile_index"], 0)

        # Device 1 is new
        self.assertFalse(matched[1]["already_registered"])
        self.assertIsNone(matched[1]["camera_id"])
        self.assertEqual(matched[1]["configured_name"], "USB Webcam")
        self.assertIsNone(matched[1]["tile_index"])

    @patch("multicam.camera_discovery.detect_connected_cameras")
    def test_camera_detect_dialog_ui(self, mock_detect):
        from PyQt6.QtWidgets import QApplication
        from desktop.widgets.camera_detect_dialog import CameraDetectDialog

        _app = QApplication.instance() or QApplication([])

        mock_detect.return_value = [
            {"index": 0, "source": "0", "name": "Iriun Webcam", "width": 3840, "height": 2160, "active": True},
            {"index": 1, "source": "1", "name": "Integrated Camera", "width": 1280, "height": 720, "active": True},
        ]

        engine = MagicMock()
        engine._is_running = True

        dialog = CameraDetectDialog(self.registry, engine=engine, settings={})
        dialog._on_scan_finished(mock_detect.return_value)

        self.assertEqual(dialog.table.rowCount(), 2)
        dialog.auto_assign_sequential()
        dialog.apply_and_start()

        cams = self.registry.list()
        self.assertEqual(len(cams), 2)
        sources = {c.source: c for c in cams}
        self.assertIn("0", sources)
        self.assertIn("1", sources)
        self.assertEqual(sources["0"].tile_index, 0)
        self.assertEqual(sources["1"].tile_index, 1)
        engine.sync_cameras.assert_called_once()
        dialog.close()


if __name__ == "__main__":
    unittest.main()
