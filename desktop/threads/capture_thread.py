"""
Capture Thread

Handles continuous frame capture from camera sources (webcam, RTSP, video files).
"""

import logging
import time
import threading
from typing import Union, Optional
import cv2
import numpy as np
from PyQt6.QtCore import QThread, pyqtSignal, pyqtSlot

logger = logging.getLogger(__name__)

class CaptureThread(QThread):
    """
    Thread for continuously capturing frames from video sources.
    
    Supports:
    - Webcam (integer index)
    - RTSP streams (URL string)
    - Video files (file path string)
    """
    
    # Signals
    frame_ready = pyqtSignal(object)  # np.ndarray
    error_occurred = pyqtSignal(str)  # Error message
    fps_updated = pyqtSignal(float)   # Current FPS
    
    def __init__(self, source: Union[str, int], fps_limit: int = 30, parent=None):
        super().__init__(parent)
        
        self.source = source
        self.fps_limit = fps_limit
        self.frame_delay = 1.0 / fps_limit if fps_limit > 0 else 0
        
        # Thread control
        self._stop_event = threading.Event()
        self._is_running = False
        
        # OpenCV capture object
        self._cap = None
        
        # Statistics
        self._frame_count = 0
        self._start_time = None
        self._last_fps_update = 0
        
        # Reconnection settings
        self._max_reconnect_attempts = 3
        self._reconnect_delay = 1.0
        
        logger.info(f"Capture thread created for source: {source}")
    
    def run(self):
        """Main thread execution loop."""
        try:
            self._is_running = True
            self._start_time = time.time()
            
            # Initialize capture
            if not self._initialize_capture():
                return
            
            logger.info(f"Started capture from source: {self.source}")
            
            # Main capture loop
            while not self._stop_event.is_set() and self._is_running:
                try:
                    success = self._capture_frame()
                    if not success:
                        if not self._handle_capture_failure():
                            break
                    
                    # Throttle frame rate
                    if self.frame_delay > 0:
                        time.sleep(self.frame_delay)
                
                except Exception as e:
                    logger.error(f"Error in capture loop: {e}")
                    self.error_occurred.emit(f"Capture error: {str(e)}")
                    time.sleep(0.1)  # Brief pause before continuing
            
        except Exception as e:
            logger.error(f"Fatal error in capture thread: {e}", exc_info=True)
            self.error_occurred.emit(f"Fatal capture error: {str(e)}")
        
        finally:
            self._cleanup()
            self._is_running = False
            logger.info("Capture thread stopped")
    
    def stop(self):
        """Stop the capture thread gracefully."""
        logger.info("Stopping capture thread...")
        self._stop_event.set()
        self._is_running = False
        
        # Wait for thread to finish (with timeout)
        if self.isRunning():
            if not self.wait(5000):  # 5 second timeout
                logger.warning("Capture thread did not stop gracefully, terminating")
                self.terminate()
                self.wait()
    
    def _initialize_capture(self) -> bool:
        """Initialize the OpenCV capture object."""
        try:
            if isinstance(self.source, int):
                # Force DirectShow on Windows — MSMF fails with virtual cameras (e.g. Iriun)
                self._cap = cv2.VideoCapture(self.source, cv2.CAP_DSHOW)
                logger.info(f"Initializing webcam {self.source} (DirectShow)")
            else:
                self._cap = cv2.VideoCapture(str(self.source))
                logger.info(f"Initializing video source: {self.source}")
            
            if not self._cap or not self._cap.isOpened():
                error_msg = f"Failed to open video source: {self.source}"
                logger.error(error_msg)
                self.error_occurred.emit(error_msg)
                return False
            
            # Configure capture properties
            self._configure_capture()
            
            # Test read a frame
            ret, frame = self._cap.read()
            if not ret or frame is None:
                error_msg = f"Cannot read frames from source: {self.source}"
                logger.error(error_msg)
                self.error_occurred.emit(error_msg)
                return False
            
            logger.info(f"Capture initialized successfully: {frame.shape}")
            return True
            
        except Exception as e:
            error_msg = f"Error initializing capture: {str(e)}"
            logger.error(error_msg)
            self.error_occurred.emit(error_msg)
            return False
    
    def _configure_capture(self):
        """Configure capture object properties."""
        try:
            if self._cap and self._cap.isOpened():
                # Set buffer size to reduce latency
                self._cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
                
                # Set reasonable resolution for webcams
                if isinstance(self.source, int):
                    self._cap.set(cv2.CAP_PROP_FRAME_WIDTH, 1280)
                    self._cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 720)
                
                # Set FPS if supported
                if self.fps_limit > 0:
                    self._cap.set(cv2.CAP_PROP_FPS, self.fps_limit)
                
                # Log actual properties
                width = int(self._cap.get(cv2.CAP_PROP_FRAME_WIDTH))
                height = int(self._cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
                fps = self._cap.get(cv2.CAP_PROP_FPS)
                
                logger.info(f"Capture properties: {width}x{height} @ {fps} FPS")
                
        except Exception as e:
            logger.warning(f"Error configuring capture properties: {e}")
    
    def _capture_frame(self) -> bool:
        """
        Capture and emit a single frame.
        
        Returns:
            True if successful, False if failed
        """
        try:
            if not self._cap or not self._cap.isOpened():
                return False
            
            ret, frame = self._cap.read()
            
            if not ret or frame is None:
                logger.warning("Failed to read frame")
                return False
            
            # Emit the frame
            self.frame_ready.emit(frame)
            
            # Update statistics
            self._frame_count += 1
            self._update_fps_stats()
            
            return True
            
        except Exception as e:
            logger.error(f"Error capturing frame: {e}")
            return False
    
    def _update_fps_stats(self):
        """Update and emit FPS statistics."""
        try:
            current_time = time.time()
            
            # Update FPS every second
            if current_time - self._last_fps_update >= 1.0:
                if self._start_time:
                    elapsed = current_time - self._start_time
                    if elapsed > 0:
                        fps = self._frame_count / elapsed
                        self.fps_updated.emit(fps)
                        logger.debug(f"FPS: {fps:.1f}")
                
                self._last_fps_update = current_time
                
        except Exception as e:
            logger.error(f"Error updating FPS stats: {e}")
    
    def _handle_capture_failure(self) -> bool:
        """
        Handle capture failure with reconnection attempts.
        
        Returns:
            True if reconnection successful, False if giving up
        """
        logger.warning("Capture failure detected, attempting reconnection...")
        self.error_occurred.emit("Camera connection lost - attempting to reconnect...")
        
        for attempt in range(1, self._max_reconnect_attempts + 1):
            if self._stop_event.is_set():
                return False
            
            logger.info(f"Reconnection attempt {attempt}/{self._max_reconnect_attempts}")
            
            # Clean up current capture
            self._cleanup_capture()
            
            # Wait before retry
            time.sleep(self._reconnect_delay)
            
            # Try to reinitialize
            if self._initialize_capture():
                logger.info("Reconnection successful")
                self.error_occurred.emit("")  # Clear error message
                return True
            
            # Exponential backoff for retry delay
            self._reconnect_delay = min(self._reconnect_delay * 2, 10.0)
        
        # All reconnection attempts failed
        error_msg = f"Failed to reconnect to {self.source} after {self._max_reconnect_attempts} attempts"
        logger.error(error_msg)
        self.error_occurred.emit(error_msg)
        return False
    
    def _cleanup_capture(self):
        """Clean up the capture object."""
        try:
            if self._cap:
                self._cap.release()
                self._cap = None
                
        except Exception as e:
            logger.error(f"Error cleaning up capture: {e}")
    
    def _cleanup(self):
        """Clean up resources on thread exit."""
        try:
            self._cleanup_capture()
            logger.debug("Capture thread cleanup completed")
            
        except Exception as e:
            logger.error(f"Error during capture thread cleanup: {e}")
    
    def get_source_info(self) -> dict:
        """
        Get information about the current source.
        
        Returns:
            Dict with source information
        """
        info = {
            'source': self.source,
            'fps_limit': self.fps_limit,
            'is_running': self._is_running,
            'frame_count': self._frame_count
        }
        
        if self._cap and self._cap.isOpened():
            try:
                info.update({
                    'width': int(self._cap.get(cv2.CAP_PROP_FRAME_WIDTH)),
                    'height': int(self._cap.get(cv2.CAP_PROP_FRAME_HEIGHT)),
                    'fps': self._cap.get(cv2.CAP_PROP_FPS),
                    'backend': self._cap.getBackendName() if hasattr(self._cap, 'getBackendName') else 'Unknown'
                })
            except Exception as e:
                logger.error(f"Error getting capture info: {e}")
        
        return info