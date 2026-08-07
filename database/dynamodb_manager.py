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
        
        # Initialize boto3 resources
        self._init_clients()
        
        logger.info(f"DynamoDB Manager initialized (region: {region}, local: {local_endpoint})")
    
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
    
    def ensure_tables_exist(self):
        """
        Create all required DynamoDB tables if they don't exist.
        
        This is a placeholder implementation. In the full version, this would
        create the actual table schemas with proper indices.
        """
        try:
            dynamodb = self._get_active_dynamodb()
            if not dynamodb:
                logger.warning("No DynamoDB client available")
                return
            
            # In a real implementation, we would create tables here
            logger.info("Table creation placeholder - tables would be created here")
            
        except Exception as e:
            logger.error(f"Error ensuring tables exist: {e}")
            # In the full implementation, this would trigger retry logic
    
    def save_detection(self, data: Dict[str, Any]) -> str:
        """
        Save a detection record to the database.
        
        Args:
            data: Detection data dict
            
        Returns:
            The assigned detection_id
        """
        # Assign UUID if not present
        if 'detection_id' not in data or not data['detection_id']:
            data['detection_id'] = str(uuid.uuid4())
        
        # Set sync status
        data['synced'] = self.is_online()
        
        try:
            # This is a placeholder - real implementation would save to DynamoDB
            logger.info(f"Saving detection {data['detection_id']} (placeholder)")
            
            # Add to buffer if local DB is not available
            if not self.is_online():
                if len(self._buffer) >= self._buffer_max_size:
                    self._buffer.pop(0)  # Remove oldest
                self._buffer.append(data.copy())
            
            return data['detection_id']
            
        except Exception as e:
            logger.error(f"Error saving detection: {e}")
            # Add to buffer as fallback
            if len(self._buffer) < self._buffer_max_size:
                self._buffer.append(data.copy())
            return data['detection_id']
    
    def get_recent_detections(self, limit: int = 100) -> List[Dict[str, Any]]:
        """
        Get recent detection records.
        
        Args:
            limit: Maximum number of records to return
            
        Returns:
            List of detection records
        """
        try:
            # Placeholder implementation
            logger.debug(f"Getting recent detections (limit: {limit}) - placeholder")
            
            # Return buffered items for now
            return self._buffer[-limit:] if self._buffer else []
            
        except Exception as e:
            logger.error(f"Error getting recent detections: {e}")
            return []
    
    def search_detections(self, query: str) -> List[Dict[str, Any]]:
        """
        Search detection records by plate number.
        
        Args:
            query: Plate number to search for
            
        Returns:
            List of matching detection records
        """
        try:
            # Placeholder implementation
            query_upper = query.upper()
            matches = [
                item for item in self._buffer 
                if item.get('plate_number', '').upper() == query_upper
            ]
            logger.debug(f"Search for '{query}' found {len(matches)} results (placeholder)")
            return matches
            
        except Exception as e:
            logger.error(f"Error searching detections: {e}")
            return []
    
    def get_watchlist(self) -> List[Dict[str, Any]]:
        """
        Get all watchlist entries.
        
        Returns:
            List of WatchlistEntry dicts
        """
        try:
            # Placeholder implementation
            logger.debug("Getting watchlist - placeholder")
            return []
            
        except Exception as e:
            logger.error(f"Error getting watchlist: {e}")
            return []
    
    def save_watchlist_entry(self, entry: Dict[str, Any]) -> str:
        """
        Save a watchlist entry.
        
        Args:
            entry: WatchlistEntry dict
            
        Returns:
            The assigned entry_id
        """
        try:
            if 'entry_id' not in entry:
                entry['entry_id'] = str(uuid.uuid4())
            
            # Sanitize plate number
            if 'plate_number' in entry:
                plate = entry['plate_number'].upper()
                # Remove non-alphanumeric and limit length
                plate = ''.join(c for c in plate if c.isalnum())[:12]
                entry['plate_number'] = plate
            
            logger.info(f"Saving watchlist entry {entry['entry_id']} - placeholder")
            return entry['entry_id']
            
        except Exception as e:
            logger.error(f"Error saving watchlist entry: {e}")
            return entry.get('entry_id', str(uuid.uuid4()))
    
    def delete_watchlist_entry(self, entry_id: str):
        """
        Delete a watchlist entry.
        
        Args:
            entry_id: ID of the entry to delete
        """
        try:
            logger.info(f"Deleting watchlist entry {entry_id} - placeholder")
            
        except Exception as e:
            logger.error(f"Error deleting watchlist entry: {e}")
    
    def save_alert(self, detection_id: str, alert_type: str, message: str) -> str:
        """
        Save an alert record.
        
        Args:
            detection_id: ID of the associated detection
            alert_type: Type of alert (e.g., "watchlist_hit")
            message: Alert message
            
        Returns:
            The assigned alert_id
        """
        try:
            alert_id = str(uuid.uuid4())
            logger.info(f"Saving alert {alert_id} for detection {detection_id} - placeholder")
            return alert_id
            
        except Exception as e:
            logger.error(f"Error saving alert: {e}")
            return str(uuid.uuid4())
    
    def sync_to_cloud(self) -> Tuple[int, int]:
        """
        Sync unsynced records from local to cloud DynamoDB.
        
        Returns:
            Tuple of (synced_count, failed_count)
        """
        if not self.is_online():
            logger.warning("Cannot sync: offline")
            return (0, 0)
        
        try:
            # Placeholder implementation
            synced_count = len([item for item in self._buffer if not item.get('synced', True)])
            failed_count = 0
            
            logger.info(f"Sync placeholder: {synced_count} records would be synced")
            
            # Mark buffer items as synced
            for item in self._buffer:
                item['synced'] = True
            
            return (synced_count, failed_count)
            
        except Exception as e:
            logger.error(f"Error during sync: {e}")
            return (0, len(self._buffer))
    
    def export_csv(self, file_path: str) -> bool:
        """
        Export all detection records to CSV.
        
        Args:
            file_path: Path to save the CSV file
            
        Returns:
            True if successful, False otherwise
        """
        try:
            detections = self.get_recent_detections(limit=10000)  # Get all
            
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