from __future__ import annotations

from PyQt6.QtWidgets import QMessageBox


class MachineMixin:
    def sleep_machine(self) -> None:
        if not self.connected or self.streamer.is_active:
            return
        answer = QMessageBox.question(
            self,
            "Sleep controller",
            "Send $SLP? The steppers will be disabled and GRBL must be reset before it moves again.",
        )
        if answer == QMessageBox.StandardButton.Yes:
            self.send_command("$SLP")

    def set_home_position(self) -> None:
        if not self.connected or self.streamer.is_active:
            return
        answer = QMessageBox.question(
            self,
            "Set home position",
            "Store the current machine position as the home position (G28.1)? It is saved on the controller.",
        )
        if answer == QMessageBox.StandardButton.Yes:
            self.send_command("G28.1")

    def go_home(self) -> None:
        self._move_with_confirmation("G28", "Move to the stored home position (G28)?")

    def go_to_work_zero(self) -> None:
        self._move_with_confirmation("G90 G0 X0 Y0", "Move to work zero X0 Y0 at rapid speed?")

    def return_to_zero(self) -> None:
        if not self.connected or self.streamer.is_active:
            return
        self.send_command("M5")
        self.send_command("G90 G0 X0 Y0")

    def _move_with_confirmation(self, command: str, question: str) -> None:
        if not self.connected or self.streamer.is_active:
            return
        answer = QMessageBox.question(self, "Move machine", question)
        if answer == QMessageBox.StandardButton.Yes:
            self.send_command("M5")
            self.send_command(command)

    def _air_command(self) -> str:
        return str(self.air_output.currentData())

    def _on_air_assist_toggled(self, enabled: bool) -> None:
        # Offline this only records the choice for generated G-code; online it drives the output.
        if self.connected:
            self.send_command(self._air_command() if enabled else "M9")

    def _on_air_output_changed(self, _index: int) -> None:
        if self.connected and self.air_toggle.isChecked():
            # M9 clears both outputs, so the previous one is switched off before the new one is turned on.
            if self.send_command("M9"):
                self.send_command(self._air_command())

    def _air_assist_forced_off(self) -> None:
        """GRBL drops the coolant outputs on reset/disconnect; keep the switch truthful."""
        if self.air_toggle.isChecked():
            self.air_toggle.blockSignals(True)
            self.air_toggle.setChecked(False)
            self.air_toggle.blockSignals(False)

    def soft_reset(self) -> None:
        self.send_realtime(b"\x18")
        self._air_assist_forced_off()

    def _on_joystick_jog(self, direction: str) -> None:
        step = self.jog_step.value()
        axis, sign = direction[0], 1 if direction[1] == "+" else -1
        self.jog(**{axis: sign * step})

    def jog(self, x: float = 0.0, y: float = 0.0, z: float = 0.0) -> None:
        axes = " ".join(f"{axis}{value:.3f}" for axis, value in (("X", x), ("Y", y), ("Z", z)) if value != 0)
        self.send_command(f"$J=G91 G21 {axes} F{self.feed_rate.value()}")

    def set_work_zero(self) -> None:
        answer = QMessageBox.question(
            self,
            "Set Home",
            "Set the current position as Home (X0 Y0 Z0)? The Home button returns the head here.",
        )
        if answer == QMessageBox.StandardButton.Yes:
            self.send_command("G10 L20 P1 X0 Y0 Z0")

    def start_laser_test(self) -> None:
        if self.test_enable.isChecked():
            self.send_command("M4 S10")

    def stop_laser_test(self) -> None:
        if self.connected and not self.streamer.is_active:
            self.send_command("M5")
