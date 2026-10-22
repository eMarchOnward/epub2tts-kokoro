"""Light and dark themes for the GUI: Fusion with explicit palettes, plus a little styling."""

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QGuiApplication, QPalette
from PySide6.QtWidgets import QApplication

THEMES = {"system": "System", "light": "Light", "dark": "Dark"}

_DARK = {
    QPalette.ColorRole.Window: "#202124",
    QPalette.ColorRole.WindowText: "#e8e8e8",
    QPalette.ColorRole.Base: "#17181a",
    QPalette.ColorRole.AlternateBase: "#26272a",
    QPalette.ColorRole.ToolTipBase: "#2d2e31",
    QPalette.ColorRole.ToolTipText: "#e8e8e8",
    QPalette.ColorRole.PlaceholderText: "#8b8d91",
    QPalette.ColorRole.Text: "#e8e8e8",
    QPalette.ColorRole.Button: "#2d2e31",
    QPalette.ColorRole.ButtonText: "#e8e8e8",
    QPalette.ColorRole.BrightText: "#ff6b6b",
    QPalette.ColorRole.Light: "#3c3d40",
    QPalette.ColorRole.Midlight: "#333437",
    QPalette.ColorRole.Mid: "#46474b",
    QPalette.ColorRole.Dark: "#141517",
    QPalette.ColorRole.Shadow: "#000000",
    QPalette.ColorRole.Highlight: "#3b78d8",
    QPalette.ColorRole.HighlightedText: "#ffffff",
    QPalette.ColorRole.Link: "#7fb0f0",
    QPalette.ColorRole.LinkVisited: "#b59cf0",
}
_DARK_DISABLED = {
    QPalette.ColorRole.WindowText: "#6f7175",
    QPalette.ColorRole.Text: "#6f7175",
    QPalette.ColorRole.ButtonText: "#6f7175",
    QPalette.ColorRole.Button: "#26272a",
    QPalette.ColorRole.Highlight: "#3a3b3e",
}

# Palette-based, so it suits both themes. Only the main action button is fully restyled;
# styling any part of a QPushButton makes Qt draw all of it from the style sheet.
STYLE_SHEET = """
QGroupBox {
    font-weight: 600;
    border: 1px solid palette(mid);
    border-radius: 6px;
    margin-top: 12px;
    padding-top: 6px;
}
QGroupBox::title { subcontrol-origin: margin; left: 10px; padding: 0 4px; }
QPushButton#primary {
    background: palette(highlight);
    color: palette(highlighted-text);
    border: 1px solid palette(highlight);
    border-radius: 4px;
    padding: 4px 14px;
    font-weight: 600;
}
QPushButton#primary:hover { background: HOVER; border-color: HOVER; }
QPushButton#primary:pressed { padding-top: 5px; padding-bottom: 3px; }
QPushButton#primary:disabled { background: palette(button); color: palette(mid); border-color: palette(mid); }
QTableWidget, QTreeView { alternate-background-color: palette(alternate-base); }
QProgressBar { border: 1px solid palette(mid); border-radius: 3px; text-align: center; background: palette(base); }
QProgressBar::chunk { background: palette(highlight); border-radius: 2px; }
"""


def is_dark(theme: str) -> bool:
    if theme == "system":
        return QGuiApplication.styleHints().colorScheme() == Qt.ColorScheme.Dark
    return theme == "dark"


def apply_theme(theme: str):
    """theme: 'system', 'light' or 'dark'."""
    app = QApplication.instance()
    app.setStyle("Fusion")
    if is_dark(theme):
        palette = QPalette()
        for role, color in _DARK.items():
            palette.setColor(role, QColor(color))
        for role, color in _DARK_DISABLED.items():
            palette.setColor(QPalette.ColorGroup.Disabled, role, QColor(color))
    else:
        palette = app.style().standardPalette()
        palette.setColor(QPalette.ColorRole.Highlight, QColor("#2f6fd0"))
        palette.setColor(QPalette.ColorRole.Link, QColor("#1a5fb4"))
    app.setPalette(palette)
    app.setStyleSheet(STYLE_SHEET.replace("HOVER", "#4a88e8" if is_dark(theme) else "#2560b8"))


def status_colors(dark: bool) -> dict[str, str]:
    """Colours for done / failed text that read well on either background."""
    return {"done": "#81c784", "failed": "#ef7a7a"} if dark else {"done": "#2e7d32", "failed": "#c62828"}
