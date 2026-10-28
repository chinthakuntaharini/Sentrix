"""
Cross-camera vehicle identity resolution.

A *vehicle identity* is persistent and spans cameras; it is distinct from a
camera-local track ID. Each new observation is resolved to one of three states:

- confirmed:  a reliable plate reading equals the plate of a known identity (and
              the vehicle class does not contradict it). The observation joins
              that identity.
- probable:   evidence points at a known identity (near-identical plate, or
              matching appearance + class + colour + plausible timing) but is not
              proof. The observation gets its OWN identity plus a reviewable
              "probable" link to the candidate. Nothing is merged automatically.
- unresolved: not enough evidence. The observation gets its own identity.

Appearance similarity is never treated as proof: two same-coloured cars of the
same body style look alike to any descriptor. Only a reliable plate, or a human
reviewer accepting a probable link, joins identities together.
"""

import logging
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

import numpy as np

from multicam.plate_text import plate_distance, plate_similarity
from multicam.reid import AppearanceEmbedder
from multicam.store import HistoryStore, STATE_CONFIRMED, STATE_PROBABLE, STATE_UNRESOLVED
from multicam.timeutil import utc_iso, to_epoch
from multicam.tracker import classes_compatible

logger = logging.getLogger(__name__)

# Colours the LAB nearest-neighbour classifier confuses under different lighting.
_SIMILAR_COLOURS = [
    {"white", "silver", "gray", "beige"},
    {"black", "gray"},
    {"red", "maroon", "orange"},
    {"brown", "maroon", "beige", "orange"},
    {"yellow", "orange", "beige"},
    {"blue", "purple"},
]


def colours_compatible(a: Optional[str], b: Optional[str]) -> bool:
    a, b = (a or "").lower(), (b or "").lower()
    if not a or not b or "unknown" in (a, b) or a == b:
        return True
    return any(a in group and b in group for group in _SIMILAR_COLOURS)


@dataclass
class ObservationFeatures:
    camera_id: str
    timestamp: float                           # epoch seconds
    vehicle_type: str = ""
    color: str = ""
    make: str = ""
    model: str = ""
    plate_norm: str = ""
    plate_display: str = ""
    plate_confidence: float = 0.0
    plate_reliable: bool = False
    embedding: Optional[np.ndarray] = None


@dataclass
class AssociationDecision:
    vehicle_id: str
    state: str
    confidence: float
    is_new_identity: bool
    evidence: Dict[str, Any] = field(default_factory=dict)
    # A reviewable link to another identity (state is then 'probable').
    candidate_vehicle_id: Optional[str] = None
    # Cameras this identity had been seen on before this observation.
    previous_cameras: List[str] = field(default_factory=list)
    merged_from: Optional[str] = None


@dataclass
class _GalleryEntry:
    vehicle_id: str
    plate_norm: str
    plate_confidence: float
    vehicle_type: str
    color: str
    embedding: Optional[np.ndarray]
    embedding_count: int
    last_seen: float
    last_camera_id: str
    cameras: Set[str] = field(default_factory=set)


class IdentityResolver:
    def __init__(self, store: HistoryStore, *,
                 window_seconds: float = 2 * 3600,
                 probable_threshold: float = 0.78,
                 min_appearance: float = 0.80,
                 ambiguity_margin: float = 0.03,
                 min_transit_seconds: float = 1.0,
                 same_camera_gap_seconds: float = 10.0,
                 travel_times: Optional[Dict[Tuple[str, str], Tuple[float, float]]] = None):
        self.store = store
        self.window_seconds = window_seconds
        self.probable_threshold = probable_threshold
        self.min_appearance = min_appearance
        self.ambiguity_margin = ambiguity_margin
        self.min_transit_seconds = min_transit_seconds
        self.same_camera_gap_seconds = same_camera_gap_seconds
        self.travel_times = travel_times or {}
        self._gallery: Dict[str, _GalleryEntry] = {}
        self._lock = threading.RLock()
        self._stale = True

    # ------------------------------------------------------------------
    # gallery
    # ------------------------------------------------------------------

    def invalidate(self) -> None:
        """Reload the gallery from the store on next use (after a manual merge/review)."""
        self._stale = True

    def _load(self, now: float) -> None:
        self._gallery.clear()
        for row in self.store.recent_vehicles(utc_iso(now - self.window_seconds)):
            cameras = {c for c in (row.get("first_camera_id"), row.get("last_camera_id")) if c}
            self._gallery[row["vehicle_id"]] = _GalleryEntry(
                vehicle_id=row["vehicle_id"], plate_norm=row.get("plate_norm") or "",
                plate_confidence=row.get("plate_confidence") or 0.0,
                vehicle_type=row.get("vehicle_type") or "", color=row.get("color") or "",
                embedding=row.get("embedding"), embedding_count=row.get("embedding_count") or 0,
                last_seen=to_epoch(row.get("last_seen")), last_camera_id=row.get("last_camera_id") or "",
                cameras=cameras)
        self._stale = False

    def _prepare(self, now: float) -> None:
        if self._stale:
            self._load(now)
        cutoff = now - self.window_seconds
        for vid in [v for v, g in self._gallery.items() if g.last_seen < cutoff]:
            del self._gallery[vid]

    def _remember(self, vehicle_id: str, f: ObservationFeatures, plate_norm: str, plate_conf: float) -> None:
        g = self._gallery.get(vehicle_id)
        if g is None:
            self._gallery[vehicle_id] = _GalleryEntry(
                vehicle_id=vehicle_id, plate_norm=plate_norm, plate_confidence=plate_conf,
                vehicle_type=f.vehicle_type, color=f.color, embedding=f.embedding,
                embedding_count=1 if f.embedding is not None else 0, last_seen=f.timestamp,
                last_camera_id=f.camera_id, cameras={f.camera_id})
            return
        g.embedding = AppearanceEmbedder.merge(g.embedding, g.embedding_count, f.embedding)
        if f.embedding is not None:
            g.embedding_count += 1
        g.last_seen = max(g.last_seen, f.timestamp)
        g.last_camera_id = f.camera_id
        g.cameras.add(f.camera_id)
        if plate_norm:
            g.plate_norm, g.plate_confidence = plate_norm, max(g.plate_confidence, plate_conf)
        g.vehicle_type = g.vehicle_type or f.vehicle_type
        g.color = g.color or f.color

    # ------------------------------------------------------------------
    # public API
    # ------------------------------------------------------------------

    def resolve(self, f: ObservationFeatures) -> AssociationDecision:
        """Resolve a new observation to an identity (creating one when needed)."""
        with self._lock:
            self._prepare(f.timestamp)
            if f.plate_reliable and f.plate_norm:
                return self._resolve_with_plate(f)
            return self._resolve_by_appearance(f)

    def provisional(self, f: ObservationFeatures) -> AssociationDecision:
        """An identity of its own for a vehicle still in view; `finalize` decides it later.

        Deciding once, when the plate result is final, means a tentative misread
        can never merge this vehicle into the wrong history.
        """
        with self._lock:
            self._prepare(f.timestamp)
            vehicle_id = self._new_identity(f, STATE_UNRESOLVED, with_plate=False)
            return AssociationDecision(vehicle_id=vehicle_id, state=STATE_UNRESOLVED, confidence=0.0,
                                       is_new_identity=True, evidence={"note": "awaiting plate result"})

    def finalize(self, vehicle_id: str, f: ObservationFeatures) -> AssociationDecision:
        """Decide the identity of a finished observation that had a provisional identity."""
        with self._lock:
            self._prepare(f.timestamp)
            if f.plate_reliable and f.plate_norm:
                decision = self.upgrade_with_plate(vehicle_id, f)
                if decision.state == STATE_CONFIRMED and decision.evidence.get("plate_match") == "identity_anchor":
                    # A new plate. One OCR confusion away from a known one is worth a review.
                    near = self._near_plate_candidate(f)
                    if near:
                        candidate, distance, similarity = near
                        return AssociationDecision(
                            vehicle_id=decision.vehicle_id, state=STATE_PROBABLE,
                            confidence=round(min(0.85, 0.55 + 0.3 * similarity - 0.1 * distance), 4),
                            is_new_identity=True, candidate_vehicle_id=candidate.vehicle_id,
                            evidence={"plate_match": "near", "plate": f.plate_norm,
                                      "candidate_plate": candidate.plate_norm, "plate_distance": distance,
                                      "appearance_similarity": round(similarity, 3)})
                return decision
            vehicle_id = self.store.resolve_vehicle_id(vehicle_id)
            fields: Dict[str, Any] = {}
            for attr, value in (("vehicle_type", f.vehicle_type), ("color", f.color),
                                ("make", f.make), ("model", f.model)):
                if value:
                    fields[attr] = value
            if f.embedding is not None:
                fields.update(embedding=f.embedding, embedding_count=1)
            if fields:
                self.store.update_vehicle(vehicle_id, **fields)
            g = self._gallery.get(vehicle_id)
            if g is not None:
                g.embedding = f.embedding if f.embedding is not None else g.embedding
                g.color, g.vehicle_type = f.color or g.color, f.vehicle_type or g.vehicle_type
            return self._resolve_by_appearance(f, vehicle_id)

    def upgrade_with_plate(self, vehicle_id: str, f: ObservationFeatures) -> AssociationDecision:
        """A track that already has an identity has now produced a reliable plate."""
        with self._lock:
            self._prepare(f.timestamp)
            vehicle_id = self.store.resolve_vehicle_id(vehicle_id)
            existing = self.store.find_vehicle_by_plate(f.plate_norm)

            if existing and existing["vehicle_id"] != vehicle_id:
                if not classes_compatible(existing.get("vehicle_type") or "", f.vehicle_type):
                    self.store.update_vehicle(vehicle_id, plate_norm=f.plate_norm, plate_display=f.plate_display,
                                              plate_confidence=f.plate_confidence)
                    self._remember(vehicle_id, f, f.plate_norm, f.plate_confidence)
                    return AssociationDecision(
                        vehicle_id=vehicle_id, state=STATE_PROBABLE, confidence=0.5, is_new_identity=False,
                        candidate_vehicle_id=existing["vehicle_id"],
                        evidence={"plate_match": "exact", "conflict": "vehicle_type",
                                  "note": "Same plate text read on a different vehicle class"})
                # The same physical track read a plate that belongs to a known identity.
                previous = self._previous_cameras(existing["vehicle_id"], f.camera_id)
                target = existing["vehicle_id"]
                self.store.merge_vehicles(vehicle_id, target)
                self._gallery.pop(vehicle_id, None)
                self._absorb(target, existing, f)
                return AssociationDecision(
                    vehicle_id=target, state=STATE_CONFIRMED,
                    confidence=self._plate_confidence(f.plate_confidence, existing.get("plate_confidence") or 0.0),
                    is_new_identity=False, previous_cameras=previous, merged_from=vehicle_id,
                    evidence={"plate_match": "exact", "plate": f.plate_norm,
                              "ocr_confidence": round(f.plate_confidence, 3)})

            self.store.update_vehicle(vehicle_id, plate_norm=f.plate_norm, plate_display=f.plate_display,
                                      plate_confidence=f.plate_confidence, identity_state=STATE_CONFIRMED)
            self._remember(vehicle_id, f, f.plate_norm, f.plate_confidence)
            return AssociationDecision(
                vehicle_id=vehicle_id, state=STATE_CONFIRMED, confidence=round(f.plate_confidence, 4),
                is_new_identity=False,
                evidence={"plate_match": "identity_anchor", "plate": f.plate_norm,
                          "ocr_confidence": round(f.plate_confidence, 3)})

    # ------------------------------------------------------------------
    # plate path
    # ------------------------------------------------------------------

    @staticmethod
    def _plate_confidence(new_conf: float, stored_conf: float) -> float:
        return round(min(0.99, 0.5 * new_conf + 0.5 * max(new_conf, stored_conf)), 4)

    def _previous_cameras(self, vehicle_id: str, current_camera: str) -> List[str]:
        g = self._gallery.get(vehicle_id)
        cameras = set(g.cameras) if g else set()
        if not cameras:
            cameras = {o["camera_id"] for o in self.store.observations_for_vehicle(vehicle_id)}
        return sorted(cameras)

    def _absorb(self, vehicle_id: str, row: Dict[str, Any], f: ObservationFeatures) -> None:
        """Fold a confirmed observation's attributes into an existing identity."""
        merged = AppearanceEmbedder.merge(row.get("embedding"), row.get("embedding_count") or 0, f.embedding)
        fields: Dict[str, Any] = {"plate_confidence": max(row.get("plate_confidence") or 0.0, f.plate_confidence)}
        if f.embedding is not None:
            fields.update(embedding=merged, embedding_count=(row.get("embedding_count") or 0) + 1)
        for attr, value in (("vehicle_type", f.vehicle_type), ("color", f.color),
                            ("make", f.make), ("model", f.model)):
            if value and value != "unknown" and not row.get(attr):
                fields[attr] = value
        self.store.update_vehicle(vehicle_id, **fields)
        self._remember(vehicle_id, f, f.plate_norm, f.plate_confidence)

    def _new_identity(self, f: ObservationFeatures, state: str, with_plate: bool) -> str:
        vehicle_id = self.store.create_vehicle(
            plate_norm=f.plate_norm if with_plate else "",
            plate_display=f.plate_display if with_plate else "",
            plate_confidence=f.plate_confidence if with_plate else 0.0,
            identity_state=state, vehicle_type=f.vehicle_type, color=f.color, make=f.make, model=f.model,
            timestamp=utc_iso(f.timestamp), camera_id=f.camera_id, embedding=f.embedding)
        self._remember(vehicle_id, f, f.plate_norm if with_plate else "", f.plate_confidence if with_plate else 0.0)
        return vehicle_id

    def _resolve_with_plate(self, f: ObservationFeatures) -> AssociationDecision:
        existing = self.store.find_vehicle_by_plate(f.plate_norm)
        if existing:
            if classes_compatible(existing.get("vehicle_type") or "", f.vehicle_type):
                vehicle_id = existing["vehicle_id"]
                previous = self._previous_cameras(vehicle_id, f.camera_id)
                confidence = self._plate_confidence(f.plate_confidence, existing.get("plate_confidence") or 0.0)
                evidence = {"plate_match": "exact", "plate": f.plate_norm,
                            "ocr_confidence": round(f.plate_confidence, 3)}
                if not colours_compatible(existing.get("color"), f.color):
                    # Colour estimates vary with lighting, so this lowers confidence but does not veto.
                    confidence = round(max(0.0, confidence - 0.1), 4)
                    evidence["colour_mismatch"] = [existing.get("color"), f.color]
                similarity = AppearanceEmbedder.similarity(existing.get("embedding"), f.embedding)
                if similarity:
                    evidence["appearance_similarity"] = round(similarity, 3)
                self._absorb(vehicle_id, existing, f)
                return AssociationDecision(vehicle_id=vehicle_id, state=STATE_CONFIRMED, confidence=confidence,
                                           is_new_identity=False, evidence=evidence, previous_cameras=previous)
            # Same text on a motorcycle and a car: one of the readings is wrong. Keep them apart.
            vehicle_id = self._new_identity(f, STATE_UNRESOLVED, with_plate=True)
            return AssociationDecision(
                vehicle_id=vehicle_id, state=STATE_PROBABLE, confidence=0.5, is_new_identity=True,
                candidate_vehicle_id=existing["vehicle_id"],
                evidence={"plate_match": "exact", "conflict": "vehicle_type",
                          "note": "Same plate text read on a different vehicle class"})

        # No exact match. A known plate one OCR confusion away is worth flagging, not merging.
        near = self._near_plate_candidate(f)
        vehicle_id = self._new_identity(f, STATE_CONFIRMED, with_plate=True)
        if near:
            candidate, distance, similarity = near
            return AssociationDecision(
                vehicle_id=vehicle_id, state=STATE_PROBABLE,
                confidence=round(min(0.85, 0.55 + 0.3 * similarity - 0.1 * distance), 4),
                is_new_identity=True, candidate_vehicle_id=candidate.vehicle_id,
                evidence={"plate_match": "near", "plate": f.plate_norm, "candidate_plate": candidate.plate_norm,
                          "plate_distance": distance, "appearance_similarity": round(similarity, 3)})
        return AssociationDecision(
            vehicle_id=vehicle_id, state=STATE_CONFIRMED, confidence=round(f.plate_confidence, 4),
            is_new_identity=True,
            evidence={"plate_match": "identity_anchor", "plate": f.plate_norm,
                      "ocr_confidence": round(f.plate_confidence, 3)})

    def _near_plate_candidate(self, f: ObservationFeatures) -> Optional[Tuple[_GalleryEntry, float, float]]:
        best = None
        for g in self._gallery.values():
            if not g.plate_norm or len(g.plate_norm) != len(f.plate_norm) or len(f.plate_norm) < 6:
                continue
            distance = plate_distance(g.plate_norm, f.plate_norm)
            if distance == 0 or distance > 1.0:
                continue
            if not classes_compatible(g.vehicle_type, f.vehicle_type) or not colours_compatible(g.color, f.color):
                continue
            similarity = AppearanceEmbedder.similarity(g.embedding, f.embedding)
            # A single ordinary character difference needs appearance support; a pure
            # O/0-style confusion (distance 0.5) is already strong on its own.
            if distance > 0.5 and similarity < self.min_appearance - 0.1:
                continue
            if best is None or (distance, -similarity) < (best[1], -best[2]):
                best = (g, distance, similarity)
        return best

    # ------------------------------------------------------------------
    # appearance path
    # ------------------------------------------------------------------

    def _transit_ok(self, g: _GalleryEntry, f: ObservationFeatures) -> Tuple[bool, float]:
        dt = f.timestamp - g.last_seen
        if g.last_camera_id == f.camera_id:
            return dt >= self.same_camera_gap_seconds and dt <= self.window_seconds, dt
        low, high = self.travel_times.get((g.last_camera_id, f.camera_id),
                                          (self.min_transit_seconds, self.window_seconds))
        return low <= dt <= high, dt

    def _appearance_score(self, g: _GalleryEntry, f: ObservationFeatures) -> Optional[Dict[str, Any]]:
        if f.embedding is None or g.embedding is None:
            return None
        ok, dt = self._transit_ok(g, f)
        if not ok:
            return None
        if not classes_compatible(g.vehicle_type, f.vehicle_type):
            return None
        if not colours_compatible(g.color, f.color):
            return None

        plate_hint = 0.0
        if f.plate_norm and g.plate_norm:
            plate_hint = plate_similarity(f.plate_norm, g.plate_norm)
            if plate_hint < 0.5 and f.plate_confidence >= 0.4:
                return None                      # the (weak) reading still clearly disagrees

        similarity = AppearanceEmbedder.similarity(g.embedding, f.embedding)
        if similarity < self.min_appearance:
            return None

        type_exact = 1.0 if g.vehicle_type and g.vehicle_type == f.vehicle_type else 0.0
        colour_exact = 1.0 if g.color and g.color == f.color and g.color != "unknown" else 0.0
        time_score = max(0.0, 1.0 - dt / self.window_seconds)
        score = 0.70 * similarity + 0.12 * type_exact + 0.10 * colour_exact + 0.08 * time_score
        if plate_hint >= 0.8:
            score += 0.15 * plate_hint
        return {"score": score, "similarity": similarity, "dt": dt, "plate_hint": plate_hint,
                "type_exact": bool(type_exact), "colour_exact": bool(colour_exact)}

    def _resolve_by_appearance(self, f: ObservationFeatures, vehicle_id: Optional[str] = None) -> AssociationDecision:
        scored = []
        for g in self._gallery.values():
            if g.vehicle_id == vehicle_id:
                continue
            detail = self._appearance_score(g, f)
            if detail and detail["score"] >= self.probable_threshold:
                scored.append((detail["score"], g, detail))
        scored.sort(key=lambda item: item[0], reverse=True)

        if vehicle_id is None:
            vehicle_id = self._new_identity(f, STATE_UNRESOLVED, with_plate=False)
        base_evidence = {"plate": f.plate_norm or None,
                         "plate_confidence": round(f.plate_confidence, 3) if f.plate_norm else None}

        if scored:
            score, g, detail = scored[0]
            runner_up = scored[1][0] if len(scored) > 1 else 0.0
            if score - runner_up >= self.ambiguity_margin:
                return AssociationDecision(
                    vehicle_id=vehicle_id, state=STATE_PROBABLE, confidence=round(min(0.89, score), 4),
                    is_new_identity=True, candidate_vehicle_id=g.vehicle_id,
                    evidence={**base_evidence, "match": "appearance",
                              "appearance_similarity": round(detail["similarity"], 3),
                              "vehicle_type_match": detail["type_exact"],
                              "colour_match": detail["colour_exact"],
                              "seconds_since_candidate": round(detail["dt"], 1),
                              "candidate_camera_id": g.last_camera_id,
                              "partial_plate_similarity": round(detail["plate_hint"], 3) or None})
            base_evidence["note"] = (f"{len(scored)} similar-looking vehicles; "
                                     "appearance cannot tell them apart")

        return AssociationDecision(vehicle_id=vehicle_id, state=STATE_UNRESOLVED, confidence=0.0,
                                   is_new_identity=True, evidence=base_evidence)
