"""
Main Application Window

The primary interface for the Sentrix desktop application:
- Header: identity, view navigation (Live View / Detections / Events / History),
  the Cameras / Tools / Help menus and the connection state
- Toolbar: camera layout selector (2x2 / 4x4 / 6x6), Manage Cameras, clock
- Multi-camera monitoring grid with click-to-enlarge (left)
- Detections, Events and Vehicle History tabs above the selected-detection
  preview (right)
- System status footer: live performance metrics, status messages, OCR engines
- System tray integration for watchlist notifications
"""

import logging
import os
from typing import Optional, Dict, Any, Union
from PyQt6.QtWidgets import (QMainWindow, QWidget, QHBoxLayout, QVBoxLayout, QButtonGroup,
                             QMenu, QMessageBox, QSystemTrayIcon, QStatusBar, QFrame, QToolButton,
                             QLabel, QSplitter, QInputDialog, QFileDialog, QTabWidget, QSizePolicy)
from PyQt6.QtCore import QSize, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QAction, QActionGroup, QKeySequence, QShortcut

from desktop import branding, icons, theme
from desktop.settings import AppSettings

logger = logging.getLogger(__name__)

class MainWindow(QMainWindow):
    """
    Main application window with two-pane layout and system integration.
    """
    
    # Signals
    feed_start_requested = pyqtSignal(str)  # source
    feed_stop_requested = pyqtSignal()
    
    def __init__(self, auth_tokens: Dict[str, Any], settings: AppSettings, db_manager, parent=None,
                 preloaded=None):
        super().__init__(parent)
        theme.apply_theme()

        self.auth_tokens = auth_tokens
        self.settings = settings
        self.db_manager = db_manager
        # Object carrying the AI components SentrixApp pre-loaded (its _preloaded_* attributes)
        self._preloaded_source = preloaded

        # Thread references (single-camera pipeline; kept for compatibility)
        self.capture_thread = None
        self.detection_thread = None

        # Multi-camera monitoring
        self.registry = None          # CameraRegistry
        self.history_store = None     # HistoryStore
        self.engine = None            # MultiCameraEngine
        self.bridge = None            # EngineBridge
        self._init_multicam_storage()

        # Site map and speed alarms (multicam/site_map.py, desktop/speed_monitor.py)
        self.site_map_window = None
        self._speed_banner = False
        self._init_site_map()

        # Raw-feed mode (detection disabled when model unavailable)
        self._raw_feed_mode = False
        
        # Offline mode - show detections in UI only
        self._offline_mode = (db_manager is None)
        self._offline_detections = []  # Store detections when offline
        
        # UI components
        self.video_pane = None
        self.data_pane = None
        self.system_tray = None
        self._nav_view = "live"
        self._fullscreen = False                 # the window is full screen (camera wall or one camera)
        self._camera_fullscreen = False          # ...showing one camera edge to edge
        self._wall_before_camera = False         # the wall was full screen before that camera
        self._before_fullscreen: Dict[str, Any] = {}
        self._side_width_to_restore: Optional[int] = None

        self._setup_ui()
        self._setup_system_tray()
        self._setup_menus()
        self._setup_status_bar()

        # Start the cameras once the window is on screen
        QTimer.singleShot(0, self._start_multicam)

        logger.info("Main window initialized")
    
    def _setup_ui(self):
        """Set up the main UI layout."""
        self.setWindowTitle("Sentrix Vehicle Surveillance")
        self.setMinimumSize(1200, 800)
        self.resize(1600, 1000)
        
        # The Sentrix logo mark (title bar, taskbar, Alt+Tab and the About box)
        self.setWindowIcon(branding.app_icon())
        
        # Header, toolbar, the camera / evidence workspace, and the status footer, top to bottom
        central_widget = QWidget()
        self.setCentralWidget(central_widget)

        layout = QVBoxLayout(central_widget)
        layout.setContentsMargins(10, 8, 10, 10)
        layout.setSpacing(8)

        self.header_bar = self._build_header()
        layout.addWidget(self.header_bar)

        # The camera wall is created first so the toolbar can host its layout controls
        self.video_pane = self._create_video_pane()
        self.toolbar_bar = self._build_toolbar()
        layout.addWidget(self.toolbar_bar)
        if hasattr(self.video_pane, 'fullscreen_toggled'):
            self.video_pane.fullscreen_toggled.connect(self.set_fullscreen)
            self.video_pane.camera_fullscreen_toggled.connect(self._on_camera_fullscreen)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.setObjectName("workspace")
        splitter.setHandleWidth(8)
        splitter.setChildrenCollapsible(False)
        layout.addWidget(splitter, 1)

        # Left - camera wall
        self.camera_card = self._card(self.video_pane)
        self.camera_card.setMinimumWidth(480)
        splitter.addWidget(self.camera_card)

        # Right - detections / events / history above the selected-detection preview
        self.data_pane = self._create_data_pane()
        self.event_pane = self._create_event_pane()
        self.history_pane = self._create_history_pane()
        self.right_tabs = QTabWidget()
        self.right_tabs.setProperty("role", "panel-tabs")
        self.right_tabs.setDocumentMode(True)
        self.right_tabs.setIconSize(QSize(20, 20))
        self.right_tabs.tabBar().setExpanding(False)
        self.right_tabs.tabBar().setDrawBase(False)
        self.right_tabs.addTab(self.data_pane, icons.icon("car"), "Detections")
        self.right_tabs.addTab(self.event_pane, icons.icon("bell"), "Events")
        self.right_tabs.addTab(self.history_pane, icons.icon("clock"), "History")

        from desktop.widgets.detection_detail import DetectionDetailPanel
        self.detail_pane = DetectionDetailPanel(self.history_store)
        if hasattr(self.data_pane, 'detection_selected'):
            self.data_pane.detection_selected.connect(self.detail_pane.show_detection)

        side = QSplitter(Qt.Orientation.Vertical)
        side.setObjectName("workspace")
        side.setHandleWidth(8)
        side.setChildrenCollapsible(False)
        side.setMinimumWidth(380)
        tabs_card = self._card(self.right_tabs)
        tabs_card.setMinimumHeight(260)
        side.addWidget(tabs_card)
        self.detail_pane.setMinimumHeight(190)
        side.addWidget(self.detail_pane)
        side.setStretchFactor(0, 3)
        side.setStretchFactor(1, 2)
        self.side_splitter = side
        splitter.addWidget(side)
        self.right_tabs.currentChanged.connect(self._on_right_tab_changed)

        # The camera wall takes the spare room when the window grows
        splitter.setStretchFactor(0, 1)
        splitter.setStretchFactor(1, 0)
        splitter.setSizes([980, 600])  # Proportions are set from the real width when first shown
        self.main_splitter = splitter
        self._splitter_sizes_before_history = None
        self._initial_split_done = False
        # A drag of the divider is the operator's choice; stop restoring the pre-full-screen width
        splitter.splitterMoved.connect(lambda *_: setattr(self, '_side_width_to_restore', None))

        self.footer_bar = self._build_footer()
        layout.addWidget(self.footer_bar)

    @staticmethod
    def _card(content: QWidget) -> QFrame:
        """A bordered panel around one piece of content."""
        card = QFrame()
        card.setProperty("role", "card")
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(1, 1, 1, 1)
        card_layout.setSpacing(0)
        card_layout.addWidget(content)
        return card

    @staticmethod
    def _divider(height: int = 26) -> QFrame:
        divider = QFrame()
        divider.setProperty("role", "vsep")
        divider.setFixedHeight(height)
        return divider

    def _build_header(self) -> QWidget:
        """Identity, view navigation, the application menus and the connection state."""
        header = QFrame()
        header.setProperty("role", "card")
        header.setFixedHeight(54)
        row = QHBoxLayout(header)
        row.setContentsMargins(16, 0, 12, 0)
        row.setSpacing(0)

        logo = QLabel()
        logo.setPixmap(branding.emblem_pixmap(34))
        logo.setToolTip("Sentrix Vehicle Surveillance")
        row.addWidget(logo)
        row.addSpacing(10)
        brand = QLabel("SENTRIX")
        brand.setProperty("role", "brand")
        row.addWidget(brand)
        row.addSpacing(10)
        self.brand_sub = QLabel("Vehicle Surveillance")
        self.brand_sub.setProperty("role", "brand-sub")
        row.addWidget(self.brand_sub)
        row.addSpacing(20)
        row.addWidget(self._divider(), 0, Qt.AlignmentFlag.AlignVCenter)
        row.addSpacing(8)

        # Views: they switch the right-hand workspace (and stay in step with its tabs)
        self.nav_buttons: Dict[str, QToolButton] = {}
        self._nav_group = QButtonGroup(self)
        self._nav_group.setExclusive(True)
        views = (("live", "Live View", "live"), ("detections", "Detections", "bell"),
                 ("events", "Events", "clipboard"), None, ("history", "History", "clock"), None)
        for view in views:
            if view is None:
                row.addSpacing(6)
                row.addWidget(self._divider(), 0, Qt.AlignmentFlag.AlignVCenter)
                row.addSpacing(6)
                continue
            key, label, icon_name = view
            button = self._nav_button(label, icon_name)
            button.setCheckable(True)
            button.clicked.connect(lambda _checked, v=key: self._show_view(v))
            self._nav_group.addButton(button)
            self.nav_buttons[key] = button
            row.addWidget(button)
        self.nav_buttons["live"].setChecked(True)

        # Site map: opens its own window; the count shows speed alarms waiting to be acknowledged
        self.site_map_button = self._nav_button("Site Map", "map")
        self.site_map_button.setToolTip("Map of the site: camera points, paths, speed alarms, "
                                        "history by location and journey replay (Ctrl+M)")
        self.site_map_button.clicked.connect(self._open_site_map)
        QShortcut(QKeySequence("Ctrl+M"), self, activated=self._open_site_map)
        row.addWidget(self.site_map_button)
        self.speed_alarm_badge = QLabel("")
        theme.set_tone(self.speed_alarm_badge, "danger")
        self.speed_alarm_badge.setToolTip("Speed alarms waiting to be acknowledged")
        self.speed_alarm_badge.hide()
        row.addWidget(self.speed_alarm_badge)
        row.addSpacing(6)
        row.addWidget(self._divider(), 0, Qt.AlignmentFlag.AlignVCenter)
        row.addSpacing(6)

        # Application menus (filled in by _setup_menus)
        self.nav_menu_buttons: Dict[str, QToolButton] = {}
        for key, shortcut, icon_name in (("Cameras", "Alt+C", "cameras"), ("Tools", "Alt+T", "tools"),
                                         ("Help", "Alt+H", "help")):
            button = self._nav_button(key, icon_name)
            button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
            button.setToolTip(f"{key} ({shortcut})")
            # Same keyboard access the menu bar gave, without drawing mnemonic underlines
            QShortcut(QKeySequence(shortcut), self, activated=lambda b=button: self._open_nav_menu(b))
            self.nav_menu_buttons[key] = button
            row.addWidget(button)
        row.addStretch(1)

        # Connection state and live camera count
        pill = QFrame()
        pill.setProperty("role", "pill")
        pill_row = QHBoxLayout(pill)
        pill_row.setContentsMargins(12, 7, 14, 7)
        pill_row.setSpacing(8)
        self.connection_dot = QFrame()
        self.connection_dot.setProperty("role", "dot")
        self.connection_dot.setFixedSize(8, 8)
        pill_row.addWidget(self.connection_dot, 0, Qt.AlignmentFlag.AlignVCenter)
        self.connection_status = QLabel(" ")
        pill_row.addWidget(self.connection_status)
        self.camera_count_label = QLabel("")
        self.camera_count_label.setToolTip("Cameras online / enabled")
        pill_row.addWidget(self.camera_count_label)
        row.addWidget(pill, 0, Qt.AlignmentFlag.AlignVCenter)
        return header

    def _nav_button(self, text: str, icon_name: str) -> QToolButton:
        button = QToolButton()
        button.setProperty("role", "nav")
        button.setText(text)
        button.setIcon(icons.icon(icon_name, theme.TEXT_2, theme.ACCENT, 20))
        button.setIconSize(QSize(20, 20))
        button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        button.setFixedHeight(52)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        return button

    def _build_toolbar(self) -> QWidget:
        """Camera layout selector and camera management (from the grid), with the clock on the right."""
        bar = QFrame()
        bar.setProperty("role", "card")
        bar.setFixedHeight(54)
        row = QHBoxLayout(bar)
        row.setContentsMargins(16, 0, 16, 0)
        row.setSpacing(0)
        if hasattr(self.video_pane, 'take_toolbar'):
            row.addWidget(self.video_pane.take_toolbar(), 1)
        else:
            row.addStretch(1)
        row.addSpacing(16)

        clock = QVBoxLayout()
        clock.setSpacing(0)
        self.clock_date = QLabel("")
        self.clock_date.setProperty("role", "clock-date")
        self.clock_time = QLabel("")
        self.clock_time.setProperty("role", "clock-time")
        for label in (self.clock_date, self.clock_time):
            label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            clock.addWidget(label)
        row.addLayout(clock)

        self._clock_timer = QTimer(self)
        self._clock_timer.timeout.connect(self._tick)
        self._clock_timer.start(1000)
        return bar

    def _build_footer(self) -> QWidget:
        """System status: messages, the performance metrics, and the OCR engines in use."""
        footer = QFrame()
        footer.setProperty("role", "card")
        footer.setFixedHeight(78)
        row = QHBoxLayout(footer)
        row.setContentsMargins(16, 0, 16, 0)
        row.setSpacing(0)

        status_block = QWidget()
        status_block.setMinimumWidth(150)
        status_block.setMaximumWidth(250)
        status_block.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        column = QVBoxLayout(status_block)
        column.setContentsMargins(0, 0, 16, 0)
        column.setSpacing(2)
        column.addStretch(1)
        title_row = QHBoxLayout()
        title_row.setSpacing(10)
        pulse = QLabel()
        pulse.setPixmap(icons.pixmap("pulse", theme.ACCENT, 22))
        title_row.addWidget(pulse)
        title = QLabel("System Status")
        title.setProperty("role", "section")
        title_row.addWidget(title)
        title_row.addStretch(1)
        column.addLayout(title_row)
        # Mirrors the status-bar messages (see _setup_status_bar)
        self.status_message = QLabel("")
        self.status_message.setProperty("role", "caption")
        self.status_message.setWordWrap(True)
        self.status_message.setMinimumWidth(0)
        self.status_message.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        column.addWidget(self.status_message)
        column.addStretch(1)
        row.addWidget(status_block, 1)

        row.addWidget(self._divider(46), 0, Qt.AlignmentFlag.AlignVCenter)
        self.performance_pane = self._create_performance_pane()
        row.addWidget(self.performance_pane, 6)
        row.addWidget(self._divider(46), 0, Qt.AlignmentFlag.AlignVCenter)

        self.ocr_status = QLabel("OCR: Initializing...")
        self.ocr_status.setProperty("role", "field")
        self.ocr_status.setWordWrap(True)
        self.ocr_status.setContentsMargins(16, 0, 0, 0)
        self.ocr_status.setMinimumWidth(120)
        self.ocr_status.setMaximumWidth(230)
        self.ocr_status.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        row.addWidget(self.ocr_status, 1)
        return footer

    # ------------------------------------------------------------------
    # Header state, clock and view navigation
    # ------------------------------------------------------------------

    def _set_connection(self, text: str, tone: str) -> None:
        """Connection pill: coloured dot, and coloured text only when it needs attention."""
        self.connection_status.setText(text)
        theme.set_tone(self.connection_status, "" if tone == "success" else tone)
        theme.set_tone(self.connection_dot, tone)

    def _tick(self) -> None:
        """Once a second: the clock and the live camera count."""
        try:
            from multicam.timeutil import format_local, utc_iso
            tz_name = self.settings.get('display_timezone', '')
            now = utc_iso()
            self.clock_date.setText(format_local(now, tz_name, "%a, %d %b %Y"))
            self.clock_time.setText(format_local(now, tz_name, "%I:%M:%S %p"))
        except Exception as e:
            logger.debug(f"Clock update failed: {e}")
        try:
            if self.engine is not None:
                stats = self.engine.get_stats()
                online, enabled = stats['cameras_online'], stats['cameras_enabled']
            else:
                online, enabled = 0, len(self.registry.enabled())
            self.camera_count_label.setText(f"{online}/{enabled} cameras")
        except Exception as e:
            logger.debug(f"Camera count update failed: {e}")

    def _show_view(self, view: str) -> None:
        """Header navigation: Live View and Detections show the detections list, the others their tab."""
        self._nav_view = view
        target = {"events": self.event_pane, "history": self.history_pane}.get(view, self.data_pane)
        if self.right_tabs.currentWidget() is target:
            self._sync_nav()
        else:
            self.right_tabs.setCurrentWidget(target)
        if view == "detections" and hasattr(self.data_pane, 'filter_input'):
            self.data_pane.filter_input.setFocus()

    def _sync_nav(self) -> None:
        """Keep the header navigation and the evidence preview in step with the right-hand tab."""
        current = self.right_tabs.currentWidget()
        if current is self.event_pane:
            self._nav_view = "events"
        elif current is self.history_pane:
            self._nav_view = "history"
        elif self._nav_view not in ("live", "detections"):
            self._nav_view = "live"
        button = self.nav_buttons.get(self._nav_view)
        if button is not None and not button.isChecked():
            button.setChecked(True)
        # History has its own snapshot and timeline; give it the whole column
        self.detail_pane.setVisible(current is not self.history_pane)

    def showEvent(self, event):
        super().showEvent(event)
        if not self._initial_split_done and self.main_splitter.width() > 0:
            # Camera-first composition: about 62% cameras, 38% detections and evidence
            self._initial_split_done = True
            total = self.main_splitter.width() - self.main_splitter.handleWidth()
            self.main_splitter.setSizes([int(total * 0.62), total - int(total * 0.62)])
            height = self.side_splitter.height() - self.side_splitter.handleWidth()
            if height > 0:
                self.side_splitter.setSizes([int(height * 0.6), height - int(height * 0.6)])

    def resizeEvent(self, event):
        super().resizeEvent(event)
        # The subtitle is the first thing to go when the header gets tight
        self.brand_sub.setVisible(self.width() >= 1360)
        if self._side_width_to_restore is not None:
            self._restore_side_width()          # the window is settling back after full screen

    # ------------------------------------------------------------------
    # Full screen
    # ------------------------------------------------------------------

    @property
    def is_fullscreen(self) -> bool:
        return self._fullscreen

    @property
    def is_camera_fullscreen(self) -> bool:
        return self._fullscreen and self._camera_fullscreen

    def set_fullscreen(self, on: bool) -> None:
        """
        Camera wall on the whole screen (F11, the toolbar button, Cameras > Full Screen).
        The header, the detections / evidence column and the status footer are hidden; the
        layout toolbar stays, for switching layouts and for the way back. Turning it off
        while one camera fills the screen leaves full screen altogether.
        """
        on = bool(on)
        if not on and self._camera_fullscreen and hasattr(self.video_pane, 'leave_camera_fullscreen'):
            self._wall_before_camera = False
            self.video_pane.leave_camera_fullscreen()   # comes back through _on_camera_fullscreen(False)
            return
        self._apply_fullscreen(on)

    def _on_camera_fullscreen(self, on: bool) -> None:
        """One camera alone on the whole screen (its tile's full-screen icon), or back from it."""
        on = bool(on)
        if on == self._camera_fullscreen:
            return
        if on:
            self._wall_before_camera = self._fullscreen
            self._camera_fullscreen = True
            self._apply_fullscreen(True)
        else:
            self._camera_fullscreen = False
            self._apply_fullscreen(self._wall_before_camera)     # back to the wall, or the window

    def _apply_fullscreen(self, on: bool) -> None:
        central = self.centralWidget().layout()
        if on != self._fullscreen:
            self._fullscreen = on
            hidden_parts = (self.header_bar, self.footer_bar, self.side_splitter)
            if on:
                self._before_fullscreen = {"margins": central.contentsMargins(),
                                           "side_width": self.main_splitter.sizes()[1]}
                for part in hidden_parts:
                    part.hide()
                # OR-ing the flag keeps "maximised", so leaving returns to a maximised window
                self.setWindowState(self.windowState() | Qt.WindowState.WindowFullScreen)
            else:
                before = self._before_fullscreen
                if "margins" in before:
                    central.setContentsMargins(before["margins"])
                for part in hidden_parts:
                    part.show()
                self.setWindowState(self.windowState() & ~Qt.WindowState.WindowFullScreen)
                # The window shrinks back asynchronously: keep the evidence column at its old width
                self._side_width_to_restore = before.get("side_width")
                self._restore_side_width()
                QTimer.singleShot(1500, self._forget_side_width)

        # What the full screen shows: the wall with its toolbar, or one camera edge to edge
        camera_only = self._fullscreen and self._camera_fullscreen
        self.toolbar_bar.setVisible(not camera_only)
        if self._fullscreen:
            margin = 0 if camera_only else 8
            central.setContentsMargins(margin, margin, margin, margin)
        self.camera_card.setProperty("role", "bare" if camera_only else "card")
        self.camera_card.style().unpolish(self.camera_card)
        self.camera_card.style().polish(self.camera_card)
        self.camera_card.layout().setContentsMargins(*((0,) * 4 if camera_only else (1,) * 4))

        self.fullscreen_action.blockSignals(True)
        self.fullscreen_action.setChecked(self._fullscreen)
        self.fullscreen_action.blockSignals(False)
        if hasattr(self.video_pane, 'set_fullscreen'):
            self.video_pane.set_fullscreen(self._fullscreen)

    def _open_nav_menu(self, button: QToolButton) -> None:
        # Alt+C / Alt+T / Alt+H: only while the header (and so the button) is on screen
        if button.isVisible():
            button.showMenu()

    def _restore_side_width(self) -> None:
        side = self._side_width_to_restore
        if not side or self._fullscreen or self.side_splitter.isHidden():
            return
        total = sum(self.main_splitter.sizes())
        if total > side:
            self.main_splitter.setSizes([total - side, side])

    def _forget_side_width(self) -> None:
        self._side_width_to_restore = None

    def _create_video_pane(self) -> QWidget:
        """Create the multi-camera monitoring grid (left pane)."""
        try:
            from desktop.widgets.camera_grid import CameraGridWidget
            grid = CameraGridWidget(self.registry, self.settings)
            grid.layout_changed.connect(self._on_grid_layout_changed)
            grid.camera_settings_requested.connect(self._open_camera_settings)
            grid.add_camera_requested.connect(self._add_camera)
            grid.manage_cameras_requested.connect(self._open_camera_manager)
            grid.detect_cameras_requested.connect(self._open_camera_auto_detect)
            grid.cameras_changed.connect(self._on_cameras_changed)
            return grid
        except ImportError:
            # Placeholder widget
            placeholder = QLabel("Video Feed\n\n[Video pane implementation coming soon]")
            placeholder.setAlignment(Qt.AlignmentFlag.AlignCenter)
            placeholder.setProperty("tone", "muted")
            return placeholder
    
    def _create_data_pane(self) -> QWidget:
        """Create the data pane."""
        try:
            from desktop.widgets.data_pane import DataPane
            return DataPane(
                self.db_manager,
                confidence_threshold=self.settings.get('confidence_threshold', 0.5)
            )
        except ImportError:
            placeholder = QLabel("Detection Data Table\n\n[Data pane implementation coming soon]")
            placeholder.setAlignment(Qt.AlignmentFlag.AlignCenter)
            placeholder.setProperty("tone", "muted")
            return placeholder
    
    def _create_event_pane(self) -> QWidget:
        """Create the chronological event feed."""
        from desktop.widgets.event_panel import EventPanel
        pane = EventPanel(tz_name=self.settings.get('display_timezone', ''))
        pane.load_recent(self.history_store)
        pane.vehicle_requested.connect(self.show_vehicle_history)
        return pane

    def _create_history_pane(self) -> QWidget:
        """Create the vehicle history search view."""
        from desktop.widgets.history_panel import HistoryPanel
        pane = HistoryPanel(self.history_store, self.registry,
                            tz_name=self.settings.get('display_timezone', ''),
                            can_review=bool(self.auth_tokens),
                            reviewer=str(self.auth_tokens.get('username', '')))
        return pane

    def _create_performance_pane(self) -> QWidget:
        """Create the performance monitoring pane."""
        try:
            from desktop.widgets.performance_widget import PerformanceWidget
            return PerformanceWidget()
        except ImportError:
            # Placeholder widget
            placeholder = QLabel("Performance Monitor\n\n[Performance monitoring implementation]")
            placeholder.setAlignment(Qt.AlignmentFlag.AlignCenter)
            placeholder.setProperty("tone", "muted")
            return placeholder
    
    def _setup_system_tray(self):
        """Set up system tray icon for notifications."""
        if not QSystemTrayIcon.isSystemTrayAvailable():
            logger.warning("System tray not available")
            return
        
        self.system_tray = QSystemTrayIcon(self)
        
        # The Sentrix logo mark
        self.system_tray.setIcon(branding.app_icon())
        
        self.system_tray.setToolTip("Sentrix Vehicle Surveillance")
        self.system_tray.show()
    
    def _setup_menus(self):
        """
        The application menus, opened from the header's Cameras / Tools / Help buttons.

        Every command of the former File menu is kept: camera sources and starting/stopping
        the feeds are under Cameras, Exit is under Tools.
        """
        # Cameras menu
        cameras_menu = QMenu("Cameras", self)

        manage_action = QAction("Manage Cameras...", self)
        manage_action.triggered.connect(self._open_camera_manager)
        cameras_menu.addAction(manage_action)

        add_camera_action = QAction("Add Camera...", self)
        add_camera_action.triggered.connect(lambda: self._add_camera(None))
        cameras_menu.addAction(add_camera_action)

        # Source submenu
        source_menu = cameras_menu.addMenu("Camera Source")

        webcam_action = QAction("Webcam...", self)
        webcam_action.triggered.connect(self._select_webcam)
        source_menu.addAction(webcam_action)

        rtsp_action = QAction("RTSP Stream...", self)
        rtsp_action.triggered.connect(self._select_rtsp)
        source_menu.addAction(rtsp_action)

        file_action = QAction("Video File...", self)
        file_action.triggered.connect(self._select_video_file)
        source_menu.addAction(file_action)

        cameras_menu.addSeparator()
        layout_menu = cameras_menu.addMenu("Grid Layout")
        self._layout_actions = {}
        layout_group = QActionGroup(self)
        layout_group.setExclusive(True)
        for per_side in (2, 4, 6):
            action = QAction(f"{per_side} x {per_side}  ({per_side * per_side} cameras)", self)
            action.setCheckable(True)
            action.setChecked(per_side == getattr(self.video_pane, 'grid_layout', 2))
            action.triggered.connect(lambda _checked, n=per_side: self.video_pane.set_grid_layout(n))
            layout_group.addAction(action)
            layout_menu.addAction(action)
            self._layout_actions[per_side] = action

        back_action = QAction("Back to Grid", self)
        back_action.triggered.connect(lambda: self.video_pane.show_grid())
        cameras_menu.addAction(back_action)

        self.fullscreen_action = QAction("Full Screen", self)
        self.fullscreen_action.setCheckable(True)
        self.fullscreen_action.setShortcut(QKeySequence(Qt.Key.Key_F11))
        self.fullscreen_action.triggered.connect(self.set_fullscreen)
        cameras_menu.addAction(self.fullscreen_action)
        self.addAction(self.fullscreen_action)          # F11 works while the menu is closed

        cameras_menu.addSeparator()

        stop_action = QAction("Stop All Feeds", self)
        stop_action.triggered.connect(self.stop_feed)
        cameras_menu.addAction(stop_action)

        resume_action = QAction("Start All Feeds", self)
        resume_action.triggered.connect(self.resume_feeds)
        cameras_menu.addAction(resume_action)

        # Tools menu
        tools_menu = QMenu("Tools", self)

        history_action = QAction("Vehicle History...", self)
        history_action.triggered.connect(lambda: self.right_tabs.setCurrentWidget(self.history_pane))
        tools_menu.addAction(history_action)

        watchlist_action = QAction("Watchlist...", self)
        watchlist_action.triggered.connect(self._open_watchlist)
        tools_menu.addAction(watchlist_action)

        site_map_action = QAction("Site Map...", self)
        site_map_action.triggered.connect(self._open_site_map)
        tools_menu.addAction(site_map_action)

        settings_action = QAction("Settings...", self)
        settings_action.triggered.connect(self._open_settings)
        tools_menu.addAction(settings_action)

        tools_menu.addSeparator()

        exit_action = QAction("Exit", self)
        exit_action.triggered.connect(self.close)
        tools_menu.addAction(exit_action)

        # Help menu
        help_menu = QMenu("Help", self)

        about_action = QAction("About", self)
        about_action.triggered.connect(self._show_about)
        help_menu.addAction(about_action)

        self.nav_menus = {"Cameras": cameras_menu, "Tools": tools_menu, "Help": help_menu}
        for key, menu in self.nav_menus.items():
            self.nav_menu_buttons[key].setMenu(menu)

    def _setup_status_bar(self):
        """Status messages (shown in the footer), connection state and OCR state."""
        # A real QStatusBar keeps showMessage()/timeouts; its text is displayed in the footer.
        self.status_bar = QStatusBar(self)
        self.status_bar.setSizeGripEnabled(False)
        self.status_bar.hide()
        self.status_bar.messageChanged.connect(self._show_status_message)

        # Connection status indicator
        if self.auth_tokens.get('offline'):
            self._set_connection("Offline mode - no sync", "warning")
        else:
            self._set_connection("Online", "success")

        # OCR status indicator
        theme.set_tone(self.ocr_status, "")

        # Default status message
        self.status_bar.showMessage("Ready - add cameras from the Cameras menu")
        self._tick()

    def _show_status_message(self, message: str) -> None:
        self.status_message.setText(message)
        self.status_message.setToolTip(message)
    
    def _select_webcam(self):
        """Open dialog to select webcam index."""
        index, ok = QInputDialog.getInt(
            self,
            "Select Webcam",
            "Webcam Index (0=default, 3=Iriun):",
            3, 0, 10, 1
        )
        if ok:
            self.start_feed(str(index))
    
    def _select_rtsp(self):
        """Open dialog to enter RTSP URL."""
        url, ok = QInputDialog.getText(
            self,
            "RTSP Stream",
            "Enter RTSP URL:",
            text="rtsp://"
        )
        if ok and url.strip():
            self.start_feed(url.strip())
    
    def _select_video_file(self):
        """Open file dialog to select video file."""
        file_path, _ = QFileDialog.getOpenFileName(
            self,
            "Select Video File",
            "",
            "Video Files (*.mp4 *.avi *.mov *.mkv);;All Files (*)"
        )
        if file_path:
            self.start_feed(file_path)
    
    def _open_watchlist(self):
        """Open the watchlist management dialog."""
        try:
            from desktop.widgets.watchlist_dialog import WatchlistDialog
            dialog = WatchlistDialog(self.db_manager, self)
            dialog.exec()
        except ImportError:
            QMessageBox.information(self, "Watchlist", "Watchlist dialog not yet implemented")
    
    def _open_settings(self):
        """Open the settings dialog and apply changed settings live."""
        try:
            from desktop.widgets.settings_dialog import SettingsDialog
            dialog = SettingsDialog(self.settings, self.db_manager, self)
            if dialog.exec() == SettingsDialog.DialogCode.Accepted:
                from desktop.settings import load_settings
                self.settings = load_settings()
                self._apply_settings_live()
                self.speed_monitor.refresh()          # the speed limit may have changed
        except ImportError:
            QMessageBox.information(self, "Settings", "Settings dialog not yet implemented")

    def _apply_settings_live(self):
        """Push updated settings to running threads and UI widgets without restarting feed."""
        # Confidence threshold -> DataPane row colouring
        if hasattr(self, 'data_pane') and self.data_pane and hasattr(self.data_pane, 'set_confidence_threshold'):
            self.data_pane.set_confidence_threshold(
                self.settings.get('confidence_threshold', 0.5))

        # Overlay mode -> VideoPane
        if hasattr(self, 'video_pane') and self.video_pane:
            self.video_pane.set_overlay_mode(self.settings.get('overlay_mode', 'boxes'))

        # OCR credentials -> OCR Reader
        if hasattr(self, '_ocr_reader') and self._ocr_reader:
            try:
                from ocr.google_vision_ocr import GoogleVisionOCR
                from ocr.azure_ocr import AzureOCR
                
                # Update Google Vision
                gv_creds_path = self.settings.get('google_vision_credentials', '')
                gv_api_key = self.settings.get('google_vision_api_key', '')
                self._ocr_reader.google_vision_ocr = GoogleVisionOCR(gv_creds_path, gv_api_key)
                
                # Update Azure OCR
                azure_api_key = self.settings.get('azure_vision_api_key', '')
                azure_endpoint = self.settings.get('azure_vision_endpoint', '')
                self._ocr_reader.azure_ocr = AzureOCR(azure_api_key, azure_endpoint)
                
                # Update status indicator based on best available OCR
                if hasattr(self._ocr_reader, 'azure_ocr') and self._ocr_reader.azure_ocr.is_available:
                    logger.info("Azure OCR credentials updated")
                    self.ocr_status.setText("OCR: Azure (97% accuracy)")
                    theme.set_tone(self.ocr_status, "")
                elif hasattr(self._ocr_reader, 'ocrspace_ocr') and self._ocr_reader.ocrspace_ocr.is_available:
                    logger.info("OCR.Space credentials updated")
                    self.ocr_status.setText("OCR: OCR.Space (94% accuracy)")
                    theme.set_tone(self.ocr_status, "")
                elif hasattr(self._ocr_reader, 'google_vision_ocr') and self._ocr_reader.google_vision_ocr.is_available:
                    logger.info("Google Vision OCR credentials updated")
                    self.ocr_status.setText("OCR: Google Vision (95% accuracy)")
                    theme.set_tone(self.ocr_status, "")
                elif hasattr(self._ocr_reader, 'huggingface_ocr') and self._ocr_reader.huggingface_ocr and self._ocr_reader.huggingface_ocr.is_available:
                    self.ocr_status.setText("OCR: Hugging Face (96% accuracy)")
                    theme.set_tone(self.ocr_status, "")
                elif hasattr(self._ocr_reader, 'paddle_ocr') and self._ocr_reader.paddle_ocr and self._ocr_reader.paddle_ocr.is_available:
                    self.ocr_status.setText("OCR: PaddleOCR (95% accuracy)")
                    theme.set_tone(self.ocr_status, "")
                else:
                    self.ocr_status.setText("OCR: EasyOCR (83% accuracy)")
                    theme.set_tone(self.ocr_status, "")
            except Exception as e:
                logger.warning(f"OCR update failed: {e}")
                self.ocr_status.setText("OCR: EasyOCR (83% accuracy)")
                theme.set_tone(self.ocr_status, "")

        # DetectionThread settings (overlay mode, OCR, colour, make/model flags)
        if self.detection_thread and self.detection_thread.isRunning():
            self.detection_thread.settings = self.settings

        # CaptureThread FPS limit -- requires restart to take effect; notify user
        if self.capture_thread and self.capture_thread.isRunning():
            new_fps = self.settings.get('fps_limit', 30)
            if new_fps != self.capture_thread.fps_limit:
                self.status_bar.showMessage(
                    f"FPS limit changed to {new_fps} -- restart feed to apply", 4000)

        # Multi-camera views and engine
        if hasattr(self.video_pane, 'set_grid_layout'):
            wanted = self.settings.get('multicam_grid_layout', 2)
            if wanted != self.video_pane.grid_layout:
                self.video_pane.set_grid_layout(wanted)
        tz_name = self.settings.get('display_timezone', '')
        for pane in (self.video_pane, getattr(self, 'event_pane', None),
                     getattr(self, 'history_pane', None)):
            if pane is not None and hasattr(pane, 'set_timezone'):
                pane.set_timezone(tz_name)
        if self.engine is not None:
            try:
                # OCR credentials refreshed above live on the same reader object
                self.engine.components.ocr_reader = getattr(self, '_ocr_reader', None)
                self.engine.update_settings(dict(self.settings))
                self._show_active_ocr_engines()
            except Exception as e:
                logger.warning(f"Could not apply settings to the camera engine: {e}")

        logger.info("Live settings applied")
    
    def _show_about(self):
        """Show about dialog."""
        about_text = """
        <h2>Sentrix Vehicle Surveillance</h2>
        <p>Version 2.0.0</p>
        <p>AI-powered vehicle detection and license plate recognition system.</p>
        <p>Built with PyQt6, YOLOv8, and AWS services.</p>
        """
        QMessageBox.about(self, "About Sentrix", about_text)
    
    def _init_pipeline_components(self):
        """
        Use pre-loaded pipeline components from SentrixApp if available,
        otherwise import them now (fallback) with proper error handling and user feedback.
        Components are pre-loaded in the main thread by SentrixApp._preload_pipeline()
        to avoid WinError 1114 DLL init failures when first importing torch/easyocr
        from a QThread context.
        """
        from PyQt6.QtWidgets import QProgressDialog, QApplication
        from PyQt6.QtCore import Qt
        
        # Show progress dialog for fallback initialization
        progress = None
        app_instance = None
        
        # Pre-loaded instances handed over by SentrixApp
        app_instance = self._preloaded_source

        try:
            # Otherwise try to find SentrixApp among the application's children
            if app_instance is None:
                from PyQt6.QtWidgets import QApplication
                from desktop.app import SentrixApp
                for obj in QApplication.instance().children():
                    if isinstance(obj, SentrixApp):
                        app_instance = obj
                        break
        except Exception:
            pass

        # If no preloaded components, show progress dialog for fallback loading
        if not app_instance:
            progress = QProgressDialog(" Loading AI components...\n\nPlease wait, this may take a moment...", None, 0, 6)
            progress.setWindowTitle("[API] Sentrix - Initializing")
            progress.setWindowModality(Qt.WindowModality.ApplicationModal)
            progress.setMinimumDuration(0)
            progress.setMinimumWidth(400)
            progress.setCancelButton(None)
            progress.show()
            QApplication.processEvents()

        try:
            #    VehicleDetector                                            
            if progress:
                progress.setLabelText(" Loading vehicle detector...\n\nInitializing YOLOv8 model...")
                progress.setValue(0)
                QApplication.processEvents()
            
            if app_instance and getattr(app_instance, '_preloaded_vehicle_detector', None):
                self._vehicle_detector = app_instance._preloaded_vehicle_detector
                logger.info("[OK] Using pre-loaded VehicleDetector")
            else:
                try:
                    from detection.vehicle_detector import VehicleDetector
                    self._vehicle_detector = VehicleDetector(
                        confidence_threshold=self.settings.get('confidence_threshold', 0.5))
                    logger.info("[OK] VehicleDetector initialized")
                except Exception as e:
                    logger.warning(f"VehicleDetector unavailable: {e}")
                    self._vehicle_detector = self._attempt_model_download()

            #    PlateDetector                                              
            if progress:
                progress.setLabelText(" Loading plate detector...\n\nInitializing license plate detection...")
                progress.setValue(1)
                QApplication.processEvents()
            
            try:
                # The trained plate model (models/koushim_plate.pt), with the classical
                # detector as fallback when the model is missing or finds nothing.
                from detection.yolo_plate_detector import build_plate_locator
                self._plate_detector = build_plate_locator()
                logger.info(f"[OK] Plate locator initialized ({self._plate_detector.name})")
            except Exception as e:
                logger.warning(f"Plate locator unavailable: {e}")
                try:
                    from detection.plate_detector import PlateDetector
                    self._plate_detector = PlateDetector()
                except Exception:
                    self._plate_detector = None

            #    OCR                                                        
            if progress:
                progress.setLabelText(" Loading OCR engines...\n\nInitializing multi-OCR system...")
                progress.setValue(2)
                QApplication.processEvents()
            
            if app_instance and getattr(app_instance, '_preloaded_ocr_reader', None) is not None:
                self._ocr_reader = app_instance._preloaded_ocr_reader
                logger.info("[OK] Using pre-loaded OCRReader")
                self._update_ocr_status_display()
            else:
                self._initialize_ocr_fallback()

            #    Color classifier                                           
            if progress:
                progress.setLabelText(" Loading color classifier...\n\nInitializing color detection...")
                progress.setValue(3)
                QApplication.processEvents()
            
            if app_instance and getattr(app_instance, '_preloaded_color_classifier', None):
                self._color_classifier = app_instance._preloaded_color_classifier
                logger.info("[OK] Using pre-loaded ColorClassifier")
            else:
                try:
                    from classification.color_classifier import ColorClassifier
                    self._color_classifier = ColorClassifier()
                    logger.info("[OK] ColorClassifier initialized")
                except Exception as e:
                    logger.warning(f"ColorClassifier unavailable: {e}")
                    self._color_classifier = None

            #    Make/model classifier                                      
            if progress:
                progress.setLabelText(" Loading make/model classifier...\n\nInitializing vehicle classification...")
                progress.setValue(4)
                QApplication.processEvents()
            
            if app_instance and getattr(app_instance, '_preloaded_make_model_classifier', None):
                self._make_model_classifier = app_instance._preloaded_make_model_classifier
                logger.info("[OK] Using pre-loaded MakeModelClassifier")
            else:
                try:
                    from classification.make_model_classifier import MakeModelClassifier
                    self._make_model_classifier = MakeModelClassifier()
                    logger.info("[OK] MakeModelClassifier initialized")
                except Exception as e:
                    logger.warning(f"MakeModelClassifier unavailable: {e}")
                    self._make_model_classifier = None

            #    AlertEngine                                                
            if progress:
                progress.setLabelText("[WARN]  Loading alert engine...\n\nInitializing alert system...")
                progress.setValue(5)
                QApplication.processEvents()
            
            if app_instance and getattr(app_instance, '_preloaded_alert_engine', None):
                self._alert_engine = app_instance._preloaded_alert_engine
                logger.info("[OK] Using pre-loaded AlertEngine")
            else:
                try:
                    from alerts.alert_engine import AlertEngine
                    self._alert_engine = AlertEngine()
                    logger.info("[OK] AlertEngine initialized")
                except Exception as e:
                    logger.warning(f"AlertEngine unavailable: {e}")
                    self._alert_engine = None

            #    Finalize                                                   
            if progress:
                progress.setLabelText("[OK] Finalizing initialization...\n\nSystem ready!")
                progress.setValue(6)
                QApplication.processEvents()
            
            # Show raw feed banner if model is unavailable (Req 11.8)
            if self._vehicle_detector is None:
                self._raw_feed_mode = True
                if hasattr(self, 'video_pane') and self.video_pane:
                    self.video_pane.show_banner(
                        "Raw feed mode -- detection disabled (model unavailable)", "orange")

            # Log initialization summary
            components = []
            if self._vehicle_detector: components.append("Vehicle Detection")
            if self._ocr_reader: components.append("OCR System")
            if self._color_classifier: components.append("Color Classification")
            if self._make_model_classifier: components.append("Make/Model Classification")
            if self._alert_engine: components.append("Alert System")
            
            logger.info(f" Pipeline initialization complete! Active: {', '.join(components) if components else 'Basic components only'}")

        except Exception as e:
            logger.error(f"Critical error during pipeline initialization: {e}", exc_info=True)
            # Show error to user but don't crash
            if hasattr(self, 'video_pane') and self.video_pane:
                self.video_pane.show_banner("Initialization error - some features may be limited", "red")
        
        finally:
            if progress:
                progress.close()

    def _update_ocr_status_display(self):
        """Update the OCR status display based on available engines."""
        try:
            if not self._ocr_reader:
                self.ocr_status.setText("OCR: Unavailable")
                theme.set_tone(self.ocr_status, "danger")
                return
            
            # Check which OCR engines are available and update status
            if hasattr(self._ocr_reader, 'azure_ocr') and self._ocr_reader.azure_ocr and self._ocr_reader.azure_ocr.is_available:
                self.ocr_status.setText("OCR: Azure (97% accuracy)")
                theme.set_tone(self.ocr_status, "")
            elif hasattr(self._ocr_reader, 'ocrspace_ocr') and self._ocr_reader.ocrspace_ocr and self._ocr_reader.ocrspace_ocr.is_available:
                self.ocr_status.setText("OCR: OCR.Space (94% accuracy)")
                theme.set_tone(self.ocr_status, "")
            elif hasattr(self._ocr_reader, 'google_vision_ocr') and self._ocr_reader.google_vision_ocr and self._ocr_reader.google_vision_ocr.is_available:
                self.ocr_status.setText("OCR: Google Vision (95% accuracy)")
                theme.set_tone(self.ocr_status, "")
            elif hasattr(self._ocr_reader, 'huggingface_ocr') and self._ocr_reader.huggingface_ocr and self._ocr_reader.huggingface_ocr.is_available:
                self.ocr_status.setText("OCR: Hugging Face (96% accuracy)")
                theme.set_tone(self.ocr_status, "")
            elif hasattr(self._ocr_reader, 'paddle_ocr') and self._ocr_reader.paddle_ocr and self._ocr_reader.paddle_ocr.is_available:
                self.ocr_status.setText("OCR: PaddleOCR (95% accuracy)")
                theme.set_tone(self.ocr_status, "")
            else:
                self.ocr_status.setText("OCR: EasyOCR (83% accuracy)")
                theme.set_tone(self.ocr_status, "")
        except Exception as e:
            logger.warning(f"Error updating OCR status display: {e}")
            self.ocr_status.setText("OCR: Status unknown")
            theme.set_tone(self.ocr_status, "muted")

    def _initialize_ocr_fallback(self):
        """Initialize OCR system as fallback when preloaded components aren't available."""
        try:
            from ocr.easyocr_reader import OCRReader
            
            self._ocr_reader = OCRReader() if self.settings.get('ocr_enabled', True) else None
            
            if self._ocr_reader:
                # Add OCR services with individual error handling
                self._initialize_ocr_services()
                self._update_ocr_status_display()
            else:
                logger.info("OCR disabled in settings")
                
        except Exception as e:
            logger.warning(f"OCRReader fallback initialization failed: {e}")
            self._ocr_reader = None
            self.ocr_status.setText("OCR: Initialization failed")
            theme.set_tone(self.ocr_status, "danger")

    def _initialize_ocr_services(self):
        """Initialize individual OCR services with error handling."""
        if not self._ocr_reader:
            return
        
        # Google Vision OCR
        try:
            gv_creds_path = self.settings.get('google_vision_credentials', '')
            gv_api_key = self.settings.get('google_vision_api_key', '')
            from ocr.google_vision_ocr import GoogleVisionOCR
            self._ocr_reader.google_vision_ocr = GoogleVisionOCR(gv_creds_path, gv_api_key)
        except Exception as e:
            logger.warning(f"Google Vision OCR initialization failed: {e}")
        
        # Azure OCR
        try:
            azure_api_key = self.settings.get('azure_vision_api_key', '')
            azure_endpoint = self.settings.get('azure_vision_endpoint', '')
            from ocr.azure_ocr import AzureOCR
            self._ocr_reader.azure_ocr = AzureOCR(azure_api_key, azure_endpoint)
        except Exception as e:
            logger.warning(f"Azure OCR initialization failed: {e}")
        
        # OCR.Space API
        try:
            ocrspace_api_key = self.settings.get('ocrspace_api_key', '')
            from ocr.ocrspace_ocr import OCRSpaceOCR
            self._ocr_reader.ocrspace_ocr = OCRSpaceOCR(ocrspace_api_key)
        except Exception as e:
            logger.warning(f"OCR.Space initialization failed: {e}")
        
        # Hugging Face OCR
        try:
            if self.settings.get('huggingface_ocr_enabled', True):
                from ocr.huggingface_ocr import HuggingFaceOCR
                self._ocr_reader.huggingface_ocr = HuggingFaceOCR()
            else:
                self._ocr_reader.huggingface_ocr = None
        except Exception as e:
            logger.warning(f"Hugging Face OCR initialization failed: {e}")
            self._ocr_reader.huggingface_ocr = None
        
        # PaddleOCR plate recogniser (recognition model only; loads in the background)
        try:
            if self.settings.get('paddle_rec_enabled', True):
                from ocr.paddle_rec import PaddleTextRecognizer
                self._ocr_reader.paddle_rec = PaddleTextRecognizer(lazy=True)
                self._ocr_reader.paddle_rec.start_loading()
            else:
                self._ocr_reader.paddle_rec = None
        except Exception as e:
            logger.warning(f"PaddleOCR plate recogniser unavailable: {e}")
            self._ocr_reader.paddle_rec = None

        # PaddleOCR - Handle carefully due to compatibility issues
        try:
            if self.settings.get('paddle_ocr_enabled', False):  # Disabled by default
                from ocr.paddle_ocr import PaddleOCR_Reader
                self._ocr_reader.paddle_ocr = PaddleOCR_Reader()
            else:
                self._ocr_reader.paddle_ocr = None
        except Exception as e:
            logger.warning(f"PaddleOCR initialization failed: {e}")
            self._ocr_reader.paddle_ocr = None

    def _attempt_model_download(self):
        """
        Try to auto-download yolov8n.pt via Ultralytics.
        Shows a progress dialog during download (Req 11.7).
        Returns a VehicleDetector on success, None on failure (Req 11.8).
        """
        try:
            from PyQt6.QtWidgets import QProgressDialog
            from PyQt6.QtCore import Qt

            progress = QProgressDialog(
                "YOLOv8 model not found.\nDownloading yolov8n.pt...",
                "Cancel", 0, 0, self
            )
            progress.setWindowTitle("Downloading Model")
            progress.setWindowModality(Qt.WindowModality.ApplicationModal)
            progress.setMinimumDuration(0)
            progress.setValue(0)
            progress.show()

            # Process events so the dialog renders before blocking download
            from PyQt6.QtWidgets import QApplication
            QApplication.processEvents()

            try:
                from ultralytics import YOLO
                YOLO('yolov8n.pt')   # triggers auto-download
                progress.close()

                from detection.vehicle_detector import VehicleDetector
                return VehicleDetector(
                    confidence_threshold=self.settings.get('confidence_threshold', 0.5))
            except Exception as dl_err:
                progress.close()
                logger.error(f"Model download failed: {dl_err}")
                QMessageBox.warning(
                    self, "Model Download Failed",
                    f"Could not download YOLOv8 model:\n{dl_err}\n\n"
                    "The app will run in raw feed mode (no detection)."
                )
                return None

        except Exception as e:
            logger.error(f"_attempt_model_download error: {e}")
            return None

    # ------------------------------------------------------------------
    # Multi-camera monitoring
    # ------------------------------------------------------------------

    def _init_multicam_storage(self):
        """Open the camera registry and the persistent vehicle history store."""
        from multicam.camera_config import CameraRegistry
        from multicam.store import HistoryStore

        self.registry = CameraRegistry()
        self._history_persistent = True
        try:
            self.history_store = HistoryStore()
        except Exception as e:
            # Keep the app usable; history just will not survive a restart.
            logger.error(f"History database unavailable, using a temporary in-memory store: {e}")
            import tempfile
            self.history_store = HistoryStore(
                ":memory:", os.path.join(tempfile.gettempdir(), "sentrix_evidence"))
            self._history_persistent = False

    def _start_multicam(self):
        """Load the AI pipeline, start the multi-camera engine and attach the UI to it."""
        if self.engine is not None:
            return
        try:
            from multicam.engine import MultiCameraEngine, PipelineComponents
            from desktop.multicam_bridge import EngineBridge

            # Components are pre-loaded by SentrixApp; this only falls back to loading them here
            if not hasattr(self, '_vehicle_detector'):
                self._init_pipeline_components()

            components = PipelineComponents(
                vehicle_detector      = getattr(self, '_vehicle_detector', None),
                plate_detector        = getattr(self, '_plate_detector', None),
                ocr_reader            = getattr(self, '_ocr_reader', None),
                color_classifier      = getattr(self, '_color_classifier', None),
                make_model_classifier = getattr(self, '_make_model_classifier', None),
                alert_engine          = getattr(self, '_alert_engine', None),
            )
            self.engine = MultiCameraEngine(
                self.registry, self.history_store, dict(self.settings), components,
                db_manager=self.db_manager,
                username=str(self.auth_tokens.get('username', '')))

            # Engine callbacks arrive on worker threads; the bridge delivers them on the GUI thread
            self.bridge = EngineBridge(self.engine, self)
            self.bridge.event_raised.connect(self.event_pane.add_event)
            self.bridge.event_raised.connect(self._on_engine_event)
            self.bridge.observation_ready.connect(self._on_observation)
            self.bridge.observation_ready.connect(self.speed_monitor.on_observation)
            self.bridge.observation_progress.connect(self._on_observation_progress)
            self.bridge.watchlist_hit.connect(self.on_watchlist_hit)
            self.bridge.cameras_changed.connect(self._on_cameras_changed)

            self.engine.start()

            if hasattr(self.video_pane, 'bind_engine'):
                self.video_pane.bind_engine(self.engine)
            self.history_pane.set_engine(self.engine)
            if hasattr(self.performance_pane, 'connect_components'):
                self.performance_pane.connect_components(
                    video_pane=self.video_pane,
                    detection_thread=self.engine,
                    capture_thread=self.engine
                )

            if not self._history_persistent and hasattr(self.video_pane, 'show_banner'):
                self.video_pane.show_banner(
                    "History database unavailable -- history will not be kept after closing", "red")

            self._show_active_ocr_engines()
            enabled = len(self.registry.enabled())
            if enabled:
                self.status_bar.showMessage(f"Monitoring {enabled} camera(s)")
            else:
                self.status_bar.showMessage("No cameras configured - use Cameras > Add Camera")
            logger.info(f"Multi-camera monitoring started ({enabled} enabled camera(s))")

        except Exception as e:
            logger.error(f"Error starting multi-camera monitoring: {e}", exc_info=True)
            QMessageBox.critical(self, "Error", f"Failed to start camera monitoring:\n{str(e)}")

    def _show_active_ocr_engines(self):
        """Show which OCR engines the pipeline really uses: primary first, then fallbacks."""
        try:
            names = self.engine.ocr.engine_names if self.engine is not None else []
            if not names:
                self.ocr_status.setText("OCR: off")
                theme.set_tone(self.ocr_status, "muted")
                return
            text = f"OCR: {names[0]}"
            if len(names) > 1:
                text += f" (fallback: {', '.join(names[1:])})"
            self.ocr_status.setText(text)
            theme.set_tone(self.ocr_status, "")
        except Exception as e:
            logger.debug(f"Could not update OCR status: {e}")

    def _table_row(self, record: Dict[str, Any]) -> Dict[str, Any]:
        from multicam.timeutil import to_local
        row = dict(record)
        # Stored in UTC; shown in the configured local timezone
        local = to_local(row.get('timestamp'), self.settings.get('display_timezone', ''))
        if local is not None:
            row['timestamp'] = local.isoformat()
        if not row.get('plate_number') and row.get('plate_candidate'):
            row['plate_number'] = f"{row['plate_candidate']} ?"   # read, but not confirmed
        for key in ('make', 'model'):
            if row.get(key) is None:
                row[key] = ''                                     # table shows "Unknown"
        return row

    def _on_observation(self, record: Dict[str, Any]):
        """One finished vehicle observation -> its row in the Detections tab (final)."""
        try:
            self.data_pane.append_detection(self._table_row(record))
        except Exception as e:
            logger.error(f"Error showing observation: {e}")

    def _on_observation_progress(self, record: Dict[str, Any]):
        """A vehicle still being read: its row shows Scanning / Extracting / Verifying until final."""
        try:
            if record.get('result_status') == 'merged':
                self.data_pane.remove_detection(record.get('detection_id'))
            else:
                self.data_pane.append_detection(self._table_row(record))
        except Exception as e:
            logger.error(f"Error showing vehicle progress: {e}")

    def _on_engine_event(self, event: Dict[str, Any]):
        """Surface camera health and errors in the status bar (the Events tab has the full feed)."""
        category = event.get('category')
        if category == 'camera':
            self.status_bar.showMessage(
                f"{event.get('camera_name') or 'Camera'}: {event.get('message', '')}", 8000)
        elif category == 'system':
            self.status_bar.showMessage(str(event.get('message', '')), 10000)

    def _on_right_tab_changed(self, index: int):
        """Give the History tab more room and restore the layout when leaving it."""
        splitter = getattr(self, 'main_splitter', None)
        if splitter is None:
            return
        self._side_width_to_restore = None       # this tab change sets the widths itself
        if self.right_tabs.widget(index) is self.history_pane:
            if self._splitter_sizes_before_history is None:
                sizes = splitter.sizes()
                total = sum(sizes)
                self._splitter_sizes_before_history = sizes
                if total > 0 and sizes[1] < total * 0.5:
                    splitter.setSizes([int(total * 0.45), int(total * 0.55)])
        elif self._splitter_sizes_before_history is not None:
            splitter.setSizes(self._splitter_sizes_before_history)
            self._splitter_sizes_before_history = None
        self._sync_nav()

    def show_vehicle_history(self, vehicle_id: str):
        """Open the History tab on one vehicle (e.g. from a double-clicked event)."""
        self.right_tabs.setCurrentWidget(self.history_pane)
        self.history_pane.show_vehicle(vehicle_id)

    def _on_grid_layout_changed(self, per_side: int):
        """Remember the chosen grid layout for the next start."""
        self.settings['multicam_grid_layout'] = per_side
        action = getattr(self, '_layout_actions', {}).get(per_side)
        if action is not None:
            action.setChecked(True)
        try:
            from desktop.settings import update_setting
            update_setting('multicam_grid_layout', per_side)
        except Exception as e:
            logger.warning(f"Could not save grid layout: {e}")

    def _on_cameras_changed(self):
        """Cameras were added, edited, removed, enabled/disabled or moved to another tile."""
        if hasattr(self.video_pane, 'refresh_assignments'):
            self.video_pane.refresh_assignments()
        self.history_pane.refresh_cameras()
        self.status_bar.showMessage(f"Monitoring {len(self.registry.enabled())} camera(s)", 5000)

    def _apply_camera_changes(self):
        """Push saved camera configuration to the running engine and refresh the views."""
        if self.engine is not None:
            try:
                self.engine.sync_cameras()
            except Exception as e:
                logger.error(f"Could not apply camera changes: {e}")
                QMessageBox.warning(self, "Cameras",
                                    f"The change was saved but could not be applied:\n{e}")
        self._on_cameras_changed()

    def _open_camera_manager(self, _checked: bool = False):
        """Open the camera list (add / edit / remove / enable / disable)."""
        from desktop.widgets.camera_manager_dialog import CameraManagerDialog
        dialog = CameraManagerDialog(self.registry, self.engine, self.settings, self)
        dialog.cameras_changed.connect(self._on_cameras_changed)
        dialog.exec()

    def _open_camera_auto_detect(self):
        """Open auto-detect dialog to find connected cameras (Iriun, USB webcams) and assign to screens."""
        from desktop.widgets.camera_detect_dialog import CameraDetectDialog
        dialog = CameraDetectDialog(self.registry, self.engine, self.settings, self)
        dialog.cameras_changed.connect(self._apply_camera_changes)
        dialog.exec()

    def _open_camera_settings(self, camera_id: str):
        """Open one camera's settings (from its tile)."""
        from desktop.widgets.camera_manager_dialog import CameraEditDialog
        cam = self.registry.get(camera_id)
        if cam is None:
            return
        dialog = CameraEditDialog(self.registry, cam, self.engine, parent=self)
        if dialog.exec() == CameraEditDialog.DialogCode.Accepted:
            self._apply_camera_changes()

    def _add_camera(self, tile_slot: Optional[int] = None):
        """Add a camera, optionally straight onto a specific dashboard tile."""
        from desktop.widgets.camera_manager_dialog import CameraEditDialog
        dialog = CameraEditDialog(
            self.registry, None, self.engine,
            int(self.settings.get('multicam_default_interval_ms', 250)), tile_slot, self)
        if dialog.exec() == CameraEditDialog.DialogCode.Accepted:
            self._apply_camera_changes()

    def _default_camera_name(self, source: str) -> str:
        """A readable, unique default name for a quick-started source."""
        if source.isdigit():
            base = f"Webcam {source}"
        elif "://" in source:
            host = source.split("://", 1)[1].split("/", 1)[0].rsplit("@", 1)[-1]
            base = f"IP Camera {host}"
        else:
            base = os.path.splitext(os.path.basename(source))[0] or "Video"
        existing = {c.name.lower() for c in self.registry.list()}
        name, n = base, 2
        while name.lower() in existing:
            name, n = f"{base} ({n})", n + 1
        return name

    def start_feed(self, source: str):
        """
        Quick-start a source from File > Camera Source: add it as a camera
        (or reuse the camera that already has this source) and enlarge it.
        """
        try:
            from multicam.camera_config import CameraConfig, redact_source, split_credentials

            source = str(source).strip()
            logger.info(f"Starting feed from: {redact_source(source)}")
            clean_source, _password = split_credentials(source)

            cam = next((c for c in self.registry.list() if c.source == clean_source), None)
            if cam is None:
                cam = self.registry.add(CameraConfig(
                    name=self._default_camera_name(clean_source), source=source,
                    inference_interval_ms=int(self.settings.get('multicam_default_interval_ms', 250))))
            elif not cam.enabled:
                self.registry.set_enabled(cam.camera_id, True)

            if self.engine is None:
                self._start_multicam()
            elif not self.engine._is_running:
                self.engine.start()
            self._apply_camera_changes()

            if hasattr(self.video_pane, 'show_camera'):
                self.video_pane.show_camera(cam.camera_id)
            self.status_bar.showMessage(f"Feed active: {cam.name}")
            logger.info("Feed started successfully")

        except Exception as e:
            from multicam.camera_config import redact_text
            logger.error(f"Error starting feed: {redact_text(e)}", exc_info=True)
            QMessageBox.critical(self, "Error", f"Failed to start feed:\n{redact_text(e)}")

    def stop_feed(self):
        """Stop every camera feed and the detection pipeline cleanly."""
        try:
            if self.engine is not None:
                self.engine.stop()
            self.status_bar.showMessage("All feeds stopped")
            logger.info("Feeds stopped")

        except Exception as e:
            logger.error(f"Error stopping feeds: {e}")

    def resume_feeds(self, _checked: bool = False):
        """Start every enabled camera again after Stop All Feeds."""
        try:
            if self.engine is None:
                self._start_multicam()
            else:
                self.engine.start()
                self.status_bar.showMessage(f"Monitoring {len(self.registry.enabled())} camera(s)")
        except Exception as e:
            logger.error(f"Error starting feeds: {e}")
            QMessageBox.critical(self, "Error", f"Failed to start feeds:\n{str(e)}")

    # ------------------------------------------------------------------
    # Site map and speed alarms
    # ------------------------------------------------------------------

    def _init_site_map(self):
        from desktop.settings import get_settings_path
        from desktop.speed_monitor import SpeedMonitor
        from multicam.site_map import SiteMapStore
        self.site_map = SiteMapStore(get_settings_path().parent)
        self.speed_monitor = SpeedMonitor(self.site_map, self.history_store, self.registry, self)
        self.speed_monitor.alarms_raised.connect(self._on_speed_alarms)
        self.speed_monitor.analysis_changed.connect(self._update_speed_badge)
        QTimer.singleShot(0, self.speed_monitor.refresh)

    def _open_site_map(self, _checked: bool = False):
        """The site map window (one at a time; brought to the front when already open)."""
        if self.site_map_window is None:
            from desktop.widgets.site_map_window import SiteMapWindow
            self.site_map_window = SiteMapWindow(self.site_map, self.speed_monitor, self.registry,
                                                 self.settings, self)
            self.site_map_window.cameras_changed.connect(self._apply_camera_changes)
        self.site_map_window.settings = self.settings
        self.site_map_window.show()
        self.site_map_window.raise_()
        self.site_map_window.activateWindow()
        return self.site_map_window

    def _update_speed_badge(self):
        count = 0 if self.speed_monitor.demo else len(self.speed_monitor.open_alarms())
        self.speed_alarm_badge.setText(f"{count} speed alarm{'s' if count != 1 else ''}")
        self.speed_alarm_badge.setVisible(count > 0)
        if count == 0 and self._speed_banner and hasattr(self.video_pane, 'clear_banner'):
            self.video_pane.clear_banner()
            self._speed_banner = False

    def _on_speed_alarms(self, alarms):
        """New speed alarms: sound, banner, tray notice and an entry in the Events feed."""
        newest = alarms[0]
        text = (f"SPEED ALARM: {newest['plate']} drove {newest['from_name']} \u2192 {newest['to_name']} "
                f"({newest['distance_m'] / 1000:.2f} km) in {int(newest['seconds'] // 60)} min "
                f"{int(newest['seconds'] % 60)} s \u2248 {newest['speed_kmh']:g} km/h "
                f"(limit {newest['limit_kmh']:g} km/h)")
        if len(alarms) > 1:
            text += f" and {len(alarms) - 1} more"
        if hasattr(self.video_pane, 'show_banner'):
            self.video_pane.show_banner(text + "  -  open the Site Map to review", "red")
            self._speed_banner = True
        self.status_bar.showMessage(text, 15000)
        if self.system_tray:
            self.system_tray.showMessage(f"Speed alarm: {newest['plate']}", text,
                                         QSystemTrayIcon.MessageIcon.Critical, 10000)
        for alarm in alarms:
            self.event_pane.add_event({
                "event_type": "speed_alarm", "category": "alert", "timestamp": alarm["arrived"],
                "camera_name": alarm["to_name"], "plate_display": alarm["plate"],
                "message": (f"{alarm['from_name']} \u2192 {alarm['to_name']}: {alarm['speed_kmh']:g} km/h, "
                            f"limit {alarm['limit_kmh']:g} km/h"),
            })
        from PyQt6.QtWidgets import QApplication
        for delay in (0, 350, 700):                  # three short beeps
            QTimer.singleShot(delay, QApplication.beep)
        logger.warning(f"Speed alarm: {text}")

    def on_watchlist_hit(self, alert: Dict[str, Any]):
        """
        Handle watchlist hit notification.
        
        Args:
            alert: Alert data dict
        """
        if self.system_tray:
            title = f"Watchlist Alert: {alert.get('label', 'Unknown')}"
            message = alert.get('message', 'Vehicle detected')
            self.system_tray.showMessage(title, message, QSystemTrayIcon.MessageIcon.Warning, 5000)
        
        logger.info(f"Watchlist hit: {alert}")
    
    def on_sync_status_changed(self, online: bool):
        """
        Handle connectivity status change.
        
        Args:
            online: True if online, False if offline
        """
        if online:
            self._set_connection("Online", "success")
        else:
            self._set_connection("Offline", "danger")
    
    def closeEvent(self, event):
        """Handle window close event."""
        try:
            # Stop the preview and all threads, release resources
            if self.site_map_window is not None:
                self.site_map_window.close()
            if self.bridge is not None:
                self.bridge.detach()
            if hasattr(self.video_pane, 'shutdown'):
                self.video_pane.shutdown()
            self.stop_feed()
            if self.history_store is not None:
                self.history_store.close()

            # Hide system tray
            if self.system_tray:
                self.system_tray.hide()
            
            logger.info("Main window closed")
            event.accept()
            
        except Exception as e:
            logger.error(f"Error during close: {e}")
            event.accept()  # Close anyway