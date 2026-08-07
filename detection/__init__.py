"""
Detection Module for Sentrix
Vehicle and license plate detection
"""

from .vehicle_detector import VehicleDetector
from .plate_detector import PlateDetector

__all__ = ['VehicleDetector', 'PlateDetector']