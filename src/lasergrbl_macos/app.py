from __future__ import annotations

import html
import math
import re
import sys
from pathlib import Path

from PIL import Image
from PyQt6.QtCore import QEvent, QIODeviceBase, QRect, QRectF, QSettings, QSize, Qt, QTimer
from PyQt6.QtGui import (
    QAction,
    QBrush,
    QCloseEvent,
    QColor,
    QFont,
    QFontDatabase,
    QGuiApplication,
    QIcon,
    QKeySequence,
    QPainter,
    QPainterPath,
    QPalette,
    QPen,
    QPixmap,
    QTransform,
)
from PyQt6.QtSerialPort import QSerialPort, QSerialPortInfo
from PyQt6.QtWidgets import (
    QAbstractButton,
    QAbstractSpinBox,
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGraphicsEllipseItem,
    QGraphicsScene,
    QGraphicsView,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSlider,
    QSpinBox,
    QSplitter,
    QTabWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from . import __version__
from .gcode import RasterSettings, image_to_gcode, outline_to_gcode, parse_motion_segments
from .grbl import GCodeStreamer, GrblLineBuffer, GrblStatus, StreamState, parse_status_report
from .widgets import (
    BottomPanel,
    Card,
    FloatStepperBox,
    IntStepperBox,
    JoystickPad,
    PopupField,
    PreviewView,
    RulerWidget,
)


class SettingsDialog(QDialog):
    def __init__(self, parent: QWidget, auto_sleep: bool, theme: str) -> None:
        super().__init__(parent)
        self.setWindowTitle("Settings")
        layout = QVBoxLayout(self)
        form = QFormLayout()
        self.theme_combo = QComboBox()
        for label, value in (("System", "system"), ("Light", "light"), ("Dark", "dark")):
            self.theme_combo.addItem(label, value)
        self.theme_combo.setCurrentIndex(max(0, self.theme_combo.findData(theme)))
        form.addRow("Theme", self.theme_combo)
        self.auto_sleep = QCheckBox("Send $SLP when a job completes")
        self.auto_sleep.setChecked(auto_sleep)
        form.addRow("Auto Sleep", self.auto_sleep)
        layout.addLayout(form)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)


class LaserControllerWindow(QMainWindow):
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
        self._crop_selecting = False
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

    def _build_interface(self) -> None:
        self.setWindowTitle("EtchMac")
        available = QGuiApplication.primaryScreen().availableGeometry()
        self.setMinimumSize(min(1_000, available.width()), min(680, available.height()))
        self.resize(round(available.width() * 0.9), round(available.height() * 0.9))
        self.move(
            available.x() + (available.width() - self.width()) // 2,
            available.y() + (available.height() - self.height()) // 2,
        )

        root = QWidget(self)
        root_layout = QVBoxLayout(root)
        root_layout.setContentsMargins(16, 12, 16, 12)
        root_layout.setSpacing(12)
        root_layout.addLayout(self._build_top_bar())

        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.setChildrenCollapsible(False)
        splitter.setHandleWidth(10)
        control_panel = self._build_control_panel()
        splitter.addWidget(control_panel)
        splitter.addWidget(self._build_workspace())
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([380, max(600, self.width() - 380)])
        root_layout.addWidget(splitter, 1)

        self.setCentralWidget(root)
        self._settings = QSettings("LaserGRBL", "LaserGRBL macOS")
        self._auto_sleep = self._settings.value("autoSleep", False, type=bool)
        self._theme = self._settings.value("theme", "system", type=str)
        self._apply_theme()
        self._build_menu()

    def _build_top_bar(self) -> QHBoxLayout:
        bar = QHBoxLayout()
        bar.setSpacing(10)

        self.port_combo = PopupField()
        self.port_combo.setMinimumWidth(260)
        self.port_combo.setMaximumWidth(420)
        self.port_combo.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self.port_combo.activated.connect(lambda _index: self.port_combo.clearFocus())
        text_colour = self._icon_colour()
        self.refresh_button = QPushButton()
        self.refresh_button.setIcon(self._symbol_icon("refresh", text_colour))
        self.refresh_button.setToolTip("Rescan serial ports")
        self.refresh_button.clicked.connect(self.populate_ports)
        self.connect_button = QPushButton()
        self.connect_button.setObjectName("primaryButton")
        self.connect_button.setIcon(self._symbol_icon("link", QColor(Qt.GlobalColor.white)))
        self.connect_button.setToolTip("Connect to the selected port at 115200 baud")
        self.connect_button.clicked.connect(self.toggle_connection)
        bar.addWidget(self.port_combo)
        bar.addWidget(self._segment(self.refresh_button, self.connect_button))

        self.emergency_button = QPushButton()
        self.emergency_button.setIcon(self._symbol_icon("stop", self._system_tint("red", self.palette())))
        self.emergency_button.setToolTip("Emergency stop")
        self.emergency_button.clicked.connect(lambda: self.abort_job(confirm=False))
        self.stop_segment = self._segment(self.emergency_button)
        bar.addWidget(self.stop_segment)

        self.fit_button = QPushButton()
        self.fit_button.setIcon(self._symbol_icon("fit", text_colour))
        self.fit_button.setToolTip("Fit the whole path in the preview")
        self.fit_button.clicked.connect(self.fit_preview)
        self.fit_button.setVisible(False)
        self.crop_button = QPushButton()
        self.crop_button.setIcon(self._symbol_icon("crop", text_colour))
        self.crop_button.setToolTip("Select the part of the artwork to generate from")
        self.crop_button.clicked.connect(self.toggle_crop)
        self.crop_button.setVisible(False)
        self.fit_segment = self._segment(self.fit_button, self.crop_button)
        self.fit_segment.setVisible(False)
        bar.addWidget(self.fit_segment)

        bar.addStretch(1)

        self.status_chip = QLabel("DISCONNECTED")
        self.status_chip.setAlignment(Qt.AlignmentFlag.AlignCenter)
        bar.addWidget(self.status_chip)
        return bar

    def _build_control_panel(self) -> QScrollArea:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        scroll.setMinimumWidth(350)
        scroll.setMaximumWidth(480)

        panel = QWidget()
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(0, 0, 10, 0)
        layout.setSpacing(18)

        layout.addWidget(self._build_motion_card())
        layout.addWidget(self._build_artwork_card())
        layout.addWidget(self._build_laser_card())
        layout.addWidget(self._build_job_card())
        layout.addStretch()
        scroll.setWidget(panel)
        return scroll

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

        action_row = QHBoxLayout()
        self.generate_button = QPushButton("Generate")
        self.generate_button.setObjectName("primaryButton")
        self.generate_button.clicked.connect(self.generate_gcode)
        self.save_button = QPushButton("Save")
        self.save_button.clicked.connect(self.save_gcode)
        action_row.addWidget(self.generate_button, 1)
        action_row.addWidget(self.save_button)
        layout.addLayout(action_row)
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

    def _build_workspace(self) -> QSplitter:
        splitter = QSplitter(Qt.Orientation.Vertical)
        splitter.setChildrenCollapsible(False)
        splitter.setHandleWidth(10)
        splitter.addWidget(self._build_preview_panel())
        splitter.addWidget(self._build_bottom_panel())
        splitter.setStretchFactor(0, 1)
        splitter.setStretchFactor(1, 0)
        splitter.setSizes([max(420, round(self.height() * 0.55)), max(220, round(self.height() * 0.3))])
        self.workspace_splitter = splitter
        return splitter

    def _build_preview_panel(self) -> QWidget:
        container = QWidget()
        container.setObjectName("previewPanel")
        outer = QVBoxLayout(container)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        self.preview_scene = QGraphicsScene(self)
        self.preview_view = PreviewView(self.preview_scene)
        self.preview_view.setRenderHint(QPainter.RenderHint.Antialiasing)
        self.preview_view.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        self.preview_view.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.preview_view.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.preview_view.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.preview_view.setFrameShape(QGraphicsView.Shape.NoFrame)
        self.preview_view.selectionChanged.connect(self._on_selection_changed)
        self.preview_view.viewChanged.connect(self._update_position_guides)

        self.horizontal_ruler = RulerWidget(self.preview_view, Qt.Orientation.Horizontal)
        self.vertical_ruler = RulerWidget(self.preview_view, Qt.Orientation.Vertical)
        corner = QLabel("mm")
        corner.setAlignment(Qt.AlignmentFlag.AlignCenter)
        corner.setFixedSize(self.vertical_ruler.width(), self.horizontal_ruler.height())

        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(0)
        grid.addWidget(corner, 0, 0)
        grid.addWidget(self.horizontal_ruler, 0, 1)
        grid.addWidget(self.vertical_ruler, 1, 0)
        grid.addWidget(self.preview_view, 1, 1)
        outer.addLayout(grid, 1)
        return container

    def _build_bottom_panel(self) -> BottomPanel:
        panel = BottomPanel()

        self.gcode_editor = QTextEdit()
        self.gcode_editor.setAcceptRichText(False)
        self.gcode_editor.setLineWrapMode(QTextEdit.LineWrapMode.NoWrap)
        self.gcode_editor.setPlaceholderText("Open, generate, or paste G-code here.")
        self.gcode_editor.setFont(self._mono_font())
        self.gcode_editor.textChanged.connect(lambda: self.preview_timer.start())
        self.gcode_editor.textChanged.connect(self._update_controls)
        panel.add_page(self.gcode_editor, "G-code")

        self.console = QTextEdit()
        self.console.setReadOnly(True)
        self.console.setLineWrapMode(QTextEdit.LineWrapMode.NoWrap)
        self.console.setFont(self._mono_font())
        panel.add_page(self.console, "Console")

        self.panel_toggle = panel.toggle
        self.panel_toggle.clicked.connect(lambda: self._set_bottom_collapsed(not self.bottom_collapsed))
        panel.tab_bar.tabBarClicked.connect(lambda _index: self._set_bottom_collapsed(False))
        self.workspace_tabs = panel
        return panel

    def _set_bottom_collapsed(self, collapsed: bool) -> None:
        if collapsed == self.bottom_collapsed:
            return
        panel = self.workspace_tabs
        splitter = self.workspace_splitter
        if collapsed:
            self._bottom_height = max(panel.height(), 160)
            panel.set_collapsed(True)
            bar_height = panel.header_height()
            panel.setMaximumHeight(bar_height)
            total = sum(splitter.sizes())
            splitter.setSizes([total - bar_height, bar_height])
        else:
            panel.set_collapsed(False)
            panel.setMaximumHeight(16_777_215)
            total = sum(splitter.sizes())
            splitter.setSizes([max(total - self._bottom_height, 160), self._bottom_height])
        splitter.handle(1).setEnabled(not collapsed)
        self.bottom_collapsed = collapsed

    def _show_bottom_tab(self, widget: QWidget) -> None:
        self._set_bottom_collapsed(False)
        self.workspace_tabs.set_current_widget(widget)

    def _build_menu(self) -> None:
        file_menu = self.menuBar().addMenu("File")
        open_image_action = QAction("Open Image…", self)
        open_image_action.setShortcut(QKeySequence("Ctrl+Shift+O"))
        open_image_action.triggered.connect(self.select_image)
        file_menu.addAction(open_image_action)
        open_gcode_action = QAction("Open G-code…", self)
        open_gcode_action.setShortcut(QKeySequence.StandardKey.Open)
        open_gcode_action.triggered.connect(self.open_gcode)
        file_menu.addAction(open_gcode_action)
        save_action = QAction("Save G-code…", self)
        save_action.setShortcut(QKeySequence.StandardKey.Save)
        save_action.triggered.connect(self.save_gcode)
        file_menu.addAction(save_action)
        file_menu.addSeparator()
        settings_action = QAction("Settings…", self)
        settings_action.setMenuRole(QAction.MenuRole.PreferencesRole)
        settings_action.setShortcut(QKeySequence.StandardKey.Preferences)
        settings_action.triggered.connect(self.show_settings)
        file_menu.addAction(settings_action)
        quit_action = QAction("Quit", self)
        quit_action.setShortcut(QKeySequence.StandardKey.Quit)
        quit_action.triggered.connect(self.close)
        file_menu.addAction(quit_action)

        machine_menu = self.menuBar().addMenu("Machine")
        machine_menu.addAction("Refresh Ports", self.populate_ports)
        machine_menu.addAction("Request Settings ($$)", lambda: self.send_command("$$"))
        machine_menu.addAction("Request Parser State ($G)", lambda: self.send_command("$G"))
        machine_menu.addAction("Soft Reset", self.soft_reset)
        machine_menu.addAction("Sleep Controller ($SLP)", self.sleep_machine)
        machine_menu.addSeparator()
        machine_menu.addAction("Set Home Position (G28.1)", self.set_home_position)
        machine_menu.addAction("Go to Home (G28)", self.go_home)
        machine_menu.addAction("Go to Work Zero (X0 Y0)", self.go_to_work_zero)

        help_menu = self.menuBar().addMenu("Help")
        help_menu.addAction("Laser Safety", self.show_safety)
        help_menu.addAction("About", self.show_about)

    def _style_widgets(self) -> None:
        """Light touches on top of the native macOS look; everything else follows the system palette."""
        for label in (self.selected_file_label, self.job_detail_label):
            label.setForegroundRole(QPalette.ColorRole.PlaceholderText)
        self.position_label.setFont(self._mono_font())
        coordinate_palette = self.position_label.palette()
        coordinate_palette.setColor(
            QPalette.ColorRole.WindowText, self._system_tint("green", self.palette())
        )
        self.position_label.setPalette(coordinate_palette)

        for button, tint in (
            (self.emergency_button, "red"),
            (self.abort_button, "red"),
            (self.test_button, "orange"),
        ):
            tinted = button.palette()
            tinted.setColor(QPalette.ColorRole.ButtonText, self._system_tint(tint, self.palette()))
            tinted.setColor(
                QPalette.ColorGroup.Disabled,
                QPalette.ColorRole.ButtonText,
                self.palette().color(QPalette.ColorGroup.Disabled, QPalette.ColorRole.ButtonText),
            )
            button.setPalette(tinted)

        # Keep at most two prominent (accent-coloured) buttons in the window.
        for button in (self.connect_button, self.generate_button):
            button.setDefault(True)

        for spin in self.findChildren(QAbstractSpinBox):
            spin.setMinimumHeight(30)
        self._apply_field_style()

        # Nothing takes keyboard focus at launch; a control gets focus only when clicked.
        for control in self.findChildren((QAbstractButton, QComboBox, QAbstractSpinBox, QLineEdit)):
            control.setFocusPolicy(Qt.FocusPolicy.ClickFocus)

        self.status_chip.setMinimumWidth(110)
        self._set_status("Disconnected")

    def _apply_field_style(self) -> None:
        """Rounded text and number fields, styled per widget so buttons keep the native shape."""
        dark = self._dark_appearance()
        background, border = ("#1c1c1e", "#5a5a5e") if dark else ("#ffffff", "#c7c7cc")
        field = (
            f"background: {background}; border: 1px solid {border}; border-radius: 7px; padding: 4px 8px 4px 10px;"
        )
        for edit in self.findChildren(QLineEdit):
            if not isinstance(edit.parent(), QAbstractSpinBox):
                edit.setStyleSheet(f"QLineEdit {{ {field} }}")
        for spin in self.findChildren(QAbstractSpinBox):
            spin.setStyleSheet(
                f"QAbstractSpinBox {{ {field} padding-right: 24px; }}"
                " QLineEdit { border: none; background: transparent; padding: 0px; }"
            )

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
        is_dark = palette.color(QPalette.ColorRole.Window).lightness() < 128
        return QColor(dark if is_dark else light)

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
        return self.palette().color(QPalette.ColorRole.Window).lightness() < 128

    def _icon_colour(self, accent: bool = False) -> QColor:
        if accent:
            return QColor(Qt.GlobalColor.white)
        return QColor("#f5f5f7") if self._dark_appearance() else QColor("#1d1d1f")

    def show_settings(self) -> None:
        dialog = SettingsDialog(self, self._auto_sleep, self._theme)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self._auto_sleep = dialog.auto_sleep.isChecked()
        self._theme = dialog.theme_combo.currentData()
        self._settings.setValue("autoSleep", self._auto_sleep)
        self._settings.setValue("theme", self._theme)
        self._apply_theme()

    def _apply_theme(self) -> None:
        schemes = {"light": Qt.ColorScheme.Light, "dark": Qt.ColorScheme.Dark}
        QGuiApplication.styleHints().setColorScheme(schemes.get(self._theme, Qt.ColorScheme.Unknown))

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
        self.gcode_editor.setReadOnly(busy)
        self.image_button.setEnabled(not busy)
        self.gcode_open_button.setEnabled(not busy)
        self.generate_button.setEnabled(self.image_path is not None and not busy)
        self.save_button.setEnabled(bool(self.gcode_editor.toPlainText().strip()) and not busy)
        self.test_button.setEnabled(self.connected and not busy and self.test_enable.isChecked())
        self.test_enable.setEnabled(self.connected and not busy)
        self.air_toggle.setEnabled(not busy)
        self.air_output.setEnabled(not busy)
        self.pause_button.setText("Resume" if self.streamer.state == StreamState.PAUSED else "Pause")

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

    def select_image(self) -> None:
        filename, _ = QFileDialog.getOpenFileName(
            self,
            "Open artwork",
            "",
            "Images (*.png *.jpg *.jpeg *.bmp *.tif *.tiff)",
        )
        if not filename:
            return
        self.image_path = Path(filename)
        self.crop_fraction = None
        self._exit_crop_mode()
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

    def toggle_crop(self) -> None:
        if not self._crop_selecting:
            self._crop_selecting = True
            self.preview_view.set_selecting(True)
            self._update_crop_button()
            self.fit_preview()
            return
        if self._selection_rect is None:
            self._exit_crop_mode()
            return
        self._apply_crop_selection()

    def _exit_crop_mode(self) -> None:
        self._crop_selecting = False
        self._selection_rect = None
        self.preview_view.set_selecting(False)
        self._update_crop_button()

    def _update_crop_button(self) -> None:
        self.crop_button.setDefault(self._crop_selecting and self._selection_rect is not None)

    def _apply_crop_selection(self) -> None:
        rect = self._selection_rect
        self._exit_crop_mode()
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
        self._update_crop_button()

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
            if self._crop_selecting and self._selection_rect is not None:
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

    def frame_job(self) -> None:
        bounds = self._job_bounds()
        if bounds is None:
            QMessageBox.warning(self, "Frame", "The G-code has no motion to frame.")
            return
        left, bottom, right, top = bounds
        corners = [(left, bottom), (right, bottom), (right, top), (left, top), (left, bottom)]
        self._frame_queue = ["M5", "G90"] + [f"G0 X{x:.3f} Y{y:.3f}" for x, y in corners]
        self._log("FRAME", "Tracing job outline with laser off", "#72c7ff")
        self._send_next_frame_line()
        self._update_controls()

    def _send_next_frame_line(self) -> None:
        if not self._frame_queue:
            self._update_controls()
            return
        if not self.send_command(self._frame_queue.pop(0)):
            self._frame_queue.clear()
            self._update_controls()

    def _job_bounds(self) -> tuple[float, float, float, float] | None:
        segments = parse_motion_segments(self.gcode_editor.toPlainText())
        if not segments:
            return None
        xs = [coordinate for segment in segments for coordinate in (segment.start[0], segment.end[0])]
        ys = [coordinate for segment in segments for coordinate in (segment.start[1], segment.end[1])]
        return min(xs), min(ys), max(xs), max(ys)

    def start_job(self) -> None:
        try:
            total = self.streamer.load(self.gcode_editor.toPlainText())
        except RuntimeError as error:
            QMessageBox.warning(self, "Job", str(error))
            return
        if total == 0:
            QMessageBox.warning(self, "Job", "No executable G-code was found.")
            return
        answer = QMessageBox.question(
            self,
            "Start laser job",
            f"Stream {total:,} commands to the connected controller?\n\n"
            "Confirm ventilation, eye protection, focus, and a clear machine area before continuing.",
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        self.streamer.start()
        self.progress_bar.setValue(0)
        self.job_timer.start()
        self._update_controls()
        self._show_bottom_tab(self.console)
        self._log("JOB", f"Started {total:,}-line job", "#f0a46c")
        self._send_next_job_line()

    def _send_next_job_line(self) -> None:
        command = self.streamer.next_command()
        if command is None:
            return
        if not self.send_command(command.text, from_stream=True):
            self.streamer.fail("Serial write failed.")
            self.job_timer.stop()
            self._update_controls()

    def toggle_pause(self) -> None:
        if self.streamer.state == StreamState.RUNNING:
            self.send_realtime(b"!")
            self.streamer.pause()
            self._log("JOB", "Feed hold requested", "#f0ce7a")
        elif self.streamer.state == StreamState.PAUSED:
            self.send_realtime(b"~")
            self.streamer.resume()
            self._log("JOB", "Cycle resume requested", "#74dfaa")
            if self.streamer.in_flight is None:
                self._send_next_job_line()
        self._update_controls()

    def abort_job(self, checked: bool = False, confirm: bool = True) -> None:
        del checked
        if not self.connected:
            return
        if confirm:
            answer = QMessageBox.question(
                self,
                "Abort job",
                "Immediately issue feed hold and a GRBL soft reset?",
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
        self.send_realtime(b"!")
        self.send_realtime(b"\x18")
        self._air_assist_forced_off()
        self.streamer.cancel()
        self.job_timer.stop()
        self.progress_bar.setValue(0)
        self.job_detail_label.setText("Job aborted")
        self._log("JOB", "Job aborted with feed hold and soft reset", "#ff8993")
        self._update_controls()

    def _update_job_progress(self) -> None:
        progress = round(self.streamer.progress * 100)
        self.progress_bar.setValue(progress)
        remaining = self.streamer.estimated_remaining
        remaining_text = "calculating" if remaining is None else self._format_duration(remaining)
        self.job_detail_label.setText(
            f"{self.streamer.acknowledged:,} / {self.streamer.total:,} commands · {remaining_text} remaining"
        )

    def _complete_job(self) -> None:
        self.job_timer.stop()
        self.progress_bar.setValue(100)
        duration = self._format_duration(self.streamer.elapsed)
        self.job_detail_label.setText(f"Completed in {duration}")
        self._log("JOB", f"Completed in {duration}", "#74dfaa")
        if self._auto_sleep and self.connected:
            self.send_command("$SLP")
        self._update_controls()
        QMessageBox.information(self, "Job complete", f"All G-code commands were acknowledged in {duration}.")

    @staticmethod
    def _format_duration(seconds: float) -> str:
        total_seconds = max(0, round(seconds))
        hours, remainder = divmod(total_seconds, 3_600)
        minutes, seconds_value = divmod(remainder, 60)
        return f"{hours:02d}:{minutes:02d}:{seconds_value:02d}"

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
    application.setOrganizationName("LaserGRBL MacOS Controller")
    window = LaserControllerWindow(demo_mode=demo_mode)
    window.show()
    return application.exec()
