# Implementation Tasks

## Overview

This task list covers the full implementation of the Sentrix PyQt6 desktop application. Tasks are organized into phases matching the architecture. Existing modules (`camera/`, `detection/`, `ocr/`, `preprocessing/`, `classification/`, `alerts/`) are adapted rather than rewritten. The `desktop/` package is built from scratch.

---

## Phase 1: Project Foundation

- [ ] 1. Set up desktop package structure and update dependencies
  - Create `desktop/` package with subdirectories: `auth/`, `widgets/`, `threads/`
  - Create `__init__.py` files for each subpackage
  - Update `requirements.txt` to add PyQt6, keyring, pycognito, and remove Flask/FastAPI
  - Create `main.py` entry point that bootstraps `SentrixApp`
  - _Requirements: Req 2 (layout), Req 9 (settings persistence)_

- [ ] 2. Implement AppSettings model and persistence
  - Create `desktop/settings.py` with `AppSettings` TypedDict and default values
  - Implement `load_settings()` to read from `~/.Sentrix/settings.json` with fallback to defaults
  - Implement `save_settings(settings: AppSettings)` to write JSON atomically
  - Create `~/.Sentrix/` directory on first run if it does not exist
  - _Requirements: Req 9.1, Req 9.2, Req 9.3_

---

## Phase 2: Database Layer

- [ ] 3. Implement DynamoDBManager — connectivity and table setup
  - Create `database/dynamodb_manager.py` replacing the stub `database/__init__.py`
  - Implement `is_online()` using TCP socket to `dynamodb.<region>.amazonaws.com:443` with 1 s timeout; cache result for 5 s; never raise
  - Implement `__init__()`: detect connectivity, configure `boto3.resource('dynamodb')` pointing to local or cloud endpoint
  - Implement `ensure_tables_exist()`: create `Sentrix-detections` (PK: `detection_id`, SK: `timestamp`, GSIs: `PlateIndex`, `SyncIndex`), `Sentrix-watchlist` (PK: `entry_id`), and `Sentrix-alerts` (PK: `alert_id`, SK: `timestamp`); treat `ResourceInUseException` as no-op
  - _Requirements: Req 7.1, Req 7.2_

- [ ] 4. Implement DynamoDBManager — detection CRUD and sync
  - Implement `save_detection(data)`: assign UUID4 `detection_id`, set `synced=True` if online else `False`, write to active endpoint; return `detection_id`
  - Implement `get_recent_detections(limit)` and `search_detections(query)` querying `PlateIndex` GSI
  - Implement `sync_to_cloud()`: scan local for `synced=False`, batch-write to cloud in groups of 25, update `synced=True` locally; return `(synced_count, failed_count)`
  - Implement `export_csv(file_path)`: write all detection records to CSV; return `True` on success
  - Add in-memory buffer (up to 100 records) for when DynamoDB Local is unreachable; flush on reconnect
  - _Requirements: Req 7.3–7.9, Req 10.3, Req 11.4_

- [ ] 5. Implement DynamoDBManager — watchlist and alert CRUD
  - Implement `get_watchlist()`: scan `Sentrix-watchlist` table; return list of `WatchlistEntry` dicts
  - Implement `save_watchlist_entry(entry)`: sanitise plate to alphanumeric max 12 chars; assign UUID4 `entry_id`; write to table; return `entry_id`
  - Implement `delete_watchlist_entry(entry_id)`: delete item from `Sentrix-watchlist`
  - Implement `save_alert(detection_id, alert_type, message)`: assign UUID4 `alert_id`; write `AlertRecord` to `Sentrix-alerts`; return `alert_id`
  - _Requirements: Req 7, Req 8.2, Req 8.4, Req 12.4_


---

## Phase 3: Authentication

- [ ] 6. Implement LoginWindow — Cognito online authentication
  - Create `desktop/auth/login_window.py` with `LoginWindow(QDialog)`
  - Define `login_successful = pyqtSignal(dict)` signal emitting `AuthTokens` dict
  - Build UI: username field, password field, "Sign In" button, error label, spinner
  - Implement `attempt_login(username, password)`: call `boto3` Cognito `initiate_auth` with `USER_PASSWORD_AUTH`; on success decode JWT sub, build `AuthTokens`, call `save_session_to_keychain()`, emit `login_successful`
  - Handle `NotAuthorizedException` and `UserNotFoundException` with user-facing error messages; do not emit signal on failure
  - _Requirements: Req 1.1, Req 1.2, Req 1.3, Req 1.6, Req 12.1, Req 12.2_

- [ ] 7. Implement LoginWindow — offline fallback and token refresh
  - Implement `save_session_to_keychain(tokens)`: store `id_token`, `access_token`, `refresh_token`, `expires_at` via `keyring` under service `"Sentrix"`
  - Implement `load_cached_session()`: retrieve from keychain; return `AuthTokens` with `offline=True` if non-expired; return `None` if missing or expired
  - On `EndpointConnectionError` (offline): call `load_cached_session()`; if valid emit `login_successful`; if not, display "internet required for first-time login"
  - Implement `refresh_session(refresh_token)`: call Cognito `REFRESH_TOKEN_AUTH`; update keychain with new tokens; return updated `AuthTokens`; on failure emit `session_expired` signal
  - _Requirements: Req 1.4, Req 1.5, Req 11.5, Req 11.6, Req 12.2, Req 12.6_

---

## Phase 4: Background Threads

- [ ] 8. Implement CaptureThread
  - Create `desktop/threads/capture_thread.py` with `CaptureThread(QThread)`
  - Define signals: `frame_ready = pyqtSignal(object)` (np.ndarray), `error_occurred = pyqtSignal(str)`
  - Implement `__init__(source, fps_limit=30)`: accept int (webcam), str RTSP URL, or str file path
  - Implement `run()`: open `cv2.VideoCapture(source)`; loop reading frames; throttle with per-frame sleep to honour `fps_limit`; on read failure emit `error_occurred` and retry up to 3 times with 1 s delays; after 3 failures emit final error and exit loop; honour `_stop_event`
  - Implement `stop()`: set `_stop_event`; wait for thread; release `cv2.VideoCapture`
  - _Requirements: Req 5.1–5.6, Req 11.1_

- [ ] 9. Implement DetectionThread
  - Create `desktop/threads/detection_thread.py` with `DetectionThread(QThread)`
  - Define signals: `annotated_frame_ready`, `detection_saved`, `watchlist_hit`, `pipeline_error`
  - Implement `__init__()` accepting all pipeline components as constructor args
  - Implement `enqueue_frame(frame)`: use `queue.Queue(maxsize=5)`; if full, call `get_nowait()` to drop oldest before putting new frame; never block
  - Implement `run()`: consume frames from queue; call `process_frame(frame)`; emit appropriate signals; on `stop()` finish current frame then exit
  - Implement `process_frame(frame)`: run full pipeline — vehicle detection → plate detection → OCR (wrap in try/except, set `plate_number=None` and `plate_confidence=0.0` on failure) → color classification → make/model classification → `db.save_detection()` → `alert_engine.check_watchlist()` → `alert_engine.check_alerts()` → draw overlays → emit `annotated_frame_ready`; emit `detection_saved` and `watchlist_hit` as appropriate
  - _Requirements: Req 6.1–6.7, Req 11.9_

---

## Phase 5: Alert Engine Extension

- [ ] 10. Extend AlertEngine with check_watchlist()
  - Add `check_watchlist(detection_data: dict, watchlist: list[dict]) -> dict | None` to existing `alerts/alert_engine.py`
  - Return `None` immediately if `detection_data['plate_number']` is empty/None or `watchlist` is empty
  - Iterate entries: compare plate case-insensitively; if `entry['color']` is non-empty also compare color case-insensitively; on match return alert dict with keys: `type="watchlist_hit"`, `severity="high"`, `label`, `plate`, `color`, `message`, `timestamp`, `detection_data`
  - Do NOT mutate `watchlist` list or `detection_data` dict
  - First matching entry wins; return after first match
  - _Requirements: Req 8.5–8.10_


---

## Phase 6: UI Widgets

- [ ] 11. Implement VideoPane
  - Create `desktop/widgets/video_pane.py` with `VideoPane(QWidget)`
  - Implement `update_frame(annotated_frame: np.ndarray)`: convert BGR ndarray → `QImage` (Format_BGR888) → `QPixmap`; scale to fit `QLabel` with `Qt.AspectRatioMode.KeepAspectRatio`; update FPS counter using frame timestamps; update display without blocking GUI thread (signal is queued)
  - Implement `show_placeholder(message="No feed")`: display centred placeholder text in the `QLabel`
  - Implement `set_overlay_mode(mode)`: store mode; pass to `DetectionThread` or apply in-widget
  - Show "Camera lost — retrying…" banner (inline, over video area) when `error_occurred` is received during reconnect attempts
  - Show "Raw feed mode — detection disabled" warning banner when model is unavailable
  - _Requirements: Req 3.1–3.5, Req 11.1, Req 11.8_

- [ ] 12. Implement DataPane
  - Create `desktop/widgets/data_pane.py` with `DataPane(QWidget)`
  - Build `QTableWidget` with columns: Timestamp, Plate, Type, Color, Make/Model, Confidence; set to read-only, stretch last column
  - Implement `append_detection(detection: dict)`: insert row at index 0 (top); apply red background if `detection.get('watchlist_hit')`; apply yellow background if `plate_confidence < threshold`; display italic "No plate" in Plate column if `plate_number` is None; trim table to max 500 rows by removing last row
  - Implement `filter_by_plate(query: str)`: show/hide rows based on Plate column containing query text (case-insensitive)
  - Add a filter `QLineEdit` above the table wired to `filter_by_plate`
  - Add "Export CSV" `QPushButton`; on click open `QFileDialog.getSaveFileName`; call `DynamoDBManager.export_csv(path)`
  - Implement `clear()`
  - _Requirements: Req 4.1–4.7_

- [ ] 13. Implement WatchlistDialog
  - Create `desktop/widgets/watchlist_dialog.py` with `WatchlistDialog(QDialog)`
  - Build `QTableWidget` with columns: Plate, Color, Label, Actions; load entries from `db.get_watchlist()` on open
  - Implement `load_entries()`: fetch from DB and populate table; add a "Delete" `QPushButton` in the Actions column for each row
  - Add an "Add Entry" form section: Plate `QLineEdit` (required), Color `QLineEdit` (optional), Label `QLineEdit` (required)
  - Implement `add_entry(plate, color, label)`: validate plate is 2–12 alphanumeric chars and label is 1–50 chars; show `QMessageBox` error if invalid; else call `db.save_watchlist_entry()` and reload table
  - Implement `remove_entry(entry_id)`: call `db.delete_watchlist_entry(entry_id)` and reload table
  - _Requirements: Req 8.1–8.4, Req 12.4_

- [ ] 14. Implement SettingsDialog
  - Create `desktop/widgets/settings_dialog.py` with `SettingsDialog(QDialog)`
  - Build form controls for all `AppSettings` fields: camera source, resolution (width×height), FPS limit, confidence threshold, OCR toggle, color detection toggle, make/model toggle, DynamoDB Local port, AWS region, Cognito user pool ID, Cognito client ID, sync interval, overlay mode (combo: boxes/minimal/off)
  - Pre-populate controls from current `AppSettings` on open
  - "Save" button: write controls back to `AppSettings`; call `save_settings()`; close dialog
  - "Sync Now" button: check `db.is_online()`; if online call `db.sync_to_cloud()` and show `QMessageBox` with synced/failed counts; if offline show warning `QMessageBox`
  - _Requirements: Req 9.3–9.6_


---

## Phase 7: Main Window and Application Bootstrap

- [ ] 15. Implement MainWindow
  - Create `desktop/main_window.py` with `MainWindow(QMainWindow)`
  - Build two-pane `QSplitter` layout: `VideoPane` on the left (initial size ratio 60/40), `DataPane` on the right
  - Create `QMenuBar`: File → "Webcam" (int index dialog), "RTSP URL" (input dialog), "Video File" (file picker); Tools → "Watchlist", "Settings"; Help → "About"
  - Create `QSystemTrayIcon` with app icon; implement `on_watchlist_hit(alert)` to call `tray.showMessage(alert['label'], alert['message'])`
  - Implement `start_feed(source)`: instantiate `CaptureThread` and `DetectionThread` with pipeline components; connect `CaptureThread.frame_ready → DetectionThread.enqueue_frame`; connect `DetectionThread.annotated_frame_ready → VideoPane.update_frame`; connect `DetectionThread.detection_saved → DataPane.append_detection`; connect `DetectionThread.watchlist_hit → on_watchlist_hit`; connect `CaptureThread.error_occurred → VideoPane` banner; start both threads
  - Implement `stop_feed()`: call `stop()` on both threads; call `VideoPane.show_placeholder()`
  - Implement `closeEvent(event)`: call `stop_feed()`; hide tray icon; accept event
  - Show "Offline mode — no sync" `QLabel` in status bar when `auth_tokens['offline'] == True`
  - Implement `on_sync_status_changed(online: bool)`: update status bar icon (green dot online, red dot offline)
  - Handle `CaptureThread.error_occurred` after 3 failures by calling `stop_feed()` and showing `QMessageBox` to prompt new source selection
  - _Requirements: Req 2.1–2.8, Req 1.7, Req 11.1, Req 11.2_

- [ ] 16. Implement SyncChecker
  - Create `desktop/sync_checker.py` with `SyncChecker(QObject)`
  - Define `status_changed = pyqtSignal(bool)` signal
  - Implement `__init__(db: DynamoDBManager, interval_seconds: int = 60)`: create `QTimer`; connect to `_check_connectivity`
  - Implement `_check_connectivity()`: call `db.is_online()`; if status changed from previous check emit `status_changed(online)`; if transitioning offline→online call `db.sync_to_cloud()` in a worker thread (use `QThreadPool` or `QThread`) to avoid blocking GUI
  - Implement `start()` and `stop()` methods to control the timer
  - _Requirements: Req 10.1–10.4_

- [ ] 17. Implement app bootstrap and main entry point
  - Create `desktop/app.py` with `SentrixApp` class: instantiate `QApplication`; load `AppSettings`; show `LoginWindow`; on `login_successful` signal create `DynamoDBManager`, call `ensure_tables_exist()` (show modal warning + start retry timer on failure per Req 11.3), instantiate pipeline components (`VehicleDetector`, `PlateDetector`, `OCRReader`, `ColorClassifier`, `MakeModelClassifier`), instantiate `AlertEngine`, create `MainWindow` and show it
  - Implement YOLOv8 model load check at startup: if load fails attempt `YOLO('yolov8n.pt')` auto-download with progress dialog; if download fails set `raw_feed_mode=True` and pass to `MainWindow` (disables `DetectionThread`, shows warning banner)
  - Create/update `main.py` as the CLI entry point calling `SentrixApp`
  - Wire `SyncChecker` to `MainWindow.on_sync_status_changed`
  - Handle `session_expired` signal from `LoginWindow.refresh_session`: hide `MainWindow`, re-show `LoginWindow`
  - _Requirements: Req 1.1, Req 2.4, Req 9.2, Req 11.3, Req 11.5, Req 11.6, Req 11.7, Req 11.8, Req 12.5_


---

## Phase 8: Integration and Polish

- [ ] 18. Wire DataPane confidence threshold to AppSettings
  - Pass `confidence_threshold` from `AppSettings` to `DataPane` so yellow row highlighting uses the configured value
  - Reconnect threshold after settings save so live threshold changes apply without restart
  - _Requirements: Req 4.4, Req 9.3_

- [ ] 19. Implement token auto-refresh middleware
  - In `DynamoDBManager` (or a shared auth helper), intercept `ExpiredTokenException` from any AWS API call
  - On `ExpiredTokenException`: call `LoginWindow.refresh_session(refresh_token)` from cached keychain; retry the original call once with new token
  - If refresh fails: emit `session_expired` on the application-level signal bus
  - _Requirements: Req 11.5, Req 11.6, Req 12.6_

- [ ] 20. Final integration: connect all signals end-to-end and smoke test
  - Verify full signal chain: `CaptureThread → DetectionThread → VideoPane / DataPane / SystemTray`
  - Verify `SyncChecker` timer triggers `sync_to_cloud()` on connectivity restore
  - Verify `WatchlistDialog` changes are reflected in next detection cycle via `db.get_watchlist()`
  - Verify `SettingsDialog` changes (FPS limit, confidence, overlay mode) propagate to running threads without requiring restart where possible
  - Verify `closeEvent` cleanly stops all threads and releases camera
  - Update `database/__init__.py` to export `DynamoDBManager` instead of the old `DatabaseManager`
  - _Requirements: All_

