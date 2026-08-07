"""
Vehicle Color Classification Module
"""

import cv2
import numpy as np
from typing import Tuple, List, Dict
import colorsys
from collections import Counter
from sklearn.cluster import KMeans
import webcolors

class ColorClassifier:
    """Vehicle color classification using computer vision techniques"""
    
    def __init__(self):
        """Initialize color classifier"""
        # Define common vehicle colors in BGR format
        self.color_ranges = {
            'white': {
                'lower_hsv': np.array([0, 0, 200]),
                'upper_hsv': np.array([180, 30, 255]),
                'bgr': (255, 255, 255)
            },
            'black': {
                'lower_hsv': np.array([0, 0, 0]),
                'upper_hsv': np.array([180, 255, 50]),
                'bgr': (0, 0, 0)
            },
            'gray': {
                'lower_hsv': np.array([0, 0, 50]),
                'upper_hsv': np.array([180, 30, 200]),
                'bgr': (128, 128, 128)
            },
            'silver': {
                'lower_hsv': np.array([0, 0, 100]),
                'upper_hsv': np.array([180, 25, 220]),
                'bgr': (192, 192, 192)
            },
            'red': {
                'lower_hsv': np.array([0, 100, 100]),
                'upper_hsv': np.array([10, 255, 255]),
                'bgr': (0, 0, 255)
            },
            'red2': {  # Upper red range (HSV wraps around)
                'lower_hsv': np.array([170, 100, 100]),
                'upper_hsv': np.array([180, 255, 255]),
                'bgr': (0, 0, 255)
            },
            'blue': {
                'lower_hsv': np.array([100, 100, 100]),
                'upper_hsv': np.array([130, 255, 255]),
                'bgr': (255, 0, 0)
            },
            'green': {
                'lower_hsv': np.array([40, 100, 100]),
                'upper_hsv': np.array([80, 255, 255]),
                'bgr': (0, 255, 0)
            },
            'yellow': {
                'lower_hsv': np.array([20, 100, 100]),
                'upper_hsv': np.array([30, 255, 255]),
                'bgr': (0, 255, 255)
            },
            'orange': {
                'lower_hsv': np.array([10, 100, 100]),
                'upper_hsv': np.array([20, 255, 255]),
                'bgr': (0, 165, 255)
            },
            'brown': {
                'lower_hsv': np.array([8, 100, 50]),
                'upper_hsv': np.array([20, 255, 150]),
                'bgr': (42, 42, 165)
            },
            'purple': {
                'lower_hsv': np.array([130, 100, 100]),
                'upper_hsv': np.array([160, 255, 255]),
                'bgr': (128, 0, 128)
            }
        }
        
        # Color priority for ambiguous cases
        self.color_priority = ['white', 'black', 'silver', 'gray', 'red', 'blue', 'green', 'yellow']
    
    def predict_color(self, vehicle_image: np.ndarray) -> str:
        """
        Predict vehicle color from image
        
        Args:
            vehicle_image: Cropped vehicle image
            
        Returns:
            Predicted color name
        """
        try:
            if vehicle_image is None or vehicle_image.size == 0:
                return 'unknown'
            
            # Use multiple methods and combine results
            methods = [
                self._predict_by_hsv_ranges,
                self._predict_by_dominant_color,
                self._predict_by_histogram_analysis
            ]
            
            results = []
            confidences = []
            
            for method in methods:
                color, confidence = method(vehicle_image)
                if color and confidence > 0.3:
                    results.append(color)
                    confidences.append(confidence)
            
            if not results:
                return 'unknown'
            
            # Choose color with highest confidence
            best_idx = np.argmax(confidences)
            return results[best_idx]
            
        except Exception as e:
            print(f"Error in color prediction: {e}")
            return 'unknown'
    
    def _predict_by_hsv_ranges(self, image: np.ndarray) -> Tuple[str, float]:
        """Predict color using HSV range matching"""
        try:
            # Convert to HSV
            hsv = cv2.cvtColor(image, cv2.COLOR_BGR2HSV)
            
            # Focus on middle region of the vehicle (avoid shadows/highlights)
            h, w = hsv.shape[:2]
            roi = hsv[h//4:3*h//4, w//4:3*w//4]
            
            best_color = 'unknown'
            best_percentage = 0.0
            
            for color_name, color_info in self.color_ranges.items():
                # Create mask for this color
                mask = cv2.inRange(roi, color_info['lower_hsv'], color_info['upper_hsv'])
                
                # Calculate percentage of pixels matching this color
                percentage = np.sum(mask > 0) / mask.size
                
                if percentage > best_percentage:
                    best_percentage = percentage
                    best_color = color_name
            
            # Handle red color wrap-around in HSV
            if 'red2' in self.color_ranges:
                mask_red2 = cv2.inRange(roi, self.color_ranges['red2']['lower_hsv'], 
                                       self.color_ranges['red2']['upper_hsv'])
                red_percentage = np.sum(mask_red2 > 0) / mask_red2.size
                
                if red_percentage > best_percentage:
                    best_percentage = red_percentage
                    best_color = 'red'
            
            # Normalize red2 to red
            if best_color == 'red2':
                best_color = 'red'
            
            return best_color, best_percentage
            
        except Exception as e:
            print(f"Error in HSV range prediction: {e}")
            return 'unknown', 0.0
    
    def _predict_by_dominant_color(self, image: np.ndarray) -> Tuple[str, float]:
        """Predict color using dominant color analysis"""
        try:
            # Resize for faster processing
            small_image = cv2.resize(image, (64, 64))
            
            # Reshape to list of pixels
            pixels = small_image.reshape(-1, 3)
            
            # Use K-means to find dominant colors
            kmeans = KMeans(n_clusters=3, random_state=42, n_init=10)
            kmeans.fit(pixels)
            
            # Get the most dominant color (largest cluster)
            labels = kmeans.labels_
            label_counts = Counter(labels)
            dominant_label = label_counts.most_common(1)[0][0]
            dominant_color_bgr = kmeans.cluster_centers_[dominant_label].astype(int)
            
            # Convert BGR to HSV for comparison
            dominant_hsv = cv2.cvtColor(np.uint8([[dominant_color_bgr]]), cv2.COLOR_BGR2HSV)[0][0]
            
            # Find closest predefined color
            best_color = 'unknown'
            best_distance = float('inf')
            
            for color_name, color_info in self.color_ranges.items():
                if color_name == 'red2':  # Skip duplicate red
                    continue
                
                # Calculate distance in HSV space
                color_hsv = cv2.cvtColor(np.uint8([[color_info['bgr']]]), cv2.COLOR_BGR2HSV)[0][0]
                
                # Handle hue wrap-around for red
                hue_diff = min(abs(dominant_hsv[0] - color_hsv[0]), 
                              180 - abs(dominant_hsv[0] - color_hsv[0]))
                sat_diff = abs(dominant_hsv[1] - color_hsv[1])
                val_diff = abs(dominant_hsv[2] - color_hsv[2])
                
                distance = np.sqrt(hue_diff**2 + sat_diff**2 + val_diff**2)
                
                if distance < best_distance:
                    best_distance = distance
                    best_color = color_name
            
            # Calculate confidence based on cluster dominance
            dominant_percentage = label_counts.most_common(1)[0][1] / len(labels)
            confidence = dominant_percentage * (1 - best_distance / 300)  # Normalize distance
            
            return best_color, confidence
            
        except Exception as e:
            print(f"Error in dominant color prediction: {e}")
            return 'unknown', 0.0
    
    def _predict_by_histogram_analysis(self, image: np.ndarray) -> Tuple[str, float]:
        """Predict color using histogram analysis"""
        try:
            # Convert to HSV
            hsv = cv2.cvtColor(image, cv2.COLOR_BGR2HSV)
            
            # Calculate histogram for hue channel
            hue_hist = cv2.calcHist([hsv], [0], None, [180], [0, 180])
            
            # Find peak hue value
            peak_hue = np.argmax(hue_hist)
            peak_value = hue_hist[peak_hue][0]
            
            # Calculate saturation and value for peak hue region
            hue_mask = cv2.inRange(hsv[:,:,0], max(0, peak_hue-10), min(179, peak_hue+10))
            
            if np.sum(hue_mask) > 0:
                avg_saturation = np.mean(hsv[:,:,1][hue_mask > 0])
                avg_value = np.mean(hsv[:,:,2][hue_mask > 0])
            else:
                avg_saturation = np.mean(hsv[:,:,1])
                avg_value = np.mean(hsv[:,:,2])
            
            # Classify based on HSV values
            if avg_value < 50:
                color = 'black'
            elif avg_saturation < 30 and avg_value > 200:
                color = 'white'
            elif avg_saturation < 30:
                if avg_value > 150:
                    color = 'silver'
                else:
                    color = 'gray'
            else:
                # Color classification based on hue
                if peak_hue < 10 or peak_hue > 170:
                    color = 'red'
                elif 10 <= peak_hue < 25:
                    color = 'orange'
                elif 25 <= peak_hue < 35:
                    color = 'yellow'
                elif 35 <= peak_hue < 85:
                    color = 'green'
                elif 85 <= peak_hue < 135:
                    color = 'blue'
                elif 135 <= peak_hue <= 170:
                    color = 'purple'
                else:
                    color = 'unknown'
            
            # Calculate confidence based on histogram peak strength
            total_pixels = image.shape[0] * image.shape[1]
            confidence = min(1.0, peak_value / (total_pixels * 0.1))
            
            return color, confidence
            
        except Exception as e:
            print(f"Error in histogram analysis: {e}")
            return 'unknown', 0.0
    
    def get_color_distribution(self, image: np.ndarray, top_n: int = 5) -> List[Tuple[str, float]]:
        """
        Get color distribution of the image
        
        Args:
            image: Input image
            top_n: Number of top colors to return
            
        Returns:
            List of (color_name, percentage) tuples
        """
        try:
            hsv = cv2.cvtColor(image, cv2.COLOR_BGR2HSV)
            h, w = hsv.shape[:2]
            roi = hsv[h//4:3*h//4, w//4:3*w//4]
            
            color_percentages = []
            
            for color_name, color_info in self.color_ranges.items():
                if color_name == 'red2':
                    continue
                
                mask = cv2.inRange(roi, color_info['lower_hsv'], color_info['upper_hsv'])
                percentage = np.sum(mask > 0) / mask.size * 100
                
                if percentage > 1.0:  # Only include colors with >1% coverage
                    color_percentages.append((color_name, percentage))
            
            # Handle red wrap-around
            if 'red2' in self.color_ranges:
                mask_red1 = cv2.inRange(roi, self.color_ranges['red']['lower_hsv'], 
                                      self.color_ranges['red']['upper_hsv'])
                mask_red2 = cv2.inRange(roi, self.color_ranges['red2']['lower_hsv'], 
                                      self.color_ranges['red2']['upper_hsv'])
                red_percentage = (np.sum(mask_red1 > 0) + np.sum(mask_red2 > 0)) / mask.size * 100
                
                if red_percentage > 1.0:
                    color_percentages.append(('red', red_percentage))
            
            # Sort by percentage and return top N
            color_percentages.sort(key=lambda x: x[1], reverse=True)
            return color_percentages[:top_n]
            
        except Exception as e:
            print(f"Error getting color distribution: {e}")
            return []
    
    def visualize_color_detection(self, image: np.ndarray) -> np.ndarray:
        """
        Create visualization of color detection process
        
        Args:
            image: Input image
            
        Returns:
            Visualization image
        """
        try:
            # Create visualization canvas
            vis_height = 400
            vis_width = image.shape[1] + 300
            visualization = np.ones((vis_height, vis_width, 3), dtype=np.uint8) * 255
            
            # Resize input image to fit
            img_height = 200
            img_width = int(image.shape[1] * img_height / image.shape[0])
            resized_img = cv2.resize(image, (img_width, img_height))
            
            # Place original image
            visualization[10:10+img_height, 10:10+img_width] = resized_img
            
            # Get color distribution
            color_dist = self.get_color_distribution(image, top_n=8)
            predicted_color = self.predict_color(image)
            
            # Draw color distribution bars
            y_start = 10
            bar_height = 20
            bar_width = 200
            x_start = img_width + 30
            
            cv2.putText(visualization, f"Predicted: {predicted_color.upper()}", 
                       (x_start, y_start + 15), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 0, 0), 2)
            
            y_start += 40
            cv2.putText(visualization, "Color Distribution:", 
                       (x_start, y_start), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 0, 0), 1)
            
            y_start += 25
            for i, (color_name, percentage) in enumerate(color_dist):
                # Get color BGR value
                color_bgr = self.color_ranges.get(color_name, {}).get('bgr', (128, 128, 128))
                
                # Draw color bar
                bar_length = int(bar_width * percentage / 100)
                cv2.rectangle(visualization, (x_start, y_start + i * 30), 
                            (x_start + bar_length, y_start + i * 30 + bar_height), 
                            color_bgr, -1)
                
                # Draw border
                cv2.rectangle(visualization, (x_start, y_start + i * 30), 
                            (x_start + bar_width, y_start + i * 30 + bar_height), 
                            (0, 0, 0), 1)
                
                # Add text
                cv2.putText(visualization, f"{color_name}: {percentage:.1f}%", 
                           (x_start + bar_width + 10, y_start + i * 30 + 15), 
                           cv2.FONT_HERSHEY_SIMPLEX, 0.4, (0, 0, 0), 1)
            
            return visualization
            
        except Exception as e:
            print(f"Error creating visualization: {e}")
            return image
    
    def get_classifier_info(self) -> dict:
        """Get classifier information"""
        return {
            'supported_colors': list(self.color_ranges.keys()),
            'methods': ['hsv_ranges', 'dominant_color', 'histogram_analysis'],
            'total_colors': len(self.color_ranges) - 1  # Exclude red2
        }

# Test function
def test_color_classification():
    """Test color classification with webcam"""
    import sys
    sys.path.append('..')
    from camera.webcam import WebcamCapture
    from detection.vehicle_detector import VehicleDetector
    
    color_classifier = ColorClassifier()
    vehicle_detector = VehicleDetector()
    camera = WebcamCapture()
    
    print("Testing color classification...")
    print("Classifier info:", color_classifier.get_classifier_info())
    
    classification_count = 0
    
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
                        # Classify color
                        predicted_color = color_classifier.predict_color(vehicle_crop)
                        classification_count += 1
                        
                        # Draw results
                        color_bgr = color_classifier.color_ranges.get(predicted_color, {}).get('bgr', (128, 128, 128))
                        cv2.rectangle(annotated_frame, (x1, y1), (x2, y2), color_bgr, 3)
                        
                        label = f"{predicted_color.upper()} {vehicle_type}"
                        cv2.putText(annotated_frame, label, (x1, y1-10), 
                                  cv2.FONT_HERSHEY_SIMPLEX, 0.6, color_bgr, 2)
                        
                        # Show color visualization for first vehicle
                        if classification_count == 1 or classification_count % 30 == 0:
                            color_vis = color_classifier.visualize_color_detection(vehicle_crop)
                            cv2.imshow('Color Analysis', color_vis)
                        
                        print(f"Vehicle #{classification_count}: {predicted_color} {vehicle_type}")
                
                # Add statistics
                cv2.putText(annotated_frame, f"Classifications: {classification_count}", 
                          (10, 30), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (255, 255, 255), 2)
                
                cv2.imshow('Sentrix Color Classification Test', annotated_frame)
                
                if cv2.waitKey(1) & 0xFF == ord('q'):
                    break
    
    except KeyboardInterrupt:
        pass
    
    finally:
        cv2.destroyAllWindows()
        camera.release()
        print(f"Color classification test completed: {classification_count} vehicles classified")

if __name__ == "__main__":
    test_color_classification()