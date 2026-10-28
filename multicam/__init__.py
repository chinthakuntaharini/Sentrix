"""
Sentrix multi-camera core.

Qt-free building blocks for multi-camera monitoring: camera registry, capture
streams, within-camera tracking, plate aggregation, cross-camera identity
resolution, entry/exit events and the persistent vehicle history store.

Nothing heavy (torch, ultralytics, PyQt6) is imported at package import time so
these modules can be unit-tested on their own.
"""
