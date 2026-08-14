"""
Capture Thread

Handles continuous frame capture from:
  - Webcam (integer index) — uses DirectShow backend on Windows (fixes Iriun)
  - RTSP streams (URL string) — reconnects up to 3 times on drop
  - Video files (file path string) — loops at end of file, no reconnect logic
"""

import logging
import os
import time
import threading
from typing import Union
import cv2
import numpy as np
from PyQt6.QtCore import QThread, pyqtSignal

logger = logging.getLogger(__name__)

# Recognised video file extensions
_VIDEO_EXTENSIONS = {'.mp4', '.avi', '.mov', '.mkv', '.wmv', '.flv', '.webm', '.m4v', '.ts'}


def _is_video_file(source) -> bool:
    """Return True if source is a local video file path."""
    if isinstance(source, int):
        return False
    ext = os.path.splitext(str(source))[1].lower()
    return ext in _VIDEO_EXTENSIONS


class CaptureThread(QThread):
    """
    QThread that reads frames from a video source and emits them.

    Behaviour differs by source type:
    - Webcam / RTSP: on read failure, attempt reconnect up to 3 times then emit final error.
    - Video file: on EOF (read returns False), seek back to frame 0 and continue (loop).
      The loop can be disabled by setting `loop_video = False` before starting.
    """

    frame_ready    = pyqtSignal(object)  # np.ndarray
    error_occurred = pyqtSignal(str)     # error message (empty string = cleared)
    fps_updated    = pyqtSignal(float)   # current FPS

    def __init__(self, source: Union[str, int], fps_limit: int = 30, parent=None):
        super().__init__(parent)

        self.source      = source
        self.fps_limit   = fps_limit
        
        # Performance optimization: Better frame timing
        if fps_limit > 0:
            self.frame_delay = 1.0 / fps_limit
            self.target_frame_time = 1.0 / fps_limit
        else:
            self.frame_delay = 0
            self.target_frame_time = 0
            
        self.loop_video  = True   # loop video files by default

        self._is_file    = _is_video_file(source)
        self._stop_event = threading.Event()
        self._is_running = False
        self._cap        = None

        # Performance: Enhanced frame timing and adaptive processing
        self._last_frame_time = 0
        self._frames_skipped = 0
        self._total_frames_read = 0
        self._adaptive_delay = self.frame_delay

        # Stats
        self._frame_count          = 0
        self._start_time           = None
        self._last_fps_update      = 0

        # Reconnect (live sources only)
        self._max_reconnect_attempts = 3
        self._reconnect_delay        = 1.0

        logger.info(
            f"CaptureThread created: source={source!r}  "
            f"type={'file' if self._is_file else 'live'}  fps_limit={fps_limit}"
        )

    # ------------------------------------------------------------------
    # QThread entry point
    # ------------------------------------------------------------------

    def run(self):
        self._is_running = True
        self._start_time = time.time()

        if not self._initialize_capture():
            self._is_running = False
            return

        logger.info(f"Capture started: {self.source}")

        while not self._stop_event.is_set() and self._is_running:
            try:
                # Performance: Frame timing control
                current_time = time.time()
                
                # Skip frames if we're running too fast (performance optimization)
                if (self.target_frame_time > 0 and 
                    current_time - self._last_frame_time < self.target_frame_time):
                    time.sleep(0.001)  # Small sleep to prevent busy waiting
                    continue

                success = self._capture_frame()
                if not success:
                    if self._is_file:
                        # EOF — loop or stop
                        if self.loop_video and not self._stop_event.is_set():
                            logger.debug("Video EOF — looping")
                            self._cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
                            continue
                        else:
                            logger.info("Video file finished")
                            break
                    else:
                        # Live source failure → reconnect
                        if not self._handle_capture_failure():
                            break
                else:
                    self._last_frame_time = current_time

                # Adaptive sleep based on performance
                if self.frame_delay > 0:
                    elapsed_processing = time.time() - current_time
                    sleep_time = max(0, self.frame_delay - elapsed_processing)
                    if sleep_time > 0:
                        time.sleep(sleep_time)

            except Exception as e:
                logger.error(f"Capture loop error: {e}")
                self.error_occurred.emit(f"Capture error: {e}")
                time.sleep(0.1)

        self._cleanup()
        self._is_running = False
        logger.info("CaptureThread stopped")

    # ------------------------------------------------------------------
    # Public control
    # ------------------------------------------------------------------

    def stop(self):
        logger.info("Stopping CaptureThread…")
        self._stop_event.set()
        self._is_running = False
        if self.isRunning():
            if not self.wait(5000):
                logger.warning("CaptureThread did not stop in time, terminating")
                self.terminate()
                self.wait()

    # ------------------------------------------------------------------
    # Initialisation
    # ------------------------------------------------------------------

    def _initialize_capture(self) -> bool:
        try:
            if isinstance(self.source, int):
                # DirectShow avoids MSMF failures with virtual cameras (Iriun, OBS, etc.)
                self._cap = cv2.VideoCapture(self.source, cv2.CAP_DSHOW)
                logger.info(f"Opening webcam {self.source} via DirectShow")
            else:
                self._cap = cv2.VideoCapture(str(self.source))
                logger.info(f"Opening source: {self.source}")

            if not self._cap or not self._cap.isOpened():
                msg = f"Failed to open: {self.source}"
                logger.error(msg)
                self.error_occurred.emit(msg)
                return False

            self._configure_capture()

            # Test-read one frame
            ret, frame = self._cap.read()
            if not ret or frame is None:
                msg = f"Cannot read first frame from: {self.source}"
                logger.error(msg)
                self.error_occurred.emit(msg)
                return False

            # For video files, seek back to start after the test read
            if self._is_file:
                self._cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
                total = int(self._cap.get(cv2.CAP_PROP_FRAME_COUNT))
                native_fps = self._cap.get(cv2.CAP_PROP_FPS)
                logger.info(
                    f"Video file: {frame.shape}  {total} frames @ {native_fps:.1f} fps"
                )
            else:
                logger.info(f"Live source ready: {frame.shape}")

            return True

        except Exception as e:
            msg = f"Error initialising capture: {e}"
            logger.error(msg)
            self.error_occurred.emit(msg)
            return False

    def _configure_capture(self):
        try:
            if not self._cap or not self._cap.isOpened():
                return

            # Performance optimizations for capture
            self._cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)  # Reduce latency
            
            if isinstance(self.source, int):
                # Webcam optimizations
                self._cap.set(cv2.CAP_PROP_FRAME_WIDTH, 1280)
                self._cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 720)
                
                # Performance settings for webcams
                self._cap.set(cv2.CAP_PROP_FPS, min(self.fps_limit, 30))
                self._cap.set(cv2.CAP_PROP_AUTOFOCUS, 0)  # Disable autofocus for performance
                self._cap.set(cv2.CAP_PROP_EXPOSURE, -6)  # Manual exposure for consistent speed
                
            elif self._is_file:
                # Video file optimizations
                pass  # Let the file play at its natural rate
            else:
                # RTSP/IP camera optimizations  
                if self.fps_limit > 0:
                    self._cap.set(cv2.CAP_PROP_FPS, self.fps_limit)
                
                # RTSP optimizations
                self._cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc('H','2','6','4'))

            w = int(self._cap.get(cv2.CAP_PROP_FRAME_WIDTH))
            h = int(self._cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
            fps = self._cap.get(cv2.CAP_PROP_FPS)
            logger.info(f"Optimized capture: {w}x{h} @ {fps:.1f} fps")

        except Exception as e:
            logger.warning(f"Error configuring capture: {e}")

    # ------------------------------------------------------------------
    # Frame reading
    # ------------------------------------------------------------------

    def _capture_frame(self) -> bool:
        try:
            if not self._cap or not self._cap.isOpened():
                return False

            ret, frame = self._cap.read()
            if not ret or frame is None:
                return False

            self.frame_ready.emit(frame)
            self._frame_count += 1
            self._update_fps_stats()
            return True

        except Exception as e:
            logger.error(f"Error reading frame: {e}")
            return False

    def _update_fps_stats(self):
        try:
            now = time.time()
            if now - self._last_fps_update >= 1.0 and self._start_time:
                elapsed = now - self._start_time
                if elapsed > 0:
                    self.fps_updated.emit(self._frame_count / elapsed)
                self._last_fps_update = now
        except Exception as e:
            logger.error(f"FPS stats error: {e}")

    # ------------------------------------------------------------------
    # Reconnect (live sources only)
    # ------------------------------------------------------------------

    def _handle_capture_failure(self) -> bool:
        logger.warning("Live source lost — attempting reconnect…")
        self.error_occurred.emit("Camera lost — retrying…")

        for attempt in range(1, self._max_reconnect_attempts + 1):
            if self._stop_event.is_set():
                return False

            logger.info(f"Reconnect attempt {attempt}/{self._max_reconnect_attempts}")
            self._cleanup_capture()
            time.sleep(self._reconnect_delay)

            if self._initialize_capture():
                logger.info("Reconnect successful")
                self.error_occurred.emit("")   # clear banner
                return True

            self._reconnect_delay = min(self._reconnect_delay * 2, 10.0)

        msg = f"Failed to reconnect to {self.source} after {self._max_reconnect_attempts} attempts"
        logger.error(msg)
        self.error_occurred.emit(msg)
        return False

    # ------------------------------------------------------------------
    # Cleanup
    # ------------------------------------------------------------------

    def _cleanup_capture(self):
        try:
            if self._cap:
                self._cap.release()
                self._cap = None
        except Exception as e:
            logger.error(f"Cleanup capture error: {e}")

    def _cleanup(self):
        self._cleanup_capture()
        logger.debug("CaptureThread cleanup done")

    # ------------------------------------------------------------------
    # Info
    # ------------------------------------------------------------------

    def get_source_info(self) -> dict:
        info = {
            'source':      self.source,
            'type':        'file' if self._is_file else 'live',
            'fps_limit':   self.fps_limit,
            'loop_video':  self.loop_video,
            'is_running':  self._is_running,
            'frame_count': self._frame_count,
        }
        if self._cap and self._cap.isOpened():
            try:
                info.update({
                    'width':   int(self._cap.get(cv2.CAP_PROP_FRAME_WIDTH)),
                    'height':  int(self._cap.get(cv2.CAP_PROP_FRAME_HEIGHT)),
                    'fps':     self._cap.get(cv2.CAP_PROP_FPS),
                })
                if self._is_file:
                    info['total_frames']   = int(self._cap.get(cv2.CAP_PROP_FRAME_COUNT))
                    info['current_frame']  = int(self._cap.get(cv2.CAP_PROP_POS_FRAMES))
            except Exception as e:
                logger.error(f"get_source_info error: {e}")
        return info
