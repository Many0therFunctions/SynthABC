"""The dark Synthesizer V-like look: one palette for the painted views and one style sheet for the widgets."""

from PySide6.QtGui import QColor, QFont, QGuiApplication, QPalette
from PySide6.QtWidgets import QApplication, QStyleFactory

from ..config import UI_FONT_POINTS

C = {
    "window": "#2b2b2b", "panel": "#303030", "header": "#2b2b2b", "border": "#1e1e1e",
    "text": "#d8d8d8", "dim": "#8f8f8f", "faint": "#6a6a6a", "accent": "#8cc63f",
    "input": "#232323", "input_border": "#3d3d3d", "button": "#3a3a3a", "button_hover": "#464646",
    # timelines
    "ruler": "#2a2a2a", "ruler_text": "#c4c4c4", "ruler_tick": "#5c5c5c",
    "lane": "#2e2e2e", "lane_selected": "#363636", "lane_line": "#3b3b3b", "lane_bar": "#454545",
    "row_white": "#343434", "row_black": "#2c2c2c", "row_c": "#3a3a3a", "past_end": "#232323",
    "line_bar": "#525252", "line_beat": "#3f3f3f", "line_snap": "#373737",
    "key_white": "#e4e4e4", "key_black": "#262626", "key_edge": "#a5a5a5", "key_label": "#8a8a8a", "key_label_c": "#3a3a3a",
    "key_hover": "#8cc63f",
    "playhead": "#ffffff", "selection": "#ffffff", "marquee": "#8cc63f",
    "chord": "#cfcfcf", "chord_bg": "#3a3a3a", "section": "#e0e0e0", "section_bg": "#3d4a30", "key_change": "#f0c060",
    "warp": "#f29e4c",                 # tempo-map markers (the orange of a DAW's warp markers)
    "track_selected": "#3a3a3a", "track": "#313131", "mute_on": "#d9534f", "solo_on": "#e3b341",
}

TRACK_COLORS = {"Vocal": "#8cc63f", "Ins": "#e3b341"}
AUDIO_COLORS = ("#3d8fd6", "#d9534f", "#9b6cd1", "#3cb4a8", "#d97c3d")


def color(name, alpha=None):
    c = QColor(C.get(name, name))
    if alpha is not None:
        c.setAlpha(alpha)
    return c


STYLE = f"""
QWidget {{ background: {C['panel']}; color: {C['text']}; }}
QMainWindow, QMainWindow::separator {{ background: {C['window']}; }}
QMenuBar {{ background: {C['window']}; color: {C['text']}; padding: 2px; }}
QMenuBar::item {{ padding: 4px 10px; background: transparent; }}
QMenuBar::item:selected {{ background: {C['button_hover']}; }}
QMenu {{ background: #2f2f2f; border: 1px solid {C['border']}; padding: 4px; }}
QMenu::item {{ padding: 5px 26px 5px 22px; }}
QMenu::item:selected {{ background: #3f4f30; }}
QMenu::item:disabled {{ color: {C['faint']}; }}
QMenu::separator {{ height: 1px; background: #444; margin: 4px 8px; }}
QToolTip {{ background: #1f1f1f; color: {C['text']}; border: 1px solid #444; padding: 4px; }}
QLabel {{ background: transparent; }}
QLabel[role="title"] {{ font-size: 15px; font-weight: 600; color: #ececec; }}
QLabel[role="section"] {{ font-size: 13px; font-weight: 600; color: #e4e4e4; padding-top: 6px; }}
QLabel[role="dim"] {{ color: {C['dim']}; }}
QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox, QPlainTextEdit, QListWidget {{
    background: {C['input']}; border: 1px solid {C['input_border']}; border-radius: 2px; padding: 4px 6px;
    selection-background-color: #4a6a2a; }}
QComboBox::drop-down {{ border: none; width: 22px; }}
QComboBox QAbstractItemView {{ background: #262626; border: 1px solid #444; selection-background-color: #3f4f30; }}
QPushButton {{ background: {C['button']}; border: 1px solid #262626; border-radius: 2px; padding: 6px 12px; }}
QPushButton:hover {{ background: {C['button_hover']}; }}
QPushButton:pressed {{ background: #505050; }}
QPushButton:disabled {{ color: {C['faint']}; }}
QPushButton[role="accent"] {{ background: #4d6b2c; }}
QToolButton {{ background: transparent; border: none; border-radius: 3px; padding: 3px; }}
QToolButton:hover {{ background: #404040; }}
QToolButton:checked {{ background: #4a4a4a; }}
QCheckBox {{ background: transparent; spacing: 8px; }}
QCheckBox::indicator {{ width: 14px; height: 14px; border: 1px solid #5a5a5a; background: {C['input']}; }}
QCheckBox::indicator:checked {{ background: {C['accent']}; border-color: {C['accent']}; }}
QScrollBar:horizontal {{ background: {C['window']}; height: 10px; margin: 0; }}
QScrollBar:vertical {{ background: {C['window']}; width: 10px; margin: 0; }}
QScrollBar::handle {{ background: #5b5b5b; border-radius: 3px; min-width: 24px; min-height: 24px; margin: 2px; }}
QScrollBar::handle:hover {{ background: #747474; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
QSlider::groove:horizontal {{ height: 3px; background: #4a4a4a; }}
QSlider::sub-page:horizontal {{ background: {C['accent']}; }}
QSlider::handle:horizontal {{ background: #dcdcdc; width: 10px; margin: -5px 0; border-radius: 5px; }}
QSplitter::handle {{ background: {C['border']}; }}
QSplitter::handle:vertical {{ height: 3px; }}
QSplitter::handle:horizontal {{ width: 3px; }}
QStatusBar {{ background: {C['window']}; color: {C['dim']}; }}
QStatusBar QLabel {{ color: {C['dim']}; }}
QFrame[role="line"] {{ background: #3c3c3c; max-height: 1px; }}
QListWidget::item {{ padding: 4px; }}
QListWidget::item:selected {{ background: #3f4f30; color: #f0f0f0; }}
QTabBar::tab {{ background: {C['button']}; padding: 5px 12px; }}
QTabBar::tab:selected {{ background: #4a4a4a; }}
"""


def ignore_desktop_fonts():
    """Call before the QApplication exists. The desktop's platform theme also sets a font per widget class (QLabel,
    QPushButton, QMenu, the drop-down items "QComboMenuItem", ...: Arial 16 pt on this desktop) and puts them back on
    every setStyle and theme change, over app.setFont(). Labels, buttons and menus then came out at 16 pt beside 9.5 pt
    combo boxes, and a drop-down's 16 pt items were cut off in a popup sized for the combo's 9.5 pt text. The app sets
    its own palette and font, so it takes neither from the desktop."""
    QGuiApplication.setDesktopSettingsAware(False)


def apply(app: QApplication):
    app.setStyle(QStyleFactory.create("Fusion"))
    pal = QPalette()
    for role, value in ((QPalette.Window, C["panel"]), (QPalette.WindowText, C["text"]), (QPalette.Base, C["input"]),
                        (QPalette.AlternateBase, C["panel"]), (QPalette.Text, C["text"]), (QPalette.Button, C["button"]),
                        (QPalette.ButtonText, C["text"]), (QPalette.Highlight, "#4a6a2a"), (QPalette.HighlightedText, "#ffffff"),
                        (QPalette.ToolTipBase, "#1f1f1f"), (QPalette.ToolTipText, C["text"])):
        pal.setColor(role, QColor(value))
    pal.setColor(QPalette.Disabled, QPalette.Text, QColor(C["faint"]))
    pal.setColor(QPalette.Disabled, QPalette.ButtonText, QColor(C["faint"]))
    app.setPalette(pal)
    font = QFont(app.font())
    font.setPointSizeF(UI_FONT_POINTS)
    app.setFont(font)
    app.setStyleSheet(STYLE)
