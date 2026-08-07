# Requirements Document

## Introduction

Sentrix is being redesigned from a Flask web application into a native Python desktop application using PyQt6. The core AI detection pipeline (YOLOv8, EasyOCR, OpenCV) is preserved; only the presentation layer is replaced. The desktop app operates fully offline using DynamoDB Local and syncs to AWS DynamoDB when internet is available. AWS Cognito provides authentication. Key features include a two-pane main window (live camera feed + detections table), a Watchlist system that triggers desktop notifications for registered vehicles, CSV export, and a settings dialog. The Flask `app.py` and `dashboard/` directory are retired in favor of a new `desktop/` package.

## Glossary

- **App**: The Sentrix PyQt6 desktop application as a whole.
- **CaptureThread**: A `QThread` subclass that continuously reads frames from a camera or video source and emits them for processing.
- **DetectionThread**: A `QThread` subclass that consumes frames from a queue, runs the full AI pipeline, persists results, and emits signals to the UI.
- **VideoPane**: The left-pane `QWidget` that renders the annotated live camera feed.
- **DataPane**: The right-pane `QWidget` that displays a live-updating table of recent detections.
- **MainWindow**: The root `QMainWindow` that owns the two-pane layout, menu bar, toolbar, and system tray icon.
- **LoginWindow**: The modal `QDialog` that presents the Cognito login form and handles offline fallback.
- **DynamoDBManager**: The sole database abstraction layer, routing writes and reads to DynamoDB Local or AWS DynamoDB.
- **AlertEngine**: The existing alert module, extended with watchlist-matching logic.
- **WatchlistDialog**: The `QDialog` for CRUD management of watchlist entries.
- **SettingsDialog**: The `QDialog` for editing `AppSettings` and triggering manual sync.
- **DetectionRecord**: The DynamoDB item schema for a single vehicle detection event.
- **WatchlistEntry**: The DynamoDB item schema for a registered vehicle to watch for.
- **AlertRecord**: The DynamoDB item schema for a triggered alert event.
- **AuthTokens**: The in-memory and OS-keychain structure holding Cognito session tokens.
- **AppSettings**: The JSON-persisted application configuration stored at `~/.Sentrix/settings.json`.
- **DynamoDB Local**: The locally running DynamoDB-compatible server used for offline storage.
- **Cognito**: AWS Cognito, used for user authentication and session management.
- **SyncChecker**: A `QTimer`-driven component that periodically checks connectivity and triggers cloud synchronisation.
- **NotificationService**: The component responsible for showing `QSystemTrayIcon` desktop notifications.

---

## Requirements

### Requirement 1: Application Startup and Authentication

**User Story:** As a security operator, I want to authenticate before accessing the surveillance feed, so that only authorised users can view and manage detections.

#### Acceptance Criteria

1. WHEN the App starts, THE LoginWindow SHALL be displayed before the MainWindow is shown.
2. WHEN a user submits valid credentials while online, THE LoginWindow SHALL authenticate via the AWS Cognito `USER_PASSWORD_AUTH` flow and emit a `login_successful` signal with the resulting `AuthTokens`.
3. WHEN authentication succeeds, THE LoginWindow SHALL store the `IdToken`, `AccessToken`, and `RefreshToken` in the OS keychain using the `keyring` library.
4. WHEN the App is offline and a valid, non-expired cached session exists in the OS keychain, THE LoginWindow SHALL load those cached tokens, set `AuthTokens.offline = True`, and emit `login_successful`.
5. IF the App is offline AND no valid cached session exists, THEN THE LoginWindow SHALL display an error message indicating that an internet connection is required for first-time login.
6. IF the user provides incorrect credentials, THEN THE LoginWindow SHALL display an error message and SHALL NOT emit `login_successful`.
7. WHEN a user logs in with cached offline tokens, THE MainWindow SHALL display a persistent "Offline mode — no sync" status banner.

---

### Requirement 2: Main Window Layout and Navigation

**User Story:** As a security operator, I want a clear, two-pane desktop interface, so that I can simultaneously watch the live feed and review detections without switching screens.

#### Acceptance Criteria

1. WHEN the MainWindow is shown, THE MainWindow SHALL display a two-pane splitter layout with VideoPane occupying at least 60% of the window width on the left and DataPane on the right.
2. THE MainWindow SHALL provide a `QMenuBar` with at minimum: File → Source (webcam / RTSP / file), Tools → Watchlist, Tools → Settings, and Help menus.
3. THE MainWindow SHALL create and maintain a `QSystemTrayIcon` for displaying watchlist hit notifications.
4. WHEN the user selects a camera source via the File → Source menu, THE MainWindow SHALL start the `CaptureThread` and `DetectionThread` with the chosen source.
5. WHEN the user stops the feed, THE MainWindow SHALL stop both `CaptureThread` and `DetectionThread` and release the camera resource.
6. WHEN a `watchlist_hit` signal is received, THE MainWindow SHALL invoke `QSystemTrayIcon.showMessage()` with the vehicle label and plate number.
7. WHEN the online/offline connectivity status changes, THE MainWindow SHALL update the status bar icon to reflect the current state.
8. WHEN the application window is closed, THE MainWindow SHALL stop all running threads and release all resources before exiting.

---

### Requirement 3: Live Video Feed Display

**User Story:** As a security operator, I want to see a live annotated camera feed, so that I can visually verify detected vehicles in real time.

#### Acceptance Criteria

1. WHEN `VideoPane.update_frame()` is called with a valid BGR `np.ndarray`, THE VideoPane SHALL convert it to a `QPixmap` and display it in a `QLabel`.
2. WHEN displaying a frame, THE VideoPane SHALL scale the image to fit the widget dimensions while preserving the original aspect ratio.
3. WHEN no camera feed is active, THE VideoPane SHALL display a placeholder message (e.g., "No feed").
4. WHILE a feed is active, THE VideoPane SHALL overlay an FPS counter and connection status text on the displayed frame.
5. THE VideoPane SHALL render frames via Qt's queued signal mechanism so that frame rendering does not block the GUI thread.

---

### Requirement 4: Detections Data Table

**User Story:** As a security operator, I want a live table of recent detections with search and export capabilities, so that I can quickly review, filter, and analyse captured vehicle data.

#### Acceptance Criteria

1. WHEN `DataPane.append_detection()` is called, THE DataPane SHALL add a new row at the top of the `QTableWidget` containing: Timestamp, Plate, Type, Color, Make/Model, and Confidence.
2. WHILE the detection count in memory exceeds 500 rows, THE DataPane SHALL remove the oldest rows so that at most 500 rows are held in memory at any time.
3. WHEN a detection row corresponds to a watchlist hit, THE DataPane SHALL render that row with a red background.
4. WHEN a detection row has a plate confidence below the configured threshold, THE DataPane SHALL render that row with a yellow background.
5. WHEN a detection has no recognised plate, THE DataPane SHALL display an italic "No plate" cell in the Plate column.
6. WHEN the user enters text in the filter bar, THE DataPane SHALL show only rows whose Plate column contains the filter text.
7. WHEN the user clicks "Export CSV", THE DataPane SHALL call `DynamoDBManager.export_csv()` and save all current detections to a user-selected file path.

---

### Requirement 5: Camera Capture Thread

**User Story:** As a security operator, I want the application to read from webcams, RTSP streams, and video files, so that I can monitor any camera source available on site.

#### Acceptance Criteria

1. THE CaptureThread SHALL accept a webcam index (integer), an RTSP URL (string), or a local video file path (string) as its camera source.
2. WHEN running, THE CaptureThread SHALL emit a `frame_ready` signal for each successfully read frame.
3. WHILE running, THE CaptureThread SHALL throttle frame emission to at most `fps_limit` frames per second using a per-frame sleep.
4. IF `cv2.VideoCapture.read()` returns `False`, THEN THE CaptureThread SHALL emit `error_occurred` and attempt to reconnect to the source up to 3 times with a 1-second delay between attempts.
5. IF all 3 reconnect attempts fail, THEN THE CaptureThread SHALL stop and emit a final `error_occurred` signal indicating that the feed could not be restored.
6. WHEN `CaptureThread.stop()` is called, THE CaptureThread SHALL exit its run loop cleanly and release the camera resource.

---

### Requirement 6: AI Detection Pipeline Thread

**User Story:** As a security operator, I want vehicle detection, plate reading, color classification, and alerts to run automatically on every frame, so that I don't have to trigger analysis manually.

#### Acceptance Criteria

1. WHEN a frame is enqueued, THE DetectionThread SHALL run the following pipeline in order: vehicle detection (YOLOv8), plate detection (OpenCV), OCR (EasyOCR), color classification, make/model classification, alert checking, and database save.
2. THE DetectionThread SHALL maintain an internal `queue.Queue` with `maxsize=5`; WHEN the queue is full, THE DetectionThread SHALL drop the oldest frame before enqueuing the new one.
3. WHEN the pipeline produces an annotated frame, THE DetectionThread SHALL emit the `annotated_frame_ready` signal with the annotated `np.ndarray`.
4. WHEN a detection with a non-null plate number is saved, THE DetectionThread SHALL emit the `detection_saved` signal with the `DetectionRecord` dict.
5. WHEN the `AlertEngine` returns a watchlist match, THE DetectionThread SHALL emit the `watchlist_hit` signal with the alert dict.
6. IF the OCR step raises an exception or returns an empty result, THEN THE DetectionThread SHALL set `plate_number = None` and `plate_confidence = 0.0` in the record and continue processing.
7. WHEN `DetectionThread.stop()` is called, THE DetectionThread SHALL finish processing the current frame and then exit its run loop cleanly.

---

### Requirement 7: Database Management (DynamoDB)

**User Story:** As a security operator, I want all detections stored locally even without internet, and automatically synced to the cloud when connectivity is restored, so that no data is lost during offline operation.

#### Acceptance Criteria

1. WHEN `DynamoDBManager` is initialised, THE DynamoDBManager SHALL check connectivity and configure `boto3` to target DynamoDB Local (`http://localhost:<port>`) when offline or AWS DynamoDB when online.
2. WHEN `ensure_tables_exist()` is called, THE DynamoDBManager SHALL create the `Sentrix-detections`, `Sentrix-watchlist`, and `Sentrix-alerts` tables if they do not exist, and SHALL treat `ResourceInUseException` as a no-op.
3. WHEN a detection is saved while offline, THE DynamoDBManager SHALL write the record to DynamoDB Local with `synced = False`.
4. WHEN a detection is saved while online, THE DynamoDBManager SHALL write the record directly to AWS DynamoDB and set `synced = True`.
5. WHEN `sync_to_cloud()` is called, THE DynamoDBManager SHALL scan DynamoDB Local for all records with `synced = False`, write them to AWS DynamoDB in batches of 25, and update each successfully written record to `synced = True`.
6. WHEN `sync_to_cloud()` is called a second time on the same dataset, THE DynamoDBManager SHALL sync 0 additional records (idempotent behaviour).
7. WHEN `is_online()` is called, THE DynamoDBManager SHALL return `True` if a TCP connection to the AWS DynamoDB regional endpoint can be established within 1 second, and `False` otherwise, without raising an exception.
8. WHEN `export_csv()` is called with a file path, THE DynamoDBManager SHALL write all detection records to the specified CSV file and return `True` on success.
9. THE DynamoDBManager SHALL assign a UUID4 `detection_id` to each detection record before saving it.

---

### Requirement 8: Watchlist Management and Matching

**User Story:** As a security operator, I want to register specific vehicles on a watchlist and receive instant desktop notifications when they are detected, so that I can respond immediately to priority vehicles.

#### Acceptance Criteria

1. THE WatchlistDialog SHALL display all existing watchlist entries in a table with columns: Plate, Color, Label, and an Actions column.
2. WHEN the user submits an entry with a valid plate number (2–12 alphanumeric characters) and a valid label (1–50 characters), THE WatchlistDialog SHALL call `DynamoDBManager.save_watchlist_entry()` and reload the table.
3. IF the user submits an entry with an empty plate number, a plate exceeding 12 characters, an empty label, or a label exceeding 50 characters, THEN THE WatchlistDialog SHALL reject the submission and display a validation error.
4. WHEN the user clicks the delete action for an entry, THE WatchlistDialog SHALL call `DynamoDBManager.delete_watchlist_entry()` with the corresponding `entry_id`.
5. WHEN `AlertEngine.check_watchlist()` is called with a detection that has a plate matching a watchlist entry (case-insensitive), THE AlertEngine SHALL return a watchlist alert dict with keys: `type`, `severity`, `label`, `plate`, `color`, `message`, `timestamp`, and `detection_data`.
6. WHEN `AlertEngine.check_watchlist()` is called with a detection whose plate does not match any watchlist entry, THE AlertEngine SHALL return `None`.
7. WHEN a watchlist entry has a non-empty color field, THE AlertEngine SHALL only return a match if the detection color also matches that entry's color.
8. WHEN a watchlist entry has an empty color field, THE AlertEngine SHALL match on plate number alone, regardless of the detected vehicle's color.
9. THE AlertEngine SHALL NOT mutate the `watchlist` list or the `detection_data` dict passed to `check_watchlist()`.
10. WHEN `AlertEngine.check_watchlist()` is called with an empty plate number or an empty watchlist, THE AlertEngine SHALL return `None` immediately.

---

### Requirement 9: Settings Management

**User Story:** As a security operator, I want to configure camera sources, detection thresholds, and cloud settings, so that I can tune the system to my environment.

#### Acceptance Criteria

1. THE App SHALL persist `AppSettings` to `~/.Sentrix/settings.json` as a JSON file.
2. WHEN the App starts, THE App SHALL load `AppSettings` from `~/.Sentrix/settings.json` if the file exists, or use default values otherwise.
3. WHEN the user saves settings in the SettingsDialog, THE SettingsDialog SHALL write the updated `AppSettings` to `~/.Sentrix/settings.json` immediately.
4. WHEN the user clicks "Sync Now" in the SettingsDialog and the App is online, THE SettingsDialog SHALL call `DynamoDBManager.sync_to_cloud()` and display a dialog showing the count of synced and failed records.
5. IF the user clicks "Sync Now" while offline, THEN THE SettingsDialog SHALL display a warning dialog indicating that no internet connection is available.
6. THE SettingsDialog SHALL expose controls for at minimum: camera source, resolution, FPS limit, confidence threshold, OCR enabled/disabled, color detection enabled/disabled, make/model detection enabled/disabled, DynamoDB Local port, AWS region, Cognito user pool ID, Cognito client ID, sync interval, and overlay mode.

---

### Requirement 10: Offline-to-Online Synchronisation

**User Story:** As a security operator, I want detections captured while offline to be automatically uploaded to the cloud when connectivity is restored, so that the cloud database stays complete without manual intervention.

#### Acceptance Criteria

1. THE SyncChecker SHALL use a `QTimer` to check internet connectivity at the configured `sync_interval_seconds` interval (default: 60 seconds).
2. WHEN connectivity is detected after a period of being offline, THE SyncChecker SHALL trigger `DynamoDBManager.sync_to_cloud()` automatically.
3. WHEN `sync_to_cloud()` completes, THE DynamoDBManager SHALL return a tuple `(synced_count, failed_count)` indicating the number of records successfully synced and the number that failed.
4. WHEN online status changes, THE SyncChecker SHALL emit a `status_changed` signal with the current boolean online state.

---

### Requirement 11: Error Handling and Resilience

**User Story:** As a security operator, I want the application to handle hardware and connectivity failures gracefully, so that surveillance continues or recovers with minimal interruption.

#### Acceptance Criteria

1. WHEN the camera disconnects mid-session, THE CaptureThread SHALL emit `error_occurred` and THE MainWindow SHALL display an inline banner in the VideoPane reading "Camera lost — retrying…" while reconnect attempts are in progress.
2. IF all 3 camera reconnect attempts fail, THEN THE MainWindow SHALL stop the feed and display an error dialog prompting the user to select a new source.
3. WHEN DynamoDB Local is not reachable during `ensure_tables_exist()`, THE App SHALL display a modal warning and THE DynamoDBManager SHALL retry the connection every 30 seconds via a `QTimer`.
4. WHILE DynamoDB Local is unreachable, THE DynamoDBManager SHALL buffer up to 100 in-memory detections and flush them to DynamoDB Local once the connection is restored.
5. WHEN an `AccessToken` expires and a protected AWS API returns `ExpiredTokenException`, THE App SHALL automatically call `LoginWindow.refresh_session()` using the cached `RefreshToken`.
6. IF the token refresh fails (e.g., session revoked in Cognito), THEN THE App SHALL emit a `session_expired` signal, hide the MainWindow, and re-display the LoginWindow.
7. WHEN the YOLOv8 model file is missing or corrupted at startup, THE App SHALL attempt to download `yolov8n.pt` via the Ultralytics auto-download mechanism and show a progress dialog.
8. IF the model download fails, THEN THE App SHALL enter "raw feed mode" where frames are displayed without detection overlays, and THE MainWindow SHALL display a warning banner.
9. IF the OCR step fails for a detection, THEN THE DetectionThread SHALL save the DetectionRecord with `plate_number = None` and `plate_confidence = 0.0` and continue the pipeline without interruption.

---

### Requirement 12: Security and Credential Management

**User Story:** As a system administrator, I want sensitive credentials to be stored securely and never exposed in plaintext, so that the application meets basic security hygiene standards.

#### Acceptance Criteria

1. THE App SHALL retrieve AWS credentials exclusively via the standard boto3 credential chain (environment variables or `~/.aws/credentials`) and SHALL NOT hardcode any AWS keys.
2. THE App SHALL store Cognito session tokens (`IdToken`, `AccessToken`, `RefreshToken`) exclusively in the OS keychain via the `keyring` library and SHALL NOT write them to plaintext files.
3. THE App SHALL run DynamoDB Local on `localhost` only and SHALL NOT expose the local DynamoDB port to external network interfaces.
4. WHEN storing a watchlist plate number, THE App SHALL sanitise the input to contain only alphanumeric characters with a maximum length of 12 characters before persisting it.
5. THE App SHALL NOT open any HTTP server ports, ensuring no web attack surface is present.
6. WHEN a Cognito `AccessToken` expires, THE App SHALL use the `RefreshToken` to obtain a new token without requiring the user to re-enter credentials.
