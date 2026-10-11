"""
Alert Engine Module for Sentrix surveillance system
"""

import json
import time
from datetime import datetime, timedelta
from typing import Dict, List, Any, Optional, Callable
from collections import defaultdict, deque
import threading
import smtplib
from email.mime.text import MIMEText as MimeText
from email.mime.multipart import MIMEMultipart as MimeMultipart
from pathlib import Path

class AlertEngine:
    """Alert engine for detecting suspicious activities and generating notifications"""
    
    def __init__(self, config_file: str = None):
        """
        Initialize alert engine
        
        Args:
            config_file: Path to alert configuration file
        """
        self.vehicle_history = defaultdict(list)  # Track vehicle appearances
        self.blacklist = set()  # Blacklisted plate numbers
        self.whitelist = set()  # Whitelisted plate numbers
        self.alert_rules = {}
        self.alert_callbacks = []
        self.lock = threading.Lock()
        
        # Load configuration
        self._load_config(config_file)
        
        # Statistics
        self.stats = {
            'total_alerts': 0,
            'alerts_by_type': defaultdict(int),
            'last_alert_time': None
        }
        
        print("Alert engine initialized")
    
    def _load_config(self, config_file: str = None):
        """Load alert configuration"""
        try:
            if config_file and Path(config_file).exists():
                with open(config_file, 'r') as f:
                    config = json.load(f)
            else:
                # Default configuration
                config = self._get_default_config()
            
            self.alert_rules = config.get('alert_rules', {})
            self.blacklist = set(config.get('blacklist', []))
            self.whitelist = set(config.get('whitelist', []))
            
            # Email settings
            self.email_settings = config.get('email_settings', {})
            
            print(f"Alert configuration loaded: {len(self.alert_rules)} rules")
            
        except Exception as e:
            print(f"Error loading alert config: {e}")
            self.alert_rules = self._get_default_config()['alert_rules']
    
    def _get_default_config(self) -> Dict[str, Any]:
        """Get default alert configuration"""
        return {
            'alert_rules': {
                'repeated_vehicle': {
                    'enabled': True,
                    'threshold': 3,
                    'time_window_minutes': 60,
                    'description': 'Vehicle appears multiple times within time window'
                },
                'blacklisted_vehicle': {
                    'enabled': True,
                    'description': 'Vehicle is in blacklist'
                },
                'unknown_vehicle': {
                    'enabled': True,
                    'min_confidence': 0.5,
                    'description': 'Vehicle with low OCR confidence'
                },
                'suspicious_timing': {
                    'enabled': False,
                    'restricted_hours': [22, 23, 0, 1, 2, 3, 4, 5],
                    'description': 'Vehicle detected during restricted hours'
                },
                'rapid_entry_exit': {
                    'enabled': True,
                    'max_interval_minutes': 5,
                    'description': 'Vehicle enters and exits quickly'
                }
            },
            'blacklist': [],
            'whitelist': [],
            'email_settings': {
                'enabled': False,
                'smtp_server': 'smtp.gmail.com',
                'smtp_port': 587,
                'username': '',
                'password': '',
                'recipients': []
            }
        }
    
    def check_alerts(self, detection_data: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """
        Check if detection triggers any alerts
        
        Args:
            detection_data: Vehicle detection information
            
        Returns:
            Alert information if triggered, None otherwise
        """
        try:
            with self.lock:
                plate_number = detection_data.get('plate_number')
                if not plate_number:
                    return None
                
                # Update vehicle history
                self._update_vehicle_history(plate_number, detection_data)
                
                # Check all alert rules
                alerts = []
                
                if self.alert_rules.get('blacklisted_vehicle', {}).get('enabled'):
                    alert = self._check_blacklisted_vehicle(detection_data)
                    if alert:
                        alerts.append(alert)
                
                if self.alert_rules.get('repeated_vehicle', {}).get('enabled'):
                    alert = self._check_repeated_vehicle(detection_data)
                    if alert:
                        alerts.append(alert)
                
                if self.alert_rules.get('unknown_vehicle', {}).get('enabled'):
                    alert = self._check_unknown_vehicle(detection_data)
                    if alert:
                        alerts.append(alert)
                
                if self.alert_rules.get('suspicious_timing', {}).get('enabled'):
                    alert = self._check_suspicious_timing(detection_data)
                    if alert:
                        alerts.append(alert)
                
                if self.alert_rules.get('rapid_entry_exit', {}).get('enabled'):
                    alert = self._check_rapid_entry_exit(detection_data)
                    if alert:
                        alerts.append(alert)
                
                # Process alerts
                if alerts:
                    combined_alert = self._combine_alerts(alerts, detection_data)
                    self._process_alert(combined_alert)
                    return combined_alert
                
                return None
                
        except Exception as e:
            print(f"Error checking alerts: {e}")
            return None
    
    def _update_vehicle_history(self, plate_number: str, detection_data: Dict[str, Any]):
        """Update vehicle appearance history"""
        timestamp = datetime.fromisoformat(detection_data.get('timestamp', datetime.now().isoformat()))
        
        # Add current detection
        self.vehicle_history[plate_number].append({
            'timestamp': timestamp,
            'data': detection_data
        })
        
        # Clean old entries (keep only last 24 hours)
        cutoff_time = timestamp - timedelta(hours=24)
        self.vehicle_history[plate_number] = [
            entry for entry in self.vehicle_history[plate_number]
            if entry['timestamp'] > cutoff_time
        ]
    
    def _check_blacklisted_vehicle(self, detection_data: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """Check if vehicle is blacklisted"""
        plate_number = detection_data.get('plate_number')
        
        if plate_number and plate_number in self.blacklist:
            return {
                'type': 'blacklisted_vehicle',
                'severity': 'high',
                'message': f'Blacklisted vehicle detected: {plate_number}',
                'plate_number': plate_number
            }
        
        return None
    
    def _check_repeated_vehicle(self, detection_data: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """Check for repeated vehicle appearances"""
        plate_number = detection_data.get('plate_number')
        if not plate_number:
            return None
        
        rule = self.alert_rules.get('repeated_vehicle', {})
        threshold = rule.get('threshold', 3)
        time_window = rule.get('time_window_minutes', 60)
        
        # Check appearances within time window
        current_time = datetime.fromisoformat(detection_data.get('timestamp', datetime.now().isoformat()))
        window_start = current_time - timedelta(minutes=time_window)
        
        appearances = [
            entry for entry in self.vehicle_history.get(plate_number, [])
            if entry['timestamp'] > window_start
        ]
        
        if len(appearances) >= threshold:
            return {
                'type': 'repeated_vehicle',
                'severity': 'medium',
                'message': f'Vehicle {plate_number} appeared {len(appearances)} times in {time_window} minutes',
                'plate_number': plate_number,
                'appearance_count': len(appearances)
            }
        
        return None
    
    def _check_unknown_vehicle(self, detection_data: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """Check for vehicles with low recognition confidence"""
        rule = self.alert_rules.get('unknown_vehicle', {})
        min_confidence = rule.get('min_confidence', 0.5)
        
        confidence = detection_data.get('confidence', 1.0)
        plate_number = detection_data.get('plate_number')
        
        if confidence < min_confidence and plate_number:
            return {
                'type': 'unknown_vehicle',
                'severity': 'low',
                'message': f'Low confidence detection: {plate_number} (confidence: {confidence:.2f})',
                'plate_number': plate_number,
                'confidence': confidence
            }
        
        return None
    
    def _check_suspicious_timing(self, detection_data: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """Check for detections during restricted hours"""
        rule = self.alert_rules.get('suspicious_timing', {})
        restricted_hours = rule.get('restricted_hours', [])
        
        if not restricted_hours:
            return None
        
        timestamp = datetime.fromisoformat(detection_data.get('timestamp', datetime.now().isoformat()))
        current_hour = timestamp.hour
        
        if current_hour in restricted_hours:
            plate_number = detection_data.get('plate_number')
            return {
                'type': 'suspicious_timing',
                'severity': 'medium',
                'message': f'Vehicle {plate_number} detected during restricted hours ({current_hour:02d}:00)',
                'plate_number': plate_number,
                'hour': current_hour
            }
        
        return None
    
    def _check_rapid_entry_exit(self, detection_data: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """Check for rapid entry and exit patterns"""
        plate_number = detection_data.get('plate_number')
        if not plate_number:
            return None
        
        rule = self.alert_rules.get('rapid_entry_exit', {})
        max_interval = rule.get('max_interval_minutes', 5)
        
        # Look for pattern: detection -> gap -> detection within short interval
        appearances = self.vehicle_history.get(plate_number, [])
        if len(appearances) >= 2:
            # Check last two appearances
            last_two = sorted(appearances, key=lambda x: x['timestamp'])[-2:]
            time_diff = (last_two[1]['timestamp'] - last_two[0]['timestamp']).total_seconds() / 60
            
            if time_diff <= max_interval:
                return {
                    'type': 'rapid_entry_exit',
                    'severity': 'medium',
                    'message': f'Vehicle {plate_number} rapid entry/exit pattern ({time_diff:.1f} minutes)',
                    'plate_number': plate_number,
                    'interval_minutes': time_diff
                }
        
        return None
    
    def _combine_alerts(self, alerts: List[Dict[str, Any]], detection_data: Dict[str, Any]) -> Dict[str, Any]:
        """Combine multiple alerts into single alert"""
        if len(alerts) == 1:
            combined = alerts[0]
        else:
            # Combine multiple alerts
            alert_types = [alert['type'] for alert in alerts]
            severities = [alert['severity'] for alert in alerts]
            
            # Determine highest severity
            severity_order = {'low': 1, 'medium': 2, 'high': 3}
            max_severity = max(severities, key=lambda x: severity_order.get(x, 0))
            
            combined = {
                'type': 'multiple_alerts',
                'severity': max_severity,
                'message': f'Multiple alerts triggered: {", ".join(alert_types)}',
                'sub_alerts': alerts,
                'plate_number': detection_data.get('plate_number')
            }
        
        # Add common fields
        combined.update({
            'timestamp': datetime.now().isoformat(),
            'detection_data': detection_data,
            'camera_id': detection_data.get('camera_id', 'unknown')
        })
        
        return combined
    
    def _process_alert(self, alert: Dict[str, Any]):
        """Process triggered alert"""
        try:
            # Update statistics
            self.stats['total_alerts'] += 1
            self.stats['alerts_by_type'][alert['type']] += 1
            self.stats['last_alert_time'] = alert['timestamp']
            
            # Log alert
            print(f"ALERT [{alert['severity'].upper()}]: {alert['message']}")
            
            # Call registered callbacks
            for callback in self.alert_callbacks:
                try:
                    callback(alert)
                except Exception as e:
                    print(f"Error in alert callback: {e}")
            
            # Send email notification if configured
            if self.email_settings.get('enabled'):
                self._send_email_alert(alert)
            
        except Exception as e:
            print(f"Error processing alert: {e}")
    
    def _send_email_alert(self, alert: Dict[str, Any]):
        """Send email notification for alert"""
        try:
            settings = self.email_settings
            
            # Create message
            msg = MimeMultipart()
            msg['From'] = settings.get('username')
            msg['To'] = ', '.join(settings.get('recipients', []))
            msg['Subject'] = f"Sentrix Alert: {alert['type']}"
            
            # Email body
            body = f"""
            Sentrix Surveillance Alert
            
            Alert Type: {alert['type']}
            Severity: {alert['severity']}
            Message: {alert['message']}
            Timestamp: {alert['timestamp']}
            Camera: {alert.get('camera_id', 'unknown')}
            
            Detection Details:
            - Plate Number: {alert.get('plate_number', 'N/A')}
            - Vehicle Type: {alert.get('detection_data', {}).get('vehicle_type', 'N/A')}
            - Color: {alert.get('detection_data', {}).get('color', 'N/A')}
            - Make/Model: {alert.get('detection_data', {}).get('make', 'N/A')} {alert.get('detection_data', {}).get('model', 'N/A')}
            
            This is an automated alert from Sentrix surveillance system.
            """
            
            msg.attach(MimeText(body, 'plain'))
            
            # Send email
            server = smtplib.SMTP(settings.get('smtp_server'), settings.get('smtp_port'))
            server.starttls()
            server.login(settings.get('username'), settings.get('password'))
            text = msg.as_string()
            server.sendmail(settings.get('username'), settings.get('recipients'), text)
            server.quit()
            
            print(f"Email alert sent for {alert['type']}")
            
        except Exception as e:
            print(f"Error sending email alert: {e}")
    
    def register_alert_callback(self, callback: Callable[[Dict[str, Any]], None]):
        """Register callback function to be called when alert is triggered"""
        self.alert_callbacks.append(callback)
        print("Alert callback registered")
    
    def add_to_blacklist(self, plate_number: str):
        """Add plate number to blacklist"""
        with self.lock:
            self.blacklist.add(plate_number.upper())
            print(f"Added {plate_number} to blacklist")
    
    def remove_from_blacklist(self, plate_number: str):
        """Remove plate number from blacklist"""
        with self.lock:
            self.blacklist.discard(plate_number.upper())
            print(f"Removed {plate_number} from blacklist")
    
    def add_to_whitelist(self, plate_number: str):
        """Add plate number to whitelist"""
        with self.lock:
            self.whitelist.add(plate_number.upper())
            print(f"Added {plate_number} to whitelist")
    
    def remove_from_whitelist(self, plate_number: str):
        """Remove plate number from whitelist"""
        with self.lock:
            self.whitelist.discard(plate_number.upper())
            print(f"Removed {plate_number} from whitelist")
    
    def update_alert_rule(self, rule_name: str, rule_config: Dict[str, Any]):
        """Update alert rule configuration"""
        with self.lock:
            if rule_name in self.alert_rules:
                self.alert_rules[rule_name].update(rule_config)
                print(f"Updated alert rule: {rule_name}")
            else:
                print(f"Alert rule not found: {rule_name}")
    
    def get_vehicle_history(self, plate_number: str, hours: int = 24) -> List[Dict[str, Any]]:
        """Get detection history for a specific vehicle"""
        with self.lock:
            if plate_number not in self.vehicle_history:
                return []
            
            cutoff_time = datetime.now() - timedelta(hours=hours)
            return [
                entry for entry in self.vehicle_history[plate_number]
                if entry['timestamp'] > cutoff_time
            ]
    
    def get_alert_statistics(self) -> Dict[str, Any]:
        """Get alert engine statistics"""
        with self.lock:
            return {
                **self.stats,
                'active_rules': len([rule for rule in self.alert_rules.values() if rule.get('enabled')]),
                'blacklisted_vehicles': len(self.blacklist),
                'whitelisted_vehicles': len(self.whitelist),
                'tracked_vehicles': len(self.vehicle_history)
            }
    
    def save_config(self, config_file: str):
        """Save current configuration to file"""
        try:
            config = {
                'alert_rules': self.alert_rules,
                'blacklist': list(self.blacklist),
                'whitelist': list(self.whitelist),
                'email_settings': self.email_settings
            }
            
            with open(config_file, 'w') as f:
                json.dump(config, f, indent=2)
            
            print(f"Configuration saved to {config_file}")
            
        except Exception as e:
            print(f"Error saving configuration: {e}")
    
    def clear_vehicle_history(self, older_than_hours: int = 24):
        """Clear old vehicle history entries"""
        with self.lock:
            cutoff_time = datetime.now() - timedelta(hours=older_than_hours)
            
            for plate_number in list(self.vehicle_history.keys()):
                self.vehicle_history[plate_number] = [
                    entry for entry in self.vehicle_history[plate_number]
                    if entry['timestamp'] > cutoff_time
                ]
                
                # Remove empty entries
                if not self.vehicle_history[plate_number]:
                    del self.vehicle_history[plate_number]
            
            print(f"Cleared vehicle history older than {older_than_hours} hours")
    
    def get_alert_engine_info(self) -> Dict[str, Any]:
        """Get alert engine configuration information"""
        return {
            'total_rules': len(self.alert_rules),
            'enabled_rules': len([rule for rule in self.alert_rules.values() if rule.get('enabled')]),
            'blacklist_size': len(self.blacklist),
            'whitelist_size': len(self.whitelist),
            'email_notifications': self.email_settings.get('enabled', False),
            'callbacks_registered': len(self.alert_callbacks)
        }

    def check_watchlist(self, detection_data: Dict[str, Any],
                        watchlist: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        """
        Check whether a detection matches any watchlist entry.

        Args:
            detection_data: DetectionRecord dict (read-only; not mutated)
            watchlist:      List of WatchlistEntry dicts (read-only; not mutated)

        Returns:
            Alert dict if a match is found, None otherwise.
        """
        plate = detection_data.get('plate_number')
        if not plate or not str(plate).strip():
            return None

        if not watchlist:
            return None

        plate_upper = str(plate).upper().strip()

        for entry in watchlist:
            entry_plate = str(entry.get('plate_number', '')).upper().strip()
            if not entry_plate:
                continue

            if plate_upper != entry_plate:
                continue

            # Plate matches -- now check optional colour constraint
            entry_color = str(entry.get('color', '')).strip()
            if entry_color:
                detection_color = str(detection_data.get('color', '')).strip()
                if entry_color.lower() != detection_color.lower():
                    continue   # Colour mismatch -- keep looking

            # Match found
            return {
                'type':           'watchlist_hit',
                'severity':       'high',
                'label':          entry.get('label', ''),
                'plate':          plate_upper,
                'color':          detection_data.get('color', ''),
                'message':        f"{entry.get('label', 'Watchlist vehicle')} has arrived! Plate: {plate_upper}",
                'timestamp':      datetime.now().isoformat(),
                'detection_data': detection_data,   # original dict, not a copy
            }

        return None

# Test function
def test_alert_engine():
    """Test alert engine functionality"""
    # Create alert engine
    alert_engine = AlertEngine()
    
    print("Testing alert engine...")
    print("Alert engine info:", alert_engine.get_alert_engine_info())
    
    # Register test callback
    def test_callback(alert):
        print(f"CALLBACK RECEIVED: {alert['type']} - {alert['message']}")
    
    alert_engine.register_alert_callback(test_callback)
    
    # Test blacklist
    alert_engine.add_to_blacklist('ABC123')
    
    # Test detection with blacklisted vehicle
    test_detection_blacklist = {
        'plate_number': 'ABC123',
        'color': 'red',
        'make': 'toyota',
        'model': 'camry',
        'vehicle_type': 'car',
        'timestamp': datetime.now().isoformat(),
        'camera_id': 'cam_001',
        'confidence': 0.95
    }
    
    alert = alert_engine.check_alerts(test_detection_blacklist)
    if alert:
        print(f"Blacklist alert triggered: {alert}")
    
    # Test repeated vehicle detection
    test_detection_repeat = {
        'plate_number': 'XYZ789',
        'color': 'blue',
        'make': 'honda',
        'model': 'civic',
        'vehicle_type': 'car',
        'timestamp': datetime.now().isoformat(),
        'camera_id': 'cam_001',
        'confidence': 0.88
    }
    
    # Simulate multiple detections
    for i in range(4):
        test_detection_repeat['timestamp'] = datetime.now().isoformat()
        alert = alert_engine.check_alerts(test_detection_repeat)
        if alert:
            print(f"Repeated vehicle alert triggered: {alert}")
        time.sleep(1)
    
    # Test low confidence detection
    test_detection_low_conf = {
        'plate_number': 'DEF456',
        'color': 'white',
        'make': 'maruti',
        'model': 'swift',
        'vehicle_type': 'car',
        'timestamp': datetime.now().isoformat(),
        'camera_id': 'cam_001',
        'confidence': 0.3
    }
    
    alert = alert_engine.check_alerts(test_detection_low_conf)
    if alert:
        print(f"Low confidence alert triggered: {alert}")
    
    # Get statistics
    stats = alert_engine.get_alert_statistics()
    print(f"Alert statistics: {stats}")
    
    # Get vehicle history
    history = alert_engine.get_vehicle_history('XYZ789')
    print(f"Vehicle history for XYZ789: {len(history)} entries")
    
    print("Alert engine test completed")

if __name__ == "__main__":
    test_alert_engine()