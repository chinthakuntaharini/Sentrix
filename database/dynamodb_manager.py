"""
DynamoDB Manager for Sentrix Desktop Application

Provides database abstraction for both DynamoDB Local (offline) and AWS DynamoDB (online).
Handles automatic detection of connectivity and seamless switching between endpoints.
"""

import logging
import socket
import time
import uuid
from typing import List, Dict, Any, Optional, Tuple
import boto3
from botocore.exceptions import ClientError, EndpointConnectionError
import csv

logger = logging.getLogger(__name__)

class DynamoDBManager:
    """
    Database manager that automatically switches between DynamoDB Local and AWS DynamoDB
    based on internet connectivity.
    """
    
    def __init__(self, region: str = "us-east-1", local_endpoint: str = "http://localhost:8000"):
        self.region = region
        self.local_endpoint = local_endpoint
        self._last_connectivity_check = 0
        self._connectivity_cache_duration = 5  # seconds
        self._is_online_cached = False

        # In-memory buffer for when DynamoDB Local is unreachable
        self._buffer = []
        self._buffer_max_size = 100

        # Table names
        self.detections_table_name = "Sentrix-detections"
        self.watchlist_table_name = "Sentrix-watchlist"
        self.alerts_table_name = "Sentrix-alerts"

        # Token refresh callback — set by SentrixApp after login
        # Signature: () -> dict | None   (returns fresh AuthTokens or None on failure)
        self._token_refresh_callback = None

        # Initialize boto3 resources
        self._init_clients()

        logger.info(f"DynamoDB Manager initialized (region: {region}, local: {local_endpoint})")

    def set_token_refresh_callback(self, callback) -> None:
        """
        Register a callable that will be invoked when an AWS call returns
        ExpiredTokenException.  The callback should return fresh AuthTokens
        or None if refresh fails (triggering session expiry).
        """
        self._token_refresh_callback = callback
    
    def _init_clients(self):
        """Initialize boto3 DynamoDB clients for both local and cloud."""
        try:
            # Cloud client
            self.cloud_dynamodb = boto3.resource('dynamodb', region_name=self.region)
            
            # Local client
            self.local_dynamodb = boto3.resource(
                'dynamodb',
                region_name=self.region,
                endpoint_url=self.local_endpoint
            )
            
            logger.info("DynamoDB clients initialized")
            
        except Exception as e:
            logger.error(f"Failed to initialize DynamoDB clients: {e}")
            # Create placeholder clients
            self.cloud_dynamodb = None
            self.local_dynamodb = None
    
    def is_online(self) -> bool:
        """
        Check if the machine has internet access to AWS DynamoDB.
        
        Uses caching to avoid excessive DNS/network calls.
        
        Returns:
            True if online, False if offline
        """
        current_time = time.time()
        
        # Return cached result if within cache duration
        if current_time - self._last_connectivity_check < self._connectivity_cache_duration:
            return self._is_online_cached
        
        try:
            # Try to connect to AWS DynamoDB endpoint
            host = f"dynamodb.{self.region}.amazonaws.com"
            socket.create_connection((host, 443), timeout=1).close()
            self._is_online_cached = True
            
        except (socket.error, socket.timeout):
            self._is_online_cached = False
        
        self._last_connectivity_check = current_time
        logger.debug(f"Connectivity check: {'online' if self._is_online_cached else 'offline'}")
        
        return self._is_online_cached
    
    def _get_active_dynamodb(self):
        """Get the active DynamoDB resource based on connectivity."""
        if self.is_online() and self.cloud_dynamodb:
            return self.cloud_dynamodb
        else:
            return self.local_dynamodb

    def _call_with_token_refresh(self, fn):
        """
        Call fn().  If AWS raises ExpiredTokenException, attempt one token
        refresh via the registered callback, reinitialise boto3 clients with
        the new credentials, then retry fn() once.
        """
        try:
            return fn()
        except ClientError as e:
            code = e.response.get('Error', {}).get('Code', '')
            if code in ('ExpiredTokenException', 'ExpiredToken', 'TokenExpiredException'):
                logger.info("AWS token expired — attempting refresh")
                if self._token_refresh_callback:
                    new_tokens = self._token_refresh_callback()
                    if new_tokens:
                        self._init_clients()   # boto3 re-reads env / credential chain
                        return fn()            # one retry
                # Refresh failed or no callback — re-raise so caller knows
            raise
    
    def ensure_tables_exist(self):
        """
        Create all required DynamoDB tables if they don't already exist.
        ResourceInUseException is treated as a no-op.
        """
        try:
            dynamodb = self._get_active_dynamodb()
            if not dynamodb:
                logger.warning("No DynamoDB client available for ensure_tables_exist")
                return

            existing = {t.name for t in dynamodb.tables.all()}

            # ── Sentrix-detections ─────────────────────────────────────
            if self.detections_table_name not in existing:
                try:
                    dynamodb.create_table(
                        TableName=self.detections_table_name,
                        KeySchema=[
                            {'AttributeName': 'detection_id', 'KeyType': 'HASH'},
                            {'AttributeName': 'timestamp',    'KeyType': 'RANGE'},
                        ],
                        AttributeDefinitions=[
                            {'AttributeName': 'detection_id',  'AttributeType': 'S'},
                            {'AttributeName': 'timestamp',     'AttributeType': 'S'},
                            {'AttributeName': 'plate_number',  'AttributeType': 'S'},
                            {'AttributeName': 'synced',        'AttributeType': 'S'},
                        ],
                        GlobalSecondaryIndexes=[
                            {
                                'IndexName': 'PlateIndex',
                                'KeySchema': [
                                    {'AttributeName': 'plate_number', 'KeyType': 'HASH'},
                                    {'AttributeName': 'timestamp',    'KeyType': 'RANGE'},
                                ],
                                'Projection': {'ProjectionType': 'ALL'},
                                'ProvisionedThroughput': {'ReadCapacityUnits': 5, 'WriteCapacityUnits': 5},
                            },
                            {
                                'IndexName': 'SyncIndex',
                                'KeySchema': [
                                    {'AttributeName': 'synced',    'KeyType': 'HASH'},
                                    {'AttributeName': 'timestamp', 'KeyType': 'RANGE'},
                                ],
                                'Projection': {'ProjectionType': 'ALL'},
                                'ProvisionedThroughput': {'ReadCapacityUnits': 5, 'WriteCapacityUnits': 5},
                            },
                        ],
                        ProvisionedThroughput={'ReadCapacityUnits': 5, 'WriteCapacityUnits': 5},
                    )
                    logger.info(f"Created table: {self.detections_table_name}")
                except ClientError as e:
                    if e.response['Error']['Code'] != 'ResourceInUseException':
                        raise

            # ── Sentrix-watchlist ──────────────────────────────────────
            if self.watchlist_table_name not in existing:
                try:
                    dynamodb.create_table(
                        TableName=self.watchlist_table_name,
                        KeySchema=[{'AttributeName': 'entry_id', 'KeyType': 'HASH'}],
                        AttributeDefinitions=[{'AttributeName': 'entry_id', 'AttributeType': 'S'}],
                        ProvisionedThroughput={'ReadCapacityUnits': 5, 'WriteCapacityUnits': 5},
                    )
                    logger.info(f"Created table: {self.watchlist_table_name}")
                except ClientError as e:
                    if e.response['Error']['Code'] != 'ResourceInUseException':
                        raise

            # ── Sentrix-alerts ─────────────────────────────────────────
            if self.alerts_table_name not in existing:
                try:
                    dynamodb.create_table(
                        TableName=self.alerts_table_name,
                        KeySchema=[
                            {'AttributeName': 'alert_id',  'KeyType': 'HASH'},
                            {'AttributeName': 'timestamp', 'KeyType': 'RANGE'},
                        ],
                        AttributeDefinitions=[
                            {'AttributeName': 'alert_id',  'AttributeType': 'S'},
                            {'AttributeName': 'timestamp', 'AttributeType': 'S'},
                        ],
                        ProvisionedThroughput={'ReadCapacityUnits': 5, 'WriteCapacityUnits': 5},
                    )
                    logger.info(f"Created table: {self.alerts_table_name}")
                except ClientError as e:
                    if e.response['Error']['Code'] != 'ResourceInUseException':
                        raise

            logger.info("All DynamoDB tables verified/created")

        except Exception as e:
            logger.error(f"Error ensuring tables exist: {e}")
            raise
    
    def save_detection(self, data: Dict[str, Any]) -> str:
        """
        Save a detection record to the active DynamoDB endpoint.

        Returns the assigned detection_id.
        """
        if 'detection_id' not in data or not data['detection_id']:
            data['detection_id'] = str(uuid.uuid4())

        online = self.is_online()
        data['synced'] = online

        # Serialise — DynamoDB cannot store Python float NaN or native bool via put_item
        item = self._serialise(data)

        try:
            dynamodb = self._get_active_dynamodb()
            if dynamodb:
                table = dynamodb.Table(self.detections_table_name)
                table.put_item(Item=item)
                logger.debug(f"Saved detection {data['detection_id']} ({'cloud' if online else 'local'})")
            else:
                raise RuntimeError("No DynamoDB client")
        except Exception as e:
            logger.error(f"Error saving detection to DynamoDB: {e}")
            # Fall back to in-memory buffer
            if len(self._buffer) >= self._buffer_max_size:
                self._buffer.pop(0)
            self._buffer.append(data.copy())

        return data['detection_id']

    def get_recent_detections(self, limit: int = 100) -> List[Dict[str, Any]]:
        """Return the most recent detection records."""
        try:
            dynamodb = self._get_active_dynamodb()
            if dynamodb:
                table = dynamodb.Table(self.detections_table_name)
                response = table.scan(Limit=limit)
                items = response.get('Items', [])
                # Sort newest first
                items.sort(key=lambda x: x.get('timestamp', ''), reverse=True)
                return items[:limit]
        except Exception as e:
            logger.error(f"Error getting recent detections: {e}")

        # Fallback to buffer
        return list(reversed(self._buffer))[:limit]

    def search_detections(self, query: str) -> List[Dict[str, Any]]:
        """Search detection records by plate number (case-insensitive prefix)."""
        try:
            from boto3.dynamodb.conditions import Key
            dynamodb = self._get_active_dynamodb()
            if dynamodb:
                table = dynamodb.Table(self.detections_table_name)
                response = table.query(
                    IndexName='PlateIndex',
                    KeyConditionExpression=Key('plate_number').eq(query.upper())
                )
                return response.get('Items', [])
        except Exception as e:
            logger.error(f"Error searching detections: {e}")

        # Fallback to buffer
        q = query.upper()
        return [d for d in self._buffer if str(d.get('plate_number', '')).upper() == q]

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
        """Sanitise and save a watchlist entry. Returns entry_id."""
        if 'entry_id' not in entry or not entry['entry_id']:
            entry['entry_id'] = str(uuid.uuid4())

        # Sanitise plate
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
        """Delete a watchlist entry by ID."""
        try:
            dynamodb = self._get_active_dynamodb()
            if dynamodb:
                table = dynamodb.Table(self.watchlist_table_name)
                table.delete_item(Key={'entry_id': entry_id})
                logger.info(f"Deleted watchlist entry {entry_id}")
        except Exception as e:
            logger.error(f"Error deleting watchlist entry: {e}")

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

    def sync_to_cloud(self) -> Tuple[int, int]:
        """
        Sync unsynced local records to AWS DynamoDB.
        Returns (synced_count, failed_count).
        """
        if not self.is_online():
            logger.warning("Cannot sync: offline")
            return (0, 0)

        synced_count = 0
        failed_count = 0

        try:
            local_db = self.local_dynamodb
            cloud_db = self.cloud_dynamodb
            if not local_db or not cloud_db:
                return (0, 0)

            from boto3.dynamodb.conditions import Attr

            local_table = local_db.Table(self.detections_table_name)
            cloud_table = cloud_db.Table(self.detections_table_name)

            response = local_table.scan(
                FilterExpression=Attr('synced').eq(False)
            )
            unsynced = response.get('Items', [])

            # Batch in groups of 25 (DynamoDB BatchWrite limit)
            for i in range(0, len(unsynced), 25):
                batch = unsynced[i:i + 25]
                try:
                    with cloud_table.batch_writer() as bw:
                        for item in batch:
                            bw.put_item(Item=item)

                    # Mark as synced in local table
                    for item in batch:
                        local_table.update_item(
                            Key={
                                'detection_id': item['detection_id'],
                                'timestamp':    item['timestamp'],
                            },
                            UpdateExpression='SET synced = :t',
                            ExpressionAttributeValues={':t': True},
                        )
                    synced_count += len(batch)
                except Exception as e:
                    logger.error(f"Batch sync error: {e}")
                    failed_count += len(batch)

            logger.info(f"Sync complete: {synced_count} synced, {failed_count} failed")

        except Exception as e:
            logger.error(f"sync_to_cloud error: {e}")
            failed_count += 1

        return (synced_count, failed_count)
    
    def export_csv(self, file_path: str) -> bool:
        """Export all detection records to CSV. Returns True on success."""
        try:
            detections = self.get_recent_detections(limit=10000)

            if not detections:
                logger.warning("No detections to export")
                return False

            with open(file_path, 'w', newline='', encoding='utf-8') as csvfile:
                fieldnames = ['timestamp', 'detection_id', 'plate_number', 'vehicle_type',
                              'color', 'make', 'model', 'confidence', 'camera_source']
                writer = csv.DictWriter(csvfile, fieldnames=fieldnames, extrasaction='ignore')
                writer.writeheader()
                for detection in detections:
                    writer.writerow(detection)

            logger.info(f"Exported {len(detections)} detections to {file_path}")
            return True

        except Exception as e:
            logger.error(f"Error exporting CSV: {e}")
            return False

    # ------------------------------------------------------------------
    # Serialisation helper
    # ------------------------------------------------------------------

    @staticmethod
    def _serialise(data: dict) -> dict:
        """
        Convert a dict to a DynamoDB-safe form.
        - Strips None values
        - Converts float NaN/Inf to None (then stripped)
        - Converts float to Decimal for DynamoDB compatibility
        """
        import math
        from decimal import Decimal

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