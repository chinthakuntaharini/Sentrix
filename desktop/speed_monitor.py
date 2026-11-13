"""
Speed monitoring for the desktop app.

Keeps the site-map analysis (sightings, journeys, speed alarms; see
multicam/site_map.py) up to date while the cameras run:

* every finished vehicle observation with a reliable plate schedules a refresh
  (a few in a row are handled together);
* a slow timer also refreshes, so changes made in the web dashboard (map, speed
  limit, acknowledged alarms) are picked up;
* alarms that were not there before are announced once through `alarms_raised`.
  Alarms that already existed when the app started are counted, not announced.

Sample vehicles (demo mode) can be shown on the map to try it out; they never
raise an alarm and cannot be acknowledged.
"""

import logging
from typing import Any, Dict, List, Optional

from PyQt6.QtCore import QObject, QTimer, pyqtSignal

from multicam.site_map import (SiteMapStore, analyse, demo_sightings, match_sightings,
                               records_from_observations)

logger = logging.getLogger(__name__)

HISTORY_LIMIT = 20000          # newest reliable observations considered (journeys and replay)


class SpeedMonitor(QObject):
    analysis_changed = pyqtSignal()          # journeys / alarms / sightings recomputed
    alarms_raised = pyqtSignal(list)         # alarms found since the last refresh (real data only)

    def __init__(self, store: SiteMapStore, history_store, registry, parent=None):
        super().__init__(parent)
        self.store = store
        self.history_store = history_store
        self.registry = registry
        self.demo = False
        self.analysis: Dict[str, Any] = {"limit": 0.0, "routes": {}, "sightings": [], "journeys": {}, "alarms": []}
        self.map: Dict[str, Any] = store.load()
        self._known: set = set()
        self._primed = False
        self._debounce = QTimer(self)
        self._debounce.setSingleShot(True)
        self._debounce.setInterval(400)
        self._debounce.timeout.connect(self.refresh)
        self._poll = QTimer(self)
        self._poll.setInterval(30000)
        self._poll.timeout.connect(self.refresh)
        self._poll.start()

    # ------------------------------------------------------------------

    def schedule(self) -> None:
        """Refresh shortly (several calls in a row lead to one refresh)."""
        self._debounce.start()

    def on_observation(self, record: Dict[str, Any]) -> None:
        """A vehicle observation from the engine: only one with a confirmed plate can move a vehicle."""
        if record.get("plate_number") and record.get("result_status", "final") == "final":
            self.schedule()

    def set_demo(self, on: bool) -> None:
        self.demo = bool(on)
        self.refresh()

    def camera_names(self) -> Dict[str, str]:
        try:
            return {cam.camera_id: cam.name for cam in self.registry.list()}
        except Exception:
            return {}

    def refresh(self) -> None:
        try:
            data = self.store.load()
            if self.demo:
                sightings = demo_sightings(data["points"], data["paths"])
            else:
                rows = self.history_store.recent_observations(HISTORY_LIMIT, reliable_plates_only=True) \
                    if self.history_store is not None else []
                sightings = match_sightings(records_from_observations(rows), data["points"], self.camera_names())
            result = analyse(data, sightings)
        except Exception as e:
            logger.error(f"Speed analysis failed: {e}", exc_info=True)
            return
        self.map = data
        self.analysis = result
        fresh: List[Dict[str, Any]] = []
        if not self.demo:
            fresh = [a for a in result["alarms"] if not a["acknowledged"] and a["alarm_id"] not in self._known]
            self._known.update(a["alarm_id"] for a in result["alarms"])
        self.analysis_changed.emit()
        if self._primed and fresh:
            self.alarms_raised.emit(fresh)
        if not self.demo:
            self._primed = True

    # ------------------------------------------------------------------

    def open_alarms(self) -> List[Dict[str, Any]]:
        return [a for a in self.analysis["alarms"] if not a["acknowledged"]]

    def acknowledge(self, alarm_ids: List[str]) -> int:
        if self.demo:
            return 0
        count = self.store.acknowledge(alarm_ids)
        self.refresh()
        return count

    def journey(self, plate_norm: str) -> Optional[Dict[str, Any]]:
        return self.analysis["journeys"].get(plate_norm)
