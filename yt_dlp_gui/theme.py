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
        'error_soft': '#432f2d' if dark else '#fbecea',
        'running': '#a4cffa' if dark else '#245991',
        'running_soft': '#293c4e' if dark else '#e9f2fb',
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
    #header {{ border-bottom: 1px solid {line}; }}
    QFrame#queueRow {{ background: {panel}; border: 1px solid {line}; border-radius: 12px; }}
    QFrame#queueRow[state="downloading"] {{ border-color: {accent}; }}
    #queueFilters {{ background: {side}; border: 1px solid {line}; border-radius: 10px; }}
    QLabel[role="queueThumbnail"] {{ background: {soft}; color: {accent}; border-radius: 8px; font-size: 16px; }}
    QLabel[role="queueState"] {{ background: {side}; color: {hint}; padding: 2px 8px; border-radius: 8px; }}
    QLabel[role="queueState"][state="downloading"] {{ background: {running_soft}; color: {running}; }}
    QLabel[role="queueState"][state="completed"] {{ background: {soft}; color: {accent}; }}
    QLabel[role="queueState"][state="failed"] {{ background: {error_soft}; color: {error}; }}
    #sidebar, #scheduleStrip {{ background: {side}; }}
    #scheduleStrip {{ border-radius: 9px; }}
    QScrollArea, #queueRows, #schedulePage {{ border: 0; background: {surface}; }}
    #queueScroll QScrollBar:vertical {{ background: transparent; border: 0; width: 9px; margin: 0 2px; }}
    #queueScroll QScrollBar::handle:vertical {{ background: {line}; border-radius: 2px; min-height: 30px; }}
    #queueScroll QScrollBar::handle:vertical:hover {{ background: {hint}; }}
    #queueScroll QScrollBar::add-line:vertical, #queueScroll QScrollBar::sub-line:vertical {{ height: 0; }}
    #queueScroll QScrollBar::add-page:vertical, #queueScroll QScrollBar::sub-page:vertical {{ background: transparent; }}
    QPushButton, QToolButton {{
        color: {ink}; background: {panel}; border: 1px solid {line};
        border-radius: 8px; padding: 7px 11px;
    }}
    QPushButton:hover, QToolButton:hover {{ background: {soft}; }}
    QPushButton:focus, QToolButton:focus {{ border-color: {accent}; }}
    QPushButton:disabled {{ color: {hint}; background: {side}; }}
    QPushButton[role="primary"]:enabled {{ background: {accent}; color: {inverse}; border-color: {accent}; font-weight: 600; }}
    QPushButton[role="primary"]:hover {{ text-decoration: underline; }}
    QPushButton[role="queueAction"]:enabled {{ background: {soft}; color: {accent}; font-weight: 600; }}
    QPushButton[role="queueAction"]:hover {{ border-color: {accent}; }}
    QPushButton[role="queueStop"]:enabled {{ background: {error_soft}; color: {error}; font-weight: 600; }}
    QPushButton[role="queueStop"]:hover {{ border-color: {error}; }}
    QPushButton[role="queueSecondary"], QPushButton[role="queueRemove"] {{ background: transparent; padding: 6px 8px; }}
    QPushButton[role="queueSecondary"]:hover {{ background: {soft}; }}
    QPushButton[role="queueRemove"] {{ min-width: 16px; }}
    QPushButton[role="queueRemove"]:hover {{ background: {error_soft}; border-color: {error}; }}
    QPushButton[role="nav"] {{ text-align: right; padding: 11px; background: transparent; border-color: transparent; }}
    QPushButton[role="nav"]:checked, QPushButton[role="filter"]:checked {{ background: {soft}; color: {accent}; }}
    QPushButton[role="filter"], QPushButton[role="details"] {{ background: transparent; border-color: transparent; }}
    #queueFilters QPushButton[role="filter"] {{ padding: 6px 11px; }}
    #queueFilters QPushButton[role="filter"]:checked {{ background: {soft}; border-color: {line}; }}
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
