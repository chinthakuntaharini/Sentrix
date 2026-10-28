import threading
import time
import unittest

from multicam.capture import (CameraStream, STATUS_OFFLINE, STATUS_ONLINE, STATUS_RECONNECTING,
                              STATUS_STOPPED, probe_network_source)
from tests.helpers import FakeCapture, make_frame


def wait_for(predicate, timeout=5.0, interval=0.01):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return False


class NetworkProbeTests(unittest.TestCase):
    def test_reachable_host_passes(self):
        import socket
        server = socket.socket()
        server.bind(("127.0.0.1", 0))
        server.listen(1)
        port = server.getsockname()[1]
        try:
            self.assertIsNone(probe_network_source(f"rtsp://user:pw@127.0.0.1:{port}/live", timeout=2))
        finally:
            server.close()

    def test_unreachable_host_fails_fast_without_leaking_credentials(self):
        started = time.time()
        message = probe_network_source("rtsp://admin:hunter2@127.0.0.1:1/live", timeout=2)
        self.assertLess(time.time() - started, 5)            # seconds, not FFmpeg's 30 s
        self.assertIn("Cannot reach 127.0.0.1:1", message)
        self.assertNotIn("hunter2", message)

    def test_non_network_sources_are_not_probed(self):
        self.assertIsNone(probe_network_source(0))
        self.assertIsNone(probe_network_source(r"C:\videos\gate.mp4"))
        self.assertIsNone(probe_network_source("udp://239.0.0.1:1234"))    # connectionless: cannot probe

    def test_default_ports(self):
        message = probe_network_source("rtsp://127.0.0.1/live", timeout=1)
        if message is not None:                               # nothing listens on 554 here
            self.assertIn(":554", message)

    def test_real_stream_reports_unreachable_camera(self):
        statuses = []
        stream = CameraStream("cam_x", "rtsp://admin:hunter2@127.0.0.1:1/live", name="Dead",
                              reconnect_initial_s=0.05, reconnect_max_s=0.1,
                              on_status=lambda cid, status, msg: statuses.append((status, msg)))
        stream.start()                                        # real (non-fake) capture path
        try:
            self.assertTrue(wait_for(lambda: stream.status == STATUS_OFFLINE, timeout=8))
            self.assertIn("Cannot reach 127.0.0.1:1", stream.last_error)
            self.assertTrue(all("hunter2" not in msg for _, msg in statuses))
        finally:
            started = time.time()
            stream.stop()
            self.assertLess(time.time() - started, 4)         # not stuck inside a network connect


class CameraStreamTests(unittest.TestCase):
    def setUp(self):
        self.streams = []

    def tearDown(self):
        for stream in self.streams:
            stream.stop()

    def _stream(self, factory, **kwargs):
        statuses = []
        stream = CameraStream("cam_test", "rtsp://user:pw@host/live", name="Test", fps_limit=50,
                              capture_factory=factory, reconnect_initial_s=0.02, reconnect_max_s=0.05,
                              on_status=lambda cid, status, msg: statuses.append((status, msg)), **kwargs)
        self.streams.append(stream)
        return stream, statuses

    def test_delivers_latest_frame_only(self):
        stream, _ = self._stream(lambda src: FakeCapture())
        stream.start()
        self.assertTrue(wait_for(lambda: stream.read_latest()[1] >= 5))
        frame, seq, ts = stream.read_latest()
        self.assertEqual(frame.shape[:2], (360, 640))
        self.assertGreater(ts, 0)
        self.assertEqual(stream.status, STATUS_ONLINE)
        # Only one frame is ever held: a slow consumer cannot make memory grow.
        self.assertTrue(wait_for(lambda: stream.read_latest()[1] > seq))

    def test_unavailable_camera_reports_offline_and_keeps_retrying(self):
        attempts = []

        def factory(src):
            attempts.append(src)
            return FakeCapture(opened=False)

        stream, statuses = self._stream(factory)
        stream.start()
        self.assertTrue(wait_for(lambda: len(attempts) >= 4))
        self.assertEqual(stream.status, STATUS_OFFLINE)
        self.assertEqual(stream.read_latest()[0], None)
        # One 'offline' transition, not one per retry.
        self.assertEqual([s for s, _ in statuses].count(STATUS_OFFLINE), 1)
        # The password never appears in status messages.
        self.assertTrue(all("pw" not in msg for _, msg in statuses))

    def test_recovers_after_stream_drops(self):
        opens = []

        def factory(src):
            opens.append(1)
            # First connection dies after 5 frames, later ones are healthy.
            return FakeCapture(fail_after=5) if len(opens) == 1 else FakeCapture()

        stream, statuses = self._stream(factory)
        stream.start()
        self.assertTrue(wait_for(lambda: len(opens) >= 2 and stream.status == STATUS_ONLINE))
        seq = stream.read_latest()[1]
        self.assertTrue(wait_for(lambda: stream.read_latest()[1] > seq + 3))
        sequence = [s for s, _ in statuses]
        self.assertIn(STATUS_RECONNECTING, sequence)
        self.assertEqual(sequence[-1], STATUS_ONLINE)
        self.assertGreaterEqual(stream.reconnect_count, 1)

    def test_recovers_when_camera_comes_back(self):
        state = {"up": False}
        stream, statuses = self._stream(lambda src: FakeCapture(opened=state["up"]))
        stream.start()
        self.assertTrue(wait_for(lambda: stream.status == STATUS_OFFLINE))
        state["up"] = True
        self.assertTrue(wait_for(lambda: stream.status == STATUS_ONLINE))
        self.assertIsNotNone(stream.read_latest()[0])

    def test_stop_is_clean(self):
        capture = FakeCapture()
        stream, _ = self._stream(lambda src: capture)
        stream.start()
        self.assertTrue(wait_for(lambda: stream.status == STATUS_ONLINE))
        before = threading.active_count()
        stream.stop()
        self.assertFalse(stream.is_running())
        self.assertTrue(capture.released)
        self.assertEqual(stream.status, STATUS_STOPPED)
        self.assertLess(threading.active_count(), before)

    def test_large_frames_are_downscaled(self):
        import numpy as np
        big = np.zeros((1080, 1920, 3), dtype=np.uint8)
        stream, _ = self._stream(lambda src: FakeCapture(frame_fn=lambda i: big), max_width=640)
        stream.start()
        self.assertTrue(wait_for(lambda: stream.read_latest()[0] is not None))
        self.assertEqual(stream.read_latest()[0].shape[:2], (360, 640))

    def test_one_failing_camera_does_not_affect_another(self):
        bad, _ = self._stream(lambda src: FakeCapture(opened=False))
        good, _ = self._stream(lambda src: FakeCapture())
        bad.start()
        good.start()
        self.assertTrue(wait_for(lambda: good.read_latest()[1] >= 5))
        self.assertEqual(good.status, STATUS_ONLINE)
        self.assertEqual(bad.status, STATUS_OFFLINE)


if __name__ == "__main__":
    unittest.main()
