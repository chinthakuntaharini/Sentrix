"""
Thread bridge between the multi-camera engine and the Qt UI.

The engine invokes its callbacks from worker threads. Emitting a Qt signal is
thread-safe and the connected slots run on the GUI thread (queued delivery), so
no widget is ever touched from a worker thread.
"""

from PyQt6.QtCore import QObject, pyqtSignal


class EngineBridge(QObject):
    event_raised = pyqtSignal(dict)                      # event feed entry
    observation_ready = pyqtSignal(dict)                 # record for the detections table
    observation_progress = pyqtSignal(dict)              # scanning / extracting / verifying (same row)
    camera_status_changed = pyqtSignal(str, str, str)    # camera_id, status, message
    watchlist_hit = pyqtSignal(dict)
    cameras_changed = pyqtSignal()                       # edited outside the app (web dashboard)

    def __init__(self, engine, parent=None):
        super().__init__(parent)
        self.engine = engine
        engine.on_event = self.event_raised.emit
        engine.on_observation = self.observation_ready.emit
        engine.on_progress = self.observation_progress.emit
        engine.on_camera_status = self.camera_status_changed.emit
        engine.on_watchlist_hit = self.watchlist_hit.emit
        engine.on_cameras_changed = self.cameras_changed.emit

    def detach(self):
        """Stop forwarding (call before the engine or the window goes away)."""
        engine = self.engine
        if engine is not None:
            engine.on_event = engine.on_observation = engine.on_progress = None
            engine.on_camera_status = engine.on_watchlist_hit = None
            engine.on_cameras_changed = None
