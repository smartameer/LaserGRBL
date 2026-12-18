from __future__ import annotations

import math
from PyQt6.QtCore import Qt
from PyQt6.QtGui import QColor, QPalette, QPen, QPixmap, QTransform
from ...gcode import parse_motion_segments


class PreviewMixin:
    def render_preview(self) -> None:
        self._selection_item = None
        self.preview_scene.clear()
        self.position_marker = None
        self._guide_items = []
        self.horizontal_ruler.set_span(None)
        self.vertical_ruler.set_span(None)
        segments = parse_motion_segments(self.gcode_editor.toPlainText())
        x_values = [coordinate for segment in segments for coordinate in (segment.start[0], segment.end[0])]
        y_values = [coordinate for segment in segments for coordinate in (segment.start[1], segment.end[1])]

        artwork = self._displayed_artwork()
        artwork_width = self.width_input.value()
        artwork_height = self.height_input.value()
        if artwork is not None:
            x_values += [0.0, artwork_width]
            y_values += [0.0, artwork_height]

        if not x_values:
            self.preview_scene.setSceneRect(-5, -55, 60, 60)
            self._draw_grid(0, 50, 0, 50)
            self.fit_preview()
            return

        minimum_x, maximum_x = min(x_values), max(x_values)
        minimum_y, maximum_y = min(y_values), max(y_values)
        margin = max(2.0, max(maximum_x - minimum_x, maximum_y - minimum_y) * 0.05)
        self.preview_scene.setSceneRect(
            minimum_x - margin,
            -maximum_y - margin,
            maximum_x - minimum_x + margin * 2,
            maximum_y - minimum_y + margin * 2,
        )
        self._draw_grid(minimum_x, maximum_x, minimum_y, maximum_y)
        if artwork is not None:
            self._draw_artwork(artwork, artwork_width, artwork_height)
            if self._selection_mode is not None and self._selection_rect is not None:
                self._on_selection_changed(self._selection_rect)

        limit = 20_000
        stride = max(1, math.ceil(len(segments) / limit))
        rapid_pen = QPen(self.palette().color(QPalette.ColorRole.Mid), 0)
        rapid_pen.setStyle(Qt.PenStyle.DashLine)
        burn_pen = QPen(QColor("#ff7a3d"), 0)
        for segment in segments[::stride]:
            pen = rapid_pen if segment.rapid or segment.power <= 0 else burn_pen
            self.preview_scene.addLine(
                segment.start[0],
                -segment.start[1],
                segment.end[0],
                -segment.end[1],
                pen,
            )
        self._update_position_marker()
        self.fit_preview()

    def _draw_artwork(self, pixmap: QPixmap, width_mm: float, height_mm: float) -> None:
        item = self.preview_scene.addPixmap(pixmap)
        item.setTransformationMode(Qt.TransformationMode.SmoothTransformation)
        item.setTransform(QTransform.fromScale(width_mm / pixmap.width(), height_mm / pixmap.height()))
        item.setPos(0, -height_mm)
        item.setOpacity(0.3)
        item.setZValue(-1)
        outline = QPen(QColor("#e56b2f"), 0)
        outline.setStyle(Qt.PenStyle.DotLine)
        self.preview_scene.addRect(0, -height_mm, width_mm, height_mm, outline)
        self.horizontal_ruler.set_span(0, width_mm, f"{width_mm:.2f} mm")
        self.vertical_ruler.set_span(0, height_mm, f"{height_mm:.2f} mm")

    def _draw_grid(self, minimum_x: float, maximum_x: float, minimum_y: float, maximum_y: float) -> None:
        span = max(maximum_x - minimum_x, maximum_y - minimum_y, 10)
        step = 1 if span <= 25 else 5 if span <= 100 else 10
        grid_color = self.palette().color(QPalette.ColorRole.Mid)
        grid_color.setAlpha(110)
        grid_pen = QPen(grid_color, 0)
        start_x = math.floor(minimum_x / step) * step
        end_x = math.ceil(maximum_x / step) * step
        start_y = math.floor(minimum_y / step) * step
        end_y = math.ceil(maximum_y / step) * step
        x_value = start_x
        while x_value <= end_x:
            self.preview_scene.addLine(x_value, -start_y, x_value, -end_y, grid_pen)
            x_value += step
        y_value = start_y
        while y_value <= end_y:
            self.preview_scene.addLine(start_x, -y_value, end_x, -y_value, grid_pen)
            y_value += step
        origin_pen = QPen(self.palette().color(QPalette.ColorRole.Highlight), 0)
        self.preview_scene.addLine(start_x, 0, end_x, 0, origin_pen)
        self.preview_scene.addLine(0, -start_y, 0, -end_y, origin_pen)

    def _update_position_marker(self) -> None:
        self.horizontal_ruler.set_marker_value(self.current_position[0] if self.connected else None)
        self.vertical_ruler.set_marker_value(self.current_position[1] if self.connected else None)
        if self.position_marker is not None and self.position_marker.scene() is self.preview_scene:
            self.preview_scene.removeItem(self.position_marker)
        width = max(0.8, self.preview_scene.sceneRect().width() / 150)
        x, y, _ = self.current_position
        self.position_marker = self.preview_scene.addEllipse(
            x - width / 2,
            -y - width / 2,
            width,
            width,
            QPen(QColor("#ffffff"), 0),
            QColor("#6ce5a5"),
        )
        self.position_marker.setZValue(10)
        self._update_position_guides()

    def _update_position_guides(self) -> None:
        for item in self._guide_items:
            if item.scene() is self.preview_scene:
                self.preview_scene.removeItem(item)
        self._guide_items = []
        if not self.connected:
            return
        visible = self.preview_view.mapToScene(self.preview_view.viewport().rect()).boundingRect()
        x, y, _ = self.current_position
        pen = QPen(QColor("#ff3b30"), 0)
        pen.setStyle(Qt.PenStyle.DashLine)
        self._guide_items = [
            self.preview_scene.addLine(x, -y, x, visible.top(), pen),
            self.preview_scene.addLine(visible.left(), -y, x, -y, pen),
        ]
        for item in self._guide_items:
            item.setZValue(9)

    def fit_preview(self) -> None:
        if not self.preview_scene.sceneRect().isEmpty():
            self.preview_view.fitInView(self.preview_scene.sceneRect(), Qt.AspectRatioMode.KeepAspectRatio)
            self.preview_view.viewChanged.emit()
