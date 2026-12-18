from __future__ import annotations

from pathlib import Path
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication, QFileDialog, QMessageBox
from ...gcode import RasterSettings, image_to_gcode, outline_to_gcode


class GcodeMixin:
    def generate_gcode(self) -> None:
        if self.image_path is None:
            return
        settings = RasterSettings(
            width_mm=self.width_input.value(),
            height_mm=self.height_input.value(),
            pixels_per_mm=self.resolution_input.value(),
            threshold=self.threshold_input.value(),
            maximum_power=self.power_slider.value(),
            feed_rate=self.feed_rate.value(),
            air_assist=self._air_command() if self.air_toggle.isChecked() else None,
            passes=self.passes_input.value(),
        )
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            if self.operation_mode.currentData() == "cut":
                commands = outline_to_gcode(self._generation_source(), settings)
            else:
                commands = image_to_gcode(self._generation_source(), settings)
        except (OSError, ValueError) as error:
            QMessageBox.critical(self, "G-code generation failed", str(error))
            return
        finally:
            QApplication.restoreOverrideCursor()
        self.gcode_editor.setPlainText("\n".join(commands))
        self.render_preview()
        self._log("INFO", f"Generated {len(commands):,} G-code lines", "#8fc7ff")

    def open_gcode(self) -> None:
        filename, _ = QFileDialog.getOpenFileName(
            self, "Open G-code", "", "G-code (*.gcode *.nc *.tap *.txt);;All files (*)"
        )
        if not filename:
            return
        try:
            content = Path(filename).read_text(encoding="utf-8")
        except (OSError, UnicodeError) as error:
            QMessageBox.critical(self, "Open failed", str(error))
            return
        self.gcode_editor.setPlainText(content)
        self.selected_file_label.setText(Path(filename).name)
        self.render_preview()

    def save_gcode(self) -> None:
        if not self.gcode_editor.toPlainText().strip():
            return
        filename, _ = QFileDialog.getSaveFileName(self, "Save G-code", "job.gcode", "G-code (*.gcode);;Text (*.txt)")
        if not filename:
            return
        try:
            Path(filename).write_text(self.gcode_editor.toPlainText(), encoding="utf-8")
        except OSError as error:
            QMessageBox.critical(self, "Save failed", str(error))
