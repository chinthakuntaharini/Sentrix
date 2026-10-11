"""
AWS Vehicle Image Processor

Uploads captured vehicle images to AWS S3 and processes them with AWS Rekognition
to extract additional vehicle details like color, make, model, and other features.
"""

import os
import boto3
import json
import logging
import time
from datetime import datetime
from typing import Dict, List, Optional, Tuple
from botocore.exceptions import ClientError, NoCredentialsError
import cv2
import numpy as np

logger = logging.getLogger(__name__)

class AWSVehicleProcessor:
    """
    Process captured vehicle images using AWS services:
    - Upload images to S3
    - Analyze with Rekognition for vehicle details
    - Store enhanced metadata in DynamoDB
    """
    
    def __init__(self, 
                 s3_bucket: str = None,
                 aws_region: str = 'us-east-1',
                 dynamodb_table: str = 'sentrix-vehicles'):
        """
        Initialize AWS Vehicle Processor
        
        Args:
            s3_bucket: S3 bucket name for image storage
            aws_region: AWS region to use
            dynamodb_table: DynamoDB table for metadata
        """
        self.aws_region = aws_region
        self.s3_bucket = s3_bucket or 'sentrix-vehicle-captures'
        self.dynamodb_table = dynamodb_table
        
        # Initialize AWS clients
        self.s3_client = None
        self.rekognition_client = None
        self.dynamodb_client = None
        
        # Connection status
        self.aws_available = False
        
        # Processing stats
        self.processed_count = 0
        self.failed_count = 0
        
        # Initialize AWS connections
        self._initialize_aws_clients()
    
    def _initialize_aws_clients(self):
        """Initialize AWS service clients."""
        try:
            # Try to create AWS clients
            self.s3_client = boto3.client('s3', region_name=self.aws_region)
            self.rekognition_client = boto3.client('rekognition', region_name=self.aws_region)
            self.dynamodb_client = boto3.client('dynamodb', region_name=self.aws_region)
            
            # Test AWS connection
            self._test_aws_connection()
            
            logger.info(f"AWS Vehicle Processor initialized successfully")
            logger.info(f"S3 Bucket: {self.s3_bucket}")
            logger.info(f"DynamoDB Table: {self.dynamodb_table}")
            logger.info(f"Region: {self.aws_region}")
            
            self.aws_available = True
            
        except (NoCredentialsError, ClientError) as e:
            logger.warning(f"AWS credentials not available or invalid: {e}")
            logger.info("Vehicle processing will work in LOCAL-ONLY mode")
            self.aws_available = False
        except Exception as e:
            logger.error(f"Error initializing AWS clients: {e}")
            self.aws_available = False
    
    def _test_aws_connection(self):
        """Test AWS connection and create resources if needed."""
        if not self.aws_available:
            return
        
        try:
            # Test S3 bucket access (create if doesn't exist)
            try:
                self.s3_client.head_bucket(Bucket=self.s3_bucket)
                logger.info(f"S3 bucket '{self.s3_bucket}' exists and accessible")
            except ClientError as e:
                if e.response['Error']['Code'] == '404':
                    # Bucket doesn't exist, create it
                    logger.info(f"Creating S3 bucket: {self.s3_bucket}")
                    if self.aws_region == 'us-east-1':
                        self.s3_client.create_bucket(Bucket=self.s3_bucket)
                    else:
                        self.s3_client.create_bucket(
                            Bucket=self.s3_bucket,
                            CreateBucketConfiguration={'LocationConstraint': self.aws_region}
                        )
                    logger.info(f"S3 bucket created successfully")
                else:
                    raise
            
            # Test DynamoDB table access (create if doesn't exist)
            try:
                self.dynamodb_client.describe_table(TableName=self.dynamodb_table)
                logger.info(f"DynamoDB table '{self.dynamodb_table}' exists and accessible")
            except ClientError as e:
                if e.response['Error']['Code'] == 'ResourceNotFoundException':
                    # Table doesn't exist, create it
                    logger.info(f"Creating DynamoDB table: {self.dynamodb_table}")
                    self._create_dynamodb_table()
                    logger.info(f"DynamoDB table created successfully")
                else:
                    raise
            
        except Exception as e:
            logger.error(f"AWS resource test failed: {e}")
            self.aws_available = False
    
    def _create_dynamodb_table(self):
        """Create DynamoDB table for vehicle metadata."""
        table_schema = {
            'TableName': self.dynamodb_table,
            'KeySchema': [
                {'AttributeName': 'vehicle_id', 'KeyType': 'HASH'},  # Partition key
                {'AttributeName': 'timestamp', 'KeyType': 'RANGE'}   # Sort key
            ],
            'AttributeDefinitions': [
                {'AttributeName': 'vehicle_id', 'AttributeType': 'S'},
                {'AttributeName': 'timestamp', 'AttributeType': 'S'},
                {'AttributeName': 'date', 'AttributeType': 'S'}
            ],
            'BillingMode': 'PAY_PER_REQUEST',
            'GlobalSecondaryIndexes': [
                {
                    'IndexName': 'date-index',
                    'KeySchema': [
                        {'AttributeName': 'date', 'KeyType': 'HASH'}
                    ],
                    'Projection': {'ProjectionType': 'ALL'}
                }
            ]
        }
        
        self.dynamodb_client.create_table(**table_schema)
        
        # Wait for table to be created
        waiter = self.dynamodb_client.get_waiter('table_exists')
        waiter.wait(TableName=self.dynamodb_table, WaiterConfig={'Delay': 5, 'MaxAttempts': 60})
    
    def process_captured_image(self, image_path: str, metadata: Dict = None) -> Dict:
        """
        Process a captured vehicle image with AWS services.
        
        Args:
            image_path: Local path to the vehicle image
            metadata: Existing metadata from capture system
            
        Returns:
            Enhanced metadata with AWS analysis results
        """
        if not self.aws_available:
            logger.debug(f"AWS not available, skipping cloud processing for {image_path}")
            return metadata or {}
        
        if not os.path.exists(image_path):
            logger.error(f"Image file not found: {image_path}")
            return metadata or {}
        
        try:
            # Generate unique S3 key
            filename = os.path.basename(image_path)
            date_prefix = datetime.now().strftime('%Y/%m/%d')
            s3_key = f"vehicle-captures/{date_prefix}/{filename}"
            
            # Step 1: Upload to S3
            s3_url = self._upload_to_s3(image_path, s3_key)
            if not s3_url:
                return metadata or {}
            
            # Step 2: Analyze with Rekognition
            rekognition_results = self._analyze_with_rekognition(image_path)
            
            # Step 3: Combine all metadata
            enhanced_metadata = self._combine_metadata(
                original_metadata=metadata or {},
                s3_url=s3_url,
                s3_key=s3_key,
                rekognition_results=rekognition_results,
                image_path=image_path
            )
            
            # Step 4: Store in DynamoDB
            self._store_in_dynamodb(enhanced_metadata)
            
            self.processed_count += 1
            logger.info(f"Successfully processed image: {filename}")
            
            return enhanced_metadata
            
        except Exception as e:
            self.failed_count += 1
            logger.error(f"Error processing image {image_path}: {e}")
            return metadata or {}
    
    def _upload_to_s3(self, image_path: str, s3_key: str) -> Optional[str]:
        """Upload image to S3 bucket."""
        try:
            # Read and upload image
            with open(image_path, 'rb') as f:
                self.s3_client.upload_fileobj(
                    f, 
                    self.s3_bucket, 
                    s3_key,
                    ExtraArgs={
                        'ContentType': 'image/jpeg',
                        'Metadata': {
                            'source': 'sentrix-capture',
                            'upload_time': datetime.utcnow().isoformat()
                        }
                    }
                )
            
            # Generate S3 URL
            s3_url = f"https://{self.s3_bucket}.s3.{self.aws_region}.amazonaws.com/{s3_key}"
            
            logger.debug(f"Uploaded to S3: {s3_key}")
            return s3_url
            
        except Exception as e:
            logger.error(f"S3 upload failed: {e}")
            return None
    
    def _analyze_with_rekognition(self, image_path: str) -> Dict:
        """Analyze image with AWS Rekognition for vehicle details."""
        rekognition_data = {
            'labels': [],
            'vehicle_details': {},
            'text_detections': [],
            'faces_detected': 0,
            'moderation_labels': [],
            'analysis_timestamp': datetime.utcnow().isoformat()
        }
        
        try:
            # Read image for Rekognition
            with open(image_path, 'rb') as f:
                image_bytes = f.read()
            
            # Detect labels (includes vehicles, colors, etc.)
            try:
                labels_response = self.rekognition_client.detect_labels(
                    Image={'Bytes': image_bytes},
                    MaxLabels=20,
                    MinConfidence=60.0,
                    Features=['GENERAL_LABELS']
                )
                rekognition_data['labels'] = labels_response.get('Labels', [])
                logger.debug(f"Detected {len(rekognition_data['labels'])} labels")
            except Exception as e:
                logger.warning(f"Label detection failed: {e}")
            
            # Detect text (alternative OCR)
            try:
                text_response = self.rekognition_client.detect_text(
                    Image={'Bytes': image_bytes}
                )
                rekognition_data['text_detections'] = text_response.get('TextDetections', [])
                logger.debug(f"Detected {len(rekognition_data['text_detections'])} text elements")
            except Exception as e:
                logger.warning(f"Text detection failed: {e}")
            
            # Detect faces (for privacy/security)
            try:
                faces_response = self.rekognition_client.detect_faces(
                    Image={'Bytes': image_bytes},
                    Attributes=['DEFAULT']
                )
                rekognition_data['faces_detected'] = len(faces_response.get('FaceDetails', []))
                if rekognition_data['faces_detected'] > 0:
                    logger.info(f"[WARN]  Privacy Alert: {rekognition_data['faces_detected']} faces detected in vehicle image")
            except Exception as e:
                logger.warning(f"Face detection failed: {e}")
            
            # Content moderation (safety check)
            try:
                moderation_response = self.rekognition_client.detect_moderation_labels(
                    Image={'Bytes': image_bytes},
                    MinConfidence=80.0
                )
                rekognition_data['moderation_labels'] = moderation_response.get('ModerationLabels', [])
                if rekognition_data['moderation_labels']:
                    logger.warning(f"[WARN]  Content warning: Moderation labels detected")
            except Exception as e:
                logger.warning(f"Moderation detection failed: {e}")
            
            # Extract vehicle-specific information from labels
            rekognition_data['vehicle_details'] = self._extract_vehicle_details(rekognition_data['labels'])
            
        except Exception as e:
            logger.error(f"Rekognition analysis failed: {e}")
        
        return rekognition_data
    
    def _extract_vehicle_details(self, labels: List[Dict]) -> Dict:
        """Extract vehicle-specific details from Rekognition labels."""
        vehicle_details = {
            'detected_colors': [],
            'vehicle_types': [],
            'automotive_parts': [],
            'brands': [],
            'other_features': []
        }
        
        # Color mapping
        color_keywords = ['red', 'blue', 'green', 'black', 'white', 'silver', 'gray', 'grey', 
                         'yellow', 'orange', 'brown', 'purple', 'pink', 'gold', 'beige']
        
        # Vehicle type keywords
        vehicle_keywords = ['car', 'truck', 'suv', 'sedan', 'hatchback', 'coupe', 'convertible',
                           'motorcycle', 'bus', 'van', 'pickup', 'taxi', 'ambulance', 'police']
        
        # Automotive parts
        parts_keywords = ['wheel', 'tire', 'bumper', 'headlight', 'taillight', 'mirror',
                         'windshield', 'license plate', 'antenna', 'roof']
        
        for label in labels:
            name = label['Name'].lower()
            confidence = label['Confidence']
            
            # Categorize labels
            if any(color in name for color in color_keywords):
                vehicle_details['detected_colors'].append({
                    'color': name,
                    'confidence': confidence
                })
            elif any(vehicle_type in name for vehicle_type in vehicle_keywords):
                vehicle_details['vehicle_types'].append({
                    'type': name,
                    'confidence': confidence
                })
            elif any(part in name for part in parts_keywords):
                vehicle_details['automotive_parts'].append({
                    'part': name,
                    'confidence': confidence
                })
            else:
                vehicle_details['other_features'].append({
                    'feature': name,
                    'confidence': confidence
                })
        
        return vehicle_details
    
    def _combine_metadata(self, original_metadata: Dict, s3_url: str, s3_key: str, 
                         rekognition_results: Dict, image_path: str) -> Dict:
        """Combine original metadata with AWS analysis results."""
        timestamp = datetime.utcnow().isoformat()
        
        enhanced_metadata = {
            # Original metadata
            **original_metadata,
            
            # AWS Cloud Data
            'cloud_processing': {
                'processed_at': timestamp,
                'aws_region': self.aws_region,
                's3_bucket': self.s3_bucket,
                's3_key': s3_key,
                's3_url': s3_url,
                'processing_version': '1.0'
            },
            
            # Rekognition Analysis
            'aws_rekognition': rekognition_results,
            
            # Enhanced Vehicle Details
            'enhanced_details': self._generate_enhanced_details(original_metadata, rekognition_results),
            
            # File Information
            'file_info': {
                'local_path': image_path,
                'filename': os.path.basename(image_path),
                'file_size_bytes': os.path.getsize(image_path),
                'file_size_mb': round(os.path.getsize(image_path) / (1024 * 1024), 2)
            },
            
            # Processing metadata
            'processing_stats': {
                'total_processed': self.processed_count + 1,
                'total_failed': self.failed_count,
                'success_rate': (self.processed_count + 1) / max(1, (self.processed_count + self.failed_count + 1))
            }
        }
        
        return enhanced_metadata
    
    def _generate_enhanced_details(self, original_metadata: Dict, rekognition_results: Dict) -> Dict:
        """Generate enhanced vehicle details by combining original and AWS analysis."""
        enhanced = {
            'confidence_scores': {},
            'detected_features': [],
            'color_analysis': {},
            'text_analysis': {},
            'privacy_flags': {}
        }
        
        # Combine color information
        original_color = original_metadata.get('color')
        aws_colors = rekognition_results.get('vehicle_details', {}).get('detected_colors', [])
        
        if aws_colors:
            best_aws_color = max(aws_colors, key=lambda x: x['confidence'])
            enhanced['color_analysis'] = {
                'original_detection': original_color,
                'aws_detection': best_aws_color['color'],
                'aws_confidence': best_aws_color['confidence'],
                'all_detected_colors': aws_colors
            }
        
        # Combine license plate text
        original_plate = original_metadata.get('plate_number')
        aws_texts = rekognition_results.get('text_detections', [])
        
        if aws_texts:
            # Find potential license plate text
            plate_candidates = []
            for text_det in aws_texts:
                text = text_det.get('DetectedText', '')
                if len(text) >= 4 and text.replace(' ', '').isalnum():
                    plate_candidates.append({
                        'text': text,
                        'confidence': text_det.get('Confidence', 0)
                    })
            
            enhanced['text_analysis'] = {
                'original_ocr': original_plate,
                'aws_text_candidates': plate_candidates,
                'total_text_detections': len(aws_texts)
            }
        
        # Privacy and safety flags
        enhanced['privacy_flags'] = {
            'faces_detected': rekognition_results.get('faces_detected', 0),
            'moderation_labels': len(rekognition_results.get('moderation_labels', [])),
            'privacy_concern': rekognition_results.get('faces_detected', 0) > 0
        }
        
        return enhanced
    
    def _store_in_dynamodb(self, metadata: Dict):
        """Store enhanced metadata in DynamoDB."""
        try:
            # Prepare DynamoDB item
            vehicle_id = metadata.get('vehicle_id', 'unknown')
            timestamp = datetime.utcnow().isoformat()
            date = datetime.now().strftime('%Y-%m-%d')
            
            # Convert metadata to DynamoDB format
            item = {
                'vehicle_id': {'S': vehicle_id},
                'timestamp': {'S': timestamp},
                'date': {'S': date},
                'metadata': {'S': json.dumps(metadata, default=str)},
                'local_path': {'S': metadata.get('file_info', {}).get('local_path', '')},
                's3_url': {'S': metadata.get('cloud_processing', {}).get('s3_url', '')},
                'plate_number': {'S': metadata.get('plate_number', '')},
                'vehicle_type': {'S': metadata.get('vehicle_type', '')},
                'has_plate': {'BOOL': bool(metadata.get('plate_number'))},
                'faces_detected': {'N': str(metadata.get('enhanced_details', {}).get('privacy_flags', {}).get('faces_detected', 0))},
                'processing_version': {'S': '1.0'}
            }
            
            # Store in DynamoDB
            self.dynamodb_client.put_item(
                TableName=self.dynamodb_table,
                Item=item
            )
            
            logger.debug(f"Stored metadata in DynamoDB for vehicle {vehicle_id}")
            
        except Exception as e:
            logger.error(f"DynamoDB storage failed: {e}")
    
    def reprocess_existing_images(self, capture_directory: str) -> Dict:
        """
        Reprocess existing captured images in a directory.
        
        Args:
            capture_directory: Directory containing captured vehicle images
            
        Returns:
            Processing statistics
        """
        if not self.aws_available:
            logger.warning("AWS not available, cannot reprocess images")
            return {'processed': 0, 'failed': 0, 'skipped': 0}
        
        logger.info(f"Reprocessing existing images in: {capture_directory}")
        
        stats = {'processed': 0, 'failed': 0, 'skipped': 0}
        
        # Find all image files
        for root, dirs, files in os.walk(capture_directory):
            for file in files:
                if file.lower().endswith(('.jpg', '.jpeg', '.png')):
                    image_path = os.path.join(root, file)
                    
                    # Check if metadata file exists
                    metadata_path = image_path.replace('.jpg', '_info.txt').replace('.jpeg', '_info.txt')
                    metadata = {}
                    
                    if os.path.exists(metadata_path):
                        try:
                            # Parse existing metadata (basic parsing)
                            with open(metadata_path, 'r', encoding='utf-8') as f:
                                content = f.read()
                                # Extract basic info from text format
                                metadata = self._parse_text_metadata(content)
                        except Exception as e:
                            logger.warning(f"Could not parse metadata for {image_path}: {e}")
                    
                    # Process image
                    try:
                        enhanced_metadata = self.process_captured_image(image_path, metadata)
                        if enhanced_metadata:
                            stats['processed'] += 1
                            logger.info(f"Reprocessed: {file}")
                        else:
                            stats['failed'] += 1
                    except Exception as e:
                        stats['failed'] += 1
                        logger.error(f"Failed to reprocess {image_path}: {e}")
        
        logger.info(f"Reprocessing complete: {stats}")
        return stats
    
    def _parse_text_metadata(self, content: str) -> Dict:
        """Parse metadata from text file format."""
        metadata = {}
        
        try:
            lines = content.split('\n')
            for line in lines:
                if '  ' in line or '  ' in line:
                    parts = line.split(':', 1)
                    if len(parts) == 2:
                        key = parts[0].strip().replace('   ', '').replace('   ', '').lower().replace(' ', '_')
                        value = parts[1].strip()
                        
                        # Convert specific fields
                        if 'confidence' in key:
                            try:
                                if '%' in value:
                                    metadata[key] = float(value.replace('%', '')) / 100
                                else:
                                    metadata[key] = float(value)
                            except:
                                metadata[key] = value
                        else:
                            metadata[key] = value
        except Exception as e:
            logger.warning(f"Error parsing text metadata: {e}")
        
        return metadata
    
    def get_processing_stats(self) -> Dict:
        """Get processing statistics."""
        return {
            'aws_available': self.aws_available,
            'processed_count': self.processed_count,
            'failed_count': self.failed_count,
            'success_rate': self.processed_count / max(1, (self.processed_count + self.failed_count)),
            's3_bucket': self.s3_bucket,
            'dynamodb_table': self.dynamodb_table,
            'aws_region': self.aws_region
        }
    
    def query_vehicles_by_date(self, date: str) -> List[Dict]:
        """
        Query vehicles captured on a specific date.
        
        Args:
            date: Date in YYYY-MM-DD format
            
        Returns:
            List of vehicle records
        """
        if not self.aws_available:
            return []
        
        try:
            response = self.dynamodb_client.query(
                TableName=self.dynamodb_table,
                IndexName='date-index',
                KeyConditionExpression='#d = :date',
                ExpressionAttributeNames={'#d': 'date'},
                ExpressionAttributeValues={':date': {'S': date}}
            )
            
            vehicles = []
            for item in response.get('Items', []):
                # Parse metadata JSON
                metadata_json = item.get('metadata', {}).get('S', '{}')
                metadata = json.loads(metadata_json)
                vehicles.append(metadata)
            
            return vehicles
            
        except Exception as e:
            logger.error(f"Error querying vehicles by date: {e}")
            return []


if __name__ == "__main__":
    # Test AWS Vehicle Processor
    processor = AWSVehicleProcessor()
    
    print(f"AWS Available: {processor.aws_available}")
    print(f"Stats: {processor.get_processing_stats()}")
    
    # Test with existing captured images
    if processor.aws_available:
        stats = processor.reprocess_existing_images("captured_vehicles")
        print(f"Reprocessing stats: {stats}")