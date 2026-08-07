"""
License Plate Detection Module
"""

import cv2
import numpy as np
from typing import Optional, List, Tuple
import imutils
from scipy import ndimage

class PlateDetector:
    """License plate detection using computer vision techniques"""
    
    def __init__(self, min_area: int = 500, max_area: int = 50000):
        """
        Initialize plate detector
        
        Args:
            min_area: Minimum contour area for plate detection
            max_area: Maximum contour area for plate detection
        """
        self.min_area = min_area
        self.max_area = max_area
        
        # Plate aspect ratio constraints (width/height)
        self.min_aspect_ratio = 2.0
        self.max_aspect_ratio = 6.0
        
    def detect_plate(self, vehicle_image: np.ndarray) -> Optional[np.ndarray]:
        """
        Detect license plate in vehicle image
        
        Args:
            vehicle_image: Cropped vehicle image
            
        Returns:
            Cropped license plate image or None if not found
        """
        try:
            if vehicle_image is None or vehicle_image.size == 0:
                return None
            
            # Try multiple detection methods
            methods = [
                self._detect_by_contours,
                self._detect_by_morphology,
                self._detect_by_edges
            ]
            
            for method in methods:
                plate = method(vehicle_image)
                if plate is not None:
                    return plate
            
            return None
            
        except Exception as e:
            print(f"Error in plate detection: {e}")
            return None
    
    def _detect_by_contours(self, image: np.ndarray) -> Optional[np.ndarray]:
        """Detect plate using contour analysis"""
        try:
            # Convert to grayscale
            gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY) if len(image.shape) == 3 else image
            
            # Apply bilateral filter to reduce noise
            filtered = cv2.bilateralFilter(gray, 11, 17, 17)
            
            # Edge detection
            edges = cv2.Canny(filtered, 30, 200)
            
            # Find contours
            contours = cv2.findContours(edges, cv2.RETR_TREE, cv2.CHAIN_APPROX_SIMPLE)
            contours = imutils.grab_contours(contours)
            contours = sorted(contours, key=cv2.contourArea, reverse=True)[:30]
            
            for contour in contours:
                # Calculate contour properties
                area = cv2.contourArea(contour)
                if area < self.min_area or area > self.max_area:
                    continue
                
                # Get bounding rectangle
                x, y, w, h = cv2.boundingRect(contour)
                aspect_ratio = w / h
                
                # Check aspect ratio
                if not (self.min_aspect_ratio <= aspect_ratio <= self.max_aspect_ratio):
                    continue
                
                # Check if contour is rectangular
                peri = cv2.arcLength(contour, True)
                approx = cv2.approxPolyDP(contour, 0.02 * peri, True)
                
                if len(approx) >= 4:  # Rectangular shape
                    # Extract the plate region
                    plate_region = image[y:y+h, x:x+w]
                    
                    # Validate plate region
                    if self._validate_plate_region(plate_region):
                        return plate_region
            
            return None
            
        except Exception as e:
            print(f"Error in contour detection: {e}")
            return None
    
    def _detect_by_morphology(self, image: np.ndarray) -> Optional[np.ndarray]:
        """Detect plate using morphological operations"""
        try:
            # Convert to grayscale
            gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY) if len(image.shape) == 3 else image
            
            # Apply blackhat operation to extract dark text on light background
            rect_kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (13, 5))
            blackhat = cv2.morphologyEx(gray, cv2.MORPH_BLACKHAT, rect_kernel)
            
            # Find regions with text-like characteristics
            grad_x = cv2.Sobel(blackhat, ddepth=cv2.CV_32F, dx=1, dy=0, ksize=-1)
            grad_x = np.absolute(grad_x)
            grad_x = (grad_x * 255 / grad_x.max()).astype(np.uint8)
            
            # Apply closing operation
            rect_kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (17, 3))
            thresh = cv2.morphologyEx(grad_x, cv2.MORPH_CLOSE, rect_kernel)
            
            # Threshold and find contours
            thresh = cv2.threshold(thresh, 0, 255, cv2.THRESH_BINARY | cv2.THRESH_OTSU)[1]
            
            # Apply erosion and dilation
            rect_kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (21, 7))
            thresh = cv2.morphologyEx(thresh, cv2.MORPH_CLOSE, rect_kernel)
            
            # Find contours
            contours = cv2.findContours(thresh, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
            contours = imutils.grab_contours(contours)
            
            # Sort by area
            contours = sorted(contours, key=cv2.contourArea, reverse=True)
            
            for contour in contours:
                area = cv2.contourArea(contour)
                if area < self.min_area or area > self.max_area:
                    continue
                
                x, y, w, h = cv2.boundingRect(contour)
                aspect_ratio = w / h
                
                if self.min_aspect_ratio <= aspect_ratio <= self.max_aspect_ratio:
                    plate_region = image[y:y+h, x:x+w]
                    
                    if self._validate_plate_region(plate_region):
                        return plate_region
            
            return None
            
        except Exception as e:
            print(f"Error in morphology detection: {e}")
            return None
    
    def _detect_by_edges(self, image: np.ndarray) -> Optional[np.ndarray]:
        """Detect plate using edge-based method"""
        try:
            # Convert to grayscale
            gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY) if len(image.shape) == 3 else image
            
            # Apply Gaussian blur
            blurred = cv2.GaussianBlur(gray, (5, 5), 0)
            
            # Edge detection with multiple thresholds
            edges1 = cv2.Canny(blurred, 50, 150)
            edges2 = cv2.Canny(blurred, 100, 200)
            
            # Combine edges
            edges = cv2.bitwise_or(edges1, edges2)
            
            # Morphological operations to connect nearby edges
            kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (3, 3))
            edges = cv2.morphologyEx(edges, cv2.MORPH_CLOSE, kernel)
            
            # Find contours
            contours = cv2.findContours(edges, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
            contours = imutils.grab_contours(contours)
            contours = sorted(contours, key=cv2.contourArea, reverse=True)
            
            for contour in contours:
                area = cv2.contourArea(contour)
                if area < self.min_area or area > self.max_area:
                    continue
                
                x, y, w, h = cv2.boundingRect(contour)
                aspect_ratio = w / h
                
                if self.min_aspect_ratio <= aspect_ratio <= self.max_aspect_ratio:
                    plate_region = image[y:y+h, x:x+w]
                    
                    if self._validate_plate_region(plate_region):
                        return plate_region
            
            return None
            
        except Exception as e:
            print(f"Error in edge detection: {e}")
            return None
    
    def _validate_plate_region(self, plate_region: np.ndarray) -> bool:
        """Validate if the detected region is likely a license plate"""
        try:
            if plate_region is None or plate_region.size == 0:
                return False
            
            h, w = plate_region.shape[:2]
            
            # Check minimum dimensions
            if w < 60 or h < 20:
                return False
            
            # Convert to grayscale for analysis
            gray = cv2.cvtColor(plate_region, cv2.COLOR_BGR2GRAY) if len(plate_region.shape) == 3 else plate_region
            
            # Check if region has text-like characteristics
            # 1. Check for sufficient edge density
            edges = cv2.Canny(gray, 50, 150)
            edge_density = np.sum(edges > 0) / (w * h)
            
            if edge_density < 0.02:  # Too few edges
                return False
            
            # 2. Check variance (plates usually have good contrast)
            variance = np.var(gray)
            if variance < 500:  # Too uniform
                return False
            
            # 3. Check for horizontal features (text lines)
            horizontal_kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (9, 1))
            horizontal_lines = cv2.morphologyEx(edges, cv2.MORPH_OPEN, horizontal_kernel)
            horizontal_score = np.sum(horizontal_lines > 0) / np.sum(edges > 0) if np.sum(edges > 0) > 0 else 0
            
            if horizontal_score < 0.1:  # Not enough horizontal features
                return False
            
            return True
            
        except Exception:
            return False
    
    def detect_multiple_plates(self, image: np.ndarray) -> List[np.ndarray]:
        """Detect multiple license plates in an image"""
        plates = []
        
        # Use all detection methods and combine results
        try:
            # Convert to grayscale for processing
            gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY) if len(image.shape) == 3 else image
            
            # Apply multiple preprocessing techniques
            processed_images = [
                gray,
                cv2.equalizeHist(gray),
                cv2.GaussianBlur(gray, (5, 5), 0)
            ]
            
            detected_regions = []
            
            for processed in processed_images:
                # Convert back to BGR for detection methods
                bgr_image = cv2.cvtColor(processed, cv2.COLOR_GRAY2BGR)
                
                methods = [
                    self._detect_by_contours,
                    self._detect_by_morphology,
                    self._detect_by_edges
                ]
                
                for method in methods:
                    plate = method(bgr_image)
                    if plate is not None:
                        # Check if this region is too similar to existing ones
                        is_unique = True
                        for existing in detected_regions:
                            if self._regions_overlap(plate, existing):
                                is_unique = False
                                break
                        
                        if is_unique:
                            detected_regions.append(plate)
                            plates.append(plate)
            
            return plates
            
        except Exception as e:
            print(f"Error in multiple plate detection: {e}")
            return []
    
    def _regions_overlap(self, region1: np.ndarray, region2: np.ndarray, threshold: float = 0.5) -> bool:
        """Check if two regions significantly overlap"""
        try:
            # This is a simplified check - in practice, you'd want to track bounding boxes
            if region1.shape != region2.shape:
                return False
            
            # Calculate correlation coefficient
            correlation = cv2.matchTemplate(region1, region2, cv2.TM_CCOEFF_NORMED)[0][0]
            return correlation > threshold
            
        except Exception:
            return False
    
    def get_detection_info(self) -> dict:
        """Get detector configuration information"""
        return {
            'min_area': self.min_area,
            'max_area': self.max_area,
            'min_aspect_ratio': self.min_aspect_ratio,
            'max_aspect_ratio': self.max_aspect_ratio,
            'detection_methods': ['contours', 'morphology', 'edges']
        }

# Test function
def test_plate_detection():
    """Test plate detection with webcam"""
    import sys
    sys.path.append('..')
    from camera.webcam import WebcamCapture
    from detection.vehicle_detector import VehicleDetector
    
    vehicle_detector = VehicleDetector()
    plate_detector = PlateDetector()
    camera = WebcamCapture()
    
    print("Testing license plate detection...")
    print("Detector info:", plate_detector.get_detection_info())
    
    try:
        while True:
            frame = camera.get_frame()
            if frame is not None:
                # First detect vehicles
                vehicles = vehicle_detector.detect_vehicles(frame)
                
                annotated_frame = frame.copy()
                
                for vehicle in vehicles:
                    x1, y1, x2, y2, conf, vehicle_type = vehicle
                    
                    # Draw vehicle box
                    cv2.rectangle(annotated_frame, (x1, y1), (x2, y2), (0, 255, 0), 2)
                    
                    # Extract vehicle region
                    vehicle_crop = frame[y1:y2, x1:x2]
                    
                    if vehicle_crop.size > 0:
                        # Detect plate in vehicle
                        plate = plate_detector.detect_plate(vehicle_crop)
                        
                        if plate is not None:
                            # Draw plate indicator
                            cv2.rectangle(annotated_frame, (x1, y1), (x2, y2), (0, 0, 255), 3)
                            cv2.putText(annotated_frame, f"{vehicle_type} + PLATE", 
                                      (x1, y1-10), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 0, 255), 2)
                            
                            # Show detected plate in separate window
                            if plate.shape[0] > 20 and plate.shape[1] > 60:
                                plate_resized = cv2.resize(plate, (200, 60))
                                cv2.imshow('Detected Plate', plate_resized)
                        else:
                            cv2.putText(annotated_frame, vehicle_type, 
                                      (x1, y1-10), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 255, 0), 2)
                
                cv2.imshow('Sentrix Plate Detection Test', annotated_frame)
                
                if cv2.waitKey(1) & 0xFF == ord('q'):
                    break
    
    except KeyboardInterrupt:
        pass
    
    finally:
        cv2.destroyAllWindows()
        camera.release()
        print("Plate detection test completed")

if __name__ == "__main__":
    test_plate_detection()