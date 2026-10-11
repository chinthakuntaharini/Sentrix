"""
OCR Optimization Utilities

Performance enhancements for license plate text recognition.
"""

import hashlib
import time
from typing import Dict, Tuple, Optional
import cv2
import numpy as np


class OCRCache:
    """Smart caching system for OCR results."""
    
    def __init__(self, max_size: int = 100, ttl_seconds: int = 300):
        self.max_size = max_size
        self.ttl_seconds = ttl_seconds
        self.cache: Dict[str, Tuple[str, float, str, float]] = {}  # hash: (text, conf, method, timestamp)
    
    def get_cache_key(self, image: np.ndarray) -> str:
        """Generate cache key from image."""
        # Resize to standard size for consistent hashing
        resized = cv2.resize(image, (64, 32))
        return hashlib.md5(resized.tobytes()).hexdigest()[:12]
    
    def get(self, image: np.ndarray) -> Optional[Tuple[str, float, str]]:
        """Get cached OCR result."""
        key = self.get_cache_key(image)
        if key in self.cache:
            text, conf, method, timestamp = self.cache[key]
            if time.time() - timestamp < self.ttl_seconds:
                return text, conf, f"{method} (cached)"
            else:
                del self.cache[key]
        return None
    
    def set(self, image: np.ndarray, text: str, confidence: float, method: str):
        """Cache OCR result."""
        if len(text) >= 4:  # Only cache valid plate lengths
            key = self.get_cache_key(image)
            
            # Clean old entries if cache is full
            if len(self.cache) >= self.max_size:
                self._cleanup_expired()
                if len(self.cache) >= self.max_size:
                    # Remove oldest entry
                    oldest_key = min(self.cache.keys(), 
                                   key=lambda k: self.cache[k][3])
                    del self.cache[oldest_key]
            
            self.cache[key] = (text, confidence, method, time.time())
    
    def _cleanup_expired(self):
        """Remove expired cache entries."""
        current_time = time.time()
        expired_keys = [
            key for key, (_, _, _, timestamp) in self.cache.items()
            if current_time - timestamp >= self.ttl_seconds
        ]
        for key in expired_keys:
            del self.cache[key]
    
    def get_stats(self) -> Dict:
        """Get cache statistics."""
        return {
            'size': len(self.cache),
            'max_size': self.max_size,
            'hit_rate': getattr(self, '_hit_count', 0) / max(getattr(self, '_total_requests', 1), 1)
        }


class PlatePreprocessor:
    """Optimized preprocessing for license plates."""
    
    @staticmethod
    def quick_enhance(image: np.ndarray) -> np.ndarray:
        """Fast preprocessing for OCR."""
        try:
            # Convert to grayscale if needed
            if len(image.shape) == 3:
                gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
            else:
                gray = image.copy()
            
            # Minimum size check
            h, w = gray.shape
            if h < 30 or w < 60:
                scale = max(30/h, 60/w, 1.2)
                new_h, new_w = int(h * scale), int(w * scale)
                gray = cv2.resize(gray, (new_w, new_h), interpolation=cv2.INTER_LINEAR)
            
            # Simple contrast enhancement
            clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(2, 2))
            enhanced = clahe.apply(gray)
            
            return enhanced
            
        except Exception:
            return image
    
    @staticmethod
    def is_valid_plate_size(image: np.ndarray) -> bool:
        """Check if image is suitable for OCR."""
        if image is None or image.size == 0:
            return False
        
        h, w = image.shape[:2]
        area = h * w
        
        # Minimum area and aspect ratio checks
        return (area >= 1000 and 
                1.5 <= w/h <= 6.0)  # Typical license plate aspect ratios


def optimize_ocr_pipeline(ocr_engines: list, image: np.ndarray, 
                         cache: OCRCache = None) -> Tuple[Optional[str], float, str]:
    """
    Optimized OCR pipeline with smart method selection.
    
    Args:
        ocr_engines: List of (engine, name) tuples in priority order
        image: Plate image to process
        cache: OCR cache instance
    
    Returns:
        (text, confidence, method) tuple
    """
    # Check cache first
    if cache:
        cached_result = cache.get(image)
        if cached_result:
            return cached_result
    
    # Preprocess image
    if not PlatePreprocessor.is_valid_plate_size(image):
        return None, 0.0, "invalid_size"
    
    processed_image = PlatePreprocessor.quick_enhance(image)
    
    # Try each engine in priority order
    for engine, engine_name in ocr_engines:
        try:
            if hasattr(engine, 'extract_with_confidence'):
                text, conf = engine.extract_with_confidence(processed_image)
                if text and len(text) >= 4 and conf > 0.5:
                    # Cache successful result
                    if cache:
                        cache.set(image, text, conf, engine_name)
                    return text, conf, engine_name
        except Exception:
            continue
    
    return None, 0.0, "failed"