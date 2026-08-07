"""
OCR Module for Sentrix
Optical character recognition for license plates
"""

from .easyocr_reader import OCRReader, TesseractBackup

__all__ = ['OCRReader', 'TesseractBackup']