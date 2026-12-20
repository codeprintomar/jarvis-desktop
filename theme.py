"""Colours, fonts and stylesheet: one calm dark surface, one accent, nothing shouting."""
from __future__ import annotations

from pathlib import Path

BG = "#0a0e17"
PANEL = "#111726"
PANEL_2 = "#182034"
PANEL_3 = "#1f2942"
BORDER = "#243049"
TEXT = "#eef2ff"
MUTED = "#8b95ad"
ACCENT = "#4f7cff"
ACCENT_2 = "#8b5cf6"
ACCENT_DARK = "#3b62d6"
USER_BUBBLE = "#2b4fbf"
BOT_BUBBLE = "#141b2b"
DANGER = "#ff6b6b"
OK = "#3ddc97"

FONT = "Tajawal"
FONT_FILES = ("Tajawal-Regular.ttf", "Tajawal-Medium.ttf", "Tajawal-Bold.ttf")


def font_dir() -> Path:
    return Path(__file__).resolve().parent / "assets" / "fonts"


def install_fonts() -> list[str]:
    """Load the bundled Arabic font so every Windows machine looks the same."""
    global FONT
    loaded: list[str] = []
    try:
        from PyQt5.QtGui import QFontDatabase
        for name in FONT_FILES:
            path = font_dir() / name
            if not path.exists():
                continue
            if QFontDatabase.addApplicationFont(str(path)) >= 0:
                loaded.append(name)
    except Exception:
        return loaded
    if loaded:
        FONT = "Tajawal"
    return loaded


QSS = f"""
* {{
    font-family: "{FONT}", "Segoe UI", "Tahoma", sans-serif;
    color: {TEXT};
    outline: none;
}}
QMainWindow, QDialog, QWidget#Root {{
    background: {BG};
}}
QToolTip {{
    background: {PANEL_2};
    color: {TEXT};
    border: 1px solid {BORDER};
    border-radius: 8px;
    padding: 6px 9px;
    font-size: 12px;
}}

/* ---------------------------------------------------------------- rail */
#Sidebar {{
    background: {PANEL};
    border-right: 1px solid {BORDER};
}}
#SidebarLogo {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
                                stop:0 {ACCENT}, stop:1 {ACCENT_2});
    border-radius: 16px;
    color: white;
    font-size: 17px;
    font-weight: 700;
}}
QPushButton#Rail {{
    background: transparent;
    border: none;
    border-radius: 12px;
    padding: 9px;
}}
QPushButton#Rail:hover {{
    background: {PANEL_2};
}}
QPushButton#RailItem {{
    background: transparent;
    border: 1px solid transparent;
    border-radius: 12px;
    padding: 6px 10px 6px 30px;
    font-size: 12px;
    text-align: right;
}}
QPushButton#RailItem:hover {{
    background: {PANEL_2};
}}
QPushButton#RailItemActive {{
    background: rgba(79, 124, 255, 0.16);
    border: 1px solid rgba(79, 124, 255, 0.55);
    border-radius: 12px;
    padding: 6px 10px 6px 30px;
    font-size: 12px;
    font-weight: 700;
    text-align: right;
}}
QPlainTextEdit {{
    background: {PANEL_2};
    border: 1px solid {BORDER};
    border-radius: 11px;
    padding: 8px;
    font-size: 12px;
}}
QPushButton#Rail:checked {{
    background: {PANEL_2};
    border: 1px solid {BORDER};
}}

/* --------------------------------------------------------------- header */
#Header {{
    background: {PANEL};
    border-bottom: 1px solid {BORDER};
}}
#Avatar {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
                                stop:0 {ACCENT}, stop:1 {ACCENT_2});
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
#Chip {{
    background: {PANEL_2};
    border: 1px solid {BORDER};
    border-radius: 10px;
    color: {MUTED};
    font-size: 11px;
    padding: 3px 9px;
}}
#DayNumber {{
    color: {TEXT};
    font-size: 30px;
    font-weight: 700;
}}
#ChipOk {{
    background: rgba(61, 220, 151, 0.12);
    border: 1px solid rgba(61, 220, 151, 0.4);
    border-radius: 10px;
    color: {OK};
    font-size: 11px;
    padding: 3px 10px;
}}
#ChipWarn {{
    background: rgba(255, 180, 84, 0.12);
    border: 1px solid rgba(255, 180, 84, 0.4);
    border-radius: 10px;
    color: #ffb454;
    font-size: 11px;
    padding: 3px 10px;
}}
#ChipAccent {{
    background: rgba(79, 124, 255, 0.16);
    border: 1px solid rgba(79, 124, 255, 0.45);
    border-radius: 10px;
    color: #b9caff;
    font-size: 11px;
    padding: 3px 9px;
}}

/* ----------------------------------------------------------------- chat */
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
    width: 10px;
    margin: 6px 2px;
}}
QScrollBar::handle:vertical {{
    background: #2b3752;
    border-radius: 5px;
    min-height: 34px;
}}
QScrollBar::handle:vertical:hover {{
    background: #38476a;
}}
QScrollBar::add-line, QScrollBar::sub-line {{
    height: 0;
}}
QScrollBar::add-page, QScrollBar::sub-page {{
    background: transparent;
}}

#BubbleUser {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
                                stop:0 {USER_BUBBLE}, stop:1 #5a3fc0);
    border-radius: 16px;
    padding: 11px 15px;
    font-size: 13px;
}}
#BubbleBot {{
    background: {BOT_BUBBLE};
    border: 1px solid {BORDER};
    border-radius: 16px;
    padding: 11px 15px;
    font-size: 13px;
}}
#BubbleTool {{
    background: {PANEL_2};
    border: 1px dashed {BORDER};
    border-radius: 12px;
    padding: 7px 12px;
    color: {MUTED};
    font-size: 11px;
}}
#Time {{
    color: #5c6472;
    font-size: 10px;
    padding: 0 4px;
}}

/* ------------------------------------------------------------- composer */
#Composer {{
    background: {PANEL};
    border-top: 1px solid {BORDER};
}}
#ComposerBox {{
    background: {PANEL_2};
    border: 1px solid {BORDER};
    border-radius: 18px;
}}
#ComposerBox:focus-within {{
    border: 1px solid {ACCENT};
}}
QLineEdit#ComposerInput {{
    background: transparent;
    border: none;
    padding: 10px 4px;
    font-size: 13px;
    selection-background-color: {ACCENT};
}}
#Hint {{
    color: {MUTED};
    font-size: 11px;
}}

/* --------------------------------------------------------------- inputs */
QLineEdit {{
    background: {PANEL_2};
    border: 1px solid {BORDER};
    border-radius: 11px;
    padding: 9px 12px;
    min-height: 18px;
    font-size: 13px;
    selection-background-color: {ACCENT};
}}
QLineEdit:focus {{
    border: 1px solid {ACCENT};
}}
QLineEdit:disabled {{
    color: {MUTED};
}}
QPushButton {{
    background: {PANEL_2};
    border: 1px solid {BORDER};
    border-radius: 11px;
    padding: 8px 14px;
    min-height: 18px;
    font-size: 13px;
}}
QPushButton:hover {{
    background: {PANEL_3};
    border: 1px solid #33405f;
}}
QPushButton:pressed {{
    background: #27334d;
}}
QPushButton:disabled {{
    color: {MUTED};
    background: {PANEL};
}}
QPushButton#Primary {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
                                stop:0 {ACCENT}, stop:1 {ACCENT_2});
    border: 1px solid transparent;
    color: white;
    font-weight: 600;
    border-radius: 14px;
}}
QPushButton#Primary:hover {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
                                stop:0 #5f89ff, stop:1 #9a70ff);
}}
QPushButton#Primary:disabled {{
    background: {PANEL_2};
    color: {MUTED};
}}
QToolButton#Tile {{
    background: {PANEL_2};
    border: 1px solid {BORDER};
    border-radius: 12px;
    padding: 6px 4px;
    font-size: 11px;
    color: {TEXT};
}}
QToolButton#Tile:hover {{
    background: {PANEL_3};
    border: 1px solid #33405f;
}}
QToolButton#Tile:pressed {{
    background: #27334d;
}}
QPushButton#Ghost {{
    background: transparent;
    border: 1px solid {BORDER};
    border-radius: 10px;
    padding: 2px;
    font-size: 13px;
}}
QPushButton#Ghost:hover {{
    background: {PANEL_2};
}}
QPushButton#Icon {{
    padding: 7px;
    border-radius: 13px;
    background: transparent;
    border: 1px solid transparent;
}}
QPushButton#Icon:hover {{
    background: {PANEL_3};
    border: 1px solid {BORDER};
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
    border-radius: 9px;
}}
QToolButton:hover {{
    background: {PANEL_2};
}}

/* ------------------------------------------------------------ settings */
#Card {{
    background: {PANEL};
    border: 1px solid {BORDER};
    border-radius: 14px;
}}
QLabel#CardTitle {{
    color: {TEXT};
    font-size: 13px;
    font-weight: 700;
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
QLabel#DialogTitle {{
    font-size: 19px;
    font-weight: 700;
}}
QCheckBox {{
    font-size: 12px;
    spacing: 9px;
    padding: 3px 0;
}}
QCheckBox::indicator {{
    width: 17px;
    height: 17px;
    border-radius: 6px;
    border: 1px solid {BORDER};
    background: {PANEL_2};
}}
QCheckBox::indicator:hover {{
    border: 1px solid {ACCENT};
}}
QCheckBox::indicator:checked {{
    background: {ACCENT};
    border: 1px solid {ACCENT};
}}
QComboBox {{
    background: {PANEL_2};
    border: 1px solid {BORDER};
    border-radius: 11px;
    padding: 8px 12px;
    min-height: 18px;
    font-size: 12px;
}}
QComboBox:hover {{
    border: 1px solid #33405f;
}}
QComboBox::drop-down {{
    border: none;
    width: 22px;
}}
QComboBox QAbstractItemView {{
    background: {PANEL_2};
    border: 1px solid {BORDER};
    border-radius: 10px;
    selection-background-color: {ACCENT};
    padding: 4px;
}}
QMenu {{
    background: {PANEL};
    border: 1px solid {BORDER};
    border-radius: 12px;
    padding: 7px;
}}
QMenu::item {{
    padding: 8px 24px;
    border-radius: 8px;
}}
QMenu::item:selected {{
    background: {PANEL_2};
}}
QMenu::separator {{
    height: 1px;
    background: {BORDER};
    margin: 6px 8px;
}}
QTextBrowser {{
    background: {PANEL_2};
    border: 1px solid {BORDER};
    border-radius: 11px;
}}
"""
