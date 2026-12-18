from __future__ import annotations

from PyQt6.QtCore import QSettings, Qt
from PyQt6.QtGui import QAction, QColor, QGuiApplication, QKeySequence, QPainter, QPalette
from PyQt6.QtWidgets import (
    QAbstractButton,
    QAbstractSpinBox,
    QComboBox,
    QGraphicsScene,
    QGraphicsView,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSplitter,
    QStackedWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)
from ...appearance import field_colours, install_pointer_cursor
from ...widgets import BottomPanel, PopupField, PreviewView, RulerWidget

from .projects_view import ProjectsView


class LayoutMixin:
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

        self.projects_view = ProjectsView()
        self.projects_view.open_requested.connect(self._open_project_folder)
        self.projects_view.new_requested.connect(self._new_playground)
        self.projects_view.project_deleted.connect(self._forget_deleted_project)
        self.playground = root
        self.pages = QStackedWidget()
        self.pages.addWidget(self.projects_view)
        self.pages.addWidget(self.playground)
        self.setCentralWidget(self.pages)
        self._settings = QSettings("EtchMac", "EtchMac macOS")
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
        self.crop_button.clicked.connect(lambda: self.toggle_selection("crop"))
        self.crop_button.setVisible(False)
        self.resize_button = QPushButton()
        self.resize_button.setIcon(self._symbol_icon("resize", text_colour))
        self.resize_button.setToolTip("Drag a box to set the new size and regenerate G-code")
        self.resize_button.clicked.connect(lambda: self.toggle_selection("resize"))
        self.resize_button.setVisible(False)
        self.fit_segment = self._segment(self.fit_button, self.crop_button, self.resize_button)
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
        self.preview_view.selectionFinished.connect(self._on_selection_finished)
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

    def _on_page_changed(self, _index: int) -> None:
        in_playground = self.pages.currentWidget() is self.playground
        self.open_image_action.setEnabled(in_playground)
        self.open_gcode_action.setEnabled(in_playground)
        self.playground_menu.menuAction().setVisible(in_playground)
        self._update_controls()

    def _build_menu(self) -> None:
        file_menu = self.menuBar().addMenu("File")
        self.open_image_action = QAction("Open Image…", self)
        self.open_image_action.setShortcut(QKeySequence("Ctrl+Shift+O"))
        self.open_image_action.triggered.connect(self.select_image)
        file_menu.addAction(self.open_image_action)
        self.open_gcode_action = QAction("Open G-code…", self)
        self.open_gcode_action.setShortcut(QKeySequence.StandardKey.Open)
        self.open_gcode_action.triggered.connect(self.open_gcode)
        file_menu.addAction(self.open_gcode_action)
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

        self.playground_menu = self.menuBar().addMenu("Playground")
        self.save_project_action = QAction("Save", self)
        self.save_project_action.setShortcut(QKeySequence.StandardKey.Save)
        self.save_project_action.triggered.connect(self.save_project)
        self.playground_menu.addAction(self.save_project_action)
        self.save_project_as_action = QAction("Save As…", self)
        self.save_project_as_action.setShortcut(QKeySequence("Ctrl+Shift+S"))
        self.save_project_as_action.triggered.connect(self.save_project_as)
        self.playground_menu.addAction(self.save_project_as_action)
        self.playground_menu.addSeparator()
        self.save_gcode_action = QAction("Download G-code…", self)
        self.save_gcode_action.triggered.connect(self.save_gcode)
        self.playground_menu.addAction(self.save_gcode_action)
        self.pages.currentChanged.connect(self._on_page_changed)
        self._on_page_changed(self.pages.currentIndex())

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

        window_menu = self.menuBar().addMenu("Window")
        projects_action = QAction("Projects", self)
        projects_action.setShortcut(QKeySequence("Ctrl+1"))
        projects_action.triggered.connect(self.show_projects)
        window_menu.addAction(projects_action)
        playground_action = QAction("Playground", self)
        playground_action.setShortcut(QKeySequence("Ctrl+2"))
        playground_action.triggered.connect(self.show_playground)
        window_menu.addAction(playground_action)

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
        install_pointer_cursor(self)
        self._set_status("Disconnected")

    def _apply_field_style(self) -> None:
        """Rounded text and number fields, styled per widget so buttons keep the native shape."""
        background, border = field_colours(self.palette())
        field = (
            f"background: {background}; border: 1px solid {border}; border-radius: 7px; padding: 4px 8px 4px 10px;"
        )
        for edit in self.findChildren(QLineEdit):
            if not isinstance(edit.parent(), QAbstractSpinBox):
                edit.setStyleSheet(f"QLineEdit {{ {field} }} QLineEdit:hover {{ border-color: #8e8e93; }}")
        for spin in self.findChildren(QAbstractSpinBox):
            spin.setStyleSheet(
                f"QAbstractSpinBox {{ {field} padding-right: 24px; }} QAbstractSpinBox:hover {{ border-color: #8e8e93; }}"
                " QLineEdit { border: none; background: transparent; padding: 0px; }"
            )
