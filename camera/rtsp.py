"""
RTSP Module - Handles RTSP camera stream capture
"""

import cv2
import numpy as np
import threading
import time
from typing import Optional
import urllib.parse

class RTSPCapture:
    """Handles RTSP stream capture from IP cameras"""
    
    def __init__(self, rtsp_url: str, width: int = 1280, height: int = 720, 
                 username: str = None, password: str = None):
        """
        Initialize RTSP capture
        
        Args:
            rtsp_url: RTSP stream URL
            width: Frame width
            height: Frame height 
            username: Authentication username
            password: Authentication password
        """
        self.rtsp_url = self._build_authenticated_url(rtsp_url, username, password)
        self.width = width
        self.height = height
        self.cap = None
        self.frame = None
        self.is_running = False
        self.lock = threading.Lock()
        self.reconnect_attempts = 0
        self.max_reconnect_attempts = 5
        
        self._initialize_stream()
    
    def _build_authenticated_url(self, url: str, username: str = None, password: str = None) -> str:
        """Build RTSP URL with authentication if provided"""
        if username and password:
            parsed = urllib.parse.urlparse(url)
            auth_url = f"{parsed.scheme}://{username}:{password}@{parsed.netloc}{parsed.path}"
            if parsed.query:
                auth_url += f"?{parsed.query}"
            return auth_url
        return url
    
    def _initialize_stream(self):
        """Initialize RTSP stream with optimal settings"""
        try:
            self.cap = cv2.VideoCapture(self.rtsp_url)
            
            if not self.cap.isOpened():
                raise Exception(f"Cannot open RTSP stream: {self.rtsp_url}")
            
            # Set stream properties for better performance
            self.cap.set(cv2.CAP_PROP_FRAME_WIDTH, self.width)
            self.cap.set(cv2.CAP_PROP_FRAME_HEIGHT, self.height)
            self.cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)  # Reduce buffer to minimize latency
            self.cap.set(cv2.CAP_PROP_FPS, 25)
            
            # Additional RTSP-specific settings
            self.cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc('H','2','6','4'))
            
            print(f"RTSP stream initialized: {self.rtsp_url}")
            self.reconnect_attempts = 0
            
        except Exception as e:
            print(f"Error initializing RTSP stream: {e}")
            raise
    
    def start_capture(self):
        """Start continuous frame capture in background thread"""
        if self.is_running:
            return
        
        self.is_running = True
        self.capture_thread = threading.Thread(target=self._capture_loop)
        self.capture_thread.daemon = True
        self.capture_thread.start()
        print("RTSP capture started")
    
    def _capture_loop(self):
        """Background thread for continuous frame capture with reconnection logic"""
        consecutive_failures = 0
        max_consecutive_failures = 30  # ~1 second at 30fps
        
        while self.is_running:
            try:
                if not self.cap or not self.cap.isOpened():
                    self._reconnect()
                    continue
                
                ret, frame = self.cap.read()
                if ret and frame is not None:
                    with self.lock:
                        self.frame = frame.copy()
                    consecutive_failures = 0
                else:
                    consecutive_failures += 1
                    if consecutive_failures >= max_consecutive_failures:
                        print("Too many consecutive frame failures, attempting reconnection...")
                        self._reconnect()
                        consecutive_failures = 0
                    time.sleep(0.033)  # Short delay on failure
                    
            except Exception as e:
                print(f"Error in capture loop: {e}")
                self._reconnect()
                time.sleep(1)  # Wait before retry
    
    def _reconnect(self):
        """Attempt to reconnect to RTSP stream"""
        if self.reconnect_attempts >= self.max_reconnect_attempts:
            print(f"Max reconnection attempts ({self.max_reconnect_attempts}) reached")
            return False
        
        self.reconnect_attempts += 1
        print(f"Reconnecting to RTSP stream (attempt {self.reconnect_attempts})...")
        
        try:
            if self.cap:
                self.cap.release()
            
            time.sleep(2)  # Wait before reconnection
            self.cap = cv2.VideoCapture(self.rtsp_url)
            
            if self.cap.isOpened():
                # Reset stream properties
                self.cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
                self.cap.set(cv2.CAP_PROP_FPS, 25)
                print("RTSP stream reconnected successfully")
                return True
            else:
                print("Failed to reconnect to RTSP stream")
                return False
                
        except Exception as e:
            print(f"Reconnection error: {e}")
            return False
    
    def get_frame(self) -> Optional[np.ndarray]:
        """
        Get the latest frame from RTSP stream
        
        Returns:
            Latest frame as numpy array or None if no frame available
        """
        if not self.is_running:
            self.start_capture()
        
        with self.lock:
            if self.frame is not None:
                return self.frame.copy()
        
        # Fallback to direct capture
        if self.cap and self.cap.isOpened():
            ret, frame = self.cap.read()
            if ret:
                return frame
        
        return None
    
    def get_stream_info(self) -> dict:
        """Get stream information and settings"""
        if not self.cap:
            return {}
        
        return {
            'rtsp_url': self.rtsp_url.split('@')[-1] if '@' in self.rtsp_url else self.rtsp_url,  # Hide credentials
            'width': int(self.cap.get(cv2.CAP_PROP_FRAME_WIDTH)) if self.cap.isOpened() else 0,
            'height': int(self.cap.get(cv2.CAP_PROP_FRAME_HEIGHT)) if self.cap.isOpened() else 0,
            'fps': self.cap.get(cv2.CAP_PROP_FPS) if self.cap.isOpened() else 0,
            'backend': self.cap.getBackendName() if self.cap.isOpened() else 'Unknown',
            'is_opened': self.cap.isOpened() if self.cap else False,
            'reconnect_attempts': self.reconnect_attempts
        }
    
    def set_resolution(self, width: int, height: int):
        """Change stream resolution"""
        if self.cap and self.cap.isOpened():
            self.cap.set(cv2.CAP_PROP_FRAME_WIDTH, width)
            self.cap.set(cv2.CAP_PROP_FRAME_HEIGHT, height)
            self.width = width
            self.height = height
            print(f"RTSP resolution changed to {width}x{height}")
    
    def release(self):
        """Release stream resources"""
        self.is_running = False
        
        if hasattr(self, 'capture_thread'):
            self.capture_thread.join(timeout=3)
        
        if self.cap:
            self.cap.release()
            print("RTSP stream released")
    
    def __del__(self):
        """Destructor to ensure resources are released"""
        self.release()

# Common RTSP URL formats
RTSP_URL_FORMATS = {
    'hikvision': 'rtsp://{username}:{password}@{ip}:{port}/Streaming/Channels/101',
    'dahua': 'rtsp://{username}:{password}@{ip}:{port}/cam/realmonitor?channel=1&subtype=0',
    'axis': 'rtsp://{username}:{password}@{ip}:{port}/axis-media/media.amp',
    'foscam': 'rtsp://{username}:{password}@{ip}:{port}/videoMain',
    'generic': 'rtsp://{username}:{password}@{ip}:{port}/stream'
}

def build_rtsp_url(camera_type: str, ip: str, port: int = 554, 
                   username: str = 'admin', password: str = 'admin') -> str:
    """
    Build RTSP URL for common camera brands
    
    Args:
        camera_type: Type of camera ('hikvision', 'dahua', 'axis', etc.)
        ip: Camera IP address
        port: RTSP port (default: 554)
        username: Authentication username
        password: Authentication password
    
    Returns:
        Complete RTSP URL
    """
    if camera_type.lower() in RTSP_URL_FORMATS:
        url_format = RTSP_URL_FORMATS[camera_type.lower()]
        return url_format.format(username=username, password=password, ip=ip, port=port)
    else:
        return RTSP_URL_FORMATS['generic'].format(username=username, password=password, ip=ip, port=port)

# Test function
def test_rtsp(rtsp_url: str = None):
    """Test RTSP functionality"""
    if not rtsp_url:
        rtsp_url = input("Enter RTSP URL: ")
    
    try:
        camera = RTSPCapture(rtsp_url)
        
        print("Testing RTSP capture...")
        print("Stream info:", camera.get_stream_info())
        
        # Display frames for 30 seconds
        start_time = time.time()
        frame_count = 0
        
        while time.time() - start_time < 30:
            frame = camera.get_frame()
            if frame is not None:
                frame_count += 1
                # Resize for display if too large
                display_frame = cv2.resize(frame, (960, 540))
                cv2.imshow('Sentrix RTSP Test', display_frame)
                
                if cv2.waitKey(1) & 0xFF == ord('q'):
                    break
            time.sleep(0.033)  # ~30 FPS
        
        print(f"Captured {frame_count} frames in {time.time() - start_time:.1f} seconds")
        cv2.destroyAllWindows()
        camera.release()
        print("RTSP test completed")
        
    except Exception as e:
        print(f"RTSP test failed: {e}")

if __name__ == "__main__":
    test_rtsp()