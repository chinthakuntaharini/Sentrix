#!/usr/bin/env python3
"""
Sentrix hardware check.

Prints what decides how fast Sentrix runs on this computer (CPU, memory, GPU,
PyTorch build, power plan, battery, model files) and what to change.

    venv\\Scripts\\python.exe installer\\check_system.py

With --apply-profile (used by the installer) a computer without a usable GPU
and with few cores or little memory gets a lighter starting configuration in
~/.Sentrix/settings.json. An existing settings file is never changed.
"""

import argparse
import json
import os
import platform
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# Starting values for low-spec computers; everything can be changed later in Settings.
LIGHT_PROFILE = {
    "multicam_default_interval_ms": 500,   # AI pass at most twice a second per new camera (default 250)
    "multicam_max_frame_width": 1280,      # 720p analysis; 1080p sources are downscaled
    "fps_limit": 15,
}


def _run(cmd):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=15).stdout.strip()
    except Exception:
        return ""


def cpu_name() -> str:
    if sys.platform == "win32":
        out = _run(["powershell", "-NoProfile", "-Command",
                    "(Get-CimInstance Win32_Processor | Select-Object -First 1).Name"])
        if out:
            return out
    return platform.processor() or "unknown"


def power_plan() -> str:
    if sys.platform != "win32":
        return ""
    out = _run(["powercfg", "/getactivescheme"])
    return out.split("(", 1)[-1].rstrip(")") if "(" in out else out


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--apply-profile", action="store_true",
                        help="write a light settings profile on low-spec computers (first install only)")
    args = parser.parse_args()

    try:
        import psutil
    except ImportError:
        psutil = None

    logical = os.cpu_count() or 1
    physical = (psutil.cpu_count(logical=False) if psutil else None) or max(1, logical // 2)
    ram_gb = psutil.virtual_memory().total / 1024 ** 3 if psutil else 0.0
    battery = psutil.sensors_battery() if psutil and hasattr(psutil, "sensors_battery") else None

    try:
        import torch
        torch_version = torch.__version__
        cuda = torch.cuda.is_available()
        gpu = torch.cuda.get_device_name(0) if cuda else ""
    except Exception as e:
        torch_version, cuda, gpu = f"not importable ({e})", False, ""

    nvidia_present = bool(_run(["nvidia-smi", "-L"]))
    plan = power_plan()

    print("")
    print("    Sentrix hardware check")
    print("    ----------------------")
    print(f"    CPU          : {cpu_name()}  ({physical} cores / {logical} threads)")
    print(f"    Memory       : {ram_gb:.1f} GB")
    print(f"    PyTorch      : {torch_version}")
    print(f"    AI device    : {'GPU - ' + gpu if cuda else 'CPU'}")
    if plan:
        print(f"    Power plan   : {plan}")
    if battery is not None:
        print(f"    Power source : {'charger' if battery.power_plugged else 'BATTERY'} ({battery.percent:.0f}%)")

    advice = []
    if nvidia_present and not cuda:
        advice.append("An NVIDIA GPU is present but PyTorch runs on the CPU. Run Install_Sentrix.bat "
                      "again (it installs the GPU build) or update the NVIDIA driver.")
    if not cuda and physical <= 4:
        advice.append(f"Only {physical} CPU cores and no GPU: use 1-2 cameras and an AI interval of 400-500 ms.")
    if ram_gb and ram_gb < 8.5:
        advice.append(f"{ram_gb:.0f} GB memory is the bare minimum; close browsers and other apps while Sentrix runs.")
    if battery is not None and not battery.power_plugged:
        advice.append("Running on battery: Windows slows the CPU down. Plug in the charger.")
    if plan and "saver" in plan.lower():
        advice.append(f"Power plan is '{plan}'. Choose 'Best performance' in Settings > System > Power "
                      "(and the laptop vendor's performance/turbo mode if it has one).")
    for rel in ("models/koushim_plate.pt", "models/yolov8n.pt"):
        if not (ROOT / rel).exists():
            advice.append(f"{rel} is missing: copy it from the original Sentrix package.")

    print("")
    if advice:
        print("    To make Sentrix faster on this computer:")
        for item in advice:
            print(f"     - {item}")
    else:
        print("    No problems found.")

    low_spec = not cuda and (physical <= 4 or (ram_gb and ram_gb < 12))
    if args.apply_profile and low_spec:
        settings_path = Path.home() / ".Sentrix" / "settings.json"
        if settings_path.exists():
            print("\n    Low-spec computer: existing settings left unchanged.")
        else:
            settings_path.parent.mkdir(parents=True, exist_ok=True)
            settings_path.write_text(json.dumps(LIGHT_PROFILE, indent=2), encoding="utf-8")
            print(f"\n    Low-spec computer: wrote a lighter starting profile to {settings_path}")
    print("")
    return 0


if __name__ == "__main__":
    sys.exit(main())
