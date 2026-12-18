from __future__ import annotations

import html
import re
from PyQt6.QtCore import QIODeviceBase, Qt, QTimer
from PyQt6.QtGui import QColor
from PyQt6.QtSerialPort import QSerialPort, QSerialPortInfo
from PyQt6.QtWidgets import QMessageBox
from ...grbl import GrblStatus, StreamState, parse_status_report


class ConnectionMixin:
    def populate_ports(self) -> None:
        current = self.port_combo.currentData()
        self.port_combo.clear()
        if self.demo_mode:
            self.port_combo.addItem("Demo controller (no hardware)", "__demo__")
        for port in sorted(QSerialPortInfo.availablePorts(), key=lambda item: item.portName()):
            description = port.description() or "Serial device"
            self.port_combo.addItem(f"{port.portName()} — {description}", port.portName())
        if current is not None:
            index = self.port_combo.findData(current)
            if index >= 0:
                self.port_combo.setCurrentIndex(index)
        if self.port_combo.count() == 0:
            self.port_combo.addItem("No serial ports found", None)
        self._update_controls()

    def toggle_connection(self) -> None:
        if self.connected or self.connecting:
            self.disconnect_serial()
            return
        if self.port_combo.currentData() == "__demo__":
            self._connect_demo()
            return
        self.connect_serial()

    def connect_serial(self) -> None:
        port_name = self.port_combo.currentData()
        if not port_name:
            QMessageBox.warning(self, "Connection", "Select a serial port first.")
            return

        self.serial_port.setPortName(port_name)
        self.serial_port.setBaudRate(115_200)
        self.serial_port.setDataBits(QSerialPort.DataBits.Data8)
        self.serial_port.setParity(QSerialPort.Parity.NoParity)
        self.serial_port.setStopBits(QSerialPort.StopBits.OneStop)
        self.serial_port.setFlowControl(QSerialPort.FlowControl.NoFlowControl)

        if not self.serial_port.open(QIODeviceBase.OpenModeFlag.ReadWrite):
            QMessageBox.critical(self, "Connection failed", self.serial_port.errorString())
            return

        self.connecting = True
        self.line_buffer.clear()
        self._set_status("Detecting")
        self._log("INFO", f"Opened {port_name} at 115200 baud", "#8fc7ff")
        self.serial_port.write(b"\r\n\x18")
        QTimer.singleShot(1_200, self.request_status)
        self.detection_timer.start(3_000)
        self._update_controls()

    def _connect_demo(self) -> None:
        self.connected = True
        self.connecting = False
        self._log("INFO", "Demo controller connected", "#8fc7ff")
        self._apply_status(GrblStatus(raw="", state="Idle", work_position=(0.0, 0.0, 0.0)))
        self.status_timer.start()
        self._set_connected(True)

    def disconnect_serial(self) -> None:
        if self.streamer.is_active:
            self.streamer.cancel()
        self.job_timer.stop()
        self.status_timer.stop()
        self.detection_timer.stop()
        if self.serial_port.isOpen():
            self.serial_port.write(b"!\x18")
            self.serial_port.close()
        self.connected = False
        self.connecting = False
        self._air_assist_forced_off()
        self.status_report = GrblStatus(raw="", state="Disconnected")
        self._set_status("Disconnected")
        self._set_connected(False)
        self._log("INFO", "Controller disconnected", "#8fc7ff")

    def _read_serial_data(self) -> None:
        chunk = bytes(self.serial_port.readAll())
        for line in self.line_buffer.feed(chunk):
            self._handle_grbl_line(line)

    def _handle_grbl_line(self, line: str) -> None:
        report = parse_status_report(line)
        color = "#74dfaa" if line.lower() == "ok" else "#d7e0eb"
        if line.lower().startswith(("error", "alarm")):
            color = "#ff8993"
        elif report is not None:
            color = "#72c7ff"
        self._log("RX", line, color)

        if self.connecting and ("grbl" in line.lower() or report is not None):
            self._complete_connection()

        if report is not None:
            self._apply_status(report)
            return

        normalized = line.lower()
        if normalized.startswith(("error", "alarm")):
            self._frame_queue.clear()
        if normalized == "ok" and self._frame_queue:
            self._send_next_frame_line()
            return
        if normalized == "ok" and self.streamer.in_flight is not None:
            self.streamer.acknowledge()
            self._update_job_progress()
            if self.streamer.state == StreamState.COMPLETED:
                self._complete_job()
            elif self.streamer.state == StreamState.RUNNING:
                self._send_next_job_line()
        elif normalized.startswith(("error", "alarm")) and self.streamer.is_active:
            self.streamer.fail(line)
            self.send_realtime(b"!")
            self.job_timer.stop()
            self._update_controls()
            QMessageBox.critical(self, "Job stopped", f"GRBL reported: {line}")

    def _complete_connection(self) -> None:
        if self.connected:
            return
        self.connecting = False
        self.connected = True
        self.detection_timer.stop()
        self.status_timer.start()
        self._set_connected(True)
        self.send_command("$G")
        if self.air_toggle.isChecked():
            self.send_command(self._air_command())

    def _detection_failed(self) -> None:
        if not self.connecting:
            return
        error = "A serial device opened, but it did not identify itself as GRBL."
        self.disconnect_serial()
        QMessageBox.critical(self, "GRBL not detected", error)

    def _serial_error(self, error: QSerialPort.SerialPortError) -> None:
        if error == QSerialPort.SerialPortError.ResourceError and self.serial_port.isOpen():
            message = self.serial_port.errorString()
            self.disconnect_serial()
            QMessageBox.critical(self, "Serial connection lost", message)

    def request_status(self) -> None:
        if self.demo_mode and self.connected:
            state = self.status_report.state if self.status_report.state != "Disconnected" else "Idle"
            self._emit_demo_status(state)
        elif self.serial_port.isOpen():
            self.serial_port.write(b"?")

    def send_realtime(self, command: bytes) -> None:
        if not (self.connected or self.connecting):
            return
        self._log("TX", repr(command), "#f7d477")
        if self.demo_mode:
            if command == b"!":
                self._emit_demo_status("Hold")
            elif command == b"~":
                self._emit_demo_status("Run" if self.streamer.is_active else "Idle")
            elif command == b"\x18":
                self._emit_demo_status("Idle")
            return
        self.serial_port.write(command)

    def send_command(self, command: str, from_stream: bool = False) -> bool:
        if not self.connected:
            QMessageBox.warning(self, "Not connected", "Connect to a GRBL controller first.")
            return False
        if self.streamer.is_active and not from_stream:
            QMessageBox.warning(self, "Job active", "Pause or abort the current job before sending manual commands.")
            return False
        self._log("TX", command, "#f7d477")
        if self.demo_mode:
            self._simulate_command(command)
            return True
        written = self.serial_port.write(f"{command}\n".encode())
        if written < 0:
            QMessageBox.critical(self, "Send failed", self.serial_port.errorString())
            return False
        return True

    def _simulate_command(self, command: str) -> None:
        if command.startswith("$J="):
            coordinates = {axis: float(value) for axis, value in re.findall(r"([XYZ])([-+]?\d*\.?\d+)", command)}
            x, y, z = self.current_position
            self.current_position = (
                x + coordinates.get("X", 0.0),
                y + coordinates.get("Y", 0.0),
                z + coordinates.get("Z", 0.0),
            )
            self._emit_demo_status("Jog")
            QTimer.singleShot(80, lambda: self._emit_demo_status("Idle"))
        elif command == "$H":
            self.current_position = (0.0, 0.0, 0.0)
        elif command == "$G":
            QTimer.singleShot(10, lambda: self._handle_grbl_line("[GC:G0 G54 G17 G21 G90 G94 M5 M9 T0 F0 S0]"))
        QTimer.singleShot(12, lambda: self._handle_grbl_line("ok"))

    def _emit_demo_status(self, state: str) -> None:
        x, y, z = self.current_position
        self._handle_grbl_line(f"<{state}|WPos:{x:.3f},{y:.3f},{z:.3f}|FS:0,0>")

    def _apply_status(self, report: GrblStatus) -> None:
        self.status_report = report
        if report.work_position is not None:
            self.current_position = report.work_position
            x, y, z = report.work_position
            self.position_label.setText(f"X {x:.3f}\nY {y:.3f}\nZ {z:.3f}")
            self._update_position_marker()
        self._set_status(report.state)
        self._update_controls()

    def _set_status(self, state: str) -> None:
        dots = {
            "Idle": "#30d158",
            "Run": "#0a84ff",
            "Jog": "#0a84ff",
            "Hold": "#ff9f0a",
            "Alarm": "#ff453a",
            "Detecting": "#ff9f0a",
        }
        dot = dots.get(state, "#8e8e93")
        self.status_chip.setText(f'<span style="color:{dot}; font-size:16px">●</span>&nbsp;{html.escape(state)}')

    def _set_connected(self, connected: bool) -> None:
        self.connect_button.setIcon(self._symbol_icon("unlink" if connected else "link", QColor(Qt.GlobalColor.white)))
        self.connect_button.setToolTip("Disconnect from the controller" if connected else "Connect to the selected port at 115200 baud")
        self._update_controls()
