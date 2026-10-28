"""
Sync Checker

QTimer-driven component that periodically checks internet connectivity and
triggers cloud sync automatically when the connection is restored.
"""

import logging
from PyQt6.QtCore import QObject, QTimer, pyqtSignal

logger = logging.getLogger(__name__)


class SyncChecker(QObject):
    """
    Monitors connectivity at a configurable interval.

    Emits `status_changed(bool)` whenever online/offline state changes.
    Automatically calls `db.sync_to_cloud()` in a worker thread when the
    connection is restored (offline -> online transition).
    """

    status_changed = pyqtSignal(bool)   # True = online, False = offline

    def __init__(self, db_manager, interval_seconds: int = 60, parent=None):
        super().__init__(parent)
        self.db_manager       = db_manager
        self.interval_seconds = max(10, interval_seconds)
        self._last_status: bool | None = None   # None = not yet checked

        self._timer = QTimer(self)
        self._timer.timeout.connect(self._check_connectivity)

    # ------------------------------------------------------------------
    # Control
    # ------------------------------------------------------------------

    def start(self):
        """Start the periodic connectivity check."""
        self._timer.start(self.interval_seconds * 1_000)
        # Run one check immediately so the UI shows the correct status at launch
        self._check_connectivity()
        logger.info(f"SyncChecker started (interval={self.interval_seconds}s)")

    def stop(self):
        """Stop the periodic connectivity check."""
        self._timer.stop()
        logger.info("SyncChecker stopped")

    def set_interval(self, seconds: int):
        """Update check interval (restarts the timer if running)."""
        self.interval_seconds = max(10, seconds)
        if self._timer.isActive():
            self._timer.setInterval(self.interval_seconds * 1_000)

    # ------------------------------------------------------------------
    # Internal
    # ------------------------------------------------------------------

    def _check_connectivity(self):
        """Called by QTimer on every tick."""
        try:
            online = self.db_manager.is_online() if self.db_manager else False
        except Exception as e:
            logger.warning(f"Connectivity check error: {e}")
            online = False

        if online != self._last_status:
            logger.info(f"Connectivity changed: {'online' if online else 'offline'}")
            self._last_status = online
            self.status_changed.emit(online)

            # Offline -> Online: trigger background sync
            if online:
                self._trigger_sync()
        elif online and self.db_manager and getattr(self.db_manager, "_buffer", None):
            self._trigger_sync()

    def _trigger_sync(self):
        """Run sync_to_cloud() in a worker QThread to avoid blocking the GUI."""
        try:
            from PyQt6.QtCore import QThreadPool, QRunnable, pyqtSlot

            db = self.db_manager

            class _SyncWorker(QRunnable):
                @pyqtSlot()
                def run(self):
                    try:
                        synced, failed = db.sync_to_cloud()
                        logger.info(
                            f"Auto-sync complete: {synced} synced, {failed} failed")
                    except Exception as e:
                        logger.error(f"Auto-sync error: {e}")

            QThreadPool.globalInstance().start(_SyncWorker())

        except Exception as e:
            logger.error(f"Error launching sync worker: {e}")
