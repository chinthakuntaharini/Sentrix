#!/usr/bin/env python3
"""
Process Existing Vehicle Images with AWS

This utility script helps you:
1. Reprocess existing captured vehicle images with AWS Rekognition
2. Query enhanced vehicle data from DynamoDB
3. Generate reports of analyzed vehicles

Usage:
    python process_existing_vehicles.py --help
    python process_existing_vehicles.py reprocess
    python process_existing_vehicles.py query --date 2026-08-13
    python process_existing_vehicles.py report --output vehicles_report.json
"""

import argparse
import json
import os
import sys
import logging
from datetime import datetime, timedelta
from typing import List, Dict

# Add the project root to path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

try:
    from cloud.aws_vehicle_processor import AWSVehicleProcessor
    from capture.vehicle_capture import VehicleCaptureSystem
    AWS_AVAILABLE = True
except ImportError as e:
    print(f"[ERR] AWS modules not available: {e}")
    print("Please ensure boto3 is installed: pip install boto3")
    AWS_AVAILABLE = False

# Setup logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)


class VehicleImageProcessor:
    """Process and analyze existing vehicle images."""
    
    def __init__(self):
        if not AWS_AVAILABLE:
            raise RuntimeError("AWS modules not available")
        
        self.aws_processor = AWSVehicleProcessor()
        
        if not self.aws_processor.aws_available:
            raise RuntimeError("AWS credentials not configured")
    
    def find_capture_directories(self) -> List[str]:
        """Find all vehicle capture directories."""
        directories = []
        
        # Look for standard capture directories
        if os.path.exists("captured_vehicles"):
            directories.append("captured_vehicles")
        
        # Look for timestamped directories
        for item in os.listdir("."):
            if os.path.isdir(item) and item.startswith("captured_vehicles_"):
                directories.append(item)
        
        return directories
    
    def reprocess_all_images(self) -> Dict:
        """Reprocess all existing vehicle images."""
        print(" Finding capture directories...")
        
        directories = self.find_capture_directories()
        
        if not directories:
            print("[ERR] No vehicle capture directories found")
            return {'error': 'No directories found'}
        
        print(f"  Found {len(directories)} capture directories:")
        for directory in directories:
            print(f"   * {directory}")
        
        # Process each directory
        total_stats = {'processed': 0, 'failed': 0, 'skipped': 0}
        
        for directory in directories:
            print(f"\n Processing: {directory}")
            
            try:
                stats = self.aws_processor.reprocess_existing_images(directory)
                
                print(f"   [OK] Processed: {stats['processed']}")
                print(f"   [ERR] Failed: {stats['failed']}")
                print(f"      Skipped: {stats['skipped']}")
                
                total_stats['processed'] += stats['processed']
                total_stats['failed'] += stats['failed']
                total_stats['skipped'] += stats['skipped']
                
            except Exception as e:
                print(f"   [ERR] Error processing {directory}: {e}")
                total_stats['failed'] += 1
        
        print(f"\n Total Results:")
        print(f"   [OK] Processed: {total_stats['processed']}")
        print(f"   [ERR] Failed: {total_stats['failed']}")
        print(f"      Skipped: {total_stats['skipped']}")
        
        return total_stats
    
    def query_vehicles_by_date(self, date: str) -> List[Dict]:
        """Query vehicles by date from DynamoDB."""
        print(f" Querying vehicles for date: {date}")
        
        vehicles = self.aws_processor.query_vehicles_by_date(date)
        
        print(f" Found {len(vehicles)} vehicles on {date}")
        
        return vehicles
    
    def generate_report(self, output_path: str = None) -> Dict:
        """Generate a comprehensive report of analyzed vehicles."""
        print(" Generating vehicle analysis report...")
        
        # Query vehicles for the last 7 days
        report = {
            'generated_at': datetime.utcnow().isoformat(),
            'processor_stats': self.aws_processor.get_processing_stats(),
            'daily_summaries': {},
            'total_vehicles': 0,
            'vehicles_with_plates': 0,
            'vehicles_without_plates': 0,
            'privacy_alerts': 0,
            'top_colors': {},
            'top_vehicle_types': {}
        }
        
        # Analyze last 7 days
        for i in range(7):
            date = (datetime.now() - timedelta(days=i)).strftime('%Y-%m-%d')
            vehicles = self.query_vehicles_by_date(date)
            
            if vehicles:
                daily_summary = self._analyze_daily_vehicles(vehicles)
                report['daily_summaries'][date] = daily_summary
                
                # Update totals
                report['total_vehicles'] += daily_summary['total_vehicles']
                report['vehicles_with_plates'] += daily_summary['with_plates']
                report['vehicles_without_plates'] += daily_summary['without_plates']
                report['privacy_alerts'] += daily_summary['privacy_alerts']
                
                # Update color counts
                for color, count in daily_summary['colors'].items():
                    report['top_colors'][color] = report['top_colors'].get(color, 0) + count
                
                # Update vehicle type counts
                for vtype, count in daily_summary['vehicle_types'].items():
                    report['top_vehicle_types'][vtype] = report['top_vehicle_types'].get(vtype, 0) + count
        
        # Sort top items
        report['top_colors'] = dict(sorted(report['top_colors'].items(), key=lambda x: x[1], reverse=True)[:5])
        report['top_vehicle_types'] = dict(sorted(report['top_vehicle_types'].items(), key=lambda x: x[1], reverse=True)[:5])
        
        # Save report
        if output_path:
            with open(output_path, 'w', encoding='utf-8') as f:
                json.dump(report, f, indent=2, default=str)
            print(f"  Report saved to: {output_path}")
        
        return report
    
    def _analyze_daily_vehicles(self, vehicles: List[Dict]) -> Dict:
        """Analyze vehicles for a single day."""
        summary = {
            'total_vehicles': len(vehicles),
            'with_plates': 0,
            'without_plates': 0,
            'privacy_alerts': 0,
            'colors': {},
            'vehicle_types': {},
            'ocr_methods': {},
            'avg_confidence': 0
        }
        
        total_confidence = 0
        
        for vehicle in vehicles:
            # Plate analysis
            if vehicle.get('plate_number'):
                summary['with_plates'] += 1
            else:
                summary['without_plates'] += 1
            
            # Privacy analysis
            privacy_flags = vehicle.get('enhanced_details', {}).get('privacy_flags', {})
            if privacy_flags.get('faces_detected', 0) > 0:
                summary['privacy_alerts'] += 1
            
            # Color analysis
            color_analysis = vehicle.get('enhanced_details', {}).get('color_analysis', {})
            aws_color = color_analysis.get('aws_detection', 'unknown')
            summary['colors'][aws_color] = summary['colors'].get(aws_color, 0) + 1
            
            # Vehicle type analysis
            vehicle_type = vehicle.get('vehicle_type', 'unknown')
            summary['vehicle_types'][vehicle_type] = summary['vehicle_types'].get(vehicle_type, 0) + 1
            
            # OCR method analysis
            ocr_method = vehicle.get('ocr_method', 'unknown')
            summary['ocr_methods'][ocr_method] = summary['ocr_methods'].get(ocr_method, 0) + 1
            
            # Confidence tracking
            confidence = vehicle.get('plate_confidence', 0)
            if isinstance(confidence, (int, float)):
                total_confidence += confidence
        
        if summary['total_vehicles'] > 0:
            summary['avg_confidence'] = total_confidence / summary['total_vehicles']
        
        return summary
    
    def print_report_summary(self, report: Dict):
        """Print a human-readable report summary."""
        print(f"\n  Vehicle Analysis Report")
        print(f"=" * 50)
        print(f"Generated: {report['generated_at']}")
        print(f"AWS Region: {report['processor_stats']['aws_region']}")
        print(f"S3 Bucket: {report['processor_stats']['s3_bucket']}")
        print(f"DynamoDB Table: {report['processor_stats']['dynamodb_table']}")
        
        print(f"\n Summary Statistics (Last 7 Days)")
        print(f"Total Vehicles: {report['total_vehicles']}")
        print(f"With Plates: {report['vehicles_with_plates']}")
        print(f"Without Plates: {report['vehicles_without_plates']}")
        print(f"Privacy Alerts: {report['privacy_alerts']}")
        
        if report['top_colors']:
            print(f"\n Top Colors:")
            for color, count in report['top_colors'].items():
                print(f"   {color}: {count}")
        
        if report['top_vehicle_types']:
            print(f"\n Top Vehicle Types:")
            for vtype, count in report['top_vehicle_types'].items():
                print(f"   {vtype}: {count}")
        
        print(f"\n  Daily Breakdown:")
        for date, summary in report['daily_summaries'].items():
            print(f"   {date}: {summary['total_vehicles']} vehicles "
                  f"({summary['with_plates']} with plates)")


def main():
    """Main CLI interface."""
    parser = argparse.ArgumentParser(
        description="Process existing vehicle images with AWS Rekognition",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
    python process_existing_vehicles.py reprocess
    python process_existing_vehicles.py query --date 2026-08-13
    python process_existing_vehicles.py report --output report.json
    python process_existing_vehicles.py report --print-summary
        """
    )
    
    subparsers = parser.add_subparsers(dest='command', help='Available commands')
    
    # Reprocess command
    reprocess_parser = subparsers.add_parser('reprocess', help='Reprocess existing images with AWS')
    
    # Query command
    query_parser = subparsers.add_parser('query', help='Query vehicles by date')
    query_parser.add_argument('--date', required=True, help='Date in YYYY-MM-DD format')
    query_parser.add_argument('--output', help='Output file for results (JSON)')
    
    # Report command
    report_parser = subparsers.add_parser('report', help='Generate analysis report')
    report_parser.add_argument('--output', help='Output file for report (JSON)')
    report_parser.add_argument('--print-summary', action='store_true', help='Print summary to console')
    
    args = parser.parse_args()
    
    if not args.command:
        parser.print_help()
        return
    
    if not AWS_AVAILABLE:
        print("[ERR] AWS modules not available. Please install: pip install boto3")
        return
    
    try:
        processor = VehicleImageProcessor()
        
        if args.command == 'reprocess':
            stats = processor.reprocess_all_images()
            
        elif args.command == 'query':
            vehicles = processor.query_vehicles_by_date(args.date)
            
            if args.output:
                with open(args.output, 'w', encoding='utf-8') as f:
                    json.dump(vehicles, f, indent=2, default=str)
                print(f"  Results saved to: {args.output}")
            else:
                # Print summary
                for i, vehicle in enumerate(vehicles, 1):
                    plate = vehicle.get('plate_number', 'NO PLATE')
                    vehicle_type = vehicle.get('vehicle_type', 'unknown')
                    print(f"   {i}. {vehicle_type.upper()} - {plate}")
        
        elif args.command == 'report':
            report = processor.generate_report(args.output)
            
            if args.print_summary:
                processor.print_report_summary(report)
    
    except RuntimeError as e:
        print(f"[ERR] {e}")
        if "AWS credentials" in str(e):
            print("\nTo configure AWS credentials:")
            print("1. Install AWS CLI: pip install awscli")
            print("2. Run: aws configure")
            print("3. Or set environment variables:")
            print("   export AWS_ACCESS_KEY_ID=your_key")
            print("   export AWS_SECRET_ACCESS_KEY=your_secret")
    except KeyboardInterrupt:
        print("\n   Operation cancelled")
    except Exception as e:
        logger.error(f"Error: {e}")
        print(f"[ERR] Error: {e}")


if __name__ == "__main__":
    main()