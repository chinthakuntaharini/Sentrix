"""
Sentrix desktop theme.

One place for the colours, type and control styling of the desktop application.
Widgets do not carry their own colours: they are styled by the application
stylesheet below, and express state through a few dynamic properties:

    tone     on labels          muted | success | warning | danger | accent
    variant  on push buttons    primary | danger | segment | link
    role     on frames/labels   card | vsep | separator | title | caption | value | ...

Use `set_tone()` / `set_variant()` to change them at runtime (they re-polish the
widget so the stylesheet is applied again).

The look is a dark graphite workstation with a restrained amber accent. Amber is
an interaction colour (active navigation, selected layout, selected tile, focus),
never a fill for whole panels.
"""

from PyQt6.QtCore import QRect, Qt
from PyQt6.QtGui import QColor, QFont, QPalette, QPen
from PyQt6.QtWidgets import QApplication, QStyledItemDelegate, QTableView, QWidget

# -- palette -------------------------------------------------------------
BG = "#111315"            # window background, gutters between panels
PANEL = "#1B1E21"         # primary panels (navigation, toolbars, cards)
BASE = "#17191C"          # table and list bodies
SURFACE = "#25292D"       # raised controls: buttons
SURFACE_HOVER = "#2D3237"
SURFACE_PRESSED = "#212528"
INPUT = "#202428"         # text inputs
TILE_HEADER = "#191C1F"   # camera tile header strip
BORDER = "#353A40"        # primary divider
BORDER_SUBTLE = "#2B3035"
BORDER_STRONG = "#4A5058"
TEXT = "#E6E7E8"
TEXT_2 = "#A0A6AE"
TEXT_3 = "#7F8790"
ACCENT = "#F2A43A"        # amber: selection and active state only
PRIMARY = ACCENT          # alias for primary accent
ACCENT_HOVER = "#F5B358"
ACCENT_PRESSED = "#D98F2B"
ON_ACCENT = "#181A1C"     # text on amber controls
SELECTION = "#3A3122"     # selected rows / menu items (amber-tinted)
SUCCESS = "#72C58A"
WARNING = "#D9A84E"
DANGER = "#D76C68"

VIDEO_BG = "#101214"      # camera tiles
ROW_ALT = "#1E2124"
ROW_DANGER = "#40262A"    # watchlist hit, errors
ROW_WARNING = "#3A3322"   # low confidence, needs review
ROW_INFO = "#22303F"      # entry / exit
ROW_SUCCESS = "#22332A"

TONES = {"muted": TEXT_3, "success": SUCCESS, "warning": WARNING, "danger": DANGER, "accent": ACCENT}

FONT_FAMILY = "Segoe UI"
MONO_FAMILY = "Consolas"
FONT_SIZE = 9             # points


def ui_font(size: float = FONT_SIZE, bold: bool = False, weight: QFont.Weight = None) -> QFont:
    font = QFont(FONT_FAMILY)
    font.setPointSizeF(float(size))
    if weight is not None:
        font.setWeight(weight)
    elif bold:
        font.setWeight(QFont.Weight.DemiBold)
    return font


def mono_font(size: float = FONT_SIZE, bold: bool = False) -> QFont:
    font = QFont(MONO_FAMILY)
    font.setPointSizeF(float(size))
    font.setStyleHint(QFont.StyleHint.Monospace)
    if bold:
        font.setWeight(QFont.Weight.DemiBold)
    return font


class _SpacedDelegate(QStyledItemDelegate):
    """Breathing room per column and a hairline under each row (instead of zebra stripes)."""

    def sizeHint(self, option, index):
        size = super().sizeHint(option, index)
        size.setWidth(size.width() + 6)
        return size

    def paint(self, painter, option, index):
        super().paint(painter, option, index)
        painter.save()
        painter.setPen(QPen(QColor(BORDER_SUBTLE), 1))
        rect: QRect = option.rect
        painter.drawLine(rect.left(), rect.bottom(), rect.right(), rect.bottom())
        painter.restore()


def style_table(table: QTableView, row_height: int = 30) -> None:
    """The shared look of data tables: no grid, hairline row separators, quiet headers."""
    table.setItemDelegate(_SpacedDelegate(table))
    table.setShowGrid(False)
    table.setWordWrap(False)
    table.setAlternatingRowColors(False)
    table.setTextElideMode(Qt.TextElideMode.ElideRight)
    table.verticalHeader().setVisible(False)
    table.verticalHeader().setDefaultSectionSize(row_height)
    header = table.horizontalHeader()
    header.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
    header.setHighlightSections(False)
    # Columns sized to their contents are re-measured on every cell change. Measuring all
    # rows (Qt's default: up to 1000) through this Python delegate costs milliseconds per
    # change on the GUI thread, and while that runs the capture and detection threads wait
    # for the interpreter: a table that fills up would slow the video down. The rows on
    # screen are enough to size a column.
    header.setResizeContentsPrecision(0)
    header.setMinimumSectionSize(56)
    header.setFixedHeight(34)


def _repolish(widget: QWidget) -> None:
    style = widget.style()
    style.unpolish(widget)
    style.polish(widget)
    widget.update()


def set_tone(widget: QWidget, tone: str = "") -> None:
    """Colour a label by meaning ('' = normal text)."""
    if widget.property("tone") != tone:
        widget.setProperty("tone", tone)
        _repolish(widget)


def set_variant(widget: QWidget, variant: str = "") -> None:
    if widget.property("variant") != variant:
        widget.setProperty("variant", variant)
        _repolish(widget)


STYLESHEET = f"""
* {{ outline: 0; }}
QWidget {{ color: {TEXT}; }}      /* family and size come from the application font, so setFont() still works */
QMainWindow, QDialog {{ background: {BG}; }}
QToolTip {{ background: {SURFACE}; color: {TEXT}; border: 1px solid {BORDER_STRONG}; padding: 4px 6px; }}

/* text */
QLabel {{ background: transparent; }}
QLabel[role="title"] {{ font-size: 11pt; font-weight: 600; }}
QLabel[role="caption"] {{ color: {TEXT_2}; font-size: 8.5pt; }}
QLabel[role="value"] {{ font-size: 10.5pt; font-weight: 600; }}
QLabel[role="banner"] {{ font-weight: 600; }}
QLabel[role="brand"] {{ font-size: 13pt; font-weight: 700; letter-spacing: 1px; }}
QLabel[role="brand-sub"] {{ color: {TEXT_2}; font-size: 10.5pt; }}
QLabel[role="section"] {{ color: {ACCENT}; font-size: 10.5pt; font-weight: 600; }}
QLabel[role="field"] {{ color: {TEXT_2}; }}
QLabel[role="empty-title"] {{ color: {TEXT}; font-size: 10.5pt; }}
QLabel[role="empty-text"] {{ color: {TEXT_3}; }}
QLabel[role="clock-date"] {{ color: {TEXT_2}; font-size: 8.5pt; }}
QLabel[role="clock-time"] {{ color: {TEXT}; font-size: 9.5pt; }}
/* meaning colours win over role colours */
QLabel[tone="muted"] {{ color: {TEXT_3}; }}
QLabel[tone="success"] {{ color: {SUCCESS}; }}
QLabel[tone="warning"] {{ color: {WARNING}; }}
QLabel[tone="danger"] {{ color: {DANGER}; }}
QLabel[tone="accent"] {{ color: {ACCENT}; }}

/* menus */
QMenuBar {{ background: {BG}; border-bottom: 1px solid {BORDER}; padding: 2px 6px; }}
QMenuBar::item {{ background: transparent; color: {TEXT_2}; padding: 5px 10px; border-radius: 4px; }}
QMenuBar::item:selected, QMenuBar::item:pressed {{ background: {SURFACE}; color: {TEXT}; }}
QMenu {{ background: {PANEL}; border: 1px solid {BORDER}; padding: 4px; }}
QMenu::item {{ padding: 6px 28px 6px 22px; border-radius: 3px; }}
QMenu::item:selected {{ background: {SELECTION}; }}
QMenu::item:disabled {{ color: {TEXT_3}; }}
QMenu::separator {{ height: 1px; background: {BORDER_SUBTLE}; margin: 4px 6px; }}

/* buttons */
QPushButton {{
    background: {SURFACE}; border: 1px solid {BORDER}; border-radius: 4px;
    padding: 5px 14px; min-height: 20px;
}}
QPushButton:hover {{ background: {SURFACE_HOVER}; border-color: {BORDER_STRONG}; }}
QPushButton:pressed {{ background: {SURFACE_PRESSED}; }}
QPushButton:focus {{ border-color: {ACCENT}; }}
QPushButton:disabled {{ color: {TEXT_3}; background: {PANEL}; border-color: {BORDER_SUBTLE}; }}
QPushButton[variant="primary"] {{ background: {ACCENT}; border-color: {ACCENT}; color: {ON_ACCENT}; font-weight: 600; }}
QPushButton[variant="primary"]:hover {{ background: {ACCENT_HOVER}; border-color: {ACCENT_HOVER}; }}
QPushButton[variant="primary"]:pressed {{ background: {ACCENT_PRESSED}; }}
QPushButton[variant="primary"]:disabled {{ background: {SURFACE}; border-color: {BORDER}; color: {TEXT_3}; }}
QPushButton[variant="danger"] {{ color: {DANGER}; }}
QPushButton[variant="danger"]:hover {{ border-color: {DANGER}; }}
QPushButton[variant="link"] {{ background: transparent; border: none; color: {ACCENT}; padding: 2px 4px; }}
QPushButton[variant="link"]:hover {{ color: {ACCENT_HOVER}; }}
/* camera layout selector: separate compact buttons, the chosen one filled amber */
QPushButton[variant="segment"] {{
    background: {SURFACE}; border: 1px solid {BORDER_SUBTLE}; border-radius: 4px;
    padding: 4px 14px; color: {TEXT}; min-width: 36px;
}}
QPushButton[variant="segment"]:hover {{ background: {SURFACE_HOVER}; border-color: {BORDER_STRONG}; }}
QPushButton[variant="segment"]:checked {{
    background: {ACCENT}; color: {ON_ACCENT}; border-color: {ACCENT}; font-weight: 600;
}}
QPushButton[variant="segment"]:checked:hover {{ background: {ACCENT_HOVER}; border-color: {ACCENT_HOVER}; }}

/* top navigation */
QToolButton[role="nav"] {{
    background: transparent; border: none; border-top: 3px solid transparent;
    border-bottom: 3px solid transparent; color: {TEXT_2}; padding: 0 12px; font-size: 10pt;
}}
QToolButton[role="nav"]:hover {{ color: {TEXT}; background: {SURFACE_PRESSED}; }}
QToolButton[role="nav"]:pressed, QToolButton[role="nav"]:open {{ background: {SURFACE}; color: {TEXT}; }}
/* a checked tool button also counts as pressed: keep the active item flat */
QToolButton[role="nav"]:checked {{ color: {ACCENT}; border-bottom-color: {ACCENT}; background: transparent; }}
QToolButton[role="nav"]::menu-indicator {{ image: none; width: 0; }}

/* inputs */
QLineEdit, QSpinBox, QDoubleSpinBox, QDateTimeEdit, QComboBox, QPlainTextEdit, QTextEdit {{
    background: {INPUT}; border: 1px solid {BORDER}; border-radius: 4px; padding: 5px 8px;
    selection-background-color: {SELECTION}; selection-color: {TEXT}; min-height: 18px;
}}
QLineEdit:hover, QSpinBox:hover, QDoubleSpinBox:hover, QDateTimeEdit:hover, QComboBox:hover {{ border-color: {BORDER_STRONG}; }}
QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QDateTimeEdit:focus, QComboBox:focus,
QPlainTextEdit:focus, QTextEdit:focus {{ border-color: {ACCENT}; }}
QLineEdit:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled, QDateTimeEdit:disabled, QComboBox:disabled {{
    color: {TEXT_3}; background: {PANEL};
}}
QComboBox::drop-down {{ border: none; width: 20px; }}
QComboBox QAbstractItemView {{
    background: {PANEL}; border: 1px solid {BORDER}; selection-background-color: {SELECTION};
    selection-color: {TEXT}; outline: 0;
}}
QCheckBox, QRadioButton {{ spacing: 6px; background: transparent; }}
QSlider::groove:horizontal {{ height: 4px; background: {BORDER}; border-radius: 2px; }}
QSlider::sub-page:horizontal {{ background: {ACCENT}; border-radius: 2px; }}
QSlider::handle:horizontal {{ width: 12px; margin: -5px 0; border-radius: 6px; background: {TEXT}; }}

/* tabs: muted labels, amber text and underline on the active one */
QTabWidget::pane {{ border: none; border-top: 1px solid {BORDER_SUBTLE}; background: {PANEL}; }}
QTabBar {{ background: transparent; }}
QTabBar::tab {{
    background: transparent; color: {TEXT_2}; padding: 9px 16px; margin-right: 2px;
    border: none; border-bottom: 2px solid transparent;
}}
QTabBar::tab:hover {{ color: {TEXT}; }}
QTabBar::tab:selected {{ color: {ACCENT}; border-bottom-color: {ACCENT}; }}
QTabWidget[role="panel-tabs"]::pane {{ background: transparent; }}
QTabWidget[role="panel-tabs"] > QTabBar::tab {{ padding: 11px 18px; font-size: 10.5pt; }}
QTabWidget[role="sub-tabs"]::pane {{ background: transparent; }}
QTabWidget[role="sub-tabs"] > QTabBar::tab {{ padding: 8px 16px; }}

/* tables and lists */
QTableView, QTableWidget, QListView, QListWidget, QTreeView {{
    background: {BASE}; alternate-background-color: {ROW_ALT}; border: 1px solid {BORDER_SUBTLE};
    border-radius: 3px; gridline-color: transparent; selection-background-color: {SELECTION};
    selection-color: {TEXT};
}}
QHeaderView {{ background: {PANEL}; border: none; }}
QHeaderView::section {{
    background: {PANEL}; color: {TEXT}; padding: 6px 7px; border: none;
    border-bottom: 1px solid {BORDER}; border-right: 1px solid {BORDER_SUBTLE};
}}
QHeaderView::section:last {{ border-right: none; }}
QHeaderView::section:hover {{ color: {ACCENT}; }}
QTableCornerButton::section {{ background: {PANEL}; border: none; }}

/* scroll bars */
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 0; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 0; }}
QScrollBar::handle {{ background: {BORDER_STRONG}; border-radius: 3px; min-height: 28px; min-width: 28px; margin: 2px; }}
QScrollBar::handle:hover {{ background: {TEXT_3}; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
QScrollArea {{ border: none; background: transparent; }}

/* structure */
QSplitter::handle {{ background: {BORDER}; }}
QSplitter::handle:horizontal {{ width: 1px; }}
QSplitter::handle:vertical {{ height: 1px; }}
QSplitter#workspace::handle {{ background: transparent; }}
QSplitter#workspace::handle:horizontal {{ width: 8px; }}
QSplitter#workspace::handle:vertical {{ height: 8px; }}
QSplitter#workspace::handle:hover {{ background: {BORDER_SUBTLE}; }}
QGroupBox {{
    border: none; border-top: 1px solid {BORDER}; margin-top: 16px; padding-top: 10px; font-weight: 600;
}}
QGroupBox::title {{ subcontrol-origin: margin; left: 0; padding: 0 6px 0 0; color: {TEXT_2}; }}
QStatusBar {{ background: {BG}; border-top: 1px solid {BORDER}; color: {TEXT_2}; }}
QStatusBar::item {{ border: none; }}
QStatusBar QLabel {{ color: {TEXT_2}; padding: 0 8px; }}
QStatusBar[role="inline"] {{ background: transparent; border: none; color: {TEXT_3}; min-height: 16px; }}
QProgressBar {{
    background: {SURFACE}; border: none; border-radius: 2px; text-align: center; color: {TEXT_2};
    min-height: 4px;
}}
QProgressBar::chunk {{ background: {ACCENT}; border-radius: 2px; }}
QProgressBar[meter="true"] {{ max-height: 4px; min-height: 4px; }}
QProgressBar[meter="true"][level="good"]::chunk {{ background: {SUCCESS}; }}
QProgressBar[meter="true"][level="warn"]::chunk {{ background: {WARNING}; }}
QProgressBar[meter="true"][level="bad"]::chunk {{ background: {DANGER}; }}
QFrame[role="separator"] {{ background: {BORDER_SUBTLE}; max-height: 1px; min-height: 1px; border: none; }}
QFrame[role="vsep"] {{ background: {BORDER_SUBTLE}; max-width: 1px; min-width: 1px; border: none; }}
QFrame[role="card"] {{ background: {PANEL}; border: 1px solid {BORDER_SUBTLE}; border-radius: 4px; }}
QFrame[role="pill"] {{ background: {SURFACE_PRESSED}; border: 1px solid {BORDER_SUBTLE}; border-radius: 4px; }}
QFrame[role="dot"] {{ border-radius: 4px; border: none; }}
QFrame[role="dot"][tone="success"] {{ background: {SUCCESS}; }}
QFrame[role="dot"][tone="warning"] {{ background: {WARNING}; }}
QFrame[role="dot"][tone="danger"] {{ background: {DANGER}; }}
QFrame[role="dot"][tone="muted"] {{ background: {TEXT_3}; }}
QWidget[role="toolbar"] {{ background: {BG}; }}
QWidget[role="panel"] {{ background: {PANEL}; }}
QLabel[role="snapshot"] {{ background: {VIDEO_BG}; border: 1px solid {BORDER_SUBTLE}; border-radius: 3px; color: {TEXT_3}; }}
QFrame[role="preview-box"] {{ background: {BASE}; border: 1px solid {BORDER_SUBTLE}; border-radius: 4px; }}
QCalendarWidget QWidget {{ background: {PANEL}; alternate-background-color: {SURFACE}; }}
QDialogButtonBox QPushButton {{ min-width: 72px; }}
"""


def apply_theme(app: QApplication = None) -> None:
    """Apply the Sentrix look to the whole application (safe to call more than once)."""
    app = app or QApplication.instance()
    if app is None or app.property("sentrix_theme"):
        return
    app.setStyle("Fusion")
    palette = QPalette()
    for role, colour in (
            (QPalette.ColorRole.Window, BG), (QPalette.ColorRole.WindowText, TEXT),
            (QPalette.ColorRole.Base, BASE), (QPalette.ColorRole.AlternateBase, ROW_ALT),
            (QPalette.ColorRole.Text, TEXT), (QPalette.ColorRole.Button, SURFACE),
            (QPalette.ColorRole.ButtonText, TEXT), (QPalette.ColorRole.ToolTipBase, SURFACE),
            (QPalette.ColorRole.ToolTipText, TEXT), (QPalette.ColorRole.Highlight, SELECTION),
            (QPalette.ColorRole.HighlightedText, TEXT), (QPalette.ColorRole.PlaceholderText, TEXT_3),
            (QPalette.ColorRole.Link, ACCENT), (QPalette.ColorRole.BrightText, TEXT)):
        palette.setColor(role, QColor(colour))
    for role in (QPalette.ColorRole.WindowText, QPalette.ColorRole.Text, QPalette.ColorRole.ButtonText):
        palette.setColor(QPalette.ColorGroup.Disabled, role, QColor(TEXT_3))
    app.setPalette(palette)
    app.setFont(ui_font())
    app.setStyleSheet(STYLESHEET)
    app.setProperty("sentrix_theme", True)
