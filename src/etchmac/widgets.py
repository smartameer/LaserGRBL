from __future__ import annotations

import math

from PyQt6.QtCore import QEvent, QPoint, QPointF, QRect, QRectF, QSize, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QFontDatabase, QIcon, QMouseEvent, QPainter, QPainterPath, QPalette, QPen, QPixmap
from PyQt6.QtWidgets import (
    QAbstractScrollArea,
    QAbstractSpinBox,
    QComboBox,
    QDoubleSpinBox,
    QFrame,
    QSpinBox,
    QGraphicsView,
    QLabel,
    QHBoxLayout,
    QSizePolicy,
    QStackedWidget,
    QTabBar,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from .appearance import field_colours, is_dark

# (step in mm, number of minor subdivisions) candidates, smallest first.
_RULER_STEPS: list[tuple[float, int]] = [
    (mantissa * 10.0**exponent, subdivisions)
    for exponent in range(-3, 6)
    for mantissa, subdivisions in ((1, 5), (2, 4), (5, 5))
]


class PreviewView(QGraphicsView):
    """Zoomable/pannable scene view that tells the rulers when the visible area changes."""

    viewChanged = pyqtSignal()  # noqa: N815
    selectionChanged = pyqtSignal(QRectF)  # noqa: N815
    selectionFinished = pyqtSignal()  # noqa: N815

    selecting = False
    resize_only = False  # corner/edge handles only, no new box or move
    keep_aspect = False  # corners only, drag keeps proportions
    _selection: QRectF | None = None
    _drag_mode = ""  # "new", "move", or edge letters such as "lt"
    _press_pos: QPointF | None = None
    _start_rect: QRectF | None = None
    _CURSORS = {
        "lt": Qt.CursorShape.SizeFDiagCursor,
        "rb": Qt.CursorShape.SizeFDiagCursor,
        "rt": Qt.CursorShape.SizeBDiagCursor,
        "lb": Qt.CursorShape.SizeBDiagCursor,
        "l": Qt.CursorShape.SizeHorCursor,
        "r": Qt.CursorShape.SizeHorCursor,
        "t": Qt.CursorShape.SizeVerCursor,
        "b": Qt.CursorShape.SizeVerCursor,
        "move": Qt.CursorShape.SizeAllCursor,
    }

    def set_selecting(self, enabled: bool, resize_only: bool = False) -> None:
        self.selecting = enabled
        self.resize_only = resize_only
        self._drag_mode = ""
        self._selection = None
        self.setDragMode(QGraphicsView.DragMode.NoDrag if enabled else QGraphicsView.DragMode.ScrollHandDrag)
        if enabled:
            self.viewport().setCursor(Qt.CursorShape.CrossCursor)
        else:
            self.viewport().unsetCursor()

    def set_selection(self, rect: QRectF | None) -> None:
        self._selection = rect

    def set_keep_aspect(self, enabled: bool) -> None:
        self.keep_aspect = enabled

    def _handle_at(self, pos: QPointF) -> str:
        if self._selection is None:
            return ""
        rect = self._selection
        tolerance = 12 / max(self.transform().m11(), 1e-6)  # 12 screen pixels in scene units
        edges = ""
        if abs(pos.x() - rect.left()) <= tolerance:
            edges += "l"
        elif abs(pos.x() - rect.right()) <= tolerance:
            edges += "r"
        if abs(pos.y() - rect.top()) <= tolerance:
            edges += "t"
        elif abs(pos.y() - rect.bottom()) <= tolerance:
            edges += "b"
        if self.keep_aspect and len(edges) == 1:
            return ""
        if edges:
            return edges
        return "move" if rect.contains(pos) and not self.resize_only else ""

    def _proportional_rect(self, pos: QPointF) -> QRectF:
        start = self._start_rect
        anchor_x = start.right() if "l" in self._drag_mode else start.left()
        anchor_y = start.bottom() if "t" in self._drag_mode else start.top()
        scale = max(
            abs(pos.x() - anchor_x) / max(start.width(), 1e-6),
            abs(pos.y() - anchor_y) / max(start.height(), 1e-6),
        )
        width, height = start.width() * scale, start.height() * scale
        end_x = anchor_x + (width if pos.x() >= anchor_x else -width)
        end_y = anchor_y + (height if pos.y() >= anchor_y else -height)
        return QRectF(QPointF(anchor_x, anchor_y), QPointF(end_x, end_y)).normalized()

    def _drag_rect(self, pos: QPointF) -> QRectF:
        if self._drag_mode == "new":
            return QRectF(self._press_pos, pos).normalized()
        if self._drag_mode == "move":
            return self._start_rect.translated(pos - self._press_pos)
        if self.keep_aspect:
            return self._proportional_rect(pos)
        left, right = self._start_rect.left(), self._start_rect.right()
        top, bottom = self._start_rect.top(), self._start_rect.bottom()
        if "l" in self._drag_mode:
            left = pos.x()
        if "r" in self._drag_mode:
            right = pos.x()
        if "t" in self._drag_mode:
            top = pos.y()
        if "b" in self._drag_mode:
            bottom = pos.y()
        return QRectF(QPointF(left, top), QPointF(right, bottom)).normalized()

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if self.selecting and event.button() == Qt.MouseButton.LeftButton:
            pos = self.mapToScene(event.position().toPoint())
            self._press_pos = pos
            handle = self._handle_at(pos)
            if handle:
                self._drag_mode = handle
                self._start_rect = QRectF(self._selection)
            elif not self.resize_only:
                self._drag_mode = "new"
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if not self.selecting:
            super().mouseMoveEvent(event)
            return
        pos = self.mapToScene(event.position().toPoint())
        if self._drag_mode:
            self._selection = self._drag_rect(pos)
            self.selectionChanged.emit(self._selection)
            return
        handle = self._handle_at(pos)
        self.viewport().setCursor(self._CURSORS.get(handle, Qt.CursorShape.CrossCursor))

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if self._drag_mode:
            self._drag_mode = ""
            self.selectionFinished.emit()
            return
        super().mouseReleaseEvent(event)

    def wheelEvent(self, event) -> None:  # noqa: N802
        if self.selecting:
            return
        factor = 1.15 if event.angleDelta().y() > 0 else 1 / 1.15
        self.scale(factor, factor)
        self.viewChanged.emit()

    def scrollContentsBy(self, dx: int, dy: int) -> None:  # noqa: N802
        super().scrollContentsBy(dx, dy)
        self.viewChanged.emit()

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self.viewChanged.emit()


class RulerWidget(QWidget):
    """Millimetre ruler that follows a PreviewView. Y values grow upwards, like the machine."""

    THICKNESS = 26

    def __init__(self, view: PreviewView, orientation: Qt.Orientation) -> None:
        super().__init__()
        self.view = view
        self.orientation = orientation
        self.horizontal = orientation == Qt.Orientation.Horizontal
        self.marker_value: float | None = None
        self.span: tuple[float, float, str] | None = None
        if self.horizontal:
            self.setFixedHeight(self.THICKNESS)
            self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        else:
            self.setFixedWidth(self.THICKNESS + 4)
            self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Expanding)
        view.viewChanged.connect(self.update)

    def set_marker_value(self, value: float | None) -> None:
        self.marker_value = value
        self.update()

    def set_span(self, start: float | None, end: float | None = None, text: str = "") -> None:
        self.span = None if start is None or end is None else (start, end, text)
        self.update()

    @staticmethod
    def _pick_step(pixels_per_mm: float, minimum_pixels: float = 64.0) -> tuple[float, int]:
        for step, subdivisions in _RULER_STEPS:
            if step * pixels_per_mm >= minimum_pixels:
                return step, subdivisions
        return _RULER_STEPS[-1]

    @staticmethod
    def _label(value: float, step: float) -> str:
        decimals = max(0, -math.floor(math.log10(step) + 1e-9))
        text = f"{value:.{decimals}f}"
        return "0" if float(text) == 0 else text

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        palette = self.palette()
        background = palette.color(QPalette.ColorRole.Window)
        tick_color = QColor("#ffffff") if is_dark(palette) else QColor("#1d1d1f")
        text_color = palette.color(QPalette.ColorRole.PlaceholderText)
        origin_color = palette.color(QPalette.ColorGroup.Active, QPalette.ColorRole.Highlight)
        painter.fillRect(self.rect(), background)
        pixels_per_mm = abs(self.view.transform().m11())
        if pixels_per_mm <= 0 or not math.isfinite(pixels_per_mm):
            return

        step, subdivisions = self._pick_step(pixels_per_mm)
        minor = step / subdivisions
        draw_minor = minor * pixels_per_mm >= 5

        font = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)
        font.setPointSizeF(max(8.0, self.font().pointSizeF() - 2))
        painter.setFont(font)
        length = self.width() if not self.horizontal else self.height()

        if self.horizontal:
            first = self.view.mapToScene(QPoint(0, 0)).x()
            last = self.view.mapToScene(QPoint(self.width(), 0)).x()
        else:
            # Machine Y is the negated scene Y, so the bottom of the view is the smallest value.
            first = -self.view.mapToScene(QPoint(0, self.height())).y()
            last = -self.view.mapToScene(QPoint(0, 0)).y()

        start = math.floor(first / minor) * minor
        count = int(round((last - start) / minor)) + 2
        # Guard against absurd loops if the view is degenerate.
        count = max(0, min(count, 4_000))

        for index in range(count):
            value = start + index * minor
            major = abs(value / step - round(value / step)) < 1e-6
            if not major and not draw_minor:
                continue
            if self.horizontal:
                position = self.view.mapFromScene(QPointF(value, 0)).x()
            else:
                position = self.view.mapFromScene(QPointF(0, -value)).y()
            is_origin = major and abs(value) < step * 1e-6
            painter.setPen(QPen(origin_color if is_origin else tick_color, 1))
            tick = length - 1 if major else length * 0.35
            if self.horizontal:
                painter.drawLine(position, int(length - tick), position, length)
            else:
                painter.drawLine(int(length - tick), position, length, position)
            if major:
                painter.setPen(origin_color if is_origin else text_color)
                text = self._label(value, step)
                if self.horizontal:
                    painter.drawText(position + 3, 1, 60, self.height() - 4, Qt.AlignmentFlag.AlignTop, text)
                else:
                    painter.save()
                    painter.translate(1, position - 3)
                    painter.rotate(-90)
                    painter.drawText(0, 0, 60, self.width() - 4, Qt.AlignmentFlag.AlignTop, text)
                    painter.restore()

        if self.marker_value is not None:
            red = QColor("#ff3b30")
            text = f"{self.marker_value:.3f}"
            painter.setBrush(red)
            painter.setPen(QPen(red, 1))
            if self.horizontal:
                position = self.view.mapFromScene(QPointF(self.marker_value, 0)).x()
                painter.drawEllipse(QPointF(position, length / 2), 4, 4)
                painter.drawText(position + 7, 0, 80, self.height(), Qt.AlignmentFlag.AlignVCenter, text)
            else:
                position = self.view.mapFromScene(QPointF(0, -self.marker_value)).y()
                painter.drawEllipse(QPointF(length / 2, position), 4, 4)
                painter.save()
                painter.translate(1, position + 7)
                painter.rotate(-90)
                painter.drawText(0, 0, 80, self.width() - 4, Qt.AlignmentFlag.AlignTop, text)
                painter.restore()
            painter.setBrush(Qt.BrushStyle.NoBrush)

        if self.span is not None:
            start, end, text = self.span
            if self.horizontal:
                first = self.view.mapFromScene(QPointF(start, 0)).x()
                last = self.view.mapFromScene(QPointF(end, 0)).x()
            else:
                first = self.view.mapFromScene(QPointF(0, -start)).y()
                last = self.view.mapFromScene(QPointF(0, -end)).y()
            middle = (first + last) / 2
            label_length = painter.fontMetrics().horizontalAdvance(text) + 8
            painter.setPen(QPen(QColor("#ff3b30"), 1))
            if self.horizontal:
                rect = QRectF(middle - label_length / 2, 0, label_length, self.height())
                painter.fillRect(rect, background)
                painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, text)
            else:
                painter.save()
                painter.translate(0, middle)
                painter.rotate(-90)
                rect = QRectF(-label_length / 2, 0, label_length, self.width())
                painter.fillRect(rect, background)
                painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, text)
                painter.restore()

        painter.setPen(QPen(palette.color(QPalette.ColorRole.Mid), 1))
        if self.horizontal:
            painter.drawLine(0, self.height() - 1, self.width(), self.height() - 1)
        else:
            painter.drawLine(self.width() - 1, 0, self.width() - 1, self.height())


class JoystickPad(QWidget):
    """Round jog pad: four chevron sectors around a Home button."""

    jog = pyqtSignal(str)  # "x+", "x-", "y+", "y-"
    homeRequested = pyqtSignal()  # noqa: N815

    # name -> (centre angle in degrees counter-clockwise from east, clockwise chevron rotation, tooltip)
    _SECTORS = {
        "y+": (90.0, 0.0, "Jog Y+"),
        "x+": (0.0, 90.0, "Jog X+"),
        "y-": (270.0, 180.0, "Jog Y−"),
        "x-": (180.0, 270.0, "Jog X−"),
    }

    def __init__(self, size: int = 150) -> None:
        super().__init__()
        self.setFixedSize(size, size)
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._hover: str | None = None
        self._pressed: str | None = None

    # -- geometry -----------------------------------------------------------------
    def _radii(self) -> tuple[float, float]:
        outer = min(self.width(), self.height()) / 2 - 2
        return outer, outer * 0.36

    def _region_at(self, point: QPointF) -> str | None:
        outer, inner = self._radii()
        dx = point.x() - self.width() / 2
        dy = point.y() - self.height() / 2
        distance = math.hypot(dx, dy)
        if distance <= inner:
            return "home"
        if distance > outer:
            return None
        angle = math.degrees(math.atan2(-dy, dx)) % 360
        if 45 <= angle < 135:
            return "y+"
        if 135 <= angle < 225:
            return "x-"
        if 225 <= angle < 315:
            return "y-"
        return "x+"

    def _sector_path(self, centre_angle: float) -> QPainterPath:
        outer, inner = self._radii()
        centre = QPointF(self.width() / 2, self.height() / 2)
        gap = 3.0
        start = centre_angle - 45 + gap
        span = 90 - 2 * gap
        outer_rect = QRectF(centre.x() - outer, centre.y() - outer, outer * 2, outer * 2)
        ring = inner + 3
        inner_rect = QRectF(centre.x() - ring, centre.y() - ring, ring * 2, ring * 2)
        path = QPainterPath()
        path.arcMoveTo(outer_rect, start)
        path.arcTo(outer_rect, start, span)
        path.arcTo(inner_rect, start + span, -span)
        path.closeSubpath()
        return path

    # -- painting -----------------------------------------------------------------
    def _group(self) -> QPalette.ColorGroup:
        return QPalette.ColorGroup.Active if self.isEnabled() else QPalette.ColorGroup.Disabled

    def _fill_for(self, region: str) -> QColor:
        palette = self.palette()
        base = palette.color(self._group(), QPalette.ColorRole.Button)
        if not self.isEnabled():
            return base
        if self._pressed == region:
            return palette.color(QPalette.ColorGroup.Active, QPalette.ColorRole.Highlight)
        if self._hover == region:
            return base.lighter(125) if base.lightness() < 128 else base.darker(108)
        return base

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        outer, inner = self._radii()
        centre = QPointF(self.width() / 2, self.height() / 2)
        palette = self.palette()
        border = palette.color(QPalette.ColorRole.Mid)
        icon = palette.color(self._group(), QPalette.ColorRole.ButtonText)

        for name, (angle, rotation, _tip) in self._SECTORS.items():
            painter.setPen(QPen(border, 1))
            painter.setBrush(self._fill_for(name))
            painter.drawPath(self._sector_path(angle))

            # Chevron in the middle of the sector.
            middle = (outer + inner + 3) / 2
            size = outer * 0.13
            painter.save()
            painter.translate(
                centre.x() + middle * math.cos(math.radians(angle)),
                centre.y() - middle * math.sin(math.radians(angle)),
            )
            painter.rotate(rotation)
            pen = QPen(icon, 2.4)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPolyline([QPointF(-size, size * 0.5), QPointF(0, -size * 0.5), QPointF(size, size * 0.5)])
            painter.restore()

        # Home button.
        painter.setPen(QPen(border, 1))
        painter.setBrush(self._fill_for("home"))
        painter.drawEllipse(centre, inner, inner)

        unit = inner * 0.5
        painter.save()
        painter.translate(centre)
        pen = QPen(icon, 1.8)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        house = QPainterPath()
        house.moveTo(-1.0 * unit, -0.05 * unit)
        house.lineTo(0, -0.95 * unit)
        house.lineTo(1.0 * unit, -0.05 * unit)
        house.moveTo(-0.7 * unit, -0.3 * unit)
        house.lineTo(-0.7 * unit, 0.8 * unit)
        house.lineTo(0.7 * unit, 0.8 * unit)
        house.lineTo(0.7 * unit, -0.3 * unit)
        house.moveTo(-0.2 * unit, 0.8 * unit)
        house.lineTo(-0.2 * unit, 0.3 * unit)
        house.lineTo(0.2 * unit, 0.3 * unit)
        house.lineTo(0.2 * unit, 0.8 * unit)
        painter.drawPath(house)
        painter.restore()

    # -- interaction --------------------------------------------------------------
    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        region = self._region_at(event.position())
        if region != self._hover:
            self._hover = region
            if region == "home":
                self.setToolTip("Return to X0 Y0")
            elif region:
                self.setToolTip(self._SECTORS[region][2])
            else:
                self.setToolTip("")
            self.update()

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._hover = None
        self._pressed = None
        self.update()

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and self.isEnabled():
            self._pressed = self._region_at(event.position())
            self.update()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        pressed, self._pressed = self._pressed, None
        self.update()
        if event.button() != Qt.MouseButton.LeftButton or not self.isEnabled() or pressed is None:
            return
        if self._region_at(event.position()) != pressed:
            return
        if pressed == "home":
            self.homeRequested.emit()
        else:
            self.jog.emit(pressed)


def _bottom_panel_icon(shown: bool, colour: QColor) -> QIcon:
    """Window outline with a bottom band filled when the panel is shown, like Xcode's panel toggle."""
    pixmap = QPixmap(32, 32)
    pixmap.setDevicePixelRatio(2)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(QPen(colour, 1.2))
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawRoundedRect(QRectF(1.5, 2.5, 13, 11), 2, 2)
    painter.drawLine(QPointF(1.5, 9.5), QPointF(14.5, 9.5))
    if shown:
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(colour)
        painter.drawRect(QRectF(2.5, 10.5, 11, 2.5))
    painter.end()
    return QIcon(pixmap)


class _StepperMixin:
    """Spin box whose up/down steppers are drawn inside its rounded field."""

    STEPPER_WIDTH = 22

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)

    def paintEvent(self, event) -> None:  # noqa: N802
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        colour = QColor("#98989d" if is_dark(self.palette()) else "#6e6e73")
        if not self.isEnabled():
            colour.setAlphaF(0.4)
        painter.setPen(QPen(colour, 1.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        cx = self.width() - self.STEPPER_WIDTH / 2 - 2
        top_y = self.height() / 2 - 4
        bottom_y = self.height() / 2 + 4
        for tip_y, base_y in ((top_y - 1.5, top_y + 1.5), (bottom_y + 1.5, bottom_y - 1.5)):
            chevron = QPainterPath()
            chevron.moveTo(cx - 3.5, base_y)
            chevron.lineTo(cx, tip_y)
            chevron.lineTo(cx + 3.5, base_y)
            painter.drawPath(chevron)
        painter.end()

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.position().x() >= self.width() - self.STEPPER_WIDTH:
            if event.position().y() < self.height() / 2:
                self.stepUp()
            else:
                self.stepDown()
            event.accept()
            return
        super().mousePressEvent(event)


class IntStepperBox(_StepperMixin, QSpinBox):
    """Integer spin box with drawn steppers."""


class FloatStepperBox(_StepperMixin, QDoubleSpinBox):
    """Decimal spin box with drawn steppers."""


class PopupField(QComboBox):
    """Combo box drawn as a rounded field with a circular up/down chevron."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumHeight(30)

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        palette = self.palette()
        group = QPalette.ColorGroup.Active if self.isEnabled() else QPalette.ColorGroup.Disabled
        dark = is_dark(palette)
        background, border = field_colours(palette)

        frame = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        painter.setPen(QPen(QColor(border), 1))
        painter.setBrush(QColor(background))
        painter.drawRoundedRect(frame, 7, 7)

        text_rect = QRectF(frame.left() + 10, frame.top(), frame.width() - 10 - 36, frame.height())
        ink = palette.color(group, QPalette.ColorRole.ButtonText)
        painter.setPen(ink)
        painter.drawText(text_rect, int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter), self.currentText())

        circle = QRectF(0, 0, 20, 20)
        circle.moveCenter(QPointF(frame.right() - 15, frame.center().y()))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#3a3a3c" if dark else "#e5e5ea"))
        painter.drawEllipse(circle)

        cx, cy = circle.center().x(), circle.center().y()
        painter.setPen(QPen(ink, 1.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        up = QPainterPath()
        up.moveTo(cx - 3.5, cy - 1)
        up.lineTo(cx, cy - 4)
        up.lineTo(cx + 3.5, cy - 1)
        down = QPainterPath()
        down.moveTo(cx - 3.5, cy + 1)
        down.lineTo(cx, cy + 4)
        down.lineTo(cx + 3.5, cy + 1)
        painter.drawPath(up)
        painter.drawPath(down)
        painter.end()


class _IconButton(QToolButton):
    """Icon-only button drawn without any frame or bezel."""

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        target = QRect(QPoint(0, 0), self.iconSize())
        target.moveCenter(self.rect().center())
        self.icon().paint(painter, target)


def _card_colours(palette: QPalette) -> tuple[QColor, QColor, QColor]:
    """Body fill, header fill and divider colour for a card drawn from the system palette."""
    window = palette.color(QPalette.ColorRole.Window)
    dark = is_dark(palette)
    fill = window.lighter(128) if dark else window.darker(104)
    header_fill = window.lighter(140) if dark else window.darker(109)
    border = palette.color(QPalette.ColorRole.Mid)
    border.setAlpha(150)
    return fill, header_fill, border


class BottomPanel(QWidget):
    """Console card in the same style as the sidebar cards: tabs and minimise icon in the header."""

    RADIUS = 9.0

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._shown = True
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 0, 10, 10)
        layout.setSpacing(0)

        self.header_bar = QWidget()
        header = QHBoxLayout(self.header_bar)
        header.setContentsMargins(14, 7, 8, 7)
        header.setSpacing(8)
        self.tab_bar = QTabBar()
        self.tab_bar.setExpanding(False)
        self.tab_bar.setDrawBase(False)
        self.tab_bar.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.toggle = _IconButton()
        self.toggle.setFixedSize(24, 24)
        self.toggle.setIconSize(QSize(16, 16))
        self.toggle.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.toggle.setToolTip("Minimise panel")
        header.addWidget(self.tab_bar)
        header.addStretch(1)
        header.addWidget(self.toggle)
        layout.addWidget(self.header_bar)

        self.body_widget = QWidget()
        body = QVBoxLayout(self.body_widget)
        body.setContentsMargins(12, 10, 12, 12)
        body.setSpacing(0)
        self.stack = QStackedWidget()
        body.addWidget(self.stack)
        layout.addWidget(self.body_widget, 1)
        self.tab_bar.currentChanged.connect(self.stack.setCurrentIndex)
        self._apply_card_palette()
        self._refresh_toggle_icon()

    def _refresh_toggle_icon(self) -> None:
        colour = self.toggle.palette().color(QPalette.ColorRole.ButtonText)
        self.toggle.setIcon(_bottom_panel_icon(self._shown, colour))

    def _apply_card_palette(self) -> None:
        fill, _, _ = _card_colours(self.palette())
        for index in range(self.stack.count()):
            page = self.stack.widget(index)
            page_palette = page.palette()
            page_palette.setColor(QPalette.ColorRole.Base, fill)
            page.setPalette(page_palette)

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        fill, header_fill, border = _card_colours(self.palette())
        margins = self.layout().contentsMargins()
        rect = QRectF(self.rect()).adjusted(
            margins.left() + 0.5, margins.top() + 0.5, -margins.right() - 0.5, -margins.bottom() - 0.5
        )
        outline = QPainterPath()
        outline.addRoundedRect(rect, self.RADIUS, self.RADIUS)
        painter.fillPath(outline, fill)

        header_bottom = self.header_bar.geometry().bottom() + 1
        painter.save()
        painter.setClipPath(outline)
        painter.fillRect(QRectF(rect.left(), rect.top(), rect.width(), header_bottom - rect.top()), header_fill)
        painter.restore()

        if self._shown:
            painter.setPen(QPen(border, 1))
            painter.drawLine(QPointF(rect.left(), header_bottom), QPointF(rect.right(), header_bottom))
        painter.setPen(QPen(border, 1))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(outline)

    def changeEvent(self, event) -> None:  # noqa: N802
        super().changeEvent(event)
        if event.type() in (QEvent.Type.PaletteChange, QEvent.Type.ApplicationPaletteChange) and hasattr(
            self, "header_bar"
        ):
            self._apply_card_palette()
            self._refresh_toggle_icon()
            self.update()

    def add_page(self, widget: QWidget, title: str) -> None:
        if isinstance(widget, QAbstractScrollArea):
            widget.setFrameShape(QFrame.Shape.NoFrame)
        self.tab_bar.addTab(title)
        self.stack.addWidget(widget)
        self._apply_card_palette()

    def set_current_widget(self, widget: QWidget) -> None:
        index = self.stack.indexOf(widget)
        if index >= 0:
            self.tab_bar.setCurrentIndex(index)

    def header_height(self) -> int:
        margins = self.layout().contentsMargins()
        return self.header_bar.sizeHint().height() + margins.top() + margins.bottom()

    def set_collapsed(self, collapsed: bool) -> None:
        self.body_widget.setVisible(not collapsed)
        self._shown = not collapsed
        self._refresh_toggle_icon()
        self.toggle.setToolTip("Expand panel" if collapsed else "Minimise panel")


class Card(QFrame):
    """Grouped content card: title header, divider, padded body. Colours come from the system palette."""

    RADIUS = 9.0

    def __init__(self, title: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFrameShape(QFrame.Shape.NoFrame)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        self.header_bar = QWidget()
        self._header_layout = QHBoxLayout(self.header_bar)
        self._header_layout.setContentsMargins(14, 9, 14, 9)
        self.header = QLabel(title)
        header_font = self.header.font()
        header_font.setBold(True)
        self.header.setFont(header_font)
        self._header_layout.addWidget(self.header)
        self._header_layout.addStretch(1)
        outer.addWidget(self.header_bar)

        body = QWidget()
        self.body = QVBoxLayout(body)
        self.body.setContentsMargins(14, 12, 14, 14)
        self.body.setSpacing(10)
        outer.addWidget(body)

    def add_header_widget(self, widget: QWidget) -> None:
        """Place a widget at the right end of the card header."""
        self._header_layout.addWidget(widget)

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        fill, header_fill, border = _card_colours(self.palette())

        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        outline = QPainterPath()
        outline.addRoundedRect(rect, self.RADIUS, self.RADIUS)
        painter.fillPath(outline, fill)

        header_height = self.header_bar.geometry().bottom() + 1
        painter.save()
        painter.setClipPath(outline)
        painter.fillRect(QRectF(0, 0, self.width(), header_height), header_fill)
        painter.restore()

        painter.setPen(QPen(border, 1))
        painter.drawLine(QPointF(0.5, header_height), QPointF(self.width() - 0.5, header_height))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(outline)
