"""
主窗口 UI
基于 PyQt6 的串口调试助手界面
v3.0 - 新增: Modbus解析、日志轮转、脚本引擎、多串口对比
"""

import sys
from datetime import datetime

from PyQt6.QtCore import QRect, Qt, QTimer, pyqtSignal, pyqtSlot
from PyQt6.QtGui import QAction, QCloseEvent, QFont, QIcon, QTextCursor, QTextDocument
from PyQt6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from src.core.config_manager import ConfigManager
from src.core.data_exporter import DataExporter
from src.core.log_rotator import LogConfig, RotatingLogWriter
from src.core.multi_serial_manager import MultiSerialManager
from src.core.protocol_parser import CRC16, ModbusRTU
from src.core.protocol_plugin import ProtocolRegistry, StreamProtocolParser
from src.core.serial_manager import DataFormat, SerialConfig, SerialManager
from src.core.session_replay import SessionRecording
from src.ui.enhanced_chart import EnhancedChart

# 扩展面板
from src.ui.extended_panels import (
    LogSettingsDialog,
    ModbusResponsePanel,
    MultiSerialComparePanel,
    ProtocolTemplateDialog,
    ScriptEditorPanel,
    _retranslate_combo,
)
from src.ui.i2c_panel import I2CPanel
from src.ui.i18n import I18nManager, Language
from src.ui.icons import icon_file
from src.ui.multi_port_dialog import MultiPortManagerDialog
from src.ui.replay_panel import ReplayPanel
from src.ui.theme_manager import ThemeManager, ThemeMode

# ─── 预设指令编辑对话框 ─────────────────────────────────────


class PresetEditDialog(QDialog):
    """预设指令编辑对话框"""

    def __init__(
        self, parent=None, name="", data="", is_hex=False, i18n: I18nManager | None = None
    ):
        super().__init__(parent)
        self.i18n = i18n or I18nManager()
        self.setFixedSize(400, 200)

        layout = QFormLayout(self)

        self.name_edit = QLineEdit(name)
        self.name_label = QLabel()
        layout.addRow(self.name_label, self.name_edit)

        self.data_edit = QLineEdit(data)
        self.data_edit.setFont(QFont("Consolas", 10))
        self.data_label = QLabel()
        layout.addRow(self.data_label, self.data_edit)

        self.hex_check = QCheckBox()
        self.hex_check.setChecked(is_hex)
        layout.addRow("", self.hex_check)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addRow(buttons)

        self.retranslate_ui()

    def retranslate_ui(self):
        tr = self.i18n.tr
        self.setWindowTitle(tr("dialog_preset_edit"))
        self.name_label.setText(tr("label_name"))
        self.name_edit.setPlaceholderText(tr("placeholder_name"))
        self.data_label.setText(tr("label_data_content"))
        self.data_edit.setPlaceholderText(tr("placeholder_data"))
        self.hex_check.setText(tr("check_hex_format"))

    def get_values(self):
        return (self.name_edit.text(), self.data_edit.text(), self.hex_check.isChecked())


# ─── Modbus 快捷操作面板 ─────────────────────────────────────


class ModbusPanel(QGroupBox):
    """Modbus RTU 快捷操作面板"""

    send_frame = pyqtSignal(bytes)

    def __init__(self, i18n: I18nManager | None = None):
        self.i18n = i18n or I18nManager()
        super().__init__()
        self.init_ui()
        self.retranslate_ui()

    def retranslate_ui(self):
        tr = self.i18n.tr
        self.setTitle(tr("group_modbus"))
        self.slave_label.setText(tr("label_slave_addr"))
        self.func_label.setText(tr("label_func_code"))
        _retranslate_combo(
            self.func_combo,
            [
                tr("func_03_read_holding"),
                tr("func_04_read_input"),
                tr("func_06_write_single"),
                tr("func_10_write_multi"),
            ],
        )
        self.addr_label.setText(tr("label_start_addr"))
        self.quantity_label.setText(tr("label_quantity"))
        self.values_label.setText(tr("label_reg_values"))
        self.values_edit.setPlaceholderText(tr("placeholder_reg_values"))
        self.read_btn.setText(tr("btn_read"))
        self.write_btn.setText(tr("btn_write"))
        self.crc_btn.setText(tr("btn_crc"))

    def init_ui(self):
        layout = QVBoxLayout(self)

        # 第一行: 从机地址 + 功能码
        row1 = QHBoxLayout()
        self.slave_label = QLabel()
        row1.addWidget(self.slave_label)
        self.slave_spin = QSpinBox()
        self.slave_spin.setRange(1, 247)
        self.slave_spin.setValue(1)
        row1.addWidget(self.slave_spin)

        self.func_label = QLabel()
        row1.addWidget(self.func_label)
        self.func_combo = QComboBox()
        self.func_combo.currentIndexChanged.connect(self._on_func_changed)
        row1.addWidget(self.func_combo)
        row1.addStretch()
        layout.addLayout(row1)

        # 第二行: 寄存器地址 + 数量/值
        row2 = QHBoxLayout()
        self.addr_label = QLabel()
        row2.addWidget(self.addr_label)
        self.reg_addr_spin = QSpinBox()
        self.reg_addr_spin.setRange(0, 65535)
        self.reg_addr_spin.setValue(0)
        self.reg_addr_spin.setDisplayIntegerBase(16)
        self.reg_addr_spin.setPrefix("0x")
        row2.addWidget(self.reg_addr_spin)

        self.quantity_label = QLabel()
        row2.addWidget(self.quantity_label)
        self.quantity_spin = QSpinBox()
        self.quantity_spin.setRange(1, 125)
        self.quantity_spin.setValue(1)
        row2.addWidget(self.quantity_spin)

        row2.addStretch()
        layout.addLayout(row2)

        # 写多个寄存器的值输入
        self.values_row = QHBoxLayout()
        self.values_label = QLabel()
        self.values_row.addWidget(self.values_label)
        self.values_edit = QLineEdit()
        self.values_edit.setFont(QFont("Consolas", 10))
        self.values_row.addWidget(self.values_edit)
        self.values_row_widget = QWidget()
        self.values_row_widget.setLayout(self.values_row)
        self.values_row_widget.setVisible(False)
        layout.addWidget(self.values_row_widget)

        # 操作按钮
        btn_row = QHBoxLayout()

        self.read_btn = QPushButton()
        self.read_btn.clicked.connect(self._do_read)
        btn_row.addWidget(self.read_btn)

        self.write_btn = QPushButton()
        self.write_btn.clicked.connect(self._do_write)
        btn_row.addWidget(self.write_btn)

        # CRC 计算按钮
        self.crc_btn = QPushButton()
        self.crc_btn.clicked.connect(self._calc_crc)
        btn_row.addWidget(self.crc_btn)

        btn_row.addStretch()
        layout.addLayout(btn_row)

        # CRC 结果显示
        self.crc_label = QLabel("")
        self.crc_label.setFont(QFont("Consolas", 9))
        self.crc_label.setStyleSheet("color: #4FC3F7;")
        layout.addWidget(self.crc_label)

    def _on_func_changed(self, index):
        """功能码变化时切换 UI"""
        is_write_multi = index == 3  # 0x10
        self.values_row_widget.setVisible(is_write_multi)
        self.quantity_spin.setVisible(not is_write_multi)

    def _build_frame(self) -> bytes:
        """根据当前设置构建 Modbus 帧"""
        slave = self.slave_spin.value()
        func_idx = self.func_combo.currentIndex()
        addr = self.reg_addr_spin.value()

        if func_idx == 0:  # 0x03 读保持
            return ModbusRTU.build_read_holding_registers(slave, addr, self.quantity_spin.value())
        elif func_idx == 1:  # 0x04 读输入
            return ModbusRTU.build_read_input_registers(slave, addr, self.quantity_spin.value())
        elif func_idx == 2:  # 0x06 写单个
            return ModbusRTU.build_write_single_register(slave, addr, self.quantity_spin.value())
        elif func_idx == 3:  # 0x10 写多个
            values_text = self.values_edit.text().strip()
            if not values_text:
                return b""
            try:
                values = [int(v.strip()) for v in values_text.split(",") if v.strip()]
                return ModbusRTU.build_write_multiple_registers(slave, addr, values)
            except ValueError:
                return b""
        return b""

    def _do_read(self):
        """执行读取"""
        frame = self._build_frame()
        if frame:
            self.send_frame.emit(frame)

    def _do_write(self):
        """执行写入"""
        frame = self._build_frame()
        if frame:
            self.send_frame.emit(frame)

    def _calc_crc(self):
        """仅计算并显示 CRC"""
        frame = self._build_frame()
        if frame and len(frame) >= 4:
            crc = CRC16.calculate(frame[:-2])
            hex_str = " ".join(f"{b:02X}" for b in frame)
            self.crc_label.setText(
                f"{self.i18n.tr('crc_frame_prefix')} {hex_str}  |  "
                f"{self.i18n.tr('crc_label')} 0x{crc:04X}"
            )


# ─── 主窗口 ──────────────────────────────────────────────────


class SerialToolboxMainWindow(QMainWindow):
    """串口调试助手主窗口 v3.0"""

    # 信号
    data_received = pyqtSignal(bytes)
    data_sent = pyqtSignal(bytes)
    # SerialManager 的回调发生在读线程，这些信号负责把它们编组回 GUI 线程
    error_received = pyqtSignal(str)
    connection_state_changed = pyqtSignal(bool)
    modem_signals_updated = pyqtSignal(dict)
    multi_data_arrived = pyqtSignal(str, bytes)

    def __init__(self):
        super().__init__()

        self.setWindowIcon(QIcon(str(icon_file("app.ico"))))

        # 配置管理
        self.config_mgr = ConfigManager()
        self.app_config = self.config_mgr.load()
        self._geometry_settled = False

        # 主题（亮/暗），选择持久化在配置里
        self.theme_mgr = ThemeManager()
        try:
            self.theme_mgr.set_mode(ThemeMode(self.app_config.theme))
        except ValueError:
            self.theme_mgr.set_mode(ThemeMode.DARK)

        # 界面语言，选择持久化在配置里
        self.i18n = I18nManager.from_value(self.app_config.language)

        # 会话录制与结构化导出
        self.recorder = SessionRecording()
        self.exporter = DataExporter()
        self.display_paused = False
        self.pending_display: list[str] = []

        # 串口管理器
        self.serial_manager = SerialManager()

        # 多串口管理器
        self.multi_manager = MultiSerialManager()

        # 协议注册表
        self.protocol_registry = ProtocolRegistry()
        self.stream_parser = StreamProtocolParser(self.protocol_registry)

        # 日志写入器
        self.log_writer = RotatingLogWriter(LogConfig(enabled=False))

        self.send_history = []
        self.received_bytes = 0
        self.sent_bytes = 0

        # 自动发送定时器
        self.auto_send_timer = QTimer()
        self.auto_send_timer.timeout.connect(self._auto_send_tick)

        self.init_ui()
        self.setup_connections()
        self.load_config_to_ui()
        self.scan_ports()

        # 状态更新定时器
        self.status_timer = QTimer()
        self.status_timer.timeout.connect(self.update_status)
        self.status_timer.start(1000)

    def _restore_geometry(self):
        """
        恢复上次窗口位置，但只在它还能落在某块屏幕上时采用。

        配置可能来自已拔掉的扩展屏（x 落在当前屏幕之外），直接 setGeometry 会
        得到一个"打开却看不见"的窗口；此时退回主屏居中。
        """
        saved = QRect(
            self.app_config.window_x,
            self.app_config.window_y,
            self.app_config.window_w,
            self.app_config.window_h,
        )
        screens = QApplication.screens()
        if any(screen.availableGeometry().intersects(saved) for screen in screens):
            self.setGeometry(saved)
            return

        primary = QApplication.primaryScreen()
        if primary is None:
            self.setGeometry(saved)
            return
        area = primary.availableGeometry()
        width = min(saved.width(), area.width())
        height = min(saved.height(), area.height())
        self.setGeometry(
            area.x() + (area.width() - width) // 2,
            area.y() + (area.height() - height) // 2,
            width,
            height,
        )

    def showEvent(self, a0):
        super().showEvent(a0)
        if not self._geometry_settled:
            self._geometry_settled = True
            self._fit_frame_on_screen()
            # 分割器首次布局按 sizeHint 分配，右栏会被压到最小宽度；
            # 等这一轮布局结束再按 6:4 分一次
            QTimer.singleShot(0, self._apply_splitter_sizes)

    def _apply_splitter_sizes(self):
        total = self.main_splitter.width()
        if total <= 0:
            return
        left = int(total * 0.62)
        self.main_splitter.setSizes([left, total - left])

    def _fit_frame_on_screen(self):
        """显示后按真实边框修正位置：窗口框架（标题栏）必须留在屏内"""
        screen = QApplication.screenAt(self.geometry().center()) or QApplication.primaryScreen()
        if screen is None:
            return
        area = screen.availableGeometry()
        frame = self.frameGeometry()
        if frame.top() < area.top():
            self.move(self.x(), self.y() + (area.top() - frame.top()))
        frame = self.frameGeometry()
        overflow_bottom = frame.bottom() - area.bottom()
        if overflow_bottom > 0:
            self.resize(self.width(), self.height() - overflow_bottom)
        frame = self.frameGeometry()
        overflow_right = frame.right() - area.right()
        if overflow_right > 0:
            self.resize(self.width() - overflow_right, self.height())

    def init_ui(self):
        """初始化 UI"""
        self._restore_geometry()

        # 创建菜单栏
        self.create_menu_bar()

        # 创建中心部件
        central_widget = QWidget()
        self.setCentralWidget(central_widget)
        main_layout = QVBoxLayout(central_widget)

        # 顶部: 串口配置
        main_layout.addWidget(self.create_serial_config_group())

        # 信号线控制栏
        main_layout.addWidget(self.create_signal_control_group())

        # 主内容区 - 使用分割器
        splitter = QSplitter(Qt.Orientation.Horizontal)

        # 左侧: 接收区 (文本 + 波形图 + Modbus解析 Tab)
        splitter.addWidget(self.create_receive_tabs())

        # 右侧: 发送区 + 预设 + Modbus
        # 套一层滚动区：这栏是高瘦工具堆叠，小屏（1440×900 及以下）塞不下时
        # 不该把整个主窗口的最小高度顶出屏幕，出滚动条即可
        right_panel = QWidget()
        right_layout = QVBoxLayout(right_panel)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.addWidget(self.create_send_group())
        right_layout.addWidget(self.create_presets_group())
        self.modbus_panel = ModbusPanel(i18n=self.i18n)
        right_layout.addWidget(self.modbus_panel)
        right_layout.addStretch()

        right_scroll = QScrollArea()
        right_scroll.setWidgetResizable(True)
        right_scroll.setFrameShape(QFrame.Shape.NoFrame)
        right_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        # 滚动区的 minimumSizeHint 很小，不给下限的话分割器会把整栏压成一条缝
        right_scroll.setMinimumWidth(320)
        right_scroll.setWidget(right_panel)

        splitter.addWidget(right_scroll)
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 2)
        self.main_splitter = splitter
        main_layout.addWidget(splitter, 1)

        # 底部: 脚本编辑器 + 多串口对比 (Tab)
        self.bottom_tabs = QTabWidget()

        # 脚本编辑器
        self.script_panel = ScriptEditorPanel(self.serial_manager, i18n=self.i18n)
        self.bottom_tabs.addTab(self.script_panel, "")

        # 会话录制与回放
        self.replay_panel = ReplayPanel(self.recorder, i18n=self.i18n)
        self.replay_panel.frame_replayed.connect(self._on_frame_replayed)
        self.bottom_tabs.addTab(self.replay_panel, "")

        # 多串口对比
        self.compare_panel = MultiSerialComparePanel(self.multi_manager, i18n=self.i18n)
        self.bottom_tabs.addTab(self.compare_panel, "")

        main_layout.addWidget(self.bottom_tabs)

        # 状态栏
        self.create_status_bar()

        # 填充所有文案（含面板级联），再应用主题
        self.retranslate_ui()
        self._apply_theme()

    def retranslate_ui(self):
        """刷新主窗口与所有常驻面板的文案（语言切换时调用）"""
        tr = self.i18n.tr
        self.setWindowTitle(tr("app_title"))

        # 菜单
        self.file_menu.setTitle(tr("menu_file"))
        self.export_action.setText(tr("menu_export"))
        self.save_recording_action.setText(tr("menu_save_recording"))
        self.exit_action.setText(tr("menu_exit"))
        self.settings_menu.setTitle(tr("menu_settings"))
        self.clear_action.setText(tr("menu_clear"))
        self.log_settings_action.setText(tr("menu_log_settings"))
        self.save_config_action.setText(tr("menu_save_config"))
        self.theme_menu.setTitle(tr("menu_theme"))
        self._theme_actions[ThemeMode.DARK].setText(tr("menu_theme_dark"))
        self._theme_actions[ThemeMode.LIGHT].setText(tr("menu_theme_light"))
        self.language_menu.setTitle(tr("menu_language"))
        self._language_actions[Language.CHINESE].setText(tr("menu_lang_zh"))
        self._language_actions[Language.ENGLISH].setText(tr("menu_lang_en"))
        self.multi_port_action.setText(tr("menu_multi_port"))
        self.help_menu.setTitle(tr("menu_help"))
        self.about_action.setText(tr("menu_about"))

        # 串口配置
        self.serial_group.setTitle(tr("group_serial_config"))
        self.port_label.setText(tr("label_port"))
        self.refresh_btn.setText(tr("btn_refresh"))
        self.baudrate_label.setText(tr("label_baudrate"))
        self.databits_label.setText(tr("label_databits"))
        self.stopbits_label.setText(tr("label_stopbits"))
        self.parity_label.setText(tr("label_parity"))
        if not self.serial_manager.is_connected:
            self.connect_btn.setText(tr("btn_connect"))

        # 信号线控制
        self.signal_group.setTitle(tr("group_signal_control"))
        self.input_status_label.setText(f"  │  {tr('label_input_status')}")

        # 接收区 Tab
        self.hex_receive_check.setText(tr("check_hex_display"))
        self.timestamp_check.setText(tr("check_timestamp"))
        self.auto_scroll_check.setText(tr("check_auto_scroll"))
        self.pause_display_check.setText(tr("check_pause_display"))
        self.encoding_label.setText(tr("label_encoding"))
        self.search_input.setPlaceholderText(tr("placeholder_search"))
        self.search_prev_btn.setText(tr("btn_search_prev"))
        self.search_next_btn.setText(tr("btn_search_next"))
        self.clear_receive_btn.setText(tr("btn_clear"))
        self.receive_tabs.setTabText(0, tr("tab_text"))
        self.receive_tabs.setTabText(1, tr("tab_chart"))
        self.receive_tabs.setTabText(2, tr("tab_modbus"))
        self.receive_tabs.setTabText(3, tr("tab_protocol"))
        self.receive_tabs.setTabText(4, tr("tab_i2c"))
        self.select_protocol_label.setText(tr("label_select_protocol"))
        _retranslate_combo(
            self.protocol_combo, [tr("auto_detect")] + self.protocol_registry.list_protocols()
        )
        self.template_btn.setText(tr("btn_manage_templates"))
        self.proto_clear_btn.setText(tr("btn_clear"))
        self.protocol_table.setHorizontalHeaderLabels(
            [
                tr("proto_col_time"),
                tr("proto_col_protocol"),
                tr("proto_col_field"),
                tr("proto_col_value"),
                tr("proto_col_raw"),
            ]
        )

        # 发送区
        self.send_group.setTitle(tr("group_send"))
        self.hex_send_check.setText(tr("check_hex_send"))
        self.newline_check.setText(tr("check_newline"))
        self.auto_send_check.setText(tr("check_auto_send"))
        self.interval_label.setText(tr("label_interval"))
        self.history_label.setText(tr("label_history"))
        self.send_input.setPlaceholderText(tr("placeholder_send"))
        self.send_btn.setText(tr("btn_send"))
        self.line_ending_label.setText(tr("label_line_ending"))

        # 预设指令
        self.presets_group.setTitle(tr("group_presets"))
        self.presets_table.setHorizontalHeaderLabels(
            [tr("col_name"), tr("col_data"), tr("col_hex")]
        )
        self.add_preset_btn.setText(tr("btn_add"))
        self.edit_preset_btn.setText(tr("btn_edit"))
        self.delete_preset_btn.setText(tr("btn_delete"))
        self.send_preset_btn.setText(tr("btn_send_selected"))

        # 底部 Tab
        self.bottom_tabs.setTabText(0, tr("tab_script"))
        self.bottom_tabs.setTabText(1, tr("tab_replay"))
        self.bottom_tabs.setTabText(2, tr("tab_compare"))

        # 状态栏
        if not self.serial_manager.is_connected:
            self.connection_label.setText(tr("status_disconnected"))
        self.log_label.setText(
            tr("status_log_on", self.log_writer.config.log_dir)
            if self.log_writer.config.enabled
            else tr("status_log_off")
        )
        self.update_status()

        # 面板级联
        self.modbus_panel.retranslate_ui()
        self.chart.retranslate_ui()
        self.modbus_response_panel.retranslate_ui()
        self.script_panel.retranslate_ui()
        self.replay_panel.retranslate_ui()
        self.compare_panel.retranslate_ui()
        self.i2c_panel.retranslate_ui()

    def create_menu_bar(self):
        """创建菜单栏"""
        menubar = self.menuBar()
        assert menubar is not None

        # 文件菜单
        file_menu = menubar.addMenu("")
        assert file_menu is not None
        self.file_menu: QMenu = file_menu

        self.export_action = QAction("", self)
        self.export_action.setShortcut("Ctrl+E")
        self.export_action.triggered.connect(self.export_log)
        self.file_menu.addAction(self.export_action)

        self.save_recording_action = QAction("", self)
        self.save_recording_action.triggered.connect(self._save_recording)
        self.file_menu.addAction(self.save_recording_action)

        self.file_menu.addSeparator()

        self.exit_action = QAction("", self)
        self.exit_action.setShortcut("Ctrl+Q")
        self.exit_action.triggered.connect(self.close)
        self.file_menu.addAction(self.exit_action)

        # 设置菜单
        settings_menu = menubar.addMenu("")
        assert settings_menu is not None
        self.settings_menu: QMenu = settings_menu

        self.clear_action = QAction("", self)
        self.clear_action.setShortcut("Ctrl+L")
        self.clear_action.triggered.connect(self.clear_display)
        self.settings_menu.addAction(self.clear_action)

        self.log_settings_action = QAction("", self)
        self.log_settings_action.triggered.connect(self._show_log_settings)
        self.settings_menu.addAction(self.log_settings_action)

        self.save_config_action = QAction("", self)
        self.save_config_action.triggered.connect(self.save_config)
        self.settings_menu.addAction(self.save_config_action)

        theme_menu = self.settings_menu.addMenu("")
        assert theme_menu is not None
        self.theme_menu: QMenu = theme_menu
        self._theme_actions: dict[ThemeMode, QAction] = {}
        for mode in (ThemeMode.DARK, ThemeMode.LIGHT):
            action = QAction("", self)
            action.setCheckable(True)
            action.setChecked(self.theme_mgr.get_current_mode() == mode)
            action.triggered.connect(lambda checked, m=mode: self._select_theme(m))
            self.theme_menu.addAction(action)
            self._theme_actions[mode] = action

        language_menu = self.settings_menu.addMenu("")
        assert language_menu is not None
        self.language_menu: QMenu = language_menu
        self._language_actions: dict[Language, QAction] = {}
        for lang in (Language.CHINESE, Language.ENGLISH):
            action = QAction("", self)
            action.setCheckable(True)
            action.setChecked(self.i18n.get_language() == lang)
            action.triggered.connect(lambda checked, lang=lang: self._select_language(lang))
            self.language_menu.addAction(action)
            self._language_actions[lang] = action

        self.multi_port_action = QAction("", self)
        self.multi_port_action.triggered.connect(self._show_multi_port_manager)
        self.settings_menu.addAction(self.multi_port_action)

        # 帮助菜单
        help_menu = menubar.addMenu("")
        assert help_menu is not None
        self.help_menu: QMenu = help_menu

        self.about_action = QAction("", self)
        self.about_action.triggered.connect(self.show_about)
        self.help_menu.addAction(self.about_action)

    def create_serial_config_group(self) -> QGroupBox:
        """创建串口配置组"""
        self.serial_group = QGroupBox()
        layout = QHBoxLayout()

        # 串口选择
        self.port_label = QLabel()
        layout.addWidget(self.port_label)
        self.port_combo = QComboBox()
        self.port_combo.setMinimumWidth(150)
        layout.addWidget(self.port_combo)

        # 刷新按钮
        self.refresh_btn = QPushButton()
        self.refresh_btn.clicked.connect(self.scan_ports)
        layout.addWidget(self.refresh_btn)

        # 波特率
        self.baudrate_label = QLabel()
        layout.addWidget(self.baudrate_label)
        self.baudrate_combo = QComboBox()
        self.baudrate_combo.addItems(
            ["9600", "19200", "38400", "57600", "115200", "230400", "460800", "921600"]
        )
        self.baudrate_combo.setCurrentText("115200")
        layout.addWidget(self.baudrate_combo)

        # 数据位
        self.databits_label = QLabel()
        layout.addWidget(self.databits_label)
        self.databits_combo = QComboBox()
        self.databits_combo.addItems(["8", "7", "6", "5"])
        layout.addWidget(self.databits_combo)

        # 停止位
        self.stopbits_label = QLabel()
        layout.addWidget(self.stopbits_label)
        self.stopbits_combo = QComboBox()
        self.stopbits_combo.addItems(["1", "1.5", "2"])
        layout.addWidget(self.stopbits_combo)

        # 校验位
        self.parity_label = QLabel()
        layout.addWidget(self.parity_label)
        self.parity_combo = QComboBox()
        self.parity_combo.addItems(["None", "Even", "Odd", "Mark", "Space"])
        layout.addWidget(self.parity_combo)

        # 连接按钮
        self.connect_btn = QPushButton()
        self.connect_btn.setCheckable(True)
        self.connect_btn.setMinimumWidth(80)
        self.connect_btn.clicked.connect(self.toggle_connection)
        layout.addWidget(self.connect_btn)

        layout.addStretch()
        self.serial_group.setLayout(layout)
        return self.serial_group

    def create_signal_control_group(self) -> QGroupBox:
        """创建信号线控制组"""
        self.signal_group = QGroupBox()
        layout = QHBoxLayout()

        # DTR
        self.dtr_check = QCheckBox("DTR")
        self.dtr_check.stateChanged.connect(self._on_dtr_changed)
        layout.addWidget(self.dtr_check)

        # RTS
        self.rts_check = QCheckBox("RTS")
        self.rts_check.stateChanged.connect(self._on_rts_changed)
        layout.addWidget(self.rts_check)

        self.input_status_label = QLabel()
        layout.addWidget(self.input_status_label)

        # 输入信号指示
        self.cts_label = QLabel("CTS: --")
        self.cts_label.setStyleSheet("color: gray;")
        layout.addWidget(self.cts_label)

        self.dsr_label = QLabel("DSR: --")
        self.dsr_label.setStyleSheet("color: gray;")
        layout.addWidget(self.dsr_label)

        self.cd_label = QLabel("CD: --")
        self.cd_label.setStyleSheet("color: gray;")
        layout.addWidget(self.cd_label)

        layout.addStretch()
        self.signal_group.setLayout(layout)
        return self.signal_group

    def create_receive_tabs(self) -> QTabWidget:
        """创建接收区 (文本 + 波形图 + Modbus解析)"""
        self.receive_tabs = QTabWidget()

        # Tab 1: 文本接收
        text_widget = QWidget()
        text_layout = QVBoxLayout(text_widget)

        # 控制栏
        control_layout = QHBoxLayout()

        self.hex_receive_check = QCheckBox()
        control_layout.addWidget(self.hex_receive_check)

        self.timestamp_check = QCheckBox()
        self.timestamp_check.setChecked(True)
        control_layout.addWidget(self.timestamp_check)

        self.auto_scroll_check = QCheckBox()
        self.auto_scroll_check.setChecked(True)
        control_layout.addWidget(self.auto_scroll_check)

        self.pause_display_check = QCheckBox()
        self.pause_display_check.stateChanged.connect(self._on_display_paused)
        control_layout.addWidget(self.pause_display_check)

        self.encoding_label = QLabel()
        control_layout.addWidget(self.encoding_label)
        self.encoding_combo = QComboBox()
        self.encoding_combo.addItems(["UTF-8", "GBK"])
        control_layout.addWidget(self.encoding_combo)

        self.search_input = QLineEdit()
        self.search_input.setMaximumWidth(180)
        self.search_input.returnPressed.connect(self.find_next)
        control_layout.addWidget(self.search_input)

        self.search_prev_btn = QPushButton()
        self.search_prev_btn.clicked.connect(self.find_previous)
        control_layout.addWidget(self.search_prev_btn)

        self.search_next_btn = QPushButton()
        self.search_next_btn.clicked.connect(self.find_next)
        control_layout.addWidget(self.search_next_btn)

        control_layout.addStretch()

        self.clear_receive_btn = QPushButton()
        self.clear_receive_btn.clicked.connect(self.clear_receive)
        control_layout.addWidget(self.clear_receive_btn)

        text_layout.addLayout(control_layout)

        # 接收文本框
        self.receive_text = QTextEdit()
        self.receive_text.setReadOnly(True)
        self.receive_text.setFont(QFont("Consolas", 10))
        text_layout.addWidget(self.receive_text)

        self.receive_tabs.addTab(text_widget, "")

        # Tab 2: 增强波形图 (数据通道 + XY)
        self.chart = EnhancedChart(
            max_points=self.app_config.chart_max_points, max_channels=8, i18n=self.i18n
        )
        self.chart.apply_channel_specs(self.app_config.chart_channels)
        self.chart.set_x_axis_mode(self.app_config.chart_x_axis)
        self.chart.collect_check.setChecked(self.app_config.chart_collect)
        self.receive_tabs.addTab(self.chart, "")
        self.receive_tabs.setTabIcon(1, QIcon(str(icon_file("chart-tab.svg"))))

        # Tab 3: Modbus 响应解析
        self.modbus_response_panel = ModbusResponsePanel(i18n=self.i18n)
        self.receive_tabs.addTab(self.modbus_response_panel, "")

        # Tab 4: 协议插件解析
        protocol_widget = QWidget()
        protocol_layout = QVBoxLayout(protocol_widget)

        proto_ctrl = QHBoxLayout()
        self.select_protocol_label = QLabel()
        proto_ctrl.addWidget(self.select_protocol_label)
        self.protocol_combo = QComboBox()
        self.protocol_combo.addItems([""] + self.protocol_registry.list_protocols())
        self.protocol_combo.currentTextChanged.connect(self._on_protocol_changed)
        proto_ctrl.addWidget(self.protocol_combo)

        proto_ctrl.addStretch()

        # 模板管理按钮
        self.template_btn = QPushButton()
        self.template_btn.clicked.connect(self._show_template_dialog)
        proto_ctrl.addWidget(self.template_btn)

        self.proto_clear_btn = QPushButton()
        self.proto_clear_btn.clicked.connect(self._clear_protocol_table)
        proto_ctrl.addWidget(self.proto_clear_btn)

        protocol_layout.addLayout(proto_ctrl)

        # 协议解析结果表格
        self.protocol_table = QTableWidget()
        self.protocol_table.setColumnCount(5)
        protocol_header = self.protocol_table.horizontalHeader()
        assert protocol_header is not None
        protocol_header.setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        protocol_layout.addWidget(self.protocol_table)

        self.receive_tabs.addTab(protocol_widget, "")

        # Tab 5: I2C 调试 (CH347 USB 桥)
        self.i2c_panel = I2CPanel(i18n=self.i18n)
        self.receive_tabs.addTab(self.i2c_panel, "")

        return self.receive_tabs

    def create_send_group(self) -> QGroupBox:
        """创建发送区"""
        self.send_group = QGroupBox()
        layout = QVBoxLayout()

        # 控制栏
        control_layout = QHBoxLayout()

        self.hex_send_check = QCheckBox()
        control_layout.addWidget(self.hex_send_check)

        self.newline_check = QCheckBox()
        self.newline_check.setChecked(True)
        control_layout.addWidget(self.newline_check)

        control_layout.addStretch()

        # 自动发送
        self.auto_send_check = QCheckBox()
        self.auto_send_check.stateChanged.connect(self._on_auto_send_toggled)
        control_layout.addWidget(self.auto_send_check)

        self.interval_label = QLabel()
        control_layout.addWidget(self.interval_label)
        self.auto_send_interval = QLineEdit("1000")
        self.auto_send_interval.setMaximumWidth(60)
        control_layout.addWidget(self.auto_send_interval)

        layout.addLayout(control_layout)

        # 发送历史
        self.history_label = QLabel()
        layout.addWidget(self.history_label)
        self.history_combo = QComboBox()
        self.history_combo.setEditable(False)
        self.history_combo.activated.connect(self.load_history)
        layout.addWidget(self.history_combo)

        # 发送输入框
        self.send_input = QLineEdit()
        self.send_input.setFont(QFont("Consolas", 10))
        self.send_input.returnPressed.connect(self.send_data)
        layout.addWidget(self.send_input)

        self.line_ending_label = QLabel()
        layout.addWidget(self.line_ending_label)
        self.line_ending_combo = QComboBox()
        self.line_ending_combo.addItems(["LF (\\n)", "CRLF (\\r\\n)", "CR (\\r)", "None"])
        layout.addWidget(self.line_ending_combo)

        # 发送按钮
        btn_layout = QHBoxLayout()
        btn_layout.addStretch()

        self.send_btn = QPushButton()
        self.send_btn.setMinimumWidth(80)
        self.send_btn.clicked.connect(self.send_data)
        btn_layout.addWidget(self.send_btn)

        layout.addLayout(btn_layout)

        self.send_group.setLayout(layout)
        return self.send_group

    def create_presets_group(self) -> QGroupBox:
        """创建预设指令面板"""
        self.presets_group = QGroupBox()
        layout = QVBoxLayout()

        # 预设表格
        self.presets_table = QTableWidget()
        self.presets_table.setColumnCount(3)
        presets_header = self.presets_table.horizontalHeader()
        assert presets_header is not None
        presets_header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        presets_header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        presets_header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.presets_table.setMaximumHeight(150)
        self.presets_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.presets_table.doubleClicked.connect(self._send_preset)
        layout.addWidget(self.presets_table)

        # 操作按钮
        btn_layout = QHBoxLayout()

        self.add_preset_btn = QPushButton()
        self.add_preset_btn.clicked.connect(self._add_preset)
        btn_layout.addWidget(self.add_preset_btn)

        self.edit_preset_btn = QPushButton()
        self.edit_preset_btn.clicked.connect(self._edit_preset)
        btn_layout.addWidget(self.edit_preset_btn)

        self.delete_preset_btn = QPushButton()
        self.delete_preset_btn.clicked.connect(self._delete_preset)
        btn_layout.addWidget(self.delete_preset_btn)

        self.send_preset_btn = QPushButton()
        self.send_preset_btn.clicked.connect(self._send_selected_preset)
        btn_layout.addWidget(self.send_preset_btn)

        btn_layout.addStretch()
        layout.addLayout(btn_layout)

        # 加载预设
        self._load_presets_to_table()

        self.presets_group.setLayout(layout)
        return self.presets_group

    def create_status_bar(self):
        """创建状态栏"""
        status_bar = self.statusBar()
        assert status_bar is not None
        self.status_bar = status_bar

        self.connection_label = QLabel()
        self.connection_label.setStyleSheet("color: red;")
        self.status_bar.addWidget(self.connection_label)

        self.status_bar.addPermanentWidget(QLabel("|"))

        self.rx_label = QLabel()
        self.status_bar.addPermanentWidget(self.rx_label)

        self.status_bar.addPermanentWidget(QLabel("|"))

        self.tx_label = QLabel()
        self.status_bar.addPermanentWidget(self.tx_label)

        self.status_bar.addPermanentWidget(QLabel("|"))

        self.log_label = QLabel()
        self.status_bar.addPermanentWidget(self.log_label)

    def setup_connections(self):
        """设置信号槽连接"""
        # 串口读线程的回调只能经信号编组回 GUI 线程，否则会在读线程里动 Qt 控件
        self.serial_manager.on_data_received = self.data_received.emit
        self.serial_manager.on_error = self.error_received.emit
        self.serial_manager.on_connection_changed = self.connection_state_changed.emit
        self.serial_manager.on_signal_changed = self.modem_signals_updated.emit

        self.data_received.connect(self.on_serial_data_received)
        self.error_received.connect(self.on_serial_error)
        self.connection_state_changed.connect(self.on_connection_changed)
        self.modem_signals_updated.connect(self._on_signals_changed)

        # Modbus 面板信号
        self.modbus_panel.send_frame.connect(self._send_modbus_frame)

        # 脚本引擎日志
        self.script_panel.script_log.connect(self.script_panel.append_log)

        # 多串口管理器回调（同样来自各自的读线程）
        self.multi_manager.on_data_received = lambda name, data: self.multi_data_arrived.emit(
            name, data
        )
        self.multi_data_arrived.connect(self._on_multi_data_received)

    # ─── 串口操作 ────────────────────────────────────────────

    def scan_ports(self):
        """扫描可用串口"""
        self.port_combo.clear()
        ports = SerialManager.scan_ports()
        for port in ports:
            display_text = f"{port['device']} - {port['description']}"
            self.port_combo.addItem(display_text, port["device"])

    def toggle_connection(self):
        """切换连接状态"""
        if self.serial_manager.is_connected:
            self.serial_manager.disconnect()
        else:
            self.connect_serial()

    def connect_serial(self):
        """连接串口"""
        if self.port_combo.count() == 0:
            QMessageBox.warning(self, self.i18n.tr("title_warning"), self.i18n.tr("msg_no_port"))
            return

        port = self.port_combo.currentData()
        baudrate = int(self.baudrate_combo.currentText())
        databits = int(self.databits_combo.currentText())
        stopbits = float(self.stopbits_combo.currentText())
        parity_map = {"None": "N", "Even": "E", "Odd": "O", "Mark": "M", "Space": "S"}
        parity = parity_map[self.parity_combo.currentText()]

        config = SerialConfig(
            port=port, baudrate=baudrate, data_bits=databits, stop_bits=stopbits, parity=parity
        )

        if not self.serial_manager.connect(config):
            QMessageBox.critical(
                self, self.i18n.tr("title_error"), self.i18n.tr("msg_connect_failed")
            )

    @pyqtSlot(bytes)
    def on_serial_data_received(self, data: bytes):
        """串口数据接收回调（由 data_received 信号编组到 GUI 线程）"""
        self.recorder.record(data, "RX")
        self.exporter.add_record(datetime.now().isoformat(), "RX", "Raw", data, {})
        self.received_bytes += len(data)

        # 文本显示
        self.display_received_data(data)

        # 图表：原始字节流通道
        self.chart.feed_raw(data)

        # Modbus 解析（寄存器值同时作为图表通道来源）
        self.chart.feed_registers(self.modbus_response_panel.feed_data(data))

        # 协议插件解析（字段值同时作为图表通道来源）
        self._parse_protocol_data(data)

        # 日志记录
        self.log_writer.write_rx(data, self.hex_receive_check.isChecked())

    def display_received_data(
        self, data: bytes, timestamp: str | None = None, prefix: str = ""
    ):
        """显示接收的数据"""
        if self.hex_receive_check.isChecked():
            text = " ".join(f"{b:02X}" for b in data)
        else:
            encoding = "gbk" if self.encoding_combo.currentText() == "GBK" else "utf-8"
            text = data.decode(encoding, errors="replace")

        if self.timestamp_check.isChecked():
            stamp = timestamp or datetime.now().strftime("[%H:%M:%S.%f]")[:-3]
            text = f"{stamp} {text}"
        if prefix:
            text = f"{text} {prefix}"

        if self.display_paused:
            self.pending_display.append(text)
            if len(self.pending_display) > 10000:
                del self.pending_display[:-10000]
            return

        self.receive_text.append(text)
        if self.auto_scroll_check.isChecked():
            self.receive_text.moveCursor(QTextCursor.MoveOperation.End)

    def _on_display_paused(self, state):
        self.display_paused = state == Qt.CheckState.Checked.value
        if not self.display_paused:
            pending, self.pending_display = self.pending_display, []
            self.receive_text.append("\n".join(pending))
            if self.auto_scroll_check.isChecked():
                self.receive_text.moveCursor(QTextCursor.MoveOperation.End)

    def find_next(self):
        self._find_in_receive(False)

    def find_previous(self):
        self._find_in_receive(True)

    def _find_in_receive(self, backward: bool):
        query = self.search_input.text()
        if not query:
            return
        flags = (
            QTextDocument.FindFlag.FindBackward
            if backward
            else QTextDocument.FindFlag(0)
        )
        found = self.receive_text.find(query, flags)
        if not found:
            cursor = self.receive_text.textCursor()
            cursor.movePosition(
                QTextCursor.MoveOperation.End
                if backward
                else QTextCursor.MoveOperation.Start
            )
            self.receive_text.setTextCursor(cursor)
            self.receive_text.find(query, flags)

    def _on_frame_replayed(self, frame, direction: str):
        if direction == "RX":
            self.display_received_data(frame.raw_data, frame.timestamp, "[REPLAY RX]")
            self.chart.feed_raw(frame.raw_data)
            self.chart.feed_registers(self.modbus_response_panel.feed_data(frame.raw_data))
            self._parse_protocol_data(frame.raw_data)
        else:
            self.display_received_data(frame.raw_data, frame.timestamp, "[REPLAY TX]")

    def send_data(self):
        """发送数据"""
        if not self.serial_manager.is_connected:
            QMessageBox.warning(
                self, self.i18n.tr("title_warning"), self.i18n.tr("msg_not_connected")
            )
            return

        text = self.send_input.text()
        if not text:
            return

        # 添加到历史
        if text not in self.send_history:
            self.send_history.insert(0, text)
            self.history_combo.insertItem(0, text)
            if len(self.send_history) > 20:
                self.send_history.pop()
                self.history_combo.removeItem(20)

        # 发送
        if self.hex_send_check.isChecked():
            fmt = DataFormat.HEX
        else:
            fmt = DataFormat.ASCII

        if self.newline_check.isChecked() and fmt == DataFormat.ASCII:
            ending = self.line_ending_combo.currentText()
            text += {
                "LF (\\n)": "\n",
                "CRLF (\\r\\n)": "\r\n",
                "CR (\\r)": "\r",
            }.get(ending, "")

        if self.serial_manager.send_text(text, fmt):
            payload = bytes.fromhex(text) if fmt == DataFormat.HEX else text.encode("utf-8")
            self.recorder.record(payload, "TX")
            self.exporter.add_record(datetime.now().isoformat(), "TX", "Raw", payload, {})
            self.sent_bytes += len(payload)
            self.display_received_data(payload, prefix="[TX]")

            # 日志记录
            self.log_writer.write_tx(payload, self.hex_send_check.isChecked())

    def _send_modbus_frame(self, frame: bytes):
        """发送 Modbus 帧"""
        if not self.serial_manager.is_connected:
            QMessageBox.warning(
                self, self.i18n.tr("title_warning"), self.i18n.tr("msg_please_connect")
            )
            return
        if self.serial_manager.send(frame):
            self.recorder.record(frame, "TX")
            self.exporter.add_record(datetime.now().isoformat(), "TX", "Raw", frame, {})
            self.sent_bytes += len(frame)
            hex_str = " ".join(f"{b:02X}" for b in frame)
            timestamp = datetime.now().strftime("[%H:%M:%S.%f]")[:-3]
            self.receive_text.append(f"{timestamp} [TX Modbus] {hex_str}")

            # 日志记录
            self.log_writer.write_tx(frame, hex_mode=True)

    def load_history(self, index):
        """加载历史记录"""
        if index >= 0:
            self.send_input.setText(self.history_combo.itemText(index))

    # ─── 自动发送 ────────────────────────────────────────────

    def _on_auto_send_toggled(self, state):
        """自动发送开关"""
        if state == Qt.CheckState.Checked.value:
            try:
                interval = int(self.auto_send_interval.text())
                if interval < 10:
                    interval = 10
            except ValueError:
                interval = 1000
            self.auto_send_timer.start(interval)
        else:
            self.auto_send_timer.stop()

    def _auto_send_tick(self):
        """自动发送定时器回调"""
        if self.serial_manager.is_connected and self.send_input.text():
            self.send_data()

    # ─── 信号线控制 ──────────────────────────────────────────

    def _on_dtr_changed(self, state):
        """DTR 状态变化"""
        if self.serial_manager.is_connected:
            self.serial_manager.set_dtr(state == Qt.CheckState.Checked.value)

    def _on_rts_changed(self, state):
        """RTS 状态变化"""
        if self.serial_manager.is_connected:
            self.serial_manager.set_rts(state == Qt.CheckState.Checked.value)

    def _on_signals_changed(self, signals: dict):
        """信号线状态变化回调"""

        def _update(label, name, value):
            if value:
                label.setText(f"{name}: ●")
                label.setStyleSheet("color: #4CAF50;")
            else:
                label.setText(f"{name}: ○")
                label.setStyleSheet("color: gray;")

        _update(self.cts_label, "CTS", signals.get("cts", False))
        _update(self.dsr_label, "DSR", signals.get("dsr", False))
        _update(self.cd_label, "CD", signals.get("cd", False))

    # ─── 预设指令管理 ────────────────────────────────────────

    def _load_presets_to_table(self):
        """加载预设到表格"""
        presets = self.app_config.presets
        self.presets_table.setRowCount(len(presets))
        for i, preset in enumerate(presets):
            self.presets_table.setItem(i, 0, QTableWidgetItem(preset.get("name", "")))
            self.presets_table.setItem(i, 1, QTableWidgetItem(preset.get("data", "")))
            self.presets_table.setItem(i, 2, QTableWidgetItem("✓" if preset.get("is_hex") else ""))

    def _save_presets_from_table(self):
        """从表格保存预设"""
        presets = []
        for i in range(self.presets_table.rowCount()):
            name_item = self.presets_table.item(i, 0)
            data_item = self.presets_table.item(i, 1)
            hex_item = self.presets_table.item(i, 2)
            if name_item and data_item:
                presets.append(
                    {
                        "name": name_item.text(),
                        "data": data_item.text(),
                        "is_hex": hex_item.text() == "✓" if hex_item else False,
                    }
                )
        self.app_config.presets = presets
        self.config_mgr.save()

    def _add_preset(self):
        """添加预设"""
        dialog = PresetEditDialog(self, i18n=self.i18n)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            name, data, is_hex = dialog.get_values()
            if name and data:
                row = self.presets_table.rowCount()
                self.presets_table.insertRow(row)
                self.presets_table.setItem(row, 0, QTableWidgetItem(name))
                self.presets_table.setItem(row, 1, QTableWidgetItem(data))
                self.presets_table.setItem(row, 2, QTableWidgetItem("✓" if is_hex else ""))
                self._save_presets_from_table()

    def _edit_preset(self):
        """编辑预设"""
        row = self.presets_table.currentRow()
        if row < 0:
            return
        name_item = self.presets_table.item(row, 0)
        data_item = self.presets_table.item(row, 1)
        hex_item = self.presets_table.item(row, 2)
        name = name_item.text() if name_item else ""
        data = data_item.text() if data_item else ""
        is_hex = (hex_item.text() == "✓") if hex_item else False

        dialog = PresetEditDialog(self, name, data, is_hex, i18n=self.i18n)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            new_name, new_data, new_is_hex = dialog.get_values()
            self.presets_table.setItem(row, 0, QTableWidgetItem(new_name))
            self.presets_table.setItem(row, 1, QTableWidgetItem(new_data))
            self.presets_table.setItem(row, 2, QTableWidgetItem("✓" if new_is_hex else ""))
            self._save_presets_from_table()

    def _delete_preset(self):
        """删除预设"""
        row = self.presets_table.currentRow()
        if row >= 0:
            self.presets_table.removeRow(row)
            self._save_presets_from_table()

    def _send_preset(self, index):
        """双击发送预设"""
        self._send_selected_preset()

    def _send_selected_preset(self):
        """发送选中的预设指令"""
        row = self.presets_table.currentRow()
        if row < 0:
            return
        if not self.serial_manager.is_connected:
            QMessageBox.warning(
                self, self.i18n.tr("title_warning"), self.i18n.tr("msg_not_connected")
            )
            return

        data_item = self.presets_table.item(row, 1)
        hex_item = self.presets_table.item(row, 2)
        data_text = data_item.text() if data_item else ""
        is_hex = (hex_item.text() == "✓") if hex_item else False

        fmt = DataFormat.HEX if is_hex else DataFormat.ASCII
        if self.serial_manager.send_text(data_text, fmt):
            payload = bytes.fromhex(data_text) if is_hex else data_text.encode("utf-8")
            self.recorder.record(payload, "TX")
            self.exporter.add_record(datetime.now().isoformat(), "TX", "Raw", payload, {})
            self.sent_bytes += len(payload)
            self.display_received_data(payload, prefix="[TX]")

    # ─── 日志设置 ────────────────────────────────────────────

    def _show_log_settings(self):
        """显示日志设置对话框"""
        dialog = LogSettingsDialog(self, self.log_writer.config, i18n=self.i18n)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            new_config = dialog.get_config()
            self.log_writer.close()
            self.log_writer = RotatingLogWriter(new_config)

            if new_config.enabled:
                self.log_label.setText(self.i18n.tr("status_log_on", new_config.log_dir))
                self.log_label.setStyleSheet("color: green;")
            else:
                self.log_label.setText(self.i18n.tr("status_log_off"))
                self.log_label.setStyleSheet("color: gray;")

    # ─── 多串口回调 ──────────────────────────────────────────

    def _on_multi_data_received(self, slot_name: str, data: bytes):
        """多串口数据接收回调"""
        self.compare_panel.append_data(slot_name, data, self.hex_receive_check.isChecked())

    # ─── 协议插件 ────────────────────────────────────────────

    def _on_protocol_changed(self, protocol_name: str):
        """协议选择变化"""
        if protocol_name == self.i18n.tr("auto_detect"):
            self.stream_parser.set_protocol(None)
        else:
            self.stream_parser.set_protocol(protocol_name)
        # 重解析缓冲里已收到但尚未定界的数据：换协议/重载模板后立即生效，无需重发
        self._parse_protocol_data(b"")

    def _parse_protocol_data(self, data: bytes):
        """解析协议数据"""
        frames = self.stream_parser.feed(data)
        self.chart.feed_fields(frames)
        for frame in frames:
            self._add_protocol_frame(frame)

    def _add_protocol_frame(self, frame):
        """添加协议帧到表格：每个字段一行"""
        self.exporter.add_from_parsed_frame(frame)
        raw_hex = " ".join(f"{b:02X}" for b in frame.raw_data[:20])
        if len(frame.raw_data) > 20:
            raw_hex += "..."

        fields = frame.fields or {"-": "-"}
        for index, (key, value) in enumerate(fields.items()):
            row = self.protocol_table.rowCount()
            self.protocol_table.insertRow(row)

            self.protocol_table.setItem(row, 0, QTableWidgetItem(frame.timestamp))
            self.protocol_table.setItem(row, 1, QTableWidgetItem(frame.protocol))
            self.protocol_table.setItem(row, 2, QTableWidgetItem(str(key)))
            self.protocol_table.setItem(row, 3, QTableWidgetItem(str(value)))
            # 同一帧的原始数据只在一行显示，避免多字段时重复刷屏
            self.protocol_table.setItem(row, 4, QTableWidgetItem(raw_hex if index == 0 else ""))

    def _clear_protocol_table(self):
        """清空协议表格"""
        self.protocol_table.setRowCount(0)
        self.stream_parser.clear()

    def _show_template_dialog(self):
        """显示模板管理对话框"""
        dialog = ProtocolTemplateDialog(
            self, self.protocol_registry.template_manager, i18n=self.i18n
        )
        dialog.exec()
        # 重新加载模板解析器（保存/删除后注册表需同步），再刷新协议列表
        self.protocol_registry.reload_templates()
        self.protocol_combo.clear()
        self.protocol_combo.addItems(
            [self.i18n.tr("auto_detect")] + self.protocol_registry.list_protocols()
        )

    # ─── 多串口管理器对话框 ──────────────────────────────────

    def _save_recording(self):
        self.replay_panel.save_recording()

    def _show_multi_port_manager(self):
        """显示多串口管理器对话框"""
        dialog = MultiPortManagerDialog(self, self.multi_manager, i18n=self.i18n)
        dialog.exec()

    # ─── 连接状态 ────────────────────────────────────────────

    @pyqtSlot(str)
    def on_serial_error(self, error_msg: str):
        """串口错误回调"""
        QMessageBox.critical(self, self.i18n.tr("title_serial_error"), error_msg)

    @pyqtSlot(bool)
    def on_connection_changed(self, connected: bool):
        """连接状态变化回调"""
        tr = self.i18n.tr
        if connected:
            self.connect_btn.setText(tr("btn_disconnect"))
            self.connect_btn.setChecked(True)
            config = self.serial_manager.config
            port = config.port if config else "?"
            self.connection_label.setText(tr("status_connected", port))
            self.connection_label.setStyleSheet("color: green;")
            self.set_controls_enabled(False)
        else:
            self.connect_btn.setText(tr("btn_connect"))
            self.connect_btn.setChecked(False)
            self.connection_label.setText(tr("status_disconnected"))
            self.connection_label.setStyleSheet("color: red;")
            self.set_controls_enabled(True)
            # 停止自动发送
            self.auto_send_check.setChecked(False)
            self.auto_send_timer.stop()

    def set_controls_enabled(self, enabled: bool):
        """启用/禁用串口配置控件"""
        self.port_combo.setEnabled(enabled)
        self.baudrate_combo.setEnabled(enabled)
        self.databits_combo.setEnabled(enabled)
        self.stopbits_combo.setEnabled(enabled)
        self.parity_combo.setEnabled(enabled)
        self.refresh_btn.setEnabled(enabled)

    # ─── 状态栏 ──────────────────────────────────────────────

    def update_status(self):
        """更新状态栏"""
        self.rx_label.setText(self.i18n.tr("rx_bytes", self.received_bytes))
        self.tx_label.setText(self.i18n.tr("tx_bytes", self.sent_bytes))

    # ─── 配置管理 ────────────────────────────────────────────

    def load_config_to_ui(self):
        """从配置加载到 UI"""
        cfg = self.app_config
        self.baudrate_combo.setCurrentText(str(cfg.baudrate))
        self.hex_receive_check.setChecked(cfg.hex_receive)
        self.hex_send_check.setChecked(cfg.hex_send)
        self.timestamp_check.setChecked(cfg.show_timestamp)
        self.auto_scroll_check.setChecked(cfg.auto_scroll)
        self.newline_check.setChecked(cfg.send_newline)
        self.auto_send_interval.setText(str(cfg.auto_send_interval))
        self.encoding_combo.setCurrentText(
            "GBK" if cfg.receive_encoding.upper() == "GBK" else "UTF-8"
        )
        self.line_ending_combo.setCurrentIndex(
            {"CRLF": 1, "CR": 2, "NONE": 3}.get(cfg.line_ending.upper(), 0)
        )

    def save_config(self):
        """保存当前配置"""
        cfg = self.app_config
        cfg.baudrate = int(self.baudrate_combo.currentText())
        cfg.data_bits = int(self.databits_combo.currentText())
        cfg.stop_bits = float(self.stopbits_combo.currentText())
        cfg.parity = self.parity_combo.currentText()
        cfg.hex_receive = self.hex_receive_check.isChecked()
        cfg.hex_send = self.hex_send_check.isChecked()
        cfg.show_timestamp = self.timestamp_check.isChecked()
        cfg.auto_scroll = self.auto_scroll_check.isChecked()
        cfg.send_newline = self.newline_check.isChecked()
        cfg.receive_encoding = self.encoding_combo.currentText()
        cfg.line_ending = ["LF", "CRLF", "CR", "NONE"][self.line_ending_combo.currentIndex()]
        try:
            cfg.auto_send_interval = int(self.auto_send_interval.text())
        except ValueError:
            pass

        # 窗口位置
        geo = self.geometry()
        cfg.window_x = geo.x()
        cfg.window_y = geo.y()
        cfg.window_w = geo.width()
        cfg.window_h = geo.height()

        # 波形图现场
        cfg.chart_max_points = self.chart.points_spin.value()
        cfg.chart_collect = self.chart.is_collect_enabled()
        cfg.chart_x_axis = self.chart.x_axis_mode()
        cfg.chart_channels = self.chart.channel_specs()

        self.config_mgr.save(cfg)
        self.status_bar.showMessage(self.i18n.tr("msg_config_saved"), 2000)

    # ─── 其他 ────────────────────────────────────────────────

    def clear_receive(self):
        """清空接收区"""
        self.receive_text.clear()
        self.pending_display.clear()
        self.exporter.clear()
        self.chart.clear()
        self.modbus_response_panel.clear()
        self.received_bytes = 0

    def clear_display(self):
        """清空显示"""
        self.clear_receive()
        self.sent_bytes = 0

    def export_log(self):
        """导出日志"""
        from PyQt6.QtWidgets import QFileDialog

        filename, selected = QFileDialog.getSaveFileName(
            self,
            self.i18n.tr("menu_export").replace("(&E)", ""),
            "",
            "CSV Files (*.csv);;JSON Files (*.json);;Text Files (*.txt)",
        )
        if not filename:
            return
        if selected.startswith("CSV"):
            success = self.exporter.export_csv(filename)
        elif selected.startswith("JSON"):
            success = self.exporter.export_json(filename)
        else:
            with open(filename, "w", encoding="utf-8") as f:
                f.write(self.receive_text.toPlainText())
            success = True
        if success:
            QMessageBox.information(
                self, self.i18n.tr("title_success"), self.i18n.tr("msg_export_success", filename)
            )
        else:
            QMessageBox.warning(
                self, self.i18n.tr("title_warning"), self.i18n.tr("msg_no_export_data")
            )

    def show_about(self):
        """显示关于对话框"""
        QMessageBox.about(self, self.i18n.tr("about_title"), self.i18n.tr("about_text"))

    def closeEvent(self, a0: QCloseEvent | None) -> None:  # noqa: N803 - 名称需匹配 Qt 桩
        """窗口关闭事件"""
        # 断开连接
        if self.serial_manager.is_connected:
            self.serial_manager.disconnect()
        self.multi_manager.disconnect_all()

        # 停止定时器
        self.auto_send_timer.stop()
        self.replay_panel.stop()

        # 关闭日志
        self.log_writer.close()

        # 保存配置
        self.save_config()
        if a0 is not None:
            a0.accept()

    def _apply_theme(self):
        """调色板与 QSS 成套应用，避免 OS 亮/暗模式从缝隙漏进来"""
        self.setPalette(self.theme_mgr.build_palette())
        self.setStyleSheet(self.theme_mgr.generate_stylesheet())

    def _select_theme(self, mode: ThemeMode):
        """切换主题：即时生效、更新菜单勾选并持久化"""
        self.theme_mgr.set_mode(mode)
        for m, action in self._theme_actions.items():
            action.setChecked(m == mode)
        self._apply_theme()
        self.app_config.theme = mode.value
        self.config_mgr.save(self.app_config)

    def _select_language(self, language: Language):
        """切换语言：即时生效、级联刷新各面板文案并持久化"""
        self.i18n.set_language(language)
        for lang, action in self._language_actions.items():
            action.setChecked(lang == language)
        self.retranslate_ui()
        self.app_config.language = language.value
        self.config_mgr.save(self.app_config)


def main():
    """应用入口"""
    from PyQt6.QtWidgets import QApplication

    app = QApplication(sys.argv)
    app.setApplicationName("Serial Toolbox")

    window = SerialToolboxMainWindow()
    window.show()

    sys.exit(app.exec())


if __name__ == "__main__":
    main()
