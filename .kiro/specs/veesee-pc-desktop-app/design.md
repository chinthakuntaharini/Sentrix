# Design Document: Sentrix PC Desktop Application (Redesign)

## Overview

Sentrix is being redesigned from a Flask web application into a native Python desktop application using PyQt6. The core AI detection pipeline (YOLOv8, EasyOCR, OpenCV) is preserved and reused; only the presentation layer is replaced. The application operates fully offline by default using DynamoDB Local, and syncs detections to AWS DynamoDB cloud when internet is available. AWS Cognito handles user authentication. A "Watchlist" feature triggers desktop notifications when registered vehicles are detected. The companion mobile experience is a Progressive Web App (PWA) — a responsive web application that users can install as a home screen shortcut from Chrome — which reads detection data from the cloud DynamoDB tables and is out of scope for this spec.

The new desktop app presents a two-pane main window: the left pane shows the live camera feed with real-time detection overlays rendered by OpenCV, and the right pane shows a live data tab of recently saved detections. All existing modules under `camera/`, `detection/`, `ocr/`, `preprocessing/`, `classification/`, `alerts/`, and `database/` are adapted rather than rewritten. The Flask `app.py` and `dashboard/` directory are retired and replaced by a new `desktop/` package.

---

## Architecture

```mermaid
graph TD
    subgraph Desktop App - PyQt6
        A[main.py - Entry Point] --> B[desktop/app.py - QApplication Bootstrap]
        B --> C[desktop/auth/login_window.py - Cognito Login]
        C --> D[desktop/main_window.py - MainWindow QMainWindow]
        D --> E[desktop/widgets/video_pane.py - Left Pane]
        D --> F[desktop/widgets/data_pane.py - Right Pane]
        D --> G[desktop/widgets/watchlist_dialog.py]
        D --> H[desktop/widgets/settings_dialog.py]
        E --> I[desktop/threads/capture_thread.py - QThread]
        I --> J[camera/webcam.py or camera/rtsp.py]
        I --> K[desktop/threads/detection_thread.py - QThread]
        K --> L[detection/vehicle_detector.py - YOLOv8]
        K --> M[detection/plate_detector.py - OpenCV]
        K --> N[ocr/easyocr_reader.py - EasyOCR]
        K --> O[preprocessing/image_processing.py]
        K --> P[classification/color_classifier.py]
        K --> Q[classification/make_model_classifier.py]
        K --> R[alerts/alert_engine.py]
        K --> S[database/dynamodb_manager.py]
        S --> T{Online?}
        T -- Yes --> U[AWS DynamoDB Cloud]
        T -- No --> V[DynamoDB Local :8000]
    end

    subgraph AWS Cloud
        U
        W[AWS Cognito User Pool]
        C --> W
    end

    subgraph Phone PWA - separate
        X[Progressive Web App / Chrome shortcut] --> U
    end
```

---

## Sequence Diagrams

### Application Startup & Authentication

```mermaid
sequenceDiagram
    participant U as User
    participant Main as main.py
    participant Login as LoginWindow
    participant Cognito as AWS Cognito
    participant MW as MainWindow
    participant DB as DynamoDBManager

    Main->>Login: show()
    U->>Login: enter credentials
    Login->>Cognito: initiate_auth(USERNAME_PASSWORD_AUTH)
    alt Online
        Cognito-->>Login: AuthenticationResult (tokens)
        Login->>MW: show(tokens)
    else Offline
        Login->>Login: load cached tokens (if valid)
        Login->>MW: show(cached_tokens)
    end
    MW->>DB: initialize(mode=auto_detect)
    DB-->>MW: ready
    MW->>MW: render two-pane UI
```

### Live Detection Frame Cycle

```mermaid
sequenceDiagram
    participant CT as CaptureThread
    participant DT as DetectionThread
    participant VD as VehicleDetector
    participant PD as PlateDetector
    participant OCR as OCRReader
    participant CC as ColorClassifier
    participant AE as AlertEngine
    participant DB as DynamoDBManager
    participant VP as VideoPane (UI)
    participant DP as DataPane (UI)

    CT->>CT: read frame from camera/video
    CT-->>DT: emit frame_ready(frame)
    DT->>VD: detect_vehicles(frame)
    VD-->>DT: list of vehicle bboxes
    loop For each vehicle
        DT->>PD: detect_plate(vehicle_crop)
        PD-->>DT: plate_region or None
        DT->>OCR: extract_text(plate_region)
        OCR-->>DT: plate_text, confidence
        DT->>CC: predict_color(vehicle_crop)
        CC-->>DT: color_name
        DT->>AE: check_alerts(detection_data)
        AE-->>DT: alert or None
        DT->>DB: save_detection(detection_data)
        DB-->>DT: detection_id
    end
    DT-->>VP: emit annotated_frame(overlays)
    DT-->>DP: emit detection_saved(detection_data)
    alt Alert triggered
        DT-->>VP: emit watchlist_hit(alert)
        VP->>VP: show QSystemTrayIcon notification
    end
```

### Watchlist Match Flow

```mermaid
sequenceDiagram
    participant AE as AlertEngine
    participant DB as DynamoDBManager
    participant NT as NotificationService

    AE->>DB: get_watchlist()
    DB-->>AE: list of WatchlistEntry
    AE->>AE: compare plate + color
    alt Match found
        AE->>NT: show_notification(label, plate, color)
        NT->>NT: QSystemTrayIcon.showMessage()
        AE->>DB: save_alert(detection_id, "watchlist_hit", label)
    end
```

### Offline → Online Sync

```mermaid
sequenceDiagram
    participant SC as SyncChecker (QTimer)
    participant DB as DynamoDBManager
    participant Local as DynamoDB Local
    participant Cloud as AWS DynamoDB

    SC->>SC: check internet connectivity (ping)
    alt Connectivity restored
        SC->>DB: trigger_sync()
        DB->>Local: scan unsynced detections (synced=false)
        Local-->>DB: batch of records
        DB->>Cloud: batch_write_item()
        Cloud-->>DB: success
        DB->>Local: mark synced=true
    end
```

---

## Components and Interfaces

### Component 1: `desktop/main_window.py` — MainWindow

**Purpose**: Root QMainWindow. Owns the two-pane splitter, menu bar, toolbar, system tray icon, and coordinates signals between all child widgets.

**Interface**:
```python
class MainWindow(QMainWindow):
    def __init__(self, auth_tokens: dict) -> None: ...
    def start_feed(self, source: str | int) -> None: ...
    def stop_feed(self) -> None: ...
    def open_watchlist_dialog(self) -> None: ...
    def open_settings_dialog(self) -> None: ...
    def on_watchlist_hit(self, alert: dict) -> None: ...
    def on_sync_status_changed(self, online: bool) -> None: ...
    def closeEvent(self, event: QCloseEvent) -> None: ...
```

**Responsibilities**:
- Instantiate and layout `VideoPane` (left, min 60% width) and `DataPane` (right)
- Create `QSystemTrayIcon` for watchlist notifications
- Host `QMenuBar`: File → Source (webcam / RTSP / file), Tools → Watchlist, Settings, Help
- Start/stop `CaptureThread` and `DetectionThread`
- Listen to `DetectionThread.watchlist_hit` signal → show tray notification
- Listen to `SyncChecker.status_changed` signal → update status bar icon

---

### Component 2: `desktop/widgets/video_pane.py` — VideoPane

**Purpose**: Left-pane widget. Renders the annotated video frame from OpenCV as a `QLabel` pixmap, and shows a placeholder when idle.

**Interface**:
```python
class VideoPane(QWidget):
    def update_frame(self, annotated_frame: np.ndarray) -> None: ...
    def show_placeholder(self, message: str = "No feed") -> None: ...
    def set_overlay_mode(self, mode: Literal["boxes", "minimal", "off"]) -> None: ...
```

**Responsibilities**:
- Convert `np.ndarray` (BGR) → `QImage` → `QPixmap` and display in `QLabel` with `keepAspectRatio`
- Render at up to 30 FPS using Qt's event loop (avoid blocking the GUI thread)
- Overlay FPS counter and connection status text on frame

---

### Component 3: `desktop/widgets/data_pane.py` — DataPane

**Purpose**: Right-pane widget. Shows a live-updating table of the most recent detections as they are saved, plus a search/filter bar.

**Interface**:
```python
class DataPane(QWidget):
    def append_detection(self, detection: dict) -> None: ...
    def clear(self) -> None: ...
    def filter_by_plate(self, query: str) -> None: ...
    def export_csv(self, file_path: str) -> None: ...
```

**Responsibilities**:
- `QTableWidget` with columns: Timestamp, Plate, Type, Color, Make/Model, Confidence
- New rows prepended (most recent at top), capped at 500 rows in memory
- Color-code rows: red background for watchlist hits, yellow for low-confidence
- "Export CSV" button calls `DynamoDBManager.export_csv()`

---

### Component 4: `desktop/threads/capture_thread.py` — CaptureThread

**Purpose**: QThread that continuously reads frames from the camera or video file and emits them to `DetectionThread`. Decouples I/O from the GUI thread.

**Interface**:
```python
class CaptureThread(QThread):
    frame_ready = pyqtSignal(np.ndarray)
    error_occurred = pyqtSignal(str)

    def __init__(self, source: str | int, fps_limit: int = 30) -> None: ...
    def run(self) -> None: ...
    def stop(self) -> None: ...
```

**Responsibilities**:
- Accept webcam index (int), RTSP URL (str), or video file path (str)
- Throttle to `fps_limit` using a sleep calculated per frame
- Emit `error_occurred` on camera disconnect; attempt reconnect up to 3 times

---

### Component 5: `desktop/threads/detection_thread.py` — DetectionThread

**Purpose**: QThread that consumes frames from a queue, runs the full AI pipeline, persists results, and emits signals back to the UI.

**Interface**:
```python
class DetectionThread(QThread):
    annotated_frame_ready = pyqtSignal(np.ndarray)
    detection_saved = pyqtSignal(dict)
    watchlist_hit = pyqtSignal(dict)
    pipeline_error = pyqtSignal(str)

    def __init__(self, db: DynamoDBManager, alert_engine: AlertEngine,
                 vehicle_detector: VehicleDetector, plate_detector: PlateDetector,
                 ocr_reader: OCRReader, color_classifier: ColorClassifier,
                 make_model_classifier: MakeModelClassifier) -> None: ...
    def enqueue_frame(self, frame: np.ndarray) -> None: ...
    def run(self) -> None: ...
    def stop(self) -> None: ...
```

**Responsibilities**:
- Internal `queue.Queue(maxsize=5)`; drop oldest frame if full (keep pipeline real-time)
- Call `process_frame(frame)` → annotate → emit `annotated_frame_ready`
- On each detection with a plate: emit `detection_saved`
- On watchlist match from `AlertEngine`: emit `watchlist_hit`

---

### Component 6: `database/dynamodb_manager.py` — DynamoDBManager (replaces `database.py`)

**Purpose**: Sole database abstraction. Uses DynamoDB Local (endpoint `http://localhost:8000`) when offline, and AWS DynamoDB when online. No SQLite, no MongoDB anywhere.

**Interface**:
```python
class DynamoDBManager:
    def __init__(self, region: str = "us-east-1",
                 local_endpoint: str = "http://localhost:8000") -> None: ...
    def is_online(self) -> bool: ...
    def save_detection(self, data: dict) -> str: ...          # returns detection_id
    def get_recent_detections(self, limit: int = 100) -> list[dict]: ...
    def search_detections(self, query: str) -> list[dict]: ...
    def save_alert(self, detection_id: str, alert_type: str, message: str) -> str: ...
    def get_watchlist(self) -> list[dict]: ...
    def save_watchlist_entry(self, entry: dict) -> str: ...
    def delete_watchlist_entry(self, entry_id: str) -> None: ...
    def sync_to_cloud(self) -> tuple[int, int]: ...           # (synced_count, failed_count)
    def export_csv(self, file_path: str) -> bool: ...
    def ensure_tables_exist(self) -> None: ...
```

**Responsibilities**:
- On init: detect connectivity; configure `boto3.resource('dynamodb')` with local or cloud endpoint
- Every detection saved locally gets `synced = False`; `sync_to_cloud()` flips it to `True` after cloud write
- Watchlist stored in `Sentrix-watchlist` table; detections in `Sentrix-detections`; alerts in `Sentrix-alerts`
- All table creates are idempotent (catch `ResourceInUseException`)

---

### Component 7: `desktop/auth/login_window.py` — LoginWindow

**Purpose**: Modal login dialog. Authenticates via AWS Cognito `USER_PASSWORD_AUTH` flow and caches tokens in the OS keychain.

**Interface**:
```python
class LoginWindow(QDialog):
    login_successful = pyqtSignal(dict)   # emits AuthTokens dict

    def __init__(self) -> None: ...
    def attempt_login(self, username: str, password: str) -> None: ...
    def load_cached_session(self) -> dict | None: ...
    def save_session_to_keychain(self, tokens: dict) -> None: ...
```

**Responsibilities**:
- Use `amazon-cognito-identity-py` (`warrant` or `pycognito`) to call `initiate_auth`
- On success: store `IdToken`, `AccessToken`, `RefreshToken` via `keyring` library
- If offline and cached tokens not expired: allow offline login
- Show "Offline mode — no sync" banner in MainWindow after offline login

---

### Component 8: `alerts/alert_engine.py` — AlertEngine (adapted)

**Purpose**: Existing module adapted to add Watchlist matching. The existing blacklist/whitelist/repeated-vehicle logic is kept; a new `check_watchlist()` method is added.

**Extended Interface** (additions only):
```python
class AlertEngine:
    # ... existing methods unchanged ...
    def check_watchlist(self, detection_data: dict,
                        watchlist: list[dict]) -> dict | None: ...
    # Returns watchlist alert dict with keys: type="watchlist_hit", label, plate, color
```

**Responsibilities**:
- `check_watchlist` compares `detection_data['plate_number']` and `detection_data['color']` against each `WatchlistEntry`
- Match on plate (exact, case-insensitive) and optionally color (if color field is non-empty on entry)
- Return alert dict with `label` = user-defined label (e.g. "Dad's car")

---

### Component 9: `desktop/widgets/watchlist_dialog.py` — WatchlistDialog

**Purpose**: Dialog for managing watchlist entries (CRUD).

**Interface**:
```python
class WatchlistDialog(QDialog):
    def __init__(self, db: DynamoDBManager) -> None: ...
    def load_entries(self) -> None: ...
    def add_entry(self, plate: str, color: str, label: str) -> None: ...
    def remove_entry(self, entry_id: str) -> None: ...
```

**Responsibilities**:
- `QTableWidget` listing all watchlist entries with columns: Plate, Color, Label, Actions
- "Add" form: plate number (required), color (optional), label (required, e.g. "Dad's car")
- Writes directly to `DynamoDBManager.save_watchlist_entry()`
- `AlertEngine` is given the updated watchlist on every `DetectionThread` cycle via `db.get_watchlist()`

---

## Data Models

### Detection Record (`Sentrix-detections` DynamoDB table)

```python
class DetectionRecord(TypedDict):
    detection_id: str        # PK (UUID4, HASH key)
    timestamp: str           # ISO-8601, RANGE key
    plate_number: str | None
    plate_confidence: float  # 0.0 – 1.0
    vehicle_type: str        # "car" | "motorcycle" | "bus" | "truck"
    color: str | None
    make: str | None
    model: str | None
    vehicle_confidence: float
    camera_source: str       # "webcam:0" | "rtsp://..." | "file:/path"
    bbox: list[int]          # [x1, y1, x2, y2]
    thumbnail_b64: str | None  # base64 JPEG crop (optional, for PWA companion)
    synced: bool             # False until written to cloud
    session_id: str          # Cognito sub (user ID)
```

**DynamoDB Schema**:
- Partition key: `detection_id` (S)
- Sort key: `timestamp` (S)
- GSI: `PlateIndex` on `plate_number` (S) + `timestamp` (S) for plate searches
- GSI: `SyncIndex` on `synced` (S — stored as "0"/"1") for efficient sync queries

---

### Watchlist Entry (`Sentrix-watchlist` DynamoDB table)

```python
class WatchlistEntry(TypedDict):
    entry_id: str      # PK (UUID4)
    plate_number: str  # exact plate to match (uppercased)
    color: str         # "" means "any color"
    label: str         # user-defined label, e.g. "Dad's car"
    created_at: str    # ISO-8601
    session_id: str    # owner (Cognito sub)
```

**Validation Rules**:
- `plate_number` must be non-empty, 2–12 characters, alphanumeric
- `label` must be non-empty, max 50 characters
- `color` may be empty string (means match any color)

---

### Alert Record (`Sentrix-alerts` DynamoDB table)

```python
class AlertRecord(TypedDict):
    alert_id: str        # PK (UUID4)
    timestamp: str       # RANGE key
    detection_id: str    # FK to detection record
    alert_type: str      # "watchlist_hit" | "blacklisted_vehicle" | "repeated_vehicle" | ...
    severity: str        # "low" | "medium" | "high"
    message: str
    label: str | None    # watchlist label if type=watchlist_hit
    is_resolved: bool
    session_id: str
    synced: bool
```

---

### Auth Tokens (in-memory + OS keychain)

```python
class AuthTokens(TypedDict):
    id_token: str
    access_token: str
    refresh_token: str
    expires_at: float   # Unix timestamp
    username: str
    sub: str            # Cognito user UUID (used as session_id)
    offline: bool       # True if logged in from cached tokens
```

---

### AppSettings (persisted in `~/.Sentrix/settings.json`)

```python
class AppSettings(TypedDict):
    camera_source: str          # "0" | "rtsp://..." | "/path/to/video.mp4"
    resolution: tuple[int, int]  # (1280, 720)
    fps_limit: int               # 30
    confidence_threshold: float  # 0.5
    ocr_enabled: bool
    color_detection_enabled: bool
    make_model_enabled: bool
    dynamodb_local_port: int     # 8000
    aws_region: str              # "us-east-1"
    cognito_user_pool_id: str
    cognito_client_id: str
    sync_interval_seconds: int   # 60
    overlay_mode: str            # "boxes" | "minimal" | "off"
```

---

## Algorithmic Pseudocode

### Main Detection Pipeline — `DetectionThread.process_frame()`

```pascal
ALGORITHM process_frame(frame)
INPUT:  frame: np.ndarray (BGR, from CaptureThread)
OUTPUT: annotated_frame: np.ndarray, detections: list[DetectionRecord]

PRECONDITIONS:
  frame is not None AND frame.size > 0
  vehicle_detector, plate_detector, ocr_reader are initialised
  db is connected (local or cloud)

POSTCONDITIONS:
  annotated_frame has bounding boxes + labels drawn on it
  FOR EACH vehicle with a detected plate:
    a DetectionRecord exists in the DB with synced = False
  FOR EACH watchlist match:
    watchlist_hit signal is emitted exactly once

BEGIN
  vehicles ← vehicle_detector.detect_vehicles(frame)  // YOLOv8 inference

  detections ← []
  annotated ← frame.copy()

  FOR EACH vehicle IN vehicles DO
    // LOOP INVARIANT: all previously processed vehicles have been saved to DB
    x1, y1, x2, y2, conf, vtype ← vehicle
    crop ← frame[y1:y2, x1:x2]

    IF crop.size = 0 THEN CONTINUE END IF

    record ← new DetectionRecord(
      vehicle_type = vtype,
      vehicle_confidence = conf,
      timestamp = now().isoformat(),
      camera_source = self.camera_source,
      bbox = [x1, y1, x2, y2],
      synced = False
    )

    plate_region ← plate_detector.detect_plate(crop)

    IF plate_region IS NOT NULL THEN
      processed ← image_processor.enhance_plate_image(plate_region)
      plate_text, plate_conf ← ocr_reader.extract_with_confidence(processed)
      record.plate_number ← plate_text
      record.plate_confidence ← plate_conf

      IF color_detection_enabled THEN
        record.color ← color_classifier.predict_color(crop)
      END IF

      IF make_model_enabled THEN
        record.make, record.model ← make_model_classifier.predict_make_model(crop)
      END IF

      detection_id ← db.save_detection(record)
      record.detection_id ← detection_id

      // Watchlist check
      watchlist ← db.get_watchlist()
      hit ← alert_engine.check_watchlist(record, watchlist)
      IF hit IS NOT NULL THEN
        emit watchlist_hit(hit)
      END IF

      // Existing alert rules (blacklist, repeated, etc.)
      legacy_alert ← alert_engine.check_alerts(record)
      IF legacy_alert IS NOT NULL THEN
        db.save_alert(detection_id, legacy_alert.type, legacy_alert.message)
      END IF

      emit detection_saved(record)
    END IF

    annotated ← draw_overlay(annotated, record)
    detections.append(record)
  END FOR

  ASSERT annotated.shape = frame.shape
  emit annotated_frame_ready(annotated)
  RETURN annotated, detections
END
```

---

### DynamoDB Manager — Mode Detection & Save

```pascal
ALGORITHM DynamoDBManager.save_detection(data)
INPUT:  data: DetectionRecord dict
OUTPUT: detection_id: str

PRECONDITIONS:
  data contains at least detection_id=None (to be assigned), timestamp, vehicle_type
  DynamoDB Local is running on local_endpoint OR cloud is reachable

POSTCONDITIONS:
  Record is saved to the active endpoint (local or cloud)
  Record has synced = False when saved locally
  Returns the assigned detection_id

BEGIN
  data.detection_id ← str(uuid4())
  data.synced ← False

  IF self.is_online() THEN
    target ← self.cloud_table
    data.synced ← True   // written directly to cloud, no need to re-sync
  ELSE
    target ← self.local_table
    data.synced ← False
  END IF

  target.put_item(Item = serialize(data))
  RETURN data.detection_id
END

ALGORITHM DynamoDBManager.sync_to_cloud()
OUTPUT: (synced_count, failed_count): tuple[int, int]

PRECONDITIONS:
  is_online() = True
  DynamoDB Local is running

POSTCONDITIONS:
  All records with synced=False in local table are written to cloud table
  Those records are updated to synced=True in local table

BEGIN
  unsynced ← local_table.scan(FilterExpression = Attr('synced').eq(False))
  synced_count ← 0
  failed_count ← 0

  // Batch in groups of 25 (DynamoDB BatchWrite limit)
  FOR EACH batch OF 25 items IN unsynced DO
    TRY
      cloud_table.batch_write_item(batch)
      FOR EACH item IN batch DO
        local_table.update_item(
          Key = {detection_id: item.detection_id, timestamp: item.timestamp},
          UpdateExpression = "SET synced = :t",
          ExpressionAttributeValues = {":t": True}
        )
      END FOR
      synced_count ← synced_count + len(batch)
    CATCH ClientError AS e
      failed_count ← failed_count + len(batch)
      log_error(e)
    END TRY
  END FOR

  RETURN (synced_count, failed_count)
END
```

---

### Watchlist Matching — `AlertEngine.check_watchlist()`

```pascal
ALGORITHM check_watchlist(detection_data, watchlist)
INPUT:  detection_data: dict with plate_number, color
        watchlist: list[WatchlistEntry]
OUTPUT: alert: dict | None

PRECONDITIONS:
  detection_data.plate_number is not None and not empty
  watchlist may be empty (returns None immediately)

POSTCONDITIONS:
  If any WatchlistEntry matches plate (case-insensitive) AND
    (entry.color is empty OR entry.color == detection_data.color):
    returns alert dict with type="watchlist_hit", label, plate, color
  Otherwise returns None

BEGIN
  plate ← detection_data.plate_number.upper().strip()

  IF plate = "" THEN RETURN None END IF
  IF watchlist is empty THEN RETURN None END IF

  FOR EACH entry IN watchlist DO
    // LOOP INVARIANT: no match found in previously checked entries
    entry_plate ← entry.plate_number.upper().strip()

    IF plate = entry_plate THEN
      color_match ← (entry.color = "" OR
                      entry.color.lower() = detection_data.color.lower())

      IF color_match THEN
        RETURN {
          type: "watchlist_hit",
          severity: "high",
          label: entry.label,
          plate: plate,
          color: detection_data.color,
          message: entry.label + " has arrived! Plate: " + plate,
          timestamp: now().isoformat(),
          detection_data: detection_data
        }
      END IF
    END IF
  END FOR

  RETURN None
END
```

---

### Cognito Authentication — `LoginWindow.attempt_login()`

```pascal
ALGORITHM attempt_login(username, password)
INPUT:  username: str, password: str
OUTPUT: emits login_successful(tokens) OR displays error

PRECONDITIONS:
  cognito_user_pool_id and cognito_client_id are configured in AppSettings
  username and password are non-empty

POSTCONDITIONS:
  On success: tokens stored in OS keychain, login_successful signal emitted
  On failure: error message displayed, no signal emitted

BEGIN
  TRY
    client ← boto3.client('cognito-idp', region_name = aws_region)
    response ← client.initiate_auth(
      AuthFlow = 'USER_PASSWORD_AUTH',
      AuthParameters = {USERNAME: username, PASSWORD: password},
      ClientId = cognito_client_id
    )
    result ← response.AuthenticationResult
    tokens ← AuthTokens(
      id_token = result.IdToken,
      access_token = result.AccessToken,
      refresh_token = result.RefreshToken,
      expires_at = now() + result.ExpiresIn,
      username = username,
      sub = decode_jwt_sub(result.IdToken),
      offline = False
    )
    save_session_to_keychain(tokens)
    emit login_successful(tokens)

  CATCH NotAuthorizedException
    show_error("Invalid username or password")
  CATCH UserNotFoundException
    show_error("User not found")
  CATCH EndpointConnectionError
    // Offline path
    cached ← load_cached_session()
    IF cached IS NOT NULL AND cached.expires_at > now() THEN
      cached.offline ← True
      emit login_successful(cached)
    ELSE
      show_error("No internet and no valid cached session. Please connect and try again.")
    END IF
  END TRY
END
```

---

## Key Functions with Formal Specifications

### `DetectionThread.enqueue_frame(frame)`

```python
def enqueue_frame(self, frame: np.ndarray) -> None:
    """Adds a frame to the internal processing queue.
    Drops the oldest frame if the queue is full."""
```

**Preconditions**:
- `frame` is a non-None `np.ndarray` with shape `(H, W, 3)`
- `self._running` is `True`

**Postconditions**:
- `self._queue.qsize() <= self._queue.maxsize` (queue never overflows)
- If queue was full, the oldest item was silently discarded before putting the new one
- No blocking; returns immediately

**Loop Invariants**: N/A (no loop)

---

### `VideoPane.update_frame(annotated_frame)`

```python
def update_frame(self, annotated_frame: np.ndarray) -> None:
    """Converts an OpenCV BGR ndarray to a QPixmap and displays it."""
```

**Preconditions**:
- `annotated_frame` is a valid `np.ndarray` with dtype `uint8` and 3 channels
- Called from the Qt main thread (via a queued signal connection)

**Postconditions**:
- The QLabel displays the new frame
- The displayed image is scaled to fit the widget while preserving aspect ratio
- No copies of the raw ndarray are retained after this call (GC-friendly)

**Loop Invariants**: N/A

---

### `DynamoDBManager.ensure_tables_exist()`

```python
def ensure_tables_exist(self) -> None:
    """Creates all required DynamoDB tables if they do not already exist."""
```

**Preconditions**:
- `boto3` resource is configured pointing to local or cloud endpoint
- Caller has `dynamodb:CreateTable` permission (or DynamoDB Local is in use)

**Postconditions**:
- Tables `Sentrix-detections`, `Sentrix-watchlist`, `Sentrix-alerts` exist on the active endpoint
- If tables already exist (`ResourceInUseException`), the call is a no-op — existing data is preserved
- GSIs `PlateIndex` and `SyncIndex` exist on `Sentrix-detections`

**Loop Invariants**: N/A

---

### `DynamoDBManager.is_online()`

```python
def is_online(self) -> bool:
    """Returns True if the machine has internet access to reach AWS."""
```

**Preconditions**: None (always safe to call)

**Postconditions**:
- Returns `True` iff a TCP connection to `dynamodb.<region>.amazonaws.com:443` can be established within 1 second
- Does not raise exceptions; returns `False` on any network error
- The result may be cached for up to 5 seconds to avoid spamming DNS

---

### `AlertEngine.check_watchlist(detection_data, watchlist)`

(See full pseudocode above)

**Preconditions**:
- `detection_data['plate_number']` is a non-None, non-empty string
- `watchlist` is a (possibly empty) list of `WatchlistEntry` dicts

**Postconditions**:
- Returns at most one alert (first matching entry wins)
- The returned alert dict has keys: `type`, `severity`, `label`, `plate`, `color`, `message`, `timestamp`, `detection_data`
- No mutation of `watchlist` or `detection_data`

**Loop Invariant**: At the start of each iteration, no entry processed so far has produced a match

---

### `CaptureThread.run()`

```python
def run(self) -> None:
    """Main loop: read frames and emit frame_ready signal."""
```

**Preconditions**:
- Camera/video source is initialised and opened
- `self._stop_event` is clear (not set)

**Postconditions**:
- Emits `frame_ready(frame)` for each successfully read frame
- On `cv2.VideoCapture.read()` failure: attempts reconnect up to 3 times with 1 s delay; emits `error_occurred` if all attempts fail
- On `self._stop_event.set()`: exits the loop cleanly, releases camera

**Loop Invariant**: `self._cap.isOpened()` is `True` at the start of each iteration or a reconnect attempt is in progress

---

## Example Usage

### Starting the application

```python
# main.py — entry point replacing app.py
import sys
from PyQt6.QtWidgets import QApplication
from desktop.app import SentrixApp

def main():
    app = QApplication(sys.argv)
    app.setApplicationName("Sentrix")
    app.setOrganizationName("Sentrix")

    Sentrix = SentrixApp(app)
    Sentrix.start()          # shows LoginWindow, then MainWindow

    sys.exit(app.exec())

if __name__ == "__main__":
    main()
```

---

### Adding a watchlist entry programmatically

```python
# From WatchlistDialog._on_add_clicked()
entry = {
    "plate_number": "MH12AB1234",
    "color": "white",           # empty string = any color
    "label": "Dad's car",
    "created_at": datetime.now().isoformat(),
    "session_id": auth_tokens["sub"],
}
entry_id = db.save_watchlist_entry(entry)
# Next detection cycle will pick this up automatically
```

---

### Handling a watchlist hit notification

```python
# In MainWindow
def on_watchlist_hit(self, alert: dict) -> None:
    label = alert["label"]         # "Dad's car"
    plate = alert["plate"]         # "MH12AB1234"
    self.tray_icon.showMessage(
        "Sentrix — Vehicle Detected",
        f"{label} has arrived!  Plate: {plate}",
        QSystemTrayIcon.MessageIcon.Information,
        duration_msecs=5000
    )
    self.data_pane.highlight_row(plate, color="red")
```

---

### Manual sync trigger from Settings dialog

```python
# SettingsDialog._on_sync_now_clicked()
def trigger_sync(self) -> None:
    if not self.db.is_online():
        QMessageBox.warning(self, "Offline", "No internet connection.")
        return
    synced, failed = self.db.sync_to_cloud()
    QMessageBox.information(
        self, "Sync Complete",
        f"Synced {synced} records. Failed: {failed}."
    )
```

---

### Replacing Flask video stream with PyQt6 frame pipeline

```python
# Old Flask pattern (retired):
# @app.route('/video_feed')
# def video_feed():
#     return Response(Sentrix_system.get_video_stream(), ...)

# New PyQt6 pattern:
class CaptureThread(QThread):
    frame_ready = pyqtSignal(np.ndarray)

    def run(self) -> None:
        while not self._stop_event.is_set():
            frame = self.camera.get_frame()
            if frame is not None:
                self.frame_ready.emit(frame)       # → DetectionThread.enqueue_frame
            time.sleep(1 / self.fps_limit)

# VideoPane receives annotated frames:
detection_thread.annotated_frame_ready.connect(video_pane.update_frame)  # queued, thread-safe
```

---

## Error Handling

### Scenario 1: Camera Disconnection

**Condition**: `cv2.VideoCapture.read()` returns `False` mid-session.

**Response**: `CaptureThread` emits `error_occurred("Camera disconnected")`. `MainWindow` shows an inline banner in `VideoPane` ("Camera lost — retrying…") and calls `CaptureThread.reconnect()` up to 3 times with 1 s delay each.

**Recovery**: If reconnect succeeds, the banner clears and the feed resumes. If all 3 attempts fail, the feed stops and an error dialog prompts the user to select a new source.

---

### Scenario 2: DynamoDB Local Not Running

**Condition**: `boto3` call to local endpoint raises `EndpointConnectionError` during `ensure_tables_exist()`.

**Response**: App shows a modal warning: "DynamoDB Local is not running on port {port}. Detections will not be saved until it is started." Surveillance can still run (detections shown in UI) but nothing is persisted.

**Recovery**: `DynamoDBManager` retries the connection every 30 s in a `QTimer`. When it succeeds, the warning clears and saving resumes. Any detections accumulated in a short-lived in-memory buffer (max 100) during the outage are flushed.

---

### Scenario 3: Cognito Auth Token Expiry

**Condition**: `AccessToken` has expired; a call to a protected AWS API returns `ExpiredTokenException`.

**Response**: `LoginWindow.refresh_session()` is called automatically using the `RefreshToken`. If refresh succeeds, the new tokens replace the cached ones silently.

**Recovery**: If refresh fails (e.g., user was logged out from Cognito), app emits a `session_expired` signal → `MainWindow` hides itself → `LoginWindow` is shown again.

---

### Scenario 4: AI Model Load Failure

**Condition**: YOLOv8 model file is missing or corrupted on startup.

**Response**: `VehicleDetector.__init__()` catches the exception and attempts to download `yolov8n.pt` via `ultralytics` auto-download. A progress dialog is shown.

**Recovery**: If download fails (offline), the app falls back to a "raw feed mode" where frames are displayed without detection overlays, and a banner warns the user. Full detection resumes when the model is available.

---

### Scenario 5: OCR Extraction Failure

**Condition**: `easyocr.readtext()` raises an exception or returns an empty result.

**Response**: `DetectionThread` catches the exception, logs it, sets `plate_number = None` and `plate_confidence = 0.0` in the record, and continues processing other vehicles.

**Recovery**: Detection is still saved with vehicle type and color (if available). The record is flagged visually in `DataPane` with an italic "No plate" cell.

---

## Testing Strategy

### Unit Testing Approach

Each module is independently testable with mocked dependencies.

Key unit tests:
- `AlertEngine.check_watchlist()`: test exact match, case-insensitive, color mismatch, empty watchlist, empty plate
- `DynamoDBManager.sync_to_cloud()`: mock boto3 resource; assert unsynced records are batched correctly
- `DynamoDBManager.is_online()`: mock socket connection; assert True/False returns
- `LoginWindow.load_cached_session()`: mock `keyring`; assert expired token returns None
- `VideoPane.update_frame()`: provide a known ndarray; assert QLabel pixmap is not null

Framework: **pytest** with `pytest-qt` for PyQt6 widget tests and `moto` for DynamoDB mocking.

---

### Property-Based Testing Approach

**Property Test Library**: `hypothesis`

Properties to test:

1. **Watchlist matching consistency**: For any non-empty plate string `p` and any watchlist containing exactly one entry with that plate, `check_watchlist` must always return a non-None alert. Conversely, for any plate not in the watchlist, it must always return None.

2. **Detection record serialisation round-trip**: For any `DetectionRecord` dict `d` that is saved to DynamoDB Local and then retrieved, the retrieved dict must equal `d` (modulo DynamoDB type coercions — floats stored as Decimal).

3. **Queue size invariant**: For any sequence of `enqueue_frame` calls with `maxsize=5`, the queue size must never exceed 5 regardless of the number of calls.

4. **Sync idempotency**: Running `sync_to_cloud()` twice on the same dataset must produce the same cloud state (second run syncs 0 records since all are already marked `synced=True`).

---

### Integration Testing Approach

- **DB + Detection pipeline**: Spin up DynamoDB Local in a test fixture; run `DetectionThread.process_frame()` with a static test image containing a known plate; assert the detection record is saved with correct plate number.
- **Cognito mock**: Use `moto` to mock Cognito; test full login → token storage → refresh flow.
- **Offline sync**: Save 10 detections to DynamoDB Local with `synced=False`; call `sync_to_cloud()` with a mock cloud table; assert all 10 are marked `synced=True`.

---

## Performance Considerations

- **Frame pipeline latency**: `CaptureThread` → `DetectionThread` uses a `maxsize=5` queue with frame-drop to keep latency under 2 frames. YOLOv8n on CPU achieves ~10–15 FPS on a mid-range laptop; on GPU ~30+ FPS.
- **GUI thread isolation**: All OpenCV and AI work happens in `DetectionThread` (QThread). `VideoPane.update_frame()` is connected via `Qt.ConnectionType.QueuedConnection` so it never blocks the event loop.
- **DynamoDB Local throughput**: Local writes are synchronous within `DetectionThread`. For high-FPS scenarios, consider batching writes every N frames instead of every detection.
- **OCR cost**: EasyOCR is the slowest step (~80–200 ms/plate on CPU). Running OCR only when a plate region is detected (not every frame) keeps overall pipeline throughput acceptable.
- **Memory**: `DataPane` caps in-memory rows at 500. Thumbnails are stored as base64 only when cloud sync is enabled.

---

## Security Considerations

- **AWS credentials**: Never hardcoded. Retrieved from `~/.aws/credentials` or environment variables via the standard boto3 credential chain.
- **Cognito tokens**: Stored in the OS keychain (`keyring` library) — never in plaintext files.
- **DynamoDB Local**: Runs on `localhost` only. Port is not exposed to the network.
- **Input validation**: Watchlist plate numbers sanitised (alphanumeric only, max 12 chars) before storage to prevent injection patterns.
- **No web server**: The desktop app does not open any HTTP ports, eliminating the entire web attack surface of the old Flask app.
- **Session expiry**: `AccessToken` TTL respected; `RefreshToken` rotation enabled in Cognito.

---

## Dependencies

| Package | Purpose | Replaces |
|---|---|---|
| `PyQt6` | Native desktop GUI | Flask + Jinja2 + HTML/CSS/JS |
| `opencv-python` | Video capture, frame annotation | unchanged |
| `ultralytics` | YOLOv8 vehicle + plate detection | unchanged |
| `easyocr` | License plate OCR | unchanged |
| `boto3` | DynamoDB + Cognito | unchanged (botocore already present) |
| `pycognito` or `warrant` | Cognito SRP auth helper | new |
| `keyring` | OS keychain for token storage | new |
| `moto[dynamodb,cognitoidp]` | DynamoDB/Cognito mocking in tests | new (dev only) |
| `hypothesis` | Property-based testing | new (dev only) |
| `pytest-qt` | PyQt6 widget unit tests | new (dev only) |

**Removed dependencies** (no longer needed):
- `flask`, `flask-cors`, `jinja2`, `uvicorn`, `fastapi` — entire web stack retired
- `pymongo` — MongoDB removed per spec requirement
- `sqlite3` (stdlib) — SQLite removed per spec requirement
- `python-multipart` — no file upload endpoint

---

## Correctness Properties

*A property is a characteristic or behavior that should hold true across all valid executions of a system — essentially, a formal statement about what the system should do. Properties serve as the bridge between human-readable specifications and machine-verifiable correctness guarantees.*

---

### Property 1: Watchlist Matching Correctness

*For any* non-empty plate string `p` and any watchlist, `AlertEngine.check_watchlist()` SHALL return a non-None alert dict if and only if the watchlist contains an entry whose `plate_number` matches `p` case-insensitively AND whose `color` field is either empty or matches the detection color. The returned alert dict SHALL contain all required keys (`type`, `severity`, `label`, `plate`, `color`, `message`, `timestamp`, `detection_data`), and neither `watchlist` nor `detection_data` SHALL be mutated by the call.

**Validates: Requirements 8.5, 8.6, 8.7, 8.8, 8.9, 8.10**

---

### Property 2: Detection Record Save/Retrieve Round-Trip

*For any* valid `DetectionRecord` dict `d`, saving `d` to DynamoDB Local via `DynamoDBManager.save_detection()` and then retrieving it by `detection_id` SHALL return a dict that is equivalent to `d` (modulo DynamoDB type coercions such as floats stored as `Decimal`).

**Validates: Requirements 7.3, 7.9**

---

### Property 3: Detection Queue Size Invariant

*For any* sequence of `DetectionThread.enqueue_frame()` calls on a queue with `maxsize=5`, the queue size SHALL never exceed 5 regardless of the number of calls or the rate at which frames are consumed.

**Validates: Requirements 6.2**

---

### Property 4: Sync Idempotency

*For any* dataset of detection records already marked `synced=True` in DynamoDB Local, calling `DynamoDBManager.sync_to_cloud()` SHALL return `(0, 0)` — syncing zero records and producing zero failures — and the cloud table state SHALL remain unchanged.

**Validates: Requirements 7.6**

---

### Property 5: Sync Postcondition — All Unsynced Records Are Synced

*For any* dataset containing records with `synced=False` in DynamoDB Local, after `DynamoDBManager.sync_to_cloud()` completes successfully, every record that was batch-written to the cloud SHALL have `synced=True` in the local table. The returned `synced_count` SHALL equal the number of records that were successfully written.

**Validates: Requirements 7.5**

---

### Property 6: Local Save Always Marks synced=False

*For any* detection record saved via `DynamoDBManager.save_detection()` while `is_online()` returns `False`, the persisted record SHALL have `synced = False` in DynamoDB Local.

**Validates: Requirements 7.3**

---

### Property 7: Cognito Token Keychain Round-Trip

*For any* valid `AuthTokens` dict, saving the tokens to the OS keychain via `LoginWindow.save_session_to_keychain()` and then loading them via `LoginWindow.load_cached_session()` SHALL return a dict with equivalent `id_token`, `access_token`, `refresh_token`, `expires_at`, `username`, and `sub` values.

**Validates: Requirements 1.3, 1.4**

---

### Property 8: VideoPane Frame Rendering Preserves Aspect Ratio

*For any* valid BGR `np.ndarray` with shape `(H, W, 3)`, calling `VideoPane.update_frame()` SHALL display a `QPixmap` in the `QLabel` that preserves the original `W/H` aspect ratio (within rounding), and the displayed pixmap SHALL be non-null.

**Validates: Requirements 3.1, 3.2**

---

### Property 9: DataPane Table Invariants

*For any* sequence of `DataPane.append_detection()` calls, the following invariants SHALL hold simultaneously: (a) each row contains all required columns (Timestamp, Plate, Type, Color, Make/Model, Confidence); (b) the most recently appended row is always at index 0 (top); (c) the total number of rows in memory never exceeds 500; (d) rows corresponding to watchlist hits have a red background; (e) rows with plate confidence below threshold have a yellow background.

**Validates: Requirements 4.1, 4.2, 4.3, 4.4**

---

### Property 10: CSV Export Round-Trip

*For any* set of detection records returned by `DynamoDBManager.get_recent_detections()`, exporting to CSV via `DynamoDBManager.export_csv()` and then parsing the resulting file SHALL yield records with equivalent field values for all required CSV columns.

**Validates: Requirements 7.8**

---

### Property 11: Watchlist Entry Validation

*For any* string `p` used as a plate number input to `WatchlistDialog.add_entry()`, the entry SHALL be accepted if and only if `p` is non-empty, between 2 and 12 characters, and composed entirely of alphanumeric characters. *For any* string `l` used as a label, the entry SHALL be accepted if and only if `l` is non-empty and at most 50 characters long.

**Validates: Requirements 8.2, 8.3**

---

### Property 12: is_online() Never Raises

*For any* network state (connected, disconnected, DNS failure, timeout), `DynamoDBManager.is_online()` SHALL return a boolean value and SHALL NOT raise any exception.

**Validates: Requirements 7.7**

---

### Property 13: ensure_tables_exist() Idempotency

*For any* DynamoDB endpoint state where the required tables already exist, calling `DynamoDBManager.ensure_tables_exist()` SHALL complete without error, leave existing table data unchanged, and ensure all three tables (`Sentrix-detections`, `Sentrix-watchlist`, `Sentrix-alerts`) plus the required GSIs remain present.

**Validates: Requirements 7.2**

---

### Property 14: OCR Failure Graceful Degradation

*For any* frame where the OCR step raises an exception or returns an empty result, THE DetectionThread SHALL produce a `DetectionRecord` with `plate_number = None` and `plate_confidence = 0.0` and SHALL still emit `annotated_frame_ready` for that frame — the pipeline SHALL NOT be interrupted.

**Validates: Requirements 6.6, 11.9**
**Validates: Requirements 6.6, 11.9**
