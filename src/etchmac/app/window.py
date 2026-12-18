from __future__ import annotations

import html
import sys
from pathlib import Path
from PyQt6.QtCore import QRectF, QTimer
from PyQt6.QtGui import QCloseEvent, QColor, QPixmap
from PyQt6.QtSerialPort import QSerialPort
from PyQt6.QtWidgets import QApplication, QGraphicsEllipseItem, QMainWindow, QMessageBox
from .. import __version__
from ..grbl import GCodeStreamer, GrblLineBuffer, GrblStatus, StreamState

from .features.artwork import ArtworkMixin
from .ui.cards import CardsMixin
from .features.connection import ConnectionMixin
from .ui.dialogs import DialogsMixin
from .features.gcode_actions import GcodeMixin
from .features.job import JobMixin
from .ui.layout import LayoutMixin
from .features.machine import MachineMixin
from .features.preview import PreviewMixin
from .features.projects import ProjectsMixin
from .ui.theme import ThemeMixin


class LaserControllerWindow(LayoutMixin, CardsMixin, ThemeMixin, DialogsMixin, MachineMixin, ConnectionMixin, ArtworkMixin, GcodeMixin, PreviewMixin, JobMixin, ProjectsMixin, QMainWindow):
    def __init__(self, demo_mode: bool = False) -> None:
        super().__init__()
        self.demo_mode = demo_mode
        self.connected = False
        self.connecting = False
        self.image_path: Path | None = None
        self.artwork_pixmap: QPixmap | None = None
        self.aspect_ratio: float | None = None  # image width / height
        self._frame_queue: list[str] = []  # frame moves waiting for GRBL 'ok'
        self.crop_fraction: tuple[float, float, float, float] | None = None  # x0, y0, x1, y1 of the original image
        self._selection_mode: str | None = None  # "crop" or "resize"
        self._selection_rect: QRectF | None = None
        self._selection_item = None
        self.bottom_collapsed = False
        self._bottom_height = 200
        self.status_report = GrblStatus(raw="", state="Disconnected")
        self.current_position = (0.0, 0.0, 0.0)
        self.position_marker: QGraphicsEllipseItem | None = None
        self._guide_items: list = []
        self.line_buffer = GrblLineBuffer()
        self.streamer = GCodeStreamer()

        self.serial_port = QSerialPort(self)
        self.serial_port.readyRead.connect(self._read_serial_data)
        self.serial_port.errorOccurred.connect(self._serial_error)

        self.status_timer = QTimer(self)
        self.status_timer.setInterval(400)
        self.status_timer.timeout.connect(self.request_status)

        self.detection_timer = QTimer(self)
        self.detection_timer.setSingleShot(True)
        self.detection_timer.timeout.connect(self._detection_failed)

        self.job_timer = QTimer(self)
        self.job_timer.setInterval(500)
        self.job_timer.timeout.connect(self._update_job_progress)

        self.preview_timer = QTimer(self)
        self.preview_timer.setSingleShot(True)
        self.preview_timer.setInterval(350)
        self.preview_timer.timeout.connect(self.render_preview)

        self._build_interface()
        self._style_widgets()
        self.populate_ports()
        self._set_connected(False)

        if self.demo_mode:
            self._load_demo_job()
            self.show_playground()
        else:
            self.show_projects()

    def _update_controls(self) -> None:
        busy = self.streamer.is_active
        jogging_allowed = self.connected and not busy and self.status_report.state in {"Idle", "Jog"}
        for control in getattr(self, "motion_controls", []):
            control.setEnabled(jogging_allowed)

        has_port = self.port_combo.currentData() is not None
        self.connect_button.setEnabled((has_port and not busy) or self.connected or self.connecting)
        self.port_combo.setEnabled(not self.connected and not self.connecting)
        self.refresh_button.setEnabled(not self.connected and not self.connecting)
        self.start_button.setEnabled(
            self.connected and not busy and not self._frame_queue and bool(self.gcode_editor.toPlainText().strip())
        )
        self.frame_button.setEnabled(self.connected and not busy and not self._frame_queue and bool(self.gcode_editor.toPlainText().strip()))
        self.pause_button.setEnabled(busy)
        self.abort_button.setEnabled(busy)
        self.emergency_button.setEnabled(self.connected)
        self.emergency_button.setVisible(self.connected)
        self.stop_segment.setVisible(self.connected)
        has_content = self.artwork_pixmap is not None or bool(self.gcode_editor.toPlainText().strip())
        self.fit_button.setVisible(has_content)
        self.fit_segment.setVisible(has_content)
        self.crop_button.setVisible(self.artwork_pixmap is not None)
        self.crop_button.setEnabled(not busy)
        self.resize_button.setVisible(self.artwork_pixmap is not None)
        self.resize_button.setEnabled(not busy)
        self.gcode_editor.setReadOnly(busy)
        self.image_button.setEnabled(not busy)
        self.gcode_open_button.setEnabled(not busy)
        self.generate_button.setEnabled(self.image_path is not None and not busy)
        in_playground = self.pages.currentWidget() is self.playground
        has_gcode = bool(self.gcode_editor.toPlainText().strip())
        self.save_project_action.setEnabled(in_playground and has_gcode and not busy)
        self.save_gcode_action.setEnabled(in_playground and has_gcode and not busy)
        in_list = self.project_folder is not None and self.project_folder.is_dir()
        self.save_project_as_action.setEnabled(in_playground and in_list and not busy)
        self.test_button.setEnabled(self.connected and not busy and self.test_enable.isChecked())
        self.test_enable.setEnabled(self.connected and not busy)
        self.air_toggle.setEnabled(not busy)
        self.air_output.setEnabled(not busy)
        self.pause_button.setText("Resume" if self.streamer.state == StreamState.PAUSED else "Pause")

    def _log(self, prefix: str, message: str, color: str) -> None:
        if not self._dark_appearance():
            color = QColor(color).darker(190).name()
        self.console.append(f'<span style="color:{color}"><b>{html.escape(prefix)}</b>  {html.escape(message)}</span>')
        scrollbar = self.console.verticalScrollBar()
        scrollbar.setValue(scrollbar.maximum())

    def _load_demo_job(self) -> None:
        sample = """; Demo: 30 mm calibration frame
G21
G90
M4 S0
F1000
G0 X0 Y0
G1 X30 Y0 S120
G1 X30 Y20 S120
G1 X0 Y20 S120
G1 X0 Y0 S120
M5
G0 X0 Y0
"""
        self.gcode_editor.setPlainText(sample)
        self.render_preview()

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802
        if self.streamer.is_active:
            answer = QMessageBox.question(self, "Active job", "Abort the active job and quit?")
            if answer != QMessageBox.StandardButton.Yes:
                event.ignore()
                return
            self.abort_job(confirm=False)
        if self.connected or self.connecting:
            self.disconnect_serial()
        event.accept()


def run(demo_mode: bool = False) -> int:
    application = QApplication.instance() or QApplication(sys.argv)
    application.setApplicationName("EtchMac")
    application.setApplicationVersion(__version__)
    application.setOrganizationName("EtchMac MacOS Controller")
    window = LaserControllerWindow(demo_mode=demo_mode)
    window.show()
    return application.exec()
