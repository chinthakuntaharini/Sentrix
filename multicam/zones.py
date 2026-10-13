"""
Entry / exit / zone-crossing detection and event de-duplication.

A movement event needs evidence, in decreasing order of strength:

1. A configured *line*: the vehicle's ground point (bottom-centre of its box)
   crossed it between two tracked positions. With a direction set on the line,
   only crossings in that direction count (a "gate" camera maps forward to
   entry and reverse to exit).
2. A configured *polygon*: the ground point moved from outside to inside.
3. No zone on an entry/exit camera: the camera role is the only evidence, so a
   stable track produces a low-confidence event marked as role-based.

Observation/junction/parking cameras without a zone never produce movement
events: seeing a vehicle is not the same as it entering or leaving.

Direction convention for a line A -> B: "forward" means the vehicle moves from
the left-hand side of the arrow to its right-hand side.
"""

from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional, Tuple

Point = Tuple[float, float]

EVENT_ENTRY = "entry"
EVENT_EXIT = "exit"
EVENT_ZONE = "zone_crossing"


def _side(a: Point, b: Point, p: Point) -> float:
    """> 0 when p is on the right of the arrow a->b (image coordinates, y down)."""
    return (b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0])


def _on_right(a: Point, b: Point, p: Point) -> bool:
    # A point exactly on the line counts as "right", so a crossing is detected
    # exactly once even when a tracked position lands on the line itself.
    return _side(a, b, p) >= 0


def segments_intersect(p1: Point, p2: Point, a: Point, b: Point) -> bool:
    if _on_right(a, b, p1) == _on_right(a, b, p2):
        return False
    return _side(p1, p2, a) * _side(p1, p2, b) <= 0


def crossing_direction(prev: Point, cur: Point, a: Point, b: Point) -> Optional[str]:
    """'forward', 'reverse' or None when the move prev->cur does not cross segment a-b."""
    if not segments_intersect(prev, cur, a, b):
        return None
    return "forward" if _side(a, b, prev) < 0 else "reverse"


def point_in_polygon(p: Point, polygon: List[Point]) -> bool:
    inside = False
    n = len(polygon)
    for i in range(n):
        x1, y1 = polygon[i]
        x2, y2 = polygon[(i + 1) % n]
        if (y1 > p[1]) != (y2 > p[1]):
            x_at = x1 + (p[1] - y1) * (x2 - x1) / (y2 - y1)
            if p[0] < x_at:
                inside = not inside
    return inside


@dataclass
class MovementCandidate:
    event_type: str
    confidence: float
    basis: str                 # 'line', 'polygon' or 'camera_role'
    direction: Optional[str] = None


class ZoneMonitor:
    """Per-camera movement detection. Feed it each track's normalised ground point."""

    ROLE_ONLY_MIN_UPDATES = 3

    def __init__(self, role: str, zone: Optional[Dict[str, Any]]):
        self.role = role
        self.zone = zone
        self._prev: Dict[int, Point] = {}
        self._inside: Dict[int, bool] = {}
        self._updates: Dict[int, int] = {}
        self._fired: Dict[int, set] = {}

    def forget(self, track_id: int) -> None:
        for store in (self._prev, self._inside, self._updates, self._fired):
            store.pop(track_id, None)

    def _event_for(self, direction: Optional[str]) -> Optional[str]:
        """Map a crossing to an event type for this camera's role."""
        configured = (self.zone or {}).get("direction", "any")
        if self.role == "gate":
            if direction is None:
                return None
            # Setting the line direction to "reverse" flips which way counts as entry.
            entry_direction = "reverse" if configured == "reverse" else "forward"
            return EVENT_ENTRY if direction == entry_direction else EVENT_EXIT
        if configured != "any" and direction is not None and direction != configured:
            return None                                   # crossed against the configured direction
        if self.role == "entry":
            return EVENT_ENTRY
        if self.role == "exit":
            return EVENT_EXIT
        return EVENT_ZONE

    def update(self, track_id: int, anchor: Point, tracking_confidence: float = 1.0
               ) -> Optional[MovementCandidate]:
        """Advance one track. Returns a movement candidate at most once per event type."""
        count = self._updates.get(track_id, 0) + 1
        self._updates[track_id] = count
        prev = self._prev.get(track_id)
        self._prev[track_id] = anchor
        fired = self._fired.setdefault(track_id, set())
        quality = 0.7 + 0.3 * max(0.0, min(1.0, tracking_confidence))

        candidate: Optional[MovementCandidate] = None
        zone = self.zone
        if zone and zone["type"] == "line":
            if prev is not None:
                a, b = tuple(zone["points"][0]), tuple(zone["points"][1])
                direction = crossing_direction(prev, anchor, a, b)
                if direction:
                    event_type = self._event_for(direction)
                    if event_type:
                        directional = zone.get("direction", "any") != "any" or self.role == "gate"
                        candidate = MovementCandidate(event_type, round((0.9 if directional else 0.8) * quality, 3),
                                                      "line", direction)
        elif zone and zone["type"] == "polygon":
            inside = point_in_polygon(anchor, [tuple(p) for p in zone["points"]])
            was_inside = self._inside.get(track_id)
            self._inside[track_id] = inside
            if inside and was_inside is False and self.role != "gate":
                event_type = self._event_for(None)
                if event_type:
                    candidate = MovementCandidate(event_type, round(0.75 * quality, 3), "polygon")
        elif self.role in ("entry", "exit") and count >= self.ROLE_ONLY_MIN_UPDATES:
            candidate = MovementCandidate(EVENT_ENTRY if self.role == "entry" else EVENT_EXIT,
                                          round(0.5 * quality, 3), "camera_role")

        if candidate is None or candidate.event_type in fired:
            return None
        fired.add(candidate.event_type)
        return candidate


class EventDeduplicator:
    """Suppresses repeats of the same event for the same subject within a cooldown.

    Backed by the history store so the cooldown also holds across restarts.
    """

    def __init__(self, cooldown_seconds: float = 120.0,
                 last_event_lookup: Optional[Callable[[str], Optional[float]]] = None):
        self.cooldown_seconds = cooldown_seconds
        self._lookup = last_event_lookup
        self._last: Dict[str, float] = {}

    @staticmethod
    def key(event_type: str, camera_id: str, subject: str) -> str:
        return f"{event_type}|{camera_id}|{subject}"

    def mark(self, key: str, when: float) -> None:
        """Record that an event with this key already happened at `when`."""
        self._last[key] = max(when, self._last.get(key, 0.0))

    def should_emit(self, key: str, now: float) -> bool:
        last = self._last.get(key)
        if last is None and self._lookup is not None:
            try:
                last = self._lookup(key)
            except Exception:
                last = None
        if last is not None and now - last < self.cooldown_seconds:
            return False
        self._last[key] = now
        if len(self._last) > 5000:
            cutoff = now - self.cooldown_seconds
            self._last = {k: t for k, t in self._last.items() if t >= cutoff}
        return True
