"""Helles und dunkles Erscheinungsbild im Stil von Apple Music / Windows Media Player."""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QGuiApplication, QPalette
from PySide6.QtWidgets import QApplication

ACCENT = "#fa2d48"


@dataclass(frozen=True)
class Colors:
    dark: bool
    bg: str
    sidebar: str
    surface: str
    elevated: str
    text: str
    text_dim: str
    border: str
    hover: str
    selection: str
    accent: str = ACCENT


DARK = Colors(True, "#1c1c1e", "#242426", "#1c1c1e", "#2c2c2e", "#f5f5f7", "#98989d",
              "#38383a", "#2f2f31", "#3a3a3c")
LIGHT = Colors(False, "#ffffff", "#f2f2f4", "#ffffff", "#f7f7f9", "#1d1d1f", "#6e6e73",
               "#e0e0e3", "#ececef", "#e3e3e8")

_current = DARK


def current() -> Colors:
    return _current


def system_is_dark() -> bool:
    hints = QGuiApplication.styleHints()
    try:
        return hints.colorScheme() == Qt.ColorScheme.Dark
    except AttributeError:  # Qt < 6.5
        return QGuiApplication.palette().color(QPalette.Window).lightness() < 128


def apply(app: QApplication, mode: str = "system") -> Colors:
    global _current
    dark = system_is_dark() if mode == "system" else mode == "dark"
    c = DARK if dark else LIGHT
    _current = c
    app.setStyle("Fusion")
    pal = QPalette()
    pal.setColor(QPalette.Window, QColor(c.bg))
    pal.setColor(QPalette.WindowText, QColor(c.text))
    pal.setColor(QPalette.Base, QColor(c.surface))
    pal.setColor(QPalette.AlternateBase, QColor(c.elevated))
    pal.setColor(QPalette.Text, QColor(c.text))
    pal.setColor(QPalette.Button, QColor(c.elevated))
    pal.setColor(QPalette.ButtonText, QColor(c.text))
    pal.setColor(QPalette.Highlight, QColor(c.accent))
    pal.setColor(QPalette.HighlightedText, QColor("#ffffff"))
    pal.setColor(QPalette.ToolTipBase, QColor(c.elevated))
    pal.setColor(QPalette.ToolTipText, QColor(c.text))
    pal.setColor(QPalette.PlaceholderText, QColor(c.text_dim))
    pal.setColor(QPalette.Link, QColor(c.accent))
    pal.setColor(QPalette.Disabled, QPalette.Text, QColor(c.text_dim))
    pal.setColor(QPalette.Disabled, QPalette.ButtonText, QColor(c.text_dim))
    pal.setColor(QPalette.Disabled, QPalette.WindowText, QColor(c.text_dim))
    app.setPalette(pal)
    app.setStyleSheet(stylesheet(c))
    return c


def stylesheet(c: Colors) -> str:
    return f"""
    QWidget {{ font-size: 13px; }}
    QMainWindow, QDialog {{ background: {c.bg}; }}
    #Sidebar {{ background: {c.sidebar}; border-right: 1px solid {c.border}; }}
    #Sidebar QTreeWidget {{ background: transparent; border: none; outline: 0; }}
    #Sidebar QTreeWidget::item {{ padding: 5px 4px; border-radius: 6px; color: {c.text}; }}
    #Sidebar QTreeWidget::item:hover {{ background: {c.hover}; }}
    #Sidebar QTreeWidget::item:selected {{ background: {c.selection}; color: {c.text}; }}
    #SidebarSearch, QLineEdit {{
        background: {c.elevated}; border: 1px solid {c.border}; border-radius: 7px;
        padding: 5px 8px; color: {c.text}; selection-background-color: {c.accent};
    }}
    QLineEdit:focus {{ border: 1px solid {c.accent}; }}
    #PageTitle {{ font-size: 26px; font-weight: 700; color: {c.text}; }}
    #SectionTitle {{ font-size: 17px; font-weight: 650; color: {c.text}; }}
    #Dim {{ color: {c.text_dim}; }}
    #PlayerBar {{ background: {c.sidebar}; border-top: 1px solid {c.border}; }}
    #NowTitle {{ font-weight: 600; color: {c.text}; }}
    #NowArtist {{ color: {c.text_dim}; }}
    #TimeLabel {{ color: {c.text_dim}; font-size: 11px; }}
    QToolButton {{ border: none; border-radius: 6px; padding: 4px; background: transparent; }}
    QToolButton:hover {{ background: {c.hover}; }}
    QToolButton:checked {{ background: transparent; }}
    #PlayButton {{ background: transparent; border-radius: 20px; }}
    QPushButton {{
        background: {c.elevated}; border: 1px solid {c.border}; border-radius: 7px;
        padding: 6px 14px; color: {c.text};
    }}
    QPushButton:hover {{ background: {c.hover}; }}
    QPushButton:disabled {{ color: {c.text_dim}; }}
    QPushButton#Primary {{ background: {c.accent}; border: none; color: white; font-weight: 600; }}
    QPushButton#Primary:hover {{ background: #ff4d64; }}
    QPushButton#Primary:disabled {{ background: {c.border}; color: {c.text_dim}; }}
    QTableView, QListView, QTreeView {{
        background: {c.surface}; border: none; outline: 0; color: {c.text};
        alternate-background-color: {c.elevated}; selection-background-color: {c.accent};
        selection-color: white;
    }}
    QTableView::item {{ padding: 3px 6px; border: none; }}
    QListView::item {{ border-radius: 8px; padding: 4px; }}
    QListView::item:hover {{ background: {c.hover}; }}
    QListView::item:selected {{ background: {c.selection}; color: {c.text}; }}
    QHeaderView::section {{
        background: {c.surface}; color: {c.text_dim}; border: none;
        border-bottom: 1px solid {c.border}; padding: 5px 6px; font-weight: 600;
    }}
    QSlider {{ background: transparent; min-height: 16px; }}
    QSlider::groove:horizontal {{ height: 4px; background: {c.border}; border: none; border-radius: 2px; margin: 0; }}
    QSlider::sub-page:horizontal {{ height: 4px; background: {c.text_dim}; border: none; border-radius: 2px; }}
    QSlider::sub-page:horizontal:hover {{ background: {c.accent}; }}
    QSlider::add-page:horizontal {{ height: 4px; background: {c.border}; border: none; border-radius: 2px; }}
    QSlider::handle:horizontal {{
        background: {c.text}; width: 12px; height: 12px; margin: -4px 0; border-radius: 6px;
    }}
    QSlider::sub-page:horizontal:disabled {{ background: {c.border}; }}
    QSlider::handle:horizontal:disabled {{ background: transparent; }}
    QComboBox, QSpinBox {{
        background: {c.elevated}; border: 1px solid {c.border}; border-radius: 7px;
        padding: 4px 8px; color: {c.text};
    }}
    QComboBox QAbstractItemView {{ background: {c.elevated}; selection-background-color: {c.accent}; }}
    QProgressBar {{
        background: {c.border}; border: none; border-radius: 4px; height: 8px; text-align: center;
        color: {c.text}; font-size: 10px;
    }}
    QProgressBar::chunk {{ background: {c.accent}; border-radius: 4px; }}
    QScrollBar:vertical {{ background: transparent; width: 10px; margin: 0; }}
    QScrollBar::handle:vertical {{ background: {c.border}; border-radius: 5px; min-height: 30px; }}
    QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; width: 0; }}
    QScrollBar:horizontal {{ background: transparent; height: 10px; }}
    QScrollBar::handle:horizontal {{ background: {c.border}; border-radius: 5px; min-width: 30px; }}
    QMenu {{ background: {c.elevated}; border: 1px solid {c.border}; padding: 4px; }}
    QMenu::item {{ padding: 5px 22px; border-radius: 5px; }}
    QMenu::item:selected {{ background: {c.accent}; color: white; }}
    QMenuBar {{ background: {c.sidebar}; }}
    QMenuBar::item:selected {{ background: {c.hover}; }}
    QTabWidget::pane {{ border: none; }}
    QTabBar::tab {{ padding: 6px 14px; color: {c.text_dim}; border: none; }}
    QTabBar::tab:selected {{ color: {c.text}; border-bottom: 2px solid {c.accent}; }}
    QGroupBox {{ border: 1px solid {c.border}; border-radius: 8px; margin-top: 14px; padding: 10px; }}
    QGroupBox::title {{ subcontrol-origin: margin; left: 10px; padding: 0 4px; color: {c.text_dim}; }}
    #VideoArea {{ background: black; }}
    #Banner {{ background: {c.elevated}; border: 1px solid {c.border}; border-radius: 8px; padding: 8px; }}
    """
