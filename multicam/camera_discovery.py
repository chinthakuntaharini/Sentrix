"""
Camera Discovery and Hardware Probing for Sentrix.

Discovers connected physical and virtual video capture devices (e.g. USB webcams,
integrated laptop cameras, Iriun Webcam, OBS Virtual Camera) and facilitates
seamless multi-camera assignment to monitoring screens.
"""

import logging
import os
import subprocess
import sys
import time
from typing import Any, Dict, List, Optional

try:
    import cv2
except ImportError:
    cv2 = None

logger = logging.getLogger(__name__)


def get_system_camera_names() -> List[str]:
    """Retrieve friendly hardware and virtual camera names from the operating system."""
    names: List[str] = []
    if sys.platform == "win32":
        try:
            # Query Windows PnP entity names under Camera and Image device classes
            ps_cmd = (
                "Get-PnpDevice -Class Camera, Image -Status OK | "
                "Select-Object -ExpandProperty FriendlyName"
            )
            proc = subprocess.run(
                ["powershell", "-NoProfile", "-Command", ps_cmd],
                capture_output=True,
                text=True,
                timeout=4
            )
            if proc.returncode == 0:
                for line in proc.stdout.splitlines():
                    clean = line.strip()
                    if clean and clean not in names:
                        names.append(clean)
        except Exception as e:
            logger.debug(f"Windows PnP camera query failed: {e}")

    elif sys.platform.startswith("linux"):
        try:
            v4l_dir = "/sys/class/video4linux"
            if os.path.isdir(v4l_dir):
                devices = sorted(os.listdir(v4l_dir))
                for dev in devices:
                    name_file = os.path.join(v4l_dir, dev, "name")
                    if os.path.isfile(name_file):
                        with open(name_file, "r", encoding="utf-8", errors="ignore") as f:
                            dev_name = f.read().strip()
                            if dev_name and dev_name not in names:
                                names.append(dev_name)
        except Exception as e:
            logger.debug(f"Linux v4l camera query failed: {e}")

    return names


def detect_connected_cameras(max_probe: int = 6) -> List[Dict[str, Any]]:
    """
    Probe the host system for connected video capture devices.

    Tests indices 0 through max_probe - 1 using DirectShow on Windows (preventing
    MSMF lockups with virtual devices like Iriun) and default backend elsewhere.

    Returns:
        List of dicts containing device metadata:
        - index: integer device index
        - source: string source representation ("0", "1", ...)
        - name: friendly or suggested camera name (e.g. "Iriun Webcam")
        - width: detected frame width
        - height: detected frame height
        - active: True if a live frame was successfully read
        - backend: capture backend name (e.g. "DSHOW")
    """
    system_names = get_system_camera_names()
    detected: List[Dict[str, Any]] = []

    if cv2 is None:
        return detected

    # Map friendly names to probe indices
    iriun_found_in_names = any("iriun" in n.lower() for n in system_names)

    for idx in range(max_probe):
        cap = None
        try:
            if sys.platform == "win32":
                cap = cv2.VideoCapture(idx, cv2.CAP_DSHOW)
            else:
                cap = cv2.VideoCapture(idx)

            if not cap.isOpened():
                if cap is not None:
                    cap.release()
                continue

            # Read a test frame to ensure device is actively streaming
            ret, frame = cap.read()
            w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)) or (frame.shape[1] if (ret and frame is not None) else 0)
            h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT)) or (frame.shape[0] if (ret and frame is not None) else 0)
            backend = cap.getBackendName() if hasattr(cap, "getBackendName") else "OpenCV"
            cap.release()
            cap = None

            # Determine best human-readable name
            if idx < len(system_names):
                cam_name = system_names[idx]
            elif iriun_found_in_names and idx == 0:
                cam_name = "Iriun Webcam"
            else:
                cam_name = f"Webcam {idx}"

            # Clarify name if standard generic "Webcam"
            if cam_name.lower() in ("camera", "video capture device"):
                cam_name = f"Camera {idx}"

            detected.append({
                "index": idx,
                "source": str(idx),
                "name": cam_name,
                "width": w,
                "height": h,
                "active": bool(ret),
                "backend": backend
            })

        except Exception as e:
            logger.debug(f"Error probing camera index {idx}: {e}")
            if cap is not None:
                try:
                    cap.release()
                except Exception:
                    pass

    return detected


def match_with_registry(detected_devices: List[Dict[str, Any]], registry) -> List[Dict[str, Any]]:
    """
    Cross-reference detected physical/virtual cameras with Sentrix's existing CameraRegistry.
    Enriches detected devices with registry camera_id, current screen tile, and enabled status.
    """
    configured = {str(c.source).strip(): c for c in registry.list()}
    result = []

    for dev in detected_devices:
        src = dev["source"]
        existing = configured.get(src)
        merged = dict(dev)
        if existing:
            merged["camera_id"] = existing.camera_id
            merged["configured_name"] = existing.name
            merged["tile_index"] = existing.tile_index
            merged["enabled"] = existing.enabled
            merged["role"] = existing.role
            merged["already_registered"] = True
        else:
            merged["camera_id"] = None
            merged["configured_name"] = dev["name"]
            merged["tile_index"] = None
            merged["enabled"] = True
            merged["role"] = "observation"
            merged["already_registered"] = False
        result.append(merged)

    return result
