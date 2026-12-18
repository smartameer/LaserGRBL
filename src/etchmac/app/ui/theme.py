from __future__ import annotations

from PyQt6.QtCore import QEvent, QPointF, QRectF, QSize, Qt
from PyQt6.QtGui import (
    QColor,
    QFont,
    QFontDatabase,
    QGuiApplication,
    QIcon,
    QPainter,
    QPainterPath,
    QPalette,
    QPen,
    QPixmap,
)
from PyQt6.QtWidgets import QApplication, QFrame, QHBoxLayout, QPushButton

from ...appearance import is_dark


class ThemeMixin:
    def changeEvent(self, event) -> None:  # noqa: N802
        super().changeEvent(event)
        if event.type() in (QEvent.Type.PaletteChange, QEvent.Type.ApplicationPaletteChange) and hasattr(
            self, "preview_timer"
        ):
            self.preview_timer.start()  # redraw grid/axes in the new appearance
            self._apply_field_style()
            self._refresh_palette_icons()

    def _refresh_palette_icons(self) -> None:
        if not hasattr(self, "refresh_button"):
            return
        text_colour = self._icon_colour()
        self.refresh_button.setIcon(self._symbol_icon("refresh", text_colour))
        self.fit_button.setIcon(self._symbol_icon("fit", text_colour))
        self.crop_button.setIcon(self._symbol_icon("crop", text_colour))
        self.resize_button.setIcon(self._symbol_icon("resize", text_colour))
        self.emergency_button.setIcon(self._symbol_icon("stop", self._system_tint("red", self.palette())))
        self.unlock_button.setIcon(self._lock_icon(True, text_colour))
        self.aspect_lock.setIcon(self._lock_icon(self.aspect_lock.isChecked(), self._icon_colour(accent=self.aspect_lock.isChecked())))

    @staticmethod
    def _system_tint(name: str, palette: QPalette) -> QColor:
        """Apple system red, orange or green for the current appearance."""
        light, dark = {
            "red": ("#ff3b30", "#ff453a"),
            "orange": ("#ff9500", "#ff9f0a"),
            "green": ("#34c759", "#30d158"),
        }[name]
        return QColor(dark if is_dark(palette) else light)

    @staticmethod
    def _segment(*buttons: QPushButton) -> QFrame:
        segment = QFrame()
        segment.setObjectName("segment")
        segment.setStyleSheet(
            "QFrame#segment { background: rgba(142, 142, 147, 0.25); border-radius: 8px; }"
            " QFrame#segment QPushButton { background: transparent; border: none; border-radius: 6px; }"
            " QFrame#segment QPushButton:hover { background: rgba(142, 142, 147, 0.35); }"
            " QFrame#segment QPushButton:default { background: #0a84ff; }"
        )
        row = QHBoxLayout(segment)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        for button in buttons:
            button.setIconSize(QSize(16, 16))
            button.setMinimumSize(40, 30)
            row.addWidget(button)
        return segment

    @staticmethod
    def _symbol_icon(name: str, colour: QColor) -> QIcon:
        pixmap = QPixmap(32, 32)
        pixmap.setDevicePixelRatio(2)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(colour, 1.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        if name == "refresh":
            arc = QPainterPath()
            arc.arcMoveTo(QRectF(3.0, 3.0, 10.0, 10.0), 40)
            arc.arcTo(QRectF(3.0, 3.0, 10.0, 10.0), 40, 280)
            painter.drawPath(arc)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(colour)
            head = QPainterPath()
            head.moveTo(13.4, 9.3)
            head.lineTo(13.5, 12.6)
            head.lineTo(10.1, 9.8)
            head.closeSubpath()
            painter.drawPath(head)
        elif name in ("link", "unlink"):
            offset = 2.6 if name == "link" else 4.0
            painter.translate(8.0, 8.0)
            painter.rotate(-45)
            for dx in (-offset, offset):
                painter.drawRoundedRect(QRectF(dx - 3.2, -2.3, 6.4, 4.6), 2.3, 2.3)
        elif name == "stop":
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(colour)
            painter.drawRoundedRect(QRectF(4.0, 4.0, 8.0, 8.0), 1.5, 1.5)
        elif name == "fit":
            corners = QPainterPath()
            for x, y, sx, sy in ((3, 3, 1, 1), (13, 3, -1, 1), (3, 13, 1, -1), (13, 13, -1, -1)):
                corners.moveTo(x, y + 3 * sy)
                corners.lineTo(x, y)
                corners.lineTo(x + 3 * sx, y)
            painter.drawPath(corners)
        elif name == "crop":
            marks = QPainterPath()
            marks.moveTo(5, 1)
            marks.lineTo(5, 11)
            marks.lineTo(15, 11)
            marks.moveTo(1, 5)
            marks.lineTo(11, 5)
            marks.lineTo(11, 15)
            painter.drawPath(marks)
        elif name == "resize":
            painter.drawRect(QRectF(2.0, 2.0, 9.0, 9.0))
            arrow = QPainterPath()
            arrow.moveTo(8.0, 8.0)
            arrow.lineTo(14.5, 14.5)
            arrow.moveTo(10.0, 14.5)
            arrow.lineTo(14.5, 14.5)
            arrow.lineTo(14.5, 10.0)
            painter.drawPath(arrow)
        elif name == "trash":
            bin_path = QPainterPath()
            bin_path.moveTo(4.5, 4.5)
            bin_path.lineTo(5.3, 13.2)
            bin_path.lineTo(10.7, 13.2)
            bin_path.lineTo(11.5, 4.5)
            painter.drawPath(bin_path)
            painter.drawLine(QPointF(2.5, 4.5), QPointF(13.5, 4.5))
            handle = QPainterPath()
            handle.moveTo(6.5, 4.5)
            handle.lineTo(6.5, 2.8)
            handle.lineTo(9.5, 2.8)
            handle.lineTo(9.5, 4.5)
            painter.drawPath(handle)
            painter.drawLine(QPointF(7.0, 7.0), QPointF(7.0, 10.8))
            painter.drawLine(QPointF(9.0, 7.0), QPointF(9.0, 10.8))
        painter.end()
        return QIcon(pixmap)

    @staticmethod
    def _lock_icon(locked: bool, colour: QColor) -> QIcon:
        pixmap = QPixmap(32, 32)
        pixmap.setDevicePixelRatio(2)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        lift = 0.0 if locked else -2.0
        shackle = QPainterPath()
        shackle.moveTo(5.5, 7.5 + lift)
        shackle.lineTo(5.5, 5.5 + lift)
        shackle.arcTo(QRectF(5.5, 2.5 + lift, 5.0, 6.0), 180, -180)
        shackle.lineTo(10.5, 7.5 + lift if locked else 5.5)
        painter.setPen(QPen(colour, 1.6))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(shackle)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(colour)
        painter.drawRoundedRect(QRectF(3.0, 7.5, 10.0, 7.5), 1.8, 1.8)
        painter.end()
        return QIcon(pixmap)

    @staticmethod
    def _mono_font() -> QFont:
        """System monospace font at the same point size as the regular UI text."""
        font = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)
        font.setPointSizeF(QApplication.font().pointSizeF())
        return font

    def _dark_appearance(self) -> bool:
        return is_dark(self.palette())

    def _icon_colour(self, accent: bool = False) -> QColor:
        if accent:
            return QColor(Qt.GlobalColor.white)
        return QColor("#f5f5f7") if self._dark_appearance() else QColor("#1d1d1f")

    def _apply_theme(self) -> None:
        schemes = {"light": Qt.ColorScheme.Light, "dark": Qt.ColorScheme.Dark}
        QGuiApplication.styleHints().setColorScheme(schemes.get(self._theme, Qt.ColorScheme.Unknown))
