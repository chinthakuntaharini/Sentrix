"""
Vehicle Capture Analytics

Provides analytics and insights for captured vehicle data.
"""

import json
import logging
from datetime import datetime, timedelta
from pathlib import Path
from typing import Dict, List, Optional, Tuple
import os

logger = logging.getLogger(__name__)


class CaptureAnalytics:
    """Analytics system for vehicle capture data."""
    
    def __init__(self, capture_dir: str):
        self.capture_dir = Path(capture_dir)
        self.analytics_cache = {}
        self.last_analysis_time = None
    
    def analyze_capture_session(self) -> Dict:
        """Analyze the current capture session."""
        try:
            analysis = {
                'session_start': None,
                'session_duration_minutes': 0,
                'total_vehicles_detected': 0,
                'vehicles_with_plates': 0,
                'vehicles_without_plates': 0,
                'plate_detection_rate': 0.0,
                'vehicle_types': {},
                'capture_rate_per_hour': 0.0,
                'aws_processing_stats': {},
                'top_plate_patterns': [],
                'quality_metrics': {}
            }
            
            if not self.capture_dir.exists():
                return analysis
            
            # Analyze all vehicles directory
            all_vehicles_dir = self.capture_dir / "all_vehicles"
            if not all_vehicles_dir.exists():
                return analysis
            
            # Get all JSON info files
            info_files = list(all_vehicles_dir.glob("*_info.json"))
            
            if not info_files:
                return analysis
            
            # Session timing
            timestamps = []
            vehicle_data = []
            
            for info_file in info_files:
                try:
                    with open(info_file, 'r') as f:
                        data = json.load(f)
                        vehicle_data.append(data)
                        
                        # Extract timestamp
                        timestamp_str = data.get('timestamp', '')
                        if timestamp_str:
                            try:
                                timestamp = datetime.fromisoformat(timestamp_str.replace('Z', '+00:00'))
                                timestamps.append(timestamp)
                            except Exception:
                                pass
                except Exception as e:
                    logger.warning(f"Error reading {info_file}: {e}")
            
            if not vehicle_data:
                return analysis
            
            # Basic statistics
            analysis['total_vehicles_detected'] = len(vehicle_data)
            
            # Session duration
            if timestamps:
                timestamps.sort()
                analysis['session_start'] = timestamps[0].isoformat()
                duration = timestamps[-1] - timestamps[0]
                analysis['session_duration_minutes'] = duration.total_seconds() / 60
                
                # Capture rate
                if analysis['session_duration_minutes'] > 0:
                    analysis['capture_rate_per_hour'] = (len(vehicle_data) * 60) / analysis['session_duration_minutes']
            
            # Plate detection analysis
            with_plates = 0
            without_plates = 0
            vehicle_types = {}
            plate_patterns = {}
            aws_processed = 0
            quality_scores = []
            
            for data in vehicle_data:
                # Plate detection
                plate_number = data.get('plate_number')
                if plate_number and plate_number.strip():
                    with_plates += 1
                    
                    # Plate pattern analysis (first 2 characters)
                    pattern = plate_number[:2].upper() if len(plate_number) >= 2 else 'UN'
                    plate_patterns[pattern] = plate_patterns.get(pattern, 0) + 1
                else:
                    without_plates += 1
                
                # Vehicle type analysis
                vehicle_type = data.get('vehicle_type', 'unknown')
                vehicle_types[vehicle_type] = vehicle_types.get(vehicle_type, 0) + 1
                
                # AWS processing check
                if 'aws_analysis' in data:
                    aws_processed += 1
                
                # Quality metrics
                confidence = data.get('vehicle_confidence', 0)
                quality_scores.append(confidence)
            
            analysis['vehicles_with_plates'] = with_plates
            analysis['vehicles_without_plates'] = without_plates
            analysis['plate_detection_rate'] = (with_plates / len(vehicle_data)) * 100 if vehicle_data else 0
            analysis['vehicle_types'] = vehicle_types
            
            # Top plate patterns
            analysis['top_plate_patterns'] = sorted(
                plate_patterns.items(), 
                key=lambda x: x[1], 
                reverse=True
            )[:5]
            
            # AWS processing stats
            analysis['aws_processing_stats'] = {
                'total_processed': aws_processed,
                'processing_rate': (aws_processed / len(vehicle_data)) * 100 if vehicle_data else 0
            }
            
            # Quality metrics
            if quality_scores:
                analysis['quality_metrics'] = {
                    'avg_confidence': sum(quality_scores) / len(quality_scores),
                    'min_confidence': min(quality_scores),
                    'max_confidence': max(quality_scores),
                    'high_quality_count': len([s for s in quality_scores if s > 0.8])
                }
            
            self.last_analysis_time = datetime.now()
            self.analytics_cache = analysis
            
            return analysis
            
        except Exception as e:
            logger.error(f"Error analyzing capture session: {e}")
            return {}
    
    def get_hourly_capture_stats(self) -> List[Dict]:
        """Get hourly capture statistics."""
        try:
            if not self.capture_dir.exists():
                return []
            
            all_vehicles_dir = self.capture_dir / "all_vehicles"
            if not all_vehicles_dir.exists():
                return []
            
            info_files = list(all_vehicles_dir.glob("*_info.json"))
            hourly_stats = {}
            
            for info_file in info_files:
                try:
                    with open(info_file, 'r') as f:
                        data = json.load(f)
                        
                    timestamp_str = data.get('timestamp', '')
                    if timestamp_str:
                        try:
                            timestamp = datetime.fromisoformat(timestamp_str.replace('Z', '+00:00'))
                            hour_key = timestamp.strftime('%Y-%m-%d %H:00')
                            
                            if hour_key not in hourly_stats:
                                hourly_stats[hour_key] = {
                                    'hour': hour_key,
                                    'total_vehicles': 0,
                                    'with_plates': 0,
                                    'vehicle_types': {}
                                }
                            
                            hourly_stats[hour_key]['total_vehicles'] += 1
                            
                            if data.get('plate_number'):
                                hourly_stats[hour_key]['with_plates'] += 1
                            
                            vtype = data.get('vehicle_type', 'unknown')
                            hourly_stats[hour_key]['vehicle_types'][vtype] = \
                                hourly_stats[hour_key]['vehicle_types'].get(vtype, 0) + 1
                                
                        except Exception:
                            continue
                            
                except Exception as e:
                    logger.warning(f"Error processing {info_file}: {e}")
            
            return sorted(hourly_stats.values(), key=lambda x: x['hour'])
            
        except Exception as e:
            logger.error(f"Error getting hourly stats: {e}")
            return []
    
    def generate_summary_report(self) -> str:
        """Generate a human-readable summary report."""
        try:
            analysis = self.analyze_capture_session()
            
            if not analysis or analysis['total_vehicles_detected'] == 0:
                return "No vehicle captures found in this session."
            
            report = []
            report.append("📊 VEHICLE CAPTURE SESSION SUMMARY")
            report.append("=" * 50)
            
            # Basic stats
            report.append(f"🚗 Total Vehicles Detected: {analysis['total_vehicles_detected']}")
            report.append(f"📋 Vehicles with License Plates: {analysis['vehicles_with_plates']}")
            report.append(f"❓ Vehicles without Plates: {analysis['vehicles_without_plates']}")
            report.append(f"📈 Plate Detection Rate: {analysis['plate_detection_rate']:.1f}%")
            
            # Session info
            if analysis['session_start']:
                report.append(f"⏰ Session Started: {analysis['session_start']}")
                report.append(f"⏱️  Session Duration: {analysis['session_duration_minutes']:.1f} minutes")
                report.append(f"🏃 Capture Rate: {analysis['capture_rate_per_hour']:.1f} vehicles/hour")
            
            # Vehicle types
            if analysis['vehicle_types']:
                report.append("\n🚙 VEHICLE TYPES:")
                for vtype, count in sorted(analysis['vehicle_types'].items(), key=lambda x: x[1], reverse=True):
                    percentage = (count / analysis['total_vehicles_detected']) * 100
                    report.append(f"  • {vtype.title()}: {count} ({percentage:.1f}%)")
            
            # Top plate patterns
            if analysis['top_plate_patterns']:
                report.append("\n🔤 TOP LICENSE PLATE PATTERNS:")
                for pattern, count in analysis['top_plate_patterns']:
                    report.append(f"  • {pattern}**: {count} plates")
            
            # AWS processing
            aws_stats = analysis.get('aws_processing_stats', {})
            if aws_stats.get('total_processed', 0) > 0:
                report.append(f"\n☁️ AWS Processing: {aws_stats['total_processed']} vehicles ({aws_stats['processing_rate']:.1f}%)")
            
            # Quality metrics
            quality = analysis.get('quality_metrics', {})
            if quality:
                report.append(f"\n⭐ DETECTION QUALITY:")
                report.append(f"  • Average Confidence: {quality['avg_confidence']:.2f}")
                report.append(f"  • High Quality Detections: {quality['high_quality_count']}")
            
            return "\n".join(report)
            
        except Exception as e:
            logger.error(f"Error generating summary report: {e}")
            return f"Error generating report: {e}"
    
    def export_analytics_json(self, output_path: str) -> bool:
        """Export analytics data to JSON file."""
        try:
            analysis = self.analyze_capture_session()
            hourly_stats = self.get_hourly_capture_stats()
            
            export_data = {
                'export_timestamp': datetime.now().isoformat(),
                'capture_directory': str(self.capture_dir),
                'session_analysis': analysis,
                'hourly_statistics': hourly_stats,
                'summary_report': self.generate_summary_report()
            }
            
            with open(output_path, 'w') as f:
                json.dump(export_data, f, indent=2)
            
            logger.info(f"Analytics exported to {output_path}")
            return True
            
        except Exception as e:
            logger.error(f"Error exporting analytics: {e}")
            return False