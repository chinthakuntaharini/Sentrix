"""
Image Processing Module for preprocessing license plate images
"""

import cv2
import numpy as np
from typing import Optional, Tuple
from scipy import ndimage
import matplotlib.pyplot as plt

class ImageProcessor:
    """Image preprocessing for enhanced OCR accuracy"""
    
    def __init__(self):
        """Initialize image processor"""
        pass
    
    def enhance_plate_image(self, plate_image: np.ndarray) -> np.ndarray:
        """
        Apply comprehensive enhancement to license plate image
        
        Args:
            plate_image: Raw plate image
            
        Returns:
            Enhanced plate image optimized for OCR
        """
        try:
            if plate_image is None or plate_image.size == 0:
                return plate_image
            
            # Pipeline of enhancements
            enhanced = plate_image.copy()
            
            # 1. Convert to grayscale if needed
            enhanced = self._to_grayscale(enhanced)
            
            # 2. Resize if too small
            enhanced = self._resize_if_needed(enhanced)
            
            # 3. Denoise
            enhanced = self._denoise(enhanced)
            
            # 4. Correct skew/rotation
            enhanced = self._correct_skew(enhanced)
            
            # 5. Enhance contrast
            enhanced = self._enhance_contrast(enhanced)
            
            # 6. Sharpen
            enhanced = self._sharpen(enhanced)
            
            # 7. Binarize
            enhanced = self._adaptive_threshold(enhanced)
            
            # 8. Morphological cleanup
            enhanced = self._morphological_cleanup(enhanced)
            
            return enhanced
            
        except Exception as e:
            print(f"Error in image enhancement: {e}")
            return plate_image
    
    def _to_grayscale(self, image: np.ndarray) -> np.ndarray:
        """Convert image to grayscale"""
        if len(image.shape) == 3:
            return cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
        return image
    
    def _resize_if_needed(self, image: np.ndarray, min_width: int = 200, 
                         min_height: int = 60) -> np.ndarray:
        """Resize image if too small for good OCR"""
        h, w = image.shape[:2]
        
        if w < min_width or h < min_height:
            scale_x = min_width / w if w < min_width else 1
            scale_y = min_height / h if h < min_height else 1
            scale = max(scale_x, scale_y)
            
            new_width = int(w * scale)
            new_height = int(h * scale)
            
            return cv2.resize(image, (new_width, new_height), interpolation=cv2.INTER_CUBIC)
        
        return image
    
    def _denoise(self, image: np.ndarray) -> np.ndarray:
        """Remove noise from image"""
        try:
            # Non-local means denoising for grayscale
            denoised = cv2.fastNlMeansDenoising(image, None, h=10, templateWindowSize=7, searchWindowSize=21)
            return denoised
        except Exception:
            # Fallback to Gaussian blur
            return cv2.GaussianBlur(image, (3, 3), 0)
    
    def _correct_skew(self, image: np.ndarray) -> np.ndarray:
        """Correct skew/rotation of plate image"""
        try:
            # Detect edges
            edges = cv2.Canny(image, 50, 150, apertureSize=3)
            
            # Detect lines using Hough transform
            lines = cv2.HoughLines(edges, 1, np.pi/180, threshold=int(image.shape[1]/4))
            
            if lines is not None:
                angles = []
                for rho, theta in lines[:10]:  # Consider top 10 lines
                    angle = theta - np.pi/2
                    angles.append(angle)
                
                if angles:
                    # Calculate median angle
                    median_angle = np.median(angles)
                    angle_deg = np.degrees(median_angle)
                    
                    # Only correct if angle is significant but not too large
                    if 1 < abs(angle_deg) < 45:
                        return self._rotate_image(image, -angle_deg)
            
            return image
            
        except Exception:
            return image
    
    def _rotate_image(self, image: np.ndarray, angle: float) -> np.ndarray:
        """Rotate image by given angle"""
        h, w = image.shape[:2]
        center = (w // 2, h // 2)
        
        # Calculate rotation matrix
        rotation_matrix = cv2.getRotationMatrix2D(center, angle, 1.0)
        
        # Apply rotation
        rotated = cv2.warpAffine(image, rotation_matrix, (w, h), 
                                flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)
        return rotated
    
    def _enhance_contrast(self, image: np.ndarray) -> np.ndarray:
        """Enhance image contrast"""
        try:
            # Apply CLAHE (Contrast Limited Adaptive Histogram Equalization)
            clahe = cv2.createCLAHE(clipLimit=3.0, tileGridSize=(8,8))
            enhanced = clahe.apply(image)
            
            # Additional gamma correction if needed
            gamma = self._calculate_optimal_gamma(image)
            if gamma != 1.0:
                enhanced = self._apply_gamma_correction(enhanced, gamma)
            
            return enhanced
            
        except Exception:
            return image
    
    def _calculate_optimal_gamma(self, image: np.ndarray) -> float:
        """Calculate optimal gamma value for image"""
        try:
            # Calculate image brightness
            mean_brightness = np.mean(image) / 255.0
            
            if mean_brightness < 0.3:  # Dark image
                return 0.7  # Brighten
            elif mean_brightness > 0.7:  # Bright image
                return 1.3  # Darken
            else:
                return 1.0  # No correction needed
                
        except Exception:
            return 1.0
    
    def _apply_gamma_correction(self, image: np.ndarray, gamma: float) -> np.ndarray:
        """Apply gamma correction"""
        inv_gamma = 1.0 / gamma
        table = np.array([((i / 255.0) ** inv_gamma) * 255 for i in np.arange(0, 256)]).astype("uint8")
        return cv2.LUT(image, table)
    
    def _sharpen(self, image: np.ndarray) -> np.ndarray:
        """Sharpen image to enhance text edges"""
        try:
            # Create sharpening kernel
            kernel = np.array([[-1,-1,-1],
                             [-1, 9,-1],
                             [-1,-1,-1]])
            
            sharpened = cv2.filter2D(image, -1, kernel)
            
            # Blend original and sharpened (0.7 original + 0.3 sharpened)
            result = cv2.addWeighted(image, 0.7, sharpened, 0.3, 0)
            
            return result
            
        except Exception:
            return image
    
    def _adaptive_threshold(self, image: np.ndarray) -> np.ndarray:
        """Apply adaptive thresholding for binarization"""
        try:
            # Try multiple thresholding methods and choose the best
            methods = [
                cv2.adaptiveThreshold(image, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY, 11, 2),
                cv2.adaptiveThreshold(image, 255, cv2.ADAPTIVE_THRESH_MEAN_C, cv2.THRESH_BINARY, 11, 2),
                cv2.threshold(image, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)[1]
            ]
            
            # Choose method based on text area (more white pixels usually better for text)
            best_method = methods[0]
            max_white_pixels = np.sum(best_method == 255)
            
            for method in methods[1:]:
                white_pixels = np.sum(method == 255)
                # Prefer method with reasonable amount of white pixels (not too much, not too little)
                if 0.1 * image.size < white_pixels < 0.6 * image.size:
                    if white_pixels > max_white_pixels:
                        best_method = method
                        max_white_pixels = white_pixels
            
            return best_method
            
        except Exception:
            return image
    
    def _morphological_cleanup(self, binary_image: np.ndarray) -> np.ndarray:
        """Clean up binary image using morphological operations"""
        try:
            # Remove noise with opening (erosion followed by dilation)
            kernel_small = cv2.getStructuringElement(cv2.MORPH_RECT, (2, 2))
            cleaned = cv2.morphologyEx(binary_image, cv2.MORPH_OPEN, kernel_small)
            
            # Close gaps in characters
            kernel_close = cv2.getStructuringElement(cv2.MORPH_RECT, (2, 3))
            cleaned = cv2.morphologyEx(cleaned, cv2.MORPH_CLOSE, kernel_close)
            
            return cleaned
            
        except Exception:
            return binary_image
    
    def preprocess_for_ocr_engine(self, image: np.ndarray, engine: str = 'easyocr') -> np.ndarray:
        """
        Preprocess image specifically for different OCR engines
        
        Args:
            image: Input image
            engine: OCR engine ('easyocr', 'tesseract', 'paddleocr')
            
        Returns:
            Preprocessed image optimized for specific engine
        """
        try:
            if engine.lower() == 'easyocr':
                return self._preprocess_for_easyocr(image)
            elif engine.lower() == 'tesseract':
                return self._preprocess_for_tesseract(image)
            elif engine.lower() == 'paddleocr':
                return self._preprocess_for_paddleocr(image)
            else:
                return self.enhance_plate_image(image)
                
        except Exception as e:
            print(f"Error in engine-specific preprocessing: {e}")
            return image
    
    def _preprocess_for_easyocr(self, image: np.ndarray) -> np.ndarray:
        """Preprocessing optimized for EasyOCR"""
        # EasyOCR works well with grayscale images
        processed = self._to_grayscale(image)
        processed = self._resize_if_needed(processed, min_width=150, min_height=50)
        processed = self._enhance_contrast(processed)
        processed = self._denoise(processed)
        return processed
    
    def _preprocess_for_tesseract(self, image: np.ndarray) -> np.ndarray:
        """Preprocessing optimized for Tesseract"""
        # Tesseract works better with binary images
        processed = self._to_grayscale(image)
        processed = self._resize_if_needed(processed, min_width=200, min_height=60)
        processed = self._denoise(processed)
        processed = self._enhance_contrast(processed)
        processed = self._adaptive_threshold(processed)
        processed = self._morphological_cleanup(processed)
        return processed
    
    def _preprocess_for_paddleocr(self, image: np.ndarray) -> np.ndarray:
        """Preprocessing optimized for PaddleOCR"""
        # PaddleOCR can work with both color and grayscale
        if len(image.shape) == 3:
            processed = image.copy()
        else:
            processed = cv2.cvtColor(image, cv2.COLOR_GRAY2BGR)
        
        processed = cv2.resize(processed, None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC)
        return processed
    
    def create_preprocessing_comparison(self, image: np.ndarray, save_path: str = None) -> np.ndarray:
        """
        Create a comparison image showing different preprocessing steps
        
        Args:
            image: Input image
            save_path: Optional path to save comparison image
            
        Returns:
            Comparison image grid
        """
        try:
            # Apply different preprocessing steps
            original = image.copy()
            grayscale = self._to_grayscale(image)
            denoised = self._denoise(grayscale)
            contrast_enhanced = self._enhance_contrast(denoised)
            sharpened = self._sharpen(contrast_enhanced)
            binary = self._adaptive_threshold(sharpened)
            final = self.enhance_plate_image(image)
            
            # Resize all to same size for comparison
            h, w = 100, 300
            images = [original, grayscale, denoised, contrast_enhanced, sharpened, binary, final]
            labels = ['Original', 'Grayscale', 'Denoised', 'Enhanced Contrast', 'Sharpened', 'Binary', 'Final']
            
            resized_images = []
            for img in images:
                if len(img.shape) == 2:
                    img = cv2.cvtColor(img, cv2.COLOR_GRAY2BGR)
                resized = cv2.resize(img, (w, h))
                
                # Add label
                cv2.putText(resized, labels[len(resized_images)], (10, 90), 
                           cv2.FONT_HERSHEY_SIMPLEX, 0.5, (255, 255, 255), 1)
                resized_images.append(resized)
            
            # Create grid (2 rows, 4 columns for 7 images)
            row1 = np.hstack(resized_images[:4])
            row2 = np.hstack(resized_images[4:] + [np.zeros((h, w, 3), dtype=np.uint8)])  # Pad with black
            
            comparison = np.vstack([row1, row2])
            
            if save_path:
                cv2.imwrite(save_path, comparison)
            
            return comparison
            
        except Exception as e:
            print(f"Error creating comparison: {e}")
            return image
    
    def get_processing_info(self) -> dict:
        """Get image processing configuration information"""
        return {
            'supported_operations': [
                'grayscale_conversion', 'resize', 'denoise', 'skew_correction',
                'contrast_enhancement', 'sharpening', 'adaptive_threshold', 'morphological_cleanup'
            ],
            'ocr_engines_supported': ['easyocr', 'tesseract', 'paddleocr'],
            'default_min_size': (200, 60)
        }

# Test function
def test_image_processing():
    """Test image processing with sample images"""
    import sys
    sys.path.append('..')
    from camera.webcam import WebcamCapture
    from detection.vehicle_detector import VehicleDetector
    from detection.plate_detector import PlateDetector
    
    processor = ImageProcessor()
    vehicle_detector = VehicleDetector()
    plate_detector = PlateDetector()
    camera = WebcamCapture()
    
    print("Testing image preprocessing...")
    print("Processing info:", processor.get_processing_info())
    
    processed_count = 0
    
    try:
        while True:
            frame = camera.get_frame()
            if frame is not None:
                # Detect vehicles and plates
                vehicles = vehicle_detector.detect_vehicles(frame)
                
                for vehicle in vehicles:
                    x1, y1, x2, y2, conf, vehicle_type = vehicle
                    vehicle_crop = frame[y1:y2, x1:x2]
                    
                    if vehicle_crop.size > 0:
                        plate = plate_detector.detect_plate(vehicle_crop)
                        
                        if plate is not None:
                            processed_count += 1
                            
                            # Show preprocessing comparison
                            comparison = processor.create_preprocessing_comparison(plate)
                            cv2.imshow('Preprocessing Comparison', comparison)
                            
                            # Process for different OCR engines
                            easyocr_processed = processor.preprocess_for_ocr_engine(plate, 'easyocr')
                            tesseract_processed = processor.preprocess_for_ocr_engine(plate, 'tesseract')
                            
                            # Show engine-specific preprocessing
                            engine_comparison = np.hstack([
                                cv2.resize(easyocr_processed, (200, 80)),
                                cv2.resize(tesseract_processed, (200, 80))
                            ])
                            
                            # Add labels
                            cv2.putText(engine_comparison, 'EasyOCR', (10, 20), 
                                      cv2.FONT_HERSHEY_SIMPLEX, 0.5, (255, 255, 255), 1)
                            cv2.putText(engine_comparison, 'Tesseract', (210, 20), 
                                      cv2.FONT_HERSHEY_SIMPLEX, 0.5, (255, 255, 255), 1)
                            
                            cv2.imshow('Engine-Specific Processing', engine_comparison)
                            
                            print(f"Processed plate #{processed_count}")
                
                cv2.imshow('Sentrix Processing Test', frame)
                
                if cv2.waitKey(1) & 0xFF == ord('q'):
                    break
    
    except KeyboardInterrupt:
        pass
    
    finally:
        cv2.destroyAllWindows()
        camera.release()
        print(f"Image processing test completed: {processed_count} plates processed")

if __name__ == "__main__":
    test_image_processing()