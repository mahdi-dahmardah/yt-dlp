from PySide6.QtGui import QGuiApplication
from PySide6.QtCore import Qt


def desktop_style():
    dark = QGuiApplication.styleHints().colorScheme() == Qt.ColorScheme.Dark
    colors = {
        'surface': '#171c1b' if dark else '#f9faf9',
        'panel': '#202624' if dark else '#ffffff',
        'side': '#1c2220' if dark else '#f0f3f1',
        'ink': '#e5ede8' if dark else '#25342d',
        'hint': '#a4b1a9' if dark else '#526057',
        'line': '#354039' if dark else '#dce5de',
        'accent': '#8ac7a9' if dark else '#28664c',
        'inverse': '#14271d' if dark else '#ffffff',
        'soft': '#2a3d31' if dark else '#e8f2ec',
        'error': '#f0aa9b' if dark else '#a34537',
    }
    return '''
    #downloader, #addDownload {{ background: {surface}; color: {ink}; }}
    QDialog {{ background: {surface}; }}
    QLabel, QCheckBox, QTableWidget {{ color: {ink}; }}
    QLabel[role="hint"] {{ color: {hint}; }}
    QLabel[role="accent"] {{ color: {accent}; }}
    QLabel[role="error"] {{ color: {error}; }}
    QLabel[role="heading"] {{ font-size: 23px; font-weight: 600; }}
    QLabel[role="brand"] {{ font-size: 17px; font-weight: 600; }}
    QLabel[role="title"] {{ font-size: 15px; font-weight: 600; }}
    QLabel[role="tile"] {{ background: {soft}; color: {accent}; border-radius: 9px; }}
    #header, #scheduleCard {{ background: {panel}; }}
    #scheduleCard {{ border: 1px solid {line}; border-radius: 12px; }}
    #header, #queueRow {{ border-bottom: 1px solid {line}; }}
    #sidebar, #scheduleStrip {{ background: {side}; }}
    #scheduleStrip {{ border-radius: 9px; }}
    QScrollArea, #queueRows, #schedulePage {{ border: 0; background: {surface}; }}
    QPushButton, QToolButton {{
        color: {ink}; background: {panel}; border: 1px solid {line};
        border-radius: 8px; padding: 7px 11px;
    }}
    QPushButton:hover, QToolButton:hover {{ background: {soft}; }}
    QPushButton:focus, QToolButton:focus {{ border-color: {accent}; }}
    QPushButton:disabled {{ color: {hint}; background: {side}; }}
    QPushButton[role="primary"]:enabled {{ background: {accent}; color: {inverse}; border-color: {accent}; font-weight: 600; }}
    QPushButton[role="primary"]:hover {{ text-decoration: underline; }}
    QPushButton[role="nav"] {{ text-align: right; padding: 11px; background: transparent; border-color: transparent; }}
    QPushButton[role="nav"]:checked, QPushButton[role="filter"]:checked {{ background: {soft}; color: {accent}; }}
    QPushButton[role="filter"], QPushButton[role="details"] {{ background: transparent; border-color: transparent; }}
    QPushButton[role="details"]:hover {{ background: {soft}; }}
    QLineEdit, QComboBox, QTimeEdit, QDateEdit {{
        background: {panel}; color: {ink}; border: 1px solid {line};
        border-radius: 8px; padding: 7px 8px; min-height: 18px;
        selection-color: {inverse}; selection-background-color: {accent};
    }}
    QLineEdit:focus, QComboBox:focus, QTimeEdit:focus, QDateEdit:focus {{ border-color: {accent}; }}
    QTableWidget {{ background: {panel}; border: 1px solid {line}; gridline-color: {line}; }}
    QHeaderView::section {{ background: {side}; color: {ink}; border: 0; padding: 6px; }}
    QProgressBar {{ background: {side}; border: 0; border-radius: 3px; min-height: 6px; max-height: 6px; }}
    QProgressBar::chunk {{ background: {accent}; border-radius: 3px; }}
    '''.format(**colors)
