"""Dark and light QSS themes with accessible contrast and focus styling."""

from __future__ import annotations

DARK_QSS = """
QMainWindow, QWidget {
    background-color: #11161d;
    color: #e6edf3;
    font-family: "Segoe UI", "Inter", sans-serif;
    font-size: 13px;
}
QListWidget#NavSidebar {
    background-color: #0b0f14;
    border-right: 1px solid #26303d;
    padding: 8px 6px;
    outline: none;
}
QListWidget#NavSidebar::item {
    padding: 10px 12px;
    border-radius: 6px;
    margin-bottom: 4px;
    color: #b6c2cf;
}
QListWidget#NavSidebar::item:selected {
    background-color: #1f6feb;
    color: #ffffff;
    font-weight: 600;
}
QListWidget#NavSidebar::item:hover:!selected {
    background-color: #1a222d;
}
QFrame.Card {
    background-color: #161d26;
    border: 1px solid #26303d;
    border-radius: 8px;
}
QLabel.SectionTitle {
    font-size: 18px;
    font-weight: 600;
    color: #f0f6fc;
}
QLabel.SubtleText {
    color: #8b949e;
}
QLabel.BadgeSuccess {
    background-color: #133929;
    color: #56d364;
    border: 1px solid #238636;
    border-radius: 4px;
    padding: 3px 8px;
    font-weight: 600;
}
QLabel.BadgeWarning {
    background-color: #3b2a10;
    color: #e3b341;
    border: 1px solid #9e6a03;
    border-radius: 4px;
    padding: 3px 8px;
    font-weight: 600;
}
QLabel.BadgeError {
    background-color: #3d181c;
    color: #f85149;
    border: 1px solid #da3633;
    border-radius: 4px;
    padding: 3px 8px;
    font-weight: 600;
}
QPushButton {
    background-color: #212a36;
    color: #e6edf3;
    border: 1px solid #303b4a;
    border-radius: 6px;
    padding: 7px 14px;
    font-weight: 500;
}
QPushButton:hover {
    background-color: #2b3646;
}
QPushButton:focus {
    border: 2px solid #58a6ff;
}
QPushButton:disabled {
    background-color: #181e26;
    color: #6e7681;
}
QPushButton#PrimaryButton {
    background-color: #1f6feb;
    border: 1px solid #388bfd;
    color: #ffffff;
    font-weight: 600;
}
QPushButton#PrimaryButton:hover {
    background-color: #388bfd;
}
QPlainTextEdit, QTextEdit, QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox {
    background-color: #0d1218;
    color: #e6edf3;
    border: 1px solid #303b4a;
    border-radius: 6px;
    padding: 6px 8px;
    selection-background-color: #1f6feb;
}
QPlainTextEdit:focus, QTextEdit:focus, QLineEdit:focus, QComboBox:focus {
    border: 2px solid #58a6ff;
}
QTableWidget {
    background-color: #0d1218;
    border: 1px solid #26303d;
    gridline-color: #26303d;
}
QHeaderView::section {
    background-color: #161d26;
    color: #c9d1d9;
    padding: 6px;
    border: none;
    border-bottom: 1px solid #26303d;
}
QProgressBar {
    background-color: #0d1218;
    border: 1px solid #26303d;
    border-radius: 4px;
    text-align: center;
}
QProgressBar::chunk {
    background-color: #1f6feb;
    border-radius: 3px;
}
"""

LIGHT_QSS = """
QMainWindow, QWidget {
    background-color: #f6f8fa;
    color: #1f2328;
    font-family: "Segoe UI", "Inter", sans-serif;
    font-size: 13px;
}
QListWidget#NavSidebar {
    background-color: #ffffff;
    border-right: 1px solid #d0d7de;
    padding: 8px 6px;
    outline: none;
}
QListWidget#NavSidebar::item {
    padding: 10px 12px;
    border-radius: 6px;
    margin-bottom: 4px;
    color: #424a53;
}
QListWidget#NavSidebar::item:selected {
    background-color: #0969da;
    color: #ffffff;
    font-weight: 600;
}
QListWidget#NavSidebar::item:hover:!selected {
    background-color: #eaeef2;
}
QFrame.Card {
    background-color: #ffffff;
    border: 1px solid #d0d7de;
    border-radius: 8px;
}
QLabel.SectionTitle {
    font-size: 18px;
    font-weight: 600;
    color: #1f2328;
}
QLabel.SubtleText {
    color: #59636e;
}
QLabel.BadgeSuccess {
    background-color: #dafbe1;
    color: #116329;
    border: 1px solid #2da44e;
    border-radius: 4px;
    padding: 3px 8px;
    font-weight: 600;
}
QLabel.BadgeWarning {
    background-color: #fff8c5;
    color: #7d4e00;
    border: 1px solid #d4a72c;
    border-radius: 4px;
    padding: 3px 8px;
    font-weight: 600;
}
QLabel.BadgeError {
    background-color: #ffebe9;
    color: #a40e26;
    border: 1px solid #cf222e;
    border-radius: 4px;
    padding: 3px 8px;
    font-weight: 600;
}
QPushButton {
    background-color: #f6f8fa;
    color: #1f2328;
    border: 1px solid #d0d7de;
    border-radius: 6px;
    padding: 7px 14px;
    font-weight: 500;
}
QPushButton:hover {
    background-color: #eaeef2;
}
QPushButton:focus {
    border: 2px solid #0969da;
}
QPushButton:disabled {
    background-color: #f6f8fa;
    color: #8c959f;
}
QPushButton#PrimaryButton {
    background-color: #0969da;
    border: 1px solid #0969da;
    color: #ffffff;
    font-weight: 600;
}
QPushButton#PrimaryButton:hover {
    background-color: #0550ae;
}
QPlainTextEdit, QTextEdit, QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox {
    background-color: #ffffff;
    color: #1f2328;
    border: 1px solid #d0d7de;
    border-radius: 6px;
    padding: 6px 8px;
    selection-background-color: #0969da;
}
QPlainTextEdit:focus, QTextEdit:focus, QLineEdit:focus, QComboBox:focus {
    border: 2px solid #0969da;
}
QTableWidget {
    background-color: #ffffff;
    border: 1px solid #d0d7de;
    gridline-color: #d0d7de;
}
QHeaderView::section {
    background-color: #f6f8fa;
    color: #1f2328;
    padding: 6px;
    border: none;
    border-bottom: 1px solid #d0d7de;
}
QProgressBar {
    background-color: #eaeef2;
    border: 1px solid #d0d7de;
    border-radius: 4px;
    text-align: center;
}
QProgressBar::chunk {
    background-color: #0969da;
    border-radius: 3px;
}
"""


def get_theme_stylesheet(theme: str) -> str:
    """Return QSS stylesheet for 'dark' or 'light' theme."""
    return LIGHT_QSS if theme.lower() == "light" else DARK_QSS
