#!/usr/bin/env python3
"""
Give detections already in the cloud their vehicle snapshot.

New detections are uploaded with their snapshot by the desktop app. Records
written before that have none, so the web dashboard draws their plate instead.
This tool finds, for every cloud detection without a snapshot, the evidence
image kept on this computer (~/.Sentrix/evidence, via the local history) and
uploads it to the private snapshot bucket.

    python tools/upload_snapshots.py            # show what would be uploaded
    python tools/upload_snapshots.py --upload   # upload and update the records
"""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--upload", action="store_true", help="really upload (default: only report)")
    args = parser.parse_args()

    from database.dynamodb_manager import DynamoDBManager
    from desktop.settings import load_settings
    from multicam.store import HistoryStore

    settings = load_settings()
    db = DynamoDBManager(
        region=settings.get("aws_region", "us-east-1"),
        aws_access_key_id=settings.get("aws_access_key_id", ""),
        aws_secret_access_key=settings.get("aws_secret_access_key", ""),
        aws_session_token=settings.get("aws_session_token", ""),
        database_mode="cloud",
        detections_table=settings.get("aws_dynamodb_detections_table", "Sentrix-detections"),
        s3_bucket=settings.get("aws_s3_bucket", ""))
    store = HistoryStore()

    table = db._require_dynamodb().Table(db.detections_table_name)
    records, kwargs = [], {}
    while True:
        page = table.scan(ProjectionExpression="detection_id, #ts, snapshot_key",
                          ExpressionAttributeNames={"#ts": "timestamp"}, **kwargs)
        records.extend(page.get("Items", []))
        if "LastEvaluatedKey" not in page:
            break
        kwargs["ExclusiveStartKey"] = page["LastEvaluatedKey"]

    missing = [r for r in records if not r.get("snapshot_key")]
    found = []
    for r in missing:
        for evidence in store.evidence_for_observation(str(r["detection_id"])):
            path = Path(evidence.get("path") or "")
            if not evidence.get("deleted") and path.is_file():
                found.append((r, path))
                break

    print(f"{len(records)} cloud detections, {len(missing)} without a snapshot, "
          f"{len(found)} of those have one on this computer.")
    if not args.upload:
        print("Nothing uploaded (run with --upload to upload them).")
        return 0

    done = 0
    for record, path in found:
        try:
            bucket, key = db.upload_snapshot(str(record["detection_id"]), path.read_bytes(), str(record["timestamp"]))
            db.attach_snapshot(str(record["detection_id"]), str(record["timestamp"]), bucket, key)
            done += 1
        except Exception as e:
            print(f"  {record['detection_id']}: {str(e)[:160]}")
    print(f"Uploaded {done} snapshot(s) to s3://{db.s3_bucket}/snapshots/.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
