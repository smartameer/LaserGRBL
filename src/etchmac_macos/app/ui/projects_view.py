from __future__ import annotations

import json
import shutil
from pathlib import Path
from PyQt6.QtCore import QEvent, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QPixmap
from PyQt6.QtWidgets import (
    QFrame,
    QGridLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from ..features.projects import PROJECT_FILE, PROJECT_ROOT, format_saved_at
from ...appearance import field_colours
from ...widgets import _card_colours
from .project_card import ProjectCard


def _rgba(colour: QColor) -> str:
    return f"rgba({colour.red()}, {colour.green()}, {colour.blue()}, {colour.alpha()})"


class ProjectsView(QWidget):
    open_requested = pyqtSignal(object)
    new_requested = pyqtSignal()
    project_deleted = pyqtSignal(object)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        title = QLabel("Projects")
        title_font = title.font()
        title_font.setPointSize(18)
        title_font.setBold(True)
        title.setFont(title_font)
        layout.addWidget(title)
        self.empty_label = QLabel("No saved projects yet. Use File > Save Project to create one.")
        layout.addWidget(self.empty_label)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        host = QWidget()
        self.grid = QGridLayout(host)
        self.grid.setSpacing(16)
        self.grid.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        self.scroll.setWidget(host)
        layout.addWidget(self.scroll, 1)
        self._cards: list[ProjectCard] = []
        self.new_tile = QPushButton("+")
        self.new_tile.setFixedSize(ProjectCard.WIDTH, 200)
        self.new_tile.setCursor(Qt.CursorShape.PointingHandCursor)
        self.new_tile.setToolTip("New Playground")
        self._apply_tile_style()
        self.new_tile.clicked.connect(self.new_requested.emit)
        self.reload()

    def _apply_tile_style(self) -> None:
        fill, _, _ = _card_colours(self.palette())
        fill.setAlpha(140)
        accent = field_colours(self.palette())[1]
        self.new_tile.setStyleSheet(
            f"QPushButton {{ border: 2px dashed {accent}; border-radius: 12px; background: {_rgba(fill)};"
            f" color: {accent}; font-size: 40px; }}"
            " QPushButton:hover { border-color: palette(highlight); color: palette(highlight); }"
        )

    def changeEvent(self, event) -> None:  # noqa: N802
        super().changeEvent(event)
        if event.type() == QEvent.Type.PaletteChange:
            self._apply_tile_style()

    def reload(self) -> None:
        for card in self._cards:
            card.deleteLater()
        self._cards = []
        self._load_projects()

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._arrange_cards()

    def _arrange_cards(self) -> None:
        columns = max(1, self.scroll.viewport().width() // (ProjectCard.WIDTH + self.grid.spacing()))
        if self._cards:
            self.new_tile.setFixedHeight(self._cards[0].sizeHint().height())
        for index, widget in enumerate([self.new_tile, *self._cards]):
            self.grid.addWidget(widget, index // columns, index % columns)

    def _delete(self, folder: Path) -> None:
        card = next(c for c in self._cards if c.folder == folder)
        if QMessageBox.question(
            self, "Delete Project", f"Delete '{card.header.text()}'? This cannot be undone."
        ) != QMessageBox.StandardButton.Yes:
            return
        try:
            shutil.rmtree(folder)
        except OSError as error:
            QMessageBox.critical(self, "Delete failed", str(error))
            return
        self.project_deleted.emit(folder)
        self.reload()

    def _load_projects(self) -> None:
        folders = PROJECT_ROOT.iterdir() if PROJECT_ROOT.is_dir() else []
        projects: list[tuple[str, Path, dict]] = []
        for folder in folders:
            try:
                project = json.loads((folder / PROJECT_FILE).read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            projects.append((str(project.get("saved_at", "")), folder, project))
        for saved_at, folder, project in sorted(projects, key=lambda entry: entry[0], reverse=True):
            thumbnail = None
            artwork = project.get("artwork")
            if artwork and (folder / artwork).exists():
                thumbnail = QPixmap(str(folder / artwork)).scaled(
                    ProjectCard.WIDTH - 24,
                    120,
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
            card = ProjectCard(folder, str(project.get("name", folder.name)), format_saved_at(saved_at), thumbnail)
            card.opened.connect(self.open_requested.emit)
            card.delete_requested.connect(self._delete)
            self._cards.append(card)
        self._arrange_cards()
        self.empty_label.setVisible(not self._cards)
