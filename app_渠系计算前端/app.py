# -*- coding: utf-8 -*-
"""
渠系建筑物水力计算系统 —— 主入口

侧边导航 + 面板切换框架
支持模块：明渠设计、渡槽设计、隧洞设计、暗涵设计、倒虹吸设计、有压管道设计、推求水面线、泄水渠与陡坡
"""

import os

# Direct module launches must install the same import guards as bootstrap.run.
from app_渠系计算前端.runtime_platform import ensure_safe_windows_platform_queries
from app_渠系计算前端.qfluentwidgets_compat import ensure_qfluentwidgets_compat
ensure_safe_windows_platform_queries()
ensure_qfluentwidgets_compat()

from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QLabel, QFrame, QStackedWidget, QSizePolicy, QMenu, QProgressBar, QPushButton, QToolButton
)
from PySide6.QtCore import Qt, QSize, QTimer, QSettings, QEventLoop
from PySide6.QtGui import QIcon, QAction

from qfluentwidgets import (
    PushButton, FluentIcon, Theme
)

from app_渠系计算前端.panel_registry import PanelDescriptor, PanelRegistry
from app_渠系计算前端.navigation_icons import module_icon
from version import APP_VERSION
from app_渠系计算前端.styles import (
    P, BD, T1, T2, NAV_STYLE
)
from app_渠系计算前端.report_meta import ProjectSettingsDialog
from app_渠系计算前端.project_manager import ProjectManager
from app_渠系计算前端.startup_context import StartupContext
from app_渠系计算前端.debug_utils import debug_print
from app_渠系计算前端.bootstrap import _resolve_app_icon_path

_MODULE_TOOLTIPS = {
    "open_channel": "梯形/矩形/圆形明渠",
    "aqueduct": "U形/矩形渡槽",
    "tunnel": "圆形/圆拱直墙/马蹄形",
    "culvert": "矩形/圆拱直墙型暗涵",
    "earthwork": "土石方、衬砌结构与建筑物工程量计算",
    "siphon": "倒虹吸管水力计算",
    "pressure_pipe": "有压管道水力计算",
    "water_profile": "断面批量计算 + 水面线推求",
    "spillway_steep_chute": "泄水渠与陡坡水力计算",
}


def _startup_trace(message: str):
    """在显式启用时输出主窗口装配阶段。"""
    if os.environ.get("CANAL_STARTUP_TRACE", "").strip() == "1":
        print(f"[StartupTrace] {message}", flush=True)


def _create_open_channel_panel():
    from app_渠系计算前端.open_channel.panel import OpenChannelPanel

    return OpenChannelPanel()


def _create_aqueduct_panel():
    from app_渠系计算前端.aqueduct.panel import AqueductPanel

    return AqueductPanel()


def _create_tunnel_panel():
    from app_渠系计算前端.tunnel.panel import TunnelPanel

    return TunnelPanel()


def _create_culvert_panel():
    from app_渠系计算前端.culvert.panel import CulvertPanel

    return CulvertPanel()


def _create_siphon_panel(*, siphon_manager):
    from app_渠系计算前端.siphon.panel import SiphonPanel

    return SiphonPanel(
        siphon_manager=siphon_manager,
        siphon_name="单倒虹吸",
        # 主窗口的工程状态由 ProjectManager 恢复，避免延迟自动存档覆盖刚打开的工程。
        disable_autosave_load=True,
    )


def _create_pressure_pipe_panel():
    from app_渠系计算前端.pressure_pipe.panel import PressurePipePanel

    return PressurePipePanel()


def _create_water_profile_panel(*, siphon_manager, pressure_pipe_manager):
    from app_渠系计算前端.water_profile.panel import WaterProfilePanel

    return WaterProfilePanel(
        siphon_manager=siphon_manager,
        pressure_pipe_manager=pressure_pipe_manager,
    )


def _create_spillway_steep_chute_panel():
    from app_渠系计算前端.spillway_steep_chute import SpillwaySteepChutePanel

    return SpillwaySteepChutePanel()


def _create_earthwork_panel(*, project_provider, session_provider, project_file_opener=None):
    from app_渠系计算前端.earthwork.workbench_panel import SectionWorkbenchPanel

    return SectionWorkbenchPanel(
        project_provider=project_provider,
        session_provider=session_provider,
        project_file_opener=project_file_opener,
    )


class NavButton(QToolButton):
    """侧边导航按钮（选中态高亮）"""

    def __init__(self, text, key, parent=None):
        super().__init__(parent)
        self.setText(text)
        self.setAccessibleName(text)
        self._icons = {selected: module_icon(key, color)
                       for selected, color in ((True, "white"), (False, "#33465B"))}
        self._collapsed = False
        self.setCheckable(True)
        self.setAutoExclusive(True)
        self.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.setIconSize(QSize(18, 18))
        self._selected = False
        self.setFixedHeight(42)
        self.setCursor(Qt.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self._update_style()

    def set_selected(self, selected: bool):
        self._selected = selected
        self.setChecked(selected)
        self._update_style()

    def set_collapsed(self, collapsed):
        self._collapsed = collapsed
        self.setToolButtonStyle(Qt.ToolButtonIconOnly if collapsed else Qt.ToolButtonTextBesideIcon)
        self._update_style()

    def _update_style(self):
        icon = self._icons[self._selected]
        if icon.isNull():
            icon = FluentIcon.APPLICATION.icon(Theme.DARK if self._selected else Theme.LIGHT)
        self.setIcon(icon)
        self.setStyleSheet(f"""
            QToolButton {{
                background: {P if self._selected else 'transparent'};
                color: {'white' if self._selected else T1};
                border: none; border-radius: 6px;
                font-size: 13px; font-weight: {'bold' if self._selected else 'normal'};
                text-align: {'center' if self._collapsed else 'left'};
                padding: 0 {0 if self._collapsed else 16}px;
            }}
            QToolButton:hover {{ background: {'#1565C0' if self._selected else '#EBF3FC'}; }}
            QToolButton:focus {{ border: 1px solid #90CAF9; }}
        """)


# ============================================================
# 主窗口
# ============================================================
class MainWindow(QMainWindow):
    """渠系建筑物水力计算系统 —— 主窗口"""

    def __init__(self, startup_context: StartupContext, *, defer_initial_panel=False):
        super().__init__()
        self.startup_context = startup_context
        self._base_title = f"渠系建筑物水力计算系统 V{APP_VERSION}"
        self.setWindowTitle(self._base_title)
        self._cached_update_info = None
        self._silent_checker = None
        self._close_pending = False
        self._update_prompt_shown = False
        self._pending_force_full_package_once = False
        self._nav_buttons = []

        self._init_runtime_services()
        _startup_trace("runtime_services_ready")
        self._panel_registry = self._build_panel_registry()
        self._panel_stack_indexes = {}
        self._panel_placeholders = {}
        self._panel_registry.instance_created.connect(self._mount_panel)
        _startup_trace("panel_registry_ready")

        # ---- 根据屏幕分辨率自适应窗口尺寸 ----
        screen = QApplication.primaryScreen()
        if screen:
            avail = screen.availableGeometry()
            sw, sh = avail.width(), avail.height()
            # 最小尺寸：不超过可用屏幕的 85%
            min_w = min(1200, int(sw * 0.85))
            min_h = min(800, int(sh * 0.85))
            # 初始尺寸：不超过可用屏幕的 92%
            init_w = min(1400, int(sw * 0.92))
            init_h = min(900, int(sh * 0.90))
        else:
            min_w, min_h = 1200, 800
            init_w, init_h = 1400, 900
        self.setMinimumSize(min_w, min_h)
        self.resize(init_w, init_h)

        # 图标路径
        _res_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "resources")
        self._ico_logo_path = os.path.join(_res_dir, "logo.ico")
        self._png_logo_path = os.path.join(_res_dir, "logo.png")
        self._svg_logo_path = os.path.join(_res_dir, "logo.svg")

        # 设置窗口图标，保持与 QApplication 和任务栏图标一致。
        _icon_src = _resolve_app_icon_path()
        if _icon_src:
            self.setWindowIcon(QIcon(_icon_src))

        self._init_ui()
        _startup_trace("main_ui_ready")

        # ---- 项目管理器初始化 ----
        self._init_project_manager()
        _startup_trace("project_manager_ready")
        self._update_recent_menu()
        _startup_trace("recent_menu_ready")

        # ---- 快捷键绑定 ----
        self._init_shortcuts()
        _startup_trace("shortcuts_ready")

        # 默认选中第一个
        if not defer_initial_panel:
            self._switch_to(0)
        self.statusBar().showMessage(f"就绪 | 渠系建筑物水力计算系统 V{APP_VERSION}")

        _startup_trace("main_window_constructor_ready")

    def __getattr__(self, name):
        panel_registry = self.__dict__.get("_panel_registry")
        if panel_registry is not None:
            panel = panel_registry.get_by_attr_name(name)
            if panel is not None:
                return panel
        raise AttributeError(f"{type(self).__name__!s} has no attribute {name!r}")

    def _init_runtime_services(self):
        from 推求水面线.managers.siphon_manager import SiphonManager
        from 推求水面线.managers.pressure_pipe_manager import PressurePipeManager

        # 主工程数据只通过 ProjectCodec 导入，启动时不读取全局历史旁文件。
        self.siphon_manager = SiphonManager(load_existing=False)
        self.pressure_pipe_manager = PressurePipeManager(load_existing=False)

    def _build_panel_registry(self) -> PanelRegistry:
        descriptors = [
            PanelDescriptor(
                key="open_channel",
                title="明渠设计",
                nav_order=0,
                attr_name="open_channel_panel",
                factory=_create_open_channel_panel,
                project_slot="open_channel_panel",
            ),
            PanelDescriptor(
                key="aqueduct",
                title="渡槽设计",
                nav_order=1,
                attr_name="aqueduct_panel",
                factory=_create_aqueduct_panel,
                project_slot="aqueduct_panel",
            ),
            PanelDescriptor(
                key="tunnel",
                title="隧洞设计",
                nav_order=2,
                attr_name="tunnel_panel",
                factory=_create_tunnel_panel,
                project_slot="tunnel_panel",
            ),
            PanelDescriptor(
                key="culvert",
                title="暗涵设计",
                nav_order=3,
                attr_name="culvert_panel",
                factory=_create_culvert_panel,
                project_slot="culvert_panel",
            ),
            PanelDescriptor(
                key="siphon",
                title="倒虹吸设计",
                nav_order=4,
                attr_name="siphon_panel",
                factory=lambda: _create_siphon_panel(siphon_manager=self.siphon_manager),
                project_slot="siphon_panel",
            ),
            PanelDescriptor(
                key="pressure_pipe",
                title="有压管道设计",
                nav_order=5,
                attr_name="pressure_pipe_panel",
                factory=_create_pressure_pipe_panel,
                project_slot="pressure_pipe_panel",
            ),
            PanelDescriptor(
                key="water_profile",
                title="推求水面线",
                nav_order=6,
                attr_name="water_profile_panel",
                factory=lambda: _create_water_profile_panel(
                    siphon_manager=self.siphon_manager,
                    pressure_pipe_manager=self.pressure_pipe_manager,
                ),
                project_slot="water_profile_panel",
            ),
            PanelDescriptor(
                key="spillway_steep_chute",
                title="泄水渠与陡坡",
                nav_order=7,
                attr_name="spillway_steep_chute_panel",
                factory=_create_spillway_steep_chute_panel,
                project_slot="spillway_steep_chute_panel",
            ),
            PanelDescriptor(
                key="earthwork",
                title="工程量计算",
                nav_order=8,
                attr_name="earthwork_panel",
                factory=lambda: _create_earthwork_panel(
                    project_provider=lambda: self.project_manager.collect_earthwork_source(),
                    session_provider=lambda: self.project_manager.session,
                    project_file_opener=self.project_manager.open_loaded_project,
                ),
                project_slot="earthwork_panel",
            ),
        ]
        return PanelRegistry(descriptors, self)

    def _init_ui(self):
        central = QWidget()
        self.setCentralWidget(central)
        main_lay = QHBoxLayout(central)
        main_lay.setContentsMargins(0, 0, 0, 0)
        main_lay.setSpacing(0)

        # ---- 左侧导航栏 ----
        nav_panel = QFrame()
        nav_panel.setObjectName("navPanel")
        self._nav_panel = nav_panel
        self._nav_settings = QSettings("ShuiFa", "QuxiDesign")
        nav_panel.setStyleSheet(NAV_STYLE)
        nav_lay = QVBoxLayout(nav_panel)
        nav_lay.setContentsMargins(10, 10, 10, 10)
        nav_lay.setSpacing(4)

        # 标题区域（Apple Pro 风格）
        brand_card = QFrame()
        brand_card.setObjectName("navBrandCard")
        brand_lay = QHBoxLayout(brand_card)
        brand_lay.setSpacing(5)

        logo_lbl = QLabel()
        logo_lbl.setObjectName("navBrandLogo")
        logo_lbl.setFixedSize(32, 32)
        logo_lbl.setAlignment(Qt.AlignCenter)
        # 优先加载共享新 Logo，避免回退到旧模块图标。
        _logo_src = next(
            (
                path for path in (
                    self._svg_logo_path,
                    self._png_logo_path,
                    self._ico_logo_path,
                    _resolve_app_icon_path(),
                )
                if path and os.path.exists(path)
            ),
            "",
        )
        if os.path.exists(_logo_src):
            logo_pix = QIcon(_logo_src).pixmap(QSize(28, 28))
            logo_lbl.setPixmap(logo_pix)
        brand_lay.addWidget(logo_lbl, 0, Qt.AlignVCenter)
        brand_info = QWidget()
        brand_text = QVBoxLayout(brand_info)
        brand_text.setContentsMargins(0, 0, 0, 0)
        brand_text.setSpacing(1)
        brand_lay.addWidget(brand_info, 1)
        self.nav_toggle = QToolButton()
        self.nav_toggle.setAutoRaise(True)
        self.nav_toggle.setFixedSize(24, 26)
        self.nav_toggle.setCursor(Qt.PointingHandCursor)
        brand_lay.addWidget(self.nav_toggle, 0, Qt.AlignCenter)

        title_lbl = QLabel("渠系建筑物")
        title_lbl.setObjectName("navTitle")
        brand_text.addWidget(title_lbl)

        subtitle_lbl = QLabel("水力计算系统")
        subtitle_lbl.setObjectName("navSubtitle")
        brand_text.addWidget(subtitle_lbl)

        ver_lbl = QLabel(f"V{APP_VERSION}")
        ver_lbl.setObjectName("navVersion")
        brand_text.addWidget(ver_lbl)

        nav_lay.addWidget(brand_card)
        nav_lay.addSpacing(8)

        # 分割线
        sep = QFrame()
        sep.setFrameShape(QFrame.HLine)
        sep.setStyleSheet(f"color:{BD};")
        nav_lay.addWidget(sep)
        nav_lay.addSpacing(6)

        # 导航按钮
        for idx, descriptor in enumerate(self._panel_registry.descriptors):
            btn = NavButton(descriptor.title, descriptor.key)
            details = _MODULE_TOOLTIPS.get(descriptor.key)
            btn.setToolTip(f"{descriptor.title}\n{details}" if details else descriptor.title)
            btn.clicked.connect(lambda checked, i=idx: self._switch_to(i))
            nav_lay.addWidget(btn)
            self._nav_buttons.append(btn)

        nav_lay.addStretch()

        # ---- 项目管理按钮（下拉菜单）----
        sep_proj = QFrame()
        sep_proj.setFrameShape(QFrame.HLine)
        sep_proj.setStyleSheet(f"color:{BD};")
        nav_lay.addWidget(sep_proj)
        nav_lay.addSpacing(4)

        self.btn_project = QPushButton(FluentIcon.FOLDER.icon(Theme.LIGHT), "项目管理 ▾")
        self.btn_project.setToolTip("项目文件：新建/打开/保存整个工程")
        self.btn_project.setFixedHeight(36)
        self.btn_project.setStyleSheet(f"""
            QPushButton {{
                background: #E3F2FD; color: {P};
                border: 1px solid #90CAF9; border-radius: 6px;
                font-size: 12px; font-weight: bold;
                text-align: center; padding: 0 8px;
            }}
            QPushButton:hover {{ background: #BBDEFB; }}
            QPushButton::menu-indicator {{ width: 0px; }}
        """)

        # 创建下拉菜单
        self.project_menu = QMenu(self)
        self.project_menu.setStyleSheet(f"""
            QMenu {{
                background: white;
                border: 1px solid #E0E0E0;
                border-radius: 6px;
                padding: 4px;
            }}
            QMenu::item {{
                padding: 8px 24px;
                border-radius: 4px;
            }}
            QMenu::item:selected {{
                background: #E3F2FD;
                color: {P};
            }}
            QMenu::separator {{
                height: 1px;
                background: #E0E0E0;
                margin: 4px 8px;
            }}
        """)

        self.act_new = QAction("📄 新建项目", self)
        self.act_new.setShortcut("Ctrl+N")
        self.act_open = QAction("📂 打开项目...", self)
        self.act_open.setShortcut("Ctrl+O")
        self.act_save = QAction("💾 保存项目", self)
        self.act_save.setShortcut("Ctrl+S")
        self.act_save_as = QAction("📥 另存为...", self)
        self.act_save_as.setShortcut("Ctrl+Shift+S")

        self.project_menu.addAction(self.act_new)
        self.project_menu.addAction(self.act_open)
        self.project_menu.addAction("恢复自动备份…", lambda: self.project_manager.recover_backup())
        self.project_menu.addSeparator()
        self.project_menu.addAction(self.act_save)
        self.project_menu.addAction(self.act_save_as)
        self.project_menu.addSeparator()

        # 最近项目子菜单
        self.recent_menu = self.project_menu.addMenu("📋 最近项目")
        # 注：_update_recent_menu() 延迟到 _init_project_manager() 之后调用

        self.btn_project.setMenu(self.project_menu)
        self.btn_save = QPushButton(FluentIcon.SAVE.icon(Theme.LIGHT), "保存")
        self.btn_save.setToolTip("保存项目（Ctrl+S）")
        self.btn_save.clicked.connect(self.act_save.trigger)
        nav_lay.addWidget(self.btn_save)
        nav_lay.addWidget(self.btn_project)
        nav_lay.addSpacing(4)

        # 项目设置按钮
        sep2 = QFrame()
        sep2.setFrameShape(QFrame.HLine)
        sep2.setStyleSheet(f"color:{BD};")
        nav_lay.addWidget(sep2)
        nav_lay.addSpacing(4)
        btn_proj_settings = QPushButton(FluentIcon.SETTING.icon(Theme.LIGHT), "计算书信息")
        btn_proj_settings.setToolTip("设置工程名称、人员、基本资料等计算书信息")
        btn_proj_settings.setFixedHeight(36)
        btn_proj_settings.clicked.connect(self._open_project_settings)
        btn_proj_settings.setStyleSheet(f"""
            QPushButton {{
                background: #E8F4FD; color: {P};
                border: 1px solid #B3D7F0; border-radius: 6px;
                font-size: 12px; font-weight: bold;
                text-align: center; padding: 0 8px;
            }}
            QPushButton:hover {{ background: #CCE8FA; }}
        """)
        nav_lay.addWidget(btn_proj_settings)
        nav_lay.addSpacing(4)

        # 检查更新按钮
        btn_update = QPushButton(FluentIcon.SYNC.icon(Theme.LIGHT), "检查更新")
        self.btn_update = btn_update
        btn_update.setToolTip("检查是否有新版本可用")
        btn_update.setFixedHeight(36)
        btn_update.clicked.connect(self._open_update_dialog)
        btn_update.setStyleSheet(f"""
            QPushButton {{
                background: #F6F8FA; color: #53667A;
                border: 1px solid #DEE5EA; border-radius: 6px;
                font-size: 12px; font-weight: bold;
                text-align: center; padding: 0 8px;
            }}
            QPushButton:hover {{ background: #E8EEF2; }}
        """)
        nav_lay.addWidget(btn_update)
        nav_lay.addSpacing(4)

        # 版权信息
        author_lbl = QLabel("四川水发设计公司\n工程设计院\n© All Rights Reserved")
        author_lbl.setStyleSheet(f"font-size:11px;color:{T2};padding:6px 4px;")
        author_lbl.setAlignment(Qt.AlignCenter)
        nav_lay.addWidget(author_lbl)

        self._nav_brand_widgets = (logo_lbl, brand_info, author_lbl)
        self._nav_brand_layout = brand_lay
        self._nav_utility_buttons = [(btn, btn.text()) for btn in
                                     (self.btn_save, self.btn_project, btn_proj_settings, btn_update)]
        self.nav_toggle.clicked.connect(self._toggle_navigation)
        self._set_navigation_collapsed(self._nav_settings.value("ui/navigationCollapsed", False, type=bool))
        main_lay.addWidget(nav_panel)

        # ---- 右侧内容区 ----
        self.stack = QStackedWidget()
        main_lay.addWidget(self.stack, 1)

        # 启动时只创建首屏模块，其余模块保留稳定占位并在首次访问时装配。
        descriptors = self._panel_registry.descriptors
        for index, descriptor in enumerate(descriptors):
            placeholder = QWidget()
            placeholder.setObjectName(f"panelPlaceholder_{descriptor.key}")
            self._panel_stack_indexes[descriptor.key] = index
            self._panel_placeholders[descriptor.key] = placeholder
            self.stack.addWidget(placeholder)

    def _toggle_navigation(self):
        self._set_navigation_collapsed(not self._nav_collapsed)
        if getattr(self, "_navigation_before_earthwork", None) is None:
            self._nav_settings.setValue("ui/navigationCollapsed", self._nav_collapsed)

    def _set_navigation_collapsed(self, collapsed):
        self._nav_collapsed = collapsed
        self._nav_panel.setFixedWidth(56 if collapsed else 180)
        side = 5 if collapsed else 10
        self._nav_panel.layout().setContentsMargins(side, 10, side, 10)
        padding = (3, 4, 3, 4) if collapsed else (7, 8, 5, 8)
        self._nav_brand_layout.setContentsMargins(*padding)
        for widget in self._nav_brand_widgets:
            widget.setVisible(not collapsed)
        for button in self._nav_buttons:
            button.set_collapsed(collapsed)
        for button, title in self._nav_utility_buttons:
            button.setText("" if collapsed else (button.property("currentLabel") or title))
            button.setAccessibleName(title)
        action = "展开主导航" if collapsed else "收起主导航"
        self.nav_toggle.setIcon((FluentIcon.PAGE_RIGHT if collapsed else FluentIcon.PAGE_LEFT).icon())
        self.nav_toggle.setToolTip(action)
        self.nav_toggle.setAccessibleName(action)

    def _mount_panel(self, key: str, panel: QWidget):
        """把首次创建的面板放入对应的固定栈位。"""
        index = self._panel_stack_indexes.get(key)
        descriptor = self._panel_registry.descriptor_for_key(key)
        if index is None or descriptor is None:
            return

        current = self.stack.widget(index)
        if current is not panel:
            if current is not None:
                self.stack.removeWidget(current)
                if current is self._panel_placeholders.get(key):
                    current.deleteLater()
            self.stack.insertWidget(index, panel)
        setattr(self, descriptor.attr_name, panel)
        if key == "water_profile" and hasattr(panel, "earthwork_requested"):
            panel.earthwork_requested.connect(self._open_earthwork_from_water_profile)

    # ----------------------------------------------------------------
    # 项目管理
    # ----------------------------------------------------------------
    def _init_project_manager(self):
        """初始化项目管理器"""
        self.project_manager = ProjectManager(self)
        self.project_manager.bind_runtime(
            self._panel_registry,
            services={
                "siphon_manager": self.siphon_manager,
                "pressure_pipe_manager": self.pressure_pipe_manager,
            },
        )

        # 连接信号
        self.project_manager.project_changed.connect(self._on_project_changed)
        self.project_manager.dirty_changed.connect(self._on_dirty_changed)
        self.project_manager.status_message.connect(self._on_status_message)
        self._init_project_open_feedback()

        # 连接菜单动作
        self.act_new.triggered.connect(self.project_manager.new_project)
        self.act_open.triggered.connect(lambda: self.project_manager.open_project_async())
        self.act_save.triggered.connect(self.project_manager.save_project)
        self.act_save_as.triggered.connect(self.project_manager.save_as_project)

        # 启动自动保存
        self.project_manager.start_auto_save()

    def _init_project_open_feedback(self):
        self._project_open_feedback = QWidget(self)
        layout = QHBoxLayout(self._project_open_feedback)
        layout.setContentsMargins(4, 0, 4, 0)
        self._project_open_label = QLabel()
        self._project_open_label.setTextFormat(Qt.PlainText)
        layout.addWidget(self._project_open_label)
        progress = QProgressBar()
        progress.setRange(0, 0)
        progress.setTextVisible(False)
        progress.setFixedWidth(72)
        layout.addWidget(progress)
        self._project_open_cancel = PushButton("取消打开")
        self._project_open_cancel.clicked.connect(self.project_manager.cancel_project_open)
        layout.addWidget(self._project_open_cancel)
        self.statusBar().addPermanentWidget(self._project_open_feedback, 1)
        self._project_open_feedback.hide()
        self.project_manager.project_open_progress.connect(self._update_project_open_feedback)

    def _update_project_open_feedback(self, message, cancellable):
        self._project_open_label.setText(message)
        self._project_open_cancel.setEnabled(cancellable)
        self._project_open_feedback.setVisible(bool(message))
        if message and not cancellable:
            self._project_open_feedback.repaint()

    def _init_shortcuts(self):
        """菜单与快捷键共用动作，弹出菜单关闭时仍由主窗口接收。"""
        self.addActions([
            self.act_new, self.act_open, self.act_save, self.act_save_as,
        ])

    def _on_project_changed(self, path: str):
        """项目路径变化时更新窗口标题"""
        self._update_window_title()
        self._update_recent_menu()

    def _on_dirty_changed(self, is_dirty: bool):
        """脏状态变化时更新窗口标题"""
        text = "● 保存" if is_dirty else "保存"
        self.btn_save.setProperty("currentLabel", text)
        self.btn_save.setStyleSheet("color:#aa5700;" if is_dirty else "")
        self.btn_save.setText("" if self._nav_collapsed else text)
        self.btn_save.setToolTip("有未保存的修改（Ctrl+S）" if is_dirty else "保存项目（Ctrl+S）")
        self._update_window_title()

    def _on_status_message(self, message: str):
        """显示状态栏消息"""
        self.statusBar().showMessage(message, 5000)

    def _update_window_title(self):
        """更新窗口标题"""
        self.setWindowTitle(self.project_manager.get_window_title(self._base_title))

    def _update_recent_menu(self):
        """更新最近项目菜单"""
        self.recent_menu.clear()
        recent = self.project_manager.recent_projects

        if not recent:
            act_empty = self.recent_menu.addAction("(无最近项目)")
            act_empty.setEnabled(False)
        else:
            for path in recent:
                import os
                name = os.path.basename(path)
                act = self.recent_menu.addAction(name)
                act.setToolTip(path)
                act.triggered.connect(lambda checked, p=path: self.project_manager.open_project_async(p))

            self.recent_menu.addSeparator()
            act_clear = self.recent_menu.addAction("清空最近项目")
            act_clear.triggered.connect(self._clear_recent_and_update)

    def _clear_recent_and_update(self):
        """清空最近项目并更新菜单"""
        self.project_manager.clear_recent_projects()
        self._update_recent_menu()

    def _open_project_settings(self):
        dlg = ProjectSettingsDialog(self)
        dlg.exec()

    def prepare_update_prompt(self, *, force_full_package_once: bool = False):
        """Mark that this session should immediately open the update dialog."""
        self._update_prompt_shown = True
        self._pending_force_full_package_once = bool(force_full_package_once)

    # ---- 更新相关 ----
    def _open_update_dialog(self, force_full_package_once=None):
        """打开更新对话框，并支持本次强制走全量包。"""
        from app_渠系计算前端.update_dialog import UpdateDialog

        if force_full_package_once is None:
            force_full_package_once = self._pending_force_full_package_once
            self._pending_force_full_package_once = False
        cached = getattr(self, "_cached_update_info", None)
        dlg = UpdateDialog(
            self,
            auto_check=(cached is None),
            info=cached,
            force_full_package_once=bool(force_full_package_once),
        )
        dlg.exec()

    def start_silent_update_check(self):
        """启动时后台静默检查更新"""
        if not self.startup_context.update_checks_enabled:
            return
        self._cached_update_info = None
        from app_渠系计算前端.update_dialog import SilentUpdateChecker
        self._silent_checker = SilentUpdateChecker(self)
        self._silent_checker.update_available.connect(self._on_update_available)
        self._silent_checker.start()

    def finish_silent_update_check(self):
        """Wait for the one-shot check before Qt destroys its parent window."""
        if self._silent_checker is not None:
            self._silent_checker.wait()

    def _on_update_available(self, info):
        """静默检查发现新版本时，直接弹出更新对话框。"""
        self._cached_update_info = info
        if self._update_prompt_shown:
            return
        self._update_prompt_shown = True
        label = f"可更新 V{info.latest_version}"
        self.btn_update.setProperty("currentLabel", label)
        self.btn_update.setText("" if self._nav_collapsed else label)
        self.btn_update.setToolTip(label)
        self.btn_update.setStyleSheet("color:#1565c0; font-weight:bold;")
        if info.is_forced:
            QTimer.singleShot(500, self, self._open_update_dialog)

    def closeEvent(self, event):
        """关闭窗口前检查项目保存，保存倒虹吸面板状态"""
        _startup_trace("main_window_close_event")
        debug_print("[DEBUG] MainWindow closeEvent called")
        # 检查项目是否需要保存
        if hasattr(self, 'project_manager'):
            debug_print("[DEBUG] project_manager exists, calling check_save_on_close")
            self.project_manager.cancel_project_open()
            if not self._close_pending and not self.project_manager.check_save_on_close():
                debug_print("[DEBUG] User cancelled close, ignoring event")
                event.ignore()
                return
        else:
            debug_print("[DEBUG] No project_manager found")

        if hasattr(self, 'project_manager') and not self.project_manager.finish_background_tasks():
            self.statusBar().showMessage("正在结束后台任务，完成后将自动关闭。")
            if not self._close_pending:
                self._close_pending = True
                self.setEnabled(False)
            QTimer.singleShot(250, self, self.close)
            event.ignore()
            return

        debug_print("[DEBUG] Proceeding with close")
        self.hide()
        try:
            siphon_panel = self._panel_registry.get_existing("siphon")
            if siphon_panel is not None:
                siphon_panel._save_autosave()
        except Exception:
            pass
        try:
            import matplotlib.pyplot as plt
            plt.close('all')
        except Exception:
            pass
        super().closeEvent(event)
        if event.isAccepted():
            app = QApplication.instance()
            if app is not None:
                app.quit()

    def _open_earthwork_from_water_profile(self):
        index = next(i for i, descriptor in enumerate(self._panel_registry.descriptors) if descriptor.key == "earthwork")
        panel = self._panel_registry.get("earthwork")
        if panel.runner.isRunning():
            self.statusBar().showMessage("工程量计算任务正在运行，完成后可带入最新水面线成果。", 6000)
            return
        self._switch_to(index)
        if not panel.runner.isRunning():
            panel._guard(lambda: panel.import_current_project_async(notify=True))

    def _switch_to(self, index: int):
        """切换到指定模块"""
        if not 0 <= index < self.stack.count():
            return
        descriptors = self._panel_registry.descriptors
        if index < len(descriptors):
            key = descriptors[index].key
            loading = self._panel_registry.get_existing(key) is None
            if loading:
                for i, btn in enumerate(self._nav_buttons):
                    btn.set_selected(i == index)
                QApplication.setOverrideCursor(Qt.WaitCursor)
                QApplication.processEvents(QEventLoop.ExcludeUserInputEvents)
            try:
                panel = self._panel_registry.get(key)
            finally:
                if loading:
                    QApplication.restoreOverrideCursor()
            self.stack.setCurrentWidget(panel)
            if key == "earthwork":
                if getattr(self, "_navigation_before_earthwork", None) is None:
                    self._navigation_before_earthwork = self._nav_collapsed
                    self._set_navigation_collapsed(True)
                water = self._panel_registry.get_existing("water_profile")
                panel.check_upstream_design(water, lambda: self._switch_to(self._panel_stack_indexes["water_profile"]))
            elif getattr(self, "_navigation_before_earthwork", None) is not None:
                self._set_navigation_collapsed(self._navigation_before_earthwork)
                self._navigation_before_earthwork = None
        else:
            self.stack.setCurrentIndex(index)
        for i, btn in enumerate(self._nav_buttons):
            btn.set_selected(i == index)
        panel_titles = [descriptor.title for descriptor in descriptors]
        if index < len(panel_titles):
            self.statusBar().showMessage(f"当前模块: {panel_titles[index]}", 5000)

def main():
    from app_渠系计算前端.bootstrap import run

    return run()


if __name__ == "__main__":
    import sys

    sys.exit(main())
