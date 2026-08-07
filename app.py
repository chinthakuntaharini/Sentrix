"""
Sentrix - AI-Powered Vehicle Identification & Surveillance System
Main Application Entry Point
"""

import os
import sys
from pathlib import Path
from flask import Flask, render_template, jsonify, request, Response
from flask_cors import CORS
import cv2
import json
import threading
import time
from datetime import datetime

# Add project root to Python path
project_root = Path(__file__).parent
sys.path.append(str(project_root))

# Import Sentrix modules
from camera.webcam import WebcamCapture
from camera.rtsp import RTSPCapture
from detection.vehicle_detector import VehicleDetector
from detection.plate_detector import PlateDetector
from ocr.easyocr_reader import OCRReader
from preprocessing.image_processing import ImageProcessor
from classification.color_classifier import ColorClassifier
from classification.make_model_classifier import MakeModelClassifier
from database.database import DatabaseManager
from alerts.alert_engine import AlertEngine

app = Flask(__name__)
CORS(app)

class SentrixSurveillanceSystem:
    """Main Sentrix surveillance system controller"""
    
    def __init__(self):
        self.is_running = False
        self.camera = None
        self.vehicle_detector = VehicleDetector()
        self.plate_detector = PlateDetector()
        self.ocr_reader = OCRReader()
        self.image_processor = ImageProcessor()
        self.color_classifier = ColorClassifier()
        self.make_model_classifier = MakeModelClassifier()
        self.database = DatabaseManager()
        self.alert_engine = AlertEngine()
        
        # Detection statistics
        self.stats = {
            'total_detections': 0,
            'today_detections': 0,
            'last_detection': None,
            'alerts_generated': 0
        }
    
    def start_surveillance(self, camera_source=0):
        """Start the surveillance system"""
        try:
            if camera_source == 0 or camera_source.isdigit():
                self.camera = WebcamCapture(int(camera_source))
            else:
                self.camera = RTSPCapture(camera_source)
            
            self.is_running = True
            print("Sentrix surveillance system started...")
            return True
        except Exception as e:
            print(f"Error starting surveillance: {e}")
            return False
    
    def stop_surveillance(self):
        """Stop the surveillance system"""
        self.is_running = False
        if self.camera:
            self.camera.release()
        print("Sentrix surveillance system stopped.")
    
    def process_frame(self, frame):
        """Process a single frame for vehicle detection"""
        try:
            # Detect vehicles in frame
            vehicles = self.vehicle_detector.detect_vehicles(frame)
            
            detections = []
            for vehicle in vehicles:
                # Extract vehicle region
                x1, y1, x2, y2, conf, vehicle_type = vehicle
                vehicle_crop = frame[y1:y2, x1:x2]
                
                if vehicle_crop.size == 0:
                    continue
                
                # Detect license plate
                plate_region = self.plate_detector.detect_plate(vehicle_crop)
                
                detection_data = {
                    'vehicle_type': vehicle_type,
                    'confidence': conf,
                    'bbox': [x1, y1, x2, y2],
                    'timestamp': datetime.now().isoformat(),
                    'plate_number': None,
                    'color': None,
                    'make': None,
                    'model': None
                }
                
                if plate_region is not None:
                    # Preprocess plate image
                    processed_plate = self.image_processor.enhance_plate_image(plate_region)
                    
                    # Extract text using OCR
                    plate_text = self.ocr_reader.extract_text(processed_plate)
                    detection_data['plate_number'] = plate_text
                    
                    # Classify vehicle color
                    color = self.color_classifier.predict_color(vehicle_crop)
                    detection_data['color'] = color
                    
                    # Classify make and model
                    make, model = self.make_model_classifier.predict_make_model(vehicle_crop)
                    detection_data['make'] = make
                    detection_data['model'] = model
                    
                    # Save to database
                    self.database.save_detection(detection_data)
                    
                    # Check for alerts
                    alert = self.alert_engine.check_alerts(detection_data)
                    if alert:
                        self.stats['alerts_generated'] += 1
                    
                    # Update statistics
                    self.stats['total_detections'] += 1
                    self.stats['today_detections'] += 1
                    self.stats['last_detection'] = detection_data
                
                detections.append(detection_data)
            
            return detections
            
        except Exception as e:
            print(f"Error processing frame: {e}")
            return []
    
    def get_video_stream(self):
        """Generator for video streaming"""
        while self.is_running and self.camera:
            frame = self.camera.get_frame()
            if frame is not None:
                # Process frame for detections
                detections = self.process_frame(frame.copy())
                
                # Draw detection boxes on frame
                annotated_frame = self.draw_detections(frame, detections)
                
                # Encode frame for streaming
                ret, buffer = cv2.imencode('.jpg', annotated_frame)
                if ret:
                    yield (b'--frame\r\n'
                           b'Content-Type: image/jpeg\r\n\r\n' + buffer.tobytes() + b'\r\n')
            time.sleep(0.03)  # ~30 FPS
    
    def draw_detections(self, frame, detections):
        """Draw detection boxes and labels on frame"""
        for detection in detections:
            if 'bbox' in detection:
                x1, y1, x2, y2 = detection['bbox']
                
                # Draw bounding box
                cv2.rectangle(frame, (x1, y1), (x2, y2), (0, 255, 0), 2)
                
                # Prepare label
                label_parts = [detection['vehicle_type']]
                if detection['plate_number']:
                    label_parts.append(detection['plate_number'])
                if detection['color']:
                    label_parts.append(detection['color'])
                
                label = ' | '.join(label_parts)
                
                # Draw label background
                label_size = cv2.getTextSize(label, cv2.FONT_HERSHEY_SIMPLEX, 0.6, 2)[0]
                cv2.rectangle(frame, (x1, y1-30), (x1 + label_size[0], y1), (0, 255, 0), -1)
                
                # Draw label text
                cv2.putText(frame, label, (x1, y1-10), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 0, 0), 2)
        
        return frame

# Initialize Sentrix system
sentrix_system = SentrixSurveillanceSystem()

@app.route('/')
def index():
    """Main dashboard page"""
    return render_template('dashboard.html')

@app.route('/api/start_surveillance', methods=['POST'])
def start_surveillance():
    """API endpoint to start surveillance"""
    data = request.get_json()
    camera_source = data.get('camera_source', 0)
    
    success = sentrix_system.start_surveillance(camera_source)
    return jsonify({'success': success})

@app.route('/api/stop_surveillance', methods=['POST'])
def stop_surveillance():
    """API endpoint to stop surveillance"""
    sentrix_system.stop_surveillance()
    return jsonify({'success': True})

@app.route('/api/stats')
def get_stats():
    """Get system statistics"""
    return jsonify(sentrix_system.stats)

@app.route('/api/detections')
def get_detections():
    """Get recent detections"""
    detections = sentrix_system.database.get_recent_detections(limit=50)
    return jsonify(detections)

@app.route('/api/search')
def search_detections():
    """Search detections"""
    query = request.args.get('q', '')
    results = sentrix_system.database.search_detections(query)
    return jsonify(results)

@app.route('/video_feed')
def video_feed():
    """Video streaming route"""
    return Response(sentrix_system.get_video_stream(),
                    mimetype='multipart/x-mixed-replace; boundary=frame')

if __name__ == '__main__':
    # Create necessary directories
    os.makedirs('models', exist_ok=True)
    os.makedirs('dashboard/templates', exist_ok=True)
    os.makedirs('dashboard/static', exist_ok=True)
    
    print("Starting Sentrix - AI-Powered Vehicle Surveillance System")
    app.run(debug=True, host='0.0.0.0', port=5000, threaded=True)