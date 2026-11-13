"""
Snapshot verification of a vehicle's number plate.

While a vehicle is in view its plate is read from live video frames and the
readings are voted on (`PlateAggregator`). Video frames are small, often
motion-blurred and read under time pressure. So before a vehicle's result is
published, the sharpest views kept for it are read again, carefully
(`OCRCascade.read_thorough` on several preparations of each plate crop), and
the two results are compared:

    match      video and snapshot agree (up to known OCR confusions)
               -> published with the combined confidence
    snapshot   they disagree and the snapshot reading is credible
               -> the snapshot reading is published: a still, sharp image read
                  slowly is the better evidence
    video      the snapshot gives nothing credible, or only a weak reading that
               contradicts a reliable video result -> the video result stands
    none       neither has a plate

Every snapshot reading is kept for audit, like the video readings.
"""

import logging
from dataclasses import dataclass, field
from typing import Any, List, Optional, Sequence, Tuple

import numpy as np

from multicam.ocr_cascade import OCRCascade, OCRResult
from multicam.plate_image import locate_plate_candidates, sharpness
from multicam.plate_text import (FORMAT_BHARAT, FORMAT_INDIAN, FORMAT_INVALID, PlateAggregator,
                                 PlateConsensus, chars_confusable, classify_format, consistent_reading, format_display)

logger = logging.getLogger(__name__)

VERIFY_MATCH = "match"
VERIFY_SNAPSHOT = "snapshot"
VERIFY_VIDEO = "video"
VERIFY_NONE = "none"

_VALID = (FORMAT_INDIAN, FORMAT_BHARAT)


@dataclass
class SnapshotReading:
    result: OCRResult
    confidence: float          # after scaling by how surely the crop is a plate
    quality: float


@dataclass
class VerifiedPlate:
    consensus: PlateConsensus                  # what is published
    video: PlateConsensus
    snapshot: PlateConsensus
    outcome: str
    readings: List[SnapshotReading] = field(default_factory=list)

    @property
    def reliable(self) -> bool:
        return bool(self.consensus) and self.consensus.reliable


def plate_quality(crop: np.ndarray, trust: float = 1.0) -> float:
    """How good a plate crop is to read: tall enough, sharp, and surely a plate."""
    if crop is None or crop.size == 0:
        return 0.0
    height = min(1.0, crop.shape[0] / 40.0)
    return height * (0.5 + 0.5 * min(1.0, sharpness(crop) / 200.0)) * trust


def read_snapshots(plate_crops: Sequence[Tuple[np.ndarray, float]], vehicle_snapshots: Sequence[np.ndarray],
                   cascade: OCRCascade, plate_detector: Any = None, max_crops: int = 2,
                   allow_cloud: bool = False, reliable_confidence: float = 0.6
                   ) -> Tuple[PlateConsensus, List[SnapshotReading]]:
    """Read the best plate views of one vehicle carefully and vote on them.

    `plate_crops` are (crop, trust) plates already found during tracking (best
    first); `vehicle_snapshots` are the sharpest whole-vehicle views (best first).
    The best plate view from tracking is read, then the plate in the sharpest
    snapshots - a different frame, so the two are separate looks at the plate -
    then further plate views while fewer than `max_crops` were read.
    """
    crops: List[Tuple[np.ndarray, float]] = []
    for crop, trust in plate_crops:
        if crop is not None and crop.size > 0 and len(crops) < max_crops:
            crops.append((crop, trust))
    if len(crops) < max_crops:
        for snapshot in vehicle_snapshots:
            if len(crops) >= max_crops:
                break
            for crop, _score, trust in locate_plate_candidates(snapshot, plate_detector, 1, with_trust=True)[:1]:
                if crop is not None and crop.size > 0:
                    crops.append((crop, trust))

    aggregator = PlateAggregator(reliable_confidence)
    readings: List[SnapshotReading] = []
    for crop, trust in crops:
        quality = sharpness(crop)
        for result in cascade.read_thorough(crop, allow_cloud=allow_cloud):
            confidence = result.confidence * trust
            if aggregator.add_reading(result.text_raw, confidence, result.engine, quality) is not None:
                readings.append(SnapshotReading(result, confidence, quality))

    consensus = aggregator.consensus()
    # Multi-path fallback: If aggregator produced no plate or low confidence, run multi-path extractor
    if not consensus or not consensus.text_norm or consensus.format == FORMAT_INVALID or not consensus.reliable:
        try:
            from ocr.multi_path_plate_extractor import get_multi_path_extractor
            extractor = get_multi_path_extractor(
                ocr_reader=getattr(cascade, "easyocr", None),
                plate_locator=plate_detector
            )
            for snp in vehicle_snapshots:
                if snp is None or snp.size == 0:
                    continue
                disp, norm, conf, method = extractor.extract(snp)
                if disp and norm and conf >= 0.40:
                    fmt = classify_format(norm)
                    consensus = PlateConsensus(
                        text_norm=norm,
                        display=disp,
                        confidence=round(conf, 4),
                        format=fmt,
                        readings=len(readings) + 1,
                        agreeing=1,
                        corrected=False,
                        reliable=True,
                        support=1.0,
                        best_reading=conf
                    )
                    break
        except Exception as e:
            logger.debug("Multi-path extraction fallback error in read_snapshots: %s", e)

    return consensus, readings


def _credible(snapshot: PlateConsensus, min_confidence: float) -> bool:
    if not snapshot or not snapshot.text_norm:
        return False
    if snapshot.reliable:
        return True
    if snapshot.format in _VALID and snapshot.confidence >= min(0.35, min_confidence):
        return True
    return snapshot.confidence >= max(0.40, min_confidence)


_CHARS = "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"


def _alike(x: str, y: str) -> bool:
    """Directly confusable, or both confusable with the same character (D and Q both read as 0)."""
    return x == y or chars_confusable(x, y) or any(chars_confusable(x, c) and chars_confusable(y, c)
                                                   for c in _CHARS)


def _same_plate(a: str, b: str) -> bool:
    """The same plate, up to the OCR confusions a video vote may have settled differently."""
    if a == b or consistent_reading(a, b):
        return True
    if len(a) != len(b):
        return False
    diffs = [(x, y) for x, y in zip(a, b) if x != y]
    return len(diffs) <= 2 and all(_alike(x, y) for x, y in diffs)


def decide(video: PlateConsensus, snapshot: PlateConsensus, *, reliable_confidence: float = 0.6,
           min_confidence: float = 0.30) -> Tuple[PlateConsensus, str]:
    """Compare the video and snapshot results: (published consensus, outcome)."""
    video_ok = bool(video) and (video.reliable or video.confidence >= min_confidence or video.format in _VALID)
    if snapshot and video_ok and _same_plate(video.text_norm, snapshot.text_norm):
        # Two readings of different images by different means agree. Where they differ by
        # an OCR confusion, the snapshot (sharper, read slowly) settles the character.
        text = snapshot.text_norm if snapshot.format in _VALID or video.format not in _VALID else video.text_norm
        source = snapshot if text == snapshot.text_norm else video
        combined = 1.0 - (1.0 - video.confidence) * (1.0 - snapshot.confidence)
        # The snapshot is one of the vehicle's own frames, so the two are not independent:
        # as in the video vote, agreement adds at most 0.25 over the strongest single reading.
        # Two weak results never add up to a sure one.
        strongest = max(video.best_reading, snapshot.best_reading)
        confidence = round(min(0.99, combined, strongest + 0.25), 4)
        reliable = source.format != FORMAT_INVALID and confidence >= reliable_confidence and (
            video.reliable or snapshot.reliable or (video.agreeing + snapshot.agreeing) >= 2)
        merged = PlateConsensus(text_norm=text, display=format_display(text), confidence=confidence,
                                format=source.format, readings=video.readings + snapshot.readings,
                                agreeing=video.agreeing + snapshot.agreeing,
                                corrected=source.corrected, reliable=reliable,
                                support=max(video.support, snapshot.support), best_reading=strongest)
        return merged, VERIFY_MATCH
    if _credible(snapshot, min_confidence) and not (video.reliable and not snapshot.reliable):
        return snapshot, VERIFY_SNAPSHOT
    if video_ok:
        return video, VERIFY_VIDEO
    if video and video.format != FORMAT_INVALID and len(video.text_norm) >= 4:
        return video, VERIFY_VIDEO
    if snapshot and (snapshot.reliable or snapshot.format in _VALID or snapshot.confidence >= min_confidence):
        return snapshot, VERIFY_SNAPSHOT
    if snapshot and snapshot.text_norm and len(snapshot.text_norm) >= 4:
        return snapshot, VERIFY_SNAPSHOT
    return PlateConsensus(), VERIFY_NONE


def verify_plate(video: PlateConsensus, plate_crops: Sequence[Tuple[np.ndarray, float]],
                 vehicle_snapshots: Sequence[np.ndarray], cascade: Optional[OCRCascade],
                 plate_detector: Any = None, *, max_crops: int = 2, allow_cloud: bool = False,
                 reliable_confidence: float = 0.6, min_confidence: float = 0.30) -> VerifiedPlate:
    """Verify a vehicle's video plate result against its snapshots (slow: analysis thread)."""
    snapshot, readings = PlateConsensus(), []
    if plate_crops or vehicle_snapshots:
        if cascade is not None and cascade.available:
            snapshot, readings = read_snapshots(plate_crops, vehicle_snapshots, cascade, plate_detector,
                                                max_crops, allow_cloud, reliable_confidence)
        else:
            # Multi-path fallback even when cascade is uninitialized/unavailable
            try:
                from ocr.multi_path_plate_extractor import get_multi_path_extractor
                extractor = get_multi_path_extractor(plate_locator=plate_detector)
                for snp in vehicle_snapshots:
                    if snp is not None and getattr(snp, "size", 0) > 0:
                        disp, norm, conf, method = extractor.extract(snp)
                        if disp and norm and conf >= 0.40:
                            fmt = classify_format(norm)
                            snapshot = PlateConsensus(
                                text_norm=norm,
                                display=disp,
                                confidence=round(conf, 4),
                                format=fmt,
                                readings=1,
                                agreeing=1,
                                corrected=False,
                                reliable=True,
                                support=1.0,
                                best_reading=conf
                            )
                            break
            except Exception as e:
                logger.debug("Fallback error in verify_plate: %s", e)
    if snapshot and not snapshot.reliable and snapshot.confidence < min_confidence:
        snapshot = PlateConsensus()                # signage-strength text: not a reading of the plate
    consensus, outcome = decide(video, snapshot, reliable_confidence=reliable_confidence,
                                min_confidence=min_confidence)
    return VerifiedPlate(consensus, video, snapshot, outcome, readings)


def video_only(video: PlateConsensus, min_confidence: float = 0.30) -> VerifiedPlate:
    """The result when no snapshot can be read (OCR off, shutting down, queue full)."""
    if video and (video.reliable or video.confidence >= min_confidence):
        return VerifiedPlate(video, video, PlateConsensus(), VERIFY_VIDEO)
    return VerifiedPlate(PlateConsensus(), video, PlateConsensus(), VERIFY_NONE)
