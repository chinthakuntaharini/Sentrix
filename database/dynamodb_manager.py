"""
DynamoDB Manager for Sentrix Desktop Application

Provides unified database abstraction for:
- Direct AWS Cloud Database (Amazon DynamoDB)
- Auto mode (Cloud when connected, local/memory buffer when offline, with sync)
- DynamoDB Local (Offline development)
"""

import logging
import os
import socket
import threading
import time
import uuid
import math
from decimal import Decimal
from typing import List, Dict, Any, Optional, Tuple
import boto3
from botocore.exceptions import ClientError, EndpointConnectionError, NoCredentialsError
import csv

from botocore.config import Config

logger = logging.getLogger(__name__)

# Fast timeout config to prevent UI freezes on unreachable endpoints
FAST_BOTO_CONFIG = Config(
    connect_timeout=6,
    read_timeout=10,
    retries={'max_attempts': 3}
)


class DynamoDBManager:
    """
    Database manager connecting Sentrix to AWS Cloud DynamoDB with seamless offline sync.
    """

    def __init__(self,
                 region: str = "us-east-1",
                 local_endpoint: str = "http://localhost:8000",
                 aws_access_key_id: str = "",
                 aws_secret_access_key: str = "",
                 aws_session_token: str = "",
                 database_mode: str = "cloud",
                 detections_table: str = "Sentrix-detections",
                 watchlist_table: str = "Sentrix-watchlist",
                 alerts_table: str = "Sentrix-alerts",
                 vehicles_table: str = "sentrix-vehicles",
                 observations_table: str = "Sentrix-observations",
                 events_table: str = "Sentrix-events",
                 s3_bucket: str = ""):

        self.region = region.strip() if region else "us-east-1"
        self.local_endpoint = local_endpoint
        self.aws_access_key_id = aws_access_key_id.strip() if aws_access_key_id else ""
        self.aws_secret_access_key = aws_secret_access_key.strip() if aws_secret_access_key else ""
        self.aws_session_token = aws_session_token.strip() if aws_session_token else ""
        self.database_mode = database_mode.lower() if database_mode else "cloud"

        # Table names
        self.detections_table_name = detections_table
        self.watchlist_table_name = watchlist_table
        self.alerts_table_name = alerts_table
        self.vehicles_table_name = vehicles_table
        # Multi-camera history (mirrors of the local history store)
        self.observations_table_name = observations_table
        self.events_table_name = events_table

        # Vehicle snapshots shown by the web dashboard (private bucket, created on first upload)
        self.s3_bucket = (s3_bucket or os.environ.get("AWS_S3_BUCKET") or "sentrix-vehicle-captures").strip()
        self._s3 = None
        self._bucket_ready = False
        self._s3_lock = threading.Lock()

        # Cache for connectivity check
        self._last_connectivity_check = 0
        self._connectivity_cache_duration = 5  # seconds
        self._is_online_cached = False

        # In-memory buffer for offline resiliency
        self._buffer: List[Dict[str, Any]] = []
        self._buffer_max_size = 500

        # Token refresh callback
        self._token_refresh_callback = None

        # Boto3 resources
        self.cloud_dynamodb = None
        self.local_dynamodb = None
        self.cloud_client = None

        self._init_clients()
        logger.info(f"DynamoDB Manager initialized (Mode: {self.database_mode}, Region: {self.region})")

    def set_token_refresh_callback(self, callback) -> None:
        """Register a callback for AWS ExpiredTokenException refresh."""
        self._token_refresh_callback = callback

    def _get_session(self) -> boto3.Session:
        """Create boto3 Session with configured credentials if provided."""
        kwargs = {"region_name": self.region}
        if self.aws_access_key_id and self.aws_secret_access_key:
            kwargs["aws_access_key_id"] = self.aws_access_key_id
            kwargs["aws_secret_access_key"] = self.aws_secret_access_key
            if self.aws_session_token:
                kwargs["aws_session_token"] = self.aws_session_token
        return boto3.Session(**kwargs)

    def _init_clients(self):
        """Initialize boto3 DynamoDB clients for cloud and local endpoints."""
        try:
            session = self._get_session()
            self.cloud_dynamodb = session.resource('dynamodb', region_name=self.region, config=FAST_BOTO_CONFIG)
            self.cloud_client = session.client('dynamodb', region_name=self.region, config=FAST_BOTO_CONFIG)
            logger.info("Cloud DynamoDB client initialized")
        except Exception as e:
            logger.warning(f"Could not initialize Cloud DynamoDB client: {e}")
            self.cloud_dynamodb = None
            self.cloud_client = None

        try:
            # Local client
            self.local_dynamodb = boto3.resource(
                'dynamodb',
                region_name=self.region,
                endpoint_url=self.local_endpoint,
                config=FAST_BOTO_CONFIG
            )
        except Exception as e:
            logger.debug(f"Local DynamoDB not available: {e}")
            self.local_dynamodb = None

    def is_local_running(self) -> bool:
        """Check if DynamoDB local endpoint is actually listening."""
        try:
            import urllib.parse
            parsed = urllib.parse.urlparse(self.local_endpoint)
            host = parsed.hostname or "localhost"
            port = parsed.port or 8000
            socket.create_connection((host, port), timeout=0.3).close()
            return True
        except Exception:
            return False

    def is_online(self) -> bool:
        """Check if AWS Cloud DynamoDB endpoint is reachable."""
        if self.database_mode == "local":
            return False

        current_time = time.time()
        if current_time - self._last_connectivity_check < self._connectivity_cache_duration:
            return self._is_online_cached

        try:
            host = f"dynamodb.{self.region}.amazonaws.com"
            socket.create_connection((host, 443), timeout=1.5).close()
            self._is_online_cached = True
        except (socket.error, socket.timeout, Exception):
            self._is_online_cached = False

        self._last_connectivity_check = current_time
        return self._is_online_cached

    def _get_active_dynamodb(self):
        """Get the active DynamoDB resource based on configuration and connectivity."""
        if self.database_mode == "local":
            return self.local_dynamodb if self.is_local_running() else None
        if self.database_mode == "cloud":
            return self.cloud_dynamodb
        # Auto mode
        if self.is_online() and self.cloud_dynamodb:
            return self.cloud_dynamodb
        return self.local_dynamodb if self.is_local_running() else None

    # ------------------------------------------------------------------
    # Diagnostics & Cloud Connection Testing
    # ------------------------------------------------------------------

    def test_cloud_connection(self) -> Tuple[bool, str, Dict[str, Any]]:
        """
        Test direct connection to AWS Cloud DynamoDB.
        Returns (success, status_message, details_dict).
        """
        try:
            start_time = time.time()
            session = self._get_session()
            client = session.client('dynamodb', region_name=self.region)
            response = client.list_tables()
            latency_ms = round((time.time() - start_time) * 1000, 1)

            tables = response.get('TableNames', [])
            required = [self.detections_table_name, self.watchlist_table_name, self.alerts_table_name]
            existing_required = [t for t in required if t in tables]

            details = {
                "region": self.region,
                "latency_ms": latency_ms,
                "total_tables": len(tables),
                "existing_required_tables": existing_required,
                "missing_tables": [t for t in required if t not in tables]
            }

            if len(existing_required) == len(required):
                msg = f"Connected to AWS Cloud DynamoDB in {self.region} ({latency_ms}ms). All tables exist."
            else:
                missing_str = ", ".join(details["missing_tables"])
                msg = f"Connected to AWS ({latency_ms}ms), but missing tables: {missing_str}."

            return True, msg, details

        except NoCredentialsError:
            return False, "AWS credentials not found. Please provide Access Key & Secret Key.", {}
        except ClientError as e:
            code = e.response.get('Error', {}).get('Code', 'ClientError')
            msg = e.response.get('Error', {}).get('Message', str(e))
            return False, f"AWS Error ({code}): {msg}", {}
        except Exception as e:
            return False, f"Connection Failed: {str(e)}", {}

    # ------------------------------------------------------------------
    # Table Provisioning & Verification
    # ------------------------------------------------------------------

    def ensure_tables_exist(self):
        """
        Create all required DynamoDB tables in the active endpoint if they don't already exist.
        Uses Pay-Per-Request (On-Demand) billing mode for AWS Cloud tables.
        """
        dynamodb = self._get_active_dynamodb()
        if not dynamodb:
            logger.warning("No DynamoDB resource available to ensure tables exist")
            return

        is_cloud = (dynamodb == self.cloud_dynamodb)
        billing_mode = 'PAY_PER_REQUEST' if is_cloud else None

        try:
            existing = {t.name for t in dynamodb.tables.all()}
        except Exception as e:
            logger.error(f"Failed to list tables: {e}")
            return

        # 1. Sentrix-detections table
        if self.detections_table_name not in existing:
            try:
                kwargs: Dict[str, Any] = {
                    "TableName": self.detections_table_name,
                    "KeySchema": [
                        {'AttributeName': 'detection_id', 'KeyType': 'HASH'},
                        {'AttributeName': 'timestamp',    'KeyType': 'RANGE'},
                    ],
                    "AttributeDefinitions": [
                        {'AttributeName': 'detection_id',  'AttributeType': 'S'},
                        {'AttributeName': 'timestamp',     'AttributeType': 'S'},
                        {'AttributeName': 'plate_number',  'AttributeType': 'S'},
                        {'AttributeName': 'synced',        'AttributeType': 'S'},
                    ],
                    "GlobalSecondaryIndexes": [
                        {
                            'IndexName': 'PlateIndex',
                            'KeySchema': [
                                {'AttributeName': 'plate_number', 'KeyType': 'HASH'},
                                {'AttributeName': 'timestamp',    'KeyType': 'RANGE'},
                            ],
                            'Projection': {'ProjectionType': 'ALL'},
                        },
                        {
                            'IndexName': 'SyncIndex',
                            'KeySchema': [
                                {'AttributeName': 'synced',    'KeyType': 'HASH'},
                                {'AttributeName': 'timestamp', 'KeyType': 'RANGE'},
                            ],
                            'Projection': {'ProjectionType': 'ALL'},
                        },
                    ]
                }
                if billing_mode == 'PAY_PER_REQUEST':
                    kwargs["BillingMode"] = 'PAY_PER_REQUEST'
                else:
                    kwargs["ProvisionedThroughput"] = {'ReadCapacityUnits': 5, 'WriteCapacityUnits': 5}
                    for gsi in kwargs["GlobalSecondaryIndexes"]:
                        gsi["ProvisionedThroughput"] = {'ReadCapacityUnits': 5, 'WriteCapacityUnits': 5}

                dynamodb.create_table(**kwargs)
                logger.info(f"Created table: {self.detections_table_name}")
            except ClientError as e:
                if e.response.get('Error', {}).get('Code') != 'ResourceInUseException':
                    raise

        # 2. Sentrix-watchlist table
        if self.watchlist_table_name not in existing:
            try:
                kwargs = {
                    "TableName": self.watchlist_table_name,
                    "KeySchema": [{'AttributeName': 'entry_id', 'KeyType': 'HASH'}],
                    "AttributeDefinitions": [
                        {'AttributeName': 'entry_id', 'AttributeType': 'S'},
                        {'AttributeName': 'plate_number', 'AttributeType': 'S'}
                    ],
                    "GlobalSecondaryIndexes": [
                        {
                            'IndexName': 'PlateIndex',
                            'KeySchema': [{'AttributeName': 'plate_number', 'KeyType': 'HASH'}],
                            'Projection': {'ProjectionType': 'ALL'},
                        }
                    ]
                }
                if billing_mode == 'PAY_PER_REQUEST':
                    kwargs["BillingMode"] = 'PAY_PER_REQUEST'
                else:
                    kwargs["ProvisionedThroughput"] = {'ReadCapacityUnits': 5, 'WriteCapacityUnits': 5}
                    kwargs["GlobalSecondaryIndexes"][0]["ProvisionedThroughput"] = {'ReadCapacityUnits': 5, 'WriteCapacityUnits': 5}

                dynamodb.create_table(**kwargs)
                logger.info(f"Created table: {self.watchlist_table_name}")
            except ClientError as e:
                if e.response.get('Error', {}).get('Code') != 'ResourceInUseException':
                    raise

        # 3. Sentrix-alerts table
        if self.alerts_table_name not in existing:
            try:
                kwargs = {
                    "TableName": self.alerts_table_name,
                    "KeySchema": [
                        {'AttributeName': 'alert_id',  'KeyType': 'HASH'},
                        {'AttributeName': 'timestamp', 'KeyType': 'RANGE'},
                    ],
                    "AttributeDefinitions": [
                        {'AttributeName': 'alert_id',  'AttributeType': 'S'},
                        {'AttributeName': 'timestamp', 'AttributeType': 'S'},
                    ]
                }
                if billing_mode == 'PAY_PER_REQUEST':
                    kwargs["BillingMode"] = 'PAY_PER_REQUEST'
                else:
                    kwargs["ProvisionedThroughput"] = {'ReadCapacityUnits': 5, 'WriteCapacityUnits': 5}

                dynamodb.create_table(**kwargs)
                logger.info(f"Created table: {self.alerts_table_name}")
            except ClientError as e:
                if e.response.get('Error', {}).get('Code') != 'ResourceInUseException':
                    raise

        # 4. sentrix-vehicles table
        if self.vehicles_table_name not in existing:
            try:
                kwargs = {
                    "TableName": self.vehicles_table_name,
                    "KeySchema": [
                        {'AttributeName': 'vehicle_id', 'KeyType': 'HASH'},
                        {'AttributeName': 'timestamp',  'KeyType': 'RANGE'},
                    ],
                    "AttributeDefinitions": [
                        {'AttributeName': 'vehicle_id', 'AttributeType': 'S'},
                        {'AttributeName': 'timestamp',  'AttributeType': 'S'},
                    ]
                }
                if billing_mode == 'PAY_PER_REQUEST':
                    kwargs["BillingMode"] = 'PAY_PER_REQUEST'
                else:
                    kwargs["ProvisionedThroughput"] = {'ReadCapacityUnits': 5, 'WriteCapacityUnits': 5}

                dynamodb.create_table(**kwargs)
                logger.info(f"Created table: {self.vehicles_table_name}")
            except ClientError as e:
                if e.response.get('Error', {}).get('Code') != 'ResourceInUseException':
                    raise

        # 5./6. Multi-camera observation and movement-event tables
        self._ensure_multicam_tables(dynamodb, existing, billing_mode)

        logger.info("All DynamoDB tables verified/created successfully")

    def _ensure_multicam_tables(self, dynamodb, existing, billing_mode):
        """Create the multi-camera tables. Additive: existing tables are never altered."""
        def throughput():
            return {'ReadCapacityUnits': 5, 'WriteCapacityUnits': 5}

        def gsi(name, hash_key):
            index = {
                'IndexName': name,
                'KeySchema': [
                    {'AttributeName': hash_key,    'KeyType': 'HASH'},
                    {'AttributeName': 'timestamp', 'KeyType': 'RANGE'},
                ],
                'Projection': {'ProjectionType': 'ALL'},
            }
            if billing_mode != 'PAY_PER_REQUEST':
                index['ProvisionedThroughput'] = throughput()
            return index

        specs = [
            # Observations: history lookups by plate and by persistent vehicle identity.
            (self.observations_table_name, 'observation_id',
             [('PlateIndex', 'plate_norm'), ('VehicleIndex', 'vehicle_id')]),
            # Entry / exit / zone-crossing events.
            (self.events_table_name, 'event_id', [('VehicleIndex', 'vehicle_id')]),
        ]
        for table_name, hash_key, indexes in specs:
            if table_name in existing:
                continue
            attrs = {hash_key, 'timestamp'} | {key for _, key in indexes}
            kwargs: Dict[str, Any] = {
                "TableName": table_name,
                "KeySchema": [{'AttributeName': hash_key, 'KeyType': 'HASH'}],
                "AttributeDefinitions": [{'AttributeName': a, 'AttributeType': 'S'} for a in sorted(attrs)],
                "GlobalSecondaryIndexes": [gsi(name, key) for name, key in indexes],
            }
            if billing_mode == 'PAY_PER_REQUEST':
                kwargs["BillingMode"] = 'PAY_PER_REQUEST'
            else:
                kwargs["ProvisionedThroughput"] = throughput()
            try:
                dynamodb.create_table(**kwargs)
                logger.info(f"Created table: {table_name}")
            except ClientError as e:
                if e.response.get('Error', {}).get('Code') != 'ResourceInUseException':
                    raise

    # ------------------------------------------------------------------
    # Data Operations: Detections
    # ------------------------------------------------------------------

    def save_detection(self, data: Dict[str, Any]) -> str:
        """
        Save a detection record to AWS Cloud DynamoDB (or active endpoint).
        Returns assigned detection_id.
        """
        if 'detection_id' not in data or not data['detection_id']:
            data['detection_id'] = str(uuid.uuid4())

        online = self.is_online()
        data['synced'] = "true" if (online and self.database_mode != "local") else "false"

        item = self._serialise(data)

        try:
            dynamodb = self._get_active_dynamodb()
            if dynamodb:
                table = dynamodb.Table(self.detections_table_name)
                table.put_item(Item=item)
                logger.debug(f"Saved detection {data['detection_id']} to DynamoDB ({'cloud' if online else 'local'})")
                if self._buffer and online and self.cloud_dynamodb:
                    try:
                        self.sync_to_cloud()
                    except Exception:
                        pass
            else:
                raise RuntimeError("No DynamoDB resource available")
        except Exception as e:
            logger.error(f"Error saving detection to DynamoDB: {e}")
            if len(self._buffer) >= self._buffer_max_size:
                self._buffer.pop(0)
            self._buffer.append(data.copy())

        return data['detection_id']

    def get_recent_detections(self, limit: Optional[int] = 100) -> List[Dict[str, Any]]:
        """Return the most recent detection records from the active database (all of them when
        `limit` is None). The whole table is read: a Scan has no order, so stopping early would
        not return the newest records."""
        try:
            dynamodb = self._get_active_dynamodb()
            if dynamodb:
                table = dynamodb.Table(self.detections_table_name)
                items = []
                scan_kwargs = {}
                while True:
                    response = table.scan(**scan_kwargs)
                    items.extend(response.get('Items', []))
                    if 'LastEvaluatedKey' in response:
                        scan_kwargs['ExclusiveStartKey'] = response['LastEvaluatedKey']
                    else:
                        break

                items_by_id = {}
                for d in items:
                    did = d.get('detection_id')
                    if did:
                        items_by_id[did] = dict(d)

                # Merge observations from Sentrix-observations table if present
                if self.observations_table_name:
                    try:
                        obs_table = dynamodb.Table(self.observations_table_name)
                        obs_items = []
                        obs_kwargs = {}
                        while True:
                            obs_resp = obs_table.scan(**obs_kwargs)
                            obs_items.extend(obs_resp.get('Items', []))
                            if 'LastEvaluatedKey' in obs_resp:
                                obs_kwargs['ExclusiveStartKey'] = obs_resp['LastEvaluatedKey']
                            else:
                                break

                        for o in obs_items:
                            did = o.get('observation_id')
                            if not did or did in items_by_id:
                                continue
                            plate = o.get('plate_display') or o.get('plate_norm')
                            if not plate and o.get('plate_raw'):
                                plate = f"{o.get('plate_raw')} ?"
                            items_by_id[did] = {
                                'detection_id': did,
                                'timestamp': o.get('timestamp'),
                                'plate_number': plate or 'No plate',
                                'plate_confidence': float(o.get('ocr_confidence') or 0.0),
                                'vehicle_type': (o.get('vehicle_type') or 'Car').capitalize(),
                                'vehicle_confidence': float(o.get('detection_confidence') or 0.0),
                                'color': o.get('color') or 'Unknown',
                                'make': o.get('make') or 'Unknown',
                                'model': o.get('model') or 'Unknown',
                                'camera_source': o.get('camera_name') or o.get('camera_id') or 'Camera',
                                'camera_id': o.get('camera_id'),
                                'vehicle_id': o.get('vehicle_id'),
                                'synced': 'true',
                                'watchlist_hit': bool(o.get('watchlist_hit', False)),
                                'is_demo': False
                            }
                    except Exception as e:
                        logger.debug(f"Could not merge observations in get_recent_detections: {e}")

                # Include any pending items in local buffer
                for b in self._buffer:
                    did = b.get('detection_id')
                    if did and did not in items_by_id:
                        items_by_id[did] = dict(b)

                all_items = list(items_by_id.values())
                all_items.sort(key=lambda x: str(x.get('timestamp', '')), reverse=True)
                return all_items[:limit] if limit else all_items
        except Exception as e:
            logger.error(f"Error getting recent detections: {e}")

        buffered = list(reversed(self._buffer))
        return buffered[:limit] if limit else buffered

    def delete_detection(self, detection_id: str, timestamp: Optional[str] = None) -> bool:
        """
        Delete a detection record by detection_id (and optional timestamp).
        Also deletes corresponding observation from observations table if present.
        """
        deleted = False
        try:
            dynamodb = self._get_active_dynamodb()
            if dynamodb:
                table = dynamodb.Table(self.detections_table_name)
                # If timestamp range key not supplied, find it first
                if not timestamp:
                    try:
                        from boto3.dynamodb.conditions import Attr
                        res = table.scan(
                            FilterExpression=Attr('detection_id').eq(detection_id),
                            Limit=5
                        )
                        items = res.get('Items', [])
                        if items:
                            timestamp = items[0].get('timestamp')
                    except Exception as e:
                        logger.debug(f"Could not scan for detection timestamp: {e}")

                old = {}
                if timestamp:
                    old = table.delete_item(Key={'detection_id': detection_id, 'timestamp': timestamp},
                                            ReturnValues='ALL_OLD').get('Attributes') or {}
                    deleted = True
                    logger.info(f"Deleted detection {detection_id} (timestamp: {timestamp})")
                else:
                    try:
                        old = table.delete_item(Key={'detection_id': detection_id},
                                                ReturnValues='ALL_OLD').get('Attributes') or {}
                        deleted = True
                    except Exception as e:
                        logger.warning(f"Could not delete with single key: {e}")
                if old.get('snapshot_key'):
                    self.delete_snapshot(old.get('snapshot_bucket') or self.s3_bucket, old['snapshot_key'])

                # Clean from observations table if applicable
                try:
                    obs_table = dynamodb.Table(self.observations_table_name)
                    obs_table.delete_item(Key={'observation_id': detection_id})
                except Exception:
                    pass
        except Exception as e:
            logger.error(f"Error deleting detection {detection_id}: {e}")

        # Also purge from local in-memory buffer
        self._buffer = [b for b in self._buffer if b.get('detection_id') != detection_id]
        return deleted

    # ------------------------------------------------------------------
    # Vehicle snapshots (S3)
    # ------------------------------------------------------------------

    def _s3_client(self):
        if self._s3 is None:
            self._s3 = self._get_session().client('s3', region_name=self.region)
        return self._s3

    def _ensure_bucket(self) -> str:
        """The snapshot bucket, created private on first use. Returns its name."""
        with self._s3_lock:
            if self._bucket_ready:
                return self.s3_bucket
            s3 = self._s3_client()
            for attempt in range(2):
                try:
                    s3.head_bucket(Bucket=self.s3_bucket)
                    self._bucket_ready = True
                    return self.s3_bucket
                except ClientError as e:
                    code = str(e.response.get('Error', {}).get('Code', ''))
                    if code in ('403', 'AccessDenied', 'Forbidden') and attempt == 0:
                        # The name belongs to another AWS account: use one only this account can own.
                        self._use_account_bucket_name()
                        continue
                    if code not in ('404', 'NoSuchBucket', 'NotFound'):
                        raise
                try:
                    kwargs = {'Bucket': self.s3_bucket}
                    if self.region != 'us-east-1':
                        kwargs['CreateBucketConfiguration'] = {'LocationConstraint': self.region}
                    s3.create_bucket(**kwargs)
                except ClientError as e:
                    if e.response.get('Error', {}).get('Code') == 'BucketAlreadyExists' and attempt == 0:
                        self._use_account_bucket_name()
                        continue
                    if e.response.get('Error', {}).get('Code') != 'BucketAlreadyOwnedByYou':
                        raise
                # Snapshots show number plates: never public, encrypted at rest.
                s3.put_public_access_block(Bucket=self.s3_bucket, PublicAccessBlockConfiguration={
                    'BlockPublicAcls': True, 'IgnorePublicAcls': True,
                    'BlockPublicPolicy': True, 'RestrictPublicBuckets': True})
                logger.info(f"Created private snapshot bucket {self.s3_bucket}")
                self._bucket_ready = True
                return self.s3_bucket
            raise RuntimeError(f"No usable snapshot bucket ({self.s3_bucket})")

    def _use_account_bucket_name(self) -> None:
        account = self._get_session().client('sts', region_name=self.region).get_caller_identity()['Account']
        if not self.s3_bucket.endswith(account):
            self.s3_bucket = f"{self.s3_bucket}-{account}"

    def upload_snapshot(self, detection_id: str, data: bytes, timestamp: str = "") -> Tuple[str, str]:
        """Store one vehicle snapshot (JPEG). Returns (bucket, key); raises on failure."""
        bucket = self._ensure_bucket()
        day = (timestamp or time.strftime('%Y-%m-%d'))[:10].replace('-', '/')
        key = f"snapshots/{day}/{detection_id}.jpg"
        self._s3_client().put_object(Bucket=bucket, Key=key, Body=data, ContentType='image/jpeg',
                                     ServerSideEncryption='AES256')
        return bucket, key

    def attach_snapshot(self, detection_id: str, timestamp: str, bucket: str, key: str) -> None:
        """Point an existing detection record at its uploaded snapshot."""
        table = self._require_dynamodb().Table(self.detections_table_name)
        table.update_item(Key={'detection_id': detection_id, 'timestamp': timestamp},
                          UpdateExpression='SET snapshot_bucket = :b, snapshot_key = :k',
                          ExpressionAttributeValues={':b': bucket, ':k': key},
                          ConditionExpression='attribute_exists(detection_id)')

    def get_snapshot(self, bucket: str, key: str) -> Optional[bytes]:
        try:
            return self._s3_client().get_object(Bucket=bucket or self.s3_bucket, Key=key)['Body'].read()
        except Exception as e:
            logger.debug(f"Snapshot {key} unavailable: {e}")
            return None

    def delete_snapshot(self, bucket: str, key: str) -> None:
        try:
            self._s3_client().delete_object(Bucket=bucket or self.s3_bucket, Key=key)
        except Exception as e:
            logger.debug(f"Could not delete snapshot {key}: {e}")

    def search_detections(self, query: str) -> List[Dict[str, Any]]:
        """Search detection records by plate number (case-insensitive)."""
        q = query.strip().upper()
        try:
            from boto3.dynamodb.conditions import Key
            dynamodb = self._get_active_dynamodb()
            if dynamodb:
                table = dynamodb.Table(self.detections_table_name)
                response = table.query(
                    IndexName='PlateIndex',
                    KeyConditionExpression=Key('plate_number').eq(q)
                )
                items = response.get('Items', [])
                if items:
                    return items
        except Exception as e:
            logger.error(f"Error searching detections in PlateIndex: {e}")

        # Fallback to in-memory buffer scan
        return [d for d in self._buffer if str(d.get('plate_number', '')).upper() == q]

    # ------------------------------------------------------------------
    # Data Operations: Multi-camera observations & movement events
    # ------------------------------------------------------------------

    def _put_multicam_item(self, table_name: str, item: Dict[str, Any]) -> None:
        """Write one mirrored record. Raises on failure so the caller can retry later."""
        dynamodb = self._get_active_dynamodb()
        if not dynamodb:
            raise RuntimeError("No DynamoDB resource available")
        # Index key attributes must not be empty strings; drop them so the index stays sparse.
        cleaned = {k: v for k, v in item.items() if v != ""}
        dynamodb.Table(table_name).put_item(Item=self._serialise(cleaned))

    def save_observation(self, observation: Dict[str, Any]) -> str:
        """Mirror a multi-camera vehicle observation (keyed by observation_id)."""
        if not observation.get('observation_id') or not observation.get('timestamp'):
            raise ValueError("observation_id and timestamp are required")
        self._put_multicam_item(self.observations_table_name, observation)
        return observation['observation_id']

    def save_movement_event(self, event: Dict[str, Any]) -> str:
        """Mirror an entry / exit / zone-crossing event (keyed by event_id)."""
        if not event.get('event_id') or not event.get('timestamp'):
            raise ValueError("event_id and timestamp are required")
        self._put_multicam_item(self.events_table_name, event)
        return event['event_id']

    def _query_multicam_index(self, table_name: str, index: str, key: str, value: str,
                              limit: int) -> List[Dict[str, Any]]:
        try:
            from boto3.dynamodb.conditions import Key
            dynamodb = self._get_active_dynamodb()
            if dynamodb:
                response = dynamodb.Table(table_name).query(
                    IndexName=index, KeyConditionExpression=Key(key).eq(value),
                    ScanIndexForward=True, Limit=limit)
                return response.get('Items', [])
        except Exception as e:
            logger.error(f"Error querying {table_name}.{index}: {e}")
        return []

    def query_observations_by_plate(self, plate_norm: str, limit: int = 500) -> List[Dict[str, Any]]:
        """Chronological observations for a normalised plate (letters and digits only)."""
        plate_norm = ''.join(c for c in str(plate_norm).upper() if c.isalnum())
        return self._query_multicam_index(self.observations_table_name, 'PlateIndex',
                                          'plate_norm', plate_norm, limit)

    def query_observations_by_vehicle(self, vehicle_id: str, limit: int = 500) -> List[Dict[str, Any]]:
        """Chronological observations for a persistent vehicle identity."""
        return self._query_multicam_index(self.observations_table_name, 'VehicleIndex',
                                          'vehicle_id', vehicle_id, limit)

    def query_events_by_vehicle(self, vehicle_id: str, limit: int = 500) -> List[Dict[str, Any]]:
        return self._query_multicam_index(self.events_table_name, 'VehicleIndex',
                                          'vehicle_id', vehicle_id, limit)

    # ------------------------------------------------------------------
    # Data Operations: Watchlist
    # ------------------------------------------------------------------

    def get_watchlist(self) -> List[Dict[str, Any]]:
        """Return all watchlist entries."""
        try:
            dynamodb = self._get_active_dynamodb()
            if dynamodb:
                table = dynamodb.Table(self.watchlist_table_name)
                response = table.scan()
                return response.get('Items', [])
        except Exception as e:
            logger.error(f"Error getting watchlist: {e}")
        return []

    def save_watchlist_entry(self, entry: Dict[str, Any]) -> str:
        """Sanitize and save a watchlist entry. Returns entry_id."""
        if 'entry_id' not in entry or not entry['entry_id']:
            entry['entry_id'] = str(uuid.uuid4())

        if 'plate_number' in entry:
            plate = ''.join(c for c in str(entry['plate_number']).upper() if c.isalnum())[:12]
            entry['plate_number'] = plate

        from datetime import datetime, timezone
        entry.setdefault('created_at', datetime.now(timezone.utc).isoformat())

        try:
            dynamodb = self._get_active_dynamodb()
            if dynamodb:
                table = dynamodb.Table(self.watchlist_table_name)
                table.put_item(Item=self._serialise(entry))
                logger.info(f"Saved watchlist entry {entry['entry_id']}")
        except Exception as e:
            logger.error(f"Error saving watchlist entry: {e}")

        return entry['entry_id']

    def delete_watchlist_entry(self, entry_id: str):
        """Delete a watchlist entry by entry_id."""
        try:
            dynamodb = self._get_active_dynamodb()
            if dynamodb:
                table = dynamodb.Table(self.watchlist_table_name)
                table.delete_item(Key={'entry_id': entry_id})
                logger.info(f"Deleted watchlist entry {entry_id}")
        except Exception as e:
            logger.error(f"Error deleting watchlist entry: {e}")

    # ------------------------------------------------------------------
    # Data Operations: Alerts
    # ------------------------------------------------------------------

    def save_alert(self, detection_id: str, alert_type: str, message: str) -> str:
        """Create and save an alert record. Returns alert_id."""
        from datetime import datetime, timezone

        alert_id = str(uuid.uuid4())
        record = {
            'alert_id':     alert_id,
            'timestamp':    datetime.now(timezone.utc).isoformat(),
            'detection_id': detection_id,
            'alert_type':   alert_type,
            'severity':     'high' if alert_type == 'watchlist_hit' else 'medium',
            'message':      message,
            'is_resolved':  False,
            'synced':       self.is_online(),
        }
        try:
            dynamodb = self._get_active_dynamodb()
            if dynamodb:
                table = dynamodb.Table(self.alerts_table_name)
                table.put_item(Item=self._serialise(record))
                logger.debug(f"Saved alert {alert_id}")
        except Exception as e:
            logger.error(f"Error saving alert: {e}")

        return alert_id

    # ------------------------------------------------------------------
    # Strict variants (used by the web dashboard)
    #
    # The methods above hide failures (they log and return an empty result), which
    # is right for the detection loop but makes "database unavailable" look like
    # "no data". These read and write the same tables but raise on failure so a
    # caller can report the problem. They do not change the methods above.
    # ------------------------------------------------------------------

    def _require_dynamodb(self):
        dynamodb = self._get_active_dynamodb()
        if not dynamodb:
            raise RuntimeError("No DynamoDB endpoint is reachable")
        return dynamodb

    def get_recent_detections_strict(self, limit: int = 100) -> List[Dict[str, Any]]:
        """Like get_recent_detections(), but raises when the database cannot be read."""
        self._require_dynamodb()
        return self.get_recent_detections(limit=limit)

    def get_watchlist_strict(self) -> List[Dict[str, Any]]:
        """Like get_watchlist(), but raises when the database cannot be read."""
        table = self._require_dynamodb().Table(self.watchlist_table_name)
        return table.scan().get('Items', [])

    def save_watchlist_entry_strict(self, entry: Dict[str, Any]) -> str:
        """Like save_watchlist_entry() (same sanitising), but raises when the write fails."""
        if 'entry_id' not in entry or not entry['entry_id']:
            entry['entry_id'] = str(uuid.uuid4())
        if 'plate_number' in entry:
            entry['plate_number'] = ''.join(c for c in str(entry['plate_number']).upper() if c.isalnum())[:12]
        from datetime import datetime, timezone
        entry.setdefault('created_at', datetime.now(timezone.utc).isoformat())
        table = self._require_dynamodb().Table(self.watchlist_table_name)
        table.put_item(Item=self._serialise(entry))
        logger.info(f"Saved watchlist entry {entry['entry_id']}")
        return entry['entry_id']

    def delete_watchlist_entry_strict(self, entry_id: str) -> None:
        """Like delete_watchlist_entry(), but raises when the delete fails."""
        table = self._require_dynamodb().Table(self.watchlist_table_name)
        table.delete_item(Key={'entry_id': entry_id})
        logger.info(f"Deleted watchlist entry {entry_id}")

    # ------------------------------------------------------------------
    # Sync to Cloud
    # ------------------------------------------------------------------

    def sync_to_cloud(self) -> Tuple[int, int]:
        """
        Sync unsynced records from local database or in-memory buffer to AWS Cloud DynamoDB.
        Returns (synced_count, failed_count).
        """
        if not self.is_online() or not self.cloud_dynamodb:
            logger.warning("Cannot sync: Offline or Cloud DynamoDB not configured")
            return (0, 0)

        synced_count = 0
        failed_count = 0

        # 1. Sync in-memory buffer
        if self._buffer:
            cloud_table = self.cloud_dynamodb.Table(self.detections_table_name)
            to_remove = []
            for item in list(self._buffer):
                try:
                    item['synced'] = 'true'
                    cloud_table.put_item(Item=self._serialise(item))
                    synced_count += 1
                    to_remove.append(item)
                except Exception as e:
                    logger.error(f"Failed to sync buffered item: {e}")
                    failed_count += 1
            for item in to_remove:
                if item in self._buffer:
                    self._buffer.remove(item)

        # 2. Sync local DynamoDB table if available
        if self.local_dynamodb:
            try:
                from boto3.dynamodb.conditions import Attr
                local_table = self.local_dynamodb.Table(self.detections_table_name)
                cloud_table = self.cloud_dynamodb.Table(self.detections_table_name)

                response = local_table.scan(
                    FilterExpression=Attr('synced').eq('false')
                )
                unsynced = response.get('Items', [])

                for i in range(0, len(unsynced), 25):
                    batch = unsynced[i:i + 25]
                    try:
                        with cloud_table.batch_writer() as bw:
                            for item in batch:
                                item_copy = dict(item)
                                item_copy['synced'] = 'true'
                                bw.put_item(Item=self._serialise(item_copy))

                        for item in batch:
                            local_table.update_item(
                                Key={'detection_id': item['detection_id'], 'timestamp': item['timestamp']},
                                UpdateExpression='SET synced = :t',
                                ExpressionAttributeValues={':t': 'true'}
                            )
                        synced_count += len(batch)
                    except Exception as e:
                        logger.error(f"Batch sync error: {e}")
                        failed_count += len(batch)

            except Exception as e:
                logger.debug(f"Local table sync skipped/errored: {e}")

        logger.info(f"Sync complete: {synced_count} records synced, {failed_count} failed")
        return (synced_count, failed_count)

    # ------------------------------------------------------------------
    # Export CSV
    # ------------------------------------------------------------------

    def export_csv(self, file_path: str) -> bool:
        """Export detection records to CSV."""
        try:
            detections = self.get_recent_detections(limit=10000)
            if not detections:
                return False

            with open(file_path, 'w', newline='', encoding='utf-8') as csvfile:
                fieldnames = ['timestamp', 'detection_id', 'plate_number', 'vehicle_type',
                              'color', 'make', 'model', 'vehicle_confidence', 'plate_confidence',
                              'camera_source', 'synced']
                writer = csv.DictWriter(csvfile, fieldnames=fieldnames, extrasaction='ignore')
                writer.writeheader()
                for detection in detections:
                    writer.writerow(detection)
            return True
        except Exception as e:
            logger.error(f"Error exporting CSV: {e}")
            return False

    # ------------------------------------------------------------------
    # Serialization Helper
    # ------------------------------------------------------------------

    @staticmethod
    def _serialise(data: dict) -> dict:
        """
        Convert python dictionary to DynamoDB-safe format:
        - Strips None values
        - Converts float NaN/Inf to None
        - Converts floats to Decimal for DynamoDB compliance
        """
        def _clean(v):
            if v is None:
                return None
            if isinstance(v, float):
                if math.isnan(v) or math.isinf(v):
                    return None
                return Decimal(str(round(v, 6)))
            if isinstance(v, dict):
                return {k: _clean(val) for k, val in v.items() if _clean(val) is not None}
            if isinstance(v, list):
                return [_clean(i) for i in v if _clean(i) is not None]
            return v

        return {k: _clean(val) for k, val in data.items() if _clean(val) is not None}