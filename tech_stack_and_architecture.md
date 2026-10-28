# Sentrix: Technical Architecture, Tech Stack & System Design

**Project:** Sentrix — Intelligent Multi-Camera ANPR, Vehicle Surveillance & Edge Intelligence  
**Repository:** [https://github.com/chinthakuntaharini/Sentrix](https://github.com/chinthakuntaharini/Sentrix)  
**Branch:** `vedanth-raj/collaborator-setup`  
**License:** MIT  

---

## 1. Executive Technology Stack Summary

| Layer | Technology | Primary Language | Description & Key Choices |
|---|---|---|---|
| **Core Detection & AI Inference** | **Ultralytics YOLOv8n & PyTorch** | **Python / CUDA** | Real-time vehicle detection (cars, trucks, buses, motorcycles) with bounding box overlap suppression and GPU-accelerated tensor inference. |
| **License Plate Localization** | **Dual-Engine (YOLO Plate Detector + Classical OpenCV)** | **Python / PyTorch / C++** | Specialized trained YOLO plate localization model (`models/koushim_plate.pt`) with classical morphological contour, bilateral filter, and aspect-ratio fallback. |
| **Optical Character Recognition (OCR)** | **Multi-Engine OCR Cascade & Heuristic Voter** | **Python / C++ / REST** | **Offline Tier 1:** PaddleOCR (text-line model via `ocr/paddle_rec.py`) and EasyOCR.<br>**Cloud Tier 2 (Enhanced):** Google Cloud Vision API, Microsoft Azure Computer Vision, OCR.Space, and Plate Recognizer.<br>**Decoder:** Indian registration grammar validator (38 state codes, Bharat Series `BH`, confusable matrix, and Delhi single-digit districts). |
| **Multi-Camera Engine & Tracking** | **ByteTrack & Dynamic Inference Scheduler** | **Python / NumPy** | Camera-local tracking via Kalman filtering and high/low confidence IOU matching (`multicam/tracker.py`). `InferenceScheduler` allocates AI compute dynamically across streams. `Laplacian variance` selects the sharpest vehicle crops. |
| **Cross-Camera Re-ID & Identity** | **Appearance Embedder & Spatial-Temporal Matcher** | **Python / NumPy / OpenCV** | Resolves vehicle identities across distinct camera views with three-tier states (`confirmed`, `probable`, `unresolved`). Uses MobileNet embeddings with HSV color-spatial histogram fallbacks. |
| **Edge Storage & Local History** | **SQLite 3 (`multicam/store.py`)** | **SQL & Python** | Local-first source of truth in `~/.Sentrix/sentrix_history.db`. Configured with Write-Ahead Logging (`WAL`), multi-threaded isolation, parameterized transactions, schema migrations, and partial search indexes. Zero external DB setup required. |
| **Cloud Database & Storage** | **Amazon DynamoDB & Amazon S3** | **AWS SDK (Boto3)** | Multi-table cloud mirror (`Sentrix-detections`, `Sentrix-watchlist`, `Sentrix-alerts`, `Sentrix-observations`, `Sentrix-events`, `sentrix-vehicles`). Private encrypted S3 bucket for snapshot archival with background synchronization. |
| **Cloud AI & Authentication** | **AWS Rekognition & AWS Cognito** | **AWS SDK (Boto3)** | Secondary cloud enhancement for vehicle make/model/color verification, passenger privacy checks (automatic face detection), and secure multi-tenant user authentication. |
| **Desktop Application (Client Tier)** | **PyQt6 (Qt 6)** | **Python / QSS** | Hardware-accelerated desktop workstation GUI. Decoupled multithreaded architecture (capture threads, AI worker, UI render loop), dynamic camera grid (2×2, 4×4, 6×6), live progress tracking, and OS Keychain integration (`keyring`). |
| **Web Gateway & Microservices** | **Flask & Loopback Live Bridge** | **Python / WSGI** | Lightweight web server (`web/app.py`, `web/dashboard_api.py`) communicating with the running desktop engine over an encrypted loopback HTTP bridge (`multicam/live_bridge.py`). Optional serverless deployment via AWS Lambda (`web/lambda_handler.py`). |
| **Web Frontend & PWA** | **Vanilla ES6+ JavaScript & Vanilla CSS** | **HTML5 / CSS3 / JavaScript** | Modern, responsive dashboard. Strict CSS custom properties design tokens (dark/light themes). PWA support with versioned Service Worker (`web/static/sw.js`) and offline application manifest. **Zero external CDN dependencies** (no CDN JS, no Google Fonts). |
| **Security & Privacy Layer** | **Content Security Policy & Token Auth** | **HTTP Headers / Python** | Strict CSP, timing-safe token validation (`SENTRIX_WEB_TOKEN`), automated credential redaction in logs, local-first processing, and automated face blurring/privacy flags. |
| **Automated Testing Suite** | **Python `unittest` & Node.js E2E** | **Python / JavaScript** | 300+ unit, integration, and regression tests (`tests/`) covering camera configurations, engine scheduling, tracking, plate parsing, DynamoDB synchronization, and browser E2E workflows. |

---

## 2. High-Level System Architecture

Sentrix implements a **decoupled, edge-first architecture**. Live camera feeds are captured and processed on the edge without saturating network bandwidth. The desktop application coordinates the real-time AI pipeline, while the web dashboard interfaces through a local loopback bridge or direct database queries.

```mermaid
graph TB
    subgraph Video_Ingestion ["1. Video Ingestion Tier"]
        Cam1["RTSP Camera 1\n(Gate Entry)"]
        Cam2["RTSP Camera 2\n(Exit Gate)"]
        Cam3["USB / IP Webcam\n(Parking Bay)"]
        CamN["Video Files / M3U8\n(Recorded Audit)"]
    end

    subgraph Edge_Engine ["2. Sentrix Core Multi-Camera Engine (multicam/)"]
        subgraph Capture_Threads ["Decoupled Capture (multicam.capture)"]
            T_Cap1["CameraStream 1\n(Latest Frame Only)"]
            T_Cap2["CameraStream 2\n(Latest Frame Only)"]
            T_Cap3["CameraStream 3\n(Latest Frame Only)"]
        end

        Scheduler["InferenceScheduler\n(Dynamic Frame Budgeting)"]
        
        subgraph Detection_Pipeline ["AI Detection & Tracking"]
            YOLO_Veh["YOLOv8 Vehicle Detector\n(Cars, Trucks, Buses, Bikes)"]
            ByteTrack["ByteTracker (per camera)\n(Kalman Filtering + IOU Matching)"]
            SharpnessRank["Sharpness Evaluator\n(Laplacian Variance Selection)"]
        end

        subgraph Analysis_Worker ["Analysis & Verification Worker"]
            PlateLoc["YOLO Plate Detector\n(models/koushim_plate.pt)"]
            OCRCascade["Multi-Engine OCR Cascade\n(PaddleOCR + EasyOCR + Cloud)"]
            PlateVerify["Snapshot Verification\n(Video Consensus vs Still Crop)"]
            ReID["Appearance Embedder\n(Cross-Camera Identity Resolution)"]
            ZoneEng["Zone & Movement Monitor\n(Entry / Exit / Dwell Time)"]
        end
    end

    subgraph Storage_Tier ["3. Persistence & Local Storage Tier"]
        SQLite[("Local SQLite Store (~/.Sentrix/sentrix_history.db)\n[WAL Mode - Parameterized ACID]")]
        SnapStore[("Local Evidence Store\n(High-Res Vehicle & Plate Crops)")]
    end

    subgraph Presentation_Tier ["4. Client & Presentation Tier"]
        subgraph Desktop_App ["PyQt6 Desktop Workstation (desktop/)"]
            UI_Grid["Multi-Camera Grid (2x2, 4x4, 6x6)\n(60 FPS OpenGL Canvas)"]
            UI_Panels["Event Timeline, Detections Table\n& Watchlist Dialog"]
            Keyring["OS Keychain\n(Encrypted RTSP Credentials)"]
        end

        LiveBridge["Loopback Live Bridge (127.0.0.1)\n(HMAC-Token Authenticated MJPEG)"]

        subgraph Web_Dashboard ["Flask Web Dashboard & PWA (web/)"]
            Web_API["REST Dashboard API (/api/*)\n(Local History + Cloud Fallback)"]
            Web_UI["PWA Client (Vanilla JS & CSS Tokens)\n(Service Worker Offline Shell)"]
        end
    end

    subgraph Cloud_Tier ["5. Amazon Web Services (AWS Cloud Sync)"]
        CloudMirror["CloudMirror (multicam.cloud_sync)\n(Asynchronous Non-Blocking Worker)"]
        DynamoDB[("Amazon DynamoDB\nSentrix-detections / observations / events")]
        S3Bucket[("Amazon S3 Bucket\n(Encrypted Vehicle Snapshots)")]
        Rekognition["AWS Rekognition\n(Make/Model & Face Privacy Check)"]
        Cognito["AWS Cognito\n(User Pool Authentication)"]
    end

    %% Ingestion Connections
    Cam1 --> T_Cap1
    Cam2 --> T_Cap2
    Cam3 --> T_Cap3
    CamN --> Scheduler

    %% Capture to Scheduler & Detection
    T_Cap1 --> Scheduler
    T_Cap2 --> Scheduler
    T_Cap3 --> Scheduler
    Scheduler --> YOLO_Veh
    YOLO_Veh --> ByteTrack
    ByteTrack --> SharpnessRank
    SharpnessRank -->|Enqueues Finished / Stable Tracks| Analysis_Worker

    %% Analysis Internal Flow
    PlateLoc --> OCRCascade
    OCRCascade --> PlateVerify
    PlateVerify --> ReID
    ReID --> ZoneEng

    %% Persistence Flow
    ZoneEng -->|Atomic Write| SQLite
    SharpnessRank -->|Saves Best Crops| SnapStore
    SQLite --> CloudMirror

    %% Client Interactions
    T_Cap1 -.->|Preview Frames| UI_Grid
    T_Cap2 -.->|Preview Frames| UI_Grid
    T_Cap3 -.->|Preview Frames| UI_Grid
    ZoneEng -->|Qt Signals| UI_Panels
    Keyring -.->|Credentials| Capture_Threads

    %% Live Bridge & Web Dashboard
    UI_Grid --> LiveBridge
    LiveBridge --> Web_API
    SQLite -.->|Direct Local Fallback| Web_API
    Web_API --> Web_UI

    %% Cloud Mirror Synchronization
    CloudMirror --> DynamoDB
    CloudMirror --> S3Bucket
    CloudMirror --> Rekognition
    Cognito -.-> Desktop_App
```

---

## 3. Database Entity-Relationship (ER) Schema

Sentrix uses a **hybrid storage strategy**:
1. **Local SQLite (`~/.Sentrix/sentrix_history.db`)**: Primary, high-throughput source of truth running on the edge. Uses Write-Ahead Logging (`WAL`) to eliminate read-write locking conflicts.
2. **Amazon DynamoDB**: Cloud mirror for fleet monitoring, remote web dashboards, and distributed incident investigation.

```mermaid
erDiagram
    VEHICLES ||--o{ TRACKS : "generates"
    VEHICLES ||--o{ OBSERVATIONS : "observed in"
    VEHICLES ||--o{ ASSOCIATIONS : "linked via"
    OBSERVATIONS ||--o{ PLATE_READS : "records"
    OBSERVATIONS ||--o{ EVENTS : "triggers"
    OBSERVATIONS ||--o| EVIDENCE : "references"
    WATCHLIST ||--o{ EVENTS : "matches"

    VEHICLES {
        text vehicle_id PK "UUIDv4 or canonical plate hash"
        text plate_norm "Normalized plate (e.g. TS09AB1234)"
        text plate_display "Formatted display string"
        real plate_confidence "Consensus confidence (0.0 - 1.0)"
        text identity_state "'confirmed' | 'probable' | 'unresolved'"
        text vehicle_type "car | truck | bus | motorcycle"
        text color "Detected vehicle color"
        text make "Vehicle manufacturer"
        text model "Vehicle model"
        text first_seen "ISO-8601 UTC timestamp"
        text last_seen "ISO-8601 UTC timestamp"
        text first_camera_id "First observing camera ID"
        text last_camera_id "Latest observing camera ID"
        integer observation_count "Total sightings across cameras"
        blob embedding "Aggregated Re-ID vector (128d/512d)"
        text merged_into "Pointer if consolidated"
        text updated_at "ISO-8601 UTC timestamp"
    }

    TRACKS {
        text track_uid PK "Format: cam_id:local_track_id:epoch"
        text camera_id FK "Originating camera identifier"
        integer local_track_id "ByteTrack local tracker ID"
        text vehicle_id FK "Associated persistent vehicle ID"
        text first_seen "ISO-8601 UTC timestamp"
        text last_seen "ISO-8601 UTC timestamp"
        text vehicle_type "Tracked class"
        real tracking_confidence "Mean detection confidence"
        integer hits "Total frames vehicle was tracked"
        text status "'active' | 'completed' | 'lost'"
    }

    OBSERVATIONS {
        text observation_id PK "Unique observation UUID"
        text vehicle_id FK "Vehicle reference"
        text track_uid FK "Source track reference"
        text camera_id FK "Camera reference"
        text camera_name "Human-readable camera location"
        text timestamp "Observation publish timestamp"
        text vehicle_type "Class"
        text color "Color"
        text plate_raw "Raw OCR text before corrections"
        text plate_norm "Clean normalized alphanumeric plate"
        text plate_display "Registration spaced plate"
        real ocr_confidence "Weighted OCR consensus score"
        text ocr_engine "Primary winning OCR engine"
        integer plate_reliable "1 if passed grammar/verification"
        text association_state "'confirmed' | 'probable' | 'unresolved'"
        text evidence_id FK "Snapshot reference"
        text bbox "Bounding box [x1, y1, x2, y2]"
        integer synced "0 = local only, 1 = synced to DynamoDB"
    }

    PLATE_READS {
        integer read_id PK "Autoincrement row ID"
        text observation_id FK "Associated observation"
        text track_uid FK "Associated track"
        text camera_id "Camera ID"
        text timestamp "Frame timestamp"
        text text_raw "Literal OCR string from engine"
        text text_norm "Normalized string"
        real confidence "Engine confidence output"
        text engine "paddle_ocr | easyocr | azure | gvision"
        real quality "Crop sharpness score"
    }

    ASSOCIATIONS {
        text association_id PK "UUID"
        text vehicle_id FK "Subject vehicle ID"
        text candidate_vehicle_id FK "Target matching vehicle ID"
        text observation_id FK "Observation triggering association"
        text state "'confirmed' | 'probable' | 'unresolved' | 'rejected'"
        real confidence "Cross-camera similarity score"
        text evidence "JSON with plate_distance, color_sim, time_diff"
        text created_at "ISO-8601 UTC timestamp"
        text reviewed_by "Operator username if manually reviewed"
    }

    EVENTS {
        text event_id PK "Unique event identifier"
        text event_type "'entry' | 'exit' | 'zone_crossing' | 'watchlist_hit'"
        text category "'movement' | 'security' | 'system'"
        text camera_id "Camera ID"
        text camera_name "Camera location"
        text vehicle_id FK "Vehicle reference"
        text plate_norm "Normalized plate"
        text timestamp "Event timestamp"
        real confidence "Event confidence"
        text message "Human-readable alert message"
        text evidence_id FK "Snapshot reference"
        text dedup_key "Camera:Vehicle:Type:Window hash"
        integer synced "0 = local, 1 = cloud mirrored"
    }

    EVIDENCE {
        text evidence_id PK "Hash or UUID of snapshot"
        text path "Local filesystem relative path"
        text kind "'vehicle_crop' | 'plate_crop' | 'full_frame'"
        text camera_id "Camera ID"
        text observation_id FK "Observation ID"
        text timestamp "Capture timestamp"
        integer bytes "File size in bytes"
        integer deleted "1 if purged by retention manager"
    }

    WATCHLIST {
        text plate_number PK "Target plate registration"
        text reason "Flag reason (Stolen, BOLO, Suspicious)"
        text risk_level "'low' | 'medium' | 'high' | 'critical'"
        text notes "Investigator notes"
        text added_by "Operator ID"
        text created_at "ISO-8601 UTC timestamp"
        integer active "1 = active, 0 = disabled"
    }
```

### Critical Edge Storage Constraints & Indexes

1. **Write-Ahead Logging (WAL) Mode**:
   ```sql
   PRAGMA journal_mode = WAL;
   PRAGMA synchronous = NORMAL;
   PRAGMA foreign_keys = ON;
   ```
   Ensures non-blocking reads during continuous frame writes from the multi-camera inference loop.
2. **Event Deduplication Constraint**:
   ```sql
   CREATE INDEX IF NOT EXISTS idx_events_dedup ON events(dedup_key, timestamp);
   ```
   Prevents jitter at zone boundaries or camera seams from flooding the event log with repeated entries.
3. **Plate Query Acceleration**:
   ```sql
   CREATE INDEX IF NOT EXISTS idx_vehicles_plate ON vehicles(plate_norm);
   CREATE INDEX IF NOT EXISTS idx_obs_plate ON observations(plate_norm, timestamp);
   CREATE INDEX IF NOT EXISTS idx_reads_norm ON plate_reads(text_norm);
   ```
   Enables sub-millisecond prefix, exact, and range queries across hundreds of thousands of historical sightings.

---

## 4. Engine Component Catalog & Pipeline APIs

| Module & Component | Primary Class / Interface | Execution Thread | Guarantees & Responsibilities |
|---|---|---|---|
| **`multicam.capture`** | `CameraStream` | Dedicated per-camera QThread / Thread | Connects to RTSP/USB video. Enforces a **zero-buffer policy** (drops obsolete frames). Auto-reconnects with exponential backoff on stream drop. |
| **`multicam.camera_discovery`** | `detect_connected_cameras`, `CameraDetectDialog` | Worker / UI | Probes connected DirectShow/UVC devices (Iriun Webcam, USB cams) on the host system and maps them sequentially to multi-camera screen tiles. |
| **`multicam.scheduler`** | `InferenceScheduler` | Inference Thread | Dynamically allocates AI compute. Schedules camera frames based on presence, activity, and hardware FPS headroom. |
| **`detection.vehicle_detector`** | `VehicleDetector` | Inference Thread | Wraps YOLOv8n. Filters detections by vehicle classes (2: car, 3: motorcycle, 5: bus, 7: truck). Suppresses multi-class bounding box overlap. |
| **`multicam.tracker`** | `ByteTracker` | Inference Thread | Camera-local tracking. Matches high and low-confidence detections via Kalman filter and IOU distance. Handles short-term occlusions. |
| **`detection.yolo_plate_detector`** | `YOLOPlateDetector` | Analysis Worker | Detects license plates within vehicle bounding boxes using `models/koushim_plate.pt`. Employs classical aspect-ratio morphology as fallback. |
| **`multicam.plate_image`** | `locate_plate_candidates`, `sharpness` | Analysis Worker | Computes sharpness via the **Laplacian variance** of gray-scale crops. Extracts multiple perspective preparations (contrast, thresholding). |
| **`multicam.ocr_cascade`** | `OCRCascade` | Analysis Worker | Orchestrates tiered character recognition: runs PaddleOCR text-line model offline; executes EasyOCR; falls back to cloud OCR on low confidence. |
| **`multicam.plate_text`** | `PlateAggregator`, `normalize_plate` | Analysis Worker | Validates Indian standard and Bharat Series formats. Applies letter/digit confusable matrix substitutions. Aggregates multi-frame votes. |
| **`multicam.plate_verify`** | `verify_plate` | Analysis Worker | Compares live video vote against high-resolution snapshot readings. Resolves disagreement in favor of credible still snapshots. |
| **`multicam.identity`** | `IdentityResolver` | Analysis Worker | Evaluates cross-camera associations using plate edit distance, visual embeddings (MobileNet/Color), and travel-time constraints. |
| **`multicam.store`** | `HistoryStore` | Worker / UI / Web API | Encapsulates local SQLite database transactions. Implements schema migrations, observation ingestion, and parameterized history retrieval. |
| **`multicam.cloud_sync`** | `CloudMirror` | Background Daemon | Asynchronously synchronizes local SQLite observations and events to AWS DynamoDB and uploads vehicle snapshots to Amazon S3. |
| **`multicam.live_bridge`** | `LiveBridgeServer` | Background HTTP Thread | Serves on-demand MJPEG preview streams with detection overlays over `127.0.0.1` using HMAC token authentication. |
| **`database.dynamodb_manager`** | `DynamoDBManager` | Shared Cloud Client | Direct AWS DynamoDB interface with in-memory offline fallback buffer (capacity: 500 items) and auto-recovery on reconnection. |
| **`web.camera_gateway`** | `CameraGateway` | Web Server Process | Communicates with the Live Bridge to stream camera previews and health telemetry to remote web browsers. |
| **`web.dashboard_api`** | `api_blueprint` | Web Server Process | Exposes REST endpoints (`/api/records`, `/api/history`, `/api/cameras`, `/api/watchlist`, `/api/analytics`) with server-side filtering and pagination. |

---

## 5. Multi-Camera Concurrency, Frame Scheduling & Verification Flow

The multi-camera pipeline isolates high-framerate video preview from computationally intensive AI inference, ensuring the user interface remains responsive at 60 FPS while deep learning models operate asynchronously.

```mermaid
sequenceDiagram
    autonumber
    participant Cam as RTSP Stream (Camera 1)
    participant Cap as CameraStream (Thread 1)
    participant UI as Desktop GUI / Live Bridge (Thread 2)
    participant Sched as InferenceScheduler (Thread 3)
    participant Det as YOLOv8 & ByteTrack (Thread 3)
    participant Worker as Analysis Worker (Thread 4)
    participant OCR as OCR Cascade & Verify (Thread 4)
    participant Store as SQLite Store (sentrix_history.db)
    participant Cloud as CloudMirror (Thread 5 / AWS)

    Note over Cam,Cap: Continuous Video Ingestion (30 FPS)
    Cam->>Cap: Raw H.264 / RTSP NAL units
    Cap->>Cap: Decode frame; overwrite latest buffer (drop stale frames)

    par UI Rendering Path (Lag-Free)
        UI->>Cap: Poll get_frame()
        Cap-->>UI: Return latest BGR numpy array
        UI->>UI: Render frame on 60 FPS OpenGL canvas
    and AI Inference Scheduling Path
        Sched->>Cap: Request frame allocation based on motion priority
        Cap-->>Sched: Hand current frame
        Sched->>Det: Run YOLOv8 Vehicle Detection
        Det->>Det: Update ByteTracker tracks & Kalman filters
        Det->>Det: Compute Laplacian variance; retain sharpest crop
    end

    Note over Det,Worker: Vehicle leaves view or track hits stability threshold
    Det->>Worker: Enqueue TrackObservation (Track UID, Best Crops, Video Votes)

    critical Analysis & Verification Pipeline
        Worker->>OCR: Localize plate crop via models/koushim_plate.pt
        OCR->>OCR: Run Offline PaddleOCR + EasyOCR
        OCR->>OCR: Aggregate multi-frame character votes (PlateAggregator)
        OCR->>OCR: Run verify_plate(): Compare Video Vote vs Sharpest Snapshot
        Note over OCR: If video and snapshot match -> VERIFY_MATCH<br>If sharp snapshot disagrees with blurred video -> VERIFY_SNAPSHOT wins
        Worker->>Worker: Resolve cross-camera identity (IdentityResolver)
        Worker->>Worker: Check Watchlist & trigger audio/visual alert if matched
    end

    Worker->>Store: Atomic commit: INSERT into observations, events, plate_reads
    Store-->>UI: Fire Qt Signals / WebSocket Event (Update UI Detections Table)

    par Asynchronous Cloud Archival
        Worker->>Cloud: Enqueue cloud synchronization task
        Cloud->>Cloud: Upload vehicle crop JPEG to Amazon S3
        Cloud->>Cloud: PutItem to Amazon DynamoDB (Sentrix-observations)
        Cloud->>Cloud: Execute optional AWS Rekognition analysis
    end
```

---

## 6. End-to-End Operational Pipeline & Decision Logic

The flowchart below demonstrates how a single video frame traverses from camera ingestion to identity classification, plate verification, watchlist alert dispatch, and cloud synchronization.

```mermaid
flowchart TD
    Start([RTSP / Camera Frame Ingested]) --> Throttling{Frame Stale or Scheduler Busy?}
    
    Throttling -->|Yes| DropFrame[Drop Frame: Zero Buffer Retention]
    Throttling -->|No| RunYOLO[YOLOv8 Detection: Detect Vehicles]

    RunYOLO --> OverlapCheck{Multi-Class Overlapping Boxes?}
    OverlapCheck -->|Yes| SuppressOverlap[Suppress Redundant Bounding Boxes]
    OverlapCheck -->|No| AssociateTrack[ByteTrack: Match Kalman Filter to Tracks]
    SuppressOverlap --> AssociateTrack

    AssociateTrack --> TrackState{Track State?}
    TrackState -->|New / Active| ComputeSharpness[Calculate Laplacian Sharpness of Crop]
    ComputeSharpness --> StoreBestSnapshot[Retain Top-K Sharpest Vehicle Views]
    StoreBestSnapshot --> WaitNext[Wait for Next Scheduled Frame]

    TrackState -->|Track Finished / Stabilized| TriggerAnalysis[Enqueue for Deep Analysis & Verification]

    subgraph Plate_Pipeline ["Plate Localization & Verification (multicam/plate_verify.py)"]
        TriggerAnalysis --> LocPlate[Detect Plate with models/koushim_plate.pt]
        LocPlate --> ModelSuccess{Plate Detected?}
        ModelSuccess -->|No| ClassicalFallback[OpenCV Contour & Aspect-Ratio Fallback]
        ModelSuccess -->|Yes| ExtractCrop[Extract & Rectify High-Res Plate Crop]
        ClassicalFallback --> ExtractCrop

        ExtractCrop --> RunOCR[Run OCR Cascade: PaddleOCR + EasyOCR]
        RunOCR --> Normalizer[Normalizer: Test against 38 Indian State & Bharat Series RegEx]
        Normalizer --> ConfusableMatrix[Substitute Confusables: O/0, I/1, S/5, Z/2, B/8, G/6]
        
        ConfusableMatrix --> VerifyDecision{Snapshot vs Video Reading?}
        VerifyDecision -->|Exact / Confusable Match| OutcomeMatch[Outcome: VERIFY_MATCH - High Confidence]
        VerifyDecision -->|Snapshot Credible & Different| OutcomeSnapshot[Outcome: VERIFY_SNAPSHOT - Snapshot Overrules Video]
        VerifyDecision -->|Snapshot Low Quality| OutcomeVideo[Outcome: VERIFY_VIDEO - Video Consensus Stands]
        VerifyDecision -->|No Text Found| OutcomeNone[Outcome: VERIFY_NONE - Plate Not Visible]
    end

    OutcomeMatch --> SingleResultGate
    OutcomeSnapshot --> SingleResultGate
    OutcomeVideo --> SingleResultGate
    OutcomeNone --> SingleResultGate

    subgraph Publication_Gate ["Single-Winner Identity & Alert Dispatch"]
        SingleResultGate[Single Result Per Vehicle Gate: Fold Duplicate Tracklets]
        SingleResultGate --> IdentityCheck[Cross-Camera Re-ID: Match against Active Identities]
        IdentityCheck --> WatchlistCheck{Plate on Watchlist?}

        WatchlistCheck -->|Yes| TriggerAlarm[Raise Watchlist Alert: Sound + UI Banner + Event Log]
        WatchlistCheck -->|No| RegularRecord[Log Standard Observation Event]
    end

    TriggerAlarm --> CommitLocal[Write to SQLite: sentrix_history.db]
    RegularRecord --> CommitLocal

    CommitLocal --> AsyncCloud{Cloud Sync Enabled & Online?}
    AsyncCloud -->|Yes| PushAWS[Async Upload to Amazon S3 & DynamoDB]
    AsyncCloud -->|No| BufferSync[Buffer Locally in SQLite WAL Journal]
    
    PushAWS --> Done([Processing Complete])
    BufferSync --> Done
```

---

## 7. Client & Presentation Layer Architecture

### 1. PyQt6 Desktop Application (`desktop/`)
- **Non-Blocking Thread Architecture**: Computer vision inference, RTSP ingestion, and cloud synchronization run on dedicated worker threads (`multicam.engine`). The Qt GUI thread only handles event dispatch and rendering, preventing UI freezing.
- **Dynamic Monitoring Grid (`desktop/widgets/camera_grid.py`)**:
  - Dynamically configurable 2×2, 4×4, and 6×6 viewing layouts switchable at runtime.
  - Video stream rendering utilizes double-buffered drawing surfaces with caching for BGR-to-RGB conversions.
  - Interactive click-to-enlarge tile expansion with real-time detection bounding box overlays.
- **Live Detection Progress Tracking**:
  - Detections table rows appear the instant a vehicle is detected, dynamically updating through status lifecycles:  
    `Scanning...` &rarr; `Extracting...` &rarr; `Verifying...` &rarr; `[Final Verified Plate]`.
  - Vehicles departing without a legible plate automatically display `Plate not visible`.
- **Operating System Keychain Integration**: Stream credentials (passwords for authenticated RTSP cameras) are stored securely in the native OS credential store via `keyring`, keeping plaintext passwords out of disk configuration files.

### 2. Redesigned Web Application & Progressive Web App (PWA) (`web/`)
- **Loopback Live Bridge (`multicam/live_bridge.py`)**:
  - Securely serves camera previews and detection overlays to the local web backend over `127.0.0.1`.
  - Requires an ephemeral HMAC authorization token stored in `~/.Sentrix/live/bridge.json`.
  - On-demand encoding ensures JPEG streams are only generated when a user is actively viewing a feed.
- **Resilient Data Access (`web/local_history.py`)**:
  - When AWS DynamoDB is unreachable, the web dashboard automatically falls back to querying the local edge SQLite database directly.
  - Guarantees uninterrupted vehicle history lookup, search, and analytics even during internet outages.
- **Zero-Dependency Modern UI**:
  - **No CDN dependencies**: Completely free from external font CDNs (Google Fonts) and script libraries (Chart.js), eliminating third-party tracking and CDN point-of-failure vulnerabilities.
  - Precision CSS design tokens supporting seamless dark and light theme switching.
  - Responsive layouts optimized for desktop monitors, wall-mounted NOC dashboards, tablets, and mobile screens.
- **Progressive Web App (PWA)**:
  - Full offline shell caching via a versioned Service Worker (`web/static/sw.js`).
  - Native installation capability across iOS, Android, macOS, and Windows with customized brand icons.

---

## 8. Summary of Hardened Production Defenses

1. **Single Result Per Vehicle**:
   - Eliminates intermediate flickering misreads. A vehicle's plate is published **exactly once**: upon departure, when repeated readings reach strong mathematical consensus, or after an adaptive timeout.
   - Prevents an oscillating reading (e.g., `HR26DK8337` &rarr; `HR26DK8331`) from generating duplicate or conflicting records.

2. **Snapshot-Gated Verification**:
   - Video frames suffer from rolling shutter distortion and vehicle motion blur.
   - Sentrix isolates the sharpest, highest-contrast frame from the track's lifecycle and re-reads it using deep character models before finalizing the record, ensuring still evidence overrules video noise.

3. **Track Deduplication & Coincidence Folding**:
   - Handles detector flickering or temporary tracking loss (e.g., when a vehicle passes behind a pillar or tree).
   - If a second track appears on the same camera coinciding spatially and temporally with a recently tracked vehicle, it is automatically folded into the existing observation record.

4. **Zero-Buffer Video Acquisition**:
   - RTSP capture threads operate in a non-blocking overwrite mode. If processing falls behind, obsolete frames are discarded immediately.
   - Ensures ANPR calculations are always executed against real-time live video rather than a multi-second delayed frame queue.

5. **Local-First Air-Gapped Operation**:
   - Full surveillance, detection, ANPR, tracking, and local history logging operate with 100% functionality without an active internet connection.
   - Cloud synchronization to Amazon DynamoDB and Amazon S3 runs as an asynchronous, non-blocking background task that automatically buffers and resumes upon network restoration.

6. **Privacy-Preserving Edge Surveillance**:
   - Integrated passenger privacy detection flags and blurs human faces captured within vehicle passenger compartments.
   - Credentials, connection strings, and sensitive API keys are automatically masked in all log outputs (`multicam.camera_config.redact_text`).
