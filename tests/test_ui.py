"""
Desktop UI tests (PyQt6, headless).

Runs the real widgets with Qt's "offscreen" platform, simulated cameras and
scripted AI components. No AI model is loaded and nothing outside a temporary
directory is touched.
"""

import os
import shutil
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

# On Windows, PyTorch's c10.dll must be loaded before Qt sets up its own DLL directory isolation
try:
    import torch
except Exception:
    pass

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QPoint, Qt                      # noqa: E402
from PyQt6.QtTest import QTest                           # noqa: E402
from PyQt6.QtWidgets import QApplication                 # noqa: E402

from desktop.widgets.camera_grid import GRID_LAYOUTS, CameraGridWidget      # noqa: E402
from desktop.widgets.camera_manager_dialog import (CameraEditDialog, CameraManagerDialog,   # noqa: E402
                                                   format_points, parse_points)
from desktop.widgets.event_panel import EventPanel       # noqa: E402
from desktop.widgets.history_panel import HistoryPanel   # noqa: E402
from multicam.camera_config import MemorySecretStore     # noqa: E402
from multicam.engine import PipelineComponents           # noqa: E402
from tests.helpers import (FakeCapture, FakeColorClassifier, FakeDetector, FakeOCRReader,   # noqa: E402
                           RectangleDetector, Workspace, drive_vehicle, make_frame)

T0 = 1_800_000_000.0
_app = None


def app() -> QApplication:
    global _app
    _app = QApplication.instance() or QApplication([])
    return _app


def pump(seconds: float = 0.05) -> None:
    """Run the Qt event loop for a while so timers and queued signals are delivered."""
    deadline = time.time() + seconds
    while time.time() < deadline:
        app().processEvents()
        time.sleep(0.005)


def wait_until(predicate, timeout: float = 8.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        app().processEvents()
        if predicate():
            return True
        time.sleep(0.01)
    return False


class UITestCase(unittest.TestCase):
    def setUp(self):
        app()
        self.ws = Workspace()
        self.widgets = []

    def tearDown(self):
        for widget in self.widgets:
            if hasattr(widget, "shutdown"):
                widget.shutdown()
            widget.close()
            widget.deleteLater()
        self.ws.cleanup()
        pump(0.02)

    def track(self, widget):
        self.widgets.append(widget)
        return widget

    def moving(self, colour="red"):
        return lambda i: make_frame([(200, 40 + (i * 4) % 220, 340, 130 + (i * 4) % 220, colour)])

    def live_engine(self, count, detector=None):
        cams = [self.ws.add_camera(f"Cam {i + 1}", str(100 + i), inference_interval_ms=100) for i in range(count)]
        components = PipelineComponents(vehicle_detector=detector or RectangleDetector(),
                                        ocr_reader=FakeOCRReader("TS09AB1234", 0.9),
                                        color_classifier=FakeColorClassifier())
        engine = self.ws.engine(components, synchronous=False,
                                capture_factory=lambda source: FakeCapture(self.moving()))
        engine.start()
        return engine, cams


class GridLayoutTests(UITestCase):
    def grid(self, settings=None):
        grid = self.track(CameraGridWidget(self.ws.registry, settings or {}))
        grid.resize(1200, 800)
        grid.show()
        pump()
        return grid

    def test_required_layouts_exist(self):
        self.assertEqual(GRID_LAYOUTS, (2, 4, 6))

    def test_switching_layouts_without_restart(self):
        grid = self.grid()
        changes = []
        grid.layout_changed.connect(changes.append)
        self.assertEqual((grid.grid_layout, len(grid.tiles)), (2, 4))
        for per_side, tiles in ((4, 16), (6, 36), (2, 4), (6, 36)):
            grid.set_grid_layout(per_side)
            pump()
            self.assertEqual(grid.grid_layout, per_side)
            self.assertEqual(len(grid.tiles), tiles)
            self.assertEqual(grid._grid_layout.count(), tiles)             # old tiles really removed
            self.assertTrue(grid.layout_buttons[per_side].isChecked())
            rows = {grid._grid_layout.getItemPosition(i)[0] for i in range(tiles)}
            cols = {grid._grid_layout.getItemPosition(i)[1] for i in range(tiles)}
            self.assertEqual((len(rows), len(cols)), (per_side, per_side))
        self.assertEqual(changes, [4, 6, 2, 6])

    def test_layout_buttons_switch_layout(self):
        grid = self.grid()
        QTest.mouseClick(grid.layout_buttons[6], Qt.MouseButton.LeftButton)
        pump()
        self.assertEqual(len(grid.tiles), 36)
        QTest.mouseClick(grid.layout_buttons[4], Qt.MouseButton.LeftButton)
        pump()
        self.assertEqual(len(grid.tiles), 16)

    def test_tiles_are_equal_size_in_every_layout(self):
        grid = self.grid()
        for per_side in (2, 4, 6):
            grid.set_grid_layout(per_side)
            pump(0.1)
            widths = {t.width() for t in grid.tiles}
            heights = {t.height() for t in grid.tiles}
            self.assertLessEqual(max(widths) - min(widths), 2, per_side)
            self.assertLessEqual(max(heights) - min(heights), 2, per_side)

    def test_invalid_layout_falls_back(self):
        grid = self.grid({"multicam_grid_layout": 5})
        self.assertEqual(grid.grid_layout, 2)
        grid.set_grid_layout(3)
        self.assertEqual(grid.grid_layout, 2)

    def test_layout_usable_with_fewer_cameras_than_tiles(self):
        cams = [self.ws.add_camera(f"Cam {i}", str(i)) for i in range(3)]
        grid = self.grid()
        grid.set_grid_layout(6)
        pump()
        assigned = [t for t in grid.tiles if t.camera_id]
        self.assertEqual([t.camera_name for t in assigned], ["Cam 0", "Cam 1", "Cam 2"])
        self.assertEqual(len([t for t in grid.tiles if t.camera_id is None]), 33)   # clearly unassigned
        grid.grab()                                                    # every state paints without error

    def test_more_cameras_than_tiles_are_paged(self):
        for i in range(10):
            self.ws.add_camera(f"Cam {i}", str(i))
        grid = self.grid()                                             # 2x2 -> 3 pages
        self.assertEqual(grid._page_count(), 3)
        self.assertTrue(grid.next_page_button.isVisible())
        self.assertEqual([t.camera_name for t in grid.tiles], ["Cam 0", "Cam 1", "Cam 2", "Cam 3"])
        grid.next_page_button.click()
        pump()
        self.assertEqual([t.camera_name for t in grid.tiles], ["Cam 4", "Cam 5", "Cam 6", "Cam 7"])
        grid.set_grid_layout(4)                                        # all 10 fit on one 4x4 page
        pump()
        self.assertEqual(grid._page_count(), 1)
        self.assertFalse(grid.next_page_button.isVisible())
        self.assertEqual(len([t for t in grid.tiles if t.camera_id]), 10)

    def test_assign_camera_to_specific_tile(self):
        cams = [self.ws.add_camera(f"Cam {i}", str(i)) for i in range(3)]
        grid = self.grid()
        changed = []
        grid.cameras_changed.connect(lambda: changed.append(1))
        grid._assign(cams[2].camera_id, 0)
        self.assertEqual(grid.tiles[0].camera_id, cams[2].camera_id)
        self.assertEqual(len({t.camera_id for t in grid.tiles if t.camera_id}), 3)    # nobody lost
        self.assertEqual(changed, [1])
        # The assignment is persistent.
        self.assertEqual(self.ws.registry.get(cams[2].camera_id).tile_index, 0)
        fresh = self.track(CameraGridWidget(self.ws.registry, {}))
        self.assertEqual(fresh.tiles[0].camera_id, cams[2].camera_id)


class LiveGridTests(UITestCase):
    def test_tiles_show_live_video_status_and_overlays(self):
        engine, cams = self.live_engine(3)
        grid = self.track(CameraGridWidget(self.ws.registry, {"multicam_grid_layout": 2}))
        grid.resize(1000, 700)
        grid.show()
        grid.bind_engine(engine)
        self.assertTrue(wait_until(lambda: all(t._pixmap is not None for t in grid.tiles[:3])))
        self.assertTrue(wait_until(lambda: all(t._overlay and t._overlay["items"] for t in grid.tiles[:3])))
        self.assertTrue(wait_until(lambda: grid.tiles[0]._status.get("last_plate") == "TS 09 AB 1234"))
        tile = grid.tiles[0]
        self.assertEqual(tile._status["status"], "online")
        self.assertEqual(tile.camera_name, "Cam 1")
        self.assertGreater(tile._status["last_frame_time"], 0)
        item = tile._overlay["items"][0]
        self.assertEqual((item["plate"], item["track_id"] >= 1), ("TS 09 AB 1234", True))
        self.assertIsNone(grid.tiles[3].camera_id)                     # fourth tile stays unassigned
        image = grid.grab().toImage()
        self.assertFalse(image.isNull())
        self.assertTrue(wait_until(lambda: "online" in grid.summary_label.text(), 4))
        self.assertIn("3/3 online", grid.summary_label.text())

    def test_tile_pixels_are_the_video_not_a_flat_fill(self):
        engine, cams = self.live_engine(1)
        grid = self.track(CameraGridWidget(self.ws.registry, {}))
        grid.resize(900, 650)
        grid.show()
        grid.bind_engine(engine)
        self.assertTrue(wait_until(lambda: grid.tiles[0]._pixmap is not None))
        pump(0.2)

        def census(tile):
            image = tile.grab().toImage()
            red = dark = other = 0
            for y in range(30, image.height() - 30, 5):       # skip the header / footer strips
                for x in range(6, image.width() - 6, 5):
                    c = image.pixelColor(x, y)
                    if c.red() > 150 and c.green() < 90 and c.blue() < 90:
                        red += 1                               # the simulated (red) vehicle
                    elif max(c.red(), c.green(), c.blue()) < 70:
                        dark += 1                              # the dark road background
                    else:
                        other += 1
            return red, dark, other

        red, dark, other = census(grid.tiles[0])
        self.assertGreater(red, 20)                            # the vehicle is visible
        self.assertGreater(dark, (red + dark + other) * 0.5)   # most of the tile is the frame itself
        # An unassigned tile is plain dark, with no status colour flooding it.
        red, dark, other = census(grid.tiles[1])
        self.assertEqual(red, 0)
        self.assertGreater(dark, (dark + other) * 0.9)

    def test_click_to_enlarge_and_return_to_previous_layout(self):
        engine, cams = self.live_engine(5)
        grid = self.track(CameraGridWidget(self.ws.registry, {}))
        grid.resize(1000, 700)
        grid.show()
        grid.bind_engine(engine)
        grid.set_grid_layout(4)
        pump(0.1)

        QTest.mouseClick(grid.tiles[2], Qt.MouseButton.LeftButton)     # click a camera tile
        pump(0.1)
        self.assertEqual(grid.enlarged_camera, cams[2].camera_id)
        self.assertIs(grid.stack.currentWidget(), grid.single_tile)
        self.assertEqual(grid.single_tile.camera_name, "Cam 3")
        self.assertTrue(grid.back_button.isVisible())
        self.assertEqual(engine.scheduler.priority_camera, cams[2].camera_id)   # AI priority follows
        self.assertTrue(wait_until(lambda: grid.single_tile._pixmap is not None))
        self.assertGreater(grid.single_tile.width(), grid.tiles[0].width() * 2)

        QTest.mouseClick(grid.back_button, Qt.MouseButton.LeftButton)
        pump(0.1)
        self.assertIsNone(grid.enlarged_camera)
        self.assertEqual((grid.grid_layout, len(grid.tiles)), (4, 16))        # previous layout restored
        self.assertIsNone(engine.scheduler.priority_camera)

        grid.show_camera(cams[0].camera_id)
        QTest.mouseClick(grid.single_tile, Qt.MouseButton.LeftButton)        # clicking the picture also returns
        pump(0.05)
        self.assertIsNone(grid.enlarged_camera)
        grid.show_camera(cams[0].camera_id)
        QTest.keyClick(grid, Qt.Key.Key_Escape)
        pump(0.05)
        self.assertIsNone(grid.enlarged_camera)

    def test_unassigned_tile_click_does_nothing(self):
        grid = self.track(CameraGridWidget(self.ws.registry, {}))
        grid.show()
        QTest.mouseClick(grid.tiles[0], Qt.MouseButton.LeftButton)
        self.assertIsNone(grid.enlarged_camera)

    def test_header_icons_explain_themselves(self):
        cam = self.ws.add_camera("Gate 1", "100")
        grid = self.track(CameraGridWidget(self.ws.registry, {}))
        grid.resize(900, 600)
        grid.show()
        pump()
        assigned = next(t for t in grid.tiles if t.camera_id == cam.camera_id)
        empty = next(t for t in grid.tiles if t.camera_id is None)
        for tile in (assigned, empty):                                      # every tile has all three
            self.assertEqual(list(tile._control_rects()), ["fullscreen", "enlarge", "settings"])
            self.assertEqual(tile._control_tip("enlarge"), "Enlarge in the camera area")
            self.assertEqual(tile._control_tip("fullscreen"), "Full screen")
        self.assertEqual(assigned._control_tip("settings"), "Camera settings")
        self.assertIn("Assign a camera", empty._control_tip("settings"))
        self.assertIn("Esc", grid.single_tile._control_tip("enlarge"))

    def click_icon(self, tile, control):
        QTest.mouseClick(tile, Qt.MouseButton.LeftButton, pos=tile._control_rects()[control].center())
        pump(0.05)

    def test_each_tile_enlarges_in_the_camera_area_from_its_icon(self):
        cam = self.ws.add_camera("Gate 1", "100")
        grid = self.track(CameraGridWidget(self.ws.registry, {}))
        grid.resize(900, 600)
        grid.show()
        pump(0.1)
        empty = grid.tiles[2]
        self.click_icon(empty, "enlarge")                                   # works on an empty tile too
        self.assertTrue(grid.is_enlarged)
        self.assertIsNone(grid.enlarged_camera)
        self.assertIs(grid.stack.currentWidget(), grid.single_tile)
        self.assertEqual(grid.single_tile.slot, empty.slot)                 # "Camera 3 | Unassigned"
        self.assertFalse(grid.camera_fullscreen)                            # only the camera area
        self.click_icon(grid.single_tile, "enlarge")                        # same icon returns
        self.assertFalse(grid.is_enlarged)
        self.assertEqual(grid.selected_slot, empty.slot)

        self.click_icon(grid.tiles[0], "enlarge")
        self.assertEqual(grid.enlarged_camera, cam.camera_id)
        grid._assign(cam.camera_id, 0)                                      # still fine after a refresh
        self.assertEqual(grid.enlarged_camera, cam.camera_id)

    def test_each_tile_goes_full_screen_from_its_icon(self):
        cams = [self.ws.add_camera(f"Gate {i}", str(100 + i)) for i in (1, 2)]
        grid = self.track(CameraGridWidget(self.ws.registry, {}))
        grid.resize(900, 600)
        grid.show()
        pump(0.1)
        requests = []
        grid.camera_fullscreen_toggled.connect(requests.append)

        self.click_icon(grid.tiles[1], "fullscreen")                        # camera 2 alone, full screen
        self.assertEqual(requests, [True])
        self.assertTrue(grid.camera_fullscreen and grid.single_tile.fullscreen_view)
        self.assertEqual(grid.enlarged_camera, cams[1].camera_id)
        self.assertEqual(list(grid.single_tile._control_rects()), ["fullscreen", "settings"])
        self.assertEqual(grid.single_tile._control_tip("fullscreen"), "Exit full screen (Esc)")
        QTest.keyClick(grid, Qt.Key.Key_Escape)                             # Esc: straight back to the grid
        pump(0.05)
        self.assertEqual(requests, [True, False])
        self.assertFalse(grid.is_enlarged or grid.camera_fullscreen)

        self.click_icon(grid.tiles[3], "fullscreen")                        # an empty tile goes full screen
        self.assertTrue(grid.camera_fullscreen)
        self.assertIsNone(grid.enlarged_camera)
        grid._assign(cams[0].camera_id, grid.tiles[3].slot)                 # assigned while full screen
        self.assertEqual(grid.enlarged_camera, cams[0].camera_id)           # ...shows it live, still full
        self.assertTrue(grid.camera_fullscreen)
        self.click_icon(grid.single_tile, "fullscreen")                     # exit icon
        self.assertFalse(grid.is_enlarged or grid.camera_fullscreen)

        grid.show_camera(cams[1].camera_id)                                 # from the enlarged view...
        self.click_icon(grid.single_tile, "fullscreen")
        self.assertTrue(grid.camera_fullscreen)
        QTest.keyClick(grid, Qt.Key.Key_Escape)                             # ...Esc goes back to it
        pump(0.05)
        self.assertFalse(grid.camera_fullscreen)
        self.assertEqual(grid.enlarged_camera, cams[1].camera_id)
        self.assertEqual(requests, [True, False, True, False, True, False])

    def test_fullscreen_button_and_layered_escape(self):
        engine, cams = self.live_engine(2)
        grid = self.track(CameraGridWidget(self.ws.registry, {}))
        grid.resize(900, 600)
        grid.show()
        grid.bind_engine(engine)
        pump(0.1)                                                      # window activation (shortcuts)
        requests = []
        grid.fullscreen_toggled.connect(requests.append)
        QTest.mouseClick(grid.fullscreen_button, Qt.MouseButton.LeftButton)
        self.assertEqual(requests, [True])                             # the host window applies it
        grid.set_fullscreen(True)
        self.assertEqual(grid.fullscreen_button.text(), "Exit full screen")
        grid.show_camera(cams[0].camera_id)
        QTest.keyClick(grid, Qt.Key.Key_Escape)                        # first Esc: enlarged -> grid
        pump(0.05)
        self.assertIsNone(grid.enlarged_camera)
        self.assertEqual(requests, [True])
        QTest.keyClick(grid, Qt.Key.Key_Escape)                        # second Esc: leave full screen
        self.assertEqual(requests, [True, False])
        grid.set_fullscreen(False)
        self.assertEqual(grid.fullscreen_button.text(), "Full screen")
        QTest.keyClick(grid, Qt.Key.Key_Escape)                        # nothing left to leave
        self.assertEqual(requests, [True, False])

    def test_camera_error_is_shown_on_its_tile_only(self):
        good = self.ws.add_camera("Gate 1", "100", inference_interval_ms=100)
        bad = self.ws.add_camera("Exit Gate", "rtsp://admin:pw@10.0.0.9/live", inference_interval_ms=100)

        def factory(source):
            return FakeCapture(self.moving()) if source == 100 else FakeCapture(opened=False)

        engine = self.ws.engine(PipelineComponents(vehicle_detector=RectangleDetector()),
                                synchronous=False, capture_factory=factory)
        engine.start()
        grid = self.track(CameraGridWidget(self.ws.registry, {}))
        grid.resize(900, 600)
        grid.show()
        grid.bind_engine(engine)
        self.assertTrue(wait_until(lambda: grid.tiles[0]._status.get("status") == "online"
                                   and grid.tiles[1]._status.get("status") == "offline"))
        self.assertIsNotNone(grid.tiles[0]._pixmap)
        self.assertIsNone(grid.tiles[1]._pixmap)
        self.assertIn("Cannot open", grid.tiles[1]._status["message"])
        self.assertNotIn("pw", grid.tiles[1]._status["message"])       # credentials never displayed
        grid.grab()                                                    # offline tile paints fine

    def test_enable_disable_from_the_grid(self):
        engine, cams = self.live_engine(2)
        grid = self.track(CameraGridWidget(self.ws.registry, {}))
        grid.show()
        grid.bind_engine(engine)
        self.assertTrue(wait_until(lambda: grid.tiles[0]._status.get("status") == "online"))
        grid._set_enabled(cams[0].camera_id, False)
        self.assertTrue(wait_until(lambda: grid.tiles[0]._status.get("status") == "disabled"))
        self.assertFalse(self.ws.registry.get(cams[0].camera_id).enabled)
        self.assertEqual(engine.get_stats()["cameras_enabled"], 1)
        grid._set_enabled(cams[0].camera_id, True)
        self.assertTrue(wait_until(lambda: grid.tiles[0]._status.get("status") == "online"))

    def test_ui_stays_responsive_with_a_full_6x6_wall(self):
        detector = RectangleDetector()
        engine, cams = self.live_engine(36, detector)
        grid = self.track(CameraGridWidget(self.ws.registry, {"multicam_grid_layout": 6}))
        grid.resize(1400, 900)
        grid.show()
        grid.bind_engine(engine)
        self.assertTrue(wait_until(lambda: sum(1 for t in grid.tiles if t._pixmap is not None) == 36, 20))

        # While 36 feeds render, measure how long the GUI thread is ever blocked.
        calls_before = detector.calls
        worst, last, started = 0.0, time.time(), time.time()
        while time.time() - started < 2.0:
            app().processEvents()
            now = time.time()
            worst, last = max(worst, now - last), now
            time.sleep(0.002)
        self.assertLess(worst, 0.5)                                    # no long UI stalls
        ai_passes = detector.calls - calls_before
        frames_shown = sum(t._seq for t in grid.tiles)
        self.assertLess(ai_passes, frames_shown)                       # preview is not tied to AI
        self.assertLessEqual(ai_passes, 36 * 2.0 / 0.1 * 1.2)          # bounded by the AI interval


class CameraDialogTests(UITestCase):
    def test_points_roundtrip(self):
        points = [[0.1, 0.6], [0.9, 0.6]]
        self.assertEqual(parse_points(format_points(points)), points)
        self.assertEqual(parse_points(" 0.1,0.2 ;0.3 , 0.4;"), [[0.1, 0.2], [0.3, 0.4]])
        for bad in ("0.1;0.2", "a,b", "1.5,0.2"):
            with self.assertRaises(ValueError):
                parse_points(bad)

    def test_add_camera_through_the_dialog(self):
        dialog = self.track(CameraEditDialog(self.ws.registry, None, None, 400, default_tile=5))
        dialog.name_edit.setText("Gate 1")
        dialog.source_edit.setText("rtsp://admin:topsecret@10.0.0.5:554/stream1")
        dialog.location_edit.setText("Front entrance")
        dialog.role_combo.setCurrentIndex(dialog.role_combo.findData("entry"))
        dialog.zone_type_combo.setCurrentIndex(dialog.zone_type_combo.findData("line"))
        dialog.zone_points_edit.setText("0.1,0.6; 0.9,0.6")
        dialog.direction_combo.setCurrentIndex(dialog.direction_combo.findData("forward"))
        dialog._on_save()

        cam = dialog.result_camera
        self.assertIsNotNone(cam)
        self.assertEqual((cam.name, cam.role, cam.location), ("Gate 1", "entry", "Front entrance"))
        self.assertEqual(cam.zone, {"type": "line", "points": [[0.1, 0.6], [0.9, 0.6]], "direction": "forward"})
        self.assertEqual((cam.inference_interval_ms, cam.tile_index), (400, 5))
        self.assertNotIn("topsecret", cam.source)
        self.assertNotIn("topsecret", (self.ws.dir / "cameras.json").read_text(encoding="utf-8"))
        self.assertIn("topsecret", self.ws.registry.resolve_source(cam))

    def test_edit_keeps_identity_and_can_change_password(self):
        cam = self.ws.add_camera("Gate 1", "rtsp://admin:old@10.0.0.5/s")
        dialog = self.track(CameraEditDialog(self.ws.registry, cam, None))
        self.assertEqual(dialog.source_edit.text(), "rtsp://admin@10.0.0.5/s")       # password not shown
        self.assertIn("unchanged", dialog.password_edit.placeholderText())
        dialog.name_edit.setText("Main Entrance")
        dialog.password_edit.setText("new-secret")
        dialog.enabled_check.setChecked(False)
        dialog._on_save()
        saved = self.ws.registry.get(cam.camera_id)
        self.assertEqual((saved.name, saved.enabled, saved.created_at), ("Main Entrance", False, cam.created_at))
        self.assertEqual(self.ws.registry.resolve_source(saved), "rtsp://admin:new-secret@10.0.0.5/s")

    def test_validation_blocks_bad_input(self):
        self.ws.add_camera("Gate 1", "0")
        dialog = self.track(CameraEditDialog(self.ws.registry, None, None))
        with mock.patch("desktop.widgets.camera_manager_dialog.QMessageBox.warning") as warning:
            dialog._on_save()                                               # no name
            dialog.name_edit.setText("gate 1")
            dialog._on_save()                                               # no source
            dialog.source_edit.setText("1")
            dialog._on_save()                                               # duplicate name
            dialog.name_edit.setText("Gate 2")
            dialog.zone_type_combo.setCurrentIndex(dialog.zone_type_combo.findData("polygon"))
            dialog.zone_points_edit.setText("0.1,0.1; 0.9,0.1")
            dialog._on_save()                                               # polygon needs 3 points
        self.assertEqual(warning.call_count, 4)
        self.assertIsNone(dialog.result_camera)
        self.assertEqual(len(self.ws.registry.list()), 1)

    def test_manager_lists_and_applies_changes_to_a_running_engine(self):
        engine, cams = self.live_engine(2)
        dialog = self.track(CameraManagerDialog(self.ws.registry, engine, {}))
        changes = []
        dialog.cameras_changed.connect(lambda: changes.append(1))
        self.assertEqual(dialog.table.rowCount(), 2)
        self.assertEqual(dialog.table.item(0, 0).text(), "Cam 1")
        self.assertTrue(wait_until(lambda: (dialog._refresh_status() or True)
                                   and dialog.table.item(0, 4).text().startswith("Online")))

        dialog.table.selectRow(0)
        dialog.toggle_selected()                                            # disable
        self.assertFalse(self.ws.registry.get(cams[0].camera_id).enabled)
        self.assertEqual(engine.get_stats()["cameras_enabled"], 1)
        self.assertEqual(dialog.table.item(0, 4).text(), "Disabled")
        self.assertEqual(dialog.toggle_button.text(), "Enable")

        dialog.table.selectRow(1)
        with mock.patch("desktop.widgets.camera_manager_dialog.QMessageBox.question",
                        return_value=mock.ANY) as question:
            from PyQt6.QtWidgets import QMessageBox
            question.return_value = QMessageBox.StandardButton.Yes
            dialog.remove_selected()
        self.assertEqual([c.name for c in self.ws.registry.list()], ["Cam 1"])
        self.assertEqual(dialog.table.rowCount(), 1)
        self.assertEqual(engine.get_stats()["cameras_enabled"], 0)
        self.assertEqual(len(changes), 2)


class SettingsDialogTests(UITestCase):
    def test_multicam_tab_loads_and_saves_alongside_existing_tabs(self):
        from PyQt6.QtWidgets import QTabWidget
        from desktop.settings import DEFAULT_SETTINGS, _validate_settings
        from desktop.widgets.settings_dialog import SettingsDialog

        settings = dict(DEFAULT_SETTINGS)
        settings.update(multicam_grid_layout=4, display_timezone="Asia/Kolkata", reid_backend="mobilenet",
                        ocr_cloud_fallback="off", event_cooldown_seconds=45, evidence_retention_days=7,
                        evidence_max_mb=512, multicam_default_interval_ms=750, reid_window_minutes=30,
                        reid_probable_threshold=0.85, plate_reliable_confidence=0.7,
                        multicam_max_frame_width=960)
        dialog = self.track(SettingsDialog(settings, None))
        tabs = dialog.findChild(QTabWidget)
        names = [tabs.tabText(i) for i in range(tabs.count())]
        self.assertEqual(names, ["AWS Cloud DB", "AWS Cognito Auth", "Camera", "Multi-Camera",
                                 "Detection & AI", "Cloud Storage & S3", "OCR Providers"])

        collected = dialog._collect_values()
        for key in ("multicam_grid_layout", "display_timezone", "reid_backend", "ocr_cloud_fallback",
                    "event_cooldown_seconds", "evidence_retention_days", "evidence_max_mb",
                    "multicam_default_interval_ms", "reid_window_minutes", "reid_probable_threshold",
                    "plate_reliable_confidence", "multicam_max_frame_width"):
            self.assertEqual(collected[key], settings[key], key)
        # Existing settings still round-trip untouched.
        for key in ("camera_source", "confidence_threshold", "overlay_mode", "ocr_enabled", "database_mode"):
            self.assertEqual(collected[key], settings[key], key)

        dialog.grid_layout_combo.setCurrentIndex(dialog.grid_layout_combo.findData(6))
        collected = dialog._collect_values()
        self.assertEqual(collected["multicam_grid_layout"], 6)
        self.assertEqual(_validate_settings(collected)["multicam_grid_layout"], 6)   # survives saving


class HistoryAndEventPanelTests(UITestCase):
    def populate(self):
        det, ocr = FakeDetector(), FakeOCRReader("TS09AB1234", 0.9)
        gate = self.ws.add_camera("Gate 1", role="entry",
                                  zone={"type": "line", "points": [[0.0, 0.6], [1.0, 0.6]], "direction": "any"})
        road = self.ws.add_camera("North Road")
        engine = self.ws.engine(PipelineComponents(vehicle_detector=det, ocr_reader=ocr,
                                                   color_classifier=FakeColorClassifier()), username="operator")
        t = drive_vehicle(engine, det, gate.camera_id, start=T0)
        t = drive_vehicle(engine, det, road.camera_id, start=t + 120)
        ocr.next = None                                                   # two similar unplated vehicles
        t = drive_vehicle(engine, det, gate.camera_id, start=t + 600, colour="blue")
        drive_vehicle(engine, det, road.camera_id, start=t + 60, colour="blue")
        return engine, gate, road

    def panel(self, engine=None, **kwargs):
        panel = self.track(HistoryPanel(self.ws.store, self.ws.registry, engine, tz_name="UTC", **kwargs))
        panel.resize(900, 700)
        panel.show()
        return panel

    def test_plate_search_shows_timeline_across_cameras(self):
        engine, gate, road = self.populate()
        panel = self.panel(engine)
        results = panel.search_plate("TS09AB1234", exact=True)
        self.assertEqual(len(results), 1)
        self.assertEqual(panel.results.rowCount(), 1)
        self.assertEqual(panel.results.item(0, 0).text(), "TS 09 AB 1234")
        self.assertEqual(panel.results.item(0, 1).text(), "Confirmed")

        rows = [[panel.timeline.item(r, c).text() for c in range(panel.timeline.columnCount())]
                for r in range(panel.timeline.rowCount())]
        self.assertEqual([(r[1], r[2].split("  (")[0]) for r in rows], [
            ("Gate 1", "Vehicle first observed"), ("Gate 1", "Entry event"),
            ("North Road", "Vehicle observed (new camera)")])
        self.assertEqual(rows[0][0], "2027-01-15 08:00:00")               # shown in the display timezone
        self.assertEqual(rows[0][3], "TS 09 AB 1234")
        self.assertTrue(rows[0][6].startswith("Confirmed"))
        self.assertEqual(rows[0][7], "#1")
        self.assertIn("Gate 1 &rarr; North Road", panel.summary_label.text())
        self.assertIn("2 observation(s) on 2 camera(s)", panel.summary_label.text())
        # Evidence snapshot of the selected observation is shown.
        self.assertFalse(panel.snapshot_label.pixmap().isNull())
        self.assertIn("OCR read", panel.detail_label.text())

    def test_partial_search_and_filters(self):
        engine, gate, road = self.populate()
        panel = self.panel(engine)
        self.assertEqual(len(panel.search_plate("09AB")), 1)
        self.assertEqual(len(panel.search_plate("ZZZ")), 0)
        self.assertIn("No vehicles", panel.result_label.text())
        self.assertEqual(panel.timeline.rowCount(), 0)

        panel.reset_filters()
        self.assertEqual(len(panel.search()), 3)                           # 1 plated + 2 unplated identities
        panel.camera_combo.setCurrentIndex(panel.camera_combo.findData(road.camera_id))
        self.assertEqual(len(panel.search()), 2)
        panel.color_edit.setText("blue")
        self.assertEqual(len(panel.search()), 1)
        panel.reset_filters()
        panel.confidence_combo.setCurrentIndex(panel.confidence_combo.findData("ocr_confidence"))
        panel.confidence_spin.setValue(0.8)
        self.assertEqual(len(panel.search()), 1)
        panel.reset_filters()
        panel.from_check.setChecked(True)
        panel.from_edit.setDateTime(panel.from_edit.dateTime().addYears(5))   # far future
        self.assertEqual(len(panel.search()), 0)

    def test_probable_match_is_visibly_different_and_reviewable(self):
        engine, gate, road = self.populate()
        panel = self.panel(engine, can_review=True, reviewer="operator")
        panel.search()
        unplated = [r for r in range(panel.results.rowCount()) if panel.results.item(r, 0).text() == "No plate"]
        self.assertEqual(len(unplated), 2)
        self.assertEqual({panel.results.item(r, 1).text() for r in unplated}, {"Unresolved"})

        panel.results.selectRow(unplated[0])
        self.assertTrue(panel.matches_group.isVisible())
        self.assertEqual(panel.matches.rowCount(), 1)
        self.assertIn("appearance", panel.matches.item(0, 2).text())
        self.assertIn("estimated", panel.matches_group.title())
        self.assertTrue(panel.confirm_button.isEnabled())
        association = panel.timeline.item(0, 6).text()
        self.assertTrue(association.startswith("Probable") or association.startswith("Unresolved"))

        with mock.patch("desktop.widgets.history_panel.QMessageBox.question") as question:
            from PyQt6.QtWidgets import QMessageBox
            question.return_value = QMessageBox.StandardButton.Yes
            panel._review(True)
        self.assertEqual(len(self.ws.store.search_vehicles()), 2)          # merged: 3 -> 2 identities
        rows = [(panel.timeline.item(r, 1).text(), panel.timeline.item(r, 2).text().split("  (")[0])
                for r in range(panel.timeline.rowCount())]
        # Both sightings (and the entry event of the first) now sit on one identity's timeline.
        self.assertEqual(rows, [("Gate 1", "Vehicle first observed"), ("Gate 1", "Entry event"),
                                ("North Road", "Vehicle observed (new camera)")])
        self.assertEqual(panel.matches.rowCount(), 0)                      # nothing left to review

    def test_review_requires_authorisation(self):
        engine, gate, road = self.populate()
        panel = self.panel(engine, can_review=False)
        panel.search()
        row = next(r for r in range(panel.results.rowCount()) if panel.results.item(r, 0).text() == "No plate")
        panel.results.selectRow(row)
        self.assertFalse(panel.confirm_button.isEnabled())
        self.assertFalse(panel.reject_button.isEnabled())
        panel._review(True)                                                # ignored
        self.assertEqual(len(self.ws.store.search_vehicles()), 3)

    def test_event_feed_and_opening_history_from_an_event(self):
        engine, gate, road = self.populate()
        events = self.track(EventPanel(tz_name="UTC"))
        events.load_recent(self.ws.store)
        self.assertEqual(events.table.rowCount(), len(self.ws.events))
        labels = [events.table.item(r, 2).text() for r in range(events.table.rowCount())]
        for expected in ("Vehicle observed", "Plate recognised", "ENTRY", "Seen on another camera",
                         "Possible match"):
            self.assertIn(expected, labels)
        self.assertIn("Gate 1", {events.table.item(r, 1).text() for r in range(events.table.rowCount())})
        times = [events.table.item(r, 0).text() for r in range(events.table.rowCount())]
        self.assertEqual(times, sorted(times, reverse=True))               # newest first

        events.filter_combo.setCurrentIndex(events.filter_combo.findData("movement"))
        self.assertEqual([events.table.item(r, 2).text() for r in range(events.table.rowCount())],
                         ["ENTRY", "ENTRY"])
        events.filter_combo.setCurrentIndex(0)

        live = {"event_type": "camera_offline", "category": "camera", "camera_name": "Exit Gate",
                "timestamp": "2027-01-15T09:00:00.000+00:00", "message": "Camera offline: Cannot open"}
        events.add_event(live)
        self.assertEqual(events.table.item(0, 2).text(), "Camera offline")
        self.assertEqual(events.table.item(0, 1).text(), "Exit Gate")

        requested = []
        events.vehicle_requested.connect(requested.append)
        row = next(r for r in range(events.table.rowCount()) if events.table.item(r, 2).text() == "ENTRY")
        events._on_double_click(events.table.model().index(row, 0))
        self.assertEqual(len(requested), 1)

        panel = self.panel(engine)
        panel.show_vehicle(requested[0])
        self.assertEqual(panel.results.rowCount(), 1)
        self.assertGreater(panel.timeline.rowCount(), 0)

    def test_event_feed_is_bounded(self):
        events = self.track(EventPanel(max_rows=50))
        for i in range(200):
            events.add_event({"event_type": "vehicle_observed", "category": "observation",
                              "timestamp": "2027-01-15T09:00:00.000+00:00", "message": str(i)})
        self.assertEqual(events.table.rowCount(), 50)
        self.assertEqual(len(events.events), 50)
        self.assertEqual(events.table.item(0, 4).text(), "199")


class MainWindowTests(UITestCase):
    """The real MainWindow, with storage redirected to a temp folder and scripted AI components."""

    def setUp(self):
        super().setUp()
        self.home = Path(tempfile.mkdtemp(prefix="sentrix_home_"))
        self.patches = [
            mock.patch("desktop.settings.get_settings_path", return_value=self.home / "settings.json"),
            mock.patch("multicam.camera_config.SecretStore", MemorySecretStore),
            mock.patch("desktop.main_window.QSystemTrayIcon.isSystemTrayAvailable", return_value=False),
        ]
        for p in self.patches:
            p.start()

    def tearDown(self):
        super().tearDown()
        # Newest first: window() patches CameraStream.__init__ on every call, and undoing those
        # oldest-first would leave the patch in place for whatever test runs next.
        for p in reversed(self.patches):
            p.stop()
        shutil.rmtree(self.home, ignore_errors=True)

    def window(self, sources=None):
        from desktop.main_window import MainWindow
        from desktop.settings import DEFAULT_SETTINGS
        from multicam.capture import CameraStream

        factory = lambda source: FakeCapture(self.moving())
        original_init = CameraStream.__init__

        def patched_init(stream, *args, **kwargs):
            kwargs["capture_factory"] = factory
            original_init(stream, *args, **kwargs)

        patcher = mock.patch.object(CameraStream, "__init__", patched_init)
        patcher.start()
        self.patches.append(patcher)

        settings = dict(DEFAULT_SETTINGS)
        settings["make_model_enabled"] = False
        window = MainWindow({"username": "operator"}, settings, db_manager=None)
        # Scripted AI components instead of loading YOLO / EasyOCR.
        window._vehicle_detector = RectangleDetector()
        window._plate_detector = None
        window._ocr_reader = FakeOCRReader("TS09AB1234", 0.9)
        window._color_classifier = FakeColorClassifier()
        window._make_model_classifier = None
        window._alert_engine = None
        self.track(window)
        return window

    def test_a_vehicle_record_sent_again_updates_its_row(self):
        from desktop.widgets.data_pane import DataPane
        pane = DataPane()
        self.track(pane)
        pane.append_detection({"detection_id": "obs_1", "timestamp": "2026-10-25T10:00:00+00:00",
                               "plate_number": "TS 09 AB 1234 ?", "vehicle_type": "car"})
        pane.append_detection({"detection_id": "obs_2", "timestamp": "2026-10-25T10:00:05+00:00",
                               "plate_number": None, "vehicle_type": "car"})
        pane.table.selectRow([pane.table.item(r, 1).text() for r in range(2)].index("TS 09 AB 1234 ?"))
        pane.append_detection({"detection_id": "obs_1", "timestamp": "2026-10-25T10:00:00+00:00",
                               "plate_number": "TS 09 AB 1234", "vehicle_type": "car"})
        self.assertEqual(pane.table.rowCount(), 2)                         # updated, not added
        self.assertIn("TS 09 AB 1234", [pane.table.item(r, 1).text() for r in range(2)])
        self.assertEqual(pane.selected_detection()["plate_number"], "TS 09 AB 1234")   # still selected

    def test_a_vehicle_row_shows_progress_then_its_plate(self):
        from desktop.widgets.data_pane import DataPane, NO_PLATE_TEXT
        pane = DataPane()
        self.track(pane)
        base = {"detection_id": "obs_9", "timestamp": "2026-10-25T10:00:00+00:00", "vehicle_type": "car"}
        for status, label in (("scanning", "Scanning"), ("extracting", "Extracting"), ("verifying", "Verifying")):
            pane.append_detection({**base, "plate_number": None, "result_status": status})
            self.assertEqual(pane.table.rowCount(), 1)
            self.assertTrue(pane.table.item(0, 1).text().startswith(label))
            self.assertNotIn("No plate", pane.table.item(0, 1).text())
        before = pane.table.item(0, 1).text()
        pane._animate_progress()
        self.assertNotEqual(pane.table.item(0, 1).text(), before)          # the dots move
        pane.append_detection({**base, "plate_number": "TS 09 AB 1234", "result_status": "final"})
        self.assertEqual((pane.table.rowCount(), pane.table.item(0, 1).text()), (1, "TS 09 AB 1234"))
        pane.append_detection({"detection_id": "obs_10", "timestamp": "2026-10-25T10:01:00+00:00",
                               "plate_number": None, "result_status": "final"})
        self.assertIn(NO_PLATE_TEXT, [pane.table.item(r, 1).text() for r in range(2)])
        pane.remove_detection("obs_10")                                    # folded into another vehicle
        self.assertEqual(pane.table.rowCount(), 1)

    def test_starts_with_no_cameras_and_keeps_existing_panes(self):
        window = self.window()
        window._start_multicam()
        window.show()
        pump(0.2)
        from desktop.widgets.data_pane import DataPane
        from desktop.widgets.performance_widget import PerformanceWidget
        self.assertIsInstance(window.video_pane, CameraGridWidget)
        self.assertIsInstance(window.data_pane, DataPane)                  # existing table kept
        self.assertIsInstance(window.performance_pane, PerformanceWidget)  # existing monitor kept
        self.assertEqual([window.right_tabs.tabText(i) for i in range(3)], ["Detections", "Events", "History"])
        self.assertEqual(list(window.nav_menus), ["Cameras", "Tools", "Help"])
        for key, menu in window.nav_menus.items():
            self.assertIs(window.nav_menu_buttons[key].menu(), menu)        # opened from the header
        def texts(menu):
            out = []
            for action in menu.actions():
                out.append(action.text())
                if action.menu() is not None:
                    out.extend(texts(action.menu()))
            return out
        commands = [t for m in window.nav_menus.values() for t in texts(m)]
        for command in ("Webcam...", "RTSP Stream...", "Video File...", "Stop All Feeds", "Start All Feeds",
                        "Exit", "Manage Cameras...", "Add Camera...", "Back to Grid", "Vehicle History...",
                        "Watchlist...", "Settings...", "About"):
            self.assertIn(command, commands)                               # nothing from the old menu bar lost
        self.assertIsNotNone(window.engine)
        self.assertTrue(window.engine._is_running)
        self.assertIn("No cameras configured", window.status_bar.currentMessage())
        self.assertTrue((self.home / "sentrix_history.db").exists())       # storage went to the temp home
        window.performance_pane.update_metrics()                           # works against the engine
        self.assertIn("ms", window.performance_pane.processing_label.text())   # a measured time, not a placeholder

    def test_end_to_end_camera_to_history(self):
        window = self.window()
        window._start_multicam()
        window.resize(1500, 900)
        window.show()
        window.start_feed("0")                                             # File > Camera Source > Webcam
        cam = window.registry.list()[0]
        self.assertEqual(cam.name, "Webcam 0")
        self.assertEqual(window.video_pane.enlarged_camera, cam.camera_id)

        table = window.data_pane.table
        # The vehicle's row appears while its plate is read (Scanning/Extracting/Verifying), then shows it.
        plated = lambda: [r for r in range(table.rowCount()) if table.item(r, 1).text() == "TS 09 AB 1234"]
        self.assertTrue(wait_until(lambda: bool(plated()), 15))
        self.assertEqual(table.item(plated()[0], 6).text(), "Webcam 0")              # camera column
        self.assertTrue(wait_until(lambda: window.event_pane.table.rowCount() >= 2))
        labels = {window.event_pane.table.item(r, 2).text() for r in range(window.event_pane.table.rowCount())}
        self.assertTrue({"Camera online", "Plate recognised"} <= labels)

        window.right_tabs.setCurrentWidget(window.history_pane)
        results = window.history_pane.search_plate("TS09AB1234")
        self.assertEqual(len(results), 1)
        self.assertEqual(window.history_pane.timeline.item(0, 1).text(), "Webcam 0")
        vehicle_id = results[0]["vehicle_id"]
        window.right_tabs.setCurrentIndex(0)
        window.show_vehicle_history(vehicle_id)                            # as when double-clicking an event
        self.assertIs(window.right_tabs.currentWidget(), window.history_pane)
        self.assertEqual(window.history_pane.results.rowCount(), 1)
        self.assertFalse(window.grab().toImage().isNull())

    def test_layout_choice_is_remembered_without_dumping_settings(self):
        window = self.window()
        window._start_multicam()
        window.video_pane.set_grid_layout(6)
        pump()
        self.assertTrue(window._layout_actions[6].isChecked())
        import json
        saved = json.loads((self.home / "settings.json").read_text(encoding="utf-8"))
        self.assertEqual(saved, {"multicam_grid_layout": 6})               # nothing else written (no keys)
        from desktop.settings import load_settings
        self.assertEqual(load_settings()["multicam_grid_layout"], 6)
        window._layout_actions[4].trigger()                                # via the Cameras menu
        pump()
        self.assertEqual(window.video_pane.grid_layout, 4)

    def test_full_screen_camera_wall(self):
        window = self.window()
        window._start_multicam()
        window.resize(1500, 900)
        window.show()
        window.activateWindow()
        pump(0.2)
        side_width = window.main_splitter.sizes()[1]

        QTest.keyClick(window, Qt.Key.Key_F11)                             # Cameras > Full Screen (F11)
        pump(0.1)
        self.assertTrue(window.is_fullscreen and window.isFullScreen())
        self.assertTrue(window.fullscreen_action.isChecked())
        for part in (window.header_bar, window.side_splitter, window.footer_bar):
            self.assertFalse(part.isVisible())                             # only the cameras remain
        self.assertTrue(window.video_pane.isVisible() and window.toolbar_bar.isVisible())
        self.assertEqual(window.video_pane.fullscreen_button.text(), "Exit full screen")

        window.start_feed("0")                                             # enlarges the new camera
        self.assertIsNotNone(window.video_pane.enlarged_camera)
        QTest.keyClick(window, Qt.Key.Key_Escape)                          # first Esc: back to the grid
        pump(0.05)
        self.assertIsNone(window.video_pane.enlarged_camera)
        self.assertTrue(window.isFullScreen())
        QTest.keyClick(window, Qt.Key.Key_Escape)                          # second Esc: out of full screen
        pump(0.3)
        self.assertFalse(window.is_fullscreen or window.isFullScreen())
        self.assertFalse(window.fullscreen_action.isChecked())
        for part in (window.header_bar, window.side_splitter, window.footer_bar):
            self.assertTrue(part.isVisible())
        self.assertLessEqual(abs(window.main_splitter.sizes()[1] - side_width), 10)   # column width kept

        window.video_pane.fullscreen_button.click()                        # the toolbar button
        self.assertTrue(window.is_fullscreen)
        window.fullscreen_action.trigger()                                 # and the menu entry
        self.assertFalse(window.is_fullscreen)

    def test_one_camera_full_screen_from_its_tile(self):
        window = self.window()
        window._start_multicam()
        window.resize(1500, 900)
        window.show()
        window.activateWindow()
        window.start_feed("0")
        window.video_pane.show_grid()
        pump(0.2)
        grid, tile = window.video_pane, window.video_pane.tiles[0]
        chrome = (window.header_bar, window.toolbar_bar, window.side_splitter, window.footer_bar)

        def click_fullscreen_icon(target):
            QTest.mouseClick(target, Qt.MouseButton.LeftButton,
                             pos=target._control_rects()["fullscreen"].center())
            pump(0.1)

        click_fullscreen_icon(tile)                                        # only this camera, whole screen
        self.assertTrue(window.isFullScreen() and window.is_camera_fullscreen)
        self.assertEqual(grid.enlarged_camera, tile.camera_id)
        self.assertTrue(grid.single_tile.isVisible())
        for part in chrome:
            self.assertFalse(part.isVisible())                             # not even the toolbar
        QTest.keyClick(window, Qt.Key.Key_Escape)                          # Esc: back to the normal window
        pump(0.2)
        self.assertFalse(window.isFullScreen() or window.is_fullscreen)
        self.assertFalse(grid.is_enlarged)
        for part in chrome:
            self.assertTrue(part.isVisible())

        QTest.keyClick(window, Qt.Key.Key_F11)                             # camera wall full screen...
        pump(0.1)
        click_fullscreen_icon(grid.tiles[0])                               # ...then one camera from it
        self.assertTrue(window.is_camera_fullscreen)
        self.assertFalse(window.toolbar_bar.isVisible())
        QTest.keyClick(window, Qt.Key.Key_Escape)                          # back to the full-screen wall
        pump(0.1)
        self.assertTrue(window.isFullScreen() and not window.is_camera_fullscreen)
        self.assertTrue(window.toolbar_bar.isVisible() and not grid.is_enlarged)
        click_fullscreen_icon(grid.tiles[0])
        QTest.keyClick(window, Qt.Key.Key_F11)                             # F11 leaves full screen altogether
        pump(0.2)
        self.assertFalse(window.isFullScreen() or window.is_fullscreen or grid.camera_fullscreen)
        self.assertTrue(all(part.isVisible() for part in chrome))

    def test_stop_and_resume_and_clean_close(self):
        import threading
        window = self.window()
        window._start_multicam()
        window.start_feed("0")
        self.assertTrue(wait_until(lambda: window.engine.get_stats()["cameras_online"] == 1))
        window.stop_feed()
        self.assertFalse(window.engine._is_running)
        self.assertEqual([t.name for t in threading.enumerate() if t.name.startswith("Sentrix")], [])
        window.resume_feeds()
        self.assertTrue(wait_until(lambda: window.engine.get_stats()["cameras_online"] == 1))
        window.close()
        pump(0.1)
        self.assertEqual([t.name for t in threading.enumerate() if t.name.startswith("Sentrix")], [])

    def test_history_survives_restarting_the_window(self):
        window = self.window()
        window._start_multicam()
        window.start_feed("0")
        self.assertTrue(wait_until(lambda: window.data_pane.table.rowCount() >= 1, 15))
        window.close()
        pump(0.1)
        self.widgets.remove(window)

        again = self.window()                                               # "restart the application"
        again._start_multicam()
        self.assertEqual([c.name for c in again.registry.list()], ["Webcam 0"])     # cameras kept
        self.assertGreater(again.event_pane.table.rowCount(), 0)                    # event feed reloaded
        self.assertEqual(len(again.history_pane.search_plate("TS09AB1234")), 1)     # history kept

    def test_settings_changes_reach_the_engine(self):
        window = self.window()
        window._start_multicam()
        window.settings["event_cooldown_seconds"] = 999
        window.settings["display_timezone"] = "UTC"
        window.settings["overlay_mode"] = "minimal"
        window._apply_settings_live()
        self.assertEqual(window.engine.dedup.cooldown_seconds, 999)
        self.assertEqual(window.video_pane.overlay_mode, "minimal")
        self.assertEqual(window.history_pane.tz_name, "UTC")
        self.assertEqual(window.event_pane.tz_name, "UTC")


if __name__ == "__main__":
    unittest.main()
