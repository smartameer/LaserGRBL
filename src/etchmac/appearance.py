from __future__ import annotations

from PyQt6.QtCore import QEvent, QObject, Qt
from PyQt6.QtGui import QPalette
from PyQt6.QtWidgets import QAbstractButton, QAbstractSpinBox, QApplication, QComboBox

_FIELD_DARK = ("#1c1c1e", "#5a5a5e")
_FIELD_LIGHT = ("#ffffff", "#c7c7cc")


def is_dark(palette: QPalette) -> bool:
    return palette.color(QPalette.ColorRole.Window).lightness() < 128


def field_colours(palette: QPalette) -> tuple[str, str]:
    """Background and border hex for rounded text, number and popup fields."""
    return _FIELD_DARK if is_dark(palette) else _FIELD_LIGHT


class _PointerCursor(QObject):
    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        if event.type() == QEvent.Type.Enter and isinstance(obj, (QAbstractButton, QComboBox, QAbstractSpinBox)):
            if obj.isEnabled():
                obj.setCursor(Qt.CursorShape.PointingHandCursor)
        return False


def install_pointer_cursor(parent: QObject) -> None:
    """Show a pointing hand over every enabled button and popup in the application."""
    QApplication.instance().installEventFilter(_PointerCursor(parent))
