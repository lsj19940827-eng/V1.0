# -*- coding: utf-8 -*-
"""
倒虹吸水力计算面板 —— QWidget 版本（完整复刻）

功能：
1. 管道可视化画布（纵断面/平面视图，缩放/平移）
2. 全局参数输入（流量、拟定流速、糙率、平面转弯半径倍数、水损阈值、渐变段型式/系数、v₁v₂v₃策略）
3. 结构段三区表格（通用构件/平面段/纵断面段，三色分区、双击编辑）
4. DXF导入纵断面
5. HydraulicCore 水力计算 + 计算回填
6. 结果展示（汇总 + 详细过程）
7. 导出Excel/TXT
8. 外部接口：set_params / get_result / to_dict / from_dict

依赖：倒虹吸水力计算系统/ 目录下的计算引擎
"""

from version import APP_VERSION

import sys
import os
import math
import copy
import datetime
import traceback
import uuid

_pkg_root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# 倒虹吸计算引擎路径
_siphon_dir = os.path.join(_pkg_root, '倒虹吸水力计算系统')
if _siphon_dir not in sys.path:
    sys.path.insert(0, _siphon_dir)

from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QGroupBox,
    QFrame, QTabWidget, QTextEdit, QFileDialog,
    QTableWidget, QTableWidgetItem, QHeaderView, QComboBox,
    QAbstractItemView, QGridLayout, QScrollArea, QSizePolicy,
    QDialog, QDialogButtonBox, QPushButton, QLineEdit as _QLineEdit,
    QRadioButton, QButtonGroup
)
from PySide6.QtCore import Qt, Signal, QTimer
from PySide6.QtGui import QFont, QColor, QBrush, QIntValidator, QShortcut, QKeySequence
from app_渠系计算前端.webview_compat import create_web_view
from app_渠系计算前端.debug_utils import debug_print

from qfluentwidgets import (
    PushButton, PrimaryPushButton, LineEdit, ComboBox, CheckBox,
    InfoBar, InfoBarPosition
)
from qfluentwidgets.components.widgets.tool_tip import ToolTipFilter

from app_渠系计算前端.styles import P, S, W, E, BG, CARD, BD, T1, T2, auto_resize_table, fluent_info, fluent_error, fluent_question, DIALOG_STYLE
from app_渠系计算前端.export_utils import (
    WORD_EXPORT_AVAILABLE, ask_open_file,
    create_styled_doc, doc_add_h1, doc_add_h2,
    doc_add_formula, doc_add_body, doc_render_calc_text,
    doc_add_result_table, doc_add_param_table,
    create_engineering_report_doc, doc_add_eng_h, doc_add_eng_body,
    doc_render_calc_text_eng, update_doc_toc_via_com,
)
from app_渠系计算前端.report_meta import (
    ExportConfirmDialog, build_calc_purpose, REFERENCES_BASE, load_meta
)
from app_渠系计算前端.increase_input_helper import (
    INCREASE_MODE_PERCENT,
    INCREASE_MODE_Q_INCREASED,
    build_increase_summary_lines,
    build_increase_hint_text,
    normalize_increase_mode,
    resolve_increase_input,
)


# 倒虹吸面板的问号说明统一使用更快的悬浮提示
HELP_TOOLTIP_DELAY_MS = 200
NO_WRAP_MARKER = "\u2060"


def protect_unit_from_wrapping(text: str) -> str:
    """给易拆行的单位词加防换行标记，避免 Qt 在斜杠处断开。"""
    if not text:
        return text
    return text.replace("m³/s", f"m³{NO_WRAP_MARKER}/{NO_WRAP_MARKER}s")

# 计算引擎导入
try:
    from siphon_models import (
        GlobalParameters, StructureSegment, CalculationResult,
        SegmentType, SegmentDirection, GradientType, V2Strategy,
        LongitudinalNode, TurnType, InletOutletShape,
        COMMON_SEGMENT_TYPES, is_common_type,
        INLET_SHAPE_COEFFICIENTS, PlanFeaturePoint, TrashRackParams
    )
    from siphon_hydraulics import HydraulicCore
    from siphon_coefficients import CoefficientService
    from arc_geometry import (
        build_arc_geometry,
        build_profile_arc_geometry_from_context,
        clone_arc_geometry,
        infer_arc_clockwise,
    )
    SIPHON_AVAILABLE = True
except ImportError as _e:
    print(f"[倒虹吸] 计算引擎加载失败: {_e}")
    SIPHON_AVAILABLE = False

# DXF解析器
try:
    from dxf_parser import DxfParser
    DXF_AVAILABLE = True
except ImportError:
    DXF_AVAILABLE = False

# 可视化画布
try:
    from app_渠系计算前端.siphon.canvas_view import PipelineCanvas, format_length_m
    CANVAS_AVAILABLE = True
except ImportError:
    CANVAS_AVAILABLE = False

    def format_length_m(value: float) -> str:
        return f"{value:.3f}m"

try:
    from app_渠系计算前端.siphon.viewer_dialog import SiphonCanvasViewerDialog
    VIEWER_AVAILABLE = True
except ImportError:
    VIEWER_AVAILABLE = False

    class SiphonCanvasViewerDialog:  # type: ignore[no-redef]
        pass

# 对话框
try:
    from app_渠系计算前端.siphon.dialogs import (
        InletShapeDialog, OutletShapeDialog, TrashRackConfigDialog,
        SegmentEditDialog, InletSectionDialog,
        CommonSegmentAddDialog, CommonSegmentEditDialog, SimpleCommonEditDialog
    )
    DIALOGS_AVAILABLE = True
except ImportError:
    DIALOGS_AVAILABLE = False

# 渐变段型式
GRADIENT_TYPE_OPTIONS = ["无", "反弯扭曲面", "1/4圆弧", "方头型", "直线扭曲面"]
GRADIENT_TYPE_MAP = {}
if SIPHON_AVAILABLE:
    GRADIENT_TYPE_MAP = {
        "无": GradientType.NONE,
        "反弯扭曲面": GradientType.REVERSE_BEND,
        "1/4圆弧": GradientType.QUARTER_ARC,
        "方头型": GradientType.SQUARE_HEAD,
        "直线扭曲面": GradientType.LINEAR_TWIST,
    }
    GRADIENT_TYPE_MAP_REV = {v: k for k, v in GRADIENT_TYPE_MAP.items()}

# v₂策略
V2_STRATEGY_OPTIONS = ["自动（=管道流速）", "v₁ + 0.2", "断面参数计算", "指定输入"]
V2_STRATEGY_MAP = {}
if SIPHON_AVAILABLE:
    V2_STRATEGY_MAP = {
        "自动（=管道流速）": V2Strategy.AUTO_PIPE,
        "v₁ + 0.2": V2Strategy.V1_PLUS_02,
        "断面参数计算": V2Strategy.SECTION_CALC,
        "指定输入": V2Strategy.MANUAL,
    }

# ================================================================
# 表L.1.2 渐变段局部损失系数参考对话框（倒虹吸专用）
# ================================================================
_L12_HEADERS = ["渐变段形式", "ξ₁", "ξ₂", "适用条件"]
_L12_ROWS = [
    ["反弯扭曲面", "0.10", "0.20", "θ₁,θ₂均≤12.5°"],
    ["1/4圆弧",   "0.15", "0.25", "θ₁,θ₂均≤12.5°"],
    ["方头型",    "0.30", "0.75", "θ₁,θ₂均≤12.5°"],
    ["直线扭曲面", "0.05~0.30", "0.30~0.50", "θ₁=15°~37°，θ₂=10°~17°"],
]


class L12CoeffRefDialog(QDialog):
    """表L.1.2 倒虹吸渐变段局部损失系数参考表"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("渐变段局部损失系数参考表")
        self.setMinimumSize(680, 260)
        self.resize(720, 280)
        self._build_ui()

    def _build_ui(self):
        lay = QVBoxLayout(self)
        lay.setSpacing(8)

        title = QLabel("表L.1.2  渐变段局部损失系数表（倒虹吸渐变段）")
        title.setFont(QFont("Microsoft YaHei", 11, QFont.Bold))
        lay.addWidget(title)

        tbl = QTableWidget(len(_L12_ROWS), len(_L12_HEADERS))
        tbl.setHorizontalHeaderLabels(_L12_HEADERS)
        tbl.verticalHeader().setVisible(False)
        tbl.setEditTriggers(QAbstractItemView.NoEditTriggers)
        tbl.setSelectionMode(QAbstractItemView.SingleSelection)
        tbl.horizontalHeader().setStretchLastSection(False)
        tbl.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        for r, row_data in enumerate(_L12_ROWS):
            for c, val in enumerate(row_data):
                item = QTableWidgetItem(val)
                item.setTextAlignment(Qt.AlignCenter)
                tbl.setItem(r, c, item)
        tbl.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        row_h = sum(tbl.rowHeight(r) for r in range(len(_L12_ROWS)))
        tbl.setFixedHeight(row_h + tbl.horizontalHeader().height() + 4)
        lay.addWidget(tbl)

        note = QLabel("注：θ₁ 为水面收敛角，θ₂ 为水面扩散角（灌排规范附录表L.1.2）")
        note.setStyleSheet("color:#555;font-size:12px;")
        lay.addWidget(note)

        btn_box = QDialogButtonBox(QDialogButtonBox.Ok)
        btn_box.button(QDialogButtonBox.Ok).setText("关闭")
        btn_box.accepted.connect(self.accept)
        lay.addWidget(btn_box)


# 结构段表头
SEG_HEADERS = ["序号", "分类", "类型", "方向", "长度(m)", "半径R(m)", "角度θ(°)",
               "起点高程", "终点高程", "实长(m)", "局部系数", "锁定"]

# 纵断面节点表头
LONG_NODE_HEADERS = ["桩号(m)", "高程(m)", "竖曲线半径(m)", "转弯类型", "转角(°)"]
LONG_NODE_UID_ROLE = Qt.UserRole + 101
LONG_NODE_ARC_CENTER_S_ROLE = Qt.UserRole + 102
LONG_NODE_ARC_CENTER_Z_ROLE = Qt.UserRole + 103
LONG_NODE_ARC_END_CHAINAGE_ROLE = Qt.UserRole + 104
LONG_NODE_ARC_THETA_RAD_ROLE = Qt.UserRole + 105


class _NumPipesWidget(QWidget):
    """[-] 数字 [+] 管道根数自定义控件"""
    valueChanged = Signal(int)
    editingFinished = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._val = 1
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self.btn_minus = QPushButton("−")
        self.btn_minus.setFixedSize(30, 30)
        self.btn_minus.setCursor(Qt.PointingHandCursor)
        self.btn_minus.setAutoDefault(False)
        self.btn_minus.setDefault(False)
        self.edit_val = _QLineEdit("1")
        self.edit_val.setFixedSize(36, 30)
        self.edit_val.setAlignment(Qt.AlignCenter)
        self.edit_val.setValidator(QIntValidator(1, 10))
        self.edit_val.editingFinished.connect(self._on_editing_finished)
        self.edit_val.textChanged.connect(self._on_text_changed)
        self.btn_plus = QPushButton("+")
        self.btn_plus.setFixedSize(30, 30)
        self.btn_plus.setCursor(Qt.PointingHandCursor)
        self.btn_plus.setAutoDefault(False)
        self.btn_plus.setDefault(False)
        lay.addWidget(self.btn_minus)
        lay.addWidget(self.edit_val)
        lay.addWidget(self.btn_plus)
        self.btn_minus.clicked.connect(lambda: self._change(-1))
        self.btn_plus.clicked.connect(lambda: self._change(1))
        self.setFixedWidth(96)

    def value(self):
        return self._val

    def setValue(self, v):
        v = max(1, min(10, int(v)))
        if v != self._val:
            self._val = v
            self.edit_val.setText(str(v))
            self.valueChanged.emit(v)
        else:
            self.edit_val.setText(str(v))

    def setFocus(self):
        self.edit_val.setFocus()

    def selectAll(self):
        self.edit_val.selectAll()

    def _change(self, delta):
        self.setValue(self._val + delta)

    def _on_text_changed(self, text):
        try:
            v = int(text)
            v = max(1, min(10, v))
            if v != self._val:
                self._val = v
                self.valueChanged.emit(v)
        except (ValueError, TypeError):
            pass

    def _on_editing_finished(self):
        text = self.edit_val.text().strip()
        try:
            v = max(1, min(10, int(text)))
        except (ValueError, TypeError):
            v = self._val
        if v != self._val:
            self._val = v
        self.edit_val.setText(str(self._val))
        self.editingFinished.emit()


class SiphonPanel(QWidget):
    """倒虹吸水力计算面板（完整复刻版）"""
    data_changed = Signal()

    def __init__(self, parent=None, show_case_management: bool = True,
                 disable_autosave_load: bool = False,
                 siphon_manager=None,
                 siphon_name: str = "单倒虹吸"):
        super().__init__(parent)
        # 兼容多倒虹吸弹窗参数，当前单面板不展示工况条，但保留入参
        self._show_case_management = bool(show_case_management)
        # 多倒虹吸窗口模式下禁止面板自行加载 autosave（由 Dialog 统一管理数据加载）
        self._disable_autosave_load = bool(disable_autosave_load)

        # SiphonManager 支持（统一数据管理和自动确认）
        self.siphon_manager = siphon_manager
        self.siphon_name = siphon_name

        # 工况管理
        self.case_manager = None
        self.case_sidebar = None
        self.case_selector = None
        self._autosave_timer = None
        if self._show_case_management:
            from .case_manager import CaseManager
            cases_dir = os.path.join(_pkg_root, 'data', 'siphon_cases')
            self.case_manager = CaseManager(cases_dir)
            self._autosave_timer = QTimer(self)
            self._autosave_timer.setSingleShot(True)
            self._autosave_timer.timeout.connect(self._do_autosave)

        self._data_dirty = False
        # 核心数据
        self.segments = []           # 所有结构段（通用+纵断面+平面）
        self.plan_segments = []      # 平面段
        self.plan_feature_points = []  # 平面IP特征点
        self.plan_total_length = 0.0
        self.longitudinal_nodes = [] # 纵断面变坡点
        self._common_defaults_initialized = False  # 是否已完成默认通用构件初始化
        self._longitudinal_is_example = False
        self._syncing = False
        self._long_undo_stack = []
        self._long_redo_stack = []
        self._long_undo_group = 0
        self._long_pre_edit_snapshot = None
        self.calculation_result = None
        self._detail_text_cache = ""
        self._suppress_result_display = False
        # 批量计算时用于抑制“管道根数N”的逐面板重复提示（仅进程内临时状态）
        self._suppress_num_pipes_warning = False
        self.on_result_callback = None
        self.show_detailed_process = True
        self._plan_source = 'none'       # 平面数据来源: 'none' / 'dxf' / 'water_profile'
        self._plan_undo_stack = []       # 平面数据撤回栈
        self._plan_segments_dirty_since_import = False
        self.btn_reverse_plan = None

        # 拟定流速确认标志（方案D：用户是否已手动输入或确认过流速）
        self._v_user_confirmed = False
        # 平面转弯半径倍数确认标志（方案B：温和提醒）
        self._turn_n_user_confirmed = False
        # 管道根数确认标志（用户需Enter/失焦/按钮确认）
        self._num_pipes_user_confirmed = False
        # Excel/水面线显式平面转弯半径覆盖确认态（本次窗口会话内有效）
        self._excel_turn_radius_override_confirmed = False
        self._turn_r_edit_pending_confirmation = False
        self._turn_r_user_editing = False
        # 工况级运行期确认态缓存（仅内存，不跨重启）
        self._case_confirmation_states = {}
        self._current_case_key = None
        # 指定管径前的拟定流速备份，用于取消指定时恢复
        self._v_before_override_text = ""
        self._v_confirmed_before_override = False
        self._override_velocity_active = False
        self._override_restore_ready = False
        self.canvas_viewer = None
        self._pipe_base_column = None
        self._pipe_base_column_layout = None
        self._pipe_base_column_base_min_width = 0

        # 断面参数缓存（v₂策略=断面参数计算用）
        self._section_B = None
        self._section_h = None
        self._section_m = None

        # 倒虹吸平面转弯半径倍数 n（R = n × D）
        self._siphon_turn_radius_n = 0.0

        # 下游断面参数（出口系数计算用）
        self._downstream_params = {}
        self.calculation_result_increased = None
        self._inc_pct_used = 0.0

        self._result_inputs = None
        self._init_ui()
        for edit in self.params_notebook.findChildren(LineEdit):
            edit.textChanged.connect(self._update_export_state)
        for combo in self.params_notebook.findChildren(ComboBox):
            combo.currentIndexChanged.connect(self._update_export_state)
        for control in (self.inc_cb, self.inc_mode_percent_rb, self.cb_D_override):
            control.toggled.connect(self._update_export_state)
        self.edit_name.textChanged.connect(self._update_export_state)
        self.spin_num_pipes.valueChanged.connect(self._update_export_state)
        self.data_changed.connect(self._update_export_state)
        self._initialize_default_common_segments(refresh=False)
        self._refresh_seg_table()
        self._update_canvas()
        self._update_data_status()

        # 初始化加大流量输入框的可见性（因为 inc_cb 默认勾选）
        self._on_inc_toggle()
        self._refresh_pipe_design_feedback()

        # 工况管理：首次打开时自动创建默认工况
        if self._show_case_management and self.case_manager:
            if not self.case_manager.cases:
                case = self.case_manager.create_case()
                if self.case_selector:
                    self.case_selector.refresh(case)
            elif self.case_selector and self.case_selector.get_current_case():
                self._on_case_selected(self.case_selector.get_current_case())

        # 启动时尝试加载上次保存的参数
        if not self._disable_autosave_load:
            if not self._show_case_management:
                # 优先使用 SiphonManager 加载（支持自动确认）
                if self.siphon_manager:
                    QTimer.singleShot(100, self, self._load_from_manager)
                else:
                    # 降级到旧的 autosave 机制（不支持自动确认）
                    QTimer.singleShot(100, self, self._load_autosave)

    # ================================================================
    # UI 构建
    # ================================================================
    def _init_ui(self):
        main_lay = QVBoxLayout(self)
        main_lay.setContentsMargins(6, 4, 6, 4)
        main_lay.setSpacing(3)
        self._build_canvas_area(main_lay)
        self._build_params_area(main_lay)
        self._build_operation_bar(main_lay)

    # ---- A: 可视化画布 ----
    def _build_canvas_area(self, parent_lay):
        canvas_frame = QFrame()
        canvas_frame.setFrameShape(QFrame.StyledPanel)
        canvas_frame.setStyleSheet(f"background:#14141E;border:1px solid {BD};border-radius:4px;")
        cl = QVBoxLayout(canvas_frame)
        cl.setContentsMargins(2, 2, 2, 2)
        cl.setSpacing(2)

        # 工具栏
        tb = QHBoxLayout()
        tb.setSpacing(4)
        toolbar_button_height = 32

        self.btn_view_profile = PushButton("纵断面")
        self.btn_view_profile.setCheckable(True)
        self.btn_view_profile.setChecked(True)
        self.btn_view_profile.setFixedSize(70, toolbar_button_height)
        self.btn_view_profile.clicked.connect(lambda: self._switch_view("profile"))
        tb.addWidget(self.btn_view_profile)

        self.btn_view_plan = PushButton("平面图")
        self.btn_view_plan.setCheckable(True)
        self.btn_view_plan.setFixedSize(70, toolbar_button_height)
        self.btn_view_plan.clicked.connect(lambda: self._switch_view("plan"))
        tb.addWidget(self.btn_view_plan)

        self.lbl_canvas_hint = QLabel("")
        self.lbl_canvas_hint.setWordWrap(False)
        self.lbl_canvas_hint.setVisible(False)
        self.lbl_canvas_hint.setMinimumWidth(0)
        self.lbl_canvas_hint.setMaximumWidth(320)
        self.lbl_canvas_hint.setFixedHeight(22)
        self.lbl_canvas_hint.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.lbl_canvas_hint.setStyleSheet(
            "color:#CC6600;font-size:11px;background:#FFF6E6;border:1px solid #F1D6A8;"
            "border-radius:11px;padding:1px 8px;")
        tb.addWidget(self.lbl_canvas_hint)
        tb.addStretch()

        self.lbl_zoom = QLabel("100%")
        self.lbl_zoom.setStyleSheet("color:#555555;font-size:11px;background:transparent;border:none;")
        tb.addWidget(self.lbl_zoom)

        for text, slot in [("＋", "_zoom_in"), ("－", "_zoom_out"),
                           ("适配", "_zoom_fit")]:
            btn = PushButton(text)
            btn.setFixedHeight(toolbar_button_height)
            btn.clicked.connect(getattr(self, slot))
            tb.addWidget(btn)

        self.btn_view_expand = PushButton("展开")
        self.btn_view_expand.setFixedHeight(toolbar_button_height)
        self.btn_view_expand.clicked.connect(self._open_canvas_viewer)
        tb.addWidget(self.btn_view_expand)

        cl.addLayout(tb)

        # 画布
        if CANVAS_AVAILABLE:
            self.canvas = PipelineCanvas()
            self.canvas.setMinimumHeight(140)
            self.canvas.setMaximumHeight(200)
            self.canvas.zoom_changed.connect(self._update_zoom_label)
            self.canvas.open_detail_requested.connect(self._open_canvas_viewer)
            cl.addWidget(self.canvas)
        else:
            self.canvas = None
            lbl = QLabel("管道可视化组件未加载")
            lbl.setAlignment(Qt.AlignCenter)
            lbl.setStyleSheet("color:#424242;font-size:12px;background:transparent;border:none;")
            lbl.setMinimumHeight(100)
            cl.addWidget(lbl)

        # 状态提示
        self.lbl_data_status = QLabel("")
        self.lbl_data_status.setStyleSheet("color:#555555;font-size:12px;background:transparent;border:none;")
        cl.addWidget(self.lbl_data_status)

        parent_lay.addWidget(canvas_frame)

    def _switch_view(self, mode):
        self.btn_view_profile.setChecked(mode == "profile")
        self.btn_view_plan.setChecked(mode == "plan")
        if self.canvas:
            self.canvas.set_view_mode(mode)
            self._update_zoom_label()
            self._update_canvas_hint()
            self._sync_canvas_viewer(fit_to_content=True)

    def _zoom_in(self):
        if self.canvas: self.canvas.zoom_in(); self._update_zoom_label()

    def _zoom_out(self):
        if self.canvas: self.canvas.zoom_out(); self._update_zoom_label()

    def _zoom_reset(self):
        if self.canvas: self.canvas.zoom_reset(); self._update_zoom_label()

    def _zoom_fit(self):
        if self.canvas: self.canvas.zoom_fit(); self._update_zoom_label()

    def _update_zoom_label(self, _zoom=None):
        if self.canvas:
            self.lbl_zoom.setText(f"{int(self.canvas._zoom * 100)}%")

    def _open_canvas_viewer(self):
        if not CANVAS_AVAILABLE or not VIEWER_AVAILABLE or not self.canvas:
            return
        if self.canvas_viewer is None:
            self.canvas_viewer = SiphonCanvasViewerDialog(self.window())
            self.canvas_viewer.view_mode_changed.connect(self._on_viewer_mode_changed)
        self._sync_canvas_viewer(fit_to_content=True)
        self.canvas_viewer.show_and_focus()

    def _sync_canvas_viewer(self, fit_to_content=False):
        if self.canvas_viewer is None:
            return
        self.canvas_viewer.sync_from_panel(
            view_mode=self.canvas.get_view_mode() if self.canvas else "profile",
            segments=self.segments,
            plan_segments=self.plan_segments,
            plan_feature_points=self.plan_feature_points,
            plan_total_length=self.plan_total_length,
            longitudinal_nodes=self.longitudinal_nodes,
            longitudinal_is_example=self._longitudinal_is_example,
            fit_to_content=fit_to_content,
        )

    def _on_viewer_mode_changed(self, mode: str):
        if self.canvas and mode != self.canvas.get_view_mode():
            self._switch_view(mode)

    def _update_canvas_hint(self):
        if not self.canvas or not hasattr(self, "lbl_canvas_hint"):
            return
        if self.canvas.should_suggest_detail_view():
            view_label = "平面图" if self.canvas.get_view_mode() == "plan" else "纵断面"
            self.lbl_canvas_hint.setText(f"{view_label}较细长，建议点“展开”查看大图")
            self.lbl_canvas_hint.setToolTip(
                f"当前{view_label}轴线较细长，建议点“展开”或双击预览查看大图。"
            )
            self.lbl_canvas_hint.setVisible(True)
        else:
            self.lbl_canvas_hint.clear()
            self.lbl_canvas_hint.setToolTip("")
            self.lbl_canvas_hint.setVisible(False)

    # ---- B: 参数区 ----
    def _build_params_area(self, parent_lay):
        self.params_notebook = QTabWidget()

        # Tab1: 基本参数
        t1 = QWidget()
        self._build_basic_params_tab(t1)
        self.params_notebook.addTab(t1, "基本参数")

        # Tab2: 结构段信息
        t2 = QWidget()
        self._build_segments_tab(t2)
        self.params_notebook.addTab(t2, "结构段信息")

        # Tab3: 计算结果
        self._result_tab = t4 = QWidget()
        self._build_result_tab(t4)
        self.params_notebook.addTab(t4, "计算结果")

        parent_lay.addWidget(self.params_notebook, 1)  # stretch=1，占满剩余空间

    def _build_basic_params_tab(self, parent):
        lay = QVBoxLayout(parent)
        lay.setContentsMargins(4, 2, 4, 2)
        lay.setSpacing(4)

        # ========== Card 1: 全局水力参数 — 上方整宽流量条带 + 下方紧凑参数区 ==========
        card1 = QGroupBox("全局水力参数")
        card1_lay = QVBoxLayout(card1)
        card1_lay.setContentsMargins(8, 4, 8, 4)
        card1_lay.setSpacing(4)

        def _vsep():
            _s = QFrame(); _s.setFrameShape(QFrame.Shape.VLine); _s.setFrameShadow(QFrame.Shadow.Sunken)
            _s.setStyleSheet("color:#D0D5E0;"); return _s

        def _hrow(*widgets, protect_height=False):
            _w = QWidget(); _l = QHBoxLayout(_w)
            _l.setContentsMargins(0, 0, 0, 0); _l.setSpacing(6)
            row_min_height = 0
            for ww in widgets:
                _l.addWidget(ww)
                if hasattr(ww, "minimumHeight") and callable(ww.minimumHeight):
                    row_min_height = max(row_min_height, ww.minimumHeight())
                if hasattr(ww, "minimumSizeHint") and callable(ww.minimumSizeHint):
                    row_min_height = max(row_min_height, ww.minimumSizeHint().height())
                if hasattr(ww, "sizeHint") and callable(ww.sizeHint):
                    row_min_height = max(row_min_height, ww.sizeHint().height())
            _l.addStretch()
            if protect_height and row_min_height > 0:
                _w.setFixedHeight(row_min_height)
                _w.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
            return _w

        def _star(color):
            _s = QLabel(f"<span style='color:{color};font-weight:bold;font-size:14px;'>*</span>")
            _s.setTextFormat(Qt.RichText); return _s

        def _lbl_with_star(text, color):
            _w = QWidget(); _l = QHBoxLayout(_w)
            _l.setContentsMargins(0, 0, 0, 0); _l.setSpacing(1)
            _l.addWidget(QLabel(text)); _l.addWidget(_star(color)); _l.addStretch(); return _w
        def _make_help_button(tooltip=""):
            _btn = QPushButton("?")
            _btn.setFixedSize(18, 18)
            _btn.setCursor(Qt.PointingHandCursor)
            _btn.setStyleSheet(
                "QPushButton { border-radius:9px; border:1.5px solid #aaa; color:#aaa;"
                " background:transparent; font-size:10px; font-weight:bold; }"
                "QPushButton:hover { border-color:#1565C0; color:#1565C0; }"
            )
            if tooltip:
                _btn.setToolTip(tooltip)
                _btn.installEventFilter(ToolTipFilter(_btn, HELP_TOOLTIP_DELAY_MS))
            return _btn

        # ---- 第一层：整宽流量条带（左窄右宽） ----
        flow_bar = QFrame()
        flow_bar.setObjectName("siphonFlowBar")
        flow_bar.setStyleSheet(
            "QFrame#siphonFlowBar { background:#F8FAFD; border:1px solid #E2E8F0; border-radius:4px; }"
        )
        flow_bar_lay = QHBoxLayout(flow_bar)
        flow_bar_lay.setContentsMargins(8, 6, 8, 6)
        flow_bar_lay.setSpacing(8)

        self.flow_bar_left = QWidget()
        self.flow_bar_left.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Preferred)
        flow_left_lay = QVBoxLayout(self.flow_bar_left)
        flow_left_lay.setContentsMargins(0, 0, 0, 0)
        flow_left_lay.setSpacing(2)

        flow_left_lay.addWidget(QLabel("设计流量 Q (m³/s):"))
        self.edit_Q = LineEdit(); self.edit_Q.setText("10.0"); self.edit_Q.setFixedWidth(80)
        self.edit_Q.textChanged.connect(self._on_Qv_changed)
        self.edit_Q.textChanged.connect(self._refresh_increase_hint)
        self.lbl_Q_hint = QLabel("")
        self.lbl_Q_hint.setStyleSheet("color:#0066CC;font-size:12px;")
        flow_left_lay.addWidget(_hrow(self.edit_Q, self.lbl_Q_hint, protect_height=True))
        flow_bar_lay.addWidget(self.flow_bar_left, 0)
        flow_bar_lay.addWidget(_vsep())

        self.flow_bar_right = QWidget()
        self.flow_bar_right.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        flow_right_lay = QVBoxLayout(self.flow_bar_right)
        flow_right_lay.setContentsMargins(0, 0, 0, 0)
        flow_right_lay.setSpacing(2)

        flow_right_top = QWidget()
        flow_right_top_lay = QHBoxLayout(flow_right_top)
        flow_right_top_lay.setContentsMargins(0, 0, 0, 0)
        flow_right_top_lay.setSpacing(6)

        self.inc_cb = CheckBox("考虑加大流量")
        self.inc_cb.setChecked(True)
        self.inc_cb.stateChanged.connect(self._on_inc_toggle)
        self.inc_cb.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.inc_cb.setMinimumWidth(self.inc_cb.sizeHint().width())
        flow_right_top_lay.addWidget(self.inc_cb)

        self.inc_mode_group = QButtonGroup(self)
        self.inc_mode_percent_rb = QRadioButton("按比例")
        self.inc_mode_q_rb = QRadioButton("按Q加大")
        self.inc_mode_group.addButton(self.inc_mode_percent_rb)
        self.inc_mode_group.addButton(self.inc_mode_q_rb)
        self.inc_mode_percent_rb.setChecked(True)
        self.inc_mode_percent_rb.toggled.connect(self._on_inc_mode_changed)
        self.inc_mode_q_rb.toggled.connect(self._on_inc_mode_changed)
        self.inc_mode_percent_rb.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.inc_mode_q_rb.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        flow_right_top_lay.addWidget(self.inc_mode_percent_rb)
        flow_right_top_lay.addWidget(self.inc_mode_q_rb)

        self.lbl_inc_percent = QLabel("比例(%):")
        flow_right_top_lay.addWidget(self.lbl_inc_percent)
        self.edit_inc = LineEdit()
        self.edit_inc.setPlaceholderText("留空自动计算")
        self.edit_inc.setFixedWidth(90)
        self.edit_inc.textChanged.connect(self._refresh_increase_hint)
        flow_right_top_lay.addWidget(self.edit_inc)

        self.lbl_inc_q = QLabel("Q加大:")
        flow_right_top_lay.addWidget(self.lbl_inc_q)
        self.inc_q_edit = LineEdit()
        self.inc_q_edit.setPlaceholderText("输入总流量(m³/s)")
        self.inc_q_edit.setFixedWidth(110)
        self.inc_q_edit.textChanged.connect(self._refresh_increase_hint)
        flow_right_top_lay.addWidget(self.inc_q_edit)

        self.btn_inc_help = _make_help_button("按比例与按Q加大说明")
        flow_right_top_lay.addWidget(self.btn_inc_help)
        flow_right_top_lay.addStretch()
        flow_right_lay.addWidget(flow_right_top)

        self.lbl_inc_compact_hint = QLabel("")
        self.lbl_inc_compact_hint.setStyleSheet("color:#0066CC;font-size:12px;")
        self.lbl_inc_compact_hint.setWordWrap(False)
        flow_right_lay.addWidget(self.lbl_inc_compact_hint)
        flow_bar_lay.addWidget(self.flow_bar_right, 1)

        # 兼容旧测试与现有调用：完整提示继续保留为内部状态，不再直接占用界面宽度
        self.lbl_inc_hint = QLabel("")
        self.inc_derived_hint = self.lbl_inc_hint
        card1_lay.addWidget(flow_bar)

        # ---- 第二层：紧凑参数区 ----
        params_row = QWidget()
        _c1_lay = QHBoxLayout(params_row)
        _c1_lay.setContentsMargins(0, 0, 0, 0)
        _c1_lay.setSpacing(0)

        # ── 左栏：管道基础参数 ──
        col_l = QWidget()
        _ll = QVBoxLayout(col_l)
        _ll.setContentsMargins(0, 0, 10, 0)
        _ll.setSpacing(1)
        self._pipe_base_column = col_l
        self._pipe_base_column_layout = _ll

        _ll.addWidget(QLabel("糙率 n:"))
        self.edit_n = LineEdit(); self.edit_n.setText("0.014"); self.edit_n.setFixedWidth(60)
        self.lbl_n_hint = QLabel("")
        self.lbl_n_hint.setStyleSheet("color:#0066CC;font-size:12px;")
        _ll.addWidget(_hrow(self.edit_n, self.lbl_n_hint))
        _ll.addSpacing(1)

        _ll.addWidget(QLabel("管径 D:"))
        self.lbl_D_theory = QLabel("D = --")
        self.lbl_D_theory.setWordWrap(True)
        self.lbl_D_theory.setStyleSheet(f"color:{P};font-size:12px;font-weight:bold;")
        _ll.addWidget(self.lbl_D_theory)
        _ll.addSpacing(1)

        _d_container = QWidget()
        _d_vlay = QVBoxLayout(_d_container)
        _d_vlay.setContentsMargins(0, 0, 0, 0); _d_vlay.setSpacing(2)
        _d_cb_row = QWidget(); _d_cb_lay = QHBoxLayout(_d_cb_row)
        _d_cb_lay.setContentsMargins(0, 0, 0, 0); _d_cb_lay.setSpacing(6)
        self.cb_D_override = CheckBox("指定管径")
        self.cb_D_override.setChecked(False)
        self.cb_D_override.stateChanged.connect(self._on_D_override_toggled)
        _d_cb_lay.addWidget(self.cb_D_override)
        d_help_tooltip = (
            "当工程实际管径已由工程师自行确定时，勾选此项并输入实际管径，覆盖自动计算结果。\n"
            "注：覆盖后平面转弯半径 R=nD 将使用指定值重新计算。"
        )
        self.btn_D_help = _make_help_button(d_help_tooltip)
        _d_cb_lay.addWidget(self.btn_D_help)
        self.edit_D_override = LineEdit()
        self.edit_D_override.setPlaceholderText("输入管径(m)")
        self.edit_D_override.setFixedWidth(120)
        self.edit_D_override.setVisible(False)
        self.edit_D_override.textChanged.connect(self._on_D_override_text_changed)
        _d_cb_lay.addWidget(self.edit_D_override)
        _d_cb_lay.addStretch()
        _d_vlay.addWidget(_d_cb_row)
        _ll.addWidget(_d_container)
        _ll.addStretch()
        self._pipe_base_column_base_min_width = max(
            col_l.minimumSizeHint().width(),
            col_l.sizeHint().width(),
        )

        _c1_lay.addWidget(col_l, 3)
        _c1_lay.addWidget(_vsep())

        # ── 中栏：管道运行参数 ──
        col_m = QWidget()
        _ml = QVBoxLayout(col_m)
        _ml.setContentsMargins(10, 0, 10, 0)
        _ml.setSpacing(1)

        _mid_top = QWidget()
        _mid_top_lay = QHBoxLayout(_mid_top)
        _mid_top_lay.setContentsMargins(0, 0, 0, 0)
        _mid_top_lay.setSpacing(12)

        _mid_left = QWidget()
        _mid_left_lay = QVBoxLayout(_mid_left)
        _mid_left_lay.setContentsMargins(0, 0, 0, 0)
        _mid_left_lay.setSpacing(1)

        _mid_left_lay.addWidget(_lbl_with_star("拟定流速 v (m/s):", "#E53935"))
        self.edit_v = LineEdit(); self.edit_v.setPlaceholderText("1.5～2.5"); self.edit_v.setFixedWidth(90)
        self.edit_v.setStyleSheet("LineEdit { border: 2px dashed #E65100; background: #FFF8E1; }")
        self.edit_v.textChanged.connect(self._on_Qv_changed)
        self.edit_v.textChanged.connect(self._on_v_edited_by_user)
        self.edit_v.editingFinished.connect(self._on_v_confirmed)
        self.lbl_v_hint = QLabel("← 请输入拟定流速")
        self.lbl_v_hint.setStyleSheet("color:#E53935;font-size:12px;font-weight:bold;")
        _mid_left_lay.addWidget(_hrow(self.edit_v, self.lbl_v_hint, protect_height=True))
        _mid_left_lay.addSpacing(1)

        _mid_left_lay.addWidget(_lbl_with_star("管道根数 N (根):", "#E53935"))
        self.spin_num_pipes = _NumPipesWidget()
        self._apply_np_unconfirmed_style()
        self.spin_num_pipes.valueChanged.connect(self._on_num_pipes_value_changed)
        self.spin_num_pipes.btn_minus.clicked.connect(self._on_num_pipes_confirmed)
        self.spin_num_pipes.btn_plus.clicked.connect(self._on_num_pipes_confirmed)
        self.spin_num_pipes.editingFinished.connect(self._on_num_pipes_confirmed)
        self.lbl_num_pipes_hint = QLabel("← 请确认管道数（建议）")
        self.lbl_num_pipes_hint.setStyleSheet("color:#CC6600;font-size:12px;font-weight:bold;")
        _mid_left_lay.addWidget(_hrow(self.spin_num_pipes, self.lbl_num_pipes_hint, protect_height=True))
        _mid_left_lay.addSpacing(1)
        _mid_left_lay.addStretch()
        _mid_top_lay.addWidget(_mid_left, 3)

        _threshold_box = QWidget()
        _threshold_box.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Expanding)
        _threshold_lay = QVBoxLayout(_threshold_box)
        _threshold_lay.setContentsMargins(0, 0, 0, 0)
        _threshold_lay.setSpacing(1)
        _threshold_lay.addWidget(QLabel("水损阈值 (m):"))
        self.edit_threshold = LineEdit()
        self.edit_threshold.setPlaceholderText("如: 2.0")
        self.edit_threshold.setFixedWidth(75)
        _lbl_threshold_hint = QLabel("(超限提醒)")
        _lbl_threshold_hint.setStyleSheet("color:#FF6600;font-size:12px;")
        _lbl_threshold_hint.setToolTip("ΔZ 超过此值后，系统会提醒调整参数。")
        _threshold_lay.addWidget(_hrow(self.edit_threshold, _lbl_threshold_hint, protect_height=True))
        _threshold_lay.addStretch()
        _mid_top_lay.addWidget(_threshold_box, 2)

        _ml.addWidget(_mid_top)
        _ml.addSpacing(1)

        self.lbl_calc_target = QLabel("计算目标：计算总水头损失")
        self.lbl_calc_target.setStyleSheet("color:#00796B;font-weight:bold;")
        _ml.addWidget(self.lbl_calc_target)
        _ml.addStretch()

        _c1_lay.addWidget(col_m, 4)
        _c1_lay.addWidget(_vsep())

        # ── 右栏：转弯控制参数 ──
        col_r = QWidget()
        _rl = QVBoxLayout(col_r)
        _rl.setContentsMargins(10, 0, 0, 0)
        _rl.setSpacing(1)

        _rl.addWidget(_lbl_with_star("平面转弯半径倍数 (R=nD):", "#1565C0"))
        self.edit_turn_n = LineEdit(); self.edit_turn_n.setText("3.0"); self.edit_turn_n.setFixedWidth(50)
        self.edit_turn_n.setStyleSheet("LineEdit { border: 1.5px dashed #1565C0; background: #E3F2FD; }")
        self.edit_turn_n.textChanged.connect(self._on_turn_n_edited_by_user)
        self.edit_turn_n.textChanged.connect(self._on_turn_n_changed)
        self.edit_turn_n.editingFinished.connect(self._on_turn_n_confirmed)
        _lbl_tn_hint = QLabel("(请确认倍数)")
        _lbl_tn_hint.setStyleSheet("color:#FF6600;font-size:12px;")
        _rl.addWidget(_hrow(self.edit_turn_n, _lbl_tn_hint, protect_height=True))
        _rl.addSpacing(1)

        _rl.addWidget(QLabel("平面转弯半径 R (m):"))
        self.edit_turn_R = LineEdit()
        self.edit_turn_R.setPlaceholderText("自动计算")
        self.edit_turn_R.setFixedWidth(70)
        self.edit_turn_R.setStyleSheet("LineEdit { border: 1px solid #90CAF9; background: #E3F2FD; }")
        self.edit_turn_R.textChanged.connect(self._on_turn_R_changed)
        self.edit_turn_R.editingFinished.connect(self._on_turn_R_confirmed)
        self.lbl_turn_R_status = QLabel("← 可直接覆盖 R")
        self.lbl_turn_R_status.setStyleSheet("color:#888;font-size:12px;")
        self.lbl_turn_R_status.setToolTip("可直接输入覆盖 R，修改后会自动反推平面转弯半径倍数 n。")
        _rl.addWidget(_hrow(self.edit_turn_R, self.lbl_turn_R_status))

        self.lbl_turn_R = QLabel("R = --  (请确认倍数)")
        self.lbl_turn_R.setStyleSheet("color:#1565C0;font-size:12px;")
        self.lbl_turn_R.setWordWrap(True)
        self.lbl_turn_R.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        self.btn_turn_R_details = PushButton("明细")
        self.btn_turn_R_details.setFixedWidth(52)
        self.btn_turn_R_details.setToolTip("查看 Excel/水面线半径完整清单")
        self.btn_turn_R_details.clicked.connect(self._show_excel_turn_radius_details)
        self.btn_turn_R_details.hide()
        _turn_r_row = QWidget()
        _turn_r_lay = QHBoxLayout(_turn_r_row)
        _turn_r_lay.setContentsMargins(0, 0, 0, 0)
        _turn_r_lay.setSpacing(6)
        _turn_r_lay.addWidget(self.lbl_turn_R, 1)
        _turn_r_lay.addWidget(self.btn_turn_R_details)
        _rl.addWidget(_turn_r_row)
        _rl.addSpacing(1)
        _rl.addStretch()

        _c1_lay.addWidget(col_r, 3)
        card1_lay.addWidget(params_row)

        lay.addWidget(card1)

        # ========== Card 2: 渐变段与流速参数 (QGroupBox) ==========
        card2 = QGroupBox("渐变段与流速参数")
        b2 = QVBoxLayout(card2)
        b2.setContentsMargins(10, 6, 10, 6)
        b2.setSpacing(4)

        # ---- 进口 浅色底色框 ----
        inlet_box = QFrame()
        inlet_box.setObjectName("siphonInletBox")
        inlet_box.setStyleSheet(
            "QFrame#siphonInletBox { background:#F9FAFB;"
            " border:1px solid #ECEEF2; border-radius:4px; }"
        )
        ibl = QVBoxLayout(inlet_box)
        ibl.setContentsMargins(10, 6, 10, 6)
        ibl.setSpacing(2)

        lbl_inlet_sec = QLabel("  ▸ 进口")
        lbl_inlet_sec.setStyleSheet(f"font-weight:bold;color:{T1};font-size:11px;")
        ibl.addWidget(lbl_inlet_sec)

        # 进口 Row 1: 渐变段型式 + ξ₁ + 始端流速v₁
        inlet_r1 = QHBoxLayout(); inlet_r1.setSpacing(6)
        inlet_r1.addWidget(QLabel("渐变段型式:"))
        self.combo_inlet_type = ComboBox()
        self.combo_inlet_type.addItems(GRADIENT_TYPE_OPTIONS)
        self.combo_inlet_type.setFixedWidth(140)
        self.combo_inlet_type.currentTextChanged.connect(self._on_inlet_type_changed)
        inlet_r1.addWidget(self.combo_inlet_type)
        self.lbl_inlet_type_hint = QLabel("")
        self.lbl_inlet_type_hint.setStyleSheet("color:#0066CC;font-size:12px;")
        inlet_r1.addWidget(self.lbl_inlet_type_hint)
        btn_inlet_coeff_ref = PushButton("参考系数表")
        btn_inlet_coeff_ref.setMinimumWidth(110)
        btn_inlet_coeff_ref.setToolTip("查看表L.1.2 倒虹吸进口渐变段局部损失系数")
        btn_inlet_coeff_ref.clicked.connect(lambda: L12CoeffRefDialog(self).exec())
        inlet_r1.addWidget(btn_inlet_coeff_ref)
        inlet_r1.addWidget(QLabel("渐变段系数 ξ₁:"))
        self.edit_xi_inlet = LineEdit(); self.edit_xi_inlet.setText("0.0"); self.edit_xi_inlet.setFixedWidth(80)
        self.edit_xi_inlet.setToolTip("进口渐变段系数 ξ₁，仅用于 ΔZ1；进水口构件系数请在结构段表中设置")
        inlet_r1.addWidget(self.edit_xi_inlet)
        self.lbl_xi_inlet_hint = QLabel("")
        self.lbl_xi_inlet_hint.setStyleSheet("color:#0066CC;font-size:12px;")
        inlet_r1.addWidget(self.lbl_xi_inlet_hint)
        inlet_r1.addWidget(QLabel("始端流速v₁(m/s):"))
        self.edit_v1 = LineEdit(); self.edit_v1.setPlaceholderText("留空=0"); self.edit_v1.setFixedWidth(80)
        self.edit_v1.textChanged.connect(self._on_v_channel_in_changed)
        inlet_r1.addWidget(self.edit_v1)
        self.lbl_v1_hint = QLabel("(上游邻接断面流速)")
        self.lbl_v1_hint.setStyleSheet("color:#FF6600;font-size:12px;")
        inlet_r1.addWidget(self.lbl_v1_hint)
        # v1_inc 加大流量输入框（默认隐藏）
        self.edit_v1_inc = LineEdit()
        self.edit_v1_inc.setPlaceholderText("加大流量")
        self.edit_v1_inc.setFixedWidth(80)
        self.edit_v1_inc.setVisible(False)
        inlet_r1.addWidget(self.edit_v1_inc)
        self.lbl_v1_inc = QLabel("← v₁加大")
        self.lbl_v1_inc.setStyleSheet("color:#FF6600;font-size:11px;")
        self.lbl_v1_inc.setVisible(False)
        inlet_r1.addWidget(self.lbl_v1_inc)
        inlet_r1.addStretch()
        ibl.addLayout(inlet_r1)

        # 进口 Row 1.5: 直线扭曲面扭转角（仅选中直线扭曲面时显示）
        self._twist_in_row = QWidget()
        _ti_lay = QHBoxLayout(self._twist_in_row)
        _ti_lay.setContentsMargins(0, 0, 0, 0); _ti_lay.setSpacing(6)
        _ti_lay.addWidget(QLabel("扭转角θ₁(°):"))
        self.edit_twist_angle_inlet = LineEdit()
        self.edit_twist_angle_inlet.setFixedWidth(72)
        self.edit_twist_angle_inlet.setPlaceholderText("留空取均值")
        self.edit_twist_angle_inlet.textChanged.connect(self._update_inlet_twist_xi)
        _ti_lay.addWidget(self.edit_twist_angle_inlet)
        _ti_lbl = QLabel("(15°~37°，留空则取均值 0.20)")
        _ti_lbl.setStyleSheet("color:#0066CC;font-size:11px;")
        _ti_lay.addWidget(_ti_lbl)
        _ti_lay.addStretch()
        self._twist_in_row.setVisible(False)
        ibl.addWidget(self._twist_in_row)
        self.combo_inlet_type.setCurrentText("直线扭曲面")

        # 进口 Row 2: v₂策略 + 末端流速v₂
        inlet_r2 = QHBoxLayout(); inlet_r2.setSpacing(6)
        inlet_r2.addWidget(QLabel("v₂策略:"))
        self.combo_v2_strategy = ComboBox()
        self.combo_v2_strategy.addItems(V2_STRATEGY_OPTIONS)
        self.combo_v2_strategy.setFixedWidth(180)
        self.combo_v2_strategy.currentTextChanged.connect(self._on_v2_strategy_changed)
        inlet_r2.addWidget(self.combo_v2_strategy)
        self.lbl_v2_strategy_hint = QLabel("(推荐)")
        self.lbl_v2_strategy_hint.setStyleSheet("color:#00AA00;font-size:12px;")
        inlet_r2.addWidget(self.lbl_v2_strategy_hint)
        inlet_r2.addWidget(QLabel("末端流速v₂(m/s):"))
        self.edit_v2 = LineEdit(); self.edit_v2.setPlaceholderText("留空=管道流速"); self.edit_v2.setFixedWidth(120)
        self.edit_v2.setReadOnly(True)  # 自动策略下初始为readonly
        self.edit_v2.editingFinished.connect(self._validate_inlet_velocity)
        inlet_r2.addWidget(self.edit_v2)
        self.lbl_v2_hint = QLabel("(计算后自动填充: 管道流速)")
        self.lbl_v2_hint.setStyleSheet("color:#424242;font-size:12px;")
        inlet_r2.addWidget(self.lbl_v2_hint)
        # v2_inc 加大流量输入框（默认隐藏，仅在特定策略下显示）
        self.edit_v2_inc = LineEdit()
        self.edit_v2_inc.setPlaceholderText("加大流量")
        self.edit_v2_inc.setFixedWidth(80)
        self.edit_v2_inc.setVisible(False)
        inlet_r2.addWidget(self.edit_v2_inc)
        self.lbl_v2_inc = QLabel("← v₂加大")
        self.lbl_v2_inc.setStyleSheet("color:#FF6600;font-size:11px;")
        self.lbl_v2_inc.setVisible(False)
        inlet_r2.addWidget(self.lbl_v2_inc)
        inlet_r2.addStretch()
        ibl.addLayout(inlet_r2)

        b2.addWidget(inlet_box)

        # ---- 出口 浅色底色框 ----
        outlet_box = QFrame()
        outlet_box.setObjectName("siphonOutletBox")
        outlet_box.setStyleSheet(
            "QFrame#siphonOutletBox { background:#F9FAFB;"
            " border:1px solid #ECEEF2; border-radius:4px; }"
        )
        obl = QVBoxLayout(outlet_box)
        obl.setContentsMargins(10, 6, 10, 6)
        obl.setSpacing(2)

        lbl_outlet_sec = QLabel("  ▸ 出口")
        lbl_outlet_sec.setStyleSheet(f"font-weight:bold;color:{T1};font-size:11px;")
        obl.addWidget(lbl_outlet_sec)

        # 出口 Row 1: 渐变段型式 + ξ₂ + 始端流速v
        outlet_r1 = QHBoxLayout(); outlet_r1.setSpacing(6)
        outlet_r1.addWidget(QLabel("渐变段型式:"))
        self.combo_outlet_type = ComboBox()
        self.combo_outlet_type.addItems(GRADIENT_TYPE_OPTIONS)
        self.combo_outlet_type.setFixedWidth(140)
        self.combo_outlet_type.currentTextChanged.connect(self._on_outlet_type_changed)
        outlet_r1.addWidget(self.combo_outlet_type)
        self.lbl_outlet_type_hint = QLabel("")
        self.lbl_outlet_type_hint.setStyleSheet("color:#0066CC;font-size:12px;")
        outlet_r1.addWidget(self.lbl_outlet_type_hint)
        btn_outlet_coeff_ref = PushButton("参考系数表")
        btn_outlet_coeff_ref.setMinimumWidth(110)
        btn_outlet_coeff_ref.setToolTip("查看表L.1.2 倒虹吸出口渐变段局部损失系数")
        btn_outlet_coeff_ref.clicked.connect(lambda: L12CoeffRefDialog(self).exec())
        outlet_r1.addWidget(btn_outlet_coeff_ref)
        outlet_r1.addWidget(QLabel("渐变段系数 ξ₂:"))
        self.edit_xi_outlet = LineEdit(); self.edit_xi_outlet.setText("0.0"); self.edit_xi_outlet.setFixedWidth(80)
        self.edit_xi_outlet.setToolTip("出口渐变段系数 ξ₂，仅用于 ΔZ3；出水口构件系数请在结构段表中设置")
        outlet_r1.addWidget(self.edit_xi_outlet)
        self.lbl_xi_outlet_hint = QLabel("")
        self.lbl_xi_outlet_hint.setStyleSheet("color:#0066CC;font-size:12px;")
        outlet_r1.addWidget(self.lbl_xi_outlet_hint)
        outlet_r1.addWidget(QLabel("始端流速v(m/s):"))
        self.edit_v_out = LineEdit(); self.edit_v_out.setPlaceholderText("计算后自动填充"); self.edit_v_out.setFixedWidth(120)
        outlet_r1.addWidget(self.edit_v_out)
        self.lbl_vout_hint = QLabel("(=管道流速，无需填写)")
        self.lbl_vout_hint.setStyleSheet("color:#424242;font-size:12px;")
        outlet_r1.addWidget(self.lbl_vout_hint)
        outlet_r1.addStretch()
        obl.addLayout(outlet_r1)

        # 出口 Row 1.5: 直线扭曲面扭转角（仅选中直线扭曲面时显示）
        self._twist_out_row = QWidget()
        _to_lay = QHBoxLayout(self._twist_out_row)
        _to_lay.setContentsMargins(0, 0, 0, 0); _to_lay.setSpacing(6)
        _to_lay.addWidget(QLabel("扭转角θ₂(°):"))
        self.edit_twist_angle_outlet = LineEdit()
        self.edit_twist_angle_outlet.setFixedWidth(72)
        self.edit_twist_angle_outlet.setPlaceholderText("留空取均值")
        self.edit_twist_angle_outlet.textChanged.connect(self._update_outlet_twist_xi)
        _to_lay.addWidget(self.edit_twist_angle_outlet)
        _to_lbl = QLabel("(10°~17°，留空则取均值 0.40)")
        _to_lbl.setStyleSheet("color:#0066CC;font-size:11px;")
        _to_lay.addWidget(_to_lbl)
        _to_lay.addStretch()
        self._twist_out_row.setVisible(False)
        obl.addWidget(self._twist_out_row)
        self.combo_outlet_type.setCurrentText("直线扭曲面")

        # 出口 Row 2: 末端流速v₃
        outlet_r2 = QHBoxLayout(); outlet_r2.setSpacing(6)
        outlet_r2.addWidget(QLabel("末端流速v₃(m/s):"))
        self.edit_v3 = LineEdit(); self.edit_v3.setPlaceholderText("留空=0"); self.edit_v3.setFixedWidth(80)
        outlet_r2.addWidget(self.edit_v3)
        self.lbl_v3_hint = QLabel("(下游邻接断面流速)")
        self.lbl_v3_hint.setStyleSheet("color:#FF6600;font-size:12px;")
        outlet_r2.addWidget(self.lbl_v3_hint)
        # v3_inc 加大流量输入框（默认隐藏）
        self.edit_v3_inc = LineEdit()
        self.edit_v3_inc.setPlaceholderText("加大流量")
        self.edit_v3_inc.setFixedWidth(80)
        self.edit_v3_inc.setVisible(False)
        outlet_r2.addWidget(self.edit_v3_inc)
        self.lbl_v3_inc = QLabel("← v₃加大")
        self.lbl_v3_inc.setStyleSheet("color:#FF6600;font-size:11px;")
        self.lbl_v3_inc.setVisible(False)
        outlet_r2.addWidget(self.lbl_v3_inc)
        outlet_r2.addStretch()
        obl.addLayout(outlet_r2)

        b2.addWidget(outlet_box)

        lay.addWidget(card2)
        lay.addStretch(1)

    def _build_segments_tab(self, parent):
        lay = QVBoxLayout(parent)
        lay.setContentsMargins(2, 2, 2, 2)
        lay.setSpacing(3)

        # 工具栏 —— 第一行：DXF 导入 / 清空操作
        tb1 = QHBoxLayout()
        tb1.setSpacing(4)
        lbl = QLabel("结构段列表")
        lbl.setStyleSheet(f"font-size:12px;font-weight:bold;color:{T1};")
        tb1.addWidget(lbl)

        self.lbl_seg_status = QLabel("")
        self.lbl_seg_status.setStyleSheet(f"color:{T2};font-size:12px;")
        tb1.addWidget(self.lbl_seg_status)
        tb1.addStretch()

        # 平面组
        btn_dxf_plan = PushButton("导入平面DXF"); btn_dxf_plan.clicked.connect(self._import_plan_dxf)
        btn_dxf_plan.setToolTip("从DXF文件导入平面多段线（工程坐标：X=东, Y=北）")
        self.btn_reverse_plan = PushButton("平面反向"); self.btn_reverse_plan.clicked.connect(self._reverse_plan_dxf)
        self.btn_reverse_plan.setToolTip("按当前平面特征点反转首尾方向，并重建平面段")
        btn_undo_plan = PushButton("撤回平面"); btn_undo_plan.clicked.connect(self._undo_plan_import)
        btn_undo_plan.setToolTip("撤回上一次平面DXF导入操作")
        btn_clr_plan = PushButton("清空平面"); btn_clr_plan.clicked.connect(self._clear_plan_data)
        btn_clr_plan.setToolTip("清空所有平面数据（DXF导入的平面段和特征点）")
        for w in [btn_dxf_plan, self.btn_reverse_plan, btn_undo_plan, btn_clr_plan]:
            tb1.addWidget(w)
        self.btn_reverse_plan.hide()

        # 分隔符
        _sep1 = QFrame(); _sep1.setFrameShape(QFrame.Shape.VLine); _sep1.setFrameShadow(QFrame.Shadow.Sunken)
        tb1.addWidget(_sep1)

        # 纵断面组
        btn_dxf_long = PushButton("导入纵断面DXF"); btn_dxf_long.clicked.connect(self._import_dxf)
        btn_dxf_long.setToolTip("从DXF文件导入纵断面多段线")
        btn_clr_long = PushButton("清空纵断面"); btn_clr_long.clicked.connect(self._clear_longitudinal)
        for w in [btn_dxf_long, btn_clr_long]:
            tb1.addWidget(w)

        lay.addLayout(tb1)

        # 工具栏 —— 第二行：构件操作 / 表格操作
        tb2 = QHBoxLayout()
        tb2.setSpacing(4)

        # 添加构件组
        btn_add_pipe = PushButton("添加管身段"); btn_add_pipe.clicked.connect(self._add_segment_dialog)
        btn_add_common = PushButton("添加通用构件"); btn_add_common.clicked.connect(self._add_common_segment_dialog)
        btn_add_ptrans = PushButton("管道渐变段"); btn_add_ptrans.clicked.connect(self._add_pipe_transition)
        btn_add_ptrans.setToolTip("插入压力管道渐变段 ξjb（收缩0.05/扩散0.10），双击可切换类型")
        btn_edit_nodes = PushButton("编辑纵断面节点"); btn_edit_nodes.clicked.connect(self._toggle_long_nodes_editor)
        btn_default = PushButton("补齐通用构件"); btn_default.clicked.connect(self._ensure_default_common_segments)
        for w in [btn_add_pipe, btn_add_common, btn_add_ptrans, btn_edit_nodes, btn_default]:
            tb2.addWidget(w)

        # 分隔符
        _sep2 = QFrame(); _sep2.setFrameShape(QFrame.Shape.VLine); _sep2.setFrameShadow(QFrame.Shadow.Sunken)
        tb2.addWidget(_sep2)

        # 表格操作组
        btn_del = PushButton("删除"); btn_del.clicked.connect(self._del_segment)
        btn_up = PushButton("↑"); btn_up.setFixedWidth(30); btn_up.clicked.connect(self._move_seg_up)
        btn_dn = PushButton("↓"); btn_dn.setFixedWidth(30); btn_dn.clicked.connect(self._move_seg_down)
        for w in [btn_del, btn_up, btn_dn]:
            tb2.addWidget(w)
        tb2.addStretch()

        lay.addLayout(tb2)

        # 示例数据提示标签
        self.seg_hint_label = QLabel("💡 当前纵断面为示例数据")
        self.seg_hint_label.setStyleSheet("background: #FFF8E1; color: #E65100; padding: 6px; border-radius: 4px; font-size: 12px;")
        self.seg_hint_label.setVisible(False)
        lay.addWidget(self.seg_hint_label)

        # 结构段表格
        self.seg_table = QTableWidget(0, len(SEG_HEADERS))
        self.seg_table.setHorizontalHeaderLabels(SEG_HEADERS)
        _hdr = self.seg_table.horizontalHeader()
        _hdr.setSectionResizeMode(QHeaderView.Stretch)   # 其余列均分剩余空间
        _hdr.setStretchLastSection(False)
        # 类型列固定140px（完整显示"进水口(进口稍微修圆)"），锁定列固定50px
        _hdr.setSectionResizeMode(2, QHeaderView.Fixed)
        self.seg_table.setColumnWidth(2, 140)
        _hdr.setSectionResizeMode(11, QHeaderView.Fixed)
        self.seg_table.setColumnWidth(11, 50)
        self.seg_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.seg_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.seg_table.setAlternatingRowColors(True)
        self.seg_table.setFont(QFont("Microsoft YaHei", 10))
        self.seg_table.verticalHeader().setDefaultSectionSize(26)
        self.seg_table.doubleClicked.connect(self._on_seg_double_click)
        lay.addWidget(self.seg_table)

        # 纵断面节点编辑入口收进结构段信息页，默认折叠避免打断主流程
        self.long_nodes_editor_group = QGroupBox("纵断面节点编辑")
        self.long_nodes_editor_group.setVisible(False)
        self._build_long_nodes_tab(self.long_nodes_editor_group)
        lay.addWidget(self.long_nodes_editor_group)

        # 颜色图例
        legend_lay = QHBoxLayout()
        legend_lay.setSpacing(12)
        for label_text, color in [("■ 通用构件", "#B8860B"), ("■ 平面段", "#4169E1"),
                                   ("■ 纵断面段", "#228B22"), ("■ 示例数据", "#999999")]:
            lbl = QLabel(label_text)
            lbl.setStyleSheet(f"color:{color};font-size:12px;")
            legend_lay.addWidget(lbl)
        legend_lay.addStretch()
        lay.addLayout(legend_lay)

        # 操作说明面板
        info_grp = QGroupBox("操作说明")
        info_lay = QVBoxLayout(info_grp)
        info_lay.setContentsMargins(8, 4, 8, 4)
        info_text = (
            "1. 点击\"导入平面DXF\"可从CAD文件导入平面多段线（工程坐标）\n"
            "2. 点击\"导入纵断面DXF\"可从CAD文件导入纵断面多段线\n"
            "3. 支持三种计算模式：仅平面 / 仅纵断面 / 平面+纵断面（独立叠加）\n"
            "4. 点击\"添加管身段\"手动添加直管/弯管/折管\n"
            "5. 启动已显示进水口、拦污栅、闸门槽、旁通管、管道渐变段、其他、出水口，导入任一DXF后可直接参与完整计算\n"
            "6. 点击\"编辑纵断面节点\"可维护桩号、高程、竖曲线半径、转弯类型和转角\n"
            "7. 双击表格行可编辑该行数据\n"
            "8. 使用↑↓按钮可调整顺序（首末行除外）\n"
            "9. 表格分三区：通用构件(黄) → 平面段(蓝) → 纵断面段(绿)\n"
            "10. DXF导入的平面段可手动删除；推求水面线提取的平面段不可删除"
        )
        info_lbl = QLabel(info_text)
        info_lbl.setStyleSheet(f"color:{T2};font-size:12px;")
        info_lbl.setWordWrap(True)
        info_lay.addWidget(info_lbl)
        lay.addWidget(info_grp)

    def _build_long_nodes_tab(self, parent):
        lay = QVBoxLayout(parent)
        lay.setContentsMargins(2, 2, 2, 2)
        lay.setSpacing(3)

        tb = QHBoxLayout()
        tb.setSpacing(4)
        lbl = QLabel("纵断面变坡点")
        lbl.setStyleSheet(f"font-size:12px;font-weight:bold;color:{T1};")
        tb.addWidget(lbl)
        tb.addStretch()
        btn_add = PushButton("添加"); btn_add.clicked.connect(self._add_long_node)
        btn_del = PushButton("删除"); btn_del.clicked.connect(self._del_long_node)
        btn_dxf = PushButton("导入纵断面DXF"); btn_dxf.clicked.connect(self._import_dxf)
        btn_clr = PushButton("清空"); btn_clr.clicked.connect(self._clear_long_nodes)
        for w in [btn_add, btn_del, btn_dxf, btn_clr]:
            tb.addWidget(w)
        lay.addLayout(tb)

        # 示例数据提示标签
        self.long_hint_label = QLabel("💡 当前显示示例数据，可导入DXF替换")
        self.long_hint_label.setStyleSheet("background: #FFF8E1; color: #E65100; padding: 6px; border-radius: 4px; font-size: 12px;")
        self.long_hint_label.setVisible(False)
        lay.addWidget(self.long_hint_label)

        self.long_table = QTableWidget(0, len(LONG_NODE_HEADERS))
        self.long_table.setHorizontalHeaderLabels(LONG_NODE_HEADERS)
        self.long_table.horizontalHeader().setStretchLastSection(False)
        self.long_table.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
        self.long_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.long_table.setAlternatingRowColors(True)
        self.long_table.setFont(QFont("Microsoft YaHei", 10))
        self.long_table.verticalHeader().setDefaultSectionSize(26)
        self.long_table.cellChanged.connect(self._on_long_table_edited)
        self.long_table.currentCellChanged.connect(self._on_long_current_cell_changed)
        undo_sc = QShortcut(QKeySequence.StandardKey.Undo, self.long_table)
        undo_sc.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        undo_sc.activated.connect(self._undo_long_table)
        redo_sc = QShortcut(QKeySequence.StandardKey.Redo, self.long_table)
        redo_sc.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        redo_sc.activated.connect(self._redo_long_table)
        lay.addWidget(self.long_table)

    def _toggle_long_nodes_editor(self):
        """展开或收起结构段页内的纵断面节点编辑区。"""
        if not hasattr(self, 'long_nodes_editor_group'):
            return
        self.long_nodes_editor_group.setVisible(
            not self.long_nodes_editor_group.isVisible()
        )

    # ---- C: 操作栏 ----
    def _build_operation_bar(self, parent_lay):
        bar = QHBoxLayout()
        bar.setSpacing(6)

        bar.addWidget(QLabel("名称:"))
        self.edit_name = LineEdit(); self.edit_name.setPlaceholderText("倒虹吸"); self.edit_name.setFixedWidth(100)
        bar.addWidget(self.edit_name)

        if self._show_case_management and self.case_manager:
            from .case_selector import CaseSelector
            self.case_selector = CaseSelector(self.case_manager, self)
            self.case_selector.case_selected.connect(self._on_case_selected)
            self.case_selector.case_changed.connect(self._mark_dirty)
            bar.addSpacing(10)
            bar.addWidget(self.case_selector)

        bar.addStretch()

        self.clear_result_button = PushButton("清空结果")
        self.clear_result_button.setEnabled(False)
        self.clear_result_button.clicked.connect(self._clear_results)
        bar.addWidget(self.clear_result_button)

        self.export_result_button = PushButton("导出Word")
        self.export_result_button.setEnabled(False)
        self.export_result_button.clicked.connect(self._export_word)
        bar.addWidget(self.export_result_button)

        btn_calc = PrimaryPushButton("计算")
        btn_calc.setFixedWidth(100)
        btn_calc.clicked.connect(self._execute_calculation)
        bar.addWidget(btn_calc)

        parent_lay.addLayout(bar)

    # ---- 计算结果Tab（与基本参数/结构段信息/纵断面节点并列） ----
    def _build_result_tab(self, parent):
        lay = QVBoxLayout(parent)
        lay.setContentsMargins(2, 2, 2, 2)
        lay.setSpacing(2)

        # 结果子标签页（占满剩余空间）
        self.result_notebook = QTabWidget()
        lay.addWidget(self.result_notebook, 1)

        # Sub-Tab1: 结果汇总
        t1 = QWidget()
        t1l = QVBoxLayout(t1); t1l.setContentsMargins(2, 2, 2, 2)
        self.summary_text = QTextEdit()
        self.summary_text.setReadOnly(True)
        self.summary_text.setFont(QFont("Consolas", 10))
        t1l.addWidget(self.summary_text)
        self.result_notebook.addTab(t1, "结果汇总")

        # Sub-Tab2: 详细计算过程
        t2 = QWidget()
        t2l = QVBoxLayout(t2); t2l.setContentsMargins(2, 2, 2, 2)
        self.detail_text = QTextEdit()
        self.detail_text.setReadOnly(True)
        self.detail_text.setFont(QFont("Consolas", 10))
        t2l.addWidget(self.detail_text)
        self.result_notebook.addTab(t2, "详细计算过程")

        # Sub-Tab3: 计算公式（离线公式）
        self.formula_view = create_web_view()
        self.formula_view.setHtml(self._build_formula_html())
        self.result_notebook.addTab(self.formula_view, "计算公式")

        self._show_help()

    @staticmethod
    def _build_formula_html():
        """生成计算公式页面HTML（离线公式）"""
        return r'''<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<style>
*{margin:0;padding:0;box-sizing:border-box;}
body{
  font-family:"Segoe UI Variable","Segoe UI","Microsoft YaHei UI",sans-serif;
  background:linear-gradient(135deg,#e3f0ff 0%,#f0e6ff 100%);
  color:#1a1a1a; padding:20px 18px; min-height:100vh;
}
.group-header{
  display:flex;align-items:center;gap:8px;
  padding:10px 16px;margin-bottom:12px;
  background:linear-gradient(90deg,#0067c0,#005ba1);
  border-radius:6px;color:#fff;font-size:14px;font-weight:600;
}
.group-header svg{width:18px;height:18px;fill:#fff;}
.card{
  background:rgba(255,255,255,.72);
  backdrop-filter:blur(40px) saturate(1.6);
  -webkit-backdrop-filter:blur(40px) saturate(1.6);
  border:1px solid rgba(255,255,255,.85);
  border-radius:8px;padding:16px 20px;margin-bottom:10px;
  box-shadow:0 2px 8px rgba(0,0,0,.06),0 0 1px rgba(0,0,0,.08);
  transition:box-shadow .2s,transform .15s;
}
.card:hover{
  box-shadow:0 4px 16px rgba(0,0,0,.10),0 0 1px rgba(0,0,0,.12);
  transform:translateY(-1px);
}
.card-label{
  font-size:12px;font-weight:600;color:#0067c0;
  margin-bottom:6px;display:flex;align-items:center;gap:6px;
}
.card-label .dot{
  width:6px;height:6px;border-radius:50%;background:#0067c0;
}
.card .katex-display{margin:6px 0 0 0!important;}
.card .katex{font-size:1.15em;color:#1a1a1a;}
.card .note{
  font-size:13px;color:#333;margin-top:6px;
  padding-left:12px;border-left:2px solid #0067c0;
}
.group{margin-bottom:20px;}
</style>
</head>
<body>

<div class="group">
  <div class="group-header">
    <svg viewBox="0 0 24 24"><path d="M12 2C6.48 2 2 6.48 2 12s4.48 10 10 10 10-4.48 10-10S17.52 2 12 2zm-1 17.93c-3.94-.49-7-3.85-7-7.93 0-.62.08-1.22.21-1.79L9 15v1c0 1.1.9 2 2 2v1.93z"/></svg>
    水力计算基本公式
  </div>
  <div class="card">
    <div class="card-label"><span class="dot"></span>谢才公式（Chézy）</div>
    <p>C = R<sup>1/6</sup> / n</p>
  </div>
  <div class="card">
    <div class="card-label"><span class="dot"></span>沿程水头损失</div>
    <p>h<sub>f</sub> = L v² / (C² R)</p>
  </div>
  <div class="card">
    <div class="card-label"><span class="dot"></span>局部水头损失</div>
    <p>h<sub>j</sub> = Σ ξ<sub>i</sub> v² / (2g)</p>
  </div>
  <div class="card">
    <div class="card-label"><span class="dot"></span>总水头损失</div>
    <p>ΔZ = ΔZ₁ + ΔZ₂ − ΔZ₃</p>
    <div class="note">ΔZ₁ = 进口渐变段水面落差（由 ξ₁ 参与）；ΔZ₂ = 管道段总损失（沿程 + 管道局部，含进出水口构件）；ΔZ₃ = 出口渐变段净回升水头（由 ξ₂ 参与，取减号）</div>
  </div>
</div>

<div class="group">
  <div class="group-header">
    <svg viewBox="0 0 24 24"><path d="M12 2l3.09 6.26L22 9.27l-5 4.87 1.18 6.88L12 17.77l-6.18 3.25L7 14.14 2 9.27l6.91-1.01L12 2z"/></svg>
    平面 / 纵断面独立叠加口径
  </div>
  <div class="card">
    <div class="card-label"><span class="dot"></span>平面局部损失</div>
    <p>Σ ξ<sub>平面</sub> = Σ<sub>i</sub> ξ<sub>平面,i</sub></p>
    <div class="note">平面弯管/折管按平面特征点的转角和半径独立查表</div>
  </div>
  <div class="card">
    <div class="card-label"><span class="dot"></span>纵断面局部损失</div>
    <p>Σ ξ<sub>纵断面</sub> = Σ<sub>j</sub> ξ<sub>纵断面,j</sub></p>
    <div class="note">纵断面竖向弯管/折管按纵断面节点独立查表</div>
  </div>
  <div class="card">
    <div class="card-label"><span class="dot"></span>沿程长度来源</div>
    <p>L = 纵断面实长；缺少纵断面时采用平面总长</p>
    <div class="note">沿程损失只计算一次，不随平面和纵断面重复叠加</div>
  </div>
  <div class="card">
    <div class="card-label"><span class="dot"></span>管身局部系数</div>
    <p>Σ ξ<sub>局部</sub> = Σ ξ<sub>平面</sub> + Σ ξ<sub>纵断面</sub> + Σ ξ<sub>通用</sub></p>
    <div class="note">平面与纵断面不合并成三维复合弯道</div>
  </div>
</div>

<div class="group">
  <div class="group-header">
    <svg viewBox="0 0 24 24"><path d="M19 3H5c-1.1 0-2 .9-2 2v14c0 1.1.9 2 2 2h14c1.1 0 2-.9 2-2V5c0-1.1-.9-2-2-2zm-7 14H7v-2h5v2zm3-4H7v-2h8v2zm0-4H7V7h8v2z"/></svg>
    局部阻力系数公式（附录 L）
  </div>
  <div class="card">
    <div class="card-label"><span class="dot"></span>弯管局部阻力系数（表 L.1.4-3 / L.1.4-4）</div>
    <p>ξ = ξ₉₀ × γ</p>
    <div class="note">ξ₉₀：查表 L.1.4-3，按 R/D₀ 线性插值；γ：查表 L.1.4-4，按弯管圆心角 θ 线性插值</div>
  </div>
  <div class="card">
    <div class="card-label"><span class="dot"></span>折管局部阻力系数</div>
    <p>ζ = 0.9457 sin²(θ/2) + 2.047 sin⁴(θ/2)</p>
    <div class="note">θ 为折管折角（度）</div>
  </div>
  <div class="card">
    <div class="card-label"><span class="dot"></span>拦污栅局部阻力系数 — 无独立支墩（公式 L.1.4-2）</div>
    <p>ξ<sub>s</sub> = β₁ (s₁/b₁)<sup>4/3</sup> sin α</p>
    <div class="note">β₁：栅条形状系数（表 L.1.4-1）；s₁：栅条厚度；b₁：栅条间距；α：栅面倾角</div>
  </div>
  <div class="card">
    <div class="card-label"><span class="dot"></span>拦污栅局部阻力系数 — 有独立支墩（公式 L.1.4-3）</div>
    <p>ξ<sub>s</sub> = [β₁ (s₁/b₁)<sup>4/3</sup> + β₂ (s₂/b₂)<sup>4/3</sup>] sin α</p>
    <div class="note">β₂：支墩形状系数；s₂：支墩厚度；b₂：支墩净距</div>
  </div>
  <div class="card">
    <div class="card-label"><span class="dot"></span>出水口构件局部阻力系数</div>
    <p>ξ<sub>c</sub> = (1 − ω<sub>g</sub>/ω<sub>q</sub>)²</p>
    <div class="note">ω<sub>g</sub>：管道断面积 = Q/v；ω<sub>q</sub>：下游明渠断面积；该系数计入 ΔZ₂，不替代出口渐变段系数 ξ₂</div>
  </div>
  <div class="card">
    <div class="card-label"><span class="dot"></span>管道渐变段局部阻力系数</div>
    <p>ξ<sub>jb</sub> = 0.05（收缩）；0.10（扩散且扩散角 ≤ 10°）</p>
    <div class="note">GB 50288-2018 附录 L 第 4 条</div>
  </div>
</div>


</body>
</html>'''

    def _show_help(self):
        lines = [
            "=" * 60,
            "  倒虹吸水力计算 — 使用说明",
            "=" * 60, "",
            "操作步骤：",
            "  1. 设置全局参数（设计流量、拟定流速、糙率）",
            "  2. 设置进口/出口渐变段型式和系数 ξ₁、ξ₂",
            "  3. 设置进出口流速（v₁、v₃）和v₂策略",
            "  4. 管理结构段（通用构件 + 管身段）",
            "  5. 输入纵断面变坡点（手动或导入DXF）",
            "  6. 点击「计算」执行水力计算", "",
            "结构段操作说明：",
            "  1. 点击\"导入DXF\"可从CAD文件导入管道几何",
            "  2. 点击\"添加管身段\"手动添加直管/弯管/折管",
            "  3. 点击\"添加通用构件\"可自定义添加构件（如镇墩、排气阀等）",
            "  4. 双击表格行可编辑该行数据",
            "  5. 使用↑↓按钮可调整顺序（首末行除外）",
            "  6. 表格分三区：通用构件(黄) → 平面段(蓝) → 纵断面段(绿)",
            "  7. 通用构件：进水口、拦污栅、闸门槽、旁通管、其他、出水口（均计入 ΔZ2 的局部损失）",
            "  8. 管身段：直管、弯管、折管（涉及几何线形和水头损失计算）",
            "  9. 初始纵断面数据为示例（灰色显示），导入DXF或手动添加后将自动替换", "",
            "功能特性：",
            "  - 管道可视化（纵断面/平面视图，支持缩放平移）",
            "  - 7种专业对话框（进出水口、拦污栅、弯管等）",
            "  - DXF导入纵断面多段线",
            "  - 计算完成自动回填流速值",
            "  - 水损阈值超限提醒",
            "  - 支持从推求水面线模块导入参数",
            "=" * 60,
        ]
        self.detail_text.setPlainText("\n".join(lines))

    # ================================================================
    # 外部接口（与推求水面线联动）
    # ================================================================
    def set_params(self, skip_confirm=False, **kwargs):
        """从外部（推求水面线模块）设置参数
        
        Args:
            skip_confirm: 跳过确认对话框（用于窗口初始化期间）
            **kwargs: 参数字典
        """
        if 'Q' in kwargs:
            self.edit_Q.setText(f"{kwargs['Q']:.4f}")
            self.edit_Q.setStyleSheet("color:#0066CC;")
            self.lbl_Q_hint.setText("(已从主表导入)")
        if 'n' in kwargs or 'roughness_n' in kwargs:
            n_val = kwargs.get('n') or kwargs.get('roughness_n')
            if n_val is not None:
                self.edit_n.setText(f"{n_val:.4f}")
                self.edit_n.setStyleSheet("color:#0066CC;")
                self.lbl_n_hint.setText("(已从主表导入)")
        if 'v_guess' in kwargs:
            self._syncing = True
            self.edit_v.setText(f"{kwargs['v_guess']:.4f}")
            self._syncing = False
            self.edit_v.setStyleSheet(f"LineEdit {{ border: 1.5px solid orange; }}")
            self.lbl_v_hint.setText("(已从主表导入, 请确认)")
            self.lbl_v_hint.setStyleSheet(f"color:#CC6600;font-size:12px;")
        if 'D_override' in kwargs:
            d_override_val = self._parse_optional_float(kwargs.get('D_override'))
            if d_override_val is not None and d_override_val > 0:
                if not self.cb_D_override.isChecked():
                    self.cb_D_override.setChecked(True)
                self.edit_D_override.setVisible(True)
                self.edit_D_override.setText(f"{d_override_val:g}")

        # 渐变段型式（需在设置系数之前，因为型式变化会触发系数更新）
        if 'inlet_type' in kwargs and SIPHON_AVAILABLE:
            gt = kwargs['inlet_type']
            if isinstance(gt, str):
                self.combo_inlet_type.setCurrentText(gt)
            else:
                name = GRADIENT_TYPE_MAP_REV.get(gt, "无")
                self.combo_inlet_type.setCurrentText(name)
            self.lbl_inlet_type_hint.setText("(已从主表导入)")
        if 'outlet_type' in kwargs and SIPHON_AVAILABLE:
            gt = kwargs['outlet_type']
            if isinstance(gt, str):
                self.combo_outlet_type.setCurrentText(gt)
            else:
                name = GRADIENT_TYPE_MAP_REV.get(gt, "无")
                self.combo_outlet_type.setCurrentText(name)
            self.lbl_outlet_type_hint.setText("(已从主表导入)")

        # 系数（在型式之后设置，覆盖型式自动填充的值）
        if 'xi_inlet' in kwargs and kwargs['xi_inlet']:
            self.edit_xi_inlet.setText(f"{kwargs['xi_inlet']:.4f}")
            self.edit_xi_inlet.setStyleSheet("color:#0066CC;")
            self.lbl_xi_inlet_hint.setText("(已从主表导入)")
        if 'xi_outlet' in kwargs and kwargs['xi_outlet']:
            self.edit_xi_outlet.setText(f"{kwargs['xi_outlet']:.4f}")
            self.edit_xi_outlet.setStyleSheet("color:#0066CC;")
            self.lbl_xi_outlet_hint.setText("(已从主表导入)")

        # 进口断面参数（供断面参数计算v₂策略使用，仅B>0且h>0时设置）
        _sec_B = kwargs.get('inlet_section_B')
        _sec_h = kwargs.get('inlet_section_h')
        _sec_m = kwargs.get('inlet_section_m')
        if _sec_B is not None and _sec_B > 0 and _sec_h is not None and _sec_h > 0:
            self._section_B = _sec_B
            self._section_h = _sec_h
            self._section_m = _sec_m if _sec_m is not None else 0.0

        # 流速
        if 'v_channel_in' in kwargs and kwargs['v_channel_in']:
            self.edit_v1.setText(f"{kwargs['v_channel_in']:.4f}")
            self.edit_v1.setStyleSheet(f"color:#0066CC;")
            self.lbl_v1_hint.setText("(已导入上游邻接断面平均流速)")
            self.lbl_v1_hint.setStyleSheet(f"color:#0066CC;font-size:12px;")
            # 仅在 V1_PLUS_02 策略下联动更新 v₂
            self._on_v_channel_in_changed()
        if 'v_pipe_out' in kwargs and kwargs['v_pipe_out']:
            self.edit_v3.setText(f"{kwargs['v_pipe_out']:.4f}")
            self.edit_v3.setStyleSheet(f"color:#0066CC;")
            self.lbl_v3_hint.setText("(已导入下游邻接断面平均流速)")
            self.lbl_v3_hint.setStyleSheet(f"color:#0066CC;font-size:12px;")
        if 'v_channel_out' in kwargs and kwargs['v_channel_out']:
            self.edit_v_out.setText(f"{kwargs['v_channel_out']:.4f}")
            self.edit_v_out.setStyleSheet(f"color:#0066CC;")
            self.lbl_vout_hint.setText("(已从主表导入)")
            self.lbl_vout_hint.setStyleSheet(f"color:#0066CC;font-size:12px;")

        # 加大流量工况流速 v₁加大 / v₃加大（从批量计算结果透传）
        if 'v_channel_in_inc' in kwargs and kwargs['v_channel_in_inc']:
            self.edit_v1_inc.setText(f"{kwargs['v_channel_in_inc']:.4f}")
            self.edit_v1_inc.setStyleSheet(f"color:#0066CC;")
            self.lbl_v1_inc.setText("← v₁加大(已导入)")
            self.lbl_v1_inc.setStyleSheet("color:#0066CC;font-size:11px;")
        if 'v_pipe_out_inc' in kwargs and kwargs['v_pipe_out_inc']:
            self.edit_v3_inc.setText(f"{kwargs['v_pipe_out_inc']:.4f}")
            self.edit_v3_inc.setStyleSheet(f"color:#0066CC;")
            self.lbl_v3_inc.setText("← v₃加大(已导入)")
            self.lbl_v3_inc.setStyleSheet("color:#0066CC;font-size:11px;")

        # 平面转弯半径倍数（同步内部变量，与原版一致）
        if 'siphon_turn_radius_n' in kwargs and kwargs['siphon_turn_radius_n']:
            n_val = float(kwargs['siphon_turn_radius_n'])
            self._siphon_turn_radius_n = n_val
            self._syncing = True
            self.edit_turn_n.setText(str(n_val))
            self._syncing = False
            self._update_turn_n_style()
            self._update_turn_R()

        # 下游断面参数（出水口系数计算用）
        downstream_changed = False
        for key in ('outlet_downstream_type', 'outlet_downstream_B',
                    'outlet_downstream_h', 'outlet_downstream_m',
                    'outlet_downstream_D', 'outlet_downstream_R'):
            if key in kwargs:
                self._downstream_params[key] = kwargs[key]
                downstream_changed = True
        if 'downstream_params' in kwargs:
            self._downstream_params.update(kwargs['downstream_params'])
            downstream_changed = True
        # 下游断面参数变化时立即更新出水口系数
        if downstream_changed:
            self._auto_compute_outlet_xi()

        # 已构建的结构段列表
        if 'segments' in kwargs:
            self.segments = kwargs['segments']
            self._refresh_seg_table()

        # 平面段（字典列表 → StructureSegment）
        _plan_incoming = 'plan_segments' in kwargs or 'plan_feature_points' in kwargs
        _plan_skip = False
        if _plan_incoming and (self.plan_feature_points or self.plan_segments):
            # 已有平面数据时弹窗确认（窗口初始化期间跳过）
            if skip_confirm:
                _plan_skip = False  # 初始化期间直接覆盖
            else:
                source_text = "DXF导入" if self._plan_source == 'dxf' else (
                    "推求水面线提取" if self._plan_source == 'water_profile' else "已有")
                if not fluent_question(self, "平面数据冲突",
                        f"当前已有{source_text}的平面数据（{len(self.plan_feature_points)}个特征点，"
                        f"{len(self.plan_segments)}个平面段）。\n\n"
                        "推求水面线正在传入新的平面数据，是否覆盖？"):
                    _plan_skip = True
        if not _plan_skip:
            if _plan_incoming:
                self._excel_turn_radius_override_confirmed = False
                self._turn_r_edit_pending_confirmation = False
            if 'plan_segments' in kwargs:
                self._push_plan_undo()
                data = kwargs['plan_segments']
                if data and isinstance(data[0], dict):
                    self._set_plan_segments(data)
                else:
                    self.plan_segments = data
                self._plan_source = 'water_profile'
                self._plan_segments_dirty_since_import = False
            if 'plan_feature_points' in kwargs:
                if 'plan_segments' not in kwargs:
                    self._push_plan_undo()
                data = kwargs['plan_feature_points']
                if data and isinstance(data[0], dict):
                    self._set_plan_feature_points(data)
                else:
                    self.plan_feature_points = data
                self._plan_source = 'water_profile'
                self._plan_segments_dirty_since_import = False
            if 'plan_total_length' in kwargs:
                self.plan_total_length = kwargs['plan_total_length']
            self._restore_legacy_plan_segment_source_ip_indices()

        # 纵断面节点
        if 'longitudinal_nodes' in kwargs:
            self.longitudinal_nodes = kwargs['longitudinal_nodes']
            self._longitudinal_is_example = False
            self._refresh_long_table()
        if (not _plan_skip and _plan_incoming) or self._has_real_longitudinal_data():
            self._initialize_default_common_segments(refresh=False)

        if 'siphon_name' in kwargs:
            self.edit_name.setText(kwargs['siphon_name'])

        # 更新平面转弯半径
        self._update_plan_bend_radius()
        # 自动计算出水口系数
        self._auto_compute_outlet_xi()

        self._update_canvas()
        self._update_data_status()
        self._refresh_pipe_design_feedback()

    def get_result(self):
        if self._result_inputs is not None and self.calculation_result is not None and self._result_inputs == self._calculation_input_state():
            return self.calculation_result
        return None

    def get_plan_bend_radius(self) -> float:
        """获取平面转弯半径，用于写回水面线表格。
        优先取 plan_feature_points 中最大非零转弯半径；
        无有效 IP 点数据则取 edit_turn_R 输入框的值。
        """
        if self.plan_feature_points:
            radii = [fp.turn_radius for fp in self.plan_feature_points
                     if getattr(fp, 'turn_radius', 0) and fp.turn_radius > 0]
            if radii:
                return max(radii)
        return self._fval(self.edit_turn_R, 0.0)

    def has_excel_turn_radius_override(self) -> bool:
        """返回本次窗口内是否已确认用 n×D/R 覆盖 Excel 显式半径。"""
        return bool(getattr(self, "_excel_turn_radius_override_confirmed", False))

    def _is_excel_explicit_plan_turn_point(self, fp) -> bool:
        """判断平面 IP 点是否为水面线显式填写的中间圆弧半径。"""
        if not getattr(fp, "turn_radius_is_explicit", False):
            return False
        if (getattr(fp, "turn_radius_source", "") or "") != "water_profile":
            return False
        if float(getattr(fp, "turn_radius", 0.0) or 0.0) <= 0:
            return False
        turn_type = getattr(fp, "turn_type", TurnType.NONE)
        if isinstance(turn_type, TurnType):
            is_arc = turn_type == TurnType.ARC
        else:
            is_arc = str(turn_type) in (TurnType.ARC.value, TurnType.ARC.name)
        return is_arc and float(getattr(fp, "turn_angle", 0.0) or 0.0) > 0

    def _excel_explicit_turn_points(self):
        """列出当前可保护的 Excel 显式平面转弯点。"""
        if not SIPHON_AVAILABLE:
            return []
        return [
            fp for fp in self.plan_feature_points
            if self._is_excel_explicit_plan_turn_point(fp)
        ]

    def _excel_protected_turn_points(self):
        """列出尚未确认覆盖的 Excel 显式平面转弯点。"""
        if self.has_excel_turn_radius_override():
            return []
        return self._excel_explicit_turn_points()

    @staticmethod
    def _format_turn_radius_value(value) -> str:
        """格式化提示里的半径/管径数值。"""
        try:
            return f"{float(value):.3f}".rstrip("0").rstrip(".")
        except (TypeError, ValueError):
            return str(value)

    def _set_excel_turn_radius_detail_button(self, visible: bool, proposed_R=None):
        """控制 Excel 半径明细按钮，并记录当前 n×D 半径。"""
        self._turn_radius_detail_proposed_R = proposed_R
        if hasattr(self, "btn_turn_R_details"):
            self.btn_turn_R_details.setVisible(bool(visible))
            self.btn_turn_R_details.setEnabled(bool(visible))

    def _build_excel_turn_radius_summary(self, count: int, proposed_R, status_text: str = "未覆盖") -> str:
        """生成主界面使用的短摘要，避免长 IP 清单挤压布局。"""
        proposed_text = "--" if proposed_R is None else self._format_turn_radius_value(proposed_R)
        return f"Excel半径优先：{count} 个 IP 使用原值；n×D={proposed_text}m（{status_text}）"

    def _build_excel_turn_radius_detail_rows(self, proposed_R=None):
        """生成 Excel 半径明细弹窗的数据行。"""
        proposed_text = "--" if proposed_R is None else f"{self._format_turn_radius_value(proposed_R)} m"
        status = "已覆盖" if self.has_excel_turn_radius_override() else "保留 Excel 半径"
        rows = []
        for idx, fp in enumerate(self._excel_explicit_turn_points(), start=1):
            ip_index = getattr(fp, "ip_index", None) or idx
            radius_text = str(
                getattr(fp, "turn_radius_text", "")
                or self._format_turn_radius_value(getattr(fp, "turn_radius", 0.0))
            ).strip()
            excel_radius = radius_text if radius_text.lower().endswith("m") else f"{radius_text} m"
            rows.append(
                {
                    "ip": f"IP{ip_index}",
                    "excel_radius": excel_radius,
                    "proposed_radius": proposed_text,
                    "status": status,
                }
            )
        return rows

    def _show_excel_turn_radius_details(self):
        """打开 Excel/水面线半径完整明细弹窗。"""
        proposed_R = getattr(self, "_turn_radius_detail_proposed_R", None)
        diameter_ctx = self._get_adopted_diameter_context()
        n_mult = self._fval(self.edit_turn_n, 0)
        if diameter_ctx is not None and n_mult > 0:
            proposed_R = round(n_mult * diameter_ctx["diameter"], 2)

        rows = self._build_excel_turn_radius_detail_rows(proposed_R)
        if not rows:
            InfoBar.info("半径明细", "当前没有 Excel/水面线显式半径。", parent=self._info_parent(), duration=2500)
            return

        dlg = QDialog(self._info_parent())
        dlg.setWindowTitle("Excel/水面线半径明细")
        dlg.resize(560, 360)
        dlg.setMinimumWidth(520)
        dlg.setStyleSheet(DIALOG_STYLE)
        lay = QVBoxLayout(dlg)
        lay.setContentsMargins(18, 14, 18, 14)
        lay.setSpacing(10)

        status_text = "已覆盖" if self.has_excel_turn_radius_override() else "未覆盖"
        lbl_summary = QLabel(self._build_excel_turn_radius_summary(len(rows), proposed_R, status_text=status_text))
        lbl_summary.setWordWrap(True)
        lbl_summary.setStyleSheet(f"font-size:13px;font-weight:bold;color:{T1};")
        lay.addWidget(lbl_summary)

        table = QTableWidget(len(rows), 4)
        table.setHorizontalHeaderLabels(["IP", "Excel/水面线半径", "当前 n×D 半径", "状态"])
        table.verticalHeader().setVisible(False)
        table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        table.setSelectionBehavior(QAbstractItemView.SelectRows)
        table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeToContents)
        table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeToContents)
        for row_idx, row in enumerate(rows):
            for col_idx, key in enumerate(("ip", "excel_radius", "proposed_radius", "status")):
                table.setItem(row_idx, col_idx, QTableWidgetItem(row[key]))
        lay.addWidget(table, 1)

        btn_lay = QHBoxLayout()
        btn_lay.addStretch()
        btn_close = PushButton("关闭")
        btn_close.clicked.connect(dlg.accept)
        btn_lay.addWidget(btn_close)
        lay.addLayout(btn_lay)
        dlg.exec()

    def _build_excel_turn_radius_override_message(self, n_mult: float, D_adopted: float, proposed_R: float) -> str:
        """生成覆盖 Excel 显式半径前的确认提示。"""
        points = self._excel_protected_turn_points()
        lines = []
        for idx, fp in enumerate(points, start=1):
            ip_index = getattr(fp, "ip_index", None) or idx
            radius_value = getattr(fp, "turn_radius_text", "") or self._format_turn_radius_value(getattr(fp, "turn_radius", 0.0))
            lines.append(f"IP{ip_index}：{radius_value} m")
        siphon_name = self.edit_name.text().strip() or "当前倒虹吸"
        radius_lines = "\n".join(lines)
        return (
            f"当前倒虹吸“{siphon_name}”已从 Excel/水面线表格读取到平面转弯半径，"
            "系统将优先使用这些原始值参与计算：\n\n"
            f"{radius_lines}\n\n"
            f"你刚确认的平面转弯半径倍数为 n={self._format_turn_radius_value(n_mult)}。\n"
            f"按当前采用管径 D={self._format_turn_radius_value(D_adopted)} m 计算，"
            f"新的半径为 R=n×D={self._format_turn_radius_value(proposed_R)} m。\n\n"
            f"是否用 R={self._format_turn_radius_value(proposed_R)} m 覆盖上述 Excel 半径？\n"
            "选择“覆盖为 n×D”后，本次倒虹吸计算将使用新半径；\n"
            "选择“保留 Excel 半径”后，继续使用 Excel 中已填写的原始半径。"
        )

    def _confirm_excel_turn_radius_override(self, n_mult: float, D_adopted: float, proposed_R: float) -> bool:
        """在覆盖 Excel 显式半径前询问用户。"""
        if not self._excel_protected_turn_points():
            return True
        message = self._build_excel_turn_radius_override_message(n_mult, D_adopted, proposed_R)
        confirmed = fluent_question(
            self._info_parent(),
            "确认覆盖 Excel 转弯半径",
            message,
            yes_text="覆盖为 n×D",
            no_text="保留 Excel 半径",
        )
        if confirmed:
            self._excel_turn_radius_override_confirmed = True
        return bool(confirmed)

    def _mark_excel_turn_points_overridden(self):
        """确认覆盖后清除显式来源标记，避免后续同一会话重复提示。"""
        for fp in self._excel_explicit_turn_points():
            fp.turn_radius_is_explicit = False
            fp.turn_radius_text = ""
            fp.turn_radius_source = "nD_override"

    def get_total_head_loss(self):
        """获取总水头损失（便捷方法）"""
        result = self.get_result()
        if result is not None:
            if float(getattr(result, "increase_percent", 0.0) or 0.0) > 0:
                return result.total_head_loss_inc
            return result.total_head_loss
        return None

    # ---- set_params 辅助方法 ----

    def _set_plan_segments(self, plan_data):
        """从字典列表转换平面段为StructureSegment列表"""
        if not SIPHON_AVAILABLE:
            return
        self.plan_segments = []
        for item in plan_data:
            seg_type_str = item.get("segment_type", item.get("type", "直管"))
            seg_type = SegmentType.STRAIGHT
            for st in SegmentType:
                if st.value == seg_type_str:
                    seg_type = st
                    break
            seg = StructureSegment(
                segment_type=seg_type,
                direction=SegmentDirection.PLAN,
                length=item.get("length", 0.0),
                radius=item.get("radius", 0.0),
                angle=item.get("angle", 0.0),
                locked=True,
                source_ip_index=item.get("source_ip_index"),
            )
            self.plan_segments.append(seg)
        self._update_plan_bend_radius()
        self._refresh_seg_table()

    def _set_plan_feature_points(self, fp_data):
        """从字典列表转换平面IP特征点"""
        if not SIPHON_AVAILABLE:
            return
        self.plan_feature_points = []
        for item in fp_data:
            if isinstance(item, PlanFeaturePoint):
                fp = item
            else:
                fp = PlanFeaturePoint.from_dict(item)
            self.plan_feature_points.append(fp)

    @staticmethod
    def _plan_turn_feature_point_matches_segment(seg, fp):
        """判断平面弯/折段是否与某个特征点类型和几何一致。"""
        if seg.direction != SegmentDirection.PLAN:
            return False
        if seg.segment_type == SegmentType.BEND:
            if fp.turn_type != TurnType.ARC or fp.turn_angle <= 0 or fp.turn_radius <= 0:
                return False
            return HydraulicCore._segment_matches_event_geometry(
                seg, TurnType.ARC, fp.turn_radius, fp.turn_angle
            )
        if seg.segment_type == SegmentType.FOLD:
            if fp.turn_type != TurnType.FOLD or fp.turn_angle <= 0:
                return False
            return HydraulicCore._segment_matches_event_geometry(
                seg, TurnType.FOLD, 0.0, fp.turn_angle
            )
        return False

    @staticmethod
    def _resolve_unique_plan_source_ip_assignments(candidate_map):
        """只返回在全部最大一对一匹配里都唯一确定的平面来源编号。"""
        if not candidate_map:
            return {}

        seg_ids = sorted(candidate_map, key=lambda seg_id: (len(candidate_map[seg_id]), seg_id))
        best_size = -1
        best_matchings = []

        def _search(pos, used_ip_indices, current_matching):
            nonlocal best_size, best_matchings

            possible_extra = 0
            for idx in range(pos, len(seg_ids)):
                seg_id = seg_ids[idx]
                if any(ip_index not in used_ip_indices for ip_index in candidate_map[seg_id]):
                    possible_extra += 1
            if len(current_matching) + possible_extra < best_size:
                return

            if pos >= len(seg_ids):
                current_size = len(current_matching)
                if current_size > best_size:
                    best_size = current_size
                    best_matchings = [dict(current_matching)]
                elif current_size == best_size:
                    best_matchings.append(dict(current_matching))
                return

            seg_id = seg_ids[pos]
            available_ip_indices = [
                ip_index for ip_index in candidate_map[seg_id]
                if ip_index not in used_ip_indices
            ]

            # 先尝试分配，再保留“本段无法唯一恢复”的分支，由最大匹配规模统一裁决。
            for ip_index in available_ip_indices:
                used_ip_indices.add(ip_index)
                current_matching[seg_id] = ip_index
                _search(pos + 1, used_ip_indices, current_matching)
                current_matching.pop(seg_id, None)
                used_ip_indices.remove(ip_index)

            _search(pos + 1, used_ip_indices, current_matching)

        _search(0, set(), {})
        if best_size <= 0 or not best_matchings:
            return {}

        unique_assignments = {}
        for seg_id in seg_ids:
            assigned_ip_indices = {
                matching.get(seg_id) for matching in best_matchings
            }
            if len(assigned_ip_indices) == 1:
                assigned_ip_index = next(iter(assigned_ip_indices))
                if assigned_ip_index is not None:
                    unique_assignments[seg_id] = assigned_ip_index
        return unique_assignments

    def _restore_legacy_plan_segment_source_ip_indices(self):
        """旧项目兼容：按类型+几何唯一关系为平面弯/折段补回来源编号。"""
        if not SIPHON_AVAILABLE or not self.plan_feature_points or not self.plan_segments:
            return

        unresolved_segments = [
            (idx, seg)
            for idx, seg in enumerate(self.plan_segments)
            if seg.direction == SegmentDirection.PLAN
            and seg.segment_type in (SegmentType.BEND, SegmentType.FOLD)
            and seg.source_ip_index is None
        ]
        if not unresolved_segments:
            return

        used_ip_indices = {
            seg.source_ip_index
            for seg in self.plan_segments
            if seg.direction == SegmentDirection.PLAN
            and seg.segment_type in (SegmentType.BEND, SegmentType.FOLD)
            and seg.source_ip_index is not None
        }

        candidate_map = {}
        for seg_index, seg in unresolved_segments:
            matched_ip_indices = []
            for fp in self.plan_feature_points:
                ip_index = getattr(fp, 'ip_index', None)
                if ip_index is None or ip_index in used_ip_indices:
                    continue
                if self._plan_turn_feature_point_matches_segment(seg, fp):
                    matched_ip_indices.append(ip_index)
            if matched_ip_indices:
                candidate_map[seg_index] = sorted(set(matched_ip_indices))

        unique_assignments = self._resolve_unique_plan_source_ip_assignments(candidate_map)
        for seg_index, ip_index in unique_assignments.items():
            self.plan_segments[seg_index].source_ip_index = ip_index

    @staticmethod
    def _copy_segment_runtime_fields(old_seg, new_seg):
        """复制结构段运行时字段，避免重建后丢掉用户系数和锁定态。"""
        new_seg.xi_user = old_seg.xi_user
        new_seg.xi_calc = old_seg.xi_calc
        new_seg.locked = old_seg.locked

    def _copy_segments_by_type_order(self, old_segments, new_segments, matched_old=None, matched_new=None):
        """按同类型出现顺序补拷运行时字段，用于旧档兜底迁移。"""
        matched_old = matched_old or set()
        matched_new = matched_new or set()
        old_by_type = {}
        for idx, seg in enumerate(old_segments):
            if idx in matched_old:
                continue
            old_by_type.setdefault(seg.segment_type, []).append((idx, seg))

        type_offsets = {}
        for new_idx, new_seg in enumerate(new_segments):
            if new_idx in matched_new:
                continue
            candidates = old_by_type.get(new_seg.segment_type, [])
            offset = type_offsets.get(new_seg.segment_type, 0)
            if offset >= len(candidates):
                continue
            old_idx, old_seg = candidates[offset]
            type_offsets[new_seg.segment_type] = offset + 1
            matched_old.add(old_idx)
            matched_new.add(new_idx)
            self._copy_segment_runtime_fields(old_seg, new_seg)

    def _copy_plan_segment_coefficients(self, old_plan_segments, new_plan_segments):
        """优先按来源点匹配平面段，再按同类型顺序兜底复制运行时字段。"""
        matched_old = set()
        matched_new = set()
        old_lookup = {}
        for idx, seg in enumerate(old_plan_segments):
            if seg.segment_type not in (SegmentType.BEND, SegmentType.FOLD):
                continue
            if seg.source_ip_index is None:
                continue
            old_lookup.setdefault((seg.segment_type, seg.source_ip_index), []).append((idx, seg))

        for new_idx, seg in enumerate(new_plan_segments):
            if seg.segment_type not in (SegmentType.BEND, SegmentType.FOLD):
                continue
            if seg.source_ip_index is None:
                continue
            matched = old_lookup.get((seg.segment_type, seg.source_ip_index), [])
            if len(matched) != 1:
                continue
            old_idx, old_seg = matched[0]
            matched_old.add(old_idx)
            matched_new.add(new_idx)
            self._copy_segment_runtime_fields(old_seg, seg)

        self._copy_segments_by_type_order(old_plan_segments, new_plan_segments, matched_old, matched_new)

    @staticmethod
    def _segment_horizontal_length(seg):
        """根据实长和高差反推纵断面水平投影长度。"""
        s_elev = seg.start_elevation if seg.start_elevation is not None else 0.0
        e_elev = seg.end_elevation if seg.end_elevation is not None else 0.0
        dh = e_elev - s_elev
        length = float(seg.length or 0.0)
        if length <= 0:
            return 0.0
        return math.sqrt(max(0.0, length ** 2 - dh ** 2))

    def _segment_slope_rad(self, seg):
        """计算结构段在纵断面上的坡角，用于旧弯管圆弧重建。"""
        if seg is None:
            return None
        s_elev = seg.start_elevation if seg.start_elevation is not None else 0.0
        e_elev = seg.end_elevation if seg.end_elevation is not None else 0.0
        dh = e_elev - s_elev
        ds = self._segment_horizontal_length(seg)
        if ds <= 1e-9 and abs(dh) <= 1e-9:
            return None
        if ds <= 1e-9:
            return math.pi / 2 if dh > 0 else -math.pi / 2
        return math.atan2(dh, ds)

    def _infer_legacy_profile_arc_geometry(self, long_segs, index, start_chainage):
        """按前后坡向为旧弯管段补建圆弧真源。"""
        seg = long_segs[index]
        if seg.segment_type != SegmentType.BEND or seg.radius <= 0 or seg.angle <= 0:
            return None
        ds = self._segment_horizontal_length(seg)
        if ds <= 1e-9:
            return None
        start_point = (
            float(start_chainage),
            float(seg.start_elevation if seg.start_elevation is not None else 0.0),
        )
        end_point = (
            float(start_chainage + ds),
            float(seg.end_elevation if seg.end_elevation is not None else 0.0),
        )
        prev_seg = long_segs[index - 1] if index > 0 else None
        next_seg = long_segs[index + 1] if index + 1 < len(long_segs) else None
        slope_before = self._segment_slope_rad(prev_seg)
        slope_after = self._segment_slope_rad(next_seg)
        current_slope = self._segment_slope_rad(seg)
        if slope_before is None:
            slope_before = current_slope
        if slope_after is None:
            slope_after = current_slope
        if slope_before is None or slope_after is None:
            return None
        return build_profile_arc_geometry_from_context(
            start=start_point,
            end=end_point,
            radius=seg.radius,
            sweep_rad=math.radians(seg.angle),
            start_chainage=start_point[0],
            end_chainage=end_point[0],
            slope_before_rad=slope_before,
            slope_after_rad=slope_after,
            mode="manual_rebuilt",
        )

    def _migrate_legacy_plan_geometry(self):
        """旧项目兼容：为缺失圆弧真源的平面数据补建规范化几何。"""
        if not SIPHON_AVAILABLE or len(self.plan_feature_points) < 2:
            return False

        needs_point_arc = any(
            fp.turn_type == TurnType.ARC and fp.turn_radius > 0 and not fp.arc_geometry
            for fp in self.plan_feature_points
        )
        needs_segment_rebuild = not self.plan_segments
        needs_segment_arc = any(
            seg.direction == SegmentDirection.PLAN and
            seg.segment_type == SegmentType.BEND and
            not seg.arc_geometry
            for seg in self.plan_segments
        )
        if not needs_point_arc and not needs_segment_rebuild and not needs_segment_arc:
            self._restore_legacy_plan_segment_source_ip_indices()
            return False

        old_plan_segments = list(self.plan_segments)
        rebuilt_points, rebuilt_segments, total_length = DxfParser.build_plan_geometry_from_feature_points(
            self.plan_feature_points
        )
        if not rebuilt_points:
            return False

        migrated = False
        if needs_point_arc:
            self.plan_feature_points = rebuilt_points
            migrated = True

        if needs_segment_rebuild:
            self.plan_segments = rebuilt_segments
            if total_length > 0:
                self.plan_total_length = total_length
            self._copy_plan_segment_coefficients(old_plan_segments, self.plan_segments)
            migrated = True
        elif needs_segment_arc:
            ref_by_type = {}
            for ref_seg in rebuilt_segments:
                if ref_seg.segment_type not in (SegmentType.BEND, SegmentType.FOLD):
                    continue
                ref_by_type.setdefault(ref_seg.segment_type, []).append(ref_seg)

            type_offsets = {}
            for seg in self.plan_segments:
                if seg.segment_type not in (SegmentType.BEND, SegmentType.FOLD):
                    continue
                refs = ref_by_type.get(seg.segment_type, [])
                offset = type_offsets.get(seg.segment_type, 0)
                if offset >= len(refs):
                    continue
                ref_seg = refs[offset]
                type_offsets[seg.segment_type] = offset + 1
                if seg.source_ip_index is None and ref_seg.source_ip_index is not None:
                    seg.source_ip_index = ref_seg.source_ip_index
                    migrated = True
                if not seg.arc_geometry and ref_seg.arc_geometry:
                    seg.arc_geometry = clone_arc_geometry(ref_seg.arc_geometry)
                    migrated = True
                if getattr(ref_seg, 'coordinates', None):
                    seg.coordinates = list(ref_seg.coordinates)
                if seg.length <= 0 and ref_seg.length > 0:
                    seg.length = ref_seg.length
                if seg.radius <= 0 and ref_seg.radius > 0:
                    seg.radius = ref_seg.radius
                if seg.angle <= 0 and ref_seg.angle > 0:
                    seg.angle = ref_seg.angle
            if total_length > 0 and self.plan_total_length <= 0:
                self.plan_total_length = total_length

        self._restore_legacy_plan_segment_source_ip_indices()
        return migrated

    def _migrate_legacy_longitudinal_geometry(self):
        """旧项目兼容：为缺失节点或圆弧真源的纵断面数据补建规范化几何。"""
        if not SIPHON_AVAILABLE:
            return False

        common_segments = [
            seg for seg in self.segments if seg.direction == SegmentDirection.COMMON
        ]
        old_long_segs = [
            seg for seg in self.segments if seg.direction == SegmentDirection.LONGITUDINAL
        ]
        if not old_long_segs and not self.longitudinal_nodes:
            return False

        migrated = False
        old_nodes = list(self.longitudinal_nodes)
        needs_segment_arc = any(
            seg.segment_type == SegmentType.BEND and not seg.arc_geometry
            for seg in old_long_segs
        )
        needs_segment_coordinates = any(
            seg.segment_type in (SegmentType.STRAIGHT, SegmentType.BEND, SegmentType.FOLD)
            and not getattr(seg, 'coordinates', None)
            for seg in old_long_segs
        )
        needs_node_arc = any(
            node.turn_type == TurnType.ARC and (
                node.arc_center_s is None or
                node.arc_center_z is None or
                node.arc_end_chainage is None or
                node.arc_theta_rad is None
            )
            for node in self.longitudinal_nodes
        )
        if old_long_segs and (not self.longitudinal_nodes or needs_segment_arc or needs_node_arc):
            old_nodes = self._segments_to_nodes(old_long_segs)
            if not old_nodes:
                return False
            self.longitudinal_nodes = old_nodes
            self._longitudinal_is_example = self._is_example_longitudinal_data()
            self._refresh_long_table()
            migrated = True

        if self.longitudinal_nodes and (migrated or needs_segment_arc or needs_segment_coordinates):
            rebuilt_long_segs = self._nodes_to_segments(self.longitudinal_nodes)
            if rebuilt_long_segs:
                matched_old = set()
                matched_new = set()
                old_lookup = {}
                for idx, seg in enumerate(old_long_segs):
                    key = self._get_long_segment_sync_key(seg, old_nodes)
                    if key is None:
                        continue
                    old_lookup.setdefault(key, []).append((idx, seg))
                for new_idx, seg in enumerate(rebuilt_long_segs):
                    key = self._get_long_segment_sync_key(seg, self.longitudinal_nodes)
                    if key is None:
                        continue
                    matched = old_lookup.get(key, [])
                    if not matched and key[0] == 'uid':
                        matched = old_lookup.get(('index', key[1], seg.source_long_node_index), [])
                    if len(matched) != 1:
                        continue
                    old_idx, old_seg = matched[0]
                    matched_old.add(old_idx)
                    matched_new.add(new_idx)
                    self._copy_segment_runtime_fields(old_seg, seg)
                self._copy_segments_by_type_order(old_long_segs, rebuilt_long_segs, matched_old, matched_new)
                self.segments = common_segments + rebuilt_long_segs
                migrated = True

        return migrated

    def _update_plan_bend_radius(self, force_override=False, radius_override=None):
        """根据 n×D 自动更新平面弯管段的半径，保护 Excel 显式半径。"""
        if not SIPHON_AVAILABLE:
            return
        n_mult = self._fval(self.edit_turn_n, 0)
        if n_mult <= 0:
            return
        diameter_ctx = self._get_adopted_diameter_context()
        if diameter_ctx is None:
            return
        D_adopted = diameter_ctx['diameter']
        siphon_radius = round(float(radius_override), 2) if radius_override is not None else round(n_mult * D_adopted, 2)
        allow_excel_override = bool(force_override or self.has_excel_turn_radius_override())

        updated = False
        for seg in self.plan_segments:
            if seg.segment_type == SegmentType.BEND:
                # DXF导入的弯管段（locked=True）保留实际半径，不被n×D覆盖
                if seg.locked and (self._plan_source == 'dxf' or not allow_excel_override):
                    continue
                seg.radius = siphon_radius
                if seg.angle > 0:
                    seg.length = round(siphon_radius * math.radians(seg.angle), 3)
                if seg.angle > 0 and D_adopted > 0 and seg.xi_user is None:
                    seg.xi_calc = CoefficientService.calculate_bend_coeff(
                        siphon_radius, D_adopted, seg.angle, verbose=False)
                updated = True

        for fp in self.plan_feature_points:
            if fp.turn_angle > 0 and fp.turn_type != TurnType.NONE:
                # DXF导入的特征点（有实际半径）不覆盖
                if self._plan_source == 'dxf' and fp.turn_radius > 0:
                    continue
                # 水面线/Excel 中间 IP 已显式填写的圆弧半径，未确认覆盖前保留原值
                if self._is_excel_explicit_plan_turn_point(fp) and not allow_excel_override:
                    continue
                fp.turn_radius = siphon_radius

        if allow_excel_override:
            self._mark_excel_turn_points_overridden()

        if updated:
            self._refresh_seg_table()

    def _estimate_outlet_xi_fallback(self):
        """备用估算出水口系数：无下游断面时用流量推算"""
        if not SIPHON_AVAILABLE:
            return 0.5
        Q = self._fval(self.edit_Q, 0) if hasattr(self, 'edit_Q') else 0
        v = self._fval(self.edit_v, 0) if hasattr(self, 'edit_v') else 0
        if Q <= 0 or v <= 0:
            return 0.5
        # 假设下游为典型梯形渠道，根据流量推算断面
        omega_g = Q / v
        # 假设下游流速约为管道流速的0.6倍，反推渠道断面积
        omega_q = omega_g / 0.6
        xi_c = (1 - omega_g / omega_q) ** 2
        return round(max(0.1, min(xi_c, 0.8)), 2)

    def _auto_compute_outlet_xi(self):
        """自动计算出水口局部阻力系数"""
        if not SIPHON_AVAILABLE:
            return
        dp = self._downstream_params
        ds_type = dp.get('outlet_downstream_type', '')
        if not ds_type:
            # 无下游断面参数时，用流量推算
            xi_fallback = self._estimate_outlet_xi_fallback()
            for seg in self.segments:
                if seg.segment_type == SegmentType.OUTLET:
                    seg.xi_calc = xi_fallback
            self._refresh_seg_table()
            return
        Q = self._fval(self.edit_Q, 0)
        v = self._fval(self.edit_v, 0)
        if Q <= 0 or v <= 0:
            return
        N = max(1, self.spin_num_pipes.value()) if hasattr(self, 'spin_num_pipes') else 1
        Q_single = Q / N
        omega_g = Q_single / v  # 单管断面积近似
        omega_q = 0.0

        # 根据下游类型计算断面积
        B = dp.get('outlet_downstream_B', 0) or 0
        h = dp.get('outlet_downstream_h', 0) or 0
        m = dp.get('outlet_downstream_m', 0) or 0
        D = dp.get('outlet_downstream_D', 0) or 0

        R_ds = dp.get('outlet_downstream_R', 0) or 0

        if '梯形' in ds_type and B > 0 and h > 0:
            omega_q = (B + m * h) * h
        elif '矩形' in ds_type and B > 0 and h > 0:
            omega_q = B * h
        elif '圆形' in ds_type and D > 0:
            r = D / 2.0
            if h >= D:
                omega_q = math.pi * r * r
            else:
                cos_val = max(-1.0, min(1.0, (r - h) / r))
                theta = math.acos(cos_val)
                omega_q = r * r * (theta - math.sin(theta) * math.cos(theta))
        elif 'U' in ds_type and R_ds > 0 and h > 0:
            if h <= R_ds:
                cos_val = max(-1.0, min(1.0, (R_ds - h) / R_ds))
                theta = math.acos(cos_val)
                omega_q = R_ds * R_ds * (theta - math.sin(theta) * math.cos(theta))
            else:
                omega_q = math.pi * R_ds * R_ds / 2.0 + 2 * R_ds * (h - R_ds)
        elif '圆拱直墙' in ds_type and B > 0 and R_ds > 0 and h > 0:
            wall_h = max(h - R_ds, 0)
            rect_part = B * wall_h
            if h >= wall_h + R_ds:
                arch_part = math.pi * R_ds * R_ds / 2.0
            else:
                arch_h = h - wall_h
                if arch_h > 0:
                    cos_val = max(-1.0, min(1.0, (R_ds - arch_h) / R_ds))
                    theta = math.acos(cos_val)
                    arch_part = R_ds * R_ds * (theta - math.sin(theta) * math.cos(theta))
                else:
                    arch_part = 0.0
            omega_q = rect_part + arch_part
        elif '马蹄' in ds_type and R_ds > 0 and h > 0:
            d_hs = 2 * R_ds
            if h >= d_hs:
                omega_q = math.pi * R_ds * R_ds
            else:
                cos_val = max(-1.0, min(1.0, (R_ds - h) / R_ds))
                theta = math.acos(cos_val)
                omega_q = R_ds * R_ds * (theta - math.sin(theta) * math.cos(theta))

        if omega_q > 0:
            xi_c = (1 - omega_g / omega_q) ** 2
            for seg in self.segments:
                if seg.segment_type == SegmentType.OUTLET:
                    seg.xi_calc = round(xi_c, 4)
            self._refresh_seg_table()

    # ---- 参数持久化：自动保存/恢复/导出/导入/重置 ----

    def _get_autosave_path(self) -> str:
        """获取自动保存文件路径：{项目根}/data/siphon_autosave.json"""
        root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        data_dir = os.path.join(root, 'data')
        os.makedirs(data_dir, exist_ok=True)
        return os.path.join(data_dir, 'siphon_autosave.json')

    def _save_autosave(self):
        """保存当前面板状态到自动保存文件"""
        try:
            import json, datetime
            payload = {
                'version': '1.0',
                'saved_at': datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
                'data': self.to_dict(),
            }
            path = self._get_autosave_path()
            with open(path, 'w', encoding='utf-8') as f:
                json.dump(payload, f, indent=2, ensure_ascii=False)
        except Exception as e:
            print(f"[倒虹吸自动保存] 失败: {e}")

    def _save_to_manager(self):
        """保存当前面板状态到 SiphonManager"""
        if not self.siphon_manager:
            return

        try:
            from 推求水面线.managers.siphon_manager import SiphonConfig
            data = self.to_dict()

            # 转换为 SiphonConfig 格式（复用 MultiSiphonDialog 的转换逻辑）
            raw_segs = data.get('segments', [])
            saved_segs = []
            for s in raw_segs:
                if isinstance(s, dict):
                    sd = dict(s)
                    if 'type' in sd and 'segment_type' not in sd:
                        sd['segment_type'] = sd.pop('type')
                    saved_segs.append(sd)
                else:
                    saved_segs.append(s)

            raw_plan = data.get('plan_segments', [])
            saved_plan = []
            for s in raw_plan:
                if isinstance(s, dict):
                    sd = dict(s)
                    if 'type' in sd and 'segment_type' not in sd:
                        sd['segment_type'] = sd.pop('type')
                    saved_plan.append(sd)
                else:
                    saved_plan.append(s)

            config = SiphonConfig(
                name=self.siphon_name,
                Q=self._safe_float(data.get('Q', 0.0)),
                v_guess=self._safe_float(data.get('v_guess', 2.0)),
                roughness_n=self._safe_float(data.get('n', 0.014)),
                inlet_type=data.get('inlet_type', ''),
                outlet_type=data.get('outlet_type', ''),
                xi_inlet=self._safe_float(data.get('xi_inlet', 0.1)),
                xi_outlet=self._safe_float(data.get('xi_outlet', 0.2)),
                v_channel_in=self._safe_float(data.get('v1', '0')),
                v_pipe_in=self._safe_float(data.get('v2', '0')),
                v_channel_out=0.0,
                v_pipe_out=self._safe_float(data.get('v3', '0')),
                segments=saved_segs,
                plan_segments=saved_plan,
                plan_total_length=data.get('plan_total_length', 0.0),
                plan_feature_points=data.get('plan_feature_points', []),
                longitudinal_nodes=data.get('longitudinal_nodes', []),
                total_head_loss=data.get('total_head_loss'),
                diameter=data.get('diameter'),
                velocity=data.get('velocity'),
                calculated_at='',  # 不保存时间戳，每次打开程序都需要重新确认
                num_pipes=int(data.get('num_pipes', 1)),
                common_defaults_initialized=bool(data.get('common_defaults_initialized', False)),
            )
            self.siphon_manager.set_siphon_config(config)

            # 追加 PySide6 专有扩展字段
            siphon_dict = self.siphon_manager._config.get('siphons', {}).get(self.siphon_name, {})
            siphon_dict['turn_n'] = data.get('turn_n', 5)
            siphon_dict['threshold'] = data.get('threshold', '')
            siphon_dict['D_override'] = data.get('D_override', '')
            siphon_dict['v_before_override'] = data.get('v_before_override')
            siphon_dict['v_confirmed_before_override'] = data.get('v_confirmed_before_override', False)
            siphon_dict['v2_strategy'] = data.get('v2_strategy', '')
            siphon_dict['show_detail'] = True
            siphon_dict['longitudinal_is_example'] = data.get('longitudinal_is_example', False)

            self.siphon_manager.save_config()
            print(f"[倒虹吸] 已保存到 SiphonManager: {self.siphon_name}")
        except Exception as e:
            print(f"[倒虹吸] 保存到 SiphonManager 失败: {e}")
            import traceback
            traceback.print_exc()

    @staticmethod
    def _safe_float(val, default=0.0):
        if val is None:
            return default
        try:
            return float(val)
        except (ValueError, TypeError):
            return default


    def _load_autosave(self):
        """启动时尝试加载自动保存的状态"""
        try:
            import json
            path = self._get_autosave_path()
            if not os.path.exists(path):
                return
            with open(path, 'r', encoding='utf-8') as f:
                payload = json.load(f)
            data = payload.get('data', payload)
            self.from_dict(data)
        except Exception as e:
            print(f"[倒虹吸自动加载] 失败: {e}")

    def _load_from_manager(self):
        """从 SiphonManager 加载数据（支持自动确认）"""
        if not self.siphon_manager:
            print("[倒虹吸] 无 SiphonManager，跳过加载")
            return

        try:
            # 1. 尝试从 SiphonManager 加载配置
            config = self.siphon_manager.get_siphon_config(self.siphon_name)
            if config:
                # 转换为 panel 可用的字典格式（复用 MultiSiphonDialog 的转换逻辑）
                from app_渠系计算前端.siphon.multi_siphon_dialog import MultiSiphonDialog
                data = self._config_to_panel_dict(config)
                self.from_dict(data)
                print(f"[倒虹吸] 从 SiphonManager 加载配置: {self.siphon_name}")
            else:
                # 2. 如果 SiphonManager 中没有数据，尝试迁移旧的 autosave 数据
                self._migrate_autosave_to_manager()
        except Exception as e:
            print(f"[倒虹吸] 从 SiphonManager 加载失败: {e}")
            import traceback
            traceback.print_exc()

    def _config_to_panel_dict(self, config: 'SiphonConfig') -> dict:
        """将 SiphonConfig 转换为 SiphonPanel.from_dict() 可用的格式"""
        from app_渠系计算前端.siphon.multi_siphon_dialog import MultiSiphonDialog

        d = {
            'Q': config.Q,
            'v_guess': config.v_guess,
            'n': config.roughness_n,
            'inlet_type': config.inlet_type,
            'outlet_type': config.outlet_type,
            'xi_inlet': config.xi_inlet,
            'xi_outlet': config.xi_outlet,
            'name': config.name,
        }

        if config.v_channel_in > 0:
            d['v1'] = str(config.v_channel_in)
        if config.v_pipe_out > 0:
            d['v3'] = str(config.v_pipe_out)
        if config.v_pipe_in > 0:
            d['v2'] = str(config.v_pipe_in)

        # 结构段（统一键名）
        if config.segments:
            d['segments'] = MultiSiphonDialog._normalize_segments(config.segments)

        # 平面段（统一键名）
        if config.plan_segments:
            d['plan_segments'] = MultiSiphonDialog._normalize_segments(config.plan_segments)
        d['plan_total_length'] = config.plan_total_length
        if config.plan_feature_points:
            d['plan_feature_points'] = config.plan_feature_points

        # 纵断面节点
        if config.longitudinal_nodes:
            d['longitudinal_nodes'] = config.longitudinal_nodes

        # 管道根数
            if config.num_pipes:
                d['num_pipes'] = config.num_pipes
            d['common_defaults_initialized'] = bool(getattr(config, 'common_defaults_initialized', False))

        # 自动确认仅依据"进程内"确认态，避免重启后仍自动确认
        if (self.siphon_manager
                and hasattr(self.siphon_manager, 'is_runtime_confirmed')
                and self.siphon_manager.is_runtime_confirmed(config.name)):
            from datetime import datetime
            d['calculated_at'] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        # 从配置字典中读取 PySide6 专有扩展字段
        if self.siphon_manager:
            siphons = self.siphon_manager._config.get('siphons', {})
            raw = siphons.get(config.name, {})
            if 'turn_n' in raw:
                d['turn_n'] = raw['turn_n']
            if 'threshold' in raw:
                d['threshold'] = raw['threshold']
            if 'D_override' in raw:
                d['D_override'] = raw['D_override']
            if 'v_before_override' in raw:
                d['v_before_override'] = raw['v_before_override']
            if 'v_confirmed_before_override' in raw:
                d['v_confirmed_before_override'] = raw['v_confirmed_before_override']
            if 'v2_strategy' in raw:
                d['v2_strategy'] = raw['v2_strategy']
            d['show_detail'] = True
            if 'longitudinal_is_example' in raw:
                d['longitudinal_is_example'] = raw['longitudinal_is_example']
            if 'common_defaults_initialized' in raw:
                d['common_defaults_initialized'] = raw['common_defaults_initialized']

        return d

    def _migrate_autosave_to_manager(self):
        """迁移旧的 autosave 数据到 SiphonManager"""
        if not self.siphon_manager:
            return

        try:
            import json
            path = self._get_autosave_path()
            if not os.path.exists(path):
                print(f"[倒虹吸] 无旧数据需要迁移")
                return

            # 读取旧数据
            with open(path, 'r', encoding='utf-8') as f:
                payload = json.load(f)
            data = payload.get('data', payload)

            print(f"[DEBUG _migrate] 读取到的原始数据 Q={data.get('Q')}, v_guess={data.get('v_guess')}, num_pipes={data.get('num_pipes')}")

            # 加载到面板
            self.from_dict(data)

            # 直接使用原始数据保存到 SiphonManager（避免从输入框重新读取）
            from 推求水面线.managers.siphon_manager import SiphonConfig

            # 转换结构段键名
            raw_segs = data.get('segments', [])
            saved_segs = []
            for s in raw_segs:
                if isinstance(s, dict):
                    sd = dict(s)
                    if 'type' in sd and 'segment_type' not in sd:
                        sd['segment_type'] = sd.pop('type')
                    saved_segs.append(sd)
                else:
                    saved_segs.append(s)

            raw_plan = data.get('plan_segments', [])
            saved_plan = []
            for s in raw_plan:
                if isinstance(s, dict):
                    sd = dict(s)
                    if 'type' in sd and 'segment_type' not in sd:
                        sd['segment_type'] = sd.pop('type')
                    saved_plan.append(sd)
                else:
                    saved_plan.append(s)

            config = SiphonConfig(
                name=self.siphon_name,
                Q=self._safe_float(data.get('Q', 0.0)),
                v_guess=self._safe_float(data.get('v_guess', 2.0)),
                roughness_n=self._safe_float(data.get('n', 0.014)),
                inlet_type=data.get('inlet_type', ''),
                outlet_type=data.get('outlet_type', ''),
                xi_inlet=self._safe_float(data.get('xi_inlet', 0.1)),
                xi_outlet=self._safe_float(data.get('xi_outlet', 0.2)),
                v_channel_in=self._safe_float(data.get('v1', '0')),
                v_pipe_in=self._safe_float(data.get('v2', '0')),
                v_channel_out=0.0,
                v_pipe_out=self._safe_float(data.get('v3', '0')),
                segments=saved_segs,
                plan_segments=saved_plan,
                plan_total_length=data.get('plan_total_length', 0.0),
                plan_feature_points=data.get('plan_feature_points', []),
                longitudinal_nodes=data.get('longitudinal_nodes', []),
                total_head_loss=data.get('total_head_loss'),
                diameter=data.get('diameter'),
                velocity=data.get('velocity'),
                calculated_at='',
                num_pipes=int(data.get('num_pipes', 1)),
            )

            print(f"[DEBUG _migrate] 创建的 SiphonConfig Q={config.Q}, v_guess={config.v_guess}, num_pipes={config.num_pipes}")

            self.siphon_manager.set_siphon_config(config)

            # 追加 PySide6 专有扩展字段
            siphon_dict = self.siphon_manager._config.get('siphons', {}).get(self.siphon_name, {})
            siphon_dict['turn_n'] = data.get('turn_n', 5)
            siphon_dict['threshold'] = data.get('threshold', '')
            siphon_dict['D_override'] = data.get('D_override', '')
            siphon_dict['v2_strategy'] = data.get('v2_strategy', '')
            siphon_dict['show_detail'] = True
            siphon_dict['longitudinal_is_example'] = data.get('longitudinal_is_example', False)

            self.siphon_manager.save_config()

            print(f"[倒虹吸] 已迁移 autosave 数据到 SiphonManager: {self.siphon_name}")
        except Exception as e:
            print(f"[倒虹吸] 迁移 autosave 数据失败: {e}")

    def _export_params(self):
        """手动导出参数到用户选择的JSON文件"""
        import json, datetime
        name = self.edit_name.text().strip() or "倒虹吸"
        date_str = datetime.datetime.now().strftime('%Y%m%d')
        default_name = f"倒虹吸参数_{name}_{date_str}.json"
        filepath, _ = QFileDialog.getSaveFileName(
            self, "导出倒虹吸参数", default_name, "JSON文件 (*.json)")
        if not filepath:
            return
        try:
            payload = {
                'version': '1.0',
                'saved_at': datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
                'data': self.to_dict(),
            }
            with open(filepath, 'w', encoding='utf-8') as f:
                json.dump(payload, f, indent=2, ensure_ascii=False)
            InfoBar.success("导出成功", f"参数已保存到：{os.path.basename(filepath)}",
                           parent=self, duration=3000, position=InfoBarPosition.TOP_RIGHT)
        except Exception as e:
            fluent_error(self, "导出失败", str(e))

    def _import_params(self):
        """从用户选择的JSON文件导入参数"""
        import json
        filepath, _ = QFileDialog.getOpenFileName(
            self, "导入倒虹吸参数", "", "JSON文件 (*.json)")
        if not filepath:
            return
        try:
            with open(filepath, 'r', encoding='utf-8') as f:
                payload = json.load(f)
            data = payload.get('data', payload)
            self.from_dict(data)
            InfoBar.success("导入成功", f"已从 {os.path.basename(filepath)} 恢复参数",
                           parent=self, duration=3000, position=InfoBarPosition.TOP_RIGHT)
            self.data_changed.emit()
        except Exception as e:
            fluent_error(self, "导入失败", f"文件格式错误或损坏：{e}")

    def _collect_inputs_dict(self):
        """读取当前工况的参数及几何。"""
        d = {
            'Q': self._fval(self.edit_Q),
            'v_guess': self._fval(self.edit_v),
            'v_before_override': self._parse_optional_float(self._v_before_override_text),
            'v_confirmed_before_override': bool(self._v_confirmed_before_override),
            'n': self._fval(self.edit_n),
            'turn_n': self._fval(self.edit_turn_n, 5),
            'threshold': self.edit_threshold.text().strip(),
            'inlet_type': self.combo_inlet_type.currentText(),
            'outlet_type': self.combo_outlet_type.currentText(),
            'xi_inlet': self._fval(self.edit_xi_inlet),
            'xi_outlet': self._fval(self.edit_xi_outlet),
            'v1': self.edit_v1.text().strip(),
            'v2': self.edit_v2.text().strip(),
            'v_out': self.edit_v_out.text().strip(),
            'v3': self.edit_v3.text().strip(),
            'v2_strategy': self.combo_v2_strategy.currentText(),
            'name': self.edit_name.text().strip(),
            'show_detail': True,
            'D_override': self.edit_D_override.text().strip(),
            'num_pipes': self.spin_num_pipes.value() if hasattr(self, 'spin_num_pipes') else 1,
            'inc_checked': self.inc_cb.isChecked(),
            'inc_percent': self.edit_inc.text().strip(),
            'inc_mode': self._current_increase_mode(),
            'inc_q_text': self.inc_q_edit.text().strip(),
            'v1_inc': self.edit_v1_inc.text().strip(),
            'v2_inc': self.edit_v2_inc.text().strip(),
            'v3_inc': self.edit_v3_inc.text().strip(),
            'twist_angle_inlet': self.edit_twist_angle_inlet.text().strip(),
            'twist_angle_outlet': self.edit_twist_angle_outlet.text().strip(),
        }
        if SIPHON_AVAILABLE:
            # 保存所有段
            d['segments'] = [self._seg_to_dict(s) for s in self.segments]
            d['plan_segments'] = [self._seg_to_dict(s) for s in self.plan_segments]
            d['plan_total_length'] = self.plan_total_length
            d['plan_feature_points'] = [fp.to_dict() for fp in self.plan_feature_points]
            d['common_defaults_initialized'] = bool(self._common_defaults_initialized)
            d['longitudinal_is_example'] = bool(self._longitudinal_is_example)

            # 仅当存在真实纵断面节点时才保存，空白工况不写空节点字段
            if self._has_real_longitudinal_data():
                d['longitudinal_nodes'] = [nd.to_dict() for nd in self.longitudinal_nodes]

            d['plan_source'] = self._plan_source
        return d

    def _calculation_input_state(self, inputs=None):
        state = dict(self._collect_inputs_dict() if inputs is None else inputs)
        # The threshold only controls the warning displayed after calculation.
        state.pop("threshold", None)
        state["section_dimensions"] = (self._section_B, self._section_h, self._section_m)
        state["downstream"] = copy.deepcopy(self._downstream_params)
        state["diameter_override_active"] = self.cb_D_override.isChecked()
        state["turn_radius"] = self.edit_turn_R.text().strip()
        return state

    def to_dict(self):
        data = self._collect_inputs_dict()
        result = self.calculation_result
        if result is not None and self._result_inputs == self._calculation_input_state(data):
            data.update(total_head_loss=result.total_head_loss, diameter=result.diameter, velocity=result.velocity)
        return data

    def from_dict(self, d):
        """从字典恢复状态（项目加载用）"""
        debug_print(f"[DEBUG SiphonPanel.from_dict] 开始，键: {list(d.keys())[:10]}...")
        self._v_user_confirmed = False
        self._num_pipes_user_confirmed = False
        self._turn_n_user_confirmed = False
        self._excel_turn_radius_override_confirmed = False
        self._turn_r_edit_pending_confirmation = False
        self._override_velocity_active = False
        self._override_restore_ready = False
        self._v_before_override_text = ""
        self._v_confirmed_before_override = False
        self.segments = []
        self.plan_segments = []
        self.plan_feature_points = []
        self.plan_total_length = 0.0
        self.longitudinal_nodes = []
        self._common_defaults_initialized = bool(d.get('common_defaults_initialized', False))
        self._longitudinal_is_example = False
        self._plan_source = 'none'
        self.edit_v.setReadOnly(False)
        if 'Q' in d: self.edit_Q.setText(str(d['Q']))
        if 'v_guess' in d:
            self._syncing = True
            velocity = self._parse_optional_float(d['v_guess'])
            self.edit_v.setText(str(d['v_guess']) if velocity and velocity > 0 else "")
            self._v_user_confirmed = bool(velocity and velocity > 0)
            self._syncing = False
        v_before_override = self._parse_optional_float(d.get('v_before_override'))
        if v_before_override is not None:
            self._v_before_override_text = str(v_before_override)
            self._override_restore_ready = True
        self._v_confirmed_before_override = bool(d.get('v_confirmed_before_override', False))
        if self._v_confirmed_before_override:
            self._override_restore_ready = True
        # 兼容Tkinter版key: roughness_n → n
        n_val = d.get('n') or d.get('roughness_n')
        if n_val is not None: self.edit_n.setText(str(n_val))
        turn_n_val = d.get('turn_n') or d.get('siphon_turn_radius_n')
        if turn_n_val is not None:
            self._syncing = True
            self.edit_turn_n.setText(str(turn_n_val))
            self._syncing = False
            self._update_turn_n_style()
            self._update_turn_R()
        threshold_val = d.get('threshold') or d.get('head_loss_threshold')
        if threshold_val is not None: self.edit_threshold.setText(str(threshold_val))
        d_override_val = str(d.get('D_override', '')).strip()
        self._syncing = True
        self.cb_D_override.setChecked(bool(d_override_val))
        self.edit_D_override.setVisible(bool(d_override_val))
        self.edit_D_override.setText(d_override_val)
        self._syncing = False
        if 'num_pipes' in d and hasattr(self, 'spin_num_pipes'):
            self._syncing = True
            self.spin_num_pipes.setValue(int(d['num_pipes']))
            self._syncing = False
            # 无论根数是 1 还是多管，从存档恢复时一律保持未确认状态，
            # 要求用户主动按 Enter / [+]/[−] 重新确认
            self._num_pipes_user_confirmed = False
            self._update_num_pipes_style()
        if 'inlet_type' in d: self.combo_inlet_type.setCurrentText(d['inlet_type'])
        if 'outlet_type' in d: self.combo_outlet_type.setCurrentText(d['outlet_type'])
        if 'xi_inlet' in d: self.edit_xi_inlet.setText(str(d['xi_inlet']))
        if 'xi_outlet' in d: self.edit_xi_outlet.setText(str(d['xi_outlet']))
        # 恢复v₂策略（需在恢复v₂值之前，触发UI状态同步）
        # 兼容Tkinter版枚举值与PySide6版选项文字的差异
        _V2_COMPAT = {
            "自动（= 管道流速）": "自动（=管道流速）",
            "由断面参数计算": "断面参数计算",
        }
        if 'v2_strategy' in d:
            v2s = _V2_COMPAT.get(d['v2_strategy'], d['v2_strategy'])
            self.combo_v2_strategy.setCurrentText(v2s)
            self._on_v2_strategy_changed(v2s)
        # 恢复流速（空值时保持placeholder，兼容Tkinter版key名）
        v1_val = d.get('v1') or d.get('v_channel_in')
        if v1_val:
            v1_str = str(v1_val).strip()
            if v1_str and v1_str != '0' and v1_str != '0.0':
                self.edit_v1.setText(v1_str)
        v2_val = d.get('v2') or d.get('v_pipe_in')
        if v2_val:
            v2_str = str(v2_val).strip()
            if v2_str:
                was_ro = self.edit_v2.isReadOnly()
                self.edit_v2.setReadOnly(False)
                self.edit_v2.setText(v2_str)
                self.edit_v2.setReadOnly(was_ro)
        v_out_val = d.get('v_out') or d.get('v_channel_out')
        if v_out_val:
            v_out_str = str(v_out_val).strip()
            if v_out_str and v_out_str != '0' and v_out_str != '0.0':
                self.edit_v_out.setText(v_out_str)
        v3_val = d.get('v3') or d.get('v_pipe_out')
        if v3_val:
            v3_str = str(v3_val).strip()
            if v3_str and v3_str != '0' and v3_str != '0.0':
                self.edit_v3.setText(v3_str)
        if 'name' in d: self.edit_name.setText(d['name'])
        self.show_detailed_process = True
        if 'inc_checked' in d:
            self.inc_cb.setChecked(d['inc_checked'])
        if 'inc_percent' in d and d['inc_percent']:
            self.edit_inc.setText(str(d['inc_percent']))
        if 'inc_q_text' in d and d['inc_q_text']:
            self.inc_q_edit.setText(str(d['inc_q_text']))
        self._set_increase_mode(d.get('inc_mode', INCREASE_MODE_PERCENT))
        # 恢复加大流量工况流速参数
        if 'v1_inc' in d and d['v1_inc']:
            self.edit_v1_inc.setText(str(d['v1_inc']))
        if 'v2_inc' in d and d['v2_inc']:
            self.edit_v2_inc.setText(str(d['v2_inc']))
        if 'v3_inc' in d and d['v3_inc']:
            self.edit_v3_inc.setText(str(d['v3_inc']))
        if 'twist_angle_inlet' in d and d['twist_angle_inlet']:
            self.edit_twist_angle_inlet.setText(str(d['twist_angle_inlet']))
        if 'twist_angle_outlet' in d and d['twist_angle_outlet']:
            self.edit_twist_angle_outlet.setText(str(d['twist_angle_outlet']))
        if 'segments' in d and SIPHON_AVAILABLE:
            self.segments = [self._dict_to_seg(sd) for sd in d['segments']]
            self._refresh_seg_table()
        # 恢复平面段
        if 'plan_segments' in d and d['plan_segments'] and SIPHON_AVAILABLE:
            self.plan_segments = [self._dict_to_seg(sd) for sd in d['plan_segments']]
        if 'plan_total_length' in d:
            self.plan_total_length = d['plan_total_length']
        # 恢复平面IP特征点
        if 'plan_feature_points' in d and d['plan_feature_points'] and SIPHON_AVAILABLE:
            self.plan_feature_points = [
                PlanFeaturePoint.from_dict(fp) for fp in d['plan_feature_points']
            ]
        self._migrate_legacy_plan_geometry()
        self._restore_legacy_plan_segment_source_ip_indices()
        has_saved_longitudinal_nodes = bool(d.get('longitudinal_nodes')) and SIPHON_AVAILABLE
        saved_marks_example = bool(d.get('longitudinal_is_example', False))
        loaded_builtin_example = False
        if has_saved_longitudinal_nodes:
            self.longitudinal_nodes = [
                LongitudinalNode.from_dict(nd) for nd in d['longitudinal_nodes']
            ]
            loaded_builtin_example = saved_marks_example or self._is_builtin_example_longitudinal()
            if loaded_builtin_example:
                self._clear_builtin_example_longitudinal()
        else:
            migrated = self._migrate_legacy_longitudinal_geometry()
            if migrated and (saved_marks_example or self._is_builtin_example_longitudinal()):
                loaded_builtin_example = True
                self._clear_builtin_example_longitudinal()
        if has_saved_longitudinal_nodes and not loaded_builtin_example:
            self._migrate_legacy_longitudinal_geometry()
            self._refresh_long_table()
        # 恢复平面数据来源
        if 'plan_source' in d:
            self._plan_source = d['plan_source']
        elif self.plan_feature_points or self.plan_segments:
            self._plan_source = 'water_profile'  # 兼容旧数据默认推求水面线
        else:
            self._plan_source = 'none'
        self._plan_segments_dirty_since_import = False

        if not self._common_defaults_initialized:
            self._initialize_default_common_segments(refresh=False)
        elif self.plan_segments or self.plan_feature_points or self._has_real_longitudinal_data():
            self._initialize_default_common_segments(refresh=False)

        # 自动确认：如果存在 calculated_at（进程内已计算），跳过所有确认对话框
        confirmation_state = None
        if 'calculated_at' in d and d['calculated_at']:
            confirmation_state = {
                'v_confirmed': True,
                'num_pipes_confirmed': True,
                'turn_n_confirmed': True,
            }
            debug_print(f"[DEBUG SiphonPanel.from_dict] 检测到 calculated_at={d['calculated_at']}，已自动确认")

        self._refresh_seg_table()
        self._do_update_canvas()
        self._update_data_status()
        self._apply_confirmation_state(confirmation_state)
        self._refresh_pipe_design_feedback()
        debug_print("[DEBUG SiphonPanel.from_dict] 完成")

    def to_project_dict(self):
        """项目保存接口：复用原有 to_dict。"""
        return self.to_dict()

    def from_project_dict(self, data):
        """项目加载接口：复用原有 from_dict。"""
        if isinstance(data, dict):
            # 工程显式保存的空输入必须清空；参数导入接口仍保持原有的增量兼容行为。
            self._clear_results()
            self.calculation_result_increased = None
            self.from_dict(data)
            for key, edit in (
                ('threshold', self.edit_threshold), ('v1', self.edit_v1),
                ('v2', self.edit_v2), ('v_out', self.edit_v_out), ('v3', self.edit_v3),
                ('inc_percent', self.edit_inc), ('inc_q_text', self.inc_q_edit),
                ('v1_inc', self.edit_v1_inc), ('v2_inc', self.edit_v2_inc),
                ('v3_inc', self.edit_v3_inc), ('twist_angle_inlet', self.edit_twist_angle_inlet),
                ('twist_angle_outlet', self.edit_twist_angle_outlet),
            ):
                if key in data:
                    edit.setText(str(data[key]) if data[key] is not None else '')

    def _seg_to_dict(self, seg):
        d = {
            'type': seg.segment_type.value,
            'direction': seg.direction.value if hasattr(seg.direction, 'value') else str(seg.direction),
            'length': seg.length, 'radius': seg.radius, 'angle': seg.angle,
            'xi_user': seg.xi_user, 'xi_calc': seg.xi_calc,
            'locked': seg.locked,
        }
        if getattr(seg, 'coordinates', None):
            d['coordinates'] = [
                [float(pt[0]), float(pt[1])]
                for pt in seg.coordinates
                if isinstance(pt, (list, tuple)) and len(pt) >= 2
            ]
        if hasattr(seg, 'custom_label') and seg.custom_label:
            d['custom_label'] = seg.custom_label
        if hasattr(seg, 'inlet_shape') and seg.inlet_shape:
            d['inlet_shape'] = seg.inlet_shape.value
        if hasattr(seg, 'outlet_shape') and seg.outlet_shape:
            d['outlet_shape'] = seg.outlet_shape.value
        if hasattr(seg, 'start_elevation') and seg.start_elevation is not None:
            d['start_elev'] = seg.start_elevation
        if hasattr(seg, 'end_elevation') and seg.end_elevation is not None:
            d['end_elev'] = seg.end_elevation
        if hasattr(seg, 'source_ip_index') and seg.source_ip_index is not None:
            d['source_ip_index'] = seg.source_ip_index
        if hasattr(seg, 'source_long_node_index') and seg.source_long_node_index is not None:
            d['source_long_node_index'] = seg.source_long_node_index
        if hasattr(seg, 'arc_geometry') and seg.arc_geometry is not None:
            d['arc_geometry'] = clone_arc_geometry(seg.arc_geometry)
        if hasattr(seg, 'trash_rack_params') and seg.trash_rack_params is not None:
            d['trash_rack_params'] = seg.trash_rack_params.to_dict()
        return d

    def _dict_to_seg(self, d):
        st = SegmentType.OTHER
        seg_type_val = d.get('type', d.get('segment_type', ''))
        for s in SegmentType:
            if s.value == seg_type_val:
                st = s
                break
        direction = SegmentDirection.COMMON
        dir_val = d.get('direction', '')
        for dd in SegmentDirection:
            if dd.value == dir_val or dd.name == dir_val:
                direction = dd
                break
        # 旧数据迁移：通用构件类型但 direction 不是 COMMON，自动修正
        if is_common_type(st) and direction != SegmentDirection.COMMON:
            direction = SegmentDirection.COMMON
        inlet_shape = None
        if 'inlet_shape' in d:
            for sh in InletOutletShape:
                if sh.value == d['inlet_shape']:
                    inlet_shape = sh
                    break
        outlet_shape = None
        if 'outlet_shape' in d:
            for sh in InletOutletShape:
                if sh.value == d['outlet_shape']:
                    outlet_shape = sh
                    break
        xi_user = d.get('xi_user')
        xi_calc = d.get('xi_calc')
        # 进水口系数校验：若系数不在该形状的合理范围内，自动修正为默认中值
        if st == SegmentType.INLET and inlet_shape and inlet_shape in INLET_SHAPE_COEFFICIENTS:
            coeff_range = INLET_SHAPE_COEFFICIENTS[inlet_shape]
            effective_xi = xi_user if xi_user is not None else xi_calc
            if effective_xi is not None and not (coeff_range[0] - 0.01 <= effective_xi <= coeff_range[1] + 0.01):
                xi_user = sum(coeff_range) / 2
                xi_calc = None
        # 旧数据迁移：通用构件不需要长度，自动清零
        length = d.get('length', 0)
        if st in (SegmentType.TRASH_RACK, SegmentType.GATE_SLOT,
                  SegmentType.BYPASS_PIPE, SegmentType.PIPE_TRANSITION,
                  SegmentType.OTHER) and length > 0:
            length = 0.0
        trash_rack_params = None
        if st == SegmentType.TRASH_RACK:
            if 'trash_rack_params' in d:
                try:
                    trash_rack_params = TrashRackParams.from_dict(d['trash_rack_params'])
                    if xi_calc is None and not trash_rack_params.manual_mode:
                        xi_calc = round(CoefficientService.calculate_trash_rack_xi(trash_rack_params), 4)
                except Exception:
                    pass
            # 旧数据迁移：无 trash_rack_params 时补上默认参数和计算值
            if trash_rack_params is None:
                trash_rack_params = TrashRackParams()
            if xi_user is None and xi_calc is None:
                xi_calc = round(CoefficientService.calculate_trash_rack_xi(trash_rack_params), 4)
        # 旧数据迁移：闸门槽无系数时补上默认 0.10
        if st == SegmentType.GATE_SLOT and xi_user is None and xi_calc is None:
            xi_user = 0.10
        coordinates = []
        for pt in d.get('coordinates', []):
            if isinstance(pt, (list, tuple)) and len(pt) >= 2:
                try:
                    coordinates.append((float(pt[0]), float(pt[1])))
                except (TypeError, ValueError):
                    continue
        return StructureSegment(
            segment_type=st, direction=direction,
            length=length, radius=d.get('radius', 0), angle=d.get('angle', 0),
            xi_user=xi_user, xi_calc=xi_calc,
            coordinates=coordinates,
            locked=d.get('locked', False),
            custom_label=d.get('custom_label', ''),
            inlet_shape=inlet_shape,
            outlet_shape=outlet_shape,
            start_elevation=d.get('start_elev'),
            end_elevation=d.get('end_elev'),
            source_ip_index=d.get('source_ip_index'),
            source_long_node_index=d.get('source_long_node_index'),
            arc_geometry=clone_arc_geometry(d.get('arc_geometry')),
            trash_rack_params=trash_rack_params,
        )

    # ================================================================
    # 工况确认态与管径显示辅助
    # ================================================================
    def _get_case_state_key(self, case) -> str:
        """返回工况确认态缓存键。"""
        if case is None:
            return ""
        return getattr(case, 'name', str(case))

    def _capture_confirmation_state(self) -> dict:
        """提取当前面板上的确认状态。"""
        return {
            'v_confirmed': bool(self._v_user_confirmed),
            'num_pipes_confirmed': bool(self._num_pipes_user_confirmed),
            'turn_n_confirmed': bool(self._turn_n_user_confirmed),
            'excel_turn_radius_override_confirmed': bool(self._excel_turn_radius_override_confirmed),
        }

    def _apply_confirmation_state(self, state=None):
        """按指定状态恢复确认样式；缺省时全部恢复为未确认。"""
        state = state or {}
        self._v_user_confirmed = bool(state.get('v_confirmed', False))
        self._num_pipes_user_confirmed = bool(state.get('num_pipes_confirmed', False))
        self._turn_n_user_confirmed = bool(state.get('turn_n_confirmed', False))
        self._excel_turn_radius_override_confirmed = bool(
            state.get('excel_turn_radius_override_confirmed', False)
        )
        self._update_v_style()
        self._update_num_pipes_style()
        self._update_turn_n_style()
        self._update_turn_R()

    def _remember_current_case_confirmation_state(self):
        """在切换工况前，保存当前工况的运行期确认态。"""
        key = self._current_case_key
        if key:
            self._case_confirmation_states[key] = self._capture_confirmation_state()

    def _parse_optional_float(self, value):
        """把文本安全转为浮点数，失败时返回None。"""
        if value is None:
            return None
        try:
            text = str(value).strip()
            if not text:
                return None
            return float(text)
        except (TypeError, ValueError):
            return None

    def _get_pipe_flow_context(self, num_pipes=None):
        """返回当前管道流量上下文。"""
        Q = self._fval(self.edit_Q, 0)
        if Q <= 0:
            return None
        if num_pipes is None:
            N = max(1, self.spin_num_pipes.value()) if hasattr(self, 'spin_num_pipes') else 1
        else:
            N = max(1, int(num_pipes))
        return {
            'Q': Q,
            'N': N,
            'Q_single': Q / N,
        }

    def _get_normal_preview_velocity(self):
        """返回用于普通模式预估宽度的流速值。"""
        if self._override_restore_ready:
            preview_v = self._parse_optional_float(self._v_before_override_text)
            if preview_v is not None and preview_v > 0:
                return preview_v
        preview_v = self._fval(self.edit_v, 0)
        return preview_v if preview_v > 0 else None

    def _get_normal_d_context(self, num_pipes=None, velocity=None):
        """返回普通模式下的理论/设计管径。"""
        pipe_ctx = self._get_pipe_flow_context(num_pipes=num_pipes)
        if pipe_ctx is None:
            return None
        if velocity is None:
            velocity = self._fval(self.edit_v, 0)
        if velocity is None or velocity <= 0:
            return None
        D_theory = math.sqrt(4 * pipe_ctx['Q_single'] / (math.pi * velocity))
        if D_theory <= 0:
            return None
        D_design = HydraulicCore.round_diameter(D_theory) if SIPHON_AVAILABLE else D_theory
        pipe_ctx.update({
            'velocity': velocity,
            'D_theory': D_theory,
            'D_design': D_design,
        })
        return pipe_ctx

    def _get_effective_d_override(self):
        """返回当前有效的指定管径。"""
        if not hasattr(self, 'cb_D_override') or not self.cb_D_override.isChecked():
            return None
        D_override = self._parse_optional_float(self.edit_D_override.text())
        if D_override is None or D_override <= 0:
            return None
        return D_override

    def _get_override_d_context(self, num_pipes=None, diameter=None):
        """返回指定管径生效时的采用管径与实际流速。"""
        D_override = diameter if diameter is not None else self._get_effective_d_override()
        pipe_ctx = self._get_pipe_flow_context(num_pipes=num_pipes)
        if D_override is None or pipe_ctx is None:
            return None
        area = math.pi * D_override * D_override / 4
        if area <= 0:
            return None
        actual_velocity = pipe_ctx['Q_single'] / area
        if actual_velocity <= 0:
            return None
        pipe_ctx.update({
            'diameter': D_override,
            'actual_velocity': actual_velocity,
        })
        return pipe_ctx

    def _get_adopted_diameter_context(self):
        """返回当前用于转弯半径与系数计算的管径。"""
        override_ctx = self._get_override_d_context()
        if override_ctx is not None:
            return {
                'diameter': override_ctx['diameter'],
                'label': '采用D',
                'Q_single': override_ctx['Q_single'],
                'N': override_ctx['N'],
                'actual_velocity': override_ctx['actual_velocity'],
            }
        normal_ctx = self._get_normal_d_context()
        if normal_ctx is None:
            return None
        return {
            'diameter': normal_ctx['D_design'],
            'label': 'D设计',
            'Q_single': normal_ctx['Q_single'],
            'N': normal_ctx['N'],
            'velocity': normal_ctx['velocity'],
        }

    def _get_segment_dialog_diameter_context(self):
        """返回结构段弹窗使用的每管流量、流速和当前管径。"""
        diameter_ctx = self._get_adopted_diameter_context()
        if diameter_ctx is None:
            return {
                'Q': self._fval(self.edit_Q, 10),
                'v': self._fval(self.edit_v, 2),
                'diameter': None,
                'diameter_label': None,
            }
        velocity = diameter_ctx.get('actual_velocity') or diameter_ctx.get('velocity')
        if velocity is None or velocity <= 0:
            velocity = self._fval(self.edit_v, 2)
        return {
            'Q': diameter_ctx['Q_single'],
            'v': velocity,
            'diameter': diameter_ctx['diameter'],
            'diameter_label': diameter_ctx['label'],
        }

    def _format_normal_d_label(self, ctx: dict) -> str:
        """格式化普通模式下的D显示。"""
        if ctx['N'] > 1:
            return protect_unit_from_wrapping(
                f"D设计 = {ctx['D_design']:.4f} m\n"
                f"（D理论 = {ctx['D_theory']:.4f} m；每管Q = {ctx['Q_single']:.3f} m³/s）"
            )
        return f"D设计 = {ctx['D_design']:.4f} m\n（D理论 = {ctx['D_theory']:.4f} m）"

    def _format_override_d_label(self, ctx: dict) -> str:
        """格式化指定管径模式下的D显示。"""
        if ctx['N'] > 1:
            return protect_unit_from_wrapping(
                f"采用D = {ctx['diameter']:.4f} m\n"
                f"（每管Q = {ctx['Q_single']:.3f} m³/s；实际流速 = {ctx['actual_velocity']:.4f} m/s）"
            )
        return f"采用D = {ctx['diameter']:.4f} m\n（实际流速 = {ctx['actual_velocity']:.4f} m/s）"

    def _get_pipe_base_preview_override_diameter(self):
        """返回用于预估左栏最宽态的指定管径值。"""
        if hasattr(self, 'edit_D_override'):
            preview_d = self._parse_optional_float(self.edit_D_override.text())
            if preview_d is not None and preview_d > 0:
                return preview_d

        normal_multi_ctx = self._get_normal_d_context(num_pipes=2, velocity=self._get_normal_preview_velocity())
        if normal_multi_ctx is not None:
            return normal_multi_ctx['D_design']

        normal_single_ctx = self._get_normal_d_context(num_pipes=1, velocity=self._get_normal_preview_velocity())
        if normal_single_ctx is not None:
            return normal_single_ctx['D_design']

        return None

    def _build_pipe_base_width_sample_texts(self):
        """构造左栏宽度预估所需的四类 D 行样本文案。"""
        sample_texts = []
        preview_velocity = self._get_normal_preview_velocity()

        normal_single_ctx = self._get_normal_d_context(num_pipes=1, velocity=preview_velocity)
        if normal_single_ctx is not None:
            sample_texts.append(self._format_normal_d_label(normal_single_ctx))

        normal_multi_ctx = self._get_normal_d_context(num_pipes=2, velocity=preview_velocity)
        if normal_multi_ctx is not None:
            sample_texts.append(self._format_normal_d_label(normal_multi_ctx))

        preview_override_diameter = self._get_pipe_base_preview_override_diameter()
        if preview_override_diameter is not None:
            override_single_ctx = self._get_override_d_context(num_pipes=1, diameter=preview_override_diameter)
            if override_single_ctx is not None:
                sample_texts.append(self._format_override_d_label(override_single_ctx))

            override_multi_ctx = self._get_override_d_context(num_pipes=2, diameter=preview_override_diameter)
            if override_multi_ctx is not None:
                sample_texts.append(self._format_override_d_label(override_multi_ctx))

        current_text = self.lbl_D_theory.text().strip() if self.lbl_D_theory else ""
        if current_text:
            sample_texts.append(current_text)

        return sample_texts

    def _capture_velocity_before_override(self):
        """进入指定管径前，备份拟定流速与确认态。"""
        self._v_before_override_text = self.edit_v.text().strip()
        self._v_confirmed_before_override = bool(self._v_user_confirmed)

    def _deactivate_override_velocity_mode(self, restore_backup: bool, clear_backup: bool):
        """退出指定管径流速显示模式。"""
        self._override_velocity_active = False
        self.edit_v.setReadOnly(False)
        if restore_backup and self._override_restore_ready:
            self._syncing = True
            self.edit_v.setText(self._v_before_override_text)
            self._syncing = False
            self._v_user_confirmed = bool(self._v_confirmed_before_override)
        self._update_v_style()
        if clear_backup:
            self._override_restore_ready = False
            self._v_before_override_text = ""
            self._v_confirmed_before_override = False

    def _activate_override_velocity_mode(self, actual_velocity: float):
        """指定管径生效后，把拟定流速框切换为实际流速显示。"""
        if not self._override_restore_ready:
            self._capture_velocity_before_override()
        self._override_restore_ready = True
        self._override_velocity_active = True
        self._syncing = True
        self.edit_v.setReadOnly(True)
        self.edit_v.setText(f"{actual_velocity:.4f}")
        self._syncing = False
        self._update_v_style()

    def _refresh_pipe_design_feedback(self, *, update_turn_r_editor: bool = True):
        """统一刷新D显示、转弯半径和相关系数。"""
        self._update_D_theory()
        self._update_turn_R(update_editor=update_turn_r_editor)
        self._update_plan_bend_radius()
        self._update_segment_coefficients()
        self._auto_compute_outlet_xi()

    def _update_pipe_base_column_min_width(self):
        """按当前支持口径中的最宽态，给左栏保留稳定宽度。"""
        if not self._pipe_base_column or not self.lbl_D_theory:
            return
        sample_texts = self._build_pipe_base_width_sample_texts()
        lines = []
        for text in sample_texts:
            lines.extend(line for line in text.split("\n") if line)
        if lines:
            label_metrics = self.lbl_D_theory.fontMetrics()
            required_label_width = max(label_metrics.horizontalAdvance(line) for line in lines)
        else:
            required_label_width = self.lbl_D_theory.minimumSizeHint().width()

        margins = self._pipe_base_column_layout.contentsMargins() if self._pipe_base_column_layout else None
        horizontal_padding = 0
        if margins is not None:
            horizontal_padding = margins.left() + margins.right()
        # 额外预留少量像素，避免边缘宽度下因取整再次触发换行。
        required_column_width = required_label_width + horizontal_padding + 6
        target_min_width = max(self._pipe_base_column_base_min_width, required_column_width)
        if self._pipe_base_column.minimumWidth() != target_min_width:
            self._pipe_base_column.setMinimumWidth(target_min_width)
            self._pipe_base_column.updateGeometry()
            parent = self._pipe_base_column.parentWidget()
            if parent and parent.layout():
                parent.layout().activate()
            self.updateGeometry()

    # ================================================================
    # 拟定流速确认交互（方案D）
    # ================================================================
    def _on_v_edited_by_user(self):
        """用户手动编辑流速输入框时触发（重置确认状态）"""
        if self._syncing:
            return
        self._v_user_confirmed = False
        self._update_v_style()

    def _on_v_confirmed(self):
        """LineEdit editingFinished（Enter/失焦）时触发，视为用户已确认"""
        if self._syncing:
            return
        self._v_user_confirmed = True
        self._update_v_style()

    def _update_v_style(self):
        """根据确认状态动态更新流速输入框样式"""
        if self._override_velocity_active:
            self.edit_v.setReadOnly(True)
            self.edit_v.setStyleSheet(
                "LineEdit { border: 1px solid #C7CCD1; background: #F3F4F6; color: #666666; }"
            )
            self.lbl_v_hint.setText("(按指定管径反算)")
            self.lbl_v_hint.setStyleSheet("color:#666666;font-size:12px;")
            return
        if self._v_user_confirmed:
            self.edit_v.setStyleSheet(
                f"LineEdit {{ border: 1.5px solid {S}; background: #F1F8E9; }}"
            )
            cur = self.lbl_v_hint.text()
            if '已从主表导入' in cur or '已导入' in cur:
                self.lbl_v_hint.setText("(已导入, ✓已确认)")
            elif '已参与计算' in cur:
                pass
            else:
                self.lbl_v_hint.setText("(✓已确认)")
            self.lbl_v_hint.setStyleSheet(f"color:{S};font-size:12px;font-weight:bold;")
        else:
            if self.edit_v.text().strip():
                self.edit_v.setStyleSheet(
                    "LineEdit { border: 1.5px solid orange; }"
                )
                self.lbl_v_hint.setText("(请确认流速)")
                self.lbl_v_hint.setStyleSheet("color:#CC6600;font-size:12px;font-weight:bold;")
            else:
                self.edit_v.setStyleSheet(
                    "LineEdit { border: 2px dashed #E65100; background: #FFF8E1; }"
                )
                self.lbl_v_hint.setText("← 请输入拟定流速")
                self.lbl_v_hint.setStyleSheet("color:#E53935;font-size:12px;font-weight:bold;")

    def _flash_v_field(self):
        """流速输入框边框闪烁3次红色警告"""
        # 停止已有的闪烁定时器，防止重复调用时多个定时器并行
        if hasattr(self, '_flash_timer') and self._flash_timer.isActive():
            self._flash_timer.stop()
            self._flash_timer.deleteLater()
        self._flash_count = 0
        self._flash_timer = QTimer(self)
        self._flash_timer.setInterval(250)

        def _do_flash():
            self._flash_count += 1
            if self._flash_count > 6:
                self._flash_timer.stop()
                self._update_v_style()
                return
            if self._flash_count % 2 == 1:
                self.edit_v.setStyleSheet(
                    "LineEdit { border: 3px solid #D50000; background: #FFCDD2; }"
                )
            else:
                self.edit_v.setStyleSheet(
                    "LineEdit { border: 2px dashed #E65100; background: #FFF8E1; }"
                )

        self._flash_timer.timeout.connect(_do_flash)
        self._flash_timer.start()

    def _validate_v_before_calc(self) -> bool:
        """计算前检查拟定流速是否已确认。返回True=通过，False=拦截"""
        if self._has_effective_velocity_input():
            return True
        # 自动跳转到基本参数Tab
        self.params_notebook.setCurrentIndex(0)
        # 聚焦输入框
        self.edit_v.setFocus()
        self.edit_v.selectAll()
        # 闪烁警告
        self._flash_v_field()
        # InfoBar提示
        InfoBar.error(
            "请先输入拟定流速",
            "“拟定流速 v”是必填参数，请根据工程实际输入流速值后再执行计算。",
            parent=self._info_parent(), duration=6000,
            position=InfoBarPosition.TOP
        )
        return False

    def _has_effective_velocity_input(self) -> bool:
        """判断当前面板是否已有可用于计算的流速来源。"""
        if self._get_override_d_context() is not None:
            return True
        velocity = self._parse_optional_float(self.edit_v.text())
        return velocity is not None and math.isfinite(velocity) and velocity > 0

    # ================================================================
    # 管道根数确认交互
    # ================================================================
    def _on_num_pipes_value_changed(self, value):
        """SpinBox 值变化时触发（重置确认状态，实时联动D理论值等）"""
        if self._syncing:
            return
        self._num_pipes_user_confirmed = False
        self._update_num_pipes_style()
        self._on_Qv_changed()

    def _on_num_pipes_confirmed(self):
        """[+]/[-] 按钮点击后触发，视为用户已确认"""
        if self._syncing:
            return
        self._num_pipes_user_confirmed = True
        self._update_num_pipes_style()
        self._on_Qv_changed()

    def _apply_np_btn_style(self, border_color, btn_bg, btn_color, btn_hover, val_bg, border_width='2px', border_type='dashed'):
        """统一设置 [-] val [+] 控件的样式"""
        w = self.spin_num_pipes
        btn_base = (f"QPushButton {{ border: {border_width} {border_type} {border_color}; "
                    f"background: {btn_bg}; color: {btn_color}; font-size: 18px; font-weight: bold; }} "
                    f"QPushButton:hover {{ background: {btn_hover}; color: #fff; }}")
        w.btn_minus.setStyleSheet(btn_base + f" QPushButton {{ border-right: none; border-top-left-radius: 5px; border-bottom-left-radius: 5px; }}")
        w.btn_plus.setStyleSheet(btn_base + f" QPushButton {{ border-left: none; border-top-right-radius: 5px; border-bottom-right-radius: 5px; }}")
        w.edit_val.setStyleSheet(f"QLineEdit {{ border-top: {border_width} {border_type} {border_color}; border-bottom: {border_width} {border_type} {border_color}; "
                                f"border-left: none; border-right: none; background: {val_bg}; font-size: 15px; font-weight: 600; }}")

    def _apply_np_unconfirmed_style(self):
        self._apply_np_btn_style('#E65100', '#FFE0B2', '#E65100', '#FFB74D', '#FFF8E1')

    def _apply_np_confirmed_style(self):
        self._apply_np_btn_style(S, '#C8E6C9', S, '#81C784', '#F1F8E9', '1.5px', 'solid')

    def _apply_np_flash_style(self):
        self._apply_np_btn_style('#D50000', '#FFCDD2', '#D50000', '#EF9A9A', '#FFCDD2', '3px', 'solid')

    def _update_num_pipes_style(self):
        """根据确认状态动态更新管道根数控件样式"""
        N = self.spin_num_pipes.value()
        if self._num_pipes_user_confirmed:
            self._apply_np_confirmed_style()
            if N > 1:
                self.lbl_num_pipes_hint.setText(f"(✓已确认，{N}管并联)")
            else:
                self.lbl_num_pipes_hint.setText("(✓已确认，单管)")
            self.lbl_num_pipes_hint.setStyleSheet(f"color:{S};font-size:12px;font-weight:bold;")
        else:
            self._apply_np_unconfirmed_style()
            self.lbl_num_pipes_hint.setText("← 请确认管道数（建议）")
            self.lbl_num_pipes_hint.setStyleSheet("color:#CC6600;font-size:12px;font-weight:bold;")

    def _flash_num_pipes_field(self):
        """管道根数控件边框闪烁3次红色警告"""
        if hasattr(self, '_flash_np_timer') and self._flash_np_timer.isActive():
            self._flash_np_timer.stop()
            self._flash_np_timer.deleteLater()
        self._flash_np_count = 0
        self._flash_np_timer = QTimer(self)
        self._flash_np_timer.setInterval(250)

        def _do_flash():
            self._flash_np_count += 1
            if self._flash_np_count > 6:
                self._flash_np_timer.stop()
                self._update_num_pipes_style()
                return
            if self._flash_np_count % 2 == 1:
                self._apply_np_flash_style()
            else:
                self._apply_np_unconfirmed_style()

        self._flash_np_timer.timeout.connect(_do_flash)
        self._flash_np_timer.start()

    def _validate_num_pipes_before_calc(self) -> bool:
        """计算前检查管道根数是否已确认。未确认时仅提醒，不阻断。"""
        if self._num_pipes_user_confirmed:
            return True
        if getattr(self, '_suppress_num_pipes_warning', False):
            return True
        n_val = self.spin_num_pipes.value() if hasattr(self, 'spin_num_pipes') else 1
        InfoBar.warning(
            "请确认管道根数（建议）",
            f"建议确认“管道根数 N”，当前将按 N={n_val} 继续计算。",
            parent=self._info_parent(), duration=4500,
            position=InfoBarPosition.TOP
        )
        return True

    # ================================================================
    # 平面转弯半径倍数确认交互（方案B：温和提醒）
    # ================================================================
    def _on_turn_n_edited_by_user(self):
        """用户手动编辑平面转弯半径倍数时，先回到待确认状态。"""
        if self._syncing:
            return
        self._turn_n_user_confirmed = False
        self._update_turn_n_style()

    def _on_turn_n_confirmed(self):
        """平面转弯半径倍数按 Enter 或失焦后，视为用户已确认。"""
        if self._syncing:
            return
        was_pending = not self._turn_n_user_confirmed
        n_val = self._fval(self.edit_turn_n, 0)
        if n_val > 0 and was_pending:
            diameter_ctx = self._get_adopted_diameter_context()
            if diameter_ctx is not None:
                D_adopted = diameter_ctx['diameter']
                proposed_R = round(n_val * D_adopted, 2)
                if self._excel_protected_turn_points():
                    if self._confirm_excel_turn_radius_override(n_val, D_adopted, proposed_R):
                        self._update_plan_bend_radius(force_override=True, radius_override=proposed_R)
                    else:
                        self._update_plan_bend_radius()
        self._turn_n_user_confirmed = n_val > 0
        self._update_turn_n_style()
        self._update_turn_R()
        self._mark_dirty()

    def _update_turn_n_style(self):
        """根据确认状态动态更新平面转弯半径倍数输入框样式"""
        if self._turn_n_user_confirmed:
            self.edit_turn_n.setStyleSheet(
                f"LineEdit {{ border: 1.5px solid {S}; background: #F1F8E9; }}"
            )
        else:
            self.edit_turn_n.setStyleSheet(
                "LineEdit { border: 1.5px dashed #1565C0; background: #E3F2FD; }"
            )

    def _warn_turn_n_if_needed(self):
        """计算时若平面转弯半径倍数未手动确认，弹出黄色警告（不拦截）"""
        if self._turn_n_user_confirmed or self._suppress_result_display:
            return
        n_val = self._fval(self.edit_turn_n, 3.0)
        InfoBar.warning(
            "请确认平面转弯半径倍数",
            f"平面转弯半径倍数当前为默认值 {n_val:.1f}，请确认是否符合工程实际。",
            parent=self._info_parent(), duration=5000,
            position=InfoBarPosition.TOP
        )

    # ================================================================
    # 参数联动
    # ================================================================
    def _on_Qv_changed(self):
        """Q或v参数改变（200ms防抖，与原版一致）"""
        if not hasattr(self, '_qv_timer'):
            self._qv_timer = QTimer(self)
            self._qv_timer.setSingleShot(True)
            self._qv_timer.timeout.connect(self._do_Qv_update)
        self._qv_timer.start(200)

    def _do_Qv_update(self):
        """Q/v变化后的实际更新逻辑"""
        self._refresh_pipe_design_feedback()
        # Q变化后，断面参数策略下联动更新v₂
        strategy_text = self.combo_v2_strategy.currentText()
        if "断面" in strategy_text and self._section_B is not None:
            self._recalc_section_v2()
        self._mark_dirty()

    def _update_D_theory(self):
        override_ctx = self._get_override_d_context()
        if override_ctx is not None:
            self._activate_override_velocity_mode(override_ctx['actual_velocity'])
            self.lbl_D_theory.setText(self._format_override_d_label(override_ctx))
            self._update_pipe_base_column_min_width()
            return

        if self._override_velocity_active:
            self._deactivate_override_velocity_mode(restore_backup=True, clear_backup=False)

        normal_ctx = self._get_normal_d_context()
        if normal_ctx is not None:
            self.lbl_D_theory.setText(self._format_normal_d_label(normal_ctx))
        else:
            self.lbl_D_theory.setText("D = --")
        self._update_pipe_base_column_min_width()

    def _on_inc_toggle(self, _state=None):
        """考虑加大流量 CheckBox 切换"""
        enabled = self.inc_cb.isChecked()
        is_percent_mode = self._current_increase_mode() == INCREASE_MODE_PERCENT
        self.inc_mode_percent_rb.setVisible(enabled)
        self.inc_mode_q_rb.setVisible(enabled)
        self.lbl_inc_percent.setVisible(enabled and is_percent_mode)
        self.edit_inc.setVisible(enabled and is_percent_mode)
        self.lbl_inc_q.setVisible(enabled and not is_percent_mode)
        self.inc_q_edit.setVisible(enabled and not is_percent_mode)
        if hasattr(self, 'lbl_inc_compact_hint'):
            self.lbl_inc_compact_hint.setVisible(enabled)
        if hasattr(self, 'btn_inc_help'):
            self.btn_inc_help.setVisible(enabled)
        self.lbl_inc_hint.setVisible(False)
        # 控制加大流量流速输入框的显示
        self.edit_v1_inc.setVisible(enabled)
        self.lbl_v1_inc.setVisible(enabled)
        self.edit_v3_inc.setVisible(enabled)
        self.lbl_v3_inc.setVisible(enabled)
        # v2_inc 根据策略显示
        self._update_v2_inc_visibility()
        self._refresh_increase_hint()

    def _current_increase_mode(self):
        """返回当前加大流量输入方式。"""
        return INCREASE_MODE_Q_INCREASED if self.inc_mode_q_rb.isChecked() else INCREASE_MODE_PERCENT

    def _set_increase_mode(self, mode):
        """恢复加大流量输入方式。"""
        normalized = normalize_increase_mode(mode)
        if normalized == INCREASE_MODE_Q_INCREASED:
            self.inc_mode_q_rb.setChecked(True)
        else:
            self.inc_mode_percent_rb.setChecked(True)
        self._on_inc_toggle()

    def _on_inc_mode_changed(self, _checked):
        """输入方式切换时刷新界面。"""
        self._on_inc_toggle()

    def _build_compact_increase_hint_text(self):
        """生成界面里直接展示的短提示，避免长文案挤压布局。"""
        if not self.inc_cb.isChecked():
            return ""

        raw_q = self.edit_Q.text().strip() if hasattr(self, 'edit_Q') else ""
        if not raw_q:
            return "先填写设计流量 Q"
        try:
            design_q = float(raw_q)
        except ValueError:
            return "设计流量 Q 无效"
        if design_q <= 0:
            return "设计流量 Q 必须大于 0"

        if self._current_increase_mode() == INCREASE_MODE_Q_INCREASED:
            raw_q_inc = self.inc_q_edit.text().strip() if hasattr(self, 'inc_q_edit') else ""
            if not raw_q_inc:
                return "请输入 Q加大"
            try:
                q_increased = float(raw_q_inc)
            except ValueError:
                return "Q加大输入无效"
            if q_increased <= design_q:
                return "Q加大必须大于设计流量 Q"
            return "系统自动换算加大比例"

        raw_percent = self.edit_inc.text().strip() if hasattr(self, 'edit_inc') else ""
        if not raw_percent:
            return "留空按规范取值"
        try:
            float(raw_percent)
        except ValueError:
            return "加大比例输入无效"
        return "系统自动换算 Q加大"

    def _build_increase_help_tooltip(self, full_hint_text):
        """生成问号提示里的完整规则说明。"""
        current_hint = full_hint_text or "未启用加大流量"
        return "\n".join((
            f"当前换算：{current_hint}",
            "",
            "按比例：可直接输入流量加大比例；留空按规范自动查表。",
            "按Q加大：输入加大后的总流量，且必须大于设计流量 Q。",
        ))

    def _refresh_increase_hint(self):
        """刷新加大流量的灰色提示。"""
        if not hasattr(self, 'lbl_inc_hint'):
            return
        full_hint_text = build_increase_hint_text(
            use_increase=self.inc_cb.isChecked(),
            mode=self._current_increase_mode(),
            design_q_text=self.edit_Q.text() if hasattr(self, 'edit_Q') else "",
            percent_text=self.edit_inc.text() if hasattr(self, 'edit_inc') else "",
            q_increased_text=self.inc_q_edit.text() if hasattr(self, 'inc_q_edit') else "",
        )
        self.lbl_inc_hint.setText(full_hint_text)
        if hasattr(self, 'lbl_inc_compact_hint'):
            self.lbl_inc_compact_hint.setText(self._build_compact_increase_hint_text())
            self.lbl_inc_compact_hint.setToolTip(self._build_increase_help_tooltip(full_hint_text))
        if hasattr(self, 'btn_inc_help'):
            self.btn_inc_help.setToolTip(self._build_increase_help_tooltip(full_hint_text))

    def _attach_increase_summary_meta(self, result):
        """把当前加大流量输入信息附着到计算结果上，供结果与导出统一展示。"""
        result._inc_use_increase = bool(self.inc_cb.isChecked())
        result._inc_mode = self._current_increase_mode()
        result._inc_percent_text = self.edit_inc.text().strip() if hasattr(self, 'edit_inc') else ""
        result._inc_q_text = self.inc_q_edit.text().strip() if hasattr(self, 'inc_q_edit') else ""
        return result

    def _increase_summary_lines(self, result):
        """生成倒虹吸结果区与导出共用的加大流量摘要。"""
        return build_increase_summary_lines(
            use_increase=bool(getattr(result, "_inc_use_increase", self.inc_cb.isChecked())),
            mode=getattr(result, "_inc_mode", self._current_increase_mode()),
            percent_text=getattr(result, "_inc_percent_text", self.edit_inc.text().strip() if hasattr(self, 'edit_inc') else ""),
            q_increased_text=getattr(result, "_inc_q_text", self.inc_q_edit.text().strip() if hasattr(self, 'inc_q_edit') else ""),
            result_increase_percent=getattr(result, "increase_percent", 0.0),
            result_q_increased=getattr(result, "Q_increased", 0.0),
        )

    def _format_result_with_increase(self, result, show_steps=False):
        """在倒虹吸原有结果文本前补充统一的加大流量输入说明。"""
        formatted = HydraulicCore.format_result(result, show_steps=show_steps)
        summary_lines = list(self._increase_summary_lines(result))
        lines = formatted.splitlines()
        if len(lines) >= 3:
            return "\n".join(lines[:3] + [""] + summary_lines + [""] + lines[3:])
        return "\n".join(summary_lines + ["", formatted])

    def _update_v2_inc_visibility(self):
        """根据 v2 策略和加大流量勾选状态，控制 v2_inc 输入框显示"""
        inc_checked = self.inc_cb.isChecked()
        strategy = self.combo_v2_strategy.currentText()
        # 仅 "断面参数计算" 或 "指定输入" 策略时需要用户输入 v2_inc
        need_v2_inc = strategy in ["断面参数计算", "指定输入"]
        visible = inc_checked and need_v2_inc
        self.edit_v2_inc.setVisible(visible)
        self.lbl_v2_inc.setVisible(visible)

    def _on_D_override_toggled(self, state):
        """指定管径 CheckBox 切换"""
        if self._syncing:
            return
        checked = bool(state)
        self.edit_D_override.setVisible(checked)
        if checked:
            if not self._override_restore_ready and not self._override_velocity_active:
                self._capture_velocity_before_override()
        else:
            self._syncing = True
            self.edit_D_override.clear()
            self._syncing = False
            self._deactivate_override_velocity_mode(restore_backup=self._override_restore_ready, clear_backup=True)
        self._refresh_pipe_design_feedback()
        self._mark_dirty()

    def _on_D_override_text_changed(self, _text):
        """指定管径输入变化后，实时刷新采用值与实际流速。"""
        if self._syncing:
            return
        self._refresh_pipe_design_feedback()
        self._mark_dirty()

    def _update_segment_coefficients(self):
        """Q/v变化后更新结构段系数（弯管/折管）"""
        if not SIPHON_AVAILABLE:
            return
        diameter_ctx = self._get_adopted_diameter_context()
        if diameter_ctx is None:
            return
        D = diameter_ctx['diameter']
        updated = False
        for seg in self.segments:
            if seg.xi_user is not None:
                continue
            if seg.segment_type == SegmentType.BEND and seg.radius > 0 and seg.angle > 0:
                seg.xi_calc = CoefficientService.calculate_bend_coeff(
                    seg.radius, D, seg.angle, verbose=False)
                updated = True
            elif seg.segment_type == SegmentType.FOLD and seg.angle > 0:
                seg.xi_calc = CoefficientService.calculate_fold_coeff(
                    seg.angle, verbose=False)
                updated = True
        for seg in self.plan_segments:
            if seg.xi_user is not None:
                continue
            if seg.segment_type == SegmentType.BEND and seg.radius > 0 and seg.angle > 0:
                seg.xi_calc = CoefficientService.calculate_bend_coeff(
                    seg.radius, D, seg.angle, verbose=False)
                updated = True
            elif seg.segment_type == SegmentType.FOLD and seg.angle > 0:
                seg.xi_calc = CoefficientService.calculate_fold_coeff(
                    seg.angle, verbose=False)
                updated = True
        if updated:
            self._refresh_seg_table()

    def _recalc_section_v2(self):
        """断面参数策略下，Q变化后重新计算v₂（支持梯形+圆形断面，与原版一致）"""
        if self._section_B is None or self._section_h is None:
            return
        Q = self._fval(self.edit_Q, 0)
        N = max(1, self.spin_num_pipes.value()) if hasattr(self, 'spin_num_pipes') else 1
        Q_single = Q / N
        B = self._section_B
        h = self._section_h
        m = self._section_m if self._section_m is not None else 0.0
        if Q_single <= 0 or B <= 0 or h <= 0:
            return

        # 圆形断面判断（与原版_calculate_trapezoidal_velocity一致）
        # m=0 且 h < B*0.95 时，B可能是直径D，尝试用圆形公式
        area = 0.0
        if m == 0 and h < B and h < B * 0.95:
            r = B / 2.0  # B视为直径D
            cos_arg = max(-1.0, min(1.0, (r - h) / r))
            theta = 2 * math.acos(cos_arg)
            area_circ = r * r * (theta - math.sin(theta)) / 2
            area_rect = B * h
            # 用较小的面积（圆形面积 < 矩形面积 当 h < D）
            if area_circ > 0 and area_circ < area_rect * 0.95:
                area = area_circ

        # 默认：梯形/矩形公式
        if area <= 0:
            area = (B + m * h) * h
        if area <= 0:
            return

        v2 = Q_single / area
        was_ro = self.edit_v2.isReadOnly()
        self.edit_v2.setReadOnly(False)
        self.edit_v2.setText(f"{v2:.4f}")
        self.edit_v2.setReadOnly(was_ro)

    def _on_turn_n_changed(self):
        # 同步内部变量（与原版_on_turn_radius_n_changed一致）
        n = self._fval(self.edit_turn_n, 0)
        if n > 0:
            self._siphon_turn_radius_n = n
        self._refresh_pipe_design_feedback()
        if not self._syncing:
            self._mark_dirty()

    def _update_turn_R(self, confirmed=False, *, update_editor: bool = True):
        n_mult = self._fval(self.edit_turn_n, 0)
        diameter_ctx = self._get_adopted_diameter_context()
        if diameter_ctx is None:
            self._set_excel_turn_radius_detail_button(False)
            self.lbl_turn_R.setText("R = n × D（请先输入可计算的Q、v、N）")
            return
        if n_mult <= 0:
            self._set_excel_turn_radius_detail_button(False)
            self.lbl_turn_R.setText("R = n × D（请输入n值）")
            return
        D_adopted = diameter_ctx['diameter']
        D_label = diameter_ctx['label']
        R = round(n_mult * D_adopted, 2)
        explicit_points = self._excel_explicit_turn_points()
        self._set_excel_turn_radius_detail_button(bool(explicit_points), R)
        # 同步 R 输入框（n 为权威值，以n为准）
        if (
            update_editor
            and hasattr(self, 'edit_turn_R')
            and not self._syncing
            and not self._turn_r_user_editing
        ):
            self._syncing = True
            self.edit_turn_R.setText(f"{R:.2f}")
            self.edit_turn_R.setStyleSheet("LineEdit { border: 1px solid #90CAF9; background: #E3F2FD; }")
            self._syncing = False
        if hasattr(self, 'lbl_turn_R_status') and not self._syncing:
            self.lbl_turn_R_status.setText("← 可直接输入覆盖（修改R将反推n）")
            self.lbl_turn_R_status.setStyleSheet("color:#888;font-size:12px;")
        has_bends = any(seg.segment_type == SegmentType.BEND for seg in self.plan_segments)
        sync_hint = "，已同步至弯管段" if has_bends else ""
        protected_points = self._excel_protected_turn_points()
        if protected_points:
            if hasattr(self, 'lbl_turn_R_status') and not self._syncing:
                self.lbl_turn_R_status.setText("← Excel 半径优先，确认后才覆盖")
                self.lbl_turn_R_status.setStyleSheet("color:#CC6600;font-size:12px;")
            self.lbl_turn_R.setText(self._build_excel_turn_radius_summary(len(protected_points), R))
            self.lbl_turn_R.setStyleSheet("color:#CC6600;font-size:12px;")
            return
        if confirmed:
            self.lbl_turn_R.setText(f"{D_label}={D_adopted:.2f}m → R={R:.2f}m ✓已参与计算")
            self.lbl_turn_R.setStyleSheet(f"color:#008800;font-size:12px;")
        elif self._turn_n_user_confirmed:
            self.lbl_turn_R.setText(f"{D_label}={D_adopted:.2f}m → R={n_mult}×{D_adopted:.2f}={R:.2f}m{sync_hint} ✓已确认")
            self.lbl_turn_R.setStyleSheet(f"color:{S};font-size:12px;")
        else:
            self.lbl_turn_R.setText(f"{D_label}={D_adopted:.2f}m → R={n_mult}×{D_adopted:.2f}={R:.2f}m{sync_hint}  (请确认倍数)")
            self.lbl_turn_R.setStyleSheet("color:#1565C0;font-size:12px;")

    def _on_turn_R_changed(self):
        """用户直接修改 R 値时，反推 n = R / D设计"""
        if self._syncing:
            return
        self._turn_r_user_editing = True
        R_val = self._fval(self.edit_turn_R, 0)
        if R_val <= 0:
            return
        diameter_ctx = self._get_adopted_diameter_context()
        if diameter_ctx is None or not SIPHON_AVAILABLE:
            return
        D_adopted = diameter_ctx['diameter']
        D_label = diameter_ctx['label']
        if D_adopted <= 0:
            return
        n_new = round(R_val / D_adopted, 3)
        if self._excel_protected_turn_points():
            self._turn_r_edit_pending_confirmation = True
            self.lbl_turn_R.setText(
                f"{D_label}={D_adopted:.2f}m → R={R_val:.2f}m，按 Enter/失焦确认是否覆盖 Excel 半径"
            )
            self.lbl_turn_R.setStyleSheet("color:#CC6600;font-size:12px;")
            self.lbl_turn_R_status.setText("← 待确认是否覆盖 Excel 半径")
            self.lbl_turn_R_status.setStyleSheet("color:#CC6600;font-size:12px;")
            self.edit_turn_R.setStyleSheet(
                "LineEdit { border: 1.5px dashed #CC6600; background: #FFF8E1; }"
            )
            return
        self._turn_r_edit_pending_confirmation = False
        self._syncing = True
        self.edit_turn_n.setText(str(n_new))
        self._syncing = False
        self._siphon_turn_radius_n = n_new
        self._turn_n_user_confirmed = True
        self._update_turn_n_style()
        self.lbl_turn_R.setText(
            f"{D_label}={D_adopted:.2f}m → R={n_new}×{D_adopted:.2f}={R_val:.2f}m ✓（R反推n）"
        )
        self.lbl_turn_R.setStyleSheet(f"color:{S};font-size:12px;")
        self.lbl_turn_R_status.setText("← 已反推，n已更新为主值")
        self.lbl_turn_R_status.setStyleSheet(f"color:{S};font-size:12px;")
        self.edit_turn_R.setStyleSheet(
            f"LineEdit {{ border: 1.5px solid {S}; background: #F1F8E9; }}"
        )
        # 用户仍在键入时只刷新计算结果，不把“3”提前改写成“3.00”。
        self._refresh_pipe_design_feedback(update_turn_r_editor=False)

    def _format_turn_R_editor(self, radius: float):
        """直接输入 R 完成后再统一显示两位小数。"""
        self._turn_r_user_editing = False
        self._syncing = True
        self.edit_turn_R.setText(f"{radius:.2f}")
        self._syncing = False

    def _on_turn_R_confirmed(self):
        """直接输入 R 后，按 Enter 或失焦时确认是否覆盖 Excel 半径。"""
        if self._syncing:
            return
        self._turn_r_user_editing = False
        R_val = self._fval(self.edit_turn_R, 0)
        if R_val <= 0:
            self._turn_r_edit_pending_confirmation = False
            return
        if not self._turn_r_edit_pending_confirmation:
            self._format_turn_R_editor(R_val)
            self._mark_dirty()
            return
        diameter_ctx = self._get_adopted_diameter_context()
        if diameter_ctx is None or not SIPHON_AVAILABLE:
            self._turn_r_edit_pending_confirmation = False
            return
        D_adopted = diameter_ctx['diameter']
        if D_adopted <= 0:
            self._turn_r_edit_pending_confirmation = False
            return
        n_new = round(R_val / D_adopted, 3)
        if self._excel_protected_turn_points():
            if not self._confirm_excel_turn_radius_override(n_new, D_adopted, R_val):
                self._turn_r_edit_pending_confirmation = False
                self._update_turn_R()
                return
        self._syncing = True
        self.edit_turn_n.setText(str(n_new))
        self._syncing = False
        self._siphon_turn_radius_n = n_new
        self._turn_n_user_confirmed = True
        self._turn_r_edit_pending_confirmation = False
        self._update_turn_n_style()
        self._update_plan_bend_radius(force_override=True, radius_override=R_val)
        self._format_turn_R_editor(R_val)
        self.lbl_turn_R.setText(
            f"{diameter_ctx['label']}={D_adopted:.2f}m → R={n_new}×{D_adopted:.2f}={R_val:.2f}m ✓（R反推n）"
        )
        self.lbl_turn_R.setStyleSheet(f"color:{S};font-size:12px;")
        self.lbl_turn_R_status.setText("← 已覆盖，n已更新为主值")
        self.lbl_turn_R_status.setStyleSheet(f"color:{S};font-size:12px;")
        self.edit_turn_R.setStyleSheet(
            f"LineEdit {{ border: 1.5px solid {S}; background: #F1F8E9; }}"
        )
        self._refresh_pipe_design_feedback()
        self._mark_dirty()

    def _on_inlet_type_changed(self, text):
        """渐变段型式→进口系数自动联动"""
        if SIPHON_AVAILABLE:
            gt = GRADIENT_TYPE_MAP.get(text, GradientType.NONE)
            is_twist = (gt == GradientType.LINEAR_TWIST)
            self._twist_in_row.setVisible(is_twist)
            if is_twist:
                self._update_inlet_twist_xi()
            else:
                xi = CoefficientService.get_gradient_coeff(gt, True)
                self.edit_xi_inlet.setText(f"{xi:.4f}")

    def _on_outlet_type_changed(self, text):
        """渐变段型式→出口系数自动联动"""
        if SIPHON_AVAILABLE:
            gt = GRADIENT_TYPE_MAP.get(text, GradientType.NONE)
            is_twist = (gt == GradientType.LINEAR_TWIST)
            self._twist_out_row.setVisible(is_twist)
            if is_twist:
                self._update_outlet_twist_xi()
            else:
                xi = CoefficientService.get_gradient_coeff(gt, False)
                self.edit_xi_outlet.setText(f"{xi:.4f}")

    def _update_inlet_twist_xi(self):
        """直线扭曲面进口：有角度则插值，无角度则取均值"""
        if not SIPHON_AVAILABLE:
            return
        txt = self.edit_twist_angle_inlet.text().strip()
        if txt:
            try:
                xi = CoefficientService.calculate_linear_twist_coeff(float(txt), True)
                self.edit_xi_inlet.setText(f"{xi:.4f}")
            except ValueError:
                pass
        else:
            xi = CoefficientService.get_gradient_coeff(GradientType.LINEAR_TWIST, True)
            self.edit_xi_inlet.setText(f"{xi:.4f}")

    def _update_outlet_twist_xi(self):
        """直线扭曲面出口：有角度则插值，无角度则取均值"""
        if not SIPHON_AVAILABLE:
            return
        txt = self.edit_twist_angle_outlet.text().strip()
        if txt:
            try:
                xi = CoefficientService.calculate_linear_twist_coeff(float(txt), False)
                self.edit_xi_outlet.setText(f"{xi:.4f}")
            except ValueError:
                pass
        else:
            xi = CoefficientService.get_gradient_coeff(GradientType.LINEAR_TWIST, False)
            self.edit_xi_outlet.setText(f"{xi:.4f}")

    def _on_v_channel_in_changed(self):
        """进口始端流速v₁改变 —— 仅在 V1_PLUS_02 策略下联动更新 v₂"""
        strategy_text = self.combo_v2_strategy.currentText()
        if "v₁ + 0.2" in strategy_text:
            v1 = self._fval(self.edit_v1, 0)
            if v1 > 0:
                was_ro = self.edit_v2.isReadOnly()
                self.edit_v2.setReadOnly(False)
                self.edit_v2.setText(f"{v1 + 0.2:.4f}")
                self.edit_v2.setReadOnly(was_ro)

    def _on_v2_strategy_changed(self, text):
        """v₂策略变更 → 联动UI"""
        # 先重置可能被覆盖的 mousePressEvent 和光标
        self.lbl_v2_hint.setCursor(Qt.ArrowCursor)
        self.lbl_v2_hint.mousePressEvent = lambda e: None

        if "自动" in text:
            self.edit_v2.setReadOnly(True)
            self.edit_v2.clear()
            self.edit_v2.setPlaceholderText("留空=管道流速")
            self.lbl_v2_hint.setText("(计算后自动填充: 管道流速)")
            self.lbl_v2_hint.setStyleSheet("color:#424242;font-size:12px;")
            self.lbl_v2_strategy_hint.setText("(推荐)")
            self.lbl_v2_strategy_hint.setStyleSheet("color:#00AA00;font-size:12px;")
        elif "v₁ + 0.2" in text:
            self.edit_v2.setReadOnly(True)
            v1 = self._fval(self.edit_v1, 0)
            self.edit_v2.setText(f"{v1 + 0.2:.4f}" if v1 > 0 else "")
            self.lbl_v2_hint.setText("(自动计算: v₁ + 0.2)")
            self.lbl_v2_hint.setStyleSheet("color:#FF6600;font-size:12px;")
            self.lbl_v2_strategy_hint.setText("")
        elif "断面" in text:
            self.edit_v2.setReadOnly(True)
            # 若已有断面参数则自动计算v₂（与原版_apply_v2_strategy_ui一致）
            if self._section_B is not None and self._section_h is not None:
                self._recalc_section_v2()
            else:
                self.edit_v2.clear()
            self.lbl_v2_hint.setText("(点击设置断面参数)")
            self.lbl_v2_hint.setStyleSheet("color:#FF6600;font-size:12px;text-decoration:underline;")
            self.lbl_v2_hint.setCursor(Qt.PointingHandCursor)
            self.lbl_v2_hint.mousePressEvent = self._open_v2_section_dialog
            self.lbl_v2_strategy_hint.setText("")
        elif "指定" in text:
            self.edit_v2.setReadOnly(False)
            self.edit_v2.setPlaceholderText("请输入")
            if not self.edit_v2.text().strip():
                self.edit_v2.setText("1.2")
            self.lbl_v2_hint.setText("(需输入)")
            self.lbl_v2_hint.setStyleSheet("color:#424242;font-size:12px;")
            self.lbl_v2_strategy_hint.setText("")
        # 更新 v2_inc 输入框的可见性
        self._update_v2_inc_visibility()

    def _open_v2_section_dialog(self, event=None):
        """点击v₂提示 → 打开断面参数设置对话框"""
        if not DIALOGS_AVAILABLE or not SIPHON_AVAILABLE:
            return
        Q = self._fval(self.edit_Q, 10)
        dlg = InletSectionDialog(self, Q, self._section_B, self._section_h, self._section_m)
        if dlg.exec() == QDialog.Accepted:
            self._section_B = dlg.result_B
            self._section_h = dlg.result_h
            self._section_m = dlg.result_m
            if dlg.result_velocity is not None:
                was_ro = self.edit_v2.isReadOnly()
                self.edit_v2.setReadOnly(False)
                self.edit_v2.setText(f"{dlg.result_velocity:.4f}")
                self.edit_v2.setReadOnly(was_ro)
                self.lbl_v2_hint.setText(f"(断面: B={self._section_B}, h={self._section_h}, m={self._section_m})")
            else:
                self.edit_v2.clear()
                self.lbl_v2_hint.setText("(点击设置断面参数)")
            self._update_export_state()

    def _validate_inlet_velocity(self):
        """验证进口流速（仅对非自动策略有意义）"""
        strategy_text = self.combo_v2_strategy.currentText()
        if "自动" in strategy_text:
            return  # 自动模式无需校验，计算核心会保证 v₂ > v₁
        v1 = self._fval(self.edit_v1, 0)
        v2 = self._fval(self.edit_v2, 0)
        if v2 > 0 and v2 <= v1:
            InfoBar.warning("警告",
                "进口末端流速v₂应大于始端流速v₁\n建议切换为\"自动（=管道流速）\"策略",
                parent=self._info_parent(), duration=5000, position=InfoBarPosition.TOP)

    # ================================================================
    # 结构段管理
    # ================================================================
    def _build_default_common_segments(self):
        """构建一套完整的默认通用构件。"""
        if not SIPHON_AVAILABLE:
            return []
        # 进水口默认使用"进口稍微修圆"，系数取中值
        inlet_shape = InletOutletShape.SLIGHTLY_ROUNDED
        inlet_xi = sum(INLET_SHAPE_COEFFICIENTS[inlet_shape]) / 2  # 取范围中值
        # 出水口默认系数：优先用下游断面参数，否则用流量自动推算
        outlet_xi = self._estimate_outlet_xi_fallback()
        return [
            # 通用构件（仅贡献局部阻力系数ξ）
            StructureSegment(segment_type=SegmentType.INLET, locked=True,
                             inlet_shape=inlet_shape, xi_calc=inlet_xi,
                             direction=SegmentDirection.COMMON),
            StructureSegment(segment_type=SegmentType.TRASH_RACK,
                             trash_rack_params=TrashRackParams(),
                             xi_calc=CoefficientService.calculate_trash_rack_xi(TrashRackParams()),
                             direction=SegmentDirection.COMMON),
            StructureSegment(segment_type=SegmentType.GATE_SLOT, xi_user=0.10,
                             direction=SegmentDirection.COMMON),
            StructureSegment(segment_type=SegmentType.BYPASS_PIPE, xi_user=0.1,
                             direction=SegmentDirection.COMMON),
            StructureSegment(segment_type=SegmentType.PIPE_TRANSITION,
                             custom_label='收缩',
                             xi_user=CoefficientService.PIPE_TRANSITION_CONTRACT,
                             direction=SegmentDirection.COMMON),
            StructureSegment(segment_type=SegmentType.OTHER, xi_user=0.1,
                             direction=SegmentDirection.COMMON),
            StructureSegment(segment_type=SegmentType.OUTLET, locked=True, xi_calc=outlet_xi,
                             direction=SegmentDirection.COMMON),
        ]

    def _ensure_default_common_segments(self, refresh=True):
        """补齐默认通用构件，保留用户已有配置和管身数据。"""
        if not SIPHON_AVAILABLE:
            return
        defaults = self._build_default_common_segments()
        existing_common = [
            s for s in self.segments
            if s.direction == SegmentDirection.COMMON or is_common_type(s.segment_type)
        ]
        non_common = [
            s for s in self.segments
            if not (s.direction == SegmentDirection.COMMON or is_common_type(s.segment_type))
        ]

        used_ids = set()
        completed_common = []
        for default_seg in defaults:
            matched = None
            for seg in existing_common:
                if id(seg) in used_ids:
                    continue
                if seg.segment_type == default_seg.segment_type:
                    matched = seg
                    break
            if matched is None:
                completed_common.append(default_seg)
            else:
                matched.direction = SegmentDirection.COMMON
                completed_common.append(matched)
                used_ids.add(id(matched))

        # 保留用户额外添加的通用构件，尤其是多个“其他”类自定义项
        for seg in existing_common:
            if id(seg) not in used_ids and seg not in completed_common:
                seg.direction = SegmentDirection.COMMON
                completed_common.append(seg)

        self.segments = completed_common + non_common
        self._common_defaults_initialized = True
        if refresh:
            self._refresh_seg_table()
            self._update_canvas()
            self._update_data_status()

    def _initialize_default_common_segments(self, refresh=True):
        """首次初始化默认通用构件；已初始化的工况尊重用户删除。"""
        if not self._common_defaults_initialized:
            self._ensure_default_common_segments(refresh=refresh)
            return
        if refresh:
            self._refresh_seg_table()
            self._update_canvas()
            self._update_data_status()

    def _init_default_segments(self):
        """兼容旧按钮名：现在只补齐通用构件，不再重置或添加示例纵断面。"""
        self._ensure_default_common_segments()

    def _get_all_display_segments(self):
        """获取用于表格显示的所有段列表（通用构件 + 平面段 + 纵断面段）"""
        display = []
        # 1. 通用构件排在最前面
        for seg in self.segments:
            if seg.direction == SegmentDirection.COMMON:
                display.append((seg, 'common'))
        # 2. 平面段排在中间
        for seg in self.plan_segments:
            display.append((seg, 'plan'))
        # 3. 纵断面管身段排在最后（示例状态下不显示）
        if not self._longitudinal_is_example:
            for seg in self.segments:
                if seg.direction != SegmentDirection.COMMON:
                    display.append((seg, 'longitudinal'))
        return display

    def _refresh_seg_table(self):
        """刷新结构段表格"""
        self._update_export_state()
        self.seg_table.setRowCount(0)
        # 颜色
        c_common = QColor(255, 248, 225)   # 浅黄色背景 - 通用构件
        c_plan = QColor(232, 240, 254)     # 浅蓝色背景 - 平面段
        c_long = QColor(232, 245, 233)     # 浅绿色背景 - 纵断面段
        c_example = QColor(240, 244, 240)  # 灰绿色背景 - 纵断面示例数据

        display_segments = self._get_all_display_segments()

        # 表格为空时显示引导提示
        if not display_segments:
            self.seg_table.insertRow(0)
            hint1 = QTableWidgetItem("暂无结构段数据")
            hint1.setForeground(QBrush(QColor(153, 153, 153)))
            self.seg_table.setItem(0, 2, hint1)
            self.seg_table.insertRow(1)
            hint2 = QTableWidgetItem("点击\"导入DXF\"从CAD导入，或手动\"添加管身段\"")
            hint2.setForeground(QBrush(QColor(153, 153, 153)))
            self.seg_table.setItem(1, 2, hint2)

        for i, (seg, source) in enumerate(display_segments):
            row = self.seg_table.rowCount()
            self.seg_table.insertRow(row)

            # 分类与颜色
            is_example_row = (source == 'longitudinal' and self._longitudinal_is_example)
            if source == 'common':
                cat = "通用"
                bg = c_common
            elif source == 'plan':
                cat = "平面"
                bg = c_plan
            else:
                cat = "纵断面(示例)" if is_example_row else "纵断面"
                bg = c_example if is_example_row else c_long

            dir_str = seg.direction.value if hasattr(seg.direction, 'value') else str(seg.direction)

            # 类型显示（进水口附加形状名）
            type_display = seg.segment_type.value
            if seg.segment_type == SegmentType.INLET and seg.inlet_shape:
                type_display = f"进水口({seg.inlet_shape.value})"
            elif seg.segment_type == SegmentType.OUTLET:
                type_display = "出水口"
            elif seg.segment_type == SegmentType.TRASH_RACK:
                type_display = "拦污栅(已配置)" if getattr(seg, 'trash_rack_params', None) else "拦污栅(未配置)"
            elif seg.segment_type == SegmentType.PIPE_TRANSITION:
                lbl = getattr(seg, 'custom_label', '')
                type_display = f"管道渐变段({'扩散' if lbl == '扩散' else '收缩'})"
            elif seg.segment_type == SegmentType.OTHER and getattr(seg, 'custom_label', ''):
                type_display = seg.custom_label

            # 局部系数显示
            xi = seg.xi_user if seg.xi_user is not None else (seg.xi_calc if seg.xi_calc is not None else None)
            xi_str = f"{xi:.4f}" if xi is not None else ""

            # 高程显示（仅纵断面直管段/折管段有意义）
            start_elev = f"{seg.start_elevation:.3f}" if getattr(seg, 'start_elevation', None) is not None else ""
            end_elev = f"{seg.end_elevation:.3f}" if getattr(seg, 'end_elevation', None) is not None else ""

            # 实长显示
            sp_len = getattr(seg, 'spatial_length', 0)
            spatial_display = f"{sp_len:.2f}" if sp_len and sp_len > 0 else ""

            vals = [str(i + 1), cat, type_display, dir_str,
                    f"{seg.length:.3f}" if seg.length > 0 else "",
                    f"{seg.radius:.3f}" if seg.radius > 0 else "",
                    f"{seg.angle:.3f}" if seg.angle > 0 else "",
                    start_elev, end_elev, spatial_display, xi_str,
                    "是" if seg.locked else "否"]

            for col, val in enumerate(vals):
                item = QTableWidgetItem(val)
                item.setBackground(QBrush(bg))
                if is_example_row:
                    item.setForeground(QBrush(QColor(153, 153, 153)))
                    font = item.font()
                    font.setItalic(True)
                    item.setFont(font)
                self.seg_table.setItem(row, col, item)

        # 更新状态（包含平面段计数）
        n_common = sum(1 for s in self.segments if SIPHON_AVAILABLE and is_common_type(s.segment_type))
        n_long = sum(1 for s in self.segments if s.direction != SegmentDirection.COMMON
                     and (not SIPHON_AVAILABLE or not is_common_type(s.segment_type)))
        n_plan = len(self.plan_segments)
        total = n_common + n_long + n_plan
        parts = []
        if n_common > 0: parts.append(f"通用:{n_common}")
        if n_plan > 0: parts.append(f"平面:{n_plan}")
        if n_long > 0: parts.append(f"纵断面:{n_long}")
        self.lbl_seg_status.setText(f"{total} ({', '.join(parts)})" if parts else "0")

        # 显示/隐藏提示标签
        if hasattr(self, 'seg_hint_label'):
            self.seg_hint_label.setVisible(self._longitudinal_is_example)

        auto_resize_table(self.seg_table)
        self._refresh_plan_reverse_button()
        self._update_data_status()
        # 自动切换画布视图（与原版_auto_select_canvas_view一致）
        if self.canvas:
            self.canvas.auto_select_view()

    def _add_segment_dialog(self):
        """通过对话框添加结构段"""
        if not SIPHON_AVAILABLE:
            return
        if DIALOGS_AVAILABLE:
            dialog_ctx = self._get_segment_dialog_diameter_context()
            dlg = SegmentEditDialog(self, segment=None, **dialog_ctx)
            if dlg.exec() == QDialog.Accepted and dlg.result:
                # 插入到出水口之前
                insert_idx = len(self.segments)
                for i, s in enumerate(self.segments):
                    if s.segment_type == SegmentType.OUTLET:
                        insert_idx = i
                        break
                self.segments.insert(insert_idx, dlg.result)
                self._refresh_seg_table()
                self._update_canvas()
                # 手动添加的管身段无高程数据，不做反向同步（避免污染节点表）
        else:
            InfoBar.warning("不可用", "对话框组件未加载", parent=self._info_parent(),
                           duration=3000, position=InfoBarPosition.TOP)

    def _del_segment(self):
        rows = sorted(set(idx.row() for idx in self.seg_table.selectedIndexes()), reverse=True)
        if not rows:
            InfoBar.warning("提示", "请先选择要删除的行", parent=self._info_parent(),
                           duration=2000, position=InfoBarPosition.TOP)
            return
        # 解析选中行对应的实际段
        display_segments = self._get_all_display_segments()
        for r in rows:
            if r < 0 or r >= len(display_segments):
                continue
            seg, source = display_segments[r]
            # 平面段：DXF导入的可删除，推求水面线提取的不可删除
            if source == 'plan':
                if self._plan_source == 'water_profile':
                    InfoBar.warning("提示", "平面段由推求水面线表格自动提取，不可手动删除",
                                   parent=self._info_parent(), duration=3000, position=InfoBarPosition.TOP)
                    return
                # DXF导入的平面段允许删除，后续处理
            # 进出水口不允许删除
            if seg.segment_type in (SegmentType.INLET, SegmentType.OUTLET):
                InfoBar.warning("提示", "不能删除进水口或出水口",
                               parent=self._info_parent(), duration=3000, position=InfoBarPosition.TOP)
                return
        # 确认删除
        if not fluent_question(self, "确认", "确定要删除选中的结构段吗？"):
            return
        # 收集要删除的实际索引（在self.segments中）及平面段
        to_remove = []
        plan_to_remove = []
        has_long_del = False
        has_plan_del = False
        for r in rows:
            if r < 0 or r >= len(display_segments):
                continue
            seg, source = display_segments[r]
            if source in ('common', 'longitudinal'):
                idx = self.segments.index(seg)
                to_remove.append(idx)
                if source == 'longitudinal':
                    has_long_del = True
            elif source == 'plan':
                # DXF导入的平面段可删除
                try:
                    plan_idx = self.plan_segments.index(seg)
                    plan_to_remove.append(plan_idx)
                    has_plan_del = True
                except ValueError:
                    pass
        for idx in sorted(to_remove, reverse=True):
            if 0 <= idx < len(self.segments):
                self.segments.pop(idx)
        for idx in sorted(plan_to_remove, reverse=True):
            if 0 <= idx < len(self.plan_segments):
                self.plan_segments.pop(idx)
        if has_plan_del and self._plan_source == 'dxf':
            self._plan_segments_dirty_since_import = True
        self._refresh_seg_table()
        self._update_canvas()
        if has_long_del and len(self.longitudinal_nodes) >= 2:
            self._sync_segments_to_nodes()

    def _add_common_segment_dialog(self):
        """通过专用对话框添加通用构件"""
        if not SIPHON_AVAILABLE or not DIALOGS_AVAILABLE:
            return
        dlg = CommonSegmentAddDialog(self)
        if dlg.exec() == QDialog.Accepted and dlg.result:
            label, xi = dlg.result
            seg = StructureSegment(
                segment_type=SegmentType.OTHER,
                direction=SegmentDirection.COMMON,
                custom_label=label, xi_user=xi)
            # 插入到出水口之前
            insert_idx = len(self.segments)
            for i, s in enumerate(self.segments):
                if s.segment_type == SegmentType.OUTLET:
                    insert_idx = i
                    break
            self.segments.insert(insert_idx, seg)
            self._refresh_seg_table()
            self._update_canvas()

    def _add_pipe_transition(self):
        """快速插入管道渐变段（默认收缩 ξjb=0.05），双击可修改"""
        if not SIPHON_AVAILABLE:
            return
        seg = StructureSegment(
            segment_type=SegmentType.PIPE_TRANSITION,
            direction=SegmentDirection.COMMON,
            custom_label='收缩',
            xi_user=CoefficientService.PIPE_TRANSITION_CONTRACT)
        insert_idx = len(self.segments)
        for i, s in enumerate(self.segments):
            if s.segment_type == SegmentType.OUTLET:
                insert_idx = i
                break
        self.segments.insert(insert_idx, seg)
        self._refresh_seg_table()
        self._update_canvas()

    def _move_seg_up(self):
        """上移选中的结构段（保护进出水口和平面段）"""
        rows = sorted(set(idx.row() for idx in self.seg_table.selectedIndexes()))
        if not rows or rows[0] <= 0:
            return
        display_segments = self._get_all_display_segments()
        for r in rows:
            if r < 0 or r >= len(display_segments):
                return
            seg, source = display_segments[r]
            # 平面段和进出水口不允许移动
            if source == 'plan' or seg.segment_type in (SegmentType.INLET, SegmentType.OUTLET):
                return
            # 目标位置也要检查
            tgt_seg, tgt_source = display_segments[r - 1]
            if tgt_source != source or tgt_seg.segment_type in (SegmentType.INLET, SegmentType.OUTLET):
                return
        # 在self.segments中执行交换
        for r in rows:
            seg, source = display_segments[r]
            tgt_seg, _ = display_segments[r - 1]
            try:
                i1 = self.segments.index(seg)
                i2 = self.segments.index(tgt_seg)
                self.segments[i1], self.segments[i2] = self.segments[i2], self.segments[i1]
            except ValueError:
                return
        self._refresh_seg_table()
        for r in rows:
            self.seg_table.selectRow(r - 1)
        if (len(self.longitudinal_nodes) >= 2
                and any(display_segments[r][1] == 'longitudinal' for r in rows
                        if 0 <= r < len(display_segments))):
            self._sync_segments_to_nodes()

    def _move_seg_down(self):
        """下移选中的结构段（保护进出水口和平面段）"""
        display_segments = self._get_all_display_segments()
        rows = sorted(set(idx.row() for idx in self.seg_table.selectedIndexes()), reverse=True)
        if not rows or rows[0] >= len(display_segments) - 1:
            return
        for r in rows:
            if r < 0 or r >= len(display_segments):
                return
            seg, source = display_segments[r]
            if source == 'plan' or seg.segment_type in (SegmentType.INLET, SegmentType.OUTLET):
                return
            tgt_seg, tgt_source = display_segments[r + 1]
            if tgt_source != source or tgt_seg.segment_type in (SegmentType.INLET, SegmentType.OUTLET):
                return
        for r in rows:
            seg, source = display_segments[r]
            tgt_seg, _ = display_segments[r + 1]
            try:
                i1 = self.segments.index(seg)
                i2 = self.segments.index(tgt_seg)
                self.segments[i1], self.segments[i2] = self.segments[i2], self.segments[i1]
            except ValueError:
                return
        self._refresh_seg_table()
        for r in rows:
            self.seg_table.selectRow(r + 1)
        if (len(self.longitudinal_nodes) >= 2
                and any(display_segments[r][1] == 'longitudinal' for r in rows
                        if 0 <= r < len(display_segments))):
            self._sync_segments_to_nodes()

    def _clear_longitudinal(self):
        """清空纵断面管身段数据（保留通用构件），同步清空纵断面节点"""
        if not fluent_question(self, "确认", "确定要清空所有纵断面管身段吗？"):
            return
        self._push_long_undo()
        self.segments = [seg for seg in self.segments if seg.direction == SegmentDirection.COMMON]
        self._longitudinal_is_example = False
        self.longitudinal_nodes.clear()
        self.long_table.setRowCount(0)
        self._refresh_seg_table()
        self._update_canvas()

    def _clear_segments(self):
        self._push_long_undo()
        self.segments.clear()
        self.longitudinal_nodes.clear()
        self.long_table.setRowCount(0)
        self._longitudinal_is_example = False
        self._refresh_seg_table()
        self._update_canvas()

    def _on_seg_double_click(self, index):
        """双击结构段行 → 打开对应编辑对话框"""
        row = index.row()
        if not DIALOGS_AVAILABLE or not SIPHON_AVAILABLE:
            return

        # 通过三区映射解析实际段
        display_segments = self._get_all_display_segments()
        if row < 0 or row >= len(display_segments):
            return

        seg, source = display_segments[row]

        # 平面段允许编辑
        if source == 'plan':
            dialog_ctx = self._get_segment_dialog_diameter_context()
            dlg = SegmentEditDialog(self, segment=seg, direction=SegmentDirection.PLAN,
                                    **dialog_ctx)
            if dlg.exec() == QDialog.Accepted and dlg.result:
                try:
                    real_idx = self.plan_segments.index(seg)
                    self.plan_segments[real_idx] = dlg.result
                    self.plan_segments[real_idx].direction = SegmentDirection.PLAN
                    if self._plan_source == 'dxf':
                        self._plan_segments_dirty_since_import = True
                except ValueError:
                    pass
                self._refresh_seg_table()
                self._update_canvas()
            return

        # 锁定行编辑确认（进出水口等锁定构件除外，它们有专用对话框）
        if seg.locked and seg.segment_type not in (SegmentType.INLET, SegmentType.OUTLET):
            if not fluent_question(self, "提示", "该行已锁定，确定要编辑吗？"):
                return

        Q = self._fval(self.edit_Q, 10)
        v = self._fval(self.edit_v, 2)

        if seg.segment_type == SegmentType.INLET:
            dlg = InletShapeDialog(self, seg)
        elif seg.segment_type == SegmentType.OUTLET:
            # 转换为对话框期望的短键名
            dp_short = {
                'type': self._downstream_params.get('outlet_downstream_type', ''),
                'B': self._downstream_params.get('outlet_downstream_B'),
                'h': self._downstream_params.get('outlet_downstream_h'),
                'm': self._downstream_params.get('outlet_downstream_m'),
                'D': self._downstream_params.get('outlet_downstream_D'),
                'R': self._downstream_params.get('outlet_downstream_R'),
            }
            dlg = OutletShapeDialog(self, seg, Q=Q, v=v,
                                     downstream_params=dp_short)
        elif seg.segment_type == SegmentType.TRASH_RACK:
            dlg = TrashRackConfigDialog(self, seg.trash_rack_params)
            if dlg.exec() == QDialog.Accepted and dlg.result:
                try:
                    real_idx = self.segments.index(seg)
                    self.segments[real_idx].trash_rack_params = dlg.result
                    self.segments[real_idx].xi_calc = CoefficientService.calculate_trash_rack_xi(dlg.result)
                    self.segments[real_idx].xi_user = None
                except ValueError:
                    pass
                self._refresh_seg_table()
                self._update_canvas()
            return
        elif seg.segment_type in (SegmentType.GATE_SLOT, SegmentType.BYPASS_PIPE,
                                     SegmentType.PIPE_TRANSITION):
            dlg = SimpleCommonEditDialog(self, seg)
        elif seg.segment_type == SegmentType.OTHER and seg.direction == SegmentDirection.COMMON:
            dlg = CommonSegmentEditDialog(self, seg)
        else:
            dialog_ctx = self._get_segment_dialog_diameter_context()
            dlg = SegmentEditDialog(self, segment=seg, **dialog_ctx)

        if dlg.exec() == QDialog.Accepted and dlg.result:
            # 找到seg在self.segments中的真实索引
            try:
                real_idx = self.segments.index(seg)
                self.segments[real_idx] = dlg.result
            except ValueError:
                pass
            self._refresh_seg_table()
            self._update_canvas()
            # 反向同步：纵断面管身段编辑后更新节点表（仅当有有效节点数据时）
            if seg.direction != SegmentDirection.COMMON and len(self.longitudinal_nodes) >= 2:
                self._sync_segments_to_nodes()

    # ================================================================
    # 纵断面节点管理
    # ================================================================
    def _snapshot_long_table(self):
        rows = []
        for r in range(self.long_table.rowCount()):
            row = []
            for c in range(self.long_table.columnCount()):
                if c == 3:
                    combo = self.long_table.cellWidget(r, 3)
                    row.append(combo.currentText() if combo else "无")
                else:
                    item = self.long_table.item(r, c)
                    row.append(item.text() if item else "")
            rows.append({
                "values": row,
                "node_uid": self._get_long_row_uid(r),
            })
        return rows

    def _restore_long_table(self, snapshot):
        old_syncing = self._syncing
        self._syncing = True
        self._long_undo_group += 1
        try:
            self.long_table.setRowCount(0)
            for row_data in snapshot:
                if isinstance(row_data, dict):
                    self._add_long_node(
                        row_data.get("values"),
                        node_uid=row_data.get("node_uid"),
                    )
                else:
                    self._add_long_node(row_data)
        finally:
            self._long_undo_group -= 1
            self._syncing = old_syncing
        self._sync_nodes_to_segments()

    def _push_long_undo(self):
        if self._long_undo_group > 0 or self._syncing:
            return
        self._long_undo_stack.append(self._snapshot_long_table())
        if len(self._long_undo_stack) > 20:
            self._long_undo_stack.pop(0)
        self._long_redo_stack.clear()
        self._long_pre_edit_snapshot = None

    def _on_long_current_cell_changed(self, row, col, prev_row, prev_col):
        if self._long_undo_group == 0 and not self._syncing:
            self._long_pre_edit_snapshot = self._snapshot_long_table()

    def _undo_long_table(self):
        if not self._long_undo_stack:
            return
        self._long_redo_stack.append(self._snapshot_long_table())
        if len(self._long_redo_stack) > 20:
            self._long_redo_stack.pop(0)
        self._restore_long_table(self._long_undo_stack.pop())
        InfoBar.success("已撤销", "已恢复上一步操作",
                       parent=self._info_parent(), duration=2000, position=InfoBarPosition.TOP)

    def _redo_long_table(self):
        if not self._long_redo_stack:
            return
        self._long_undo_stack.append(self._snapshot_long_table())
        if len(self._long_undo_stack) > 20:
            self._long_undo_stack.pop(0)
        self._restore_long_table(self._long_redo_stack.pop())
        InfoBar.success("已重做", "已恢复上一步撤销的操作",
                       parent=self._info_parent(), duration=2000, position=InfoBarPosition.TOP)

    def _create_turn_type_combo(self):
        combo = QComboBox()
        combo.addItems(["无", "圆弧", "折线"])
        combo.setFont(QFont("Microsoft YaHei", 10))
        combo.currentTextChanged.connect(self._on_long_table_edited)
        return combo

    def _ensure_long_table_item(self, row, col):
        """确保纵断面节点表指定单元格存在 item。"""
        item = self.long_table.item(row, col)
        if item is None:
            item = QTableWidgetItem("")
            self.long_table.setItem(row, col, item)
        return item

    def _set_long_row_uid(self, row, node_uid):
        """把稳定节点标识写入纵断面节点表首列。"""
        item = self._ensure_long_table_item(row, 0)
        item.setData(LONG_NODE_UID_ROLE, node_uid or uuid.uuid4().hex)

    def _get_long_row_uid(self, row):
        """读取纵断面节点表行对应的稳定节点标识。"""
        item = self._ensure_long_table_item(row, 0)
        node_uid = item.data(LONG_NODE_UID_ROLE)
        if not node_uid:
            node_uid = uuid.uuid4().hex
            item.setData(LONG_NODE_UID_ROLE, node_uid)
        return node_uid

    def _set_long_row_arc_meta(self, row, node):
        """把纵断面圆弧隐藏元数据写入表格首列，避免刷新时丢失。"""
        item = self._ensure_long_table_item(row, 0)
        item.setData(LONG_NODE_ARC_CENTER_S_ROLE, getattr(node, "arc_center_s", None))
        item.setData(LONG_NODE_ARC_CENTER_Z_ROLE, getattr(node, "arc_center_z", None))
        item.setData(LONG_NODE_ARC_END_CHAINAGE_ROLE, getattr(node, "arc_end_chainage", None))
        item.setData(LONG_NODE_ARC_THETA_RAD_ROLE, getattr(node, "arc_theta_rad", None))

    def _get_long_row_arc_meta(self, row):
        """读取纵断面表格隐藏保存的圆弧元数据。"""
        item = self._ensure_long_table_item(row, 0)
        return {
            "arc_center_s": item.data(LONG_NODE_ARC_CENTER_S_ROLE),
            "arc_center_z": item.data(LONG_NODE_ARC_CENTER_Z_ROLE),
            "arc_end_chainage": item.data(LONG_NODE_ARC_END_CHAINAGE_ROLE),
            "arc_theta_rad": item.data(LONG_NODE_ARC_THETA_RAD_ROLE),
        }

    def _add_long_node(self, data=None, node_uid=None):
        self._push_long_undo()
        row = self.long_table.rowCount()
        self.long_table.insertRow(row)
        combo = self._create_turn_type_combo()
        self.long_table.setCellWidget(row, 3, combo)
        for col in range(self.long_table.columnCount()):
            if col == 3:
                continue
            self._ensure_long_table_item(row, col)
        if data and isinstance(data, (list, tuple)):
            for col, val in enumerate(data):
                if col == 3:
                    idx = combo.findText(str(val))
                    if idx >= 0: combo.setCurrentIndex(idx)
                elif col < self.long_table.columnCount():
                    self.long_table.item(row, col).setText(str(val) if val else "")
        self._set_long_row_uid(row, node_uid)

    def _del_long_node(self):
        rows = sorted(set(idx.row() for idx in self.long_table.selectedIndexes()), reverse=True)
        if not rows:
            InfoBar.warning("提示", "请先选择要删除的行", parent=self._info_parent(),
                           duration=2000, position=InfoBarPosition.TOP)
            return
        if self._longitudinal_is_example:
            self._longitudinal_is_example = False
        self._push_long_undo()
        self._long_undo_group += 1
        for r in rows:
            self.long_table.removeRow(r)
        self._long_undo_group -= 1
        self._sync_nodes_to_segments()

    def _clear_long_nodes(self):
        if self.long_table.rowCount() > 0 or self.longitudinal_nodes:
            if not fluent_question(self, "确认", "确定要清空所有纵断面节点数据吗？"):
                return
        self._push_long_undo()
        self.long_table.setRowCount(0)
        self.longitudinal_nodes.clear()
        self.segments = [seg for seg in self.segments if seg.direction == SegmentDirection.COMMON]
        self._longitudinal_is_example = False
        self._refresh_seg_table()
        self._update_canvas()

    def _refresh_long_table(self):
        """从 self.longitudinal_nodes 刷新表格"""
        old_syncing = self._syncing
        self._syncing = True
        try:
            self.long_table.setRowCount(0)
            for nd in self.longitudinal_nodes:
                tt_str = "无"
                if nd.turn_type == TurnType.ARC: tt_str = "圆弧"
                elif nd.turn_type == TurnType.FOLD: tt_str = "折线"
                data = [
                    f"{nd.chainage:.3f}",
                    f"{nd.elevation:.3f}",
                    f"{nd.vertical_curve_radius:.3f}" if nd.vertical_curve_radius > 0 else "",
                    tt_str,
                    f"{nd.turn_angle:.3f}" if nd.turn_angle > 0 else "",
                ]
                self._add_long_node(data, node_uid=getattr(nd, "node_uid", None))
                self._set_long_row_arc_meta(self.long_table.rowCount() - 1, nd)

            # 示例数据样式：灰色斜体
            if self._longitudinal_is_example:
                for row in range(self.long_table.rowCount()):
                    for col in range(self.long_table.columnCount()):
                        if col == 3:  # 转弯类型列是ComboBox
                            continue
                        item = self.long_table.item(row, col)
                        if item:
                            item.setForeground(QBrush(QColor(153, 153, 153)))
                            font = item.font()
                            font.setItalic(True)
                            item.setFont(font)

            # 显示/隐藏提示标签
            if hasattr(self, 'long_hint_label'):
                self.long_hint_label.setVisible(self._longitudinal_is_example)

            auto_resize_table(self.long_table)
        finally:
            self._syncing = old_syncing

    # ---- 平面DXF导入 / 撤回 / 清空 ----
    def _push_plan_undo(self):
        """保存当前平面数据快照到撤回栈"""
        snapshot = {
            'plan_segments': copy.deepcopy(self.plan_segments),
            'plan_feature_points': copy.deepcopy(self.plan_feature_points),
            'plan_total_length': self.plan_total_length,
            'plan_source': self._plan_source,
            'plan_segments_dirty_since_import': self._plan_segments_dirty_since_import,
        }
        self._plan_undo_stack.append(snapshot)
        # 限制栈深度
        if len(self._plan_undo_stack) > 20:
            self._plan_undo_stack.pop(0)

    def _undo_plan_import(self):
        """撤回上一次平面导入操作"""
        if not self._plan_undo_stack:
            InfoBar.warning("提示", "没有可撤回的平面操作",
                           parent=self._info_parent(), duration=2000, position=InfoBarPosition.TOP)
            return
        snapshot = self._plan_undo_stack.pop()
        self.plan_segments = snapshot['plan_segments']
        self.plan_feature_points = snapshot['plan_feature_points']
        self.plan_total_length = snapshot['plan_total_length']
        self._plan_source = snapshot['plan_source']
        self._plan_segments_dirty_since_import = snapshot.get(
            'plan_segments_dirty_since_import', False
        )
        self._refresh_seg_table()
        self._update_canvas()
        self._update_data_status()
        InfoBar.success("已撤回", "平面数据已恢复到上一次状态",
                       parent=self._info_parent(), duration=3000, position=InfoBarPosition.TOP)

    def _clear_plan_data(self):
        """清空所有平面数据"""
        if not self.plan_segments and not self.plan_feature_points:
            InfoBar.warning("提示", "当前没有平面数据",
                           parent=self._info_parent(), duration=2000, position=InfoBarPosition.TOP)
            return
        if not fluent_question(self, "确认", "确定要清空所有平面数据吗？\n（包括平面段和特征点）"):
            return
        self._push_plan_undo()
        self.plan_segments.clear()
        self.plan_feature_points.clear()
        self.plan_total_length = 0.0
        self._plan_source = 'none'
        self._plan_segments_dirty_since_import = False
        self._refresh_seg_table()
        self._update_canvas()
        self._update_data_status()
        InfoBar.success("已清空", "平面数据已全部清除",
                       parent=self._info_parent(), duration=3000, position=InfoBarPosition.TOP)

    def _refresh_plan_reverse_button(self):
        """根据当前平面数据来源刷新“平面反向”按钮显隐。"""
        if not getattr(self, 'btn_reverse_plan', None):
            return
        should_show = (
            self._plan_source == 'dxf' and
            len(self.plan_feature_points) >= 2
        )
        self.btn_reverse_plan.setVisible(should_show)

    def _has_real_longitudinal_data(self):
        """返回当前是否存在可参与独立叠加计算的真实纵断面数据。"""
        return len(self.longitudinal_nodes) >= 2 and not self._longitudinal_is_example

    def _has_calculation_geometry(self):
        """判断是否已有平面、纵断面或手工管身段几何。"""
        if self.plan_segments or self.plan_feature_points or self.plan_total_length > 0:
            return True
        if self._has_real_longitudinal_data():
            return True
        for seg in self.segments:
            if seg.direction == SegmentDirection.COMMON or is_common_type(seg.segment_type):
                continue
            return True
        return False

    def _reverse_plan_dxf(self):
        """按当前平面特征点反转 DXF 平面方向，并重建平面段。"""
        if self._plan_source != 'dxf' or len(self.plan_feature_points) < 2:
            return

        was_dirty = self._plan_segments_dirty_since_import
        self._push_plan_undo()

        plan_points, plan_segments, total_length = DxfParser.reverse_plan_geometry(
            self.plan_feature_points
        )
        self.plan_feature_points = plan_points
        self.plan_segments = plan_segments
        self.plan_total_length = total_length
        self._plan_segments_dirty_since_import = False

        self._refresh_seg_table()
        self._update_segment_coefficients()
        self._update_canvas()
        self._update_data_status()

        detail = f"已按当前平面特征点重建首尾方向，平面总长: {format_length_m(self.plan_total_length)}。"
        if was_dirty:
            detail += "\n平面段已按特征点重建，之前的手工平面段修改已被覆盖，可用撤回平面恢复。"
        InfoBar.success(
            "平面反向完成",
            detail,
            parent=self._info_parent(),
            duration=5000,
            position=InfoBarPosition.TOP,
        )

    def _import_plan_dxf(self):
        """导入平面DXF文件（工程坐标多段线）"""
        if not DXF_AVAILABLE:
            InfoBar.warning("不可用", "DXF解析器未加载", parent=self._info_parent(),
                           duration=3000, position=InfoBarPosition.TOP)
            return
        # 冲突保护：如果已有平面数据，弹窗确认
        if self.plan_feature_points or self.plan_segments:
            source_text = "DXF导入" if self._plan_source == 'dxf' else (
                "推求水面线提取" if self._plan_source == 'water_profile' else "已有")
            if not fluent_question(self, "平面数据冲突",
                    f"当前已有{source_text}的平面数据（{len(self.plan_feature_points)}个特征点，"
                    f"{len(self.plan_segments)}个平面段）。\n\n"
                    "导入新的平面DXF将覆盖现有平面数据，是否继续？"):
                return
        # 选择文件
        _res_dir = os.path.join(_siphon_dir, "resources")
        if not os.path.isdir(_res_dir):
            _res_dir = ""
        filepath, _ = QFileDialog.getOpenFileName(self, "选择平面DXF文件",
            _res_dir, "DXF文件 (*.dxf);;所有文件 (*.*)")
        if not filepath:
            return
        try:
            plan_points, plan_segs, message = DxfParser.parse_plan_polyline(filepath)
            if not plan_points and not plan_segs:
                InfoBar.error("导入失败", message or "DXF文件中未找到平面多段线数据",
                             parent=self._info_parent(), duration=4000, position=InfoBarPosition.TOP)
                return
            # 保存撤回快照
            self._push_plan_undo()
            # 替换平面数据
            self.plan_feature_points = plan_points
            self.plan_segments = plan_segs
            if plan_points:
                self.plan_total_length = plan_points[-1].chainage
            elif plan_segs:
                self.plan_total_length = sum(s.length for s in plan_segs)
            else:
                self.plan_total_length = 0.0
            self._plan_source = 'dxf'
            self._plan_segments_dirty_since_import = False
            self._initialize_default_common_segments(refresh=False)
            # 刷新UI
            self._refresh_seg_table()
            self._update_segment_coefficients()
            self._update_canvas()
            self._update_data_status()
            # 提示信息
            pt_info = f"特征点: {len(plan_points)} 个" if plan_points else ""
            seg_info = f"平面段: {len(plan_segs)} 个" if plan_segs else ""
            length_info = f"平面总长: {format_length_m(self.plan_total_length)}"
            arcs = sum(1 for s in plan_segs if s.segment_type == SegmentType.BEND)
            folds = sum(1 for s in plan_segs if s.segment_type == SegmentType.FOLD)
            turn_info = ""
            if arcs or folds:
                parts = []
                if arcs: parts.append(f"弯管{arcs}个")
                if folds: parts.append(f"折管{folds}个")
                turn_info = f"（{', '.join(parts)}）"
            spatial_info = ""
            if self._has_real_longitudinal_data():
                spatial_info = "\n已检测到纵断面数据，将使用平面+纵断面独立叠加计算"
            else:
                spatial_info = "\n未检测到纵断面数据，将使用平面独立计算模式"
            reverse_hint = "\n若方向相反，可点击“平面反向”纠正首尾。"
            detail_parts = [p for p in [pt_info, seg_info, length_info + turn_info] if p]
            InfoBar.success("平面DXF导入成功",
                f"{message}\n{', '.join(detail_parts)}{spatial_info}{reverse_hint}",
                parent=self._info_parent(), duration=6000, position=InfoBarPosition.TOP)
        except Exception as e:
            InfoBar.error("导入失败", str(e), parent=self._info_parent(),
                         duration=5000, position=InfoBarPosition.TOP)

    def _import_dxf(self):
        if not DXF_AVAILABLE:
            InfoBar.warning("不可用", "DXF解析器未加载", parent=self._info_parent(),
                           duration=3000, position=InfoBarPosition.TOP)
            return

        # 检查是否有现有数据，弹出确认对话框
        if len(self.longitudinal_nodes) > 0:
            if not fluent_question(self, "确认替换",
                "当前已有纵断面数据，导入DXF将替换现有数据。\n\n是否继续？"):
                return

        # 默认打开示例DXF所在的resources目录
        _res_dir = os.path.join(_siphon_dir, "resources")
        if not os.path.isdir(_res_dir):
            _res_dir = ""
        filepath, _ = QFileDialog.getOpenFileName(self, "选择纵断面DXF文件",
            _res_dir, "DXF文件 (*.dxf);;所有文件 (*.*)")
        if not filepath:
            return
        try:
            # 计算桩号偏移量：使多段线起点X对齐到进口MC桩号（有平面数据）或归零（无平面数据）
            chainage_offset = 0.0
            try:
                if hasattr(DxfParser, "get_longitudinal_profile_start_x"):
                    x_start = DxfParser.get_longitudinal_profile_start_x(filepath)
                else:
                    import ezdxf as _ezdxf

                    _doc = _ezdxf.readfile(filepath)
                    _msp = _doc.modelspace()
                    _polys = list(_msp.query('LWPOLYLINE'))
                    if not _polys:
                        _polys = list(_msp.query('POLYLINE'))
                    if not _polys:
                        raise ValueError("DXF文件中未找到纵断面数据")
                    _polyline = _polys[0]
                    if hasattr(_polyline, 'get_points'):
                        _first_point = list(_polyline.get_points(format='xyseb'))[0]
                        x_start = _first_point[0]
                    elif hasattr(_polyline, 'vertices'):
                        _first_vertex = list(_polyline.vertices)[0]
                        x_start = _first_vertex.dxf.location.x
                    else:
                        raise ValueError("错误：无法解析多段线顶点")
                if self.plan_feature_points:
                    mc_inlet = self.plan_feature_points[0].chainage
                    chainage_offset = mc_inlet - x_start
                else:
                    chainage_offset = -x_start
            except Exception:
                pass

            # 解析纵断面为变坡点节点表
            long_nodes, message = DxfParser.parse_longitudinal_profile(
                filepath, chainage_offset=chainage_offset)

            if not long_nodes:
                InfoBar.error("导入失败", message or "DXF文件中未找到纵断面数据",
                             parent=self._info_parent(), duration=4000, position=InfoBarPosition.TOP)
                return

            self._push_long_undo()
            self._long_undo_group += 1
            try:
                self._clear_long_nodes()
                self.longitudinal_nodes = long_nodes
                self._longitudinal_is_example = False
                self._refresh_long_table()
            finally:
                self._long_undo_group -= 1

            # 同时用传统方式解析生成 StructureSegment（用于表格显示）
            try:
                segments, h_bottom, seg_msg = DxfParser.parse_dxf(filepath)
                if segments:
                    # 保留已有的通用构件，只替换管身段
                    old_common = [s for s in self.segments
                                  if s.direction == SegmentDirection.COMMON
                                  and s.segment_type not in (SegmentType.INLET, SegmentType.OUTLET)]
                    dxf_inlet = None
                    dxf_outlet = None
                    dxf_pipe = []
                    for s in segments:
                        if s.segment_type == SegmentType.INLET:
                            dxf_inlet = s
                        elif s.segment_type == SegmentType.OUTLET:
                            dxf_outlet = s
                        else:
                            dxf_pipe.append(s)
                    rebuilt_long_pipe = self._nodes_to_segments(long_nodes)
                    for pipe_seg in rebuilt_long_pipe:
                        pipe_seg.locked = True
                    if rebuilt_long_pipe:
                        dxf_pipe = rebuilt_long_pipe
                    # 保留已有进水口的形状和系数设置
                    existing_inlet = next((s for s in self.segments
                                           if s.segment_type == SegmentType.INLET), None)
                    inlet_seg = existing_inlet if existing_inlet else dxf_inlet
                    existing_outlet = next((s for s in self.segments
                                            if s.segment_type == SegmentType.OUTLET), None)
                    outlet_seg = existing_outlet if existing_outlet else dxf_outlet
                    # 重新组装
                    new_segments = []
                    if inlet_seg:
                        new_segments.append(inlet_seg)
                    new_segments.extend(old_common)
                    if outlet_seg:
                        new_segments.append(outlet_seg)
                    new_segments.extend(dxf_pipe)
                    self.segments = new_segments
            except Exception:
                pass

            self._initialize_default_common_segments(refresh=False)
            self._refresh_seg_table()

            # DXF导入成功后，强制切换到纵断面视图
            if self.canvas:
                self.canvas.set_view_mode("profile")
                self._update_zoom_label()
            self._update_segment_coefficients()
            self._update_canvas()
            self._update_data_status()

            # 详细提示信息
            node_info = f"变坡点节点: {len(long_nodes)} 个"
            turns = sum(1 for nd in long_nodes if nd.turn_type != TurnType.NONE)
            if turns > 0:
                node_info += f"（其中转弯 {turns} 个）"
            spatial_info = ""
            if self.plan_feature_points:
                spatial_info = "\n已检测到平面数据，将使用平面+纵断面独立叠加计算"
            else:
                spatial_info = "\n未检测到平面数据，将使用纵断面独立计算模式"
            InfoBar.success("导入成功",
                f"{message}\n{node_info}{spatial_info}",
                parent=self._info_parent(), duration=6000, position=InfoBarPosition.TOP)
        except Exception as e:
            InfoBar.error("导入失败", str(e), parent=self._info_parent(),
                         duration=5000, position=InfoBarPosition.TOP)

    def _build_longitudinal_nodes(self):
        """从纵断面节点表构建LongitudinalNode列表（并补全坡角信息）"""
        if not SIPHON_AVAILABLE:
            return []
        nodes = []
        for r in range(self.long_table.rowCount()):
            chainage = self._cell_float(self.long_table, r, 0)
            elevation = self._cell_float(self.long_table, r, 1)
            vcr = self._cell_float(self.long_table, r, 2)
            combo = self.long_table.cellWidget(r, 3)
            tt_str = combo.currentText() if combo else "无"
            angle = self._cell_float(self.long_table, r, 4)
            node_uid = self._get_long_row_uid(r)
            arc_meta = self._get_long_row_arc_meta(r)
            tt = TurnType.NONE
            if tt_str == "圆弧": tt = TurnType.ARC
            elif tt_str == "折线": tt = TurnType.FOLD
            nodes.append(LongitudinalNode(
                chainage=chainage, elevation=elevation,
                vertical_curve_radius=vcr, turn_type=tt, turn_angle=angle,
                arc_center_s=arc_meta.get("arc_center_s"),
                arc_center_z=arc_meta.get("arc_center_z"),
                arc_end_chainage=arc_meta.get("arc_end_chainage"),
                arc_theta_rad=arc_meta.get("arc_theta_rad"),
                node_uid=node_uid))
        # 补全坡角：从相邻节点的高程差推算 slope_before / slope_after
        n = len(nodes)
        for i in range(n):
            if i > 0:
                ds = nodes[i].chainage - nodes[i - 1].chainage
                dz = nodes[i].elevation - nodes[i - 1].elevation
                if abs(ds) > 1e-6:
                    nodes[i].slope_before = math.atan2(dz, abs(ds))
                    nodes[i - 1].slope_after = nodes[i].slope_before
            if i == 0 and n > 1:
                ds = nodes[1].chainage - nodes[0].chainage
                dz = nodes[1].elevation - nodes[0].elevation
                if abs(ds) > 1e-6:
                    nodes[0].slope_after = math.atan2(dz, abs(ds))
                    nodes[0].slope_before = nodes[0].slope_after
        if n >= 2:
            nodes[-1].slope_after = nodes[-1].slope_before
        return nodes

    # ================================================================
    # 双向同步：纵断面节点 ↔ 结构段
    # ================================================================
    def _on_long_table_edited(self, *_args):
        """节点表编辑（单元格值变更 / 转弯类型下拉框切换）后触发正向同步"""
        if self._syncing:
            return

        if self._longitudinal_is_example:
            self._longitudinal_is_example = False

        if self._long_undo_group == 0 and self._long_pre_edit_snapshot is not None:
            self._long_undo_stack.append(self._long_pre_edit_snapshot)
            if len(self._long_undo_stack) > 20:
                self._long_undo_stack.pop(0)
            self._long_redo_stack.clear()
            self._long_pre_edit_snapshot = None
        self._sync_nodes_to_segments()

    def _sync_nodes_to_segments(self):
        """正向同步：从纵断面节点表重建管身段（保留通用构件）"""
        if not SIPHON_AVAILABLE or self._syncing:
            return
        # 统计已填写桩号的有效行
        valid_rows = 0
        for r in range(self.long_table.rowCount()):
            item = self.long_table.item(r, 0)
            if item and item.text().strip():
                valid_rows += 1
        self._syncing = True
        try:
            nodes = self._build_longitudinal_nodes()
            common = [s for s in self.segments if s.direction == SegmentDirection.COMMON]
            old_long_segs = [s for s in self.segments if s.direction == SegmentDirection.LONGITUDINAL]
            if valid_rows < 2 or len(nodes) < 2:
                # 节点不足：清空纵断面管身段，保留通用构件
                self.segments = common
                self.longitudinal_nodes = nodes
                self._refresh_seg_table()
                self._update_canvas()
                return
            new_long_segs = self._nodes_to_segments(nodes)
            self._copy_long_segment_coefficients(
                old_long_segs, self.longitudinal_nodes, new_long_segs, nodes
            )
            self.segments = common + new_long_segs
            self.longitudinal_nodes = nodes
            self._update_segment_coefficients()
            self._refresh_seg_table()
            self._update_canvas()
        finally:
            self._syncing = False

    def _get_long_segment_sync_key(self, seg, nodes):
        """生成纵断面转弯段同步用匹配键，优先使用稳定节点标识。"""
        if seg.source_long_node_index is None:
            return None
        if seg.segment_type not in (SegmentType.BEND, SegmentType.FOLD):
            return None
        idx = seg.source_long_node_index
        if 0 <= idx < len(nodes):
            node_uid = getattr(nodes[idx], 'node_uid', '')
            if node_uid:
                return ('uid', seg.segment_type, node_uid)
        return ('index', seg.segment_type, idx)

    def _copy_long_segment_coefficients(self, old_long_segs, old_nodes, new_long_segs, new_nodes):
        """按来源节点映射复制纵断面转弯段的手工/自动局部系数。"""
        old_lookup = {}
        for seg in old_long_segs:
            key = self._get_long_segment_sync_key(seg, old_nodes)
            if key is None:
                continue
            old_lookup.setdefault(key, []).append(seg)

        for seg in new_long_segs:
            key = self._get_long_segment_sync_key(seg, new_nodes)
            if key is None:
                continue
            matched = old_lookup.get(key, [])
            if not matched and key[0] == 'uid':
                fallback_key = ('index', key[1], seg.source_long_node_index)
                matched = old_lookup.get(fallback_key, [])
            if len(matched) != 1:
                continue
            old_seg = matched[0]
            seg.xi_user = old_seg.xi_user
            seg.xi_calc = old_seg.xi_calc
            seg.locked = old_seg.locked

    def _sync_segments_to_nodes(self):
        """反向同步：从纵断面管身段重建节点表"""
        if not SIPHON_AVAILABLE or self._syncing:
            return
        self._syncing = True
        try:
            long_segs = [s for s in self.segments
                         if s.direction != SegmentDirection.COMMON]
            if not long_segs:
                self.longitudinal_nodes.clear()
                self._refresh_long_table()
                return
            nodes = self._segments_to_nodes(long_segs)
            self.longitudinal_nodes = nodes
            self._refresh_long_table()
        finally:
            self._syncing = False

    def _nodes_to_segments(self, nodes):
        """将变坡点节点列表转换为纵断面管身段列表

        映射规则（与 DxfParser 产出一致）：
        - ARC 节点 → BEND 段（弧段从该节点到下一节点）
        - FOLD 节点 → FOLD 段（合并折点前后两段）
        - 其余相邻节点 → STRAIGHT 段
        """
        if len(nodes) < 2:
            return []
        segments = []
        i = 0
        while i < len(nodes) - 1:
            curr = nodes[i]
            nxt = nodes[i + 1]
            ds = nxt.chainage - curr.chainage
            dz = nxt.elevation - curr.elevation
            length = math.sqrt(ds ** 2 + dz ** 2) if (abs(ds) > 1e-9 or abs(dz) > 1e-9) else 0.0

            if curr.turn_type == TurnType.ARC and curr.vertical_curve_radius > 0:
                # 弧段：从 ARC 节点到下一节点
                arc_theta_rad = curr.arc_theta_rad if curr.arc_theta_rad else math.radians(curr.turn_angle)
                arc_length = length
                arc_end_chainage = (
                    curr.arc_end_chainage
                    if curr.arc_end_chainage is not None
                    else nxt.chainage
                )
                arc_geometry = None
                if (curr.arc_center_s is not None and curr.arc_center_z is not None and
                        arc_theta_rad and arc_end_chainage is not None):
                    center = (curr.arc_center_s, curr.arc_center_z)
                    start_radius = math.hypot(curr.chainage - center[0], curr.elevation - center[1])
                    end_radius = math.hypot(nxt.chainage - center[0], nxt.elevation - center[1])
                    radius_tol = max(0.05, curr.vertical_curve_radius * 0.02)
                    if (abs(start_radius - curr.vertical_curve_radius) <= radius_tol and
                            abs(end_radius - curr.vertical_curve_radius) <= radius_tol):
                        arc_length = curr.vertical_curve_radius * abs(arc_theta_rad)
                        arc_geometry = build_arc_geometry(
                            kind="profile",
                            mode="dxf_segment",
                            start=(curr.chainage, curr.elevation),
                            end=(nxt.chainage, nxt.elevation),
                            center=center,
                            radius=curr.vertical_curve_radius,
                            sweep_rad=abs(arc_theta_rad),
                            clockwise=infer_arc_clockwise(
                                (curr.chainage, curr.elevation),
                                (nxt.chainage, nxt.elevation),
                                center,
                                abs(arc_theta_rad),
                            ),
                            start_chainage=curr.chainage,
                            end_chainage=arc_end_chainage,
                        )
                segments.append(StructureSegment(
                    segment_type=SegmentType.BEND,
                    length=round(arc_length, 4),
                    radius=curr.vertical_curve_radius,
                    angle=curr.turn_angle if curr.turn_angle > 0 else math.degrees(abs(arc_theta_rad)),
                    start_elevation=curr.elevation,
                    end_elevation=nxt.elevation,
                    direction=SegmentDirection.LONGITUDINAL,
                    source_long_node_index=i,
                    coordinates=[(curr.chainage, curr.elevation), (nxt.chainage, nxt.elevation)],
                    arc_geometry=arc_geometry,
                ))
                i += 1

            elif curr.turn_type == TurnType.FOLD and curr.turn_angle > 0:
                # 残余折点（上一轮 look-ahead 未消费）
                segments.append(StructureSegment(
                    segment_type=SegmentType.FOLD,
                    length=round(length, 4),
                    angle=curr.turn_angle,
                    start_elevation=curr.elevation,
                    end_elevation=nxt.elevation,
                    direction=SegmentDirection.LONGITUDINAL,
                    source_long_node_index=i,
                    coordinates=[(curr.chainage, curr.elevation), (nxt.chainage, nxt.elevation)],
                ))
                i += 1

            elif nxt.turn_type == TurnType.FOLD:
                # 折点在 nxt：合并前后两段为一个 FOLD 段
                if i + 2 < len(nodes):
                    nxt2 = nodes[i + 2]
                    ds2 = nxt2.chainage - nxt.chainage
                    dz2 = nxt2.elevation - nxt.elevation
                    length2 = math.sqrt(ds2 ** 2 + dz2 ** 2) if (abs(ds2) > 1e-9 or abs(dz2) > 1e-9) else 0.0
                    segments.append(StructureSegment(
                        segment_type=SegmentType.FOLD,
                        length=round(length + length2, 4),
                        angle=nxt.turn_angle,
                        start_elevation=curr.elevation,
                        end_elevation=nxt2.elevation,
                        direction=SegmentDirection.LONGITUDINAL,
                        source_long_node_index=i + 1,
                        coordinates=[
                            (curr.chainage, curr.elevation),
                            (nxt.chainage, nxt.elevation),
                            (nxt2.chainage, nxt2.elevation),
                        ],
                    ))
                    i += 2
                else:
                    # 折点在末端，无后续段
                    segments.append(StructureSegment(
                        segment_type=SegmentType.FOLD,
                        length=round(length, 4),
                        angle=nxt.turn_angle,
                        start_elevation=curr.elevation,
                        end_elevation=nxt.elevation,
                        direction=SegmentDirection.LONGITUDINAL,
                        source_long_node_index=i + 1,
                        coordinates=[(curr.chainage, curr.elevation), (nxt.chainage, nxt.elevation)],
                    ))
                    i += 1

            else:
                # 直管段
                segments.append(StructureSegment(
                    segment_type=SegmentType.STRAIGHT,
                    length=round(length, 4),
                    start_elevation=curr.elevation,
                    end_elevation=nxt.elevation,
                    direction=SegmentDirection.LONGITUDINAL,
                    coordinates=[(curr.chainage, curr.elevation), (nxt.chainage, nxt.elevation)],
                ))
                i += 1
        return segments

    def _segments_to_nodes(self, long_segs):
        """将纵断面管身段列表转换为变坡点节点列表

        反向映射规则：
        - STRAIGHT → 起终点各一个 NONE 节点
        - BEND    → 起点 ARC 节点 + 终点 NONE 节点
        - FOLD    → 起点 NONE + 折点 FOLD（长度中点近似）+ 终点 NONE
        """
        if not long_segs:
            return []
        # 保留起始桩号（避免丢失 DXF 导入的偏移量）
        chainage = self.longitudinal_nodes[0].chainage if self.longitudinal_nodes else 0.0
        nodes = []

        for seg_index, seg in enumerate(long_segs):
            s_elev = seg.start_elevation if seg.start_elevation is not None else 0.0
            e_elev = seg.end_elevation if seg.end_elevation is not None else 0.0
            dh = e_elev - s_elev
            ds = math.sqrt(max(0.0, seg.length ** 2 - dh ** 2)) if seg.length > 0 else 0.0

            # 起点节点（与上一段终点合并）
            if not nodes or abs(nodes[-1].chainage - chainage) > 0.001:
                nodes.append(LongitudinalNode(
                    chainage=round(chainage, 3),
                    elevation=round(s_elev, 3),
                    turn_type=TurnType.NONE,
                ))

            if seg.segment_type == SegmentType.BEND:
                # 将起点升级为 ARC 节点
                nodes[-1].turn_type = TurnType.ARC
                nodes[-1].vertical_curve_radius = seg.radius
                nodes[-1].turn_angle = seg.angle
                arc_geometry = clone_arc_geometry(seg.arc_geometry)
                if arc_geometry is None:
                    arc_geometry = self._infer_legacy_profile_arc_geometry(long_segs, seg_index, chainage)
                if arc_geometry is not None:
                    center = arc_geometry.get('center')
                    if isinstance(center, list) and len(center) >= 2:
                        nodes[-1].arc_center_s = center[0]
                        nodes[-1].arc_center_z = center[1]
                    nodes[-1].arc_end_chainage = arc_geometry.get('end_chainage')
                    nodes[-1].arc_theta_rad = arc_geometry.get('sweep_rad')
                    if nodes[-1].turn_angle <= 0:
                        nodes[-1].turn_angle = math.degrees(abs(arc_geometry.get('sweep_rad', 0.0)))
                    chainage = arc_geometry.get('end_chainage', chainage + ds)
                else:
                    chainage += ds
                nodes.append(LongitudinalNode(
                    chainage=round(chainage, 3),
                    elevation=round(e_elev, 3),
                    turn_type=TurnType.NONE,
                ))

            elif seg.segment_type == SegmentType.FOLD:
                # 折点按长度等分近似放在中点
                half_ds = ds / 2.0
                fold_elev = (s_elev + e_elev) / 2.0
                chainage += half_ds
                nodes.append(LongitudinalNode(
                    chainage=round(chainage, 3),
                    elevation=round(fold_elev, 3),
                    turn_type=TurnType.FOLD,
                    turn_angle=seg.angle,
                ))
                chainage += half_ds
                nodes.append(LongitudinalNode(
                    chainage=round(chainage, 3),
                    elevation=round(e_elev, 3),
                    turn_type=TurnType.NONE,
                ))

            else:
                # 直管段
                chainage += ds
                nodes.append(LongitudinalNode(
                    chainage=round(chainage, 3),
                    elevation=round(e_elev, 3),
                    turn_type=TurnType.NONE,
                ))

        # 补全坡角
        n = len(nodes)
        for i in range(n):
            if i > 0:
                d_s = nodes[i].chainage - nodes[i - 1].chainage
                d_z = nodes[i].elevation - nodes[i - 1].elevation
                if abs(d_s) > 1e-6:
                    slope = math.atan2(d_z, abs(d_s))
                    nodes[i].slope_before = slope
                    nodes[i - 1].slope_after = slope
        if n >= 1:
            nodes[0].slope_before = nodes[0].slope_after
        if n >= 2:
            nodes[-1].slope_after = nodes[-1].slope_before
        return nodes

    # ================================================================
    # 计算
    # ================================================================
    def _get_global_params(self):
        try:
            Q = float(self.edit_Q.text())
            v_guess = float(self.edit_v.text())
            n = float(self.edit_n.text())
            xi_inlet = float(self.edit_xi_inlet.text())
            xi_outlet = float(self.edit_xi_outlet.text())
        except (ValueError, TypeError) as e:
            InfoBar.error("输入错误", f"参数格式错误\n{str(e)}",
                         parent=self._info_parent(), duration=5000, position=InfoBarPosition.TOP)
            return None

        v1 = self._fval(self.edit_v1, 0)
        v_out = self._fval(self.edit_v_out, 0)
        v3 = self._fval(self.edit_v3, 0)

        # v₂策略
        strategy_text = self.combo_v2_strategy.currentText()
        v2_strategy = V2_STRATEGY_MAP.get(strategy_text, V2Strategy.AUTO_PIPE)

        if v2_strategy == V2Strategy.AUTO_PIPE:
            v2 = 0.0
        elif v2_strategy == V2Strategy.V1_PLUS_02:
            v2 = v1 + 0.2
        else:
            v2 = self._fval(self.edit_v2, 0)

        # 渐变段型式
        inlet_type = GRADIENT_TYPE_MAP.get(self.combo_inlet_type.currentText(), GradientType.NONE)
        outlet_type = GRADIENT_TYPE_MAP.get(self.combo_outlet_type.currentText(), GradientType.NONE)

        num_pipes = max(1, self.spin_num_pipes.value()) if hasattr(self, 'spin_num_pipes') else 1

        return GlobalParameters(
            Q=Q, v_guess=v_guess, roughness_n=n,
            inlet_type=inlet_type, outlet_type=outlet_type,
            v_channel_in=v1, v_pipe_in=v2,
            v_channel_out=v_out, v_pipe_out=v3,
            xi_inlet=xi_inlet, xi_outlet=xi_outlet,
            v2_strategy=v2_strategy,
            num_pipes=num_pipes
        )

    def _execute_calculation(self):
        self._result_inputs = None
        self._update_export_state()
        if not SIPHON_AVAILABLE:
            InfoBar.error("不可用", "计算引擎未加载", parent=self._info_parent(),
                         duration=5000, position=InfoBarPosition.TOP)
            return
        # 检查示例数据：只有在纵断面是示例数据且没有平面数据时才阻止计算
        has_plan_data = len(self.plan_segments) > 0 or len(self.plan_feature_points) > 0
        if self._longitudinal_is_example and len(self.longitudinal_nodes) > 0 and not has_plan_data:
            InfoBar.error("无法计算", "当前纵断面为示例数据，请先导入DXF或手动添加真实数据",
                         parent=self._info_parent(), duration=5000, position=InfoBarPosition.TOP)
            return
        if not self._has_calculation_geometry():
            InfoBar.error("无法计算", "请先导入平面 DXF、纵断面 DXF，或手动添加管身段",
                         parent=self._info_parent(), duration=5000, position=InfoBarPosition.TOP)
            return
        # 方案D：计算前验证拟定流速是否已确认
        if not self._validate_v_before_calc():
            return
        # 计算前验证管道根数是否已确认
        if not self._validate_num_pipes_before_calc():
            return
        try:
            params = self._get_global_params()
            if params is None:
                return
            if params.Q <= 0:
                InfoBar.error("输入错误", "设计流量必须大于0", parent=self._info_parent(),
                             duration=3000, position=InfoBarPosition.TOP)
                return
            if params.v_guess <= 0:
                InfoBar.error("输入错误", "拟定流速必须大于0", parent=self._info_parent(),
                             duration=3000, position=InfoBarPosition.TOP)
                return

            # 方案B：平面转弯半径倍数未确认时弹出黄色警告（不阻断）
            self._warn_turn_n_if_needed()

            # v₂验证（非阻断，仅警告）
            self._validate_inlet_velocity()

            # 同步纵断面节点
            self.longitudinal_nodes = self._build_longitudinal_nodes()

            # 自定义管径以复选框当前状态为准
            D_override = self._get_effective_d_override()

            verbose = True

            # 确定加大比例（与其他4个面板保持一致：单次传入引擎）
            inc_pct_for_engine = None
            v1_inc_for_engine = None
            v2_inc_for_engine = None
            v3_inc_for_engine = None
            if self.inc_cb.isChecked():
                try:
                    increase_resolution = resolve_increase_input(
                        use_increase=True,
                        mode=self._current_increase_mode(),
                        design_q=params.Q,
                        percent_text=self.edit_inc.text().strip(),
                        q_increased_text=self.inc_q_edit.text().strip(),
                        disabled_percent=0.0,
                    )
                except ValueError as exc:
                    InfoBar.warning(
                        "参数错误",
                        str(exc),
                        parent=self._info_parent(),
                        duration=5000,
                        position=InfoBarPosition.TOP,
                    )
                    return
                inc_pct_for_engine = increase_resolution.engine_increase_percent

                # 读取加大流量工况的流速参数
                v1_inc_text = self.edit_v1_inc.text().strip()
                v3_inc_text = self.edit_v3_inc.text().strip()
                
                # 校验 v1_inc 和 v3_inc 必填
                if not v1_inc_text or not v3_inc_text:
                    InfoBar.warning("参数不完整",
                        "勾选加大流量时，必须输入加大工况的 v₁加大 和 v₃加大",
                        parent=self._info_parent(), duration=5000, position=InfoBarPosition.TOP)
                    return
                
                try:
                    v1_inc_for_engine = float(v1_inc_text)
                    v3_inc_for_engine = float(v3_inc_text)
                except ValueError:
                    InfoBar.warning("参数错误",
                        "v₁加大 和 v₃加大 必须为有效数字",
                        parent=self._info_parent(), duration=5000, position=InfoBarPosition.TOP)
                    return
                
                # v2_inc: 根据策略决定是否需要用户输入
                strategy = self.combo_v2_strategy.currentText()
                if strategy in ["断面参数计算", "指定输入"]:
                    v2_inc_text = self.edit_v2_inc.text().strip()
                    if not v2_inc_text:
                        InfoBar.warning("参数不完整",
                            f"当前 v₂策略为\"{strategy}\"，必须输入加大工况的 v₂加大",
                            parent=self._info_parent(), duration=5000, position=InfoBarPosition.TOP)
                        return
                    try:
                        v2_inc_for_engine = float(v2_inc_text)
                    except ValueError:
                        InfoBar.warning("参数错误",
                            "v₂加大 必须为有效数字",
                            parent=self._info_parent(), duration=5000, position=InfoBarPosition.TOP)
                        return

            if self._longitudinal_is_example:
                long_nodes_for_calc = []
                segs_for_calc = [s for s in self.segments if s.direction == SegmentDirection.COMMON]
            else:
                long_nodes_for_calc = self.longitudinal_nodes
                segs_for_calc = self.segments
            result = HydraulicCore.execute_calculation(
                params, segs_for_calc,
                diameter_override=D_override,
                verbose=verbose,
                plan_segments=self.plan_segments,
                plan_total_length=self.plan_total_length,
                plan_feature_points=self.plan_feature_points,
                longitudinal_nodes=long_nodes_for_calc,
                increase_percent=inc_pct_for_engine,
                v1_inc=v1_inc_for_engine,
                v2_inc=v2_inc_for_engine,
                v3_inc=v3_inc_for_engine,
            )
            result = self._attach_increase_summary_meta(result)
            self.calculation_result = result
            self.clear_result_button.setEnabled(True)
            self.calculation_result_increased = None  # 单次计算，结果在 result 本身
            self._inc_pct_used = inc_pct_for_engine or 0.0
            self._refresh_seg_table()

            # 回填流速
            self._fill_back_velocities(result)

            # 计算完成后刷新R值显示（追加✓确认标记）
            self._update_turn_R(confirmed=True)

            # 流速上限校核（仅提示，不阻止，仅加大流量工况）
            if result.increase_percent > 0 and result.velocity_increased > 2.5:
                InfoBar.warning("流速提示",
                    f"加大流量工况管道流速 {result.velocity_increased:.3f} m/s 超过建议上限 2.5 m/s",
                    parent=self._info_parent(), duration=6000, position=InfoBarPosition.TOP)

            if result.ignored_manual_overrides:
                ignored_count = len(result.ignored_manual_overrides)
                InfoBar.warning(
                    "手工局部系数提示",
                    f"本次有 {ignored_count} 条手工局部系数未被采用，详细计算过程已说明原因。",
                    parent=self._info_parent(),
                    duration=6000,
                    position=InfoBarPosition.TOP,
                )

            # 水损阈值检查（针对加大流量工况）
            threshold_str = self.edit_threshold.text().strip()
            if threshold_str and result.increase_percent > 0:
                try:
                    threshold = float(threshold_str)
                    if threshold > 0 and result.total_head_loss_inc > threshold:
                        InfoBar.warning("水损超限提醒",
                            f"加大流量工况总水面落差 ΔZ加大 = {result.total_head_loss_inc:.4f} m，"
                            f"已超过设定阈值 {threshold:.2f} m。"
                            f"建议调整拟定流速、管径或其他参数后重新计算。",
                            parent=self._info_parent(), duration=8000, position=InfoBarPosition.TOP)
                except ValueError:
                    pass

            # 显示结果（format_result 已内置加大工况展示）
            if not self._suppress_result_display:
                summary = self._format_result_with_increase(result, show_steps=False)
                self.summary_text.setPlainText(summary)
                if result.calculation_steps:
                    detail = self._format_result_with_increase(result, show_steps=True)
                    self.detail_text.setPlainText(detail)
                    self._detail_text_cache = detail
                    self.result_notebook.setCurrentIndex(1)
                else:
                    self.detail_text.clear()
                    self._detail_text_cache = ""
                    self.result_notebook.setCurrentIndex(0)

                self.params_notebook.setCurrentWidget(self._result_tab)

                InfoBar.success("计算完成",
                    f"D={result.diameter:.3f}m  v={result.velocity:.3f}m/s  ΔZ={result.total_head_loss:.4f}m",
                    parent=self._info_parent(), duration=5000, position=InfoBarPosition.TOP)

            # 更新公式展示
            self._update_formula_display(result)

            self._result_inputs = self._calculation_input_state()
            # 标记数据已修改，触发自动保存
            self._mark_dirty()

            # 更新画布和状态
            self._update_canvas()
            self._update_data_status()

            # N（管道根数）— 计算成功后视为已确认，避免重复提醒
            if not self._num_pipes_user_confirmed:
                self._num_pipes_user_confirmed = True
                self._update_num_pipes_style()

            # 标记进程内确认状态（支持自动确认）
            if self.siphon_manager:
                self.siphon_manager.mark_runtime_confirmed(self.siphon_name)
                # 保存到 SiphonManager
                self._save_to_manager()

            if self.on_result_callback:
                self.on_result_callback(result)
            self.data_changed.emit()

        except Exception as e:
            InfoBar.error("计算错误", f"计算过程发生错误: {str(e)}", parent=self._info_parent(),
                         duration=5000, position=InfoBarPosition.TOP)
            self.detail_text.setPlainText(f"计算过程发生错误:\n{traceback.format_exc()}")
            self.result_notebook.setCurrentIndex(1)
            self.params_notebook.setCurrentWidget(self._result_tab)

    def _fill_back_velocities(self, result):
        """计算完成后回填实际使用的流速值（保留来源标注）"""
        green = f"color:{S};"

        # v（拟定流速）— 标记已参与计算（保持方案D的绿色边框样式）
        self.edit_v.setStyleSheet(
            f"LineEdit {{ border: 1.5px solid {S}; background: #F1F8E9; }}"
        )
        cur_v = self.lbl_v_hint.text()
        if '已从主表导入' in cur_v or '已导入' in cur_v:
            self.lbl_v_hint.setText("(已导入, ✓已参与计算)")
        else:
            self.lbl_v_hint.setText("(✓已参与计算)")
        self.lbl_v_hint.setStyleSheet(f"color:{S};font-size:12px;font-weight:bold;")

        # v₁ — 保留来源信息
        self.edit_v1.setText(f"{result.velocity_channel_in:.4f}")
        self.edit_v1.setStyleSheet(green)
        cur_v1 = self.lbl_v1_hint.text()
        if '已从主表导入' in cur_v1 or '已导入' in cur_v1:
            self.lbl_v1_hint.setText("(已导入, ✓已参与计算)")
        else:
            self.lbl_v1_hint.setText("(✓已参与计算)")
        self.lbl_v1_hint.setStyleSheet(f"color:{S};font-size:12px;")

        # v₂
        was_ro = self.edit_v2.isReadOnly()
        self.edit_v2.setReadOnly(False)
        self.edit_v2.setText(f"{result.velocity_pipe_in:.4f}")
        self.edit_v2.setStyleSheet(green)
        self.edit_v2.setReadOnly(was_ro)
        strategy = self.combo_v2_strategy.currentText()
        if "自动" in strategy:
            self.lbl_v2_hint.setText("(已计算: 取管道流速)")
        elif "v₁" in strategy:
            self.lbl_v2_hint.setText("(已计算: v₁ + 0.2)")
        elif "断面" in strategy:
            self.lbl_v2_hint.setText("(已计算: 断面反算)")
        else:
            self.lbl_v2_hint.setText("(已计算: 指定输入)")
        self.lbl_v2_hint.setStyleSheet(f"color:{S};font-size:12px;")

        # v_out — 出口渐变段始端流速（= 实际管道流速）
        self.edit_v_out.setText(f"{result.velocity_outlet_start:.4f}")
        self.edit_v_out.setStyleSheet(green)
        self.lbl_vout_hint.setText("(已计算: 管道流速)")
        self.lbl_vout_hint.setStyleSheet(f"color:{S};font-size:12px;")

        # v₃ — 保留来源信息
        self.edit_v3.setText(f"{result.velocity_channel_out:.4f}")
        self.edit_v3.setStyleSheet(green)
        cur_v3 = self.lbl_v3_hint.text()
        if '已从主表导入' in cur_v3 or '已导入' in cur_v3:
            self.lbl_v3_hint.setText("(已导入, ✓已参与计算)")
        else:
            self.lbl_v3_hint.setText("(✓已参与计算)")
        self.lbl_v3_hint.setStyleSheet(f"color:{S};font-size:12px;")

    def _update_formula_display(self, result):
        """计算完成后更新公式展示区（已迁移至 离线 HTML 静态渲染，无需动态更新）"""
        pass

    # ================================================================
    # 画布更新
    # ================================================================
    def _update_canvas(self):
        """更新画布（100ms防抖，与原版一致）"""
        if not hasattr(self, '_canvas_timer'):
            self._canvas_timer = QTimer(self)
            self._canvas_timer.setSingleShot(True)
            self._canvas_timer.timeout.connect(self._do_update_canvas)
        self._canvas_timer.start(100)

    def _do_update_canvas(self):
        if self.canvas:
            self.canvas.set_data(
                segments=self.segments,
                plan_segments=self.plan_segments,
                plan_feature_points=self.plan_feature_points,
                plan_total_length=self.plan_total_length,
                longitudinal_nodes=self.longitudinal_nodes,
                longitudinal_is_example=self._longitudinal_is_example,
            )
            self.canvas.auto_select_view()
            self._update_zoom_label()
            self._update_canvas_hint()
            self._sync_canvas_viewer()

    def _update_data_status(self):
        """更新数据状态标签。"""
        has_plan_points = len(self.plan_feature_points) >= 2
        has_plan_segments = len(self.plan_segments) > 0 or self.plan_total_length > 0
        has_long_nodes = self._has_real_longitudinal_data()

        if has_plan_points and has_long_nodes:
            mode = "模式: 平面+纵断面（独立叠加）"
            color = "#008800"
        elif has_plan_points and not has_long_nodes:
            mode = "模式: 仅平面（独立计算）"
            color = "#CC6600"
        elif has_long_nodes and not has_plan_points:
            mode = "模式: 仅纵断面（独立计算）"
            color = "#CC6600"
        elif has_plan_segments:
            mode = "模式: 仅平面（独立计算）"
            color = "#CC6600"
        elif self._longitudinal_is_example:
            mode = "模式: 无平面/纵断面数据"
            color = "#CC6600"
        else:
            mode = "模式: 无平面/纵断面数据"
            color = "#CC0000"

        # 附加数据计数
        counts = []
        n_seg = len(self.segments)
        n_long = len(self.longitudinal_nodes)
        n_plan = len(self.plan_feature_points)
        if n_seg: counts.append(f"结构段:{n_seg}")
        if n_long: counts.append(f"节点:{n_long}")
        if n_plan: counts.append(f"IP点:{n_plan}")
        if self.plan_total_length > 0:
            counts.append(f"平面长:{self.plan_total_length:.1f}m")
        # 平面数据来源标记
        if self._plan_source == 'dxf':
            counts.append("平面:DXF")
        elif self._plan_source == 'water_profile':
            counts.append("平面:水面线")

        text = mode
        if counts:
            text += "  |  " + ", ".join(counts)
        self.lbl_data_status.setText(text)
        self.lbl_data_status.setStyleSheet(f"color:{color};font-size:12px;background:transparent;border:none;")

    # ================================================================
    # 辅助函数
    # ================================================================
    def _fval(self, edit, default=0.0):
        t = edit.text().strip()
        if not t: return default
        try: return float(t)
        except ValueError: return default

    def _cell_float(self, table, row, col, default=0.0):
        item = table.item(row, col)
        if not item: return default
        t = item.text().strip()
        if not t: return default
        try: return float(t)
        except ValueError: return default

    def _info_parent(self):
        return self

    def _clear_results(self):
        self.summary_text.clear()
        self.detail_text.clear()
        self.export_result_button.setEnabled(False)
        self.clear_result_button.setEnabled(False)
        InfoBar.success("已清空", "计算结果已清空。", parent=self._info_parent(), duration=1800)
        self.calculation_result = None
        self.calculation_result_increased = None
        self._result_inputs = None
        self._detail_text_cache = ""
        self.data_changed.emit()

    # ================================================================
    # 导出
    # ================================================================
    def _export_word(self):
        """导出Word计算书（工程产品运行卡格式）"""
        if not WORD_EXPORT_AVAILABLE:
            InfoBar.warning("缺少依赖",
                "当前安装包缺少 Word 导出组件，请重新安装完整版。",
                parent=self._info_parent(), duration=6000, position=InfoBarPosition.TOP)
            return
        if self.get_result() is None:
            InfoBar.warning("请先计算", "请按当前参数计算后导出。", parent=self._info_parent(),
                           duration=3000, position=InfoBarPosition.TOP)
            return
        # 若当前结果缺少详细步骤，以verbose模式重新计算一次
        if not self.calculation_result.calculation_steps and SIPHON_AVAILABLE:
            try:
                params = self._get_global_params()
                if params:
                    self.longitudinal_nodes = self._build_longitudinal_nodes()
                    if self._longitudinal_is_example:
                        long_nodes_for_calc = []
                        segs_for_calc = [s for s in self.segments if s.direction == SegmentDirection.COMMON]
                    else:
                        long_nodes_for_calc = self.longitudinal_nodes
                        segs_for_calc = self.segments
                    D_override = self._get_effective_d_override()
                    result = HydraulicCore.execute_calculation(
                        params, segs_for_calc,
                        diameter_override=D_override,
                        verbose=True,
                        plan_segments=self.plan_segments,
                        plan_total_length=self.plan_total_length,
                        plan_feature_points=self.plan_feature_points,
                        longitudinal_nodes=long_nodes_for_calc,
                    )
                    result = self._attach_increase_summary_meta(result)
                    self.calculation_result = result
            except Exception:
                pass
        name = self.edit_name.text().strip() or "倒虹吸"
        meta = load_meta()
        auto_purpose = build_calc_purpose('siphon', project=meta.project_name, name=name, section_type='')
        dlg = ExportConfirmDialog('siphon', '倒虹吸水力计算书', auto_purpose, parent=self._info_parent())
        from PySide6.QtWidgets import QDialog
        if dlg.exec() != QDialog.Accepted:
            return
        self._word_export_meta = dlg.get_meta()
        self._word_export_purpose = dlg.get_calc_purpose()
        self._word_export_refs = dlg.get_references()
        default_fn = f"{name}水力计算书.docx"
        from app_渠系计算前端.export_utils import choose_export_path
        filepath, _ = choose_export_path(self, "保存计算书",
            default_fn, "Word文档 (*.docx);;所有文件 (*.*)")
        if not filepath:
            return
        try:
            self._build_word_report(filepath)
            ask_open_file(filepath, self._info_parent())
        except PermissionError:
            InfoBar.error("文件被占用", "无法写入文件，请先关闭已打开的同名Word文档，然后重新操作。",
                         parent=self._info_parent(), duration=8000, position=InfoBarPosition.TOP)
        except Exception as e:
            InfoBar.error("导出失败", f"Word导出失败: {str(e)}",
                         parent=self._info_parent(), duration=5000, position=InfoBarPosition.TOP)

    def _build_word_report(self, filepath):
        """构建Word报告文档（工程产品运行卡格式）"""
        r = self.calculation_result
        name = self.edit_name.text().strip() or "倒虹吸"
        meta = getattr(self, '_word_export_meta', load_meta())
        purpose = getattr(self, '_word_export_purpose', '')
        refs = getattr(self, '_word_export_refs', REFERENCES_BASE.get('siphon', []))

        doc = create_engineering_report_doc(
            meta=meta,
            calc_title='倒虹吸水力计算书',
            calc_content_desc=f'{name}倒虹吸水力计算',
            calc_purpose=purpose,
            references=refs,
            calc_program_text=f'渠系建筑物水力计算系统 V{APP_VERSION}\n倒虹吸水力计算',
        )
        doc.add_page_break()

        # 5. 基础公式
        doc_add_eng_h(doc, '5、基础公式')
        doc_add_formula(doc, r'D = \sqrt{\frac{4Q}{\pi v}}', '理论管径：')
        doc_add_formula(doc, r'A = \frac{\pi D^2}{4}', '断面积：')
        doc_add_formula(doc, r'R = \frac{D}{4}', '水力半径：')
        doc_add_formula(doc, r'C = \frac{1}{n} R^{1/6}', '谢才系数：')
        doc_add_formula(doc, r'h_f = \frac{L \cdot v^2}{C^2 \cdot R}', '沿程水头损失：')
        doc_add_formula(doc, r'h_j = \sum \xi \cdot \frac{v^2}{2g}', '局部水头损失：')
        doc_add_formula(doc, r'\Delta Z = \Delta Z_1 + \Delta Z_2 - \Delta Z_3', '总水面落差：')

        # 6. 设计参数
        doc_add_eng_h(doc, '6、设计参数')
        _np_word = self.spin_num_pipes.value() if hasattr(self, 'spin_num_pipes') else 1
        _Q_word = self._fval(self.edit_Q)
        params = [
            ("名称", name),
            ("设计流量 Q", f"{_Q_word:.4f} m³/s"),
            ("拟定流速 v", f"{self._fval(self.edit_v):.4f} m/s"),
            ("管道根数 N", f"{_np_word} 根"),
        ] + ([(f"单管流量 Q/N", f"{_Q_word/_np_word:.4f} m³/s")] if _np_word > 1 else []) + [
            ("糙率 n", f"{self._fval(self.edit_n):.4f}"),
            ("平面转弯半径倍数 n", f"{self._fval(self.edit_turn_n):.1f}"),
            ("进口渐变段型式", self.combo_inlet_type.currentText()),
            ("进口渐变段系数 ξ₁", f"{self._fval(self.edit_xi_inlet):.4f}"),
            ("出口渐变段型式", self.combo_outlet_type.currentText()),
            ("出口渐变段系数 ξ₂", f"{self._fval(self.edit_xi_outlet):.4f}"),
        ]
        # v₂策略
        strategy = self.combo_v2_strategy.currentText()
        params.append(("v₂策略", strategy))
        # 流速
        v1 = self._fval(self.edit_v1, 0)
        v2 = self._fval(self.edit_v2, 0)
        v_out = self._fval(self.edit_v_out, 0)
        v3 = self._fval(self.edit_v3, 0)
        if v1 > 0:
            params.append(("进口始端流速 v₁", f"{v1:.4f} m/s"))
        if v2 > 0:
            params.append(("进口末端流速 v₂", f"{v2:.4f} m/s"))
        if v_out > 0:
            params.append(("出口始端流速 v_out", f"{v_out:.4f} m/s"))
        if v3 > 0:
            params.append(("出口末端流速 v₃", f"{v3:.4f} m/s"))
        for line in self._increase_summary_lines(r):
            title, value = line.split(" = ", 1)
            params.append((title, value))
        doc_add_param_table(doc, params)

        # 7. 计算结果
        doc_add_eng_h(doc, '7、计算结果')
        results = [
            ("理论管径 D理论", f"{r.diameter_theory:.4f} m"),
            ("设计管径 D", f"{r.diameter:.4f} m"),
            ("断面积 A", f"{r.area:.4f} m²"),
            ("管内流速 v", f"{r.velocity:.4f} m/s"),
            ("水力半径 Rh", f"{r.hydraulic_radius:.4f} m"),
            ("谢才系数 C", f"{r.chezy_c:.4f}"),
            ("进口渐变段落差 ΔZ₁", f"{r.loss_inlet:.4f} m"),
            ("管道段水头损失 ΔZ₂", f"{r.loss_pipe:.4f} m"),
            ("  其中沿程损失 hf", f"{r.loss_friction:.4f} m"),
            ("  其中局部损失 hj", f"{r.loss_local:.4f} m"),
            ("出口渐变段落差 ΔZ₃", f"{r.loss_outlet:.4f} m"),
            ("总水面落差 ΔZ", f"{r.total_head_loss:.4f} m"),
            ("管道总长", f"{r.total_length:.4f} m"),
        ]
        doc_add_result_table(doc, results)

        # 8. 详细计算过程
        if r.calculation_steps:
            steps_text = "\n".join(r.calculation_steps)
            doc_add_eng_h(doc, '8、详细计算过程')
            doc_render_calc_text_eng(doc, steps_text)
        else:
            summary = self.summary_text.toPlainText()
            if summary:
                doc_add_eng_h(doc, '8、计算过程')
                doc_render_calc_text_eng(doc, summary, skip_title_keyword='计算结果汇总')

        doc.save(filepath)

    def _export_excel(self):
        if self.get_result() is None:
            return
        try:
            import openpyxl
            from openpyxl.styles import Font, Alignment
        except ImportError:
            InfoBar.warning("缺少依赖", "当前安装包缺少 Excel 导出组件，请重新安装完整版。", parent=self._info_parent(),
                           duration=4000, position=InfoBarPosition.TOP)
            return
        from app_渠系计算前端.export_utils import choose_export_path
        filepath, _ = choose_export_path(self, "导出Excel",
            "倒虹吸水力计算结果.xlsx", "Excel文件 (*.xlsx)")
        if not filepath: return
        try:
            r = self.calculation_result
            wb = openpyxl.Workbook()
            ws = wb.active
            ws.title = "倒虹吸计算结果"
            name = self.edit_name.text().strip() or "倒虹吸"
            ws['A1'] = f"{name} — 水力计算结果报告"
            ws['A1'].font = Font(size=14, bold=True)
            ws.merge_cells('A1:D1')
            ws['A1'].alignment = Alignment(horizontal='center')
            _np_xl = self.spin_num_pipes.value() if hasattr(self, 'spin_num_pipes') else 1
            _Q_xl = self._fval(self.edit_Q)
            _np_xl_rows = ([("单管流量 Q/N", f"{_Q_xl/_np_xl:.3f} m³/s")] if _np_xl > 1 else [])
            data_rows = [
                ("设计流量 Q", f"{_Q_xl:.3f} m³/s"),
                ("拟定流速 v", f"{self._fval(self.edit_v):.3f} m/s"),
                ("管道根数 N", f"{_np_xl} 根"),
            ] + _np_xl_rows + [
                ("糙率 n", f"{self._fval(self.edit_n):.4f}"),
                ("", ""),
                ("理论管径", f"{r.diameter_theory:.4f} m"),
                ("设计管径 D", f"{r.diameter:.4f} m"),
                ("断面积 A", f"{r.area:.4f} m²"),
                ("管内流速 v", f"{r.velocity:.4f} m/s"),
                ("水力半径 R_h", f"{r.hydraulic_radius:.4f} m"),
                ("谢才系数 C", f"{r.chezy_c:.4f}"),
                ("", ""),
                ("进口渐变段落差 ΔZ1", f"{r.loss_inlet:.4f} m"),
                ("管道段水头损失 ΔZ2", f"{r.loss_pipe:.4f} m"),
                ("  沿程损失 hf", f"{r.loss_friction:.4f} m"),
                ("  局部损失 hj", f"{r.loss_local:.4f} m"),
                ("出口渐变段落差 ΔZ3", f"{r.loss_outlet:.4f} m"),
                ("总水面落差 ΔZ", f"{r.total_head_loss:.4f} m"),
                ("管道总长", f"{r.total_length:.4f} m"),
            ]
            for i, (key, val) in enumerate(data_rows, 3):
                ws.cell(row=i, column=1, value=key)
                ws.cell(row=i, column=2, value=val)
                if key and not key.startswith(" "):
                    ws.cell(row=i, column=1).font = Font(bold=True)
            wb.save(filepath)
            ask_open_file(filepath, self._info_parent())
        except PermissionError:
            InfoBar.error("文件被占用", "无法写入文件，请先关闭已打开的同名文件（如Excel等），然后重新操作。",
                         parent=self._info_parent(), duration=8000, position=InfoBarPosition.TOP)
        except Exception as e:
            InfoBar.error("导出失败", str(e), parent=self._info_parent(),
                         duration=5000, position=InfoBarPosition.TOP)

    def _export_txt(self):
        if self.get_result() is None:
            return
        txt = self.summary_text.toPlainText()
        detail = self.detail_text.toPlainText()
        if not txt and not detail:
            InfoBar.warning("提示", "无内容可导出", parent=self._info_parent(),
                           duration=2000, position=InfoBarPosition.TOP)
            return
        name = self.edit_name.text().strip() or "倒虹吸"
        default_fn = f"{name}水力计算报告.txt"
        from app_渠系计算前端.export_utils import choose_export_path
        filepath, _ = choose_export_path(self, "导出TXT",
            default_fn, "文本文件 (*.txt)")
        if not filepath: return
        try:
            content = f"名称: {name}\n\n{txt}"
            if detail:
                content += "\n\n" + detail
            with open(filepath, 'w', encoding='utf-8') as f:
                f.write(content)
            ask_open_file(filepath, self._info_parent())
        except PermissionError:
            InfoBar.error("文件被占用", "无法写入文件，请先关闭已打开的同名文件（如记事本等），然后重新操作。",
                         parent=self._info_parent(), duration=8000, position=InfoBarPosition.TOP)
        except Exception as e:
            InfoBar.error("导出失败", str(e), parent=self._info_parent(),
                         duration=5000, position=InfoBarPosition.TOP)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        auto_resize_table(self.seg_table)

    # ================================================================
    # 工况管理
    # ================================================================
    def _on_case_selected(self, case):
        """切换工况"""
        if self._data_dirty:
            self._do_autosave()
        self._remember_current_case_confirmation_state()
        self._apply_confirmation_state()
        try:
            data = self.case_manager.load_case_data(case)
            self.from_dict(data)
            self._current_case_key = self._get_case_state_key(case)
            self._apply_confirmation_state(self._case_confirmation_states.get(self._current_case_key))

            self._data_dirty = False
        except:
            # 新工况或加载失败时保持空白
            self._current_case_key = self._get_case_state_key(case)
            self.longitudinal_nodes = []
            self.segments = []
            self.plan_segments = []
            self.plan_feature_points = []
            self.plan_total_length = 0.0
            self._common_defaults_initialized = False
            self._longitudinal_is_example = False
            self._plan_source = 'none'
            if hasattr(self, 'long_table'):
                self.long_table.setRowCount(0)
            self._initialize_default_common_segments(refresh=False)
            self._refresh_seg_table()
            self._update_canvas()
            self._update_data_status()
            self._apply_confirmation_state(self._case_confirmation_states.get(self._current_case_key))
            self._refresh_pipe_design_feedback()
            self._data_dirty = False

    def _is_example_longitudinal_data(self):
        """检测当前纵断面数据是否为示例数据"""
        if not SIPHON_AVAILABLE or len(self.longitudinal_nodes) != 13:
            return False
        # 全节点匹配，避免真实项目碰巧首尾接近示例时被误清空。
        expected = [
            (0.000000, 113.843926),
            (45.712018, 96.839824),
            (47.556994, 95.635625),
            (79.544004, 62.673827),
            (100.454474, 49.630903),
            (103.100657, 48.873275),
            (145.103537, 48.873275),
            (148.139331, 49.900372),
            (180.860185, 74.903192),
            (181.621780, 75.383155),
            (211.582699, 90.685004),
            (212.401207, 91.015542),
            (249.872603, 102.418880),
        ]
        for node, (chainage, elevation) in zip(self.longitudinal_nodes, expected):
            if abs(node.chainage - chainage) >= 0.01:
                return False
            if abs(node.elevation - elevation) >= 0.01:
                return False
        return True

    def _is_builtin_example_longitudinal(self):
        """判断当前纵断面是否为内置示例资料。"""
        return self._is_example_longitudinal_data()

    def _clear_longitudinal_geometry_state(self, refresh=False):
        """安全清空纵断面几何，保留通用构件和平面资料。"""
        self.longitudinal_nodes = []
        self._longitudinal_is_example = False
        self.segments = [
            seg for seg in self.segments
            if seg.direction == SegmentDirection.COMMON or is_common_type(seg.segment_type)
        ]
        if not self.segments:
            self._common_defaults_initialized = False
            self._initialize_default_common_segments(refresh=False)
        if hasattr(self, 'long_table'):
            self.long_table.setRowCount(0)
        if refresh:
            self._refresh_seg_table()
            self._update_canvas()
            self._update_data_status()

    def _clear_builtin_example_longitudinal(self):
        """清理旧工况中误保存的内置示例纵断面。"""
        self._clear_longitudinal_geometry_state(refresh=False)

    def _add_example_longitudinal(self):
        """
        添加纵断面示例数据

        示例数据来源：倒虹吸水力计算系统/resources/导入纵断面dxf示例.dxf
        解析后归零处理（起点桩号从0开始）
        """
        if not SIPHON_AVAILABLE:
            return
        from siphon_models import LongitudinalNode, TurnType
        self._longitudinal_is_example = True

        # 从DXF示例文件解析的纵断面数据（已归零处理）
        self.longitudinal_nodes = [
            LongitudinalNode(chainage=0.000000, elevation=113.843926, slope_before=0.000000, slope_after=-0.356123),
            LongitudinalNode(chainage=45.712018, elevation=96.839824, turn_type=TurnType.ARC, vertical_curve_radius=5.000000, turn_angle=25.455508, slope_before=-0.356123, slope_after=-0.800406, arc_center_s=43.968801, arc_center_z=92.153546, arc_end_chainage=47.556994, arc_theta_rad=0.444282),
            LongitudinalNode(chainage=47.556994, elevation=95.635625, slope_before=-0.800406, slope_after=-0.800406),
            LongitudinalNode(chainage=79.544004, elevation=62.673827, turn_type=TurnType.FOLD, turn_angle=13.905975, slope_before=-0.800406, slope_after=-0.557701),
            LongitudinalNode(chainage=100.454474, elevation=49.630903, turn_type=TurnType.ARC, vertical_curve_radius=5.000000, turn_angle=31.953888, slope_before=-0.557701, slope_after=0.000000, arc_center_s=103.100657, arc_center_z=53.873275, arc_end_chainage=103.100657, arc_theta_rad=0.557701),
            LongitudinalNode(chainage=103.100657, elevation=48.873275, slope_before=-0.000000, slope_after=-0.000000),
            LongitudinalNode(chainage=145.103537, elevation=48.873275, turn_type=TurnType.ARC, vertical_curve_radius=5.000000, turn_angle=37.384346, slope_before=0.000000, slope_after=0.652480, arc_center_s=145.103537, arc_center_z=53.873275, arc_end_chainage=148.139331, arc_theta_rad=0.652480),
            LongitudinalNode(chainage=148.139331, elevation=49.900372, slope_before=0.652480, slope_after=0.652480),
            LongitudinalNode(chainage=180.860185, elevation=74.903192, turn_type=TurnType.ARC, vertical_curve_radius=5.000000, turn_angle=10.329722, slope_before=0.652480, slope_after=0.472192, arc_center_s=183.895979, arc_center_z=70.930289, arc_end_chainage=181.621780, arc_theta_rad=0.180288),
            LongitudinalNode(chainage=181.621780, elevation=75.383155, slope_before=0.472192, slope_after=0.472192),
            LongitudinalNode(chainage=211.582699, elevation=90.685004, turn_type=TurnType.ARC, vertical_curve_radius=5.000000, turn_angle=10.128511, slope_before=0.472192, slope_after=0.295416, arc_center_s=213.856898, arc_center_z=86.232137, arc_end_chainage=212.401207, arc_theta_rad=0.176776),
            LongitudinalNode(chainage=212.401207, elevation=91.015542, slope_before=0.295416, slope_after=0.295416),
            LongitudinalNode(chainage=249.872603, elevation=102.418880, slope_before=0.295416, slope_after=0.000000),
        ]

        if hasattr(self, 'long_table'):
            self._refresh_long_table()
        self._sync_nodes_to_segments()
        self._longitudinal_is_example = True
        self._refresh_seg_table()
        self._update_canvas()

    def _update_export_state(self, *_):
        if hasattr(self, "export_result_button"):
            current = self.get_result() is not None
            self.export_result_button.setEnabled(current)
            self.export_result_button.setToolTip("" if current else "按当前参数计算后可导出")

    def _mark_dirty(self):
        """标记数据已修改"""
        self._update_export_state()
        if self._show_case_management and self.case_manager:
            self._data_dirty = True
            if self._autosave_timer:
                self._autosave_timer.start(2000)

    def _do_autosave(self):
        """执行自动保存"""
        if not self._show_case_management or not self.case_manager:
            return
        current_case = self._get_current_case()
        if not current_case:
            return
        try:
            data = self.to_dict()
            self.case_manager.save_case_data(current_case, data)
            self._data_dirty = False
            self._last_autosave_error = ""
        except Exception as exc:
            # 自动保存失败保留未保存状态，相同错误只提示一次，避免定时器反复打扰。
            self._data_dirty = True
            message = f"工况自动保存失败，修改仍保留在当前窗口：{exc}"
            if message != getattr(self, "_last_autosave_error", ""):
                self._last_autosave_error = message
                InfoBar.warning("自动保存未完成", message, parent=self,
                                duration=6000, position=InfoBarPosition.TOP)

    def _get_current_case(self):
        """获取当前工况，兼容紧凑选择器和旧侧栏。"""
        if self.case_selector is not None:
            return self.case_selector.get_current_case()
        if self.case_sidebar is not None:
            return self.case_sidebar.current_case
        return None

    def closeEvent(self, event):
        """关闭时保存"""
        if self._data_dirty:
            self._do_autosave()
        if self.canvas_viewer is not None:
            self.canvas_viewer.close()
        super().closeEvent(event)
        auto_resize_table(self.long_table)
