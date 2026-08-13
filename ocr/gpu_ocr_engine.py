"""
GPU-Accelerated OCR Engine

Combines multiple offline OCR methods optimized for GPU acceleration:
1. PaddleOCR (fixed implementation)
2. TrOCR (Transformer-based OCR) 
3. EasyOCR (GPU-accelerated)

All methods work offline with GPU acceleration when available.
"""

import logging
import re
from typing import Optional, Tuple, List
import cv2
import numpy as np
import torch

logger = logging.getLogger(__name__)

# License plate patterns
PLATE_PATTERNS = [
    re.compile(r'^[A-Z]{2}[0-9]{1,2}[A-Z]{1,3}[0-9]{1,4}$'),   # Indian: MH12AB1234
    re.compile(r'^[A-Z]{2}[0-9]{2}[A-Z]{2}[0-9]{4}$'),          # Indian: KA01AB1234
    re.compile(r'^[A-Z]{3}[0-9]{3,4}$'),                        # Simple: ABC1234
    re.compile(r'^[A-Z0-9]{4,10}$'),                             # Generic fallback
]

def clean_plate_text(text: str) -> Optional[str]:
    """Clean and validate extracted text."""
    if not text:
        return None
    
    # Remove special characters and normalize
    clean = re.sub(r'[^A-Z0-9]', '', text.upper().strip())
    
    # Must be at least 4 characters
    if len(clean) < 4:
        return None
    
    # Check against known patterns
    for pattern in PLATE_PATTERNS:
        if pattern.match(clean):
            return clean
    
    # Return if reasonable length
    if 4 <= len(clean) <= 12:
        return clean
    
    return None

def best_text_from_results(results: List[Tuple[str, float]]) -> Tuple[Optional[str], float]:
    """Select best text from multiple OCR results."""
    if not results:
        return None, 0.0
    
    # Filter and score results
    scored_results = []
    for text, conf in results:
        clean_text = clean_plate_text(text)
        if clean_text:
            # Boost confidence for pattern matches
            boosted_conf = conf
            for pattern in PLATE_PATTERNS:
                if pattern.match(clean_text):
                    boosted_conf = min(0.99, conf + 0.1)
                    break
            scored_results.append((clean_text, boosted_conf))
    
    if not scored_results:
        return None, 0.0
    
    # Return highest confidence result
    best_text, best_conf = max(scored_results, key=lambda x: x[1])
    return best_text, best_conf


class GPUOCREngine:
    """
    GPU-accelerated offline OCR engine combining multiple methods.
    """
    
    def __init__(self):
        self.device = self._get_device()
        self.paddle_ocr = None
        self.trocr_ocr = None
        self.easy_ocr = None
        
        logger.info(f"GPU OCR Engine initializing on {self.device}")
        
        # Initialize available OCR methods
        self._init_paddle_ocr()
        self._init_trocr()
        self._init_easyocr()
        
        available_methods = []
        if self.paddle_ocr: available_methods.append("PaddleOCR")
        if self.trocr_ocr: available_methods.append("TrOCR") 
        if self.easy_ocr: available_methods.append("EasyOCR")
        
        logger.info(f"GPU OCR methods available: {', '.join(available_methods)}")
    
    def _get_device(self) -> str:
        """Get best available device."""
        if torch.cuda.is_available():
            return 'cuda'
        elif hasattr(torch.backends, 'mps') and torch.backends.mps.is_available():
            return 'mps'
        else:
            return 'cpu'
    
    def _init_paddle_ocr(self):
        """Initialize PaddleOCR with proper configuration."""
        try:
            from paddleocr import PaddleOCR
            
            # Initialize with minimal parameters to avoid compatibility issues
            self.paddle_ocr = PaddleOCR(lang='en')
            logger.info("PaddleOCR initialized successfully")
            
        except Exception as e:
            logger.warning(f"PaddleOCR initialization failed: {e}")
            self.paddle_ocr = None
    
    def _init_trocr(self):
        """Initialize TrOCR (Transformer OCR) for high accuracy."""
        try:
            # Skip TrOCR for now due to protobuf version conflicts
            logger.info("TrOCR disabled due to compatibility issues")
            self.trocr_ocr = None
            return
            
            from transformers import TrOCRProcessor, VisionEncoderDecoderModel
            from PIL import Image
            
            # Load pre-trained TrOCR model
            self.trocr_processor = TrOCRProcessor.from_pretrained("microsoft/trocr-base-printed")
            self.trocr_model = VisionEncoderDecoderModel.from_pretrained("microsoft/trocr-base-printed")
            
            # Move to GPU if available
            if self.device != 'cpu':
                self.trocr_model = self.trocr_model.to(self.device)
            
            self.trocr_ocr = True
            logger.info("TrOCR initialized successfully")
            
        except Exception as e:
            logger.warning(f"TrOCR initialization failed: {e}")
            self.trocr_ocr = None
    
    def _init_easyocr(self):
        """Initialize EasyOCR with GPU acceleration."""
        try:
            import easyocr
            
            # Initialize with GPU if available
            gpu_enabled = (self.device == 'cuda')
            self.easy_ocr = easyocr.Reader(['en'], gpu=gpu_enabled)
            logger.info(f"EasyOCR initialized (GPU: {gpu_enabled})")
            
        except Exception as e:
            logger.warning(f"EasyOCR initialization failed: {e}")
            self.easy_ocr = None
    
    @property
    def is_available(self) -> bool:
        """Check if any OCR method is available."""
        return any([self.paddle_ocr, self.trocr_ocr, self.easy_ocr])
    
    def extract_with_confidence(self, image: np.ndarray) -> Tuple[Optional[str], float]:
        """
        Extract text using all available methods and return best result.
        
        Args:
            image: Input image (BGR format)
            
        Returns:
            (extracted_text, confidence) tuple
        """
        if image is None or image.size == 0:
            return None, 0.0
        
        # Preprocess image for better OCR
        processed_image = self._preprocess_for_ocr(image)
        
        results = []
        
        # Method 1: PaddleOCR (usually most accurate for license plates)
        if self.paddle_ocr:
            paddle_result = self._run_paddle_ocr(processed_image)
            if paddle_result[0]:
                results.append(paddle_result)
        
        # Method 2: TrOCR (transformer-based, very accurate)
        if self.trocr_ocr:
            trocr_result = self._run_trocr(processed_image)
            if trocr_result[0]:
                results.append(trocr_result)
        
        # Method 3: EasyOCR (reliable fallback)
        if self.easy_ocr:
            easy_result = self._run_easyocr(processed_image)
            if easy_result[0]:
                results.append(easy_result)
        
        # Select best result
        best_text, best_conf = best_text_from_results(results)
        
        if best_text:
            logger.debug(f"GPU OCR result: '{best_text}' ({best_conf:.2f})")
        
        return best_text, best_conf
    
    def _preprocess_for_ocr(self, image: np.ndarray) -> np.ndarray:
        """Preprocess image for better OCR accuracy."""
        try:
            # Convert to grayscale
            if len(image.shape) == 3:
                gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
            else:
                gray = image.copy()
            
            # Resize if too small
            h, w = gray.shape
            if h < 60 or w < 120:
                scale = max(60/h, 120/w, 2.0)
                new_h, new_w = int(h * scale), int(w * scale)
                gray = cv2.resize(gray, (new_w, new_h), interpolation=cv2.INTER_CUBIC)
            
            # Apply adaptive threshold for better contrast
            thresh = cv2.adaptiveThreshold(
                gray, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY, 11, 2
            )
            
            # Apply slight dilation to connect broken characters
            kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (2, 2))
            processed = cv2.morphologyEx(thresh, cv2.MORPH_CLOSE, kernel)
            
            return processed
            
        except Exception as e:
            logger.warning(f"Image preprocessing error: {e}")
            return image
    
    def _run_paddle_ocr(self, image: np.ndarray) -> Tuple[Optional[str], float]:
        """Run PaddleOCR extraction."""
        try:
            # Use the working PaddleOCR interface (without cls parameter)
            results = self.paddle_ocr.ocr(image)
            
            if not results or not results[0]:
                return None, 0.0
            
            # Extract text with confidence
            texts = []
            confidences = []
            
            for line in results[0]:
                if len(line) >= 2:
                    text_info = line[1]
                    if len(text_info) >= 2:
                        text = text_info[0]
                        confidence = text_info[1]
                        
                        if text and confidence > 0.3:
                            texts.append(text)
                            confidences.append(confidence)
            
            if texts:
                # Combine all text
                combined_text = ' '.join(texts)
                avg_confidence = sum(confidences) / len(confidences)
                
                clean_text = clean_plate_text(combined_text)
                if clean_text:
                    return clean_text, avg_confidence
            
            return None, 0.0
            
        except Exception as e:
            logger.warning(f"PaddleOCR error: {e}")
            return None, 0.0
    
    def _run_trocr(self, image: np.ndarray) -> Tuple[Optional[str], float]:
        """Run TrOCR extraction."""
        try:
            from PIL import Image
            
            # Convert to PIL Image
            if len(image.shape) == 2:
                pil_image = Image.fromarray(image).convert('RGB')
            else:
                pil_image = Image.fromarray(cv2.cvtColor(image, cv2.COLOR_BGR2RGB))
            
            # Process with TrOCR
            pixel_values = self.trocr_processor(images=pil_image, return_tensors="pt").pixel_values
            
            if self.device != 'cpu':
                pixel_values = pixel_values.to(self.device)
            
            # Generate text
            generated_ids = self.trocr_model.generate(pixel_values)
            generated_text = self.trocr_processor.batch_decode(generated_ids, skip_special_tokens=True)[0]
            
            clean_text = clean_plate_text(generated_text)
            if clean_text:
                return clean_text, 0.85  # TrOCR doesn't provide confidence, use fixed high value
            
            return None, 0.0
            
        except Exception as e:
            logger.warning(f"TrOCR error: {e}")
            return None, 0.0
    
    def _run_easyocr(self, image: np.ndarray) -> Tuple[Optional[str], float]:
        """Run EasyOCR extraction."""
        try:
            results = self.easy_ocr.readtext(image)
            
            if not results:
                return None, 0.0
            
            # Combine all detected text
            texts = []
            confidences = []
            
            for (bbox, text, confidence) in results:
                if text and confidence > 0.3:
                    texts.append(text)
                    confidences.append(confidence)
            
            if texts:
                combined_text = ' '.join(texts)
                avg_confidence = sum(confidences) / len(confidences)
                
                clean_text = clean_plate_text(combined_text)
                if clean_text:
                    return clean_text, avg_confidence
            
            return None, 0.0
            
        except Exception as e:
            logger.warning(f"EasyOCR error: {e}")
            return None, 0.0


if __name__ == "__main__":
    # Test the GPU OCR engine
    engine = GPUOCREngine()
    print(f"GPU OCR Engine available: {engine.is_available}")
    print(f"Device: {engine.device}")
    
    # Test with a sample image
    test_image = np.ones((100, 300, 3), dtype=np.uint8) * 255
    cv2.rectangle(test_image, (5, 5), (295, 95), (0, 0, 0), 2)
    cv2.putText(test_image, "MH12AB1234", (30, 60), cv2.FONT_HERSHEY_SIMPLEX, 1.5, (0, 0, 0), 2)
    
    text, confidence = engine.extract_with_confidence(test_image)
    print(f"Test result: '{text}' ({confidence:.2f})")