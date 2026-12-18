from __future__ import annotations

from pathlib import Path

from PyQt6.QtCore import QEvent, QSize, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QPixmap
from PyQt6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QWidget

from ...appearance import field_colours
from ...widgets import Card
from .theme import ThemeMixin


class ProjectCard(Card):
    """Project tile in the Projects grid: name in the header, preview and date in the body, Load and Delete in the footer."""

    opened = pyqtSignal(object)
    delete_requested = pyqtSignal(object)

    WIDTH = 200

    def __init__(
        self,
        folder: Path,
        name: str,
        saved_text: str,
        thumbnail: QPixmap | None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(name, parent)
        self.folder = folder
        self.setFixedWidth(self.WIDTH)

        preview = QLabel("" if thumbnail is not None else "No artwork")
        preview.setFixedHeight(120)
        preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        if thumbnail is not None:
            preview.setPixmap(thumbnail)
        self.body.addWidget(preview)
        self.body.addWidget(QLabel(saved_text))

        footer = QWidget()
        footer_layout = QHBoxLayout(footer)
        footer_layout.setContentsMargins(14, 0, 14, 14)
        load_button = QPushButton("Load")
        load_button.setCursor(Qt.CursorShape.PointingHandCursor)
        load_button.clicked.connect(lambda: self.opened.emit(self.folder))
        self.trash_button = QPushButton()
        self.trash_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.trash_button.setIconSize(QSize(16, 16))
        self.trash_button.setToolTip("Delete project")
        self.trash_button.clicked.connect(lambda: self.delete_requested.emit(self.folder))
        footer_layout.addWidget(load_button, 1)
        footer_layout.addWidget(self.trash_button)
        self.layout().addWidget(footer)
        self._refresh_icons()

    def changeEvent(self, event) -> None:  # noqa: N802
        super().changeEvent(event)
        if event.type() == QEvent.Type.PaletteChange:
            self._refresh_icons()

    def _refresh_icons(self) -> None:
        self.trash_button.setIcon(ThemeMixin._symbol_icon("trash", QColor(field_colours(self.palette())[1])))
