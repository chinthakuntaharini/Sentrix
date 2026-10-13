"""
Within-camera vehicle tracker (ByteTrack-style association).

Each camera owns one tracker. Track IDs are local to that camera and are *not*
vehicle identities; cross-camera identity lives in `multicam.identity`.

Association follows ByteTrack's two stages: confident detections are matched to
existing tracks first, then the remaining tracks get a second chance against
low-confidence detections (which often are occluded or blurred real vehicles).
Only confident detections may start a new track. Because Sentrix runs AI on each
camera at a variable rate, motion prediction and track expiry are time-based
rather than frame-count-based, and matching falls back from IoU to a gated
centre distance when a vehicle moved too far between two processed frames.
"""

from collections import deque
from dataclasses import dataclass, field
from typing import Deque, Dict, List, Optional, Sequence, Tuple

import numpy as np

BBox = Tuple[float, float, float, float]

TENTATIVE = "tentative"
CONFIRMED = "confirmed"
LOST = "lost"

EVENT_APPEARED = "appeared"       # track confirmed for the first time
EVENT_LOST = "lost"               # confirmed track not matched in this update
EVENT_REAPPEARED = "reappeared"   # lost track matched again
EVENT_ENDED = "ended"             # track expired and was removed

_FOUR_WHEEL = {"car", "truck", "bus"}


def classes_compatible(a: str, b: str) -> bool:
    """Detector class labels flicker between car/truck/bus for the same vehicle."""
    if a == b or not a or not b:
        return True
    return a in _FOUR_WHEEL and b in _FOUR_WHEEL


def iou(a: BBox, b: BBox) -> float:
    x1, y1 = max(a[0], b[0]), max(a[1], b[1])
    x2, y2 = min(a[2], b[2]), min(a[3], b[3])
    inter = max(0.0, x2 - x1) * max(0.0, y2 - y1)
    if inter <= 0:
        return 0.0
    area_a = max(1e-6, (a[2] - a[0]) * (a[3] - a[1]))
    area_b = max(1e-6, (b[2] - b[0]) * (b[3] - b[1]))
    return inter / (area_a + area_b - inter)


@dataclass
class Detection:
    bbox: BBox
    confidence: float
    cls: str = "vehicle"

    @classmethod
    def from_tuple(cls, det: Sequence) -> "Detection":
        """From the (x1, y1, x2, y2, conf, type) tuples VehicleDetector returns."""
        x1, y1, x2, y2, conf, vtype = det
        return cls((float(x1), float(y1), float(x2), float(y2)), float(conf), str(vtype))


@dataclass
class Track:
    track_id: int
    bbox: BBox
    cls: str
    confidence: float
    first_seen: float
    last_seen: float
    state: str = TENTATIVE
    hits: int = 1
    velocity: Tuple[float, float] = (0.0, 0.0)             # px/s of the box centre
    centers: Deque[Tuple[float, float, float]] = field(default_factory=lambda: deque(maxlen=30))
    cls_votes: Dict[str, float] = field(default_factory=dict)
    conf_sum: float = 0.0
    updated: bool = True                                    # matched in the latest update

    @property
    def center(self) -> Tuple[float, float]:
        return (self.bbox[0] + self.bbox[2]) / 2.0, (self.bbox[1] + self.bbox[3]) / 2.0

    @property
    def anchor(self) -> Tuple[float, float]:
        """Ground contact point (bottom centre) used for zone crossing."""
        return (self.bbox[0] + self.bbox[2]) / 2.0, self.bbox[3]

    @property
    def mean_confidence(self) -> float:
        return self.conf_sum / max(1, self.hits)

    @property
    def is_confirmed(self) -> bool:
        return self.state == CONFIRMED

    def predicted_bbox(self, timestamp: float, max_horizon: float = 2.0) -> BBox:
        dt = max(0.0, min(max_horizon, timestamp - self.last_seen))
        dx, dy = self.velocity[0] * dt, self.velocity[1] * dt
        return self.bbox[0] + dx, self.bbox[1] + dy, self.bbox[2] + dx, self.bbox[3] + dy


class ByteTracker:
    """Per-camera multi-object tracker."""

    def __init__(self, high_thresh: float = 0.5, low_thresh: float = 0.1,
                 match_thresh: float = 0.25, min_hits: int = 2,
                 max_lost_seconds: float = 3.0, tentative_timeout: float = 1.0):
        self.high_thresh = high_thresh
        self.low_thresh = low_thresh
        self.match_thresh = match_thresh
        self.min_hits = max(1, min_hits)
        self.max_lost_seconds = max_lost_seconds
        self.tentative_timeout = tentative_timeout
        self.tracks: Dict[int, Track] = {}
        self._next_id = 1

    # ------------------------------------------------------------------

    def update(self, detections: List[Detection], timestamp: float
               ) -> Tuple[List[Track], List[Tuple[str, Track]]]:
        """Advance the tracker. Returns (tracks matched this update, lifecycle events)."""
        events: List[Tuple[str, Track]] = []
        for track in self.tracks.values():
            track.updated = False

        high = [d for d in detections if d.confidence >= self.high_thresh]
        low = [d for d in detections if self.low_thresh <= d.confidence < self.high_thresh]

        pool = list(self.tracks.values())
        matches, unmatched_tracks, unmatched_high = self._associate(pool, high, timestamp)
        for track, det in matches:
            self._apply(track, det, timestamp, events)

        # Second stage: leftover tracks vs low-confidence detections (no new tracks from these).
        matches2, unmatched_tracks, _ = self._associate(unmatched_tracks, low, timestamp)
        for track, det in matches2:
            self._apply(track, det, timestamp, events)

        for track in unmatched_tracks:
            if track.state == CONFIRMED:
                track.state = LOST
                events.append((EVENT_LOST, track))

        for det in unmatched_high:
            self._start(det, timestamp, events)

        self._expire(timestamp, events)
        return [t for t in self.tracks.values() if t.updated], events

    def flush(self) -> List[Tuple[str, Track]]:
        """End every track (camera stopped). Returns the resulting 'ended' events."""
        events = [(EVENT_ENDED, t) for t in self.tracks.values() if t.state in (CONFIRMED, LOST)]
        self.tracks.clear()
        return events

    # ------------------------------------------------------------------

    def _start(self, det: Detection, timestamp: float, events) -> Track:
        track = Track(track_id=self._next_id, bbox=det.bbox, cls=det.cls, confidence=det.confidence,
                      first_seen=timestamp, last_seen=timestamp, conf_sum=det.confidence)
        track.cls_votes[det.cls] = det.confidence
        track.centers.append((timestamp, *track.center))
        self._next_id += 1
        self.tracks[track.track_id] = track
        if self.min_hits <= 1:
            track.state = CONFIRMED
            events.append((EVENT_APPEARED, track))
        return track

    def _apply(self, track: Track, det: Detection, timestamp: float, events) -> None:
        dt = timestamp - track.last_seen
        old_cx, old_cy = track.center
        track.bbox = det.bbox
        new_cx, new_cy = track.center
        if dt > 1e-3:
            vx, vy = (new_cx - old_cx) / dt, (new_cy - old_cy) / dt
            # Exponential smoothing keeps one jittery box from throwing the prediction off.
            track.velocity = (0.6 * vx + 0.4 * track.velocity[0], 0.6 * vy + 0.4 * track.velocity[1])
        track.last_seen = timestamp
        track.confidence = det.confidence
        track.conf_sum += det.confidence
        track.hits += 1
        track.updated = True
        track.centers.append((timestamp, new_cx, new_cy))
        track.cls_votes[det.cls] = track.cls_votes.get(det.cls, 0.0) + det.confidence
        track.cls = max(track.cls_votes.items(), key=lambda kv: kv[1])[0]

        if track.state == LOST:
            track.state = CONFIRMED
            events.append((EVENT_REAPPEARED, track))
        elif track.state == TENTATIVE and track.hits >= self.min_hits:
            track.state = CONFIRMED
            events.append((EVENT_APPEARED, track))

    def _expire(self, timestamp: float, events) -> None:
        for track_id in list(self.tracks):
            track = self.tracks[track_id]
            if track.updated:
                continue
            idle = timestamp - track.last_seen
            if track.state == TENTATIVE and idle > self.tentative_timeout:
                del self.tracks[track_id]
            elif track.state == LOST and idle > self.max_lost_seconds:
                del self.tracks[track_id]
                events.append((EVENT_ENDED, track))

    # ------------------------------------------------------------------

    def _score(self, track: Track, det: Detection, timestamp: float) -> float:
        """Match quality in [0, 1]; 0 means 'cannot be the same object'."""
        if not classes_compatible(track.cls, det.cls):
            return 0.0
        predicted = track.predicted_bbox(timestamp)
        overlap = max(iou(predicted, det.bbox), iou(track.bbox, det.bbox))
        if overlap >= self.match_thresh:
            return overlap

        # Distance fallback for low AI frame rates: allow a jump of up to ~1.5 box
        # sizes (growing with elapsed time), provided the box size is similar.
        tw, th = track.bbox[2] - track.bbox[0], track.bbox[3] - track.bbox[1]
        dw, dh = det.bbox[2] - det.bbox[0], det.bbox[3] - det.bbox[1]
        size_ratio = (dw * dh) / max(1e-6, tw * th)
        if not 0.4 <= size_ratio <= 2.5:
            return 0.0
        pcx, pcy = (predicted[0] + predicted[2]) / 2.0, (predicted[1] + predicted[3]) / 2.0
        dcx, dcy = (det.bbox[0] + det.bbox[2]) / 2.0, (det.bbox[1] + det.bbox[3]) / 2.0
        dist = float(np.hypot(pcx - dcx, pcy - dcy))
        dt = max(0.0, timestamp - track.last_seen)
        gate = max(tw, th, dw, dh) * min(1.5, 0.6 + 0.6 * dt)
        if dist >= gate:
            return 0.0
        # Always ranks below a genuine IoU match.
        return self.match_thresh * (1.0 - dist / gate) * 0.99

    def _associate(self, tracks: List[Track], detections: List[Detection], timestamp: float):
        if not tracks or not detections:
            return [], list(tracks), list(detections)

        scores = np.zeros((len(tracks), len(detections)), dtype=np.float32)
        for i, track in enumerate(tracks):
            for j, det in enumerate(detections):
                scores[i, j] = self._score(track, det, timestamp)

        pairs = self._assign(scores)
        matched_t, matched_d, matches = set(), set(), []
        for i, j in pairs:
            if scores[i, j] > 0.0:
                matches.append((tracks[i], detections[j]))
                matched_t.add(i)
                matched_d.add(j)
        return (matches,
                [t for i, t in enumerate(tracks) if i not in matched_t],
                [d for j, d in enumerate(detections) if j not in matched_d])

    @staticmethod
    def _assign(scores: np.ndarray) -> List[Tuple[int, int]]:
        try:
            from scipy.optimize import linear_sum_assignment
            rows, cols = linear_sum_assignment(-scores)
            return list(zip(rows.tolist(), cols.tolist()))
        except Exception:
            # Greedy fallback when SciPy is unavailable.
            pairs, used_r, used_c = [], set(), set()
            order = np.dstack(np.unravel_index(np.argsort(-scores, axis=None), scores.shape))[0]
            for r, c in order:
                if r in used_r or c in used_c or scores[r, c] <= 0:
                    continue
                pairs.append((int(r), int(c)))
                used_r.add(r)
                used_c.add(c)
            return pairs
