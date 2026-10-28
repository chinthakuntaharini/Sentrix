#!/usr/bin/env python3
"""
Sentrix evaluation tooling.

Measures the pipeline on YOUR labelled footage so that changes are judged by
numbers instead of impressions. Every sub-command runs the original
("baseline") path and the multi-camera ("improved") path on the same inputs
where both exist.

    python tools/evaluate.py plates     --labels plates.csv [--input-type vehicle|plate]
    python tools/evaluate.py detection  --images DIR --labels DIR [--conf 0.5]
    python tools/evaluate.py tracking   --video FILE --labels gt.csv [--stride 1]
    python tools/evaluate.py reid       --pairs pairs.csv [--backend histogram|mobilenet]
    python tools/evaluate.py benchmark  --video FILE [--cameras 4] [--seconds 20]

Label formats
    plates.csv     image,plate[,track]     one row per image; rows sharing a `track`
                                           value are frames of the same vehicle
    detection      YOLO txt per image      "<class> <cx> <cy> <w> <h>" (normalised)
    gt.csv         frame,id,x1,y1,x2,y2    pixel boxes, 0-based frame numbers
    pairs.csv      image_a,image_b,same    same = 1 if both crops show one vehicle

Paths inside a CSV are relative to that CSV. Add --json FILE to save the results.

No labelled data ships with Sentrix. Until you run this on representative
footage (day/night, distances, angles, blur, glare, cars and motorcycles) the
accuracy of the system on your site is unmeasured.
"""

import argparse
import csv
import json
import os
import sys
import tempfile
import time
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

COCO_VEHICLE_CLASSES = {2: "car", 3: "motorcycle", 5: "bus", 7: "truck"}


def _preload_ai() -> None:
    """Import torch-based libraries first (same order as main.py; required on Windows)."""
    import torch            # noqa: F401
    import ultralytics      # noqa: F401
    try:
        import easyocr      # noqa: F401
    except Exception as e:  # OCR-less evaluations still work
        print(f"[warn] easyocr unavailable: {e}")


def edit_distance(a: str, b: str) -> int:
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def box_iou(a: Sequence[float], b: Sequence[float]) -> float:
    x1, y1, x2, y2 = max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])
    inter = max(0.0, x2 - x1) * max(0.0, y2 - y1)
    if inter <= 0:
        return 0.0
    return inter / ((a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter)


def _read_csv(path: str) -> Tuple[List[Dict[str, str]], Path]:
    csv_path = Path(path).resolve()
    with open(csv_path, newline="", encoding="utf-8-sig") as handle:
        return [dict(row) for row in csv.DictReader(handle)], csv_path.parent


def _finish(args, results: Dict[str, Any]) -> Dict[str, Any]:
    if getattr(args, "json", None):
        Path(args.json).write_text(json.dumps(results, indent=2, default=str), encoding="utf-8")
        print(f"\nResults written to {args.json}")
    return results


def _table(title: str, rows: List[Tuple[str, Any]]) -> None:
    print(f"\n{title}")
    width = max(len(label) for label, _ in rows)
    for label, value in rows:
        if isinstance(value, float):
            value = f"{value:.4f}"
        print(f"  {label.ljust(width)}  {value}")


# ======================================================================
# plates: exact-match rate and character error rate
# ======================================================================

def cmd_plates(args) -> Dict[str, Any]:
    _preload_ai()
    import cv2
    from desktop.threads.detection_thread import DetectionThread
    from detection.plate_detector import PlateDetector
    from multicam.ocr_cascade import OCRCascade
    from multicam.plate_image import locate_plate_candidates, sharpness
    from multicam.plate_text import PlateAggregator, normalize_plate
    from ocr.easyocr_reader import OCRReader

    class _LegacyText:        # the original consensus/format code, without needing a QThread
        _format_plate_spaced = DetectionThread._format_plate_spaced
        _compute_temporal_consensus = DetectionThread._compute_temporal_consensus

    rows, base = _read_csv(args.labels)
    groups: Dict[str, List[Dict[str, str]]] = defaultdict(list)
    for i, row in enumerate(rows):
        groups[row.get("track") or f"__single_{i}"].append(row)

    reader, plate_detector, legacy = OCRReader(), PlateDetector(), _LegacyText()
    cascade = OCRCascade.from_reader(reader, {"ocr_cloud_fallback": "off"})
    plate_input = args.input_type == "plate"

    def baseline(images) -> str:
        """Mirrors DetectionThread._run_optimized_ocr + _compute_temporal_consensus."""
        readings = []
        for img in images:
            if plate_input:
                candidates = [img]
            else:
                candidates = [c[0] for c in plate_detector.detect_plate_candidates(img, max_candidates=2)]
                if not candidates:
                    candidates = [img[int(img.shape[0] * 0.4):, :]]
            best_text, best_conf = None, 0.0
            for cand in candidates:
                text, conf = reader.extract_with_confidence(cand)
                if text and len(text) >= 4 and conf > best_conf:
                    best_text, best_conf = text, float(conf)
                    if conf >= 0.45:
                        break
            if best_text and best_conf >= 0.20:
                readings.append((best_text, best_conf, sharpness(img)))
        text, _conf = legacy._compute_temporal_consensus(readings)
        return normalize_plate(text)

    def improved(images) -> Tuple[str, bool, float]:
        aggregator = PlateAggregator()
        for t, img in enumerate(images):
            candidates = [(img, 1.0)] if plate_input else locate_plate_candidates(img, plate_detector, 2)
            seen = {}
            for cand, _score in candidates:
                results = cascade.read(cand)
                for r in results:
                    key = (r.engine, normalize_plate(r.text_raw))
                    if key not in seen or r.confidence > seen[key][0].confidence:
                        seen[key] = (r, sharpness(cand))
                if any(r.confidence >= 0.6 for r in results):
                    break
            for r, quality in seen.values():
                aggregator.add_reading(r.text_raw, r.confidence, r.engine, quality, t)
        consensus = aggregator.consensus()
        return consensus.text_norm, consensus.reliable, consensus.confidence

    stats = {name: {"exact": 0, "answered": 0, "char_errors": 0, "seconds": 0.0}
             for name in ("baseline", "improved")}
    reliable_total = reliable_correct = truth_chars = 0
    failures = []
    for key, members in groups.items():
        truth = normalize_plate(members[0]["plate"])
        images = [cv2.imread(str(base / m["image"])) for m in members]
        images = [img for img in images if img is not None]
        if not truth or not images:
            print(f"[skip] {key}: missing image or label")
            continue
        truth_chars += len(truth)

        started = time.perf_counter()
        b_text = baseline(images)
        stats["baseline"]["seconds"] += time.perf_counter() - started
        started = time.perf_counter()
        i_text, reliable, confidence = improved(images)
        stats["improved"]["seconds"] += time.perf_counter() - started

        for name, text in (("baseline", b_text), ("improved", i_text)):
            stats[name]["exact"] += text == truth
            stats[name]["answered"] += bool(text)
            stats[name]["char_errors"] += edit_distance(text, truth)
        reliable_total += reliable
        reliable_correct += reliable and i_text == truth
        if i_text != truth or b_text != truth:
            failures.append({"item": key, "truth": truth, "baseline": b_text, "improved": i_text,
                             "improved_confidence": round(confidence, 3), "improved_reliable": reliable})

    n = sum(1 for members in groups.values() if members)
    results: Dict[str, Any] = {"items": n, "frames": len(rows), "failures": failures}
    for name in ("baseline", "improved"):
        s = stats[name]
        results[name] = {
            "exact_match_rate": s["exact"] / n if n else 0.0,
            "character_error_rate": s["char_errors"] / truth_chars if truth_chars else 0.0,
            "answered_rate": s["answered"] / n if n else 0.0,
            "seconds_per_item": s["seconds"] / n if n else 0.0,
        }
        _table(f"Plate recognition - {name} ({n} vehicles, {len(rows)} images)", [
            ("exact plate match rate", results[name]["exact_match_rate"]),
            ("character error rate", results[name]["character_error_rate"]),
            ("answered (any text)", results[name]["answered_rate"]),
            ("seconds per vehicle", results[name]["seconds_per_item"]),
        ])
    results["improved"]["reliable_flagged"] = reliable_total
    results["improved"]["reliable_precision"] = reliable_correct / reliable_total if reliable_total else None
    _table("Confidence gating (improved)", [
        ("plates flagged reliable", reliable_total),
        ("of those, correct", f"{reliable_correct} "
         f"({reliable_correct / reliable_total:.1%})" if reliable_total else "n/a"),
    ])
    if failures and args.show_failures:
        print("\nMismatches:")
        for f in failures[:args.show_failures]:
            print(f"  {f['item']}: truth={f['truth']} baseline={f['baseline'] or '-'} "
                  f"improved={f['improved'] or '-'} (conf {f['improved_confidence']})")
    return _finish(args, results)


# ======================================================================
# detection: precision / recall / AP@0.5
# ======================================================================

def _load_yolo_labels(path: Path, width: int, height: int, any_class: bool) -> List[Tuple[List[float], str]]:
    boxes = []
    if not path.exists():
        return boxes
    for line in path.read_text(encoding="utf-8").splitlines():
        parts = line.split()
        if len(parts) < 5:
            continue
        cls = int(float(parts[0]))
        if not any_class and cls not in COCO_VEHICLE_CLASSES:
            continue
        cx, cy, w, h = (float(v) for v in parts[1:5])
        boxes.append(([(cx - w / 2) * width, (cy - h / 2) * height,
                       (cx + w / 2) * width, (cy + h / 2) * height],
                      COCO_VEHICLE_CLASSES.get(cls, "vehicle")))
    return boxes


def cmd_detection(args) -> Dict[str, Any]:
    _preload_ai()
    import cv2
    from detection.vehicle_detector import VehicleDetector

    detector = VehicleDetector(confidence_threshold=args.conf)
    image_dir, label_dir = Path(args.images), Path(args.labels)
    images = sorted(p for p in image_dir.iterdir() if p.suffix.lower() in (".jpg", ".jpeg", ".png", ".bmp"))
    scored: List[Tuple[float, bool]] = []            # (confidence, is_true_positive) over the whole set
    tp = fp = fn = total_gt = 0
    per_type: Dict[str, Dict[str, int]] = defaultdict(lambda: {"tp": 0, "fn": 0})
    seconds = 0.0
    for path in images:
        img = cv2.imread(str(path))
        if img is None:
            continue
        gt = _load_yolo_labels(label_dir / (path.stem + ".txt"), img.shape[1], img.shape[0], args.any_class)
        started = time.perf_counter()
        preds = [p for p in detector.detect_vehicles(img) if p[4] >= args.conf]
        seconds += time.perf_counter() - started
        total_gt += len(gt)
        matched = set()
        for x1, y1, x2, y2, conf, vtype in sorted(preds, key=lambda p: -p[4]):
            best, best_iou = None, args.iou
            for i, (box, gtype) in enumerate(gt):
                if i in matched or (args.match_class and gtype != vtype):
                    continue
                overlap = box_iou((x1, y1, x2, y2), box)
                if overlap >= best_iou:
                    best, best_iou = i, overlap
            if best is None:
                fp += 1
                scored.append((conf, False))
            else:
                matched.add(best)
                tp += 1
                scored.append((conf, True))
                per_type[gt[best][1]]["tp"] += 1
        for i, (_box, gtype) in enumerate(gt):
            if i not in matched:
                fn += 1
                per_type[gtype]["fn"] += 1

    # Average precision (all-point interpolation) for the single class "vehicle".
    scored.sort(key=lambda s: -s[0])
    ap, cum_tp, cum_fp, points = 0.0, 0, 0, []
    for _conf, hit in scored:
        cum_tp += hit
        cum_fp += not hit
        points.append((cum_tp / total_gt if total_gt else 0.0, cum_tp / (cum_tp + cum_fp)))
    best_precision, previous_recall = 0.0, None
    envelope = []
    for recall, precision in reversed(points):
        best_precision = max(best_precision, precision)
        envelope.append((recall, best_precision))
    previous_recall = 0.0
    for recall, precision in reversed(envelope):
        ap += (recall - previous_recall) * precision
        previous_recall = recall

    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    results = {
        "images": len(images), "ground_truth_vehicles": total_gt, "confidence_threshold": args.conf,
        "iou_threshold": args.iou, "true_positives": tp, "false_positives": fp, "false_negatives": fn,
        "precision": precision, "recall": recall,
        "f1": 2 * precision * recall / (precision + recall) if precision + recall else 0.0,
        "ap50_at_threshold": ap, "ms_per_image": seconds / len(images) * 1000 if images else 0.0,
        "recall_by_type": {t: v["tp"] / (v["tp"] + v["fn"]) for t, v in per_type.items() if v["tp"] + v["fn"]},
        "note": "The detector model is unchanged by the multi-camera upgrade; this is its baseline. "
                "AP is computed from detections at/above the confidence threshold.",
    }
    _table(f"Vehicle detection ({len(images)} images, {total_gt} labelled vehicles)", [
        ("precision", precision), ("recall", recall), ("F1", results["f1"]),
        ("AP@0.5 (above threshold)", ap), ("true / false positives", f"{tp} / {fp}"),
        ("missed (false negatives)", fn), ("ms per image", results["ms_per_image"]),
    ])
    for vtype, value in results["recall_by_type"].items():
        print(f"  recall for {vtype}: {value:.4f}")
    return _finish(args, results)


# ======================================================================
# tracking: identity switches
# ======================================================================

def cmd_tracking(args) -> Dict[str, Any]:
    _preload_ai()
    import cv2
    from detection.vehicle_detector import VehicleDetector
    from multicam.tracker import ByteTracker, Detection

    rows, _base = _read_csv(args.labels)
    gt_by_frame: Dict[int, List[Tuple[str, List[float]]]] = defaultdict(list)
    for row in rows:
        gt_by_frame[int(row["frame"])].append(
            (row["id"], [float(row[k]) for k in ("x1", "y1", "x2", "y2")]))

    detector = VehicleDetector(confidence_threshold=args.conf)
    tracker = ByteTracker(high_thresh=args.conf)
    cap = cv2.VideoCapture(args.video)
    fps = cap.get(cv2.CAP_PROP_FPS) or 25.0
    last_track: Dict[str, int] = {}
    tracks_per_gt: Dict[str, set] = defaultdict(set)
    switches = misses = false_tracks = gt_total = frame_index = processed = 0
    while True:
        ok, frame = cap.read()
        if not ok:
            break
        if frame_index % args.stride == 0:
            processed += 1
            detections = [Detection.from_tuple(d) for d in detector.detect_vehicles(frame)]
            active, _events = tracker.update(detections, frame_index / fps)
            active = [t for t in active if t.is_confirmed]
            gt = gt_by_frame.get(frame_index, [])
            gt_total += len(gt)
            used = set()
            for gt_id, box in gt:
                best, best_iou = None, args.iou
                for track in active:
                    if track.track_id in used:
                        continue
                    overlap = box_iou(box, track.bbox)
                    if overlap >= best_iou:
                        best, best_iou = track, overlap
                if best is None:
                    misses += 1
                    continue
                used.add(best.track_id)
                tracks_per_gt[gt_id].add(best.track_id)
                if gt_id in last_track and last_track[gt_id] != best.track_id:
                    switches += 1
                last_track[gt_id] = best.track_id
            false_tracks += sum(1 for t in active if t.track_id not in used)
        frame_index += 1
    cap.release()

    results = {
        "frames_processed": processed, "stride": args.stride, "ground_truth_boxes": gt_total,
        "identity_switches": switches, "missed_boxes": misses, "false_track_boxes": false_tracks,
        "mota": 1.0 - (misses + false_tracks + switches) / gt_total if gt_total else None,
        "vehicles": len(tracks_per_gt),
        "mean_tracks_per_vehicle": (sum(len(v) for v in tracks_per_gt.values()) / len(tracks_per_gt)
                                    if tracks_per_gt else None),
    }
    _table(f"Within-camera tracking ({processed} frames, stride {args.stride})", [
        ("identity switches", switches), ("missed boxes", misses),
        ("unmatched track boxes", false_tracks),
        ("MOTA", results["mota"] if results["mota"] is not None else "n/a"),
        ("tracks per vehicle (1.0 is ideal)", results["mean_tracks_per_vehicle"] or "n/a"),
    ])
    return _finish(args, results)


# ======================================================================
# reid: cross-camera association precision / recall, threshold calibration
# ======================================================================

def cmd_reid(args) -> Dict[str, Any]:
    import cv2
    from multicam.reid import AppearanceEmbedder

    classifier = None
    if args.backend == "mobilenet":
        _preload_ai()
        from classification.make_model_classifier import MakeModelClassifier
        classifier = MakeModelClassifier()
    embedder = AppearanceEmbedder(args.backend, classifier)
    if embedder.backend != args.backend:
        print(f"[warn] backend '{args.backend}' unavailable, evaluating '{embedder.backend}'")

    rows, base = _read_csv(args.pairs)
    cache: Dict[str, Any] = {}

    def embedding(name: str):
        if name not in cache:
            image = cv2.imread(str(base / name))
            cache[name] = embedder.embed(image) if image is not None else None
        return cache[name]

    scored = []
    for row in rows:
        a, b = embedding(row["image_a"]), embedding(row["image_b"])
        if a is None or b is None:
            print(f"[skip] unreadable pair {row['image_a']} / {row['image_b']}")
            continue
        scored.append((embedder.similarity(a, b), str(row["same"]).strip() in ("1", "true", "True", "yes")))

    def at(threshold: float) -> Tuple[float, float, int, int, int]:
        tp = sum(1 for s, same in scored if s >= threshold and same)
        fp = sum(1 for s, same in scored if s >= threshold and not same)
        fn = sum(1 for s, same in scored if s < threshold and same)
        return (tp / (tp + fp) if tp + fp else 1.0, tp / (tp + fn) if tp + fn else 0.0, tp, fp, fn)

    precision, recall, tp, fp, fn = at(args.threshold)
    sweep = []
    for step in range(50, 100):
        threshold = step / 100.0
        p, r, *_ = at(threshold)
        sweep.append({"threshold": threshold, "precision": p, "recall": r,
                      "f1": 2 * p * r / (p + r) if p + r else 0.0})
    best_f1 = max(sweep, key=lambda s: s["f1"]) if sweep else None
    strict = [s for s in sweep if s["precision"] >= 0.95 and s["recall"] > 0]
    high_precision = max(strict, key=lambda s: s["recall"]) if strict else None
    same = [s for s, flag in scored if flag]
    different = [s for s, flag in scored if not flag]
    results = {
        "backend": embedder.backend, "pairs": len(scored), "threshold": args.threshold,
        "precision": precision, "recall": recall, "true_positives": tp, "false_positives": fp,
        "false_negatives": fn, "best_f1": best_f1, "highest_recall_at_95_precision": high_precision,
        "mean_similarity_same": sum(same) / len(same) if same else None,
        "mean_similarity_different": sum(different) / len(different) if different else None,
        "note": "Appearance only. In Sentrix a visual match is additionally gated by vehicle class, "
                "colour, timing and plate hints, and is never merged without review.",
    }
    _table(f"Appearance matching - {embedder.backend} ({len(scored)} pairs, threshold {args.threshold})", [
        ("precision", precision), ("recall", recall), ("false matches", fp), ("missed matches", fn),
        ("mean similarity, same vehicle", results["mean_similarity_same"] or 0.0),
        ("mean similarity, different", results["mean_similarity_different"] or 0.0),
        ("best-F1 threshold", f"{best_f1['threshold']:.2f} (F1 {best_f1['f1']:.3f})" if best_f1 else "n/a"),
        ("threshold for >=95% precision",
         f"{high_precision['threshold']:.2f} (recall {high_precision['recall']:.3f})"
         if high_precision else "not reachable on this data"),
    ])
    print("\n  Set 'reid_min_appearance' in settings to the threshold that fits your footage.")
    return _finish(args, results)


# ======================================================================
# benchmark: speed, latency and resource use
# ======================================================================

def _load_components(settings: Dict[str, Any]):
    from alerts.alert_engine import AlertEngine
    from classification.color_classifier import ColorClassifier
    from detection.plate_detector import PlateDetector
    from detection.vehicle_detector import VehicleDetector
    from ocr.easyocr_reader import OCRReader

    detector = VehicleDetector(confidence_threshold=settings.get("confidence_threshold", 0.5))
    reader = OCRReader() if settings.get("ocr_enabled", True) else None
    return detector, PlateDetector(), reader, ColorClassifier(), AlertEngine()


def _resource_sampler():
    try:
        import psutil
    except ImportError:
        return None
    process = psutil.Process()
    process.cpu_percent(None)
    samples = {"cpu": [], "rss_mb": []}

    def sample():
        samples["cpu"].append(process.cpu_percent(None) / (psutil.cpu_count() or 1))
        samples["rss_mb"].append(process.memory_info().rss / (1024 * 1024))
    return sample, samples


def cmd_benchmark(args) -> Dict[str, Any]:
    _preload_ai()
    import cv2

    settings = {"ocr_enabled": not args.no_ocr, "color_detection_enabled": True, "make_model_enabled": False,
                "confidence_threshold": args.conf, "vehicle_capture_enabled": False,
                "ocr_cloud_fallback": "off"}
    detector, plate_detector, reader, color, alerts = _load_components(settings)
    results: Dict[str, Any] = {"video": args.video, "seconds": args.seconds}
    sampler = _resource_sampler()

    if args.pipeline in ("both", "legacy"):
        # The original single-camera pipeline: detection, OCR and persistence inline per frame.
        from desktop.threads.detection_thread import DetectionThread
        thread = DetectionThread(db_manager=None, alert_engine=alerts, vehicle_detector=detector,
                                 plate_detector=plate_detector, ocr_reader=reader, color_classifier=color,
                                 make_model_classifier=None, settings=settings)
        cap = cv2.VideoCapture(args.video)
        times: List[float] = []
        deadline = time.time() + args.seconds
        while time.time() < deadline:
            ok, frame = cap.read()
            if not ok:
                cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
                continue
            started = time.perf_counter()
            thread._process_frame(frame)
            times.append(time.perf_counter() - started)
        cap.release()
        times.sort()
        results["legacy_single_camera"] = {
            "frames": len(times), "mean_ms": sum(times) / len(times) * 1000,
            "p95_ms": times[int(len(times) * 0.95) - 1] * 1000, "max_ms": times[-1] * 1000,
            "throughput_fps": len(times) / sum(times),
        }
        r = results["legacy_single_camera"]
        _table("Baseline: original single-camera pipeline (one camera, frame loop blocks on OCR)", [
            ("frames processed", r["frames"]), ("mean ms per frame", r["mean_ms"]),
            ("95th percentile ms", r["p95_ms"]), ("worst frame ms", r["max_ms"]),
            ("max sustainable FPS", r["throughput_fps"]),
        ])

    if args.pipeline in ("both", "multicam"):
        from multicam.camera_config import CameraConfig, CameraRegistry, MemorySecretStore
        from multicam.engine import MultiCameraEngine, PipelineComponents
        from multicam.store import HistoryStore

        work = Path(tempfile.mkdtemp(prefix="sentrix_bench_"))
        registry = CameraRegistry(work / "cameras.json", secrets=MemorySecretStore())
        for i in range(args.cameras):
            registry.add(CameraConfig(name=f"Bench {i + 1}", source=args.video,
                                      inference_interval_ms=args.interval_ms, fps_limit=args.fps))
        store = HistoryStore(work / "history.db", work / "evidence")
        engine = MultiCameraEngine(registry, store, settings, PipelineComponents(
            vehicle_detector=detector, plate_detector=plate_detector, ocr_reader=reader,
            color_classifier=color, alert_engine=alerts))
        engine.start()
        time.sleep(2.0)                                   # let streams connect before measuring
        if sampler:
            sampler[0]()
        frames_before = engine.get_stats()["frames_processed"]
        seq_before = {c.camera_id: engine.get_frame(c.camera_id)[1] for c in registry.list()}
        started = time.time()
        while time.time() - started < args.seconds:
            time.sleep(1.0)
            if sampler:
                sampler[0]()
        elapsed = time.time() - started
        stats = engine.get_stats()
        captured = sum(engine.get_frame(c.camera_id)[1] - seq_before[c.camera_id] for c in registry.list())
        results["multicam"] = {
            "cameras": args.cameras, "cameras_online": stats["cameras_online"],
            "ai_interval_ms": args.interval_ms,
            "capture_fps_per_camera": captured / elapsed / args.cameras,
            "ai_passes_per_second_total": (stats["frames_processed"] - frames_before) / elapsed,
            "ai_passes_per_second_per_camera": (stats["frames_processed"] - frames_before) / elapsed / args.cameras,
            "inference_mean_ms": stats["inference_ms"],
            "inference_max_ms": engine.scheduler.max_duration * 1000,
            "capture_to_result_latency_ms": stats["latency_ms"],
            "load_factor": stats["load_factor"], "observations": store.stats()["observations"],
            "plate_reads": store.stats()["plate_reads"],
        }
        if sampler:
            samples = sampler[1]
            results["multicam"]["process_cpu_percent_of_machine"] = sum(samples["cpu"]) / len(samples["cpu"])
            results["multicam"]["process_memory_mb_peak"] = max(samples["rss_mb"])
        engine.stop()
        store.close()
        import shutil
        shutil.rmtree(work, ignore_errors=True)
        r = results["multicam"]
        _table(f"Multi-camera engine ({args.cameras} cameras on one shared detector, {elapsed:.0f} s)", [
            ("cameras online", f"{r['cameras_online']}/{args.cameras}"),
            ("capture/preview FPS per camera", r["capture_fps_per_camera"]),
            ("AI passes per second (all cameras)", r["ai_passes_per_second_total"]),
            ("AI passes per second per camera", r["ai_passes_per_second_per_camera"]),
            ("detection+tracking ms per pass", r["inference_mean_ms"]),
            ("worst pass ms", r["inference_max_ms"]),
            ("capture-to-result latency ms", r["capture_to_result_latency_ms"]),
            ("process CPU (% of whole machine)", r.get("process_cpu_percent_of_machine", "n/a")),
            ("process memory peak (MB)", r.get("process_memory_mb_peak", "n/a")),
        ])
    return _finish(args, results)


# ======================================================================

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Measure Sentrix on labelled footage.",
                                     formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("plates", help="plate exact-match rate and character error rate")
    p.add_argument("--labels", required=True, help="CSV: image,plate[,track]")
    p.add_argument("--input-type", choices=("vehicle", "plate"), default="vehicle",
                   help="whether the images are vehicle crops (default) or tight plate crops")
    p.add_argument("--show-failures", type=int, default=20, metavar="N")
    p.set_defaults(func=cmd_plates)

    p = sub.add_parser("detection", help="vehicle detection precision / recall / AP@0.5")
    p.add_argument("--images", required=True)
    p.add_argument("--labels", required=True, help="directory of YOLO-format .txt files")
    p.add_argument("--conf", type=float, default=0.5)
    p.add_argument("--iou", type=float, default=0.5)
    p.add_argument("--match-class", action="store_true", help="require the vehicle type to match too")
    p.add_argument("--any-class", action="store_true", help="treat every labelled class as a vehicle")
    p.set_defaults(func=cmd_detection)

    p = sub.add_parser("tracking", help="identity switches of the within-camera tracker")
    p.add_argument("--video", required=True)
    p.add_argument("--labels", required=True, help="CSV: frame,id,x1,y1,x2,y2")
    p.add_argument("--stride", type=int, default=1, help="process every Nth frame (simulates a low AI rate)")
    p.add_argument("--conf", type=float, default=0.5)
    p.add_argument("--iou", type=float, default=0.5)
    p.set_defaults(func=cmd_tracking)

    p = sub.add_parser("reid", help="appearance-match precision / recall and threshold calibration")
    p.add_argument("--pairs", required=True, help="CSV: image_a,image_b,same")
    p.add_argument("--backend", choices=("histogram", "mobilenet"), default="histogram")
    p.add_argument("--threshold", type=float, default=0.80)
    p.set_defaults(func=cmd_reid)

    p = sub.add_parser("benchmark", help="FPS, latency, CPU and memory: original vs multi-camera pipeline")
    p.add_argument("--video", required=True)
    p.add_argument("--pipeline", choices=("both", "legacy", "multicam"), default="both")
    p.add_argument("--cameras", type=int, default=4)
    p.add_argument("--seconds", type=float, default=20.0)
    p.add_argument("--interval-ms", type=int, default=250, help="per-camera AI interval")
    p.add_argument("--fps", type=int, default=15, help="capture FPS limit per camera")
    p.add_argument("--conf", type=float, default=0.5)
    p.add_argument("--no-ocr", action="store_true")
    p.set_defaults(func=cmd_benchmark)

    for name in ("plates", "detection", "tracking", "reid", "benchmark"):
        sub.choices[name].add_argument("--json", help="write the results to this file")
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    args.func(args)
    return 0


if __name__ == "__main__":
    sys.exit(main())
