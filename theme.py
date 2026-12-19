"""Colours and stylesheet: one calm dark surface, one accent, nothing shouting."""

BG = "#0f1115"
PANEL = "#161a21"
PANEL_2 = "#1d222b"
BORDER = "#252b36"
TEXT = "#e7eaf0"
MUTED = "#8d95a6"
ACCENT = "#4c8dff"
ACCENT_DARK = "#3a6fd0"
USER_BUBBLE = "#2b4a86"
BOT_BUBBLE = "#1b2029"
DANGER = "#ff6b6b"

FONT = "Segoe UI"

QSS = f"""
* {{
    font-family: "{FONT}", "Segoe UI", "Tahoma", sans-serif;
    color: {TEXT};
}}
QMainWindow, QDialog {{
    background: {BG};
}}
#Header {{
    background: {PANEL};
    border-bottom: 1px solid {BORDER};
}}
#Avatar {{
    background: {ACCENT};
    color: white;
    border-radius: 18px;
    font-size: 17px;
    font-weight: 700;
}}
#Title {{
    font-size: 15px;
    font-weight: 700;
}}
#Status {{
    color: {MUTED};
    font-size: 11px;
}}
#Chat {{
    background: {BG};
    border: none;
}}
#Chat > QWidget > QWidget {{
    background: transparent;
}}
QScrollArea {{
    background: transparent;
    border: none;
}}
QScrollArea > QWidget > QWidget {{
    background: transparent;
}}
QScrollBar:vertical {{
    background: transparent;
    width: 8px;
    margin: 4px;
}}
QScrollBar::handle:vertical {{
    background: #333b48;
    border-radius: 4px;
    min-height: 30px;
}}
QScrollBar::add-line, QScrollBar::sub-line {{
    height: 0;
}}
#BubbleUser {{
    background: {USER_BUBBLE};
    border-radius: 14px;
    padding: 9px 13px;
    font-size: 13px;
}}
#BubbleBot {{
    background: {BOT_BUBBLE};
    border: 1px solid {BORDER};
    border-radius: 14px;
    padding: 9px 13px;
    font-size: 13px;
}}
#BubbleTool {{
    background: {PANEL_2};
    border: 1px dashed {BORDER};
    border-radius: 10px;
    padding: 6px 11px;
    color: {MUTED};
    font-size: 11px;
}}
#Time {{
    color: #5c6472;
    font-size: 10px;
}}
#Composer {{
    background: {PANEL};
    border-top: 1px solid {BORDER};
}}
QLineEdit {{
    background: {PANEL_2};
    border: 1px solid {BORDER};
    border-radius: 12px;
    padding: 9px 12px;
    font-size: 13px;
    selection-background-color: {ACCENT};
}}
QLineEdit:focus {{
    border: 1px solid {ACCENT};
}}
QPushButton {{
    background: {PANEL_2};
    border: 1px solid {BORDER};
    border-radius: 11px;
    padding: 8px 12px;
    font-size: 13px;
}}
QPushButton:hover {{
    background: #232a35;
}}
QPushButton:pressed {{
    background: #2a323f;
}}
QPushButton#Primary {{
    background: {ACCENT};
    border: 1px solid {ACCENT};
    color: white;
    font-weight: 600;
}}
QPushButton#Primary:hover {{
    background: {ACCENT_DARK};
}}
QPushButton#Icon {{
    padding: 6px;
    border-radius: 11px;
    font-size: 15px;
}}
QPushButton#Danger {{
    background: #3a1f22;
    border: 1px solid #6b2b30;
    color: #ffb3b3;
}}
QToolButton {{
    background: transparent;
    border: none;
    padding: 6px;
    border-radius: 8px;
}}
QToolButton:hover {{
    background: {PANEL_2};
}}
QLabel#Section {{
    color: {MUTED};
    font-size: 11px;
    font-weight: 600;
    padding-top: 6px;
}}
QLabel#Hint {{
    color: {MUTED};
    font-size: 11px;
}}
QLabel#Warn {{
    color: #ffcc66;
    font-size: 11px;
}}
QCheckBox {{
    font-size: 12px;
    spacing: 8px;
}}
QCheckBox::indicator {{
    width: 16px;
    height: 16px;
    border-radius: 5px;
    border: 1px solid {BORDER};
    background: {PANEL_2};
}}
QCheckBox::indicator:checked {{
    background: {ACCENT};
    border: 1px solid {ACCENT};
}}
QComboBox {{
    background: {PANEL_2};
    border: 1px solid {BORDER};
    border-radius: 9px;
    padding: 6px 10px;
    font-size: 12px;
}}
QComboBox QAbstractItemView {{
    background: {PANEL_2};
    border: 1px solid {BORDER};
    selection-background-color: {ACCENT};
}}
QMenu {{
    background: {PANEL};
    border: 1px solid {BORDER};
    padding: 6px;
}}
QMenu::item {{
    padding: 7px 22px;
    border-radius: 7px;
}}
QMenu::item:selected {{
    background: {PANEL_2};
}}
QTextBrowser {{
    background: {PANEL_2};
    border: 1px solid {BORDER};
    border-radius: 10px;
}}
"""
