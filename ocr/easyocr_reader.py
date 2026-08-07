"""
OCR Module using EasyOCR for license plate text extraction
"""

import cv2
import numpy as np
import easyocr
import re
from typing import Optional, List, Tuple
import os

class OCRReader:
    """OCR reader for extracting text from license plates"""
    
    def __init__(self, languages: List[str] = ['en'], gpu: bool = None):
        """
        Initialize OCR reader
        
        Args:
            languages: List of languages to support
            gpu: Use GPU acceleration if available
        """
        self.languages = languages
        self.gpu = gpu if gpu is not None else self._check_gpu_available()
        
        # Initialize EasyOCR reader
        try:
            self.reader = easyocr.Reader(self.languages, gpu=self.gpu)
            print(f"EasyOCR initialized with languages: {self.languages}, GPU: {self.gpu}")
        except Exception as e:
            print(f"Error initializing EasyOCR: {e}")
            # Fallback to CPU
            self.gpu = False
            self.reader = easyocr.Reader(self.languages, gpu=False)
        
        # Indian license plate patterns
        self.indian_patterns = [
            r'^[A-Z]{2}[0-9]{1,2}[A-Z]{1,3}[0-9]{1,4}$',  # Standard format: MH12AB1234
            r'^[A-Z]{2}[0-9]{2}[A-Z]{2}[0-9]{4}$',        # Old format: MH12AB1234
            r'^[A-Z]{3}[0-9]{1,4}$',                      # Three letter code: BOM1234
            r'^[A-Z]{2}[0-9]{1,4}$',                      # Two letter code: AP1234
        ]
        
        # International patterns
        self.intl_patterns = [
            r'^[A-Z0-9]{2,8}$',  # General alphanumeric
            r'^[0-9]{1,6}$',     # Numeric only
            r'^[A-Z]{1,6}$',     # Letters only
        ]
    
    def _check_gpu_available(self) -> bool:
        """Check if GPU is available for OCR"""
        try:
            import torch
            return torch.cuda.is_available()
        except ImportError:
            return False
    
    def extract_text(self, plate_image: np.ndarray) -> Optional[str]:
        """
        Extract text from license plate image
        
        Args:
            plate_image: Preprocessed plate image
            
        Returns:
            Extracted plate number or None if not found
        """
        try:
            if plate_image is None or plate_image.size == 0:
                return None
            
            # Multiple extraction attempts with different preprocessing
            results = []
            
            # Method 1: Direct extraction
            result1 = self._extract_with_preprocessing(plate_image, None)
            if result1:
                results.append(result1)
            
            # Method 2: Enhanced contrast
            enhanced = self._enhance_contrast(plate_image)
            result2 = self._extract_with_preprocessing(enhanced, None)
            if result2 and result2 not in results:
                results.append(result2)
            
            # Method 3: Denoised image
            denoised = self._denoise_image(plate_image)
            result3 = self._extract_with_preprocessing(denoised, None)
            if result3 and result3 not in results:
                results.append(result3)
            
            # Method 4: Inverted image (for dark plates)
            inverted = cv2.bitwise_not(plate_image)
            result4 = self._extract_with_preprocessing(inverted, None)
            if result4 and result4 not in results:
                results.append(result4)
            
            # Choose best result
            best_result = self._choose_best_result(results)
            return best_result
            
        except Exception as e:
            print(f"Error in OCR extraction: {e}")
            return None
    
    def _extract_with_preprocessing(self, image: np.ndarray, 
                                   preprocessing_func=None) -> Optional[str]:
        """Extract text with optional preprocessing"""
        try:
            # Apply preprocessing if provided
            if preprocessing_func:
                image = preprocessing_func(image)
            
            # Resize image for better OCR
            h, w = image.shape[:2]
            if h < 40 or w < 120:
                scale_factor = max(40/h, 120/w)
                new_w = int(w * scale_factor)
                new_h = int(h * scale_factor)
                image = cv2.resize(image, (new_w, new_h), interpolation=cv2.INTER_CUBIC)
            
            # Run OCR
            results = self.reader.readtext(image, detail=0, paragraph=False)
            
            if results:
                # Combine all detected text
                combined_text = ''.join(results).upper().strip()
                
                # Clean the text
                cleaned_text = self._clean_text(combined_text)
                
                if self._validate_plate_text(cleaned_text):
                    return cleaned_text
            
            return None
            
        except Exception as e:
            print(f"Error in preprocessing extraction: {e}")
            return None
    
    def _enhance_contrast(self, image: np.ndarray) -> np.ndarray:
        """Enhance image contrast for better OCR"""
        try:
            # Convert to grayscale if needed
            if len(image.shape) == 3:
                gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
            else:
                gray = image.copy()
            
            # Apply CLAHE (Contrast Limited Adaptive Histogram Equalization)
            clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8,8))
            enhanced = clahe.apply(gray)
            
            return enhanced
            
        except Exception:
            return image
    
    def _denoise_image(self, image: np.ndarray) -> np.ndarray:
        """Remove noise from image"""
        try:
            # Convert to grayscale if needed
            if len(image.shape) == 3:
                gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
            else:
                gray = image.copy()
            
            # Apply non-local means denoising
            denoised = cv2.fastNlMeansDenoising(gray, None, 10, 7, 21)
            
            return denoised
            
        except Exception:
            return image
    
    def _clean_text(self, text: str) -> str:
        """Clean extracted text"""
        if not text:
            return ""
        
        # Remove special characters and spaces
        cleaned = re.sub(r'[^A-Z0-9]', '', text.upper())
        
        # Common OCR corrections
        corrections = {
            '0': 'O', '1': 'I', '8': 'B', '5': 'S', '2': 'Z'
        }
        
        # Apply corrections based on position and context
        # This is a simplified version - you could make it more sophisticated
        result = cleaned
        
        return result
    
    def _validate_plate_text(self, text: str) -> bool:
        """Validate if extracted text matches plate patterns"""
        if not text or len(text) < 4:
            return False
        
        # Check against known patterns
        all_patterns = self.indian_patterns + self.intl_patterns
        
        for pattern in all_patterns:
            if re.match(pattern, text):
                return True
        
        # Additional validation
        # Must have at least one number and one letter
        has_number = any(c.isdigit() for c in text)
        has_letter = any(c.isalpha() for c in text)
        
        return has_number and has_letter and len(text) <= 12
    
    def _choose_best_result(self, results: List[str]) -> Optional[str]:
        """Choose the best result from multiple OCR attempts"""
        if not results:
            return None
        
        if len(results) == 1:
            return results[0]
        
        # Scoring criteria
        scored_results = []
        
        for result in results:
            score = 0
            
            # Length preference (typical plates are 6-10 characters)
            if 6 <= len(result) <= 10:
                score += 2
            elif 4 <= len(result) <= 12:
                score += 1
            
            # Pattern matching
            for pattern in self.indian_patterns:
                if re.match(pattern, result):
                    score += 3
                    break
            else:
                for pattern in self.intl_patterns:
                    if re.match(pattern, result):
                        score += 1
                        break
            
            # Alphanumeric balance
            letters = sum(1 for c in result if c.isalpha())
            numbers = sum(1 for c in result if c.isdigit())
            if letters > 0 and numbers > 0:
                score += 1
            
            scored_results.append((result, score))
        
        # Return result with highest score
        scored_results.sort(key=lambda x: x[1], reverse=True)
        return scored_results[0][0] if scored_results[0][1] > 0 else None
    
    def extract_with_confidence(self, plate_image: np.ndarray) -> Tuple[Optional[str], float]:
        """
        Extract text with confidence score
        
        Returns:
            Tuple of (extracted_text, confidence_score)
        """
        try:
            if plate_image is None or plate_image.size == 0:
                return None, 0.0
            
            # Resize for better OCR
            h, w = plate_image.shape[:2]
            if h < 40 or w < 120:
                scale_factor = max(40/h, 120/w)
                new_w = int(w * scale_factor)
                new_h = int(h * scale_factor)
                plate_image = cv2.resize(plate_image, (new_w, new_h), interpolation=cv2.INTER_CUBIC)
            
            # Get detailed results with confidence
            results = self.reader.readtext(plate_image, detail=1, paragraph=False)
            
            if results:
                # Combine results and calculate average confidence
                texts = []
                confidences = []
                
                for (bbox, text, confidence) in results:
                    if confidence > 0.5:  # Filter low confidence detections
                        texts.append(text.upper().strip())
                        confidences.append(confidence)
                
                if texts:
                    combined_text = ''.join(texts)
                    cleaned_text = self._clean_text(combined_text)
                    avg_confidence = sum(confidences) / len(confidences)
                    
                    if self._validate_plate_text(cleaned_text):
                        return cleaned_text, avg_confidence
            
            return None, 0.0
            
        except Exception as e:
            print(f"Error in confidence extraction: {e}")
            return None, 0.0
    
    def get_ocr_info(self) -> dict:
        """Get OCR configuration information"""
        return {
            'engine': 'EasyOCR',
            'languages': self.languages,
            'gpu_enabled': self.gpu,
            'supported_patterns': len(self.indian_patterns + self.intl_patterns)
        }

# Backup OCR using Tesseract
class TesseractBackup:
    """Backup OCR using Tesseract"""
    
    def __init__(self):
        try:
            import pytesseract
            self.tesseract = pytesseract
            self.available = True
            print("Tesseract OCR backup initialized")
        except ImportError:
            self.available = False
            print("Tesseract not available")
    
    def extract_text(self, image: np.ndarray) -> Optional[str]:
        """Extract text using Tesseract"""
        if not self.available:
            return None
        
        try:
            # Configure Tesseract for license plates
            config = '--psm 8 -c tessedit_char_whitelist=ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789'
            
            text = self.tesseract.image_to_string(image, config=config)
            cleaned = re.sub(r'[^A-Z0-9]', '', text.upper())
            
            return cleaned if len(cleaned) >= 4 else None
            
        except Exception as e:
            print(f"Tesseract error: {e}")
            return None

# Test function
def test_ocr():
    """Test OCR functionality"""
    import sys
    sys.path.append('..')
    from camera.webcam import WebcamCapture
    from detection.vehicle_detector import VehicleDetector
    from detection.plate_detector import PlateDetector
    
    ocr_reader = OCRReader()
    vehicle_detector = VehicleDetector()
    plate_detector = PlateDetector()
    camera = WebcamCapture()
    
    print("Testing OCR extraction...")
    print("OCR info:", ocr_reader.get_ocr_info())
    
    extraction_count = 0
    
    try:
        while True:
            frame = camera.get_frame()
            if frame is not None:
                # Detect vehicles
                vehicles = vehicle_detector.detect_vehicles(frame)
                
                annotated_frame = frame.copy()
                
                for vehicle in vehicles:
                    x1, y1, x2, y2, conf, vehicle_type = vehicle
                    vehicle_crop = frame[y1:y2, x1:x2]
                    
                    if vehicle_crop.size > 0:
                        # Detect plate
                        plate = plate_detector.detect_plate(vehicle_crop)
                        
                        if plate is not None:
                            # Extract text
                            plate_text, confidence = ocr_reader.extract_with_confidence(plate)
                            
                            if plate_text:
                                extraction_count += 1
                                
                                # Draw results
                                cv2.rectangle(annotated_frame, (x1, y1), (x2, y2), (0, 0, 255), 2)
                                label = f"{plate_text} ({confidence:.2f})"
                                cv2.putText(annotated_frame, label, (x1, y1-10), 
                                          cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 0, 255), 2)
                                
                                print(f"Extracted: {plate_text} (confidence: {confidence:.3f})")
                                
                                # Show plate
                                if plate.shape[0] > 20 and plate.shape[1] > 60:
                                    plate_display = cv2.resize(plate, (300, 80))
                                    cv2.putText(plate_display, plate_text, (10, 60), 
                                              cv2.FONT_HERSHEY_SIMPLEX, 1, (255, 255, 255), 2)
                                    cv2.imshow('OCR Result', plate_display)
                
                # Add statistics
                cv2.putText(annotated_frame, f"Extractions: {extraction_count}", 
                          (10, 30), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (255, 255, 255), 2)
                
                cv2.imshow('Sentrix OCR Test', annotated_frame)
                
                if cv2.waitKey(1) & 0xFF == ord('q'):
                    break
    
    except KeyboardInterrupt:
        pass
    
    finally:
        cv2.destroyAllWindows()
        camera.release()
        print(f"OCR test completed: {extraction_count} successful extractions")

if __name__ == "__main__":
    test_ocr()