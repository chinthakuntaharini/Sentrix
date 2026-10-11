"""
OCR Engine Manager

Manages multiple OCR engines with priority-based cascade system.
"""

import logging
from typing import List, Tuple, Optional, Dict
import time

logger = logging.getLogger(__name__)


class OCREngineManager:
    """
    Manages multiple OCR engines with intelligent cascade system.
    
    Priority order:
    1. OCR.Space API (94% accuracy, 25k free/month) - Working
    2. Google Vision (95% accuracy) - Has API key but billing issues  
    3. Azure OCR (97% accuracy) - Requires setup
    4. Hugging Face (96% accuracy) - Free, no signup required
    5. EasyOCR (83% accuracy) - Always available fallback
    6. PaddleOCR (95% accuracy) - Disabled due to compatibility issues
    """
    
    def __init__(self):
        self.engines: List[Tuple[object, str, float, str]] = []  # (engine, name, accuracy, status)
        self.stats = {
            'total_requests': 0,
            'engine_usage': {},
            'success_rates': {},
            'avg_response_times': {}
        }
    
    def register_engine(self, engine, name: str, accuracy: float, status: str = "unknown"):
        """Register an OCR engine with metadata."""
        self.engines.append((engine, name, accuracy, status))
        self.stats['engine_usage'][name] = 0
        self.stats['success_rates'][name] = 0.0
        self.stats['avg_response_times'][name] = 0.0
        logger.info(f"Registered OCR engine: {name} ({accuracy}% accuracy, {status})")
    
    def get_available_engines(self) -> List[Tuple[str, float, str]]:
        """Get list of available engines."""
        available = []
        for engine, name, accuracy, status in self.engines:
            is_available = False
            
            try:
                if hasattr(engine, 'is_available'):
                    is_available = engine.is_available
                elif hasattr(engine, 'extract_with_confidence'):
                    is_available = True  # Assume available if has main method
            except Exception:
                is_available = False
            
            if is_available:
                available.append((name, accuracy, status))
        
        return available
    
    def process_image(self, image, confidence_threshold: float = 0.5) -> Tuple[Optional[str], float, str]:
        """
        Process image through OCR engines in priority order.
        
        Args:
            image: Input image (numpy array)
            confidence_threshold: Minimum confidence required
            
        Returns:
            (text, confidence, engine_name) tuple
        """
        self.stats['total_requests'] += 1
        
        # Try engines in priority order
        for engine, name, accuracy, status in self.engines:
            try:
                start_time = time.time()
                
                # Check if engine is available
                if hasattr(engine, 'is_available') and not engine.is_available:
                    continue
                
                # Try extraction
                if hasattr(engine, 'extract_with_confidence'):
                    text, confidence = engine.extract_with_confidence(image)
                    
                    # Update stats
                    response_time = time.time() - start_time
                    self._update_engine_stats(name, response_time, text is not None and confidence >= confidence_threshold)
                    
                    # Check if result meets threshold
                    if text and len(text) >= 4 and confidence >= confidence_threshold:
                        logger.debug(f"OCR success: {name} -> '{text}' (conf: {confidence:.2f})")
                        return text, confidence, name
                    else:
                        logger.debug(f"OCR below threshold: {name} -> '{text}' (conf: {confidence:.2f})")
                        
            except Exception as e:
                logger.warning(f"OCR engine {name} failed: {e}")
                self._update_engine_stats(name, 0, False)
                continue
        
        return None, 0.0, "failed"
    
    def _update_engine_stats(self, engine_name: str, response_time: float, success: bool):
        """Update performance statistics for an engine."""
        self.stats['engine_usage'][engine_name] += 1
        
        # Update success rate (exponential moving average)
        current_rate = self.stats['success_rates'][engine_name]
        new_rate = 0.9 * current_rate + 0.1 * (1.0 if success else 0.0)
        self.stats['success_rates'][engine_name] = new_rate
        
        # Update average response time
        if response_time > 0:
            current_avg = self.stats['avg_response_times'][engine_name]
            usage_count = self.stats['engine_usage'][engine_name]
            new_avg = (current_avg * (usage_count - 1) + response_time) / usage_count
            self.stats['avg_response_times'][engine_name] = new_avg
    
    def get_engine_stats(self) -> Dict:
        """Get comprehensive engine performance statistics."""
        available_engines = self.get_available_engines()
        
        return {
            'total_engines': len(self.engines),
            'available_engines': len(available_engines),
            'engine_list': available_engines,
            'total_requests': self.stats['total_requests'],
            'engine_usage': dict(self.stats['engine_usage']),
            'success_rates': dict(self.stats['success_rates']),
            'avg_response_times': dict(self.stats['avg_response_times']),
            'recommended_engine': self._get_recommended_engine()
        }
    
    def _get_recommended_engine(self) -> str:
        """Get the recommended engine based on performance."""
        best_engine = "none"
        best_score = 0.0
        
        for name, usage in self.stats['engine_usage'].items():
            if usage < 5:  # Need minimum usage for reliable stats
                continue
            
            success_rate = self.stats['success_rates'][name]
            response_time = self.stats['avg_response_times'][name]
            
            # Score = success_rate * accuracy_weight - response_time_penalty
            score = success_rate * 100 - min(response_time * 10, 50)
            
            if score > best_score:
                best_score = score
                best_engine = name
        
        return best_engine
    
    def get_engine_priority_order(self) -> List[str]:
        """Get engines in current priority order."""
        return [name for _, name, _, _ in self.engines]