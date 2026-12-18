from __future__ import annotations

from PyQt6.QtCore import QSize, Qt
from PyQt6.QtWidgets import (
    QCheckBox,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QSlider,
    QVBoxLayout,
)
from ...widgets import Card, FloatStepperBox, IntStepperBox, JoystickPad, PopupField


class CardsMixin:
    def _build_motion_card(self) -> Card:
        group = Card("Motion")
        layout = group.body
        self.position_label = QLabel("X 0.000\nY 0.000\nZ 0.000")
        self.position_label.setToolTip("Work position")
        step_row = QHBoxLayout()
        step_row.addWidget(QLabel("Step"))
        self.jog_step = FloatStepperBox()
        self.jog_step.setRange(0.01, 1_000)
        self.jog_step.setDecimals(2)
        self.jog_step.setValue(1.0)
        self.jog_step.setSuffix(" mm")
        step_row.addWidget(self.jog_step, 1)
        layout.addLayout(step_row)

        pad_row = QGridLayout()
        pad_row.setHorizontalSpacing(24)
        self.joystick = JoystickPad(150)
        self.joystick.jog.connect(self._on_joystick_jog)
        self.joystick.homeRequested.connect(self.return_to_zero)
        z_column = QVBoxLayout()
        z_column.setSpacing(8)
        self.z_plus_button = QPushButton("Z+")
        self.z_minus_button = QPushButton("Z−")
        self.z_plus_button.clicked.connect(lambda: self.jog(z=self.jog_step.value()))
        self.z_minus_button.clicked.connect(lambda: self.jog(z=-self.jog_step.value()))
        z_column.addWidget(self.z_plus_button)
        z_column.addWidget(self.z_minus_button)
        z_column.addStretch()
        pad_row.setColumnStretch(0, 1)
        pad_row.setColumnStretch(2, 1)
        pad_row.addWidget(self.position_label, 0, 0, Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        pad_row.addWidget(self.joystick, 0, 1, Qt.AlignmentFlag.AlignCenter)
        pad_row.addLayout(z_column, 0, 2, Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignRight)
        layout.addLayout(pad_row)

        action_row = QHBoxLayout()
        self.unlock_button = QPushButton()
        self.unlock_button.setIcon(self._lock_icon(True, self._icon_colour()))
        self.unlock_button.setIconSize(QSize(16, 16))
        self.unlock_button.setToolTip("Unlock GRBL ($X) after an alarm")
        self.unlock_button.setAccessibleName("Unlock")
        self.zero_button = QPushButton("Set Home")
        self.unlock_button.clicked.connect(lambda: self.send_command("$X"))
        self.zero_button.clicked.connect(self.set_work_zero)
        action_row.addWidget(self.unlock_button)
        action_row.addWidget(self.zero_button)
        layout.addLayout(action_row)

        self.motion_controls = [
            self.joystick,
            self.z_plus_button,
            self.z_minus_button,
            self.unlock_button,
            self.zero_button,
            self.jog_step,
        ]
        return group

    def _build_laser_card(self) -> Card:
        group = Card("Laser and feed")
        layout = group.body

        power_row = QHBoxLayout()
        power_row.addWidget(QLabel("Power"))
        self.power_slider = QSlider(Qt.Orientation.Horizontal)
        self.power_slider.setRange(1, 1_000)
        self.power_slider.setValue(500)
        self.power_value = QLabel("S500")
        self.power_slider.valueChanged.connect(lambda value: self.power_value.setText(f"S{value}"))
        power_row.addWidget(self.power_slider, 1)
        power_row.addWidget(self.power_value)
        layout.addLayout(power_row)

        feed_row = QHBoxLayout()
        feed_row.addWidget(QLabel("Feed"))
        self.feed_rate = IntStepperBox()
        self.feed_rate.setRange(1, 100_000)
        self.feed_rate.setValue(1_000)
        self.feed_rate.setSuffix(" mm/min")
        feed_row.addWidget(self.feed_rate, 1)
        feed_row.addWidget(QLabel("Passes"))
        self.passes_input = IntStepperBox()
        self.passes_input.setRange(1, 50)
        self.passes_input.setValue(1)
        feed_row.addWidget(self.passes_input)
        layout.addLayout(feed_row)

        air_row = QHBoxLayout()
        self.air_toggle = QCheckBox("Air assist")
        self.air_toggle.setToolTip(
            "Air assist. Connected: switches the output on/off now (M8/M7 on, M9 off).\n"
            "Also adds the on/off commands to G-code you generate.\n"
            "Resets and disconnects turn the output off."
        )
        self.air_output = PopupField()
        self.air_output.addItem("M8 · flood", "M8")
        self.air_output.addItem("M7 · mist", "M7")
        self.air_output.setToolTip(
            "Which GRBL coolant output your air pump/valve is wired to. M8 is the common one.\n"
            "M7 needs a firmware built with ENABLE_M7. M9 switches off both outputs."
        )
        self.air_toggle.toggled.connect(self._on_air_assist_toggled)
        self.air_output.currentIndexChanged.connect(self._on_air_output_changed)
        air_row.addWidget(self.air_toggle)
        air_row.addStretch()
        air_row.addWidget(self.air_output)
        layout.addLayout(air_row)

        self.test_enable = QCheckBox("Enable test fire")
        self.test_enable.setToolTip("Enable the low-power (1%) hold-to-fire laser test")
        self.test_enable.toggled.connect(self._update_controls)
        self.test_button = QPushButton("Hold: 1% test")
        self.test_button.setObjectName("warningButton")
        self.test_button.pressed.connect(self.start_laser_test)
        self.test_button.released.connect(self.stop_laser_test)
        test_row = QHBoxLayout()
        test_row.addWidget(self.test_enable)
        test_row.addWidget(self.test_button, 1)
        layout.addLayout(test_row)
        return group

    def _build_artwork_card(self) -> Card:
        group = Card("Artwork and G-code")
        layout = group.body
        file_row = QHBoxLayout()
        self.image_button = QPushButton("Open image…")
        self.gcode_open_button = QPushButton("Open G-code…")
        self.image_button.clicked.connect(self.select_image)
        self.gcode_open_button.clicked.connect(self.open_gcode)
        file_row.addWidget(self.image_button)
        file_row.addWidget(self.gcode_open_button)
        layout.addLayout(file_row)

        self.selected_file_label = QLabel("No artwork selected")
        layout.addWidget(self.selected_file_label)

        mode_row = QHBoxLayout()
        mode_row.addWidget(QLabel("Mode"))
        self.operation_mode = PopupField()
        self.operation_mode.addItem("Etch", "etch")
        self.operation_mode.addItem("Cut", "cut")
        self.operation_mode.setToolTip("Etch engraves the artwork. Cut mode is not designed yet.")
        mode_row.addWidget(self.operation_mode, 1)
        layout.addLayout(mode_row)

        settings = QGridLayout()
        self.width_input = FloatStepperBox()
        self.height_input = FloatStepperBox()
        for field in (self.width_input, self.height_input):
            field.setRange(0.1, 1_000)
            field.setDecimals(1)
            field.setValue(50)
            field.setSuffix(" mm")
        self.resolution_input = IntStepperBox()
        self.resolution_input.setRange(1, 20)
        self.resolution_input.setValue(3)
        self.resolution_input.setSuffix(" px/mm")
        self.threshold_input = IntStepperBox()
        self.threshold_input.setRange(0, 255)
        self.threshold_input.setValue(220)
        self.aspect_lock = QPushButton()
        self.aspect_lock.setIcon(self._lock_icon(True, self._icon_colour(accent=True)))
        self.aspect_lock.setIconSize(QSize(16, 16))
        self.aspect_lock.setCheckable(True)
        self.aspect_lock.setChecked(True)
        self.aspect_lock.setToolTip("Aspect ratio locked: changing width or height keeps the image proportions.\nClick to unlock.")
        self.aspect_lock.toggled.connect(self._on_aspect_lock_toggled)
        settings.addWidget(self.aspect_lock, 0, 0, 2, 1, Qt.AlignmentFlag.AlignVCenter)
        settings.addWidget(QLabel("W"), 0, 1)
        settings.addWidget(self.width_input, 0, 2)
        settings.addWidget(QLabel("H"), 1, 1)
        settings.addWidget(self.height_input, 1, 2)
        settings.addWidget(QLabel("Res"), 0, 3)
        settings.addWidget(self.resolution_input, 0, 4)
        settings.addWidget(QLabel("Thresh"), 1, 3)
        settings.addWidget(self.threshold_input, 1, 4)
        layout.addLayout(settings)
        self.width_input.valueChanged.connect(self._on_width_changed)
        self.height_input.valueChanged.connect(self._on_height_changed)

        self.generate_button = QPushButton("Generate")
        self.generate_button.setObjectName("primaryButton")
        self.generate_button.clicked.connect(self.generate_gcode)
        layout.addWidget(self.generate_button)
        return group

    def _build_job_card(self) -> Card:
        group = Card("Job")
        layout = group.body
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.job_detail_label = QLabel("No active job")
        layout.addWidget(self.progress_bar)
        layout.addWidget(self.job_detail_label)

        row = QHBoxLayout()
        self.start_button = QPushButton("Start job")
        self.start_button.setObjectName("primaryButton")
        self.pause_button = QPushButton("Pause")
        self.abort_button = QPushButton("Abort")
        self.abort_button.setObjectName("dangerButton")
        self.start_button.clicked.connect(self.start_job)
        self.frame_button = QPushButton("Frame")
        self.frame_button.setToolTip("Trace the job outline with the laser off to check placement")
        self.frame_button.clicked.connect(self.frame_job)
        self.pause_button.clicked.connect(self.toggle_pause)
        self.abort_button.clicked.connect(self.abort_job)
        row.addWidget(self.frame_button)
        row.addWidget(self.start_button, 1)
        row.addWidget(self.pause_button)
        row.addWidget(self.abort_button)
        layout.addLayout(row)
        return group
