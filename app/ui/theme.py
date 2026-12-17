"""Dark theme. One stylesheet, no per-widget colour soup."""
from __future__ import annotations

BG = "#101218"
PANEL = "#171a22"
CARD = "#1d212b"
CARD_HI = "#232834"
BORDER = "#2a3040"
TEXT = "#e9ecf4"
MUTED = "#8e97ab"
ACCENT = "#ff8a4c"
ACCENT_DIM = "#3a2a22"
BLUE = "#59c2ff"
GREEN = "#4fd18b"
RED = "#ff5f6d"

STYLESHEET = f"""
* {{
    font-family: "Segoe UI", "Segoe UI Variable", sans-serif;
    font-size: 10pt;
    color: {TEXT};
}}
QMainWindow, QWidget#Root {{ background: {BG}; }}
QWidget#Sidebar {{ background: {PANEL}; border-right: 1px solid {BORDER}; }}
QWidget#TopBar {{ background: {BG}; border-bottom: 1px solid {BORDER}; }}
QWidget#Composer {{ background: {PANEL}; border-top: 1px solid {BORDER}; }}
QWidget#StatusBar {{ background: {PANEL}; border-top: 1px solid {BORDER}; }}

QLabel#Brand {{ font-size: 17pt; font-weight: 600; letter-spacing: 0.5px; }}
QLabel#BrandSub {{ color: {MUTED}; font-size: 8.5pt; }}
QLabel#Section {{ color: {MUTED}; font-size: 8pt; font-weight: 600; letter-spacing: 1px; }}
QLabel#Muted {{ color: {MUTED}; }}
QLabel#Chip {{
    background: {CARD}; border: 1px solid {BORDER}; border-radius: 10px;
    padding: 3px 9px; color: {MUTED}; font-size: 8.5pt;
}}
QLabel#ChipOn {{
    background: {ACCENT_DIM}; border: 1px solid #5a3a28; border-radius: 10px;
    padding: 3px 9px; color: {ACCENT}; font-size: 8.5pt;
}}

QPushButton {{
    background: {CARD}; border: 1px solid {BORDER}; border-radius: 8px;
    padding: 7px 12px; color: {TEXT};
}}
QPushButton:hover {{ background: {CARD_HI}; }}
QPushButton:pressed {{ background: #2c3342; }}
QPushButton:disabled {{ color: #5c6376; background: #191d25; }}
QPushButton#Primary {{
    background: {ACCENT}; border: none; color: #1a1208; font-weight: 600;
}}
QPushButton#Primary:hover {{ background: #ffa06b; }}
QPushButton#Primary:disabled {{ background: #4a382c; color: #8a7364; }}
QPushButton#Ghost {{ background: transparent; border: 1px solid transparent; color: {MUTED}; }}
QPushButton#Ghost:hover {{ color: {TEXT}; background: {CARD}; }}
QPushButton#Danger {{ background: #3a1d22; border: 1px solid #6b2b34; color: {RED}; }}
QPushButton#Danger:hover {{ background: #4a2229; }}
QPushButton#Mic {{
    background: {CARD}; border: 1px solid {BORDER}; border-radius: 18px;
    min-width: 36px; max-width: 36px; min-height: 36px; max-height: 36px;
    font-size: 13pt; padding: 0;
}}
QPushButton#Mic:checked {{ background: {RED}; border-color: {RED}; color: white; }}
QPushButton#Mic:disabled {{ color: #4d5466; }}

QComboBox {{
    background: {CARD}; border: 1px solid {BORDER}; border-radius: 8px;
    padding: 6px 10px; min-height: 18px;
}}
QComboBox:hover {{ border-color: #3a4356; }}
QComboBox::drop-down {{ border: none; width: 20px; }}
QComboBox QAbstractItemView {{
    background: {CARD}; border: 1px solid {BORDER}; selection-background-color: #2f3746;
    outline: none; padding: 4px;
}}

QTextEdit, QLineEdit, QPlainTextEdit {{
    background: {CARD}; border: 1px solid {BORDER}; border-radius: 10px;
    padding: 8px 10px; selection-background-color: #3b4354;
}}
QTextEdit:focus, QLineEdit:focus {{ border-color: #46506a; }}

QScrollArea {{ border: none; background: transparent; }}
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: #333a4a; border-radius: 5px; min-height: 30px; }}
QScrollBar::handle:vertical:hover {{ background: #414a5e; }}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: transparent; }}

QFrame#BubbleUser {{ background: #2b2119; border: 1px solid #46301f; border-radius: 12px; }}
QFrame#BubbleBot {{ background: {CARD}; border: 1px solid {BORDER}; border-radius: 12px; }}
QFrame#Card {{ background: {CARD}; border: 1px solid {BORDER}; border-radius: 10px; }}
QFrame#Divider {{ background: {BORDER}; max-height: 1px; min-height: 1px; border: none; }}

QTextBrowser#Activity {{
    background: {PANEL}; border: 1px solid {BORDER}; border-radius: 8px;
    font-family: "Cascadia Mono", "Consolas", monospace; font-size: 8.5pt;
}}
QCheckBox {{ spacing: 8px; }}
QCheckBox::indicator {{
    width: 16px; height: 16px; border-radius: 4px;
    border: 1px solid #454e63; background: {CARD};
}}
QCheckBox::indicator:checked {{ background: {ACCENT}; border-color: {ACCENT}; }}

QDialog {{ background: {BG}; }}
QListWidget {{
    background: {CARD}; border: 1px solid {BORDER}; border-radius: 8px; outline: none;
}}
QListWidget::item {{ padding: 6px 8px; border-radius: 6px; }}
QListWidget::item:selected {{ background: #2f3746; }}
QToolTip {{
    background: {CARD}; color: {TEXT}; border: 1px solid {BORDER}; padding: 4px;
}}
"""
