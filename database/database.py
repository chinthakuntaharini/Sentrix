"""
Database Module for Sentrix surveillance system
"""

import os
import json
import sqlite3
from datetime import datetime, timedelta
from typing import List, Dict, Optional, Any
from pathlib import Path
import threading

# Try to import MongoDB
try:
    from pymongo import MongoClient
    MONGODB_AVAILABLE = True
except ImportError:
    MONGODB_AVAILABLE = False

# Try to import DynamoDB
try:
    import boto3
    from botocore.exceptions import NoCredentialsError, ClientError
    DYNAMODB_AVAILABLE = True
except ImportError:
    DYNAMODB_AVAILABLE = False

class DatabaseManager:
    """Unified database manager supporting multiple backends"""
    
    def __init__(self, db_type: str = 'sqlite', connection_string: str = None):
        """
        Initialize database manager
        
        Args:
            db_type: Type of database ('sqlite', 'mongodb', 'dynamodb')
            connection_string: Database connection string
        """
        self.db_type = db_type.lower()
        self.connection_string = connection_string
        self.lock = threading.Lock()
        
        # Initialize database based on type
        if self.db_type == 'sqlite':
            self._init_sqlite()
        elif self.db_type == 'mongodb' and MONGODB_AVAILABLE:
            self._init_mongodb()
        elif self.db_type == 'dynamodb' and DYNAMODB_AVAILABLE:
            self._init_dynamodb()
        else:
            print(f"Database type {db_type} not available, falling back to SQLite")
            self.db_type = 'sqlite'
            self._init_sqlite()
    
    def _init_sqlite(self):
        """Initialize SQLite database"""
        try:
            # Create database directory
            db_dir = Path(__file__).parent.parent / 'data'
            db_dir.mkdir(exist_ok=True)
            
            self.db_path = db_dir / 'Sentrix.db'
            self.connection = sqlite3.connect(str(self.db_path), check_same_thread=False)
            self.connection.row_factory = sqlite3.Row  # Enable column access by name
            
            self._create_sqlite_tables()
            print(f"SQLite database initialized at {self.db_path}")
            
        except Exception as e:
            print(f"Error initializing SQLite: {e}")
            raise
    
    def _create_sqlite_tables(self):
        """Create SQLite tables"""
        cursor = self.connection.cursor()
        
        # Detections table
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS detections (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                plate_number TEXT,
                color TEXT,
                make TEXT,
                model TEXT,
                vehicle_type TEXT,
                timestamp DATETIME,
                camera_id TEXT,
                image_path TEXT,
                confidence REAL,
                bbox_x1 INTEGER,
                bbox_y1 INTEGER,
                bbox_x2 INTEGER,
                bbox_y2 INTEGER,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP
            )
        ''')
        
        # Alerts table
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS alerts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                detection_id INTEGER,
                alert_type TEXT,
                message TEXT,
                timestamp DATETIME,
                is_resolved BOOLEAN DEFAULT FALSE,
                FOREIGN KEY (detection_id) REFERENCES detections (id)
            )
        ''')
        
        # Camera settings table
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS cameras (
                id TEXT PRIMARY KEY,
                name TEXT,
                source TEXT,
                location TEXT,
                is_active BOOLEAN DEFAULT TRUE,
                settings TEXT,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP
            )
        ''')
        
        # System statistics table
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS statistics (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                date DATE,
                total_detections INTEGER,
                unique_vehicles INTEGER,
                alerts_generated INTEGER,
                uptime_hours REAL
            )
        ''')
        
        # Create indexes for better performance
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_detections_timestamp ON detections(timestamp)')
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_detections_plate ON detections(plate_number)')
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_alerts_timestamp ON alerts(timestamp)')
        
        self.connection.commit()
    
    def _init_mongodb(self):
        """Initialize MongoDB connection"""
        try:
            if not self.connection_string:
                self.connection_string = 'mongodb://localhost:27017/'
            
            self.client = MongoClient(self.connection_string)
            self.db = self.client['Sentrix']
            
            # Collections
            self.detections_collection = self.db['detections']
            self.alerts_collection = self.db['alerts']
            self.cameras_collection = self.db['cameras']
            self.statistics_collection = self.db['statistics']
            
            # Create indexes
            self.detections_collection.create_index([("timestamp", -1)])
            self.detections_collection.create_index([("plate_number", 1)])
            self.alerts_collection.create_index([("timestamp", -1)])
            
            print("MongoDB database initialized")
            
        except Exception as e:
            print(f"Error initializing MongoDB: {e}")
            raise
    
    def _init_dynamodb(self):
        """Initialize DynamoDB connection"""
        try:
            self.dynamodb = boto3.resource('dynamodb', region_name='us-east-1')
            
            # Table names
            self.detections_table_name = 'Sentrix-detections'
            self.alerts_table_name = 'Sentrix-alerts'
            self.cameras_table_name = 'Sentrix-cameras'
            
            # Create tables if they don't exist
            self._create_dynamodb_tables()
            
            print("DynamoDB database initialized")
            
        except (NoCredentialsError, ClientError) as e:
            print(f"Error initializing DynamoDB: {e}")
            raise
    
    def _create_dynamodb_tables(self):
        """Create DynamoDB tables"""
        try:
            # Detections table
            try:
                self.detections_table = self.dynamodb.create_table(
                    TableName=self.detections_table_name,
                    KeySchema=[
                        {'AttributeName': 'id', 'KeyType': 'HASH'},
                        {'AttributeName': 'timestamp', 'KeyType': 'RANGE'}
                    ],
                    AttributeDefinitions=[
                        {'AttributeName': 'id', 'AttributeType': 'S'},
                        {'AttributeName': 'timestamp', 'AttributeType': 'S'}
                    ],
                    BillingMode='PAY_PER_REQUEST'
                )
            except ClientError:
                self.detections_table = self.dynamodb.Table(self.detections_table_name)
            
            # Similar for other tables...
            
        except Exception as e:
            print(f"Error creating DynamoDB tables: {e}")
    
    def save_detection(self, detection_data: Dict[str, Any]) -> Optional[int]:
        """
        Save detection to database
        
        Args:
            detection_data: Detection information dictionary
            
        Returns:
            Detection ID or None if failed
        """
        try:
            with self.lock:
                if self.db_type == 'sqlite':
                    return self._save_detection_sqlite(detection_data)
                elif self.db_type == 'mongodb':
                    return self._save_detection_mongodb(detection_data)
                elif self.db_type == 'dynamodb':
                    return self._save_detection_dynamodb(detection_data)
            
        except Exception as e:
            print(f"Error saving detection: {e}")
            return None
    
    def _save_detection_sqlite(self, data: Dict[str, Any]) -> Optional[int]:
        """Save detection to SQLite"""
        cursor = self.connection.cursor()
        
        # Extract bounding box coordinates
        bbox = data.get('bbox', [0, 0, 0, 0])
        
        cursor.execute('''
            INSERT INTO detections (
                plate_number, color, make, model, vehicle_type,
                timestamp, camera_id, image_path, confidence,
                bbox_x1, bbox_y1, bbox_x2, bbox_y2
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ''', (
            data.get('plate_number'),
            data.get('color'),
            data.get('make'),
            data.get('model'),
            data.get('vehicle_type'),
            data.get('timestamp', datetime.now().isoformat()),
            data.get('camera_id', 'default'),
            data.get('image_path'),
            data.get('confidence', 0.0),
            bbox[0], bbox[1], bbox[2], bbox[3]
        ))
        
        self.connection.commit()
        return cursor.lastrowid
    
    def _save_detection_mongodb(self, data: Dict[str, Any]) -> Optional[str]:
        """Save detection to MongoDB"""
        # Ensure timestamp is datetime object
        if isinstance(data.get('timestamp'), str):
            data['timestamp'] = datetime.fromisoformat(data['timestamp'])
        elif not data.get('timestamp'):
            data['timestamp'] = datetime.now()
        
        result = self.detections_collection.insert_one(data)
        return str(result.inserted_id)
    
    def _save_detection_dynamodb(self, data: Dict[str, Any]) -> Optional[str]:
        """Save detection to DynamoDB"""
        import uuid
        
        detection_id = str(uuid.uuid4())
        timestamp = data.get('timestamp', datetime.now().isoformat())
        
        item = {
            'id': detection_id,
            'timestamp': timestamp,
            **data
        }
        
        self.detections_table.put_item(Item=item)
        return detection_id
    
    def get_recent_detections(self, limit: int = 50, hours: int = 24) -> List[Dict[str, Any]]:
        """
        Get recent detections
        
        Args:
            limit: Maximum number of detections to return
            hours: Number of hours to look back
            
        Returns:
            List of detection records
        """
        try:
            with self.lock:
                if self.db_type == 'sqlite':
                    return self._get_recent_detections_sqlite(limit, hours)
                elif self.db_type == 'mongodb':
                    return self._get_recent_detections_mongodb(limit, hours)
                elif self.db_type == 'dynamodb':
                    return self._get_recent_detections_dynamodb(limit, hours)
            
            return []
            
        except Exception as e:
            print(f"Error getting recent detections: {e}")
            return []
    
    def _get_recent_detections_sqlite(self, limit: int, hours: int) -> List[Dict[str, Any]]:
        """Get recent detections from SQLite"""
        cutoff_time = datetime.now() - timedelta(hours=hours)
        
        cursor = self.connection.cursor()
        cursor.execute('''
            SELECT * FROM detections 
            WHERE timestamp > ? 
            ORDER BY timestamp DESC 
            LIMIT ?
        ''', (cutoff_time.isoformat(), limit))
        
        rows = cursor.fetchall()
        return [dict(row) for row in rows]
    
    def _get_recent_detections_mongodb(self, limit: int, hours: int) -> List[Dict[str, Any]]:
        """Get recent detections from MongoDB"""
        cutoff_time = datetime.now() - timedelta(hours=hours)
        
        cursor = self.detections_collection.find(
            {'timestamp': {'$gte': cutoff_time}}
        ).sort('timestamp', -1).limit(limit)
        
        detections = []
        for doc in cursor:
            doc['id'] = str(doc['_id'])
            del doc['_id']
            detections.append(doc)
        
        return detections
    
    def search_detections(self, query: str, limit: int = 100) -> List[Dict[str, Any]]:
        """
        Search detections by plate number, make, model, or color
        
        Args:
            query: Search query string
            limit: Maximum results to return
            
        Returns:
            List of matching detections
        """
        try:
            with self.lock:
                if self.db_type == 'sqlite':
                    return self._search_detections_sqlite(query, limit)
                elif self.db_type == 'mongodb':
                    return self._search_detections_mongodb(query, limit)
                elif self.db_type == 'dynamodb':
                    return self._search_detections_dynamodb(query, limit)
            
            return []
            
        except Exception as e:
            print(f"Error searching detections: {e}")
            return []
    
    def _search_detections_sqlite(self, query: str, limit: int) -> List[Dict[str, Any]]:
        """Search detections in SQLite"""
        cursor = self.connection.cursor()
        
        # Search in multiple fields
        search_query = f"%{query}%"
        cursor.execute('''
            SELECT * FROM detections 
            WHERE plate_number LIKE ? OR 
                  make LIKE ? OR 
                  model LIKE ? OR 
                  color LIKE ? OR
                  vehicle_type LIKE ?
            ORDER BY timestamp DESC 
            LIMIT ?
        ''', (search_query, search_query, search_query, search_query, search_query, limit))
        
        rows = cursor.fetchall()
        return [dict(row) for row in rows]
    
    def _search_detections_mongodb(self, query: str, limit: int) -> List[Dict[str, Any]]:
        """Search detections in MongoDB"""
        # Use text search or regex
        search_filter = {
            '$or': [
                {'plate_number': {'$regex': query, '$options': 'i'}},
                {'make': {'$regex': query, '$options': 'i'}},
                {'model': {'$regex': query, '$options': 'i'}},
                {'color': {'$regex': query, '$options': 'i'}},
                {'vehicle_type': {'$regex': query, '$options': 'i'}}
            ]
        }
        
        cursor = self.detections_collection.find(search_filter).sort('timestamp', -1).limit(limit)
        
        detections = []
        for doc in cursor:
            doc['id'] = str(doc['_id'])
            del doc['_id']
            detections.append(doc)
        
        return detections
    
    def save_alert(self, detection_id: str, alert_type: str, message: str) -> Optional[int]:
        """
        Save alert to database
        
        Args:
            detection_id: Associated detection ID
            alert_type: Type of alert
            message: Alert message
            
        Returns:
            Alert ID or None if failed
        """
        try:
            with self.lock:
                if self.db_type == 'sqlite':
                    cursor = self.connection.cursor()
                    cursor.execute('''
                        INSERT INTO alerts (detection_id, alert_type, message, timestamp)
                        VALUES (?, ?, ?, ?)
                    ''', (detection_id, alert_type, message, datetime.now().isoformat()))
                    
                    self.connection.commit()
                    return cursor.lastrowid
                
                elif self.db_type == 'mongodb':
                    alert_data = {
                        'detection_id': detection_id,
                        'alert_type': alert_type,
                        'message': message,
                        'timestamp': datetime.now(),
                        'is_resolved': False
                    }
                    result = self.alerts_collection.insert_one(alert_data)
                    return str(result.inserted_id)
            
            return None
            
        except Exception as e:
            print(f"Error saving alert: {e}")
            return None
    
    def get_statistics(self, days: int = 7) -> Dict[str, Any]:
        """
        Get system statistics
        
        Args:
            days: Number of days to analyze
            
        Returns:
            Statistics dictionary
        """
        try:
            with self.lock:
                cutoff_date = datetime.now() - timedelta(days=days)
                
                if self.db_type == 'sqlite':
                    cursor = self.connection.cursor()
                    
                    # Total detections
                    cursor.execute('SELECT COUNT(*) FROM detections WHERE timestamp > ?', 
                                 (cutoff_date.isoformat(),))
                    total_detections = cursor.fetchone()[0]
                    
                    # Unique vehicles (by plate number)
                    cursor.execute('''
                        SELECT COUNT(DISTINCT plate_number) FROM detections 
                        WHERE timestamp > ? AND plate_number IS NOT NULL
                    ''', (cutoff_date.isoformat(),))
                    unique_vehicles = cursor.fetchone()[0]
                    
                    # Total alerts
                    cursor.execute('SELECT COUNT(*) FROM alerts WHERE timestamp > ?', 
                                 (cutoff_date.isoformat(),))
                    total_alerts = cursor.fetchone()[0]
                    
                    # Top vehicle makes
                    cursor.execute('''
                        SELECT make, COUNT(*) as count FROM detections 
                        WHERE timestamp > ? AND make IS NOT NULL
                        GROUP BY make ORDER BY count DESC LIMIT 5
                    ''', (cutoff_date.isoformat(),))
                    top_makes = [{'make': row[0], 'count': row[1]} for row in cursor.fetchall()]
                    
                    # Daily breakdown
                    cursor.execute('''
                        SELECT DATE(timestamp) as date, COUNT(*) as count 
                        FROM detections 
                        WHERE timestamp > ?
                        GROUP BY DATE(timestamp)
                        ORDER BY date DESC
                    ''', (cutoff_date.isoformat(),))
                    daily_stats = [{'date': row[0], 'count': row[1]} for row in cursor.fetchall()]
                    
                    return {
                        'total_detections': total_detections,
                        'unique_vehicles': unique_vehicles,
                        'total_alerts': total_alerts,
                        'top_makes': top_makes,
                        'daily_stats': daily_stats,
                        'period_days': days
                    }
            
            return {}
            
        except Exception as e:
            print(f"Error getting statistics: {e}")
            return {}
    
    def export_detections_csv(self, file_path: str, start_date: str = None, end_date: str = None) -> bool:
        """
        Export detections to CSV file
        
        Args:
            file_path: Output CSV file path
            start_date: Start date filter (ISO format)
            end_date: End date filter (ISO format)
            
        Returns:
            True if successful, False otherwise
        """
        try:
            import csv
            
            # Build query conditions
            conditions = []
            params = []
            
            if start_date:
                conditions.append('timestamp >= ?')
                params.append(start_date)
            
            if end_date:
                conditions.append('timestamp <= ?')
                params.append(end_date)
            
            where_clause = 'WHERE ' + ' AND '.join(conditions) if conditions else ''
            
            cursor = self.connection.cursor()
            cursor.execute(f'SELECT * FROM detections {where_clause} ORDER BY timestamp DESC', params)
            
            with open(file_path, 'w', newline='', encoding='utf-8') as csvfile:
                writer = csv.writer(csvfile)
                
                # Write header
                writer.writerow([
                    'ID', 'Plate Number', 'Color', 'Make', 'Model', 'Vehicle Type',
                    'Timestamp', 'Camera ID', 'Confidence', 'Bbox X1', 'Bbox Y1', 'Bbox X2', 'Bbox Y2'
                ])
                
                # Write data
                for row in cursor.fetchall():
                    writer.writerow(row)
            
            return True
            
        except Exception as e:
            print(f"Error exporting to CSV: {e}")
            return False
    
    def close_connection(self):
        """Close database connection"""
        try:
            if self.db_type == 'sqlite' and hasattr(self, 'connection'):
                self.connection.close()
            elif self.db_type == 'mongodb' and hasattr(self, 'client'):
                self.client.close()
            
            print("Database connection closed")
            
        except Exception as e:
            print(f"Error closing database: {e}")
    
    def get_database_info(self) -> Dict[str, Any]:
        """Get database configuration information"""
        info = {
            'database_type': self.db_type,
            'connection_status': 'connected'
        }
        
        if self.db_type == 'sqlite':
            info['database_path'] = str(self.db_path)
            info['database_size'] = os.path.getsize(self.db_path) if os.path.exists(self.db_path) else 0
        elif self.db_type == 'mongodb':
            info['connection_string'] = self.connection_string
        elif self.db_type == 'dynamodb':
            info['region'] = 'us-east-1'
        
        return info

# Test function
def test_database():
    """Test database functionality"""
    db = DatabaseManager('sqlite')
    
    print("Testing database operations...")
    print("Database info:", db.get_database_info())
    
    # Test detection saving
    test_detection = {
        'plate_number': 'MH12AB1234',
        'color': 'white',
        'make': 'maruti',
        'model': 'swift',
        'vehicle_type': 'car',
        'timestamp': datetime.now().isoformat(),
        'camera_id': 'cam_001',
        'confidence': 0.85,
        'bbox': [100, 50, 300, 200]
    }
    
    detection_id = db.save_detection(test_detection)
    print(f"Saved detection with ID: {detection_id}")
    
    # Test alert saving
    alert_id = db.save_alert(detection_id, 'repeated_vehicle', 'Vehicle seen multiple times')
    print(f"Saved alert with ID: {alert_id}")
    
    # Test search
    search_results = db.search_detections('MH12')
    print(f"Search results: {len(search_results)} found")
    
    # Test statistics
    stats = db.get_statistics()
    print(f"Statistics: {stats}")
    
    # Test recent detections
    recent = db.get_recent_detections(limit=10)
    print(f"Recent detections: {len(recent)} found")
    
    db.close_connection()
    print("Database test completed")

if __name__ == "__main__":
    test_database()