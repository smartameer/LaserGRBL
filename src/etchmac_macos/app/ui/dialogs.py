from __future__ import annotations

from PyQt6.QtWidgets import QDialog, QMessageBox
from ... import __version__

from .settings_dialog import SettingsDialog


class DialogsMixin:
    def show_settings(self) -> None:
        dialog = SettingsDialog(self, self._auto_sleep, self._theme)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self._auto_sleep = dialog.auto_sleep.isChecked()
        self._theme = dialog.theme_combo.currentData()
        self._settings.setValue("autoSleep", self._auto_sleep)
        self._settings.setValue("theme", self._theme)
        self._apply_theme()

    def show_safety(self) -> None:
        QMessageBox.warning(
            self,
            "Laser safety",
            "Never operate a laser unattended. Use wavelength-rated eye protection, effective ventilation, "
            "a fire-resistant enclosure, and a physical emergency stop. Test with minimum power first. "
            "Software controls are not a substitute for hardware safety systems.",
        )

    def show_about(self) -> None:
        QMessageBox.about(
            self,
            "About EtchMac",
            f"EtchMac {__version__}\n\n"
            "An open-source desktop controller for GRBL-compatible laser engravers and CNC machines.",
        )
