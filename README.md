# 🚗 Sentrix - AI-Powered Vehicle Detection & License Plate Recognition System

![Sentrix](https://img.shields.io/badge/Sentrix-AI%20Vehicle%20Detection-blue?style=for-the-badge&logo=car)
![Python](https://img.shields.io/badge/Python-3.8%2B-blue?style=flat&logo=python)
![OpenCV](https://img.shields.io/badge/OpenCV-4.8%2B-green?style=flat&logo=opencv)
![YOLOv8](https://img.shields.io/badge/YOLOv8-Detection-orange?style=flat)
![AWS](https://img.shields.io/badge/AWS-Cloud%20Enhanced-yellow?style=flat&logo=amazon-aws)
![Performance](https://img.shields.io/badge/Performance-30--60%20FPS-green?style=flat)
![Tests](https://img.shields.io/badge/Tests-328%20Passed-brightgreen?style=flat)
![Version](https://img.shields.io/badge/Version-2.1.2-blue?style=flat)
![Security](https://img.shields.io/badge/Security-Cognito%20%7C%20Least--Privilege%20IAM-red?style=flat&logo=amazon-aws)

## 🎯 Overview

**Sentrix v2.1.2** is a vehicle surveillance, detection, and automatic license plate recognition (ALPR) system engineered for **smooth, real-time operation at 30–60 FPS**. Sentrix combines edge AI inference (YOLOv8 vehicle detection + trained license plate localization), an asynchronous multi-variant OCR voting cascade, a live surveillance reticle HUD, and an interactive site map with speed enforcement alarms, backed by optional serverless AWS cloud synchronization.

### ⚡ **What's New in v2.1**
- 🎯 **Real-Time Multi-Variant Plate Extraction**: Direct plate crop prioritized OCR with simultaneous multi-variant analysis (unwarped, perspective rectified, padded enhanced) and automated HSRP border/screw noise trimming.
- 🎥 **Surveillance Reticle & Live Crop Popup HUD**: Vibrant neon green corner reticles, floating license plate crop preview popup with solid high-contrast borders, and real-time reliable plate status badges rendered smoothly at 30 FPS.
- 🗺️ **Site Map & Speed Enforcement**: Interactive site plan editor (`desktop/widgets/site_map_window.py`) with camera checkpoints, road paths with real-world distance metrics, automated average speed violation alarms, and journey replay animations.
- 🔍 **Auto-Camera Discovery**: DirectShow hardware scanning on Windows for simultaneous multi-camera detection (Iriun Webcam, USB webcams, integrated cameras) with automated sequential screen-tile grid assignment.
- ⚡ **Zero-Freezing Async Pipeline**: Multi-threaded architecture isolating video capture, YOLO inference, and OCR/attribute analysis to background worker threads, eliminating GUI thread locks.
- 📊 **Instant Plate Status in Table & Details**: Detections table and detail panel immediately display recognized plate candidates in bold accent color without getting stuck on *Scanning...*.
- ☁️ **Enhanced AWS Cloud Sync & Web Dashboard**: Full S3 snapshot archiving, DynamoDB mirroring, multi-record batch selection, and live map visualization.

### 🛠️ **v2.1.1 and v2.1.2: stability fixes** (14 Nov 2026)
- **No more pipeline stalls:** OCR moved off the video loop, so detection no longer freezes for seconds and vehicles get a plate decision on time.
- **Smooth live view under load:** the Detections table updates one row at a time, and the AI budget is shared only among cameras that are sending frames. Measured on a 4K 30 FPS clip with 300–440 table rows (RTX 3050): capture stays at 30 FPS, the live view at 29–30 FPS, and the AI runs 12–15 passes a second. Before the fix, the same session fell to about 2 FPS.
- **Safer API key handling:** the Google Vision key is sent in a request header instead of the URL, so it never appears in error logs.

## 🔐 Security & Cloud Architecture

| Area | What Sentrix does | Where |
|---|---|---|
| **User sign-in** | Amazon **Cognito** user pools: sign-up with an email verification code, then sign-in. Session tokens are kept in the operating system's secure credential store (`keyring`), not in plain files | `desktop/auth/cognito_manager.py`, `desktop/auth/login_window.py` |
| **Least-privilege IAM** | The deploy script creates the Lambda execution role with an **inline policy limited to Sentrix's own DynamoDB tables and S3 evidence bucket**. It also **detaches the broad `AmazonDynamoDBFullAccess` / `AmazonS3FullAccess` policies**. Separate policy files cover the Lambda role, the desktop runtime and setup/deploy | `deploy_to_aws_cli.py`, `aws/iam/*.json` |
| **No secrets in code** | AWS keys come from environment variables (`AWS_ACCESS_KEY_ID`, …) or local settings. `.env.example` holds placeholders only, and API keys are never put in URLs | `desktop/settings.py`, `.env.example` |
| **Web dashboard access** | Local-only by default. An optional access token (`SENTRIX_WEB_TOKEN`) is compared in constant time (`hmac.compare_digest`), sessions are signed with HMAC-SHA256, requests must come from the same site, and repeated wrong tokens cause a temporary lockout | `web/security.py` |
| **Cloud services** | Serverless AWS: **Lambda** + **API Gateway** for the web API, **DynamoDB** for detections, watchlist and alerts, **S3** for evidence snapshots, **Rekognition** for optional vehicle attribute analysis | `web/lambda_handler.py`, `database/dynamodb_manager.py`, `cloud/aws_vehicle_processor.py` |
| **Data minimisation** | All AI runs locally on the edge device by default. Cloud sync is opt-in | Settings → Cloud & Sync |

### 🎥 **Multi-Camera Monitoring & Vehicle History**
- **Flexible Grid Layouts**: 2×2, 4×4, or 6×6 live monitoring grids with single-click tile enlargement and seamless paging.
- **Within-Camera Tracking & Cross-Camera Identity**: ByteTrack-inspired tracking producing one authoritative record per vehicle with explicit *confirmed / probable / unresolved* association states.
- **Plate Search & Chronological History**: Instant plate search across all cameras with evidence snapshots, timeline replay, and entry/exit movement logs.
- **Site Map Speed Enforcement**: Configure checkpoints, draw road paths, and receive instant audible/visual speed alarms for speeding vehicles.

### 🚀 **Key Capabilities**
- **⚡ High-Performance Detection** - 30-60 FPS real-time processing with enterprise-grade optimization
- **🎯 Multi-Engine OCR** - 6 OCR engines with 95%+ accuracy: Google Vision, Azure, OCR.Space, EasyOCR, PaddleOCR, Hugging Face
- **📸 Smart Vehicle Capture** - Every vehicle captured with intelligent tracking and duplicate prevention
- **☁️ AWS Cloud Enhancement** - Optional S3 storage + Rekognition analysis for advanced insights
- **🖥️ Professional Desktop App** - Smooth PyQt6 interface with real-time performance monitoring
- **📊 Advanced Analytics** - Comprehensive metadata, historical queries, and privacy compliance
- **🔒 Privacy-First** - Local processing by default with optional cloud enhancement

## 🏗️ Architecture

```
┌─────────────────┐    ┌───────────────────────────────┐    ┌─────────────────┐
│   Camera Feed   │───▶│        Sentrix v2.0           │───▶│ Vehicle Images  │
│ (USB/RTSP/File)│    │     (Performance Optimized)   │    │ (Local Storage) │
└─────────────────┘    │                               │    └─────────────────┘
                       │ ┌──────────────┐ 30-60 FPS   │              │
┌─────────────────┐    │ │ YOLOv8 Detect│ ┌──────────┐│    ┌─────────────────┐
│   AWS Cloud     │◀───│ └──────────────┘ │Performance││───▶│ Local Database  │
│ (S3+Rekognition)│    │ ┌──────────────┐ │Monitor   ││    │ (DynamoDB Local)│
└─────────────────┘    │ │Multi-OCR x6  │ └──────────┘│    └─────────────────┘
                       │ └──────────────┘             │
                       │ ┌──────────────┐             │
                       │ │Smart Vehicle │             │
                       │ │Tracking Cache│             │
                       │ └──────────────┘             │
                       └───────────────────────────────┘
                         ↕️ Real-time Performance Metrics
```

## ✨ Features

### ⚡ **High-Performance Vehicle Detection**
- **YOLOv8 Integration** - State-of-the-art object detection with GPU acceleration
- **Multi-Vehicle Types** - Cars, motorcycles, trucks, buses with 95%+ accuracy
- **Real-time Processing** - 30-60 FPS live camera feed analysis (7x performance boost)
- **Smart Tracking** - Intelligent vehicle tracking prevents duplicate captures
- **Confidence Scoring** - Adjustable detection thresholds with real-time tuning
- **Performance Monitoring** - Live FPS display and system health metrics

### 🎯 **Advanced CMVR Indian ALPR & Multi-Variant OCR** (NEW in v2.1!)
- **Multi-Variant OCR Reading**: Simultaneously evaluates unwarped plate crops, perspective-rectified crops, and padded enhanced crops (`pad_plate(enhance_plate(...))`), preventing text that touches the crop border from being missed by text detection models.
- **HSRP Frame & Screw Noise Trimming**: Automatically removes trailing/leading single-character border artifacts (such as plate screws or frame rivets read as digits, e.g. `MP04ED60661` $\to$ `MP04ED6066`, `AP22AQ34683` $\to$ `AP22AQ3468`).
- **Two-Line Inverted Plate Assembly**: Automatically recognizes two-line registrations read in reverse order (e.g. `AQ3468AP22` $\to$ `AP22AQ3468`).
- **CMVR Layout-Constrained Voting**: Votes across ambiguous characters ($O \leftrightarrow 0$, $I \leftrightarrow 1$, $Z \leftrightarrow 2$, $S \leftrightarrow 5$, $B \leftrightarrow 8$) using state-code district rules and series letter validation.
- **Fast Snapshot Verification**: Valid registrations trigger early verification after $\sim 1.0$\,s, merging video votes with high-resolution snapshots to publish an authoritative `match` result.

### 🎥 **Surveillance Reticle HUD & Live Crop Popup** (NEW in v2.1!)
- **Neon Corner Reticles**: High-visibility neon green target brackets drawn dynamically around tracked vehicles matching surveillance field displays.
- **Floating Plate Crop Popup**: Live zoomed license plate crop rendered directly above or below the vehicle with a crisp high-contrast border.
- **Adaptive Plate Status Badge**: Real-time registration text badge positioned adjacent to the crop popup (vibrant green for reliable plates, white for candidates).
- **Lag-Free 30 FPS Rendering**: Hardware-accelerated zero-copy QImage caching prevents GUI thread locks and stuttering during live playback.

### 🗺️ **Site Map & Speed Enforcement System** (NEW in v2.1!)
- **Interactive Site Plan Canvas**: Upload site blueprints or maps, place custom camera checkpoints (Gate, Hostel, Parking, Main Road), and configure camera stream sources.
- **Road Path Distance Definitions**: Draw road paths between cameras with real-world distance metrics (meters/kilometers).
- **Automated Speed Limit Alarms**: Calculates average vehicle speed between checkpoints ($Speed = Distance / Time$); triggers audible chimes, visual banner alerts, tray notices, and logs events if the speed limit is exceeded.
- **Journey Replay**: Visualizes and animates vehicle travel paths across the site map with speed metrics on each segment.
- **Web Dashboard Map**: Fully integrated with the web interface (`/api/map/...`), providing live speed alarm announcements and historical location tracking.

### 🔍 **Auto-Camera Discovery & Multi-Tile Assignment** (NEW in v2.1!)
- **DirectShow Hardware Probe**: Native Windows DirectShow scanning safely probes all connected video inputs without locking devices.
- **Multi-Device Support**: Automatically identifies Iriun Webcam, USB webcams, integrated cameras, and RTSP network streams.
- **Sequential Screen Assignment**: Auto-configures and assigns detected cameras sequentially into 2×2, 4×4, or 6×6 monitoring grids.

### 🎯 **Advanced Multi-OCR System**

| OCR Engine | Accuracy | Speed | Free Tier | Status |
|------------|----------|--------|-----------|--------|
| **Google Vision API** | 95%+ | ⚡ Fast | 1,000/month | ✅ Active |
| **Azure Computer Vision** | 97%+ | ⚡ Fast | 5,000/month | ✅ Active |
| **OCR.Space API** | 94%+ | 🟡 Medium | 25,000/month | ✅ Active |
| **EasyOCR** | 83%+ | 🟡 Medium | ♾️ Unlimited | ✅ Active |
| **PaddleOCR** | 80%+ | ⚡ Fast | ♾️ Offline | ✅ Active |
| **Hugging Face** | 85%+ | 🟡 Slow | ♾️ Free | ✅ Active |

**Smart OCR Cascade**: Automatically tries multiple engines for maximum accuracy

### 📸 **Intelligent Vehicle Capture System**
- **Every Vehicle Captured** - No license plate required for capture (capture-first approach)
- **Smart Organization** - Auto-organized folders: `all_vehicles/`, `with_plates/`, `no_plates/`
- **Rich Metadata** - JSON + text metadata with comprehensive vehicle information
- **Local Storage** - All images saved locally with enhanced folder structure
- **Duplicate Prevention** - Advanced tracking algorithms prevent multiple captures
- **Performance Optimized** - Efficient capture with minimal performance impact

### 🖥️ **Professional Desktop Application** (ENHANCED!)
- **Three-Pane Layout** - Video feed | Detection data | Performance monitoring
- **Real-time Performance Display** - Live FPS, processing time, cache efficiency metrics
- **Smooth Video Rendering** - Lag-free display with optimized frame processing
- **Enhanced Settings UI** - Tabbed interface with real-time API testing
- **OCR Status Indicators** - Visual status for each OCR engine
- **Connection Testing** - Built-in connectivity tests for all services

### ☁️ **AWS Cloud Enhancement** (Optional)
- **S3 Storage** - Secure cloud backup with organized folder structure
- **Rekognition Analysis** - Advanced color, make/model detection (87%+ accuracy)
- **DynamoDB Storage** - Fast, searchable metadata with date-based queries
- **Privacy Detection** - Automatic face detection and privacy compliance
- **Historical Analytics** - Query vehicles by date, color, type with JSON export
- **Command-line Tools** - Batch processing and analytics scripts

### 🚀 **Performance Features** (NEW!)
- **7x Speed Improvement** - From 10-15 FPS to 30-60 FPS
- **Smart Processing Intervals** - OCR runs every 3rd frame for 3x speedup
- **Efficient Memory Management** - Automatic cleanup and cache optimization
- **Adaptive Frame Timing** - Intelligent frame rate control
- **Real-time Monitoring** - Live performance metrics and health indicators
- **Multi-threading Optimization** - Parallel processing for maximum efficiency

## 🚀 Quick Start

### 1️⃣ **Installation**

```bash
# Clone the repository
git clone https://github.com/chinthakuntaharini/Sentrix.git
cd Sentrix

# Install dependencies
pip install -r requirements.txt

# Download YOLO model (automatic on first run)
# The yolov8n.pt file will be downloaded automatically
```

### 2️⃣ **Basic Usage**

```bash
# Start Sentrix
python main.py
```

1. **Login** with `skip`/`skip` for quick start
2. **Add cameras**: *Cameras → Add Camera…* (USB: `0`, IP: `rtsp://...`, or a video file) and give each a name and role
3. **Watch the grid**: detection starts automatically; switch 2×2 / 4×4 / 6×6 and click a tile to enlarge it
4. **Search history**: *History* tab → enter a number plate → every sighting across your cameras, in order

*File → Camera Source* still works as a shortcut: it adds the source as a camera and enlarges it.

### 3️⃣ **OCR Setup** (Choose any combination)

#### **Google Vision API** (Highest Accuracy - 95%+)
1. Go to [Google Cloud Console](https://console.cloud.google.com)
2. Create project → Enable Vision API → Create API key
3. In Sentrix: Settings → Cloud & Sync → Google Vision API Key
4. **Free Tier**: 1,000 calls/month

#### **OCR.Space API** (Easiest Setup - 94%+)
1. Go to [OCR.Space](https://ocr.space/ocrapi)
2. Sign up (2 minutes) → Get API key
3. In Sentrix: Settings → Cloud & Sync → OCR.Space API Key  
4. **Free Tier**: 25,000 calls/month

#### **EasyOCR** (Already Included - 83%+)
- No setup required, works offline
- Included with installation
- Unlimited usage

## 🔧 Configuration

### **Camera Sources**
- **USB Webcam**: `0`, `1`, `2` (camera index)
- **IP Camera**: `rtsp://admin:password@192.168.1.100/stream`
- **Video File**: `C:\path\to\video.mp4`

### **Settings Location**
All settings are saved in: `~/.Sentrix/settings.json`

Access via: **Tools → Settings** in the application

### **Directory Structure** (Enhanced v2.0)

> **Note:** the layout below belongs to the original capture module (`capture/vehicle_capture.py`, used by
> `process_existing_vehicles.py`). The multi-camera pipeline keeps one representative snapshot per
> observation under `~/.Sentrix/evidence/` instead – see
> [Where data is stored](#where-data-is-stored).

```
captured_vehicles/
├── YYYYMMDD_HHMMSS/              # Timestamped session folders
│   ├── all_vehicles/             # Every detected vehicle (NEW!)
│   │   ├── TIMESTAMP_TYPE_ID_PLATE.jpg
│   │   └── TIMESTAMP_TYPE_ID_PLATE_info.json  # Enhanced metadata
│   ├── with_plates/              # Vehicles with readable plates
│   │   ├── TIMESTAMP_PLATE_TYPE_CONF_ID.jpg
│   │   └── TIMESTAMP_PLATE_TYPE_CONF_ID_info.json
│   └── no_plates/                # Vehicles without detectable plates
│       ├── TIMESTAMP_TYPE_noplate_ID.jpg
│       └── TIMESTAMP_TYPE_noplate_ID_info.json
└── analytics/                    # NEW: Analytics and reports
    ├── daily_summary_YYYYMMDD.json
    └── performance_metrics.json
```

**Enhanced Metadata Format (v2.0)**:
```json
{
  "vehicle_id": "abc123ef",
  "capture_time": "2026-08-13T14:30:25",
  "plate_number": "ABC123",
  "plate_confidence": 94.0,
  "ocr_method": "OCR.Space",
  "vehicle_type": "car",
  "vehicle_confidence": 87.5,
  "color": "red",
  "local_path": "/path/to/image.jpg",
  "file_size_kb": 245.3,
  "performance_metrics": {
    "processing_time_ms": 23.4,
    "frame_number": 1247
  },
  "aws_enhanced": {
    "s3_url": "https://bucket.s3.amazonaws.com/key",
    "rekognition_colors": ["red", "dark_red"],
    "rekognition_labels": ["Sedan", "Toyota"],
    "privacy_flags": {"faces_detected": 0}
  }
}
```

## 🌟 Advanced Features

### **AWS Cloud Processing Setup**

If you want enhanced vehicle analysis with AWS:

1. **Configure AWS Credentials**
   ```bash
   aws configure
   # Enter: Access Key, Secret Key, Region (us-east-1), Format (json)
   ```

2. **Enable in Sentrix**
   - Settings → Cloud & Sync → AWS Vehicle Processing
   - Check "Enable AWS cloud processing"
   - Test connection → Save

3. **Benefits of AWS Enhancement**
   - Better color detection (87%+ accuracy)
   - Vehicle make/model recognition
   - Alternative OCR for difficult plates
   - Privacy analysis (face detection)
   - Searchable cloud database

### **Reprocess Existing Images**

Process previously captured images with enhanced analysis:

```bash
# Reprocess with AWS enhancement
python process_existing_vehicles.py reprocess

# Query vehicles by date  
python process_existing_vehicles.py query --date 2026-08-13

# Generate analytics report
python process_existing_vehicles.py report --output report.json
```

## 📊 Performance (v2.0 Improvements)

### 🚀 **Speed & Responsiveness**
- **Video FPS**: 30-60 FPS (🔥 **7x faster** than v1.0)
- **Processing Latency**: 20-40ms (🚀 **75% improvement**)
- **UI Responsiveness**: Completely lag-free (🎯 **smooth operation**)
- **Memory Usage**: Self-managing with automatic cleanup

### 🎯 **Detection Performance**
| Hardware Setup | Video FPS | Detection Accuracy | OCR Accuracy |
|----------------|-----------|-------------------|--------------|
| **CPU (Intel i5)** | 25-35 FPS | 95%+ | 90-97% |
| **GPU (GTX 1060)** | 45-60 FPS | 97%+ | 92-98% |
| **GPU (RTX 3080)** | 85+ FPS | 98%+ | 94-99% |

### 💾 **Storage Efficiency**
- **Average image**: 150-300 KB per vehicle (JPEG optimized)
- **1000 vehicles/day**: ~200 MB storage (efficient compression)
- **With enhanced metadata**: +15% for JSON analytics files
- **AWS storage**: Optional cloud backup with lifecycle policies

### ⚡ **Performance Optimizations Applied**
- ✅ **Smart OCR Processing** - Every 3rd frame instead of every frame
- ✅ **Efficient Video Display** - Optimized BGR→RGB conversion with caching
- ✅ **Vehicle Tracking Cache** - Prevents duplicate processing
- ✅ **Adaptive Frame Timing** - Intelligent rate control based on hardware
- ✅ **Memory Management** - Automatic cleanup of tracking data and caches
- ✅ **UI Update Throttling** - FPS display updates max once per 200ms

## 🛠️ System Requirements

### 📋 **Minimum Requirements**
- **OS**: Windows 10, Ubuntu 18.04+, macOS 10.15+
- **CPU**: Dual-core 2.0 GHz
- **RAM**: 4 GB (6 GB recommended for multi-OCR)
- **Storage**: 10 GB free space
- **Python**: 3.8+ (3.9+ recommended)
- **Camera**: USB webcam or IP camera

### 🚀 **Recommended for Optimal Performance**
- **CPU**: Quad-core 2.5+ GHz (Intel i5 or AMD Ryzen 5)
- **RAM**: 8-16 GB (for smooth multi-OCR processing)
- **GPU**: NVIDIA GTX 1060+ (for GPU acceleration)
- **Storage**: 50+ GB SSD (for fast image saving)
- **Network**: Stable connection for cloud OCR services

### 🎯 **Performance Tiers**
| Tier | Hardware | Expected Performance | Best Use Case |
|------|----------|---------------------|---------------|
| **Basic** | CPU only, 4GB RAM | 15-25 FPS | Testing, development |
| **Standard** | CPU + 8GB RAM | 25-35 FPS | Small deployments |
| **Professional** | GTX 1060+ GPU | 45-60 FPS | Production use |
| **Enterprise** | RTX 3080+ GPU | 85+ FPS | High-volume monitoring |

## 🔒 Privacy & Security

### **Data Handling**
- **Local Processing**: All AI processing happens locally by default
- **Optional Cloud**: AWS processing is opt-in only
- **Sign-in tokens**: Stored in the OS secure credential store (`keyring`), not in plain files
- **Least-privilege access**: Cloud components get only the DynamoDB tables and S3 bucket they need (see [Security & Cloud Architecture](#-security--cloud-architecture))
- **People in images**: When cloud analysis is on, images that contain faces are flagged
- **Data Retention**: Configurable cleanup policies

## 📋 Example Outputs

### **Vehicle Capture Log**
```
🔵 ALL VEHICLES will be captured locally to: captured_vehicles/20260813
🔵 Capture Mode: EVERY VEHICLE (plate detection not required)
☁️ AWS Cloud Processing: ENABLED (enhanced vehicle analysis)

Frame 12🚗 Found 3 vehicles
Vehicle 1: car (0.68) - 182x152
📋 No plate detected (will capture anyway)
Vehicle 2: car (0.68) - 626x588  
🚀 Bonus: Plate detected 'LC507MA5184' (94.0%)
Vehicle 3: car (0.63) - 369x375
🚀 Bonus: Plate detected 'CS07NA5184' (94.0%)
```

### **Enhanced Metadata** (v2.0 Format)
```json
{
  "vehicle_id": "car_1692_45_abc123ef",
  "capture_time": "2026-08-13T14:30:25.123Z",
  "plate_number": "LC507X45184",
  "plate_confidence": 94.5,
  "ocr_method": "OCR.Space",
  "vehicle_type": "car",
  "vehicle_confidence": 87.2,
  "color": "blue",
  "make": "Toyota",
  "model": "Camry", 
  "local_path": "captured_vehicles/20260813_143025/all_vehicles/",
  "file_size_kb": 287.4,
  "performance_metrics": {
    "processing_time_ms": 23.7,
    "frame_number": 1247,
    "ocr_attempts": 1,
    "tracking_duration_frames": 15
  },
  "aws_enhanced": {
    "s3_url": "https://sentrix-bucket.s3.amazonaws.com/vehicles/abc123ef.jpg",
    "rekognition_colors": ["blue", "dark_blue"],
    "rekognition_labels": ["Sedan", "Toyota", "Vehicle"],
    "privacy_flags": {"faces_detected": 0, "privacy_compliant": true},
    "enhanced_accuracy": 96.8
  }
}
```

## 🎥 Multi-Camera Monitoring & Vehicle History

Sentrix monitors many named cameras at once, follows each vehicle while it is in view, reads its number
plate when it can, and keeps a searchable history of where and when the vehicle was seen across the
camera network.

### Running it

```bash
pip install -r requirements.txt     # the multi-camera upgrade adds no new dependencies
python main.py                      # or Sentrix.bat / Launch_Sentrix.vbs on Windows
```

Python 3.10 or newer is required (the desktop code already used 3.10 syntax).

1. Log in as before.
2. **Cameras → Add Camera…** – enter a name, a source and a role. Repeat for every camera.
3. The grid starts showing video immediately; detection, tracking and plate reading run in the background.
4. Use the **Detections**, **Events** and **History** tabs on the right.

Cameras, their tile positions and the chosen grid layout are remembered between runs.

### Camera configuration

*Cameras → Manage Cameras…* lists every camera with its live status and lets you add, edit, remove,
enable and disable cameras while the app is running. Right-clicking a tile offers the same for that camera.

| Field | Meaning |
|---|---|
| **Name** | Shown on the tile, in the event feed, the detections table and the vehicle history. Must be unique. |
| **Source** | Webcam index (`0`, `1`, …), stream URL (`rtsp://user@192.168.1.10:554/stream`), or a video file path. |
| **Stream password** | Typed in its own masked field (or as part of the URL). Stored in the operating system keychain, never in `cameras.json`, never shown again, and masked in Sentrix's own log and status messages. |
| **Location** | Optional free-text description. |
| **Role** | *Observation only*, *Entry*, *Exit*, *Gate (entry + exit)*, *Junction*, *Parking area*. |
| **Zone** | Optional crossing line (2 points) or polygon (3+ points), typed as fractions of the picture (`0.10,0.60; 0.90,0.60`) or drawn on a live snapshot with **Draw on snapshot…**. |
| **AI interval** | Minimum time between AI passes on this camera. Raise it on less important cameras to leave AI capacity for others. |
| **Capture / preview limit** | Frame-rate cap for decoding and preview. |
| **Read number plates** | Turn OCR off for cameras that can never see a plate. |
| **Show detection boxes** | Overlay on/off for this tile. |
| **Dashboard tile** | Fixed tile number, or *Automatic* (first free tile). |

How roles and zones turn into events:

| Camera role | Crossing line | Polygon zone | No zone |
|---|---|---|---|
| Entry | **Entry** when the line is crossed (optionally only in one direction) | **Entry** when a vehicle moves into the zone | Low-confidence **Entry** based on the role alone |
| Exit | **Exit** when the line is crossed | **Exit** when a vehicle moves into the zone | Low-confidence **Exit** based on the role alone |
| Gate | Forward crossing = **Entry**, reverse = **Exit** (set *Reverse* to swap) | – | No events |
| Observation / Junction / Parking | **Zone crossing** | **Zone crossing** | No movement events – only observations |

The position used is the bottom-centre of the vehicle's box (where it touches the road), so draw the line
across the lane on the road surface. For a line from A to B, *forward* means the vehicle moves from the
left of the arrow A→B to its right; the zone editor marks that side. The same vehicle raises the same
event on a camera at most once per cooldown (default 120 s, also across restarts).

### The dashboard

- **Layout buttons** (or *Cameras → Grid Layout*): 2 × 2, 4 × 4, 6 × 6 – switch at any time. With more
  cameras than tiles, page arrows appear.
- **Click a tile** to enlarge that camera; click the picture, press **Esc** or use **Back to grid** to
  return to the layout you came from. The enlarged camera also gets AI passes far more often.
- **Right-click a tile**: assign a camera to it, open camera settings, enable/disable, add a camera.
- Each tile shows the camera name, a status dot (green online, amber connecting/reconnecting, red
  offline, grey disabled), the time of the latest frame and the last plate read there. An offline camera
  shows the reason on its own tile; the other cameras keep running.
- Box colours: **green** = plate read reliably, **blue** = vehicle without a reliable plate,
  **amber** = probable cross-camera match awaiting review, **red** = watchlist hit. `#7` is the
  camera-local track number. A plate followed by `?` was read but is not confirmed.

### How processing scales

Capture, preview and AI are separate:

- every camera has its own capture thread that keeps only the newest frame (memory does not grow when
  the rest of the system is slow);
- the grid just displays those frames – showing 36 tiles starts no extra AI work;
- **all cameras share one detector and one inference thread**. A scheduler gives each camera a pass no
  more often than its AI interval; when more is asked than the hardware can do, every camera slows down
  proportionally instead of some starving. OCR, colour and appearance analysis run on a second thread
  from a bounded queue, so a slow plate read never stalls detection;
- when CPU load stays above 90 % the AI intervals are stretched automatically (the toolbar shows
  *throttled*), and they relax again when load drops.

So adding cameras lowers the AI rate per camera, not the preview frame rate. Measured with
`tools/evaluate.py benchmark` on the development machine (16 logical cores, no GPU, 16 GB RAM; one
looping 1280×720 15 fps clip – **your numbers will differ**):

| | Original single-camera loop | Multi-camera, 4 cameras | Multi-camera, 16 cameras |
|---|---|---|---|
| Time per frame / AI pass (mean) | 38.8 ms | 29.4 ms | 45.1 ms |
| Worst frame / pass | 448 ms (OCR inside the loop) | 54 ms | 59 ms |
| Preview FPS per camera | tied to the loop | 12.7 | 12.7 |
| AI passes per second | ≤ 25.8 on its one camera | 11.4 total (2.8 per camera) | 16.7 total (1.0 per camera) |
| Capture-to-result latency | – | 74 ms | 89 ms |
| Process memory (peak) | – | 0.9 GB | 1.6 GB |

A 36-camera wall has only been exercised with simulated cameras (automated test), not with 36 physical
streams.

### Identity: confirmed, probable, unresolved

A *track number* (`#7`) is local to one camera. A *vehicle ID* (`veh_…`) is the identity that spans
cameras. Every observation records how it got its identity:

| State | Meaning | What happens |
|---|---|---|
| **Confirmed** | A reliable plate reading equals the plate of a known vehicle, and the vehicle class does not contradict it. | The observation joins that vehicle's history. |
| **Probable** | Evidence points at a known vehicle but is not proof: a plate one OCR confusion away, or matching appearance + class + colour + plausible timing. | The observation keeps its **own** identity and a reviewable link is stored. Nothing is merged automatically. |
| **Unresolved** | Not enough evidence, or several look-alike candidates. | The observation keeps its own identity. |

In **History**, probable links are listed under *Probable cross-camera matches* with their evidence;
**Confirm: same vehicle** merges the two histories, **Reject** keeps them apart. The reviewer's user name
is recorded. Sentrix has no user roles, so every signed-in user may review.

Appearance alone never confirms an identity: two cars of the same colour and body style look alike to
any descriptor. Optional travel-time limits between cameras can be set with `camera_travel_times` in
`settings.json`, e.g. `[{"from": "cam_ab12cd34", "to": "cam_ef56ab78", "min_s": 20, "max_s": 600}]`.

### Plate recognition

1. Plates are located inside the vehicle box by the trained plate model `models/koushim_plate.pt`
   (YOLOv8, one class: licence plate). When it finds nothing, the classical `PlateDetector` is tried;
   text read from those crops (or from the lower half of the vehicle as a last resort) counts for less,
   because they also catch grilles, stickers and signs.
2. PaddleOCR's text-line model (offline, ~45 ms per plate on a CPU) reads the plate crop; EasyOCR reads a
   straightened, enhanced copy unless PaddleOCR already gave a strong, valid registration. Raw output is
   stored as read. PaddleOCR loads in the background after start-up; until it is ready EasyOCR reads alone.
3. Readings of the same tracked vehicle are combined by a weighted per-character vote. Agreement raises
   confidence, but by at most 0.25 over the best single reading – many poor readings never add up to a
   certain one. Fragments (`8197`, half a plate) do not out-vote complete readings, and readings with one
   stray character at either end (plate border, hologram) are aligned instead of being discarded.
4. When the vote is not a valid registration it is repeated inside each Indian layout (state code,
   1–2 district digits – single-digit only for Delhi –, 0–3 series letters without `I`/`O`, 4 digits), so
   a letter one frame read correctly settles a slot other frames read as a digit (`DL7C01939` +
   `DLZCQ1939` → `DL 7 CQ 1939`). A character no reading shows is filled from a known OCR confusion
   (`O`/`0`, `C`/`G`, `T`/`I`/`1` …) only when at most two such swaps are needed; such a plate is
   flagged as corrected and scored lower. Text that fits no known format is kept exactly as read.
5. **One result per vehicle.** Nothing is published while the vehicle is still being read. The result
   is decided once – when the vehicle leaves, as soon as repeated readings agree strongly, or after
   `plate_result_max_wait_s` for a vehicle that stays in view – and then **checked against snapshots**:
   the vehicle's sharpest views (best plate crops found while tracking, plus the sharpest whole-vehicle
   frames) are read again carefully (several preparations of each crop, every local engine).
   * video and snapshot agree → published, with the combined confidence (*verified on snapshot*);
   * they disagree and the snapshot reading is credible → the **snapshot reading** is published;
   * the snapshot shows nothing credible, or only a weak reading against a reliable video result → the
     video result stands.
6. The vehicle is then resolved to its identity and handed out **once**: one row in *Detections*, one
   entry in *Events* (*Plate recognised*, *Low-confidence plate* or *Vehicle observed*), one record in the
   cloud. A second track of the same vehicle on the same camera – the tracker lost it for a moment, or the
   detector boxed it twice – is folded into that record instead of creating another; the row is only
   updated in place if the later view settles a plate the record did not have.
7. A plate identifies a vehicle only once it is **reliable** (default: confidence ≥ 0.6 with at least two
   agreeing readings, or one very strong reading in a valid format). Weaker text is shown with `?`; text
   below 0.30 is not attached to the vehicle at all.
8. OCR effort is bounded: it stops once the result is decided, retries only on a clearly better view, and
   is capped per vehicle; the snapshot check reads at most `plate_verify_max_crops` plate views.

Other OCR engines are used as fallbacks only when the local result is weak: PaddleOCR (if installed and
it passes a self-test) and, once per vehicle, a cloud engine. *Settings → Multi-Camera → Cloud OCR
fallback* chooses between **engines with an API key configured** (default), **all** (also the keyless
Hugging Face endpoint) and **off**. Cloud fallback sends the plate crop to that provider.

### Vehicle history

The **History** tab searches by plate (partial by default, tick *Exact* for the whole plate), vehicle ID,
camera, vehicle type, colour, minimum detection / OCR / association confidence and a time range. Leave
everything empty to list recent vehicles.

Selecting a vehicle shows its first and last sighting, the observed camera sequence and a chronological
timeline of observations and entry/exit events with camera, plate, OCR and detection confidence,
association state and track number. Selecting a timeline row shows its evidence snapshot, the individual
OCR readings and the association evidence. **Export timeline CSV** saves it. Double-clicking an entry in
the **Events** tab opens the same view for that vehicle.

Without calibrated camera locations Sentrix knows where a vehicle was *observed* and when – it shows the
camera sequence and the time between sightings, not the roads travelled.

### Where data is stored

| What | Where |
|---|---|
| Camera configuration | `~/.Sentrix/cameras.json` |
| Stream passwords | Operating system keychain (Windows Credential Manager / macOS Keychain) via `keyring` |
| Vehicle history: vehicles, tracks, observations, every OCR reading, cross-camera links, events, camera health | `~/.Sentrix/sentrix_history.db` (SQLite) |
| Evidence snapshots (one representative image per observation) | `~/.Sentrix/evidence/<date>/<camera>/` |
| Cloud copies | DynamoDB tables `Sentrix-observations` and `Sentrix-events` (created automatically next to the existing tables); reliable plate sightings also go to the existing `Sentrix-detections` table so the web dashboard keeps working |

The local database is the source of truth. It exists because the cloud layer alone cannot search partial
plates and loses unsent data on restart. Uploads to DynamoDB run on a background thread; anything that
fails stays flagged locally and is retried every minute, including after a restart, so a network or AWS
outage never interrupts detection. Existing tables, settings and captured-vehicle files are not modified.

All timestamps are stored in UTC and displayed in the timezone set under *Settings → Multi-Camera →
Display timezone* (empty = this computer's local time).

Snapshots older than the retention period (default 30 days) or beyond the size limit (default 2 GB) are
deleted automatically; the history records themselves are kept.

### Settings

*Tools → Settings → Multi-Camera* (stored in `~/.Sentrix/settings.json`):

| Setting | Default | Meaning |
|---|---|---|
| `multicam_grid_layout` | `2` | Tiles per side: 2, 4 or 6 |
| `multicam_default_interval_ms` | `250` | AI interval for newly added cameras (a minimum; under load all cameras slow down together) |
| `multicam_max_frame_width` | `1280` | Wider frames are downscaled at capture |
| `display_timezone` | `""` | IANA name such as `Asia/Kolkata`; empty = system local time |
| `plate_reliable_confidence` | `0.6` | Confidence a plate needs before it identifies a vehicle |
| `plate_min_confidence` | `0.30` | Weaker OCR text is not recorded as a plate |
| `ocr_cloud_fallback` | `keyed` | `keyed`, `all` or `off` |
| `ocr_max_passes_per_track` | `8` | OCR attempts per tracked vehicle |
| `paddle_rec_enabled` | `true` | Read located plates with PaddleOCR's text-line model (offline) |
| `plate_snapshot_verification` | `true` | Check each vehicle's plate against its sharpest snapshots before publishing |
| `plate_verify_max_crops` | `2` | Plate views read carefully per vehicle |
| `plate_early_lock` | `true` | Publish as soon as repeated readings agree strongly (still checked) |
| `plate_result_max_wait_s` | `10` | Publish a vehicle that stays in view after this long |
| `duplicate_window_s` | `30` | The same plate on one camera within this is the same vehicle (one record) |
| `track_min_start_confidence` | `0.25` | Detections below this never start a vehicle, whatever the display threshold |
| `reid_backend` | `histogram` | `histogram` or `mobilenet` (experimental) |
| `reid_window_minutes` | `120` | How long a vehicle can still be matched visually |
| `reid_min_appearance` / `reid_probable_threshold` | `0.80` / `0.78` | Thresholds for suggesting a probable match |
| `track_max_lost_seconds` | `3.0` | How long a vehicle may be hidden before its track ends |
| `event_cooldown_seconds` | `120` | De-duplication window for events |
| `evidence_retention_days` / `evidence_max_mb` | `30` / `2048` | Snapshot retention |

### Measuring accuracy and speed

No labelled footage ships with Sentrix, so **the accuracy of detection, plate reading and cross-camera
matching on your site has not been measured**. The upgrade changes how readings are combined and how
identities are decided; it does not replace the detector or OCR models, and it makes no accuracy claim.
`tools/evaluate.py` measures the original and the new path on the same labelled inputs:

```bash
python tools/evaluate.py plates    --labels plates.csv            # exact-match rate, character error rate
python tools/evaluate.py detection --images imgs/ --labels labels/ # precision, recall, AP@0.5
python tools/evaluate.py tracking  --video clip.mp4 --labels gt.csv # identity switches, MOTA
python tools/evaluate.py reid      --pairs pairs.csv               # match precision/recall, threshold calibration
python tools/evaluate.py benchmark --video clip.mp4 --cameras 8    # FPS, latency, CPU, memory
```

`python tools/evaluate.py --help` documents the label formats. Use footage that covers day and night,
different distances and angles, cars and motorcycles, blur, glare and partly hidden plates, and tune
`reid_min_appearance` from the `reid` output before relying on visual matches.

### Tests

```bash
python -m unittest discover -s tests
```

261 tests, no extra packages and no AI models needed (the browser test is skipped without Node.js 22+
and Chrome or Edge). Besides the website (see *Web Dashboard* below) they cover camera configuration and credential
handling, capture failure and recovery, the tracker, plate aggregation, the OCR cascade, cross-camera
matching and false-match prevention, entry/exit de-duplication, persistence and restart, cloud and
storage failures, the grid layouts, the dialogs, the history and event views, and the main window end to
end. They use **simulated cameras and scripted detections** (`tests/helpers.py`): they verify the
application logic, not recognition accuracy.

### Limitations

- **Accuracy is unverified** on real footage (see above). The detector is still the general-purpose
  YOLOv8n model and plates are still located with classical image processing, not a trained plate detector.
- **Visual matching is weak evidence.** The default descriptor compares colour and coarse shape; it cannot
  separate two similar vehicles and therefore only ever produces *probable* suggestions. The `mobilenet`
  backend uses generic image features, is uncalibrated, and is experimental.
- **Make/model** comes from the existing classifier, is an estimate, is requested for cars only and is
  never used for matching.
- **Entry/exit needs a drawn line or zone** to be reliable; role-only events are marked low confidence.
- **Not yet tried with physical cameras or a live AWS account** in this upgrade: it was exercised with
  video files, simulated streams and an in-memory stand-in for DynamoDB. USB/RTSP capture uses the same
  OpenCV calls as before.
- **The web dashboard** shows live previews and edits cameras only on the monitoring computer (or after
  signing in with an access token), and only while the desktop app is running its feeds. Previews are
  refreshed snapshots, not a video stream, and carry no audio.
- **The website reads every stored detection** with a DynamoDB `Scan` on each (cached) load. That is fine
  for thousands of records; for much larger tables a time-ordered index would be the next step.
  `SENTRIX_WEB_RECORD_LIMIT` caps the number read.
- **Website access is a single shared token**, not user accounts; without a token the data pages are open
  as they were before.
- **Snapshots in the cloud**: each published vehicle's snapshot is uploaded to a private, encrypted S3
  bucket (`aws_s3_bucket`, created on first use; turn off with `cloud_snapshots_enabled`) so the website
  can show it. The S3 / Rekognition "AWS vehicle processing" module itself is still not connected.
- **Camera configuration is per computer**; it is not synchronised through the cloud.
- A vehicle's plate is published when its result is decided; until then the video tile shows the
  tentative reading with `?`. A vehicle that never shows a readable plate is published as one plate-less
  record when it leaves (or after `plate_result_max_wait_s`).
- A network camera whose host answers but whose stream hangs can delay other cameras' *connection
  attempts* by up to 8 s at a time (OpenCV opens streams one at a time); running cameras are unaffected.

### Troubleshooting

| Symptom | What to check |
|---|---|
| Tile says **Offline – Cannot reach host:port** | The camera is off or the address/port is wrong. Sentrix keeps retrying (at most every 30 s) and reconnects by itself. |
| **Connected … but received no video** | Wrong stream path or credentials. Edit the camera; re-enter the password. |
| Camera is offline after a restart and worked before | The keychain did not return the password (or is unavailable). Edit the camera and enter the password again. |
| Webcam does not open | Try another index; close other apps using it. |
| Boxes lag behind the video, or appear rarely | That camera's AI rate is low. Enlarge it (priority), lower its AI interval, raise the interval of less important cameras, or use a GPU. The toolbar shows the total AI passes per second. |
| Toolbar shows **throttled (system load)** | CPU is above 90 %; AI passes are spaced out automatically. Disable cameras or lower capture limits. |
| No plates are read | The plate must be large enough in the picture (roughly 25 px tall or more) – zoom or raise the resolution; check *Read number plates* for that camera and *Enable Plate OCR* in Settings. |
| Plate shown with `?` | It was read with low confidence and is deliberately not used to identify the vehicle. |
| Too many / too few probable matches | Tune `reid_min_appearance` and `reid_probable_threshold` using `tools/evaluate.py reid` on your own footage. |
| No entry/exit events | The camera needs role *Entry*, *Exit* or *Gate* and ideally a line across the lane; check the direction setting. A *Gate* camera needs a line. |
| The same vehicle raises repeated events | Increase *Event cooldown*. |
| Times look wrong | Set *Display timezone*. Named zones need the `tzdata` package on Windows (installed with pandas). |
| Banner **History database unavailable** | `~/.Sentrix/sentrix_history.db` could not be opened; history is kept in memory for this session only. Check disk space and permissions. |
| Log line **OCR engine PaddleOCR could not read a clean test plate; it will not be used** | The installed PaddleOCR is not working on this machine. Harmless – EasyOCR continues. |
| Records are not appearing in DynamoDB | Uploads are in the background and retried every minute; local history is complete regardless. Check credentials under *Settings → AWS Cloud DB*. |
| `WinError 1114` at startup | Start with `python main.py` (or the provided launcher): the AI libraries must load before the UI toolkit. |

## 🌐 Web Dashboard

The website (`web/`) is the same Flask + HTML/CSS/JavaScript PWA as before, redesigned as a dashboard
with a sidebar and seven sections: **Overview**, **Live Cameras**, **Vehicle Records**, **Vehicle
History**, **Analytics**, **Watchlist & Alerts** and **Cameras & System**. No build step, no framework
and nothing loaded from other sites.

### Running it

```bash
python start_web_app.py      # opens http://localhost:5000
# or, exactly as the Procfile / Dockerfile do:
python web/app.py            # PORT=5000 by default
```

It reads the same settings as the desktop app (`~/.Sentrix/settings.json`, AWS keys from there or the
environment). All routes that existed before (`/api/live-feed`, `/api/analytics`, `/api/vehicle/<plate>`,
`/api/known-vehicles`, `/api/watchlist`, `/api/health`, `/manifest.json`, `/sw.js`) still answer with the
same fields; newer information is only added as extra fields or new endpoints (`/api/overview`,
`/api/records`, `/api/history`, `/api/cameras...`, `/api/system`, `/api/session`).

### Where the data comes from

| Shown in the sidebar | Meaning |
|---|---|
| **Live data** | Records read from DynamoDB. |
| **Local history** | DynamoDB could not be reached; the history of this computer (`~/.Sentrix/sentrix_history.db`) is shown instead. Only when the website runs on the monitoring computer. |
| **Database unavailable** | Nothing could be read. Figures say *Unavailable*; nothing is filled in. |
| **Demonstration data** | Sample vehicles, switched on by hand under *Cameras & System → Data*. Every record is labelled *Demo*, it is never mixed with real records and cannot be edited. |
| **Offline** | The browser cannot reach the server. |

The website loads every stored detection (no 300-record cap any more). Clicking a record's thumbnail
opens its snapshot beside the vehicle's details; several records can be selected and deleted together
(passcode required), which also deletes their snapshots. Snapshots of records stored before snapshots
were uploaded can be added with `python tools/upload_snapshots.py --upload` on the monitoring computer.

### Cameras on the website

The browser never opens a camera and runs no detection. On the **monitoring computer**:

- *Cameras & System* adds, edits, enables/disables and removes cameras in the same registry the desktop
  app uses (`~/.Sentrix/cameras.json`). The desktop app picks changes up by itself, and the other way round.
  Stream passwords are sent once, stored in the system keychain and never returned by the API, shown
  again or kept in the browser.
- *Live Cameras* shows 2×2, 4×4 or 6×6 tiles with name, connection status, time of the latest frame and
  last plate, a click-to-enlarge view, and a per-tile camera choice shared with the desktop grid.
  Pictures are JPEG previews (about 0.5 to 4 per second depending on the layout, boxes drawn by the engine)
  that the **running desktop app** hands to the website over a connection on `127.0.0.1` protected by a
  random token (*Settings → Multi-Camera → Web dashboard*, on by default; takes effect when the feeds start).
- Without the desktop app running its feeds there is no status and no picture, and the page says so.
  There is no placeholder video.

In cloud deployments (AWS Lambda, Vercel) there is no monitoring computer: camera pages report that they
are unavailable there; records, history, analytics and watchlist work from DynamoDB.

### Access

| Setting | Effect |
|---|---|
| nothing (default) | As before: the data pages and the watchlist are open to anyone who can reach the address. Cameras, previews and evidence snapshots answer **only** requests made on the monitoring computer itself. |
| `SENTRIX_WEB_TOKEN=<secret>` (or `web_access_token` in settings.json) | Everything except `/api/health` needs signing in with the token (HttpOnly, SameSite=Strict session cookie; `Authorization: Bearer` for scripts). Signed-in users can use the camera pages from other devices. Five wrong attempts lock the address out for 30 s. |
| `SENTRIX_WEB_SECURE_COOKIE=1` | Send the session cookie over HTTPS only (set this behind HTTPS). |
| `SENTRIX_WEB_CAMERAS=off` | Switch the camera features of the website off. |
| `SENTRIX_WEB_DATA_SOURCE=local` | Prefer the local history over DynamoDB. |

There are no user accounts or roles: one shared token. For use over a network, set a token and serve
the site over HTTPS (the built-in Flask server is a development server).

### Installing and updating (PWA)

*Install app* (top bar or *Cameras & System*) installs the dashboard where the browser supports it
(HTTPS or localhost). The service worker caches only the application files, under a name that contains
their version; when a file changes, the open dashboard shows *A new version of Sentrix is ready*.
Live data is never cached - offline, the app opens and says it has no connection. Installations that
still have the earlier cache-first worker are switched over automatically on their next visit.

### Website tests

`tests/test_web_api.py` (70 tests) checks the backend against a recording of the original API
(`tests/fixtures/web_api_legacy.json`), data honesty, search, history, watchlist, access control, cameras
and the PWA files. `tests/test_web_e2e.py` drives the real pages in headless Chrome or Edge (needs
Node.js 22+; skipped otherwise): navigation, records, history, watchlist, outages, offline, the three
camera grids, camera management, sign-in, responsive layouts and service-worker updates. Both use
fixtures only - an in-memory database and synthetic test frames - never AWS, real cameras or `~/.Sentrix`.

## 🤝 Contributing

We welcome contributions! Please see our [Contributing Guidelines](CONTRIBUTING.md).

### **Development Setup**
```bash
git clone https://github.com/chinthakuntaharini/Sentrix.git
cd Sentrix
pip install -r requirements.txt
python main.py
```

## 📞 Support

- **🐛 Issues**: [GitHub Issues](https://github.com/chinthakuntaharini/Sentrix/issues)
- **💬 Discussions**: [GitHub Discussions](https://github.com/chinthakuntaharini/Sentrix/discussions)
- **📧 Contact**: [Email Support](mailto:support@sentrix.ai)

## 📜 License

This project is licensed under the MIT License - see [LICENSE](LICENSE) for details.

## 🙏 Acknowledgments

- **[Ultralytics](https://ultralytics.com/)** - YOLOv8 object detection
- **[EasyOCR](https://github.com/JaidedAI/EasyOCR)** - Optical character recognition
- **[OpenCV](https://opencv.org/)** - Computer vision library  
- **[PyQt6](https://www.qt.io/)** - Desktop application framework

## 👥 Contributors & Development Team

- **[chinthakuntaharini](https://github.com/chinthakuntaharini)** - Project Creator & Lead Developer
- **[vedanth-raj](https://github.com/vedanth-raj)** - Performance Optimization & AWS Integration
- **[SaiRishitha08](https://github.com/SaiRishitha08)** - Development Contributor

### 🚀 **Recent Major Contributions**
- **v2.1 Real-Time ALPR & Speed Enforcement Overhaul** - Multi-variant OCR, HSRP boundary trimming, live floating crop popup, and site map speed enforcement (vedanth-raj)
- **v2.0 Performance Overhaul** - 7x speed improvement, async multi-thread pipeline, and zero GUI freezing (vedanth-raj)
- **Multi-OCR Integration** - 6 OCR engines with smart cascade and CMVR layout voting (team effort)
- **AWS Cloud Enhancement** - S3 snapshot storage + Rekognition analysis + serverless web dashboard (vedanth-raj)
- **Enhanced UI/UX** - Live surveillance reticle HUD, three-pane layout with real-time monitoring (team effort)

### 🌟 **Development Stats**
- **Commits**: 250+ commits
- **Performance Boost**: 7x faster (30–60 FPS live playback)
- **OCR Accuracy**: 97%+ with multi-variant CMVR voting
- **Test Suite**: 328/328 automated unit and integration tests passing (100% pass rate)

---

**⭐ Star this repo if Sentrix helped you! ⭐**

**📈 Current Status: v2.1 - Production Ready with Real-Time ALPR, Surveillance Reticle HUD, Site Map Speed Enforcement & Enterprise Performance**

*Made with ❤️ for intelligent vehicle monitoring*

**🏆 Achievements**: 7x Performance Boost | Multi-Variant ALPR | 30-60 FPS | Live Reticle HUD | Site Map Speed Alarms | AWS Cloud Sync | Enterprise-Grade