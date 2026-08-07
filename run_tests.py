"""
Sentrix Test Runner
Run comprehensive tests for all modules
"""

import sys
import time
import traceback
from pathlib import Path

# Add project root to path
project_root = Path(__file__).parent
sys.path.insert(0, str(project_root))

def run_module_test(module_name, test_function_name):
    """Run test for a specific module"""
    print(f"\n{'='*60}")
    print(f"Testing {module_name}")
    print(f"{'='*60}")
    
    try:
        # Import the module
        if module_name == 'camera.webcam':
            from camera.webcam import test_webcam
            test_function = test_webcam
        elif module_name == 'camera.rtsp':
            from camera.rtsp import test_rtsp
            test_function = lambda: test_rtsp('rtsp://example.com/stream')
        elif module_name == 'detection.vehicle_detector':
            from detection.vehicle_detector import test_vehicle_detection
            test_function = test_vehicle_detection
        elif module_name == 'detection.plate_detector':
            from detection.plate_detector import test_plate_detection
            test_function = test_plate_detection
        elif module_name == 'ocr.easyocr_reader':
            from ocr.easyocr_reader import test_ocr
            test_function = test_ocr
        elif module_name == 'preprocessing.image_processing':
            from preprocessing.image_processing import test_image_processing
            test_function = test_image_processing
        elif module_name == 'classification.color_classifier':
            from classification.color_classifier import test_color_classification
            test_function = test_color_classification
        elif module_name == 'classification.make_model_classifier':
            from classification.make_model_classifier import test_make_model_classification
            test_function = test_make_model_classification
        elif module_name == 'database.database':
            from database.database import test_database
            test_function = test_database
        elif module_name == 'alerts.alert_engine':
            from alerts.alert_engine import test_alert_engine
            test_function = test_alert_engine
        else:
            print(f"Unknown module: {module_name}")
            return False
        
        # Run the test
        start_time = time.time()
        test_function()
        end_time = time.time()
        
        print(f"\n✅ {module_name} test completed successfully in {end_time - start_time:.2f} seconds")
        return True
        
    except KeyboardInterrupt:
        print(f"\n⚠️ {module_name} test interrupted by user")
        return False
    except Exception as e:
        print(f"\n❌ {module_name} test failed: {str(e)}")
        print(f"Traceback: {traceback.format_exc()}")
        return False

def run_quick_tests():
    """Run quick tests that don't require camera or user interaction"""
    print("Running Quick Tests (no camera required)")
    print("="*60)
    
    quick_tests = [
        'database.database',
        'alerts.alert_engine'
    ]
    
    results = {}
    for module in quick_tests:
        results[module] = run_module_test(module, 'test')
    
    return results

def run_all_tests():
    """Run all available tests"""
    print("Running All Sentrix Tests")
    print("="*60)
    
    all_tests = [
        'database.database',
        'alerts.alert_engine',
        'preprocessing.image_processing',
        'classification.color_classifier',
        'classification.make_model_classifier',
        'ocr.easyocr_reader',
        'detection.vehicle_detector',
        'detection.plate_detector',
        'camera.webcam',
    ]
    
    results = {}
    for module in all_tests:
        results[module] = run_module_test(module, 'test')
        
        # Ask user if they want to continue for camera-dependent tests
        if module in ['camera.webcam', 'detection.vehicle_detector', 'detection.plate_detector']:
            if not results[module]:
                continue_tests = input(f"\nContinue with remaining tests? (y/n): ").lower().strip()
                if continue_tests != 'y':
                    break
    
    return results

def print_test_summary(results):
    """Print summary of test results"""
    print(f"\n{'='*60}")
    print("TEST SUMMARY")
    print(f"{'='*60}")
    
    passed = sum(1 for result in results.values() if result)
    failed = len(results) - passed
    
    print(f"Total Tests: {len(results)}")
    print(f"Passed: {passed}")
    print(f"Failed: {failed}")
    
    if failed > 0:
        print(f"\nFailed Tests:")
        for module, result in results.items():
            if not result:
                print(f"  ❌ {module}")
    
    print(f"\nPassed Tests:")
    for module, result in results.items():
        if result:
            print(f"  ✅ {module}")

def check_dependencies():
    """Check if required dependencies are installed"""
    print("Checking Dependencies...")
    print("-" * 40)
    
    required_packages = [
        'cv2', 'numpy', 'torch', 'ultralytics', 'easyocr',
        'flask', 'sqlite3', 'sklearn'
    ]
    
    missing_packages = []
    
    for package in required_packages:
        try:
            if package == 'cv2':
                import cv2
            elif package == 'torch':
                import torch
            elif package == 'sklearn':
                import sklearn
            elif package == 'sqlite3':
                import sqlite3
            else:
                __import__(package)
            print(f"✅ {package}")
        except ImportError:
            print(f"❌ {package} (missing)")
            missing_packages.append(package)
    
    if missing_packages:
        print(f"\nMissing packages: {', '.join(missing_packages)}")
        print("Please install missing packages using: pip install -r requirements.txt")
        return False
    
    print("\nAll dependencies are installed!")
    return True

def main():
    """Main test runner"""
    print("Sentrix AI Vehicle Surveillance System - Test Runner")
    print("=" * 60)
    
    # Check dependencies first
    if not check_dependencies():
        return
    
    # Menu
    print("\nSelect test mode:")
    print("1. Quick Tests (no camera required)")
    print("2. All Tests (including camera tests)")
    print("3. Single Module Test")
    print("4. Check System Info")
    
    choice = input("\nEnter your choice (1-4): ").strip()
    
    if choice == '1':
        results = run_quick_tests()
        print_test_summary(results)
    
    elif choice == '2':
        print("\nWarning: This will run tests that require a camera.")
        print("Make sure you have a webcam connected or press Ctrl+C to skip camera tests.")
        confirm = input("Continue? (y/n): ").lower().strip()
        
        if confirm == 'y':
            results = run_all_tests()
            print_test_summary(results)
        else:
            print("Test run cancelled.")
    
    elif choice == '3':
        modules = [
            'camera.webcam',
            'camera.rtsp',
            'detection.vehicle_detector',
            'detection.plate_detector',
            'ocr.easyocr_reader',
            'preprocessing.image_processing',
            'classification.color_classifier',
            'classification.make_model_classifier',
            'database.database',
            'alerts.alert_engine'
        ]
        
        print("\nAvailable modules:")
        for i, module in enumerate(modules, 1):
            print(f"{i}. {module}")
        
        try:
            module_choice = int(input("\nEnter module number: ")) - 1
            if 0 <= module_choice < len(modules):
                module_name = modules[module_choice]
                result = run_module_test(module_name, 'test')
                print_test_summary({module_name: result})
            else:
                print("Invalid module number.")
        except ValueError:
            print("Invalid input.")
    
    elif choice == '4':
        print_system_info()
    
    else:
        print("Invalid choice.")

def print_system_info():
    """Print system information"""
    import platform
    import cv2
    
    print("\nSystem Information")
    print("-" * 40)
    print(f"Platform: {platform.platform()}")
    print(f"Python: {platform.python_version()}")
    print(f"OpenCV: {cv2.__version__}")
    
    try:
        import torch
        print(f"PyTorch: {torch.__version__}")
        print(f"CUDA Available: {torch.cuda.is_available()}")
        if torch.cuda.is_available():
            print(f"CUDA Version: {torch.version.cuda}")
            print(f"GPU Count: {torch.cuda.device_count()}")
    except ImportError:
        print("PyTorch: Not installed")
    
    try:
        import ultralytics
        print(f"Ultralytics: {ultralytics.__version__}")
    except ImportError:
        print("Ultralytics: Not installed")
    
    # Camera check
    print(f"\nCamera Check:")
    try:
        cap = cv2.VideoCapture(0)
        if cap.isOpened():
            print("✅ Default camera (0) available")
            cap.release()
        else:
            print("❌ Default camera (0) not available")
    except:
        print("❌ Camera check failed")

if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\n\nTest run interrupted by user. Goodbye!")
    except Exception as e:
        print(f"\nUnexpected error: {e}")
        print(f"Traceback: {traceback.format_exc()}")