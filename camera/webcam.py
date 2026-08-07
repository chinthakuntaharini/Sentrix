"""
Webcam Module - Handles webcam video capture
"""

import cv2
import numpy as np
import threading
import time
from typing import Optional

class WebcamCapture:
    """Handles webcam video capture and frame processing"""
    
    def __init__(self, camera_id: int = 0, width: int = 1280, height: int = 720):
        """
        Initialize webcam capture
        
        Args:
            camera_id: Camera device ID (default: 0)
            width: Frame width
            height: Frame height
        """
        self.camera_id = camera_id
        self.width = width
        self.height = height
        self.cap = None
        self.frame = None
        self.is_running = False
        self.lock = threading.Lock()
        
        self._initialize_camera()
    
    def _initialize_camera(self):
        """Initialize camera with optimal settings"""
        try:
            self.cap = cv2.VideoCapture(self.camera_id)
            if not self.cap.isOpened():
                raise Exception(f"Cannot open camera {self.camera_id}")
            
            # Set camera properties
            self.cap.set(cv2.CAP_PROP_FRAME_WIDTH, self.width)
            self.cap.set(cv2.CAP_PROP_FRAME_HEIGHT, self.height)
            self.cap.set(cv2.CAP_PROP_FPS, 30)
            self.cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
            
            # Enable auto-focus and exposure
            self.cap.set(cv2.CAP_PROP_AUTOFOCUS, 1)
            self.cap.set(cv2.CAP_PROP_AUTO_EXPOSURE, 1)
            
            print(f"Webcam initialized: {self.width}x{self.height}")
            
        except Exception as e:
            print(f"Error initializing webcam: {e}")
            raise
    
    def start_capture(self):
        """Start continuous frame capture in background thread"""
        if self.is_running:
            return
        
        self.is_running = True
        self.capture_thread = threading.Thread(target=self._capture_loop)
        self.capture_thread.daemon = True
        self.capture_thread.start()
        print("Webcam capture started")
    
    def _capture_loop(self):
        """Background thread for continuous frame capture"""
        while self.is_running and self.cap:
            ret, frame = self.cap.read()
            if ret:
                with self.lock:
                    self.frame = frame.copy()
            else:
                print("Failed to read frame from webcam")
                time.sleep(0.1)
    
    def get_frame(self) -> Optional[np.ndarray]:
        """
        Get the latest frame from webcam
        
        Returns:
            Latest frame as numpy array or None if no frame available
        """
        if not self.is_running:
            self.start_capture()
        
        with self.lock:
            if self.frame is not None:
                return self.frame.copy()
        
        # Fallback to direct capture if background capture isn't working
        if self.cap and self.cap.isOpened():
            ret, frame = self.cap.read()
            if ret:
                return frame
        
        return None
    
    def get_camera_info(self) -> dict:
        """Get camera information and settings"""
        if not self.cap:
            return {}
        
        return {
            'camera_id': self.camera_id,
            'width': int(self.cap.get(cv2.CAP_PROP_FRAME_WIDTH)),
            'height': int(self.cap.get(cv2.CAP_PROP_FRAME_HEIGHT)),
            'fps': self.cap.get(cv2.CAP_PROP_FPS),
            'backend': self.cap.getBackendName(),
            'is_opened': self.cap.isOpened()
        }
    
    def set_resolution(self, width: int, height: int):
        """Change camera resolution"""
        if self.cap:
            self.cap.set(cv2.CAP_PROP_FRAME_WIDTH, width)
            self.cap.set(cv2.CAP_PROP_FRAME_HEIGHT, height)
            self.width = width
            self.height = height
            print(f"Resolution changed to {width}x{height}")
    
    def release(self):
        """Release camera resources"""
        self.is_running = False
        
        if hasattr(self, 'capture_thread'):
            self.capture_thread.join(timeout=2)
        
        if self.cap:
            self.cap.release()
            print("Webcam released")
    
    def __del__(self):
        """Destructor to ensure resources are released"""
        self.release()

# Test function
def test_webcam():
    """Test webcam functionality"""
    camera = WebcamCapture()
    
    print("Testing webcam capture...")
    print("Camera info:", camera.get_camera_info())
    
    # Display frames for 10 seconds
    start_time = time.time()
    while time.time() - start_time < 10:
        frame = camera.get_frame()
        if frame is not None:
            cv2.imshow('Sentrix Webcam Test', frame)
            if cv2.waitKey(1) & 0xFF == ord('q'):
                break
        time.sleep(0.033)  # ~30 FPS
    
    cv2.destroyAllWindows()
    camera.release()
    print("Webcam test completed")

if __name__ == "__main__":
    test_webcam()