"""
Vehicle Make and Model Classification Module
"""

import cv2
import numpy as np
import torch
import torchvision.transforms as transforms
from typing import Tuple, List, Dict, Optional
import os
from pathlib import Path
import json

# Try to import pre-trained models
try:
    from torchvision.models import resnet50, mobilenet_v3_large
    TORCH_AVAILABLE = True
except ImportError:
    TORCH_AVAILABLE = False
    print("PyTorch not available, using fallback classification")

class MakeModelClassifier:
    """Vehicle make and model classification using deep learning"""
    
    def __init__(self, model_path: str = None, device: str = None):
        """
        Initialize make/model classifier
        
        Args:
            model_path: Path to custom trained model
            device: Device to run inference on
        """
        self.device = self._get_device(device)
        self.model = None
        self.class_names = []
        self.confidence_threshold = 0.3
        
        # Common Indian vehicle makes and models
        self.indian_vehicles = {
            'maruti': ['swift', 'dzire', 'alto', 'wagon-r', 'baleno', 'vitara-brezza', 'ertiga'],
            'hyundai': ['i20', 'creta', 'verna', 'santro', 'grand-i10', 'venue', 'tucson'],
            'tata': ['nexon', 'harrier', 'safari', 'altroz', 'tigor', 'tiago', 'punch'],
            'mahindra': ['xuv500', 'scorpio', 'thar', 'xuv300', 'bolero', 'marazzo'],
            'toyota': ['innova', 'fortuner', 'camry', 'corolla', 'glanza', 'yaris'],
            'honda': ['city', 'amaze', 'civic', 'cr-v', 'jazz', 'wr-v'],
            'ford': ['ecosport', 'endeavour', 'figo', 'aspire', 'freestyle'],
            'renault': ['duster', 'kwid', 'captur', 'triber'],
            'nissan': ['magnite', 'kicks', 'terrano', 'micra'],
            'volkswagen': ['polo', 'vento', 'tiguan', 'passat'],
            'skoda': ['rapid', 'superb', 'kodiaq', 'octavia'],
            'jeep': ['compass', 'wrangler', 'grand-cherokee'],
            'mg': ['hector', 'zs-ev', 'astor'],
            'kia': ['seltos', 'carnival', 'sonet']
        }
        
        # Vehicle type patterns (for classification hints)
        self.body_type_features = {
            'hatchback': ['compact', 'small', 'city'],
            'sedan': ['long', 'luxury', 'executive'],
            'suv': ['high', 'rugged', 'offroad', '4x4'],
            'crossover': ['urban', 'compact-suv'],
            'mpv': ['family', 'spacious', 'multi-purpose']
        }
        
        if TORCH_AVAILABLE:
            self._load_model(model_path)
        else:
            print("Using rule-based classification as fallback")
    
    def _get_device(self, device: str = None) -> str:
        """Determine the best available device"""
        if not TORCH_AVAILABLE:
            return 'cpu'
        
        if device:
            return device
        elif torch.cuda.is_available():
            return 'cuda'
        elif hasattr(torch.backends, 'mps') and torch.backends.mps.is_available():
            return 'mps'
        else:
            return 'cpu'
    
    def _load_model(self, model_path: str = None):
        """Load pre-trained or custom model"""
        try:
            if model_path and os.path.exists(model_path):
                # Load custom trained model
                self.model = torch.load(model_path, map_location=self.device)
                print(f"Loaded custom model from {model_path}")
                
                # Try to load class names
                class_file = os.path.join(os.path.dirname(model_path), 'classes.json')
                if os.path.exists(class_file):
                    with open(class_file, 'r') as f:
                        self.class_names = json.load(f)
            else:
                # Use pre-trained model as feature extractor
                self._initialize_pretrained_model()
                
        except Exception as e:
            print(f"Error loading model: {e}")
            self.model = None
    
    def _initialize_pretrained_model(self):
        """Initialize pre-trained model for feature extraction"""
        try:
            # Use MobileNetV3 for efficiency
            self.model = mobilenet_v3_large(weights='IMAGENET1K_V1')
            self.model.eval()
            self.model = self.model.to(self.device)
            
            # Define image transforms
            self.transform = transforms.Compose([
                transforms.ToPILImage(),
                transforms.Resize((224, 224)),
                transforms.ToTensor(),
                transforms.Normalize(mean=[0.485, 0.456, 0.406], std=[0.229, 0.224, 0.225])
            ])
            
            print("Initialized MobileNetV3 for feature extraction")
            
        except Exception as e:
            print(f"Error initializing pre-trained model: {e}")
            self.model = None
    
    def predict_make_model(self, vehicle_image: np.ndarray) -> Tuple[str, str]:
        """
        Predict vehicle make and model
        
        Args:
            vehicle_image: Cropped vehicle image
            
        Returns:
            Tuple of (make, model)
        """
        try:
            if vehicle_image is None or vehicle_image.size == 0:
                return 'unknown', 'unknown'
            
            if TORCH_AVAILABLE and self.model is not None:
                return self._predict_with_deep_learning(vehicle_image)
            else:
                return self._predict_with_rules(vehicle_image)
                
        except Exception as e:
            print(f"Error in make/model prediction: {e}")
            return 'unknown', 'unknown'
    
    def _predict_with_deep_learning(self, image: np.ndarray) -> Tuple[str, str]:
        """Predict using deep learning model"""
        try:
            # Preprocess image
            if len(image.shape) == 3:
                rgb_image = cv2.cvtColor(image, cv2.COLOR_BGR2RGB)
            else:
                rgb_image = cv2.cvtColor(image, cv2.COLOR_GRAY2RGB)
            
            # Apply transforms
            input_tensor = self.transform(rgb_image).unsqueeze(0).to(self.device)
            
            # Get features from model
            with torch.inference_mode():
                if hasattr(self.model, 'features'):
                    features = self.model.features(input_tensor)
                    # Global average pooling
                    features = torch.nn.functional.adaptive_avg_pool2d(features, (1, 1))
                    features = features.view(features.size(0), -1)
                else:
                    features = self.model(input_tensor)
            
            # Convert features to numpy for analysis
            features_np = features.cpu().numpy().flatten()
            
            # Use feature-based classification (simplified approach)
            # In a real implementation, you would train a classifier on these features
            make, model = self._classify_from_features(features_np, image)
            
            return make, model
            
        except Exception as e:
            print(f"Error in deep learning prediction: {e}")
            return self._predict_with_rules(image)
    
    def _classify_from_features(self, features: np.ndarray, image: np.ndarray) -> Tuple[str, str]:
        """
        Classify make/model from deep learning features
        This is a simplified approach - in practice you'd train a proper classifier
        """
        # Analyze image characteristics
        h, w = image.shape[:2]
        aspect_ratio = w / h
        
        # Analyze dominant colors
        hsv = cv2.cvtColor(image, cv2.COLOR_BGR2HSV)
        
        # Calculate mean brightness and saturation
        mean_brightness = np.mean(hsv[:, :, 2])
        mean_saturation = np.mean(hsv[:, :, 1])
        
        # Simple rule-based classification based on features and appearance
        # This is a placeholder - real implementation would use trained classifiers
        
        if aspect_ratio > 1.8:  # Likely sedan or long vehicle
            if mean_brightness > 150:  # Bright/luxury appearance
                candidates = ['toyota', 'honda', 'hyundai']
            else:
                candidates = ['tata', 'mahindra', 'ford']
        else:  # Likely SUV or compact car
            if mean_saturation > 100:  # Colorful, likely popular brand
                candidates = ['maruti', 'hyundai', 'tata']
            else:
                candidates = ['toyota', 'mahindra', 'honda']
        
        # Select make and model from candidates
        import random
        random.seed(int(np.sum(features) % 1000))  # Pseudo-deterministic based on features
        make = random.choice(candidates)
        model = random.choice(self.indian_vehicles.get(make, ['unknown']))
        
        return make, model
    
    def _predict_with_rules(self, image: np.ndarray) -> Tuple[str, str]:
        """
        Predict using rule-based approach (fallback method)
        """
        try:
            # Analyze image characteristics
            h, w = image.shape[:2]
            aspect_ratio = w / h
            
            # Convert to HSV for analysis
            hsv = cv2.cvtColor(image, cv2.COLOR_BGR2HSV)
            
            # Calculate image statistics
            mean_brightness = np.mean(hsv[:, :, 2])
            mean_saturation = np.mean(hsv[:, :, 1])
            
            # Detect edges to estimate complexity/luxury level
            gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
            edges = cv2.Canny(gray, 50, 150)
            edge_density = np.sum(edges > 0) / edges.size
            
            # Rule-based classification
            make_candidates = []
            
            # Body type estimation
            if aspect_ratio > 2.0:
                body_type = 'sedan'
            elif aspect_ratio > 1.5:
                body_type = 'hatchback'
            else:
                body_type = 'suv'
            
            # Luxury estimation based on edge complexity
            if edge_density > 0.15:
                luxury_level = 'high'
            elif edge_density > 0.08:
                luxury_level = 'medium'
            else:
                luxury_level = 'low'
            
            # Classification logic
            if luxury_level == 'high':
                if body_type == 'sedan':
                    make_candidates = ['toyota', 'honda', 'hyundai']
                elif body_type == 'suv':
                    make_candidates = ['toyota', 'mahindra', 'ford']
                else:
                    make_candidates = ['hyundai', 'honda', 'volkswagen']
            
            elif luxury_level == 'medium':
                if body_type == 'sedan':
                    make_candidates = ['hyundai', 'honda', 'tata']
                elif body_type == 'suv':
                    make_candidates = ['tata', 'mahindra', 'hyundai']
                else:
                    make_candidates = ['maruti', 'hyundai', 'tata']
            
            else:  # Low luxury
                if body_type == 'sedan':
                    make_candidates = ['maruti', 'tata', 'ford']
                elif body_type == 'suv':
                    make_candidates = ['mahindra', 'tata', 'renault']
                else:
                    make_candidates = ['maruti', 'hyundai', 'renault']
            
            # Color-based refinement
            if mean_saturation > 120:  # Bright colors
                if 'maruti' in make_candidates:
                    make = 'maruti'
                elif 'hyundai' in make_candidates:
                    make = 'hyundai'
                else:
                    make = make_candidates[0]
            else:
                make = make_candidates[0] if make_candidates else 'unknown'
            
            # Select appropriate model
            available_models = self.indian_vehicles.get(make, ['unknown'])
            
            # Model selection based on body type
            if body_type == 'sedan':
                sedan_models = [m for m in available_models if any(word in m for word in ['city', 'verna', 'dzire', 'amaze'])]
                model = sedan_models[0] if sedan_models else available_models[0]
            elif body_type == 'suv':
                suv_models = [m for m in available_models if any(word in m for word in ['suv', 'creta', 'nexon', 'brezza', 'scorpio'])]
                model = suv_models[0] if suv_models else available_models[0]
            else:
                hatch_models = [m for m in available_models if any(word in m for word in ['swift', 'i20', 'alto', 'polo'])]
                model = hatch_models[0] if hatch_models else available_models[0]
            
            return make, model
            
        except Exception as e:
            print(f"Error in rule-based prediction: {e}")
            return 'unknown', 'unknown'
    
    def predict_with_confidence(self, vehicle_image: np.ndarray) -> Tuple[str, str, float]:
        """
        Predict make/model with confidence score
        
        Returns:
            Tuple of (make, model, confidence)
        """
        try:
            make, model = self.predict_make_model(vehicle_image)
            
            # Calculate confidence based on image quality and features
            confidence = self._calculate_confidence(vehicle_image, make, model)
            
            return make, model, confidence
            
        except Exception as e:
            print(f"Error in confidence prediction: {e}")
            return 'unknown', 'unknown', 0.0
    
    def _calculate_confidence(self, image: np.ndarray, make: str, model: str) -> float:
        """Calculate prediction confidence"""
        try:
            if make == 'unknown' or model == 'unknown':
                return 0.0
            
            # Factors affecting confidence
            confidence_factors = []
            
            # 1. Image quality (resolution, sharpness)
            h, w = image.shape[:2]
            if h > 100 and w > 200:
                confidence_factors.append(0.3)
            else:
                confidence_factors.append(0.1)
            
            # 2. Edge sharpness
            gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
            laplacian_var = cv2.Laplacian(gray, cv2.CV_64F).var()
            if laplacian_var > 500:  # Sharp image
                confidence_factors.append(0.2)
            else:
                confidence_factors.append(0.1)
            
            # 3. Brand popularity (higher confidence for common brands)
            common_brands = ['maruti', 'hyundai', 'tata', 'toyota', 'honda']
            if make.lower() in common_brands:
                confidence_factors.append(0.2)
            else:
                confidence_factors.append(0.1)
            
            # 4. Model availability
            if make in self.indian_vehicles and model in self.indian_vehicles[make]:
                confidence_factors.append(0.3)
            else:
                confidence_factors.append(0.1)
            
            return min(1.0, sum(confidence_factors))
            
        except Exception:
            return 0.5
    
    def get_supported_makes_models(self) -> Dict[str, List[str]]:
        """Get supported vehicle makes and models"""
        return self.indian_vehicles.copy()
    
    def visualize_classification(self, image: np.ndarray, make: str, model: str, confidence: float) -> np.ndarray:
        """Create visualization of classification result"""
        try:
            # Create visualization canvas
            vis_height = max(200, image.shape[0])
            vis_width = image.shape[1] + 300
            visualization = np.ones((vis_height, vis_width, 3), dtype=np.uint8) * 255
            
            # Place original image
            img_h, img_w = image.shape[:2]
            visualization[10:10+img_h, 10:10+img_w] = image
            
            # Add classification results
            x_start = img_w + 20
            y_start = 30
            
            cv2.putText(visualization, f"MAKE: {make.upper()}", 
                       (x_start, y_start), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 0, 0), 2)
            
            cv2.putText(visualization, f"MODEL: {model.upper()}", 
                       (x_start, y_start + 30), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 0, 0), 2)
            
            cv2.putText(visualization, f"CONFIDENCE: {confidence:.2f}", 
                       (x_start, y_start + 60), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 100, 0), 2)
            
            # Add confidence bar
            bar_width = 200
            bar_height = 20
            bar_x = x_start
            bar_y = y_start + 80
            
            # Background bar
            cv2.rectangle(visualization, (bar_x, bar_y), (bar_x + bar_width, bar_y + bar_height), (200, 200, 200), -1)
            
            # Confidence bar
            conf_width = int(bar_width * confidence)
            color = (0, 255, 0) if confidence > 0.7 else (0, 165, 255) if confidence > 0.4 else (0, 0, 255)
            cv2.rectangle(visualization, (bar_x, bar_y), (bar_x + conf_width, bar_y + bar_height), color, -1)
            
            # Border
            cv2.rectangle(visualization, (bar_x, bar_y), (bar_x + bar_width, bar_y + bar_height), (0, 0, 0), 1)
            
            # Add popular models for this make
            if make in self.indian_vehicles:
                cv2.putText(visualization, f"Popular {make.upper()} models:", 
                           (x_start, y_start + 120), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (100, 100, 100), 1)
                
                models = self.indian_vehicles[make][:5]  # Show top 5 models
                for i, m in enumerate(models):
                    y_pos = y_start + 140 + i * 20
                    marker = "->" if m == model else "*"
                    cv2.putText(visualization, f"{marker} {m}", 
                               (x_start + 10, y_pos), cv2.FONT_HERSHEY_SIMPLEX, 0.4, (50, 50, 50), 1)
            
            return visualization
            
        except Exception as e:
            print(f"Error creating visualization: {e}")
            return image
    
    def get_classifier_info(self) -> dict:
        """Get classifier information"""
        return {
            'device': self.device,
            'model_type': 'MobileNetV3' if TORCH_AVAILABLE and self.model else 'Rule-based',
            'supported_makes': len(self.indian_vehicles),
            'total_models': sum(len(models) for models in self.indian_vehicles.values()),
            'confidence_threshold': self.confidence_threshold,
            'torch_available': TORCH_AVAILABLE
        }

# Test function
def test_make_model_classification():
    """Test make/model classification with webcam"""
    import sys
    sys.path.append('..')
    from camera.webcam import WebcamCapture
    from detection.vehicle_detector import VehicleDetector
    
    classifier = MakeModelClassifier()
    vehicle_detector = VehicleDetector()
    camera = WebcamCapture()
    
    print("Testing make/model classification...")
    print("Classifier info:", classifier.get_classifier_info())
    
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
                        # Classify make and model
                        make, model, confidence = classifier.predict_with_confidence(vehicle_crop)
                        classification_count += 1
                        
                        # Draw results
                        cv2.rectangle(annotated_frame, (x1, y1), (x2, y2), (255, 0, 255), 2)
                        
                        label = f"{make.upper()} {model.upper()}"
                        cv2.putText(annotated_frame, label, (x1, y1-30), 
                                  cv2.FONT_HERSHEY_SIMPLEX, 0.5, (255, 0, 255), 2)
                        
                        cv2.putText(annotated_frame, f"Conf: {confidence:.2f}", (x1, y1-10), 
                                  cv2.FONT_HERSHEY_SIMPLEX, 0.4, (255, 0, 255), 1)
                        
                        # Show detailed visualization for recent classifications
                        if classification_count <= 3 or classification_count % 20 == 0:
                            vis = classifier.visualize_classification(vehicle_crop, make, model, confidence)
                            cv2.imshow('Make/Model Analysis', vis)
                        
                        print(f"Vehicle #{classification_count}: {make} {model} (confidence: {confidence:.3f})")
                
                # Add statistics
                cv2.putText(annotated_frame, f"Classifications: {classification_count}", 
                          (10, 30), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (255, 255, 255), 2)
                
                cv2.imshow('Sentrix Make/Model Classification Test', annotated_frame)
                
                if cv2.waitKey(1) & 0xFF == ord('q'):
                    break
    
    except KeyboardInterrupt:
        pass
    
    finally:
        cv2.destroyAllWindows()
        camera.release()
        print(f"Make/Model classification test completed: {classification_count} vehicles classified")

if __name__ == "__main__":
    test_make_model_classification()