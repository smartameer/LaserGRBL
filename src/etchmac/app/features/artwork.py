from __future__ import annotations

from pathlib import Path
from PIL import Image
from PyQt6.QtCore import QRect, QRectF, Qt
from PyQt6.QtGui import QBrush, QColor, QPalette, QPen, QPixmap
from PyQt6.QtWidgets import QDoubleSpinBox, QFileDialog


class ArtworkMixin:
    def select_image(self) -> None:
        filename, _ = QFileDialog.getOpenFileName(
            self,
            "Open artwork",
            "",
            "Images (*.png *.jpg *.jpeg *.bmp *.tif *.tiff)",
        )
        if not filename:
            return
        if self.image_path is not None:
            # The previous image's G-code would otherwise stay on the preview as a second layer.
            self.gcode_editor.clear()
        self.image_path = Path(filename)
        self.crop_fraction = None
        self._exit_selection_mode()
        pixmap = QPixmap(filename)
        self.artwork_pixmap = None if pixmap.isNull() else pixmap
        self.aspect_ratio = pixmap.width() / pixmap.height() if self.artwork_pixmap else None
        if self.aspect_lock.isChecked():
            self._apply_aspect_from_width()
        self.selected_file_label.setText(self.image_path.name)
        self._update_controls()
        self.render_preview()

    def _set_silently(self, field: QDoubleSpinBox, value: float) -> None:
        field.blockSignals(True)
        field.setValue(value)
        field.blockSignals(False)

    def _apply_aspect_from_width(self) -> None:
        if self.aspect_ratio:
            self._set_silently(self.height_input, self.width_input.value() / self.aspect_ratio)

    def _on_width_changed(self, _value: float) -> None:
        if self.aspect_lock.isChecked():
            self._apply_aspect_from_width()
        self.preview_timer.start()

    def _on_height_changed(self, value: float) -> None:
        if self.aspect_lock.isChecked() and self.aspect_ratio:
            self._set_silently(self.width_input, value * self.aspect_ratio)
        self.preview_timer.start()

    def _on_aspect_lock_toggled(self, locked: bool) -> None:
        self.aspect_lock.setIcon(self._lock_icon(locked, self._icon_colour(accent=locked)))
        self.aspect_lock.setToolTip(
            "Aspect ratio locked: changing width or height keeps the image proportions.\nClick to unlock."
            if locked
            else "Aspect ratio unlocked: width and height are independent.\nClick to lock."
        )
        if locked:
            # Snap back to the image's real proportions, keeping the current width.
            self._apply_aspect_from_width()
            self.preview_timer.start()
        if self._selection_mode == "resize":
            self.preview_view.set_keep_aspect(locked)
            box = self._resize_box()
            self.preview_view.set_selection(box)
            self._on_selection_changed(box)

    def toggle_selection(self, mode: str) -> None:
        if self._selection_mode != mode:
            self._enter_selection_mode(mode)
            return
        if mode == "crop" and self._selection_rect is not None:
            self._apply_crop_selection()
            return
        self._exit_selection_mode()

    def _enter_selection_mode(self, mode: str) -> None:
        self._selection_mode = mode
        self._selection_rect = None
        if mode == "resize":
            box = self._resize_box()
            self.preview_view.set_selecting(True, resize_only=True)
            self.preview_view.set_keep_aspect(self.aspect_lock.isChecked())
            self.preview_view.set_selection(box)
            self._on_selection_changed(box)
        else:
            self.preview_view.set_selecting(True)
        self._update_selection_buttons()
        self.fit_preview()

    def _exit_selection_mode(self) -> None:
        self._selection_mode = None
        self._selection_rect = None
        self.preview_view.set_selecting(False)
        self._update_selection_buttons()

    def _update_selection_buttons(self) -> None:
        has_rect = self._selection_rect is not None
        self.crop_button.setDefault(self._selection_mode == "crop" and has_rect)
        self.resize_button.setDefault(self._selection_mode == "resize" and has_rect)

    def _apply_crop_selection(self) -> None:
        rect = self._selection_rect
        self._exit_selection_mode()
        width_mm = self.width_input.value()
        height_mm = self.height_input.value()
        if rect is None or width_mm <= 0 or height_mm <= 0:
            self.render_preview()
            return
        # Scene y grows upwards, so the artwork's top edge is at -height_mm.
        left = min(max(rect.left() / width_mm, 0.0), 1.0)
        right = min(max(rect.right() / width_mm, 0.0), 1.0)
        top = min(max((rect.top() + height_mm) / height_mm, 0.0), 1.0)
        bottom = min(max((rect.bottom() + height_mm) / height_mm, 0.0), 1.0)
        if right - left < 0.01 or bottom - top < 0.01:
            self.render_preview()
            return
        x0, y0, x1, y1 = self.crop_fraction or (0.0, 0.0, 1.0, 1.0)
        span_x, span_y = x1 - x0, y1 - y0
        self.crop_fraction = (
            x0 + left * span_x,
            y0 + top * span_y,
            x0 + right * span_x,
            y0 + bottom * span_y,
        )
        self._set_silently(self.width_input, width_mm * (right - left))
        self._set_silently(self.height_input, height_mm * (bottom - top))
        self.aspect_ratio = self.width_input.value() / self.height_input.value()
        self.render_preview()
        self._update_controls()

    def _resize_box(self) -> QRectF:
        return QRectF(0.0, -self.height_input.value(), self.width_input.value(), self.height_input.value())

    def _on_selection_finished(self) -> None:
        if self._selection_mode != "resize" or self._selection_rect is None:
            return
        rect = self._selection_rect
        if rect.width() >= 0.1 and rect.height() >= 0.1:
            self._set_silently(self.width_input, rect.width())
            self._set_silently(self.height_input, rect.height())
            self.aspect_ratio = self.width_input.value() / max(self.height_input.value(), 1e-6)
        # Re-anchor the box to the artwork's bottom-left origin at its new size.
        box = QRectF(0.0, -self.height_input.value(), self.width_input.value(), self.height_input.value())
        self.preview_view.set_selection(box)
        self._on_selection_changed(box)
        self._update_controls()
        self.generate_gcode()

    def _on_selection_changed(self, rect: QRectF) -> None:
        self._selection_rect = rect
        if self._selection_item is None:
            highlight = self.palette().color(QPalette.ColorRole.Highlight)
            pen = QPen(highlight, 0)
            pen.setStyle(Qt.PenStyle.DashLine)
            fill = QColor(highlight)
            fill.setAlpha(45)
            self._selection_item = self.preview_scene.addRect(rect, pen, QBrush(fill))
            self._selection_item.setZValue(20)
        else:
            self._selection_item.setRect(rect)
        self._update_selection_buttons()

    def _displayed_artwork(self) -> QPixmap | None:
        if self.artwork_pixmap is None or self.crop_fraction is None:
            return self.artwork_pixmap
        x0, y0, x1, y1 = self.crop_fraction
        pixmap = self.artwork_pixmap
        return pixmap.copy(
            QRect(
                round(x0 * pixmap.width()),
                round(y0 * pixmap.height()),
                round((x1 - x0) * pixmap.width()),
                round((y1 - y0) * pixmap.height()),
            )
        )

    def _generation_source(self) -> Path | Image.Image | None:
        if self.crop_fraction is None:
            return self.image_path
        image = Image.open(self.image_path)
        x0, y0, x1, y1 = self.crop_fraction
        return image.crop(
            (
                round(x0 * image.width),
                round(y0 * image.height),
                round(x1 * image.width),
                round(y1 * image.height),
            )
        )
