# -*- coding: utf-8 -*-
"""泄水渠与陡坡正式前端面板，负责多工况输入、计算、展示和导出。"""

import html
import math
import os
import re
import sys
from inspect import Parameter, signature
from pathlib import Path
from typing import Any

from PySide6.QtCore import QSignalBlocker, Qt, Signal
from PySide6.QtWidgets import (
    QDialog,
    QButtonGroup,
    QFileDialog,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QRadioButton,
    QScrollArea,
    QSizePolicy,
    QSplitter,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

try:
    from qfluentwidgets import CheckBox, ComboBox, InfoBar, InfoBarPosition, LineEdit, PrimaryPushButton, PushButton
except Exception:  # pragma: no cover - 兼容轻量测试环境
    from PySide6.QtWidgets import QCheckBox as CheckBox
    from PySide6.QtWidgets import QComboBox as ComboBox
    from PySide6.QtWidgets import QLineEdit as LineEdit
    from PySide6.QtWidgets import QPushButton as PrimaryPushButton
    from PySide6.QtWidgets import QPushButton as PushButton

    InfoBar = None
    InfoBarPosition = None

import matplotlib

matplotlib.use("QtAgg")
try:
    from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg as FigureCanvas
    from matplotlib.backends.backend_qtagg import NavigationToolbar2QT as NavToolbar
except ImportError:  # pragma: no cover - 兼容较旧 matplotlib
    from matplotlib.backends.backend_qt5agg import FigureCanvasQTAgg as FigureCanvas
    from matplotlib.backends.backend_qt5agg import NavigationToolbar2QT as NavToolbar
from matplotlib.figure import Figure

from app_渠系计算前端.case_manager import CaseWorkbenchStrip, apply_design_input_sidebar_policy
from app_渠系计算前端.export_utils import ask_open_file, choose_export_path
from app_渠系计算前端.result_navigation import CaseResultNavigationBar, sync_case_result_nav_bar
from app_渠系计算前端.report_meta import ExportConfirmDialog, build_calc_purpose, load_meta
from app_渠系计算前端.section_comparison import ComparisonColumn, fill_comparison_table
from app_渠系计算前端.section_plot_layout import (
    configure_section_grid_canvas,
    connect_section_tab_refresh,
    create_section_plot_scroll_area,
)
from app_渠系计算前端.styles import INPUT_HINT_STYLE, INPUT_LABEL_STYLE, INPUT_SECTION_STYLE, CollapsibleGroupBox
from app_渠系计算前端.increase_input_helper import (
    INCREASE_MODE_PERCENT,
    INCREASE_MODE_Q_INCREASED,
    build_increase_hint_text,
    resolve_increase_input,
)

from .comparison import build_comparison_rows
from .examples import teaching_example
from .models import normalize_result
from .plotting import draw_longitudinal_profile
from .principles import (
    build_calculation_principles, core_metrics, enabled_extensions, flow_boundary_note,
    flow_case_status, optional_sections, result_alerts, slope_profile_label,
)
from .report_export import (
    export_spillway_steep_chute_excel,
    export_spillway_steep_chute_word,
)

_ROOT = Path(__file__).resolve().parents[2]
_CALC_DIR = _ROOT / "calc_渠系计算算法内核"
if str(_CALC_DIR) not in sys.path:
    sys.path.insert(0, str(_CALC_DIR))


_ENGINEERING_SYMBOL_RE = re.compile(
    r"(?<![A-Za-z0-9_Α-Ωα-ω])([A-Za-zΑ-Ωα-ω]+)_([A-Za-z0-9\u4e00-\u9fffΔ]+)"
)

INLET_CONNECTION_TYPES = ["扭曲面连接", "八字墙连接", "横隔墙连接", "手动输入流量系数"]
DEFAULT_INLET_CONNECTION_TYPE = "扭曲面连接"
MANUAL_INLET_COEFFICIENT_LABEL = "手动输入流量系数"


def render_principle_inline_html(text: Any) -> str:
    """渲染计算原理段落文字，把工程符号下标转为安全 HTML。"""
    escaped = html.escape(str(text or ""))

    def _replace(match: re.Match[str]) -> str:
        symbol = match.group(1)
        subscript = match.group(2)
        return f"{symbol}<sub>{subscript}</sub>"

    return _ENGINEERING_SYMBOL_RE.sub(_replace, escaped)


try:
    from 泄水渠与陡坡设计 import quick_calculate_spillway_steep_chute
except ImportError:  # pragma: no cover - 合并前给出明确错误

    def quick_calculate_spillway_steep_chute(**_params):
        """在算法内核尚未合并时给出明确错误。"""
        raise ImportError("未找到 calc_渠系计算算法内核/泄水渠与陡坡设计.py")


_HYDRAULIC_COLUMNS = (
    ComparisonColumn("case", "工况", "", None),
    ComparisonColumn("flow", "流量", "m³/s"),
    ComparisonColumn("profile_type", "水面线型", "", None),
    ComparisonColumn("end_depth", "末端水深", "m"),
    ComparisonColumn("max_velocity", "最大流速", "m/s"),
    ComparisonColumn("max_froude", "最大 Fr"),
    ComparisonColumn("sidewall_height", "侧墙高度", "m"),
    ComparisonColumn("jump_depth", "跃后水深", "m"),
)

_BASIN_COLUMNS = (
    ComparisonColumn("case", "工况", "", None),
    ComparisonColumn("pool_length", "消力池长度", "m"),
    ComparisonColumn("pool_depth", "消力池深度", "m"),
    ComparisonColumn("transition", "出口整流段", "m"),
    ComparisonColumn("tailwater", "尾水衔接", "", None),
)

_MULTI_FLOW_COLUMNS = (
    ComparisonColumn("Q", "流量", "m³/s"),
    ComparisonColumn("pre_jump_depth_m", "跃前水深", "m"),
    ComparisonColumn("conjugate_depth_m", "跃后水深", "m"),
    ComparisonColumn("tailwater_depth_m", "尾水深", "m"),
    ComparisonColumn("control_depth_difference_m", "跃后与尾水深差", "m"),
    ComparisonColumn("recommended_pool_depth_m", "池深", "m"),
    ComparisonColumn("recommended_pool_length_m", "池长", "m"),
)


class SpillwaySteepChutePanel(QWidget):
    """泄水渠与陡坡计算面板。"""

    data_changed = Signal()

    def __init__(self, parent=None):
        """初始化面板状态和界面。"""
        super().__init__(parent)
        self._panel_key = "spillway_steep_chute"
        self._cases: list[dict[str, Any]] = [self._default_case()]
        self._current_case_idx = 0
        self._all_results: list[tuple[int, dict[str, Any], dict[str, Any]]] = []
        self.input_params: dict[str, Any] = {}
        self.current_result: dict[str, Any] | None = None
        self._input_fields: dict[str, LineEdit] = {}
        self._combo_fields: dict[str, ComboBox] = {}
        self._check_fields: dict[str, CheckBox] = {}
        self._input_rows: dict[str, list[QWidget]] = {}
        self._suppress_case_save = False
        self._build_ui()
        self._load_case(0)
        self._refresh_case_strip()
        self._show_initial_help()

    @staticmethod
    def _default_case() -> dict[str, Any]:
        """返回默认计算工况。"""
        return {
            "custom_label": None,
            "project_name": "未命名工程",
            "section_type": "梯形",
            "design_flow": 20.0,
            "channel_width": 1.0,
            "side_slope": 1.5,
            "chute_length": 80.0,
            "slope_input_mode_label": "按底坡",
            "bed_drop": "",
            "bed_slope": 0.02,
            "roughness": 0.014,
            "start_bed_elevation": 100.0,
            "start_station": 0.0,
            "profile_mode_label": "已知长度求末端水深",
            "end_depth": "",
            "alpha_profile": 1.1,
            "control_depth_mode_label": "自动取临界水深",
            "manual_start_depth": "",
            "inlet_enabled": False,
            "inlet_weir_width": "",
            "inlet_head": "",
            "inlet_connection_type_label": DEFAULT_INLET_CONNECTION_TYPE,
            "weir_coefficient": "",
            "contraction_coefficient": 1.0,
            "basin_enabled": False,
            "downstream_tailwater_depth": "",
            "material_allow_velocity": "",
            "downstream_channel_width": "",
            "outlet_transition_angle_deg": 12.0,
            "outlet_rectification_factor": 10.0,
            "sidewall_freeboard_m": 0.4,
            "aeration_coefficient": 1.2,
            "pool_depth_factor": 1.10,
            "use_increase": True,
            "inc_mode": INCREASE_MODE_PERCENT,
            "inc_pct_text": "",
            "inc_q_text": "",
            "increase_percent": "",
            "increase_flow": "",
        }

    @staticmethod
    def _normalize_case_increase_fields(case: dict[str, Any]) -> dict[str, Any]:
        """兼容旧工程的加大流量字段，并补齐新输入模式字段。"""
        has_explicit_mode = case.get("inc_mode") not in (None, "")
        if not case.get("inc_pct_text") and case.get("increase_percent") not in (None, ""):
            case["inc_pct_text"] = str(case.get("increase_percent"))
        if not case.get("inc_q_text") and case.get("increase_flow") not in (None, ""):
            case["inc_q_text"] = str(case.get("increase_flow"))
        if not has_explicit_mode:
            case["inc_mode"] = INCREASE_MODE_Q_INCREASED if case.get("inc_q_text") not in (None, "") else INCREASE_MODE_PERCENT
        if "increase_percent" not in case:
            case["increase_percent"] = case.get("inc_pct_text", "")
        if "increase_flow" not in case:
            case["increase_flow"] = case.get("inc_q_text", "")
        return case

    @staticmethod
    def _normalize_inlet_connection_label(value: Any) -> str:
        """兼容旧工程的入口连接形式字段。"""
        text = str(value or "").strip()
        if not text:
            return DEFAULT_INLET_CONNECTION_TYPE
        mapping = {
            "warped_surface": "扭曲面连接",
            "warped": "扭曲面连接",
            "扭曲面": "扭曲面连接",
            "扭曲面连接": "扭曲面连接",
            "splay_wall": "八字墙连接",
            "splayed_wall": "八字墙连接",
            "wing_wall": "八字墙连接",
            "八字墙": "八字墙连接",
            "八字墙连接": "八字墙连接",
            "diaphragm_wall": "横隔墙连接",
            "cross_wall": "横隔墙连接",
            "横隔墙": "横隔墙连接",
            "横隔墙连接": "横隔墙连接",
            "manual": MANUAL_INLET_COEFFICIENT_LABEL,
            "manual_coefficient": MANUAL_INLET_COEFFICIENT_LABEL,
            "人工流量系数": MANUAL_INLET_COEFFICIENT_LABEL,
            "手动输入流量系数": MANUAL_INLET_COEFFICIENT_LABEL,
        }
        return mapping.get(text.lower(), mapping.get(text, DEFAULT_INLET_CONNECTION_TYPE))

    @classmethod
    def _normalize_case_fields(cls, case: dict[str, Any]) -> dict[str, Any]:
        """统一兼容旧工程字段，避免旧隐藏默认值继续影响计算。"""
        cls._normalize_case_increase_fields(case)
        for key, alias in (("design_flow", "Q"), ("channel_width", "b"), ("side_slope", "m"),
                           ("chute_length", "L"), ("bed_slope", "i"), ("roughness", "n")):
            if key not in case and alias in case:
                case[key] = case[alias]
        slope_mode = case.get("slope_input_mode_label")
        if slope_mode in ("按落差", "按落差和长度计算"):
            case["slope_input_mode_label"] = "按落差"
        elif not slope_mode and case.get("bed_drop") not in (None, "") and case.get("bed_slope") in (None, ""):
            case["slope_input_mode_label"] = "按落差"
        else:
            case["slope_input_mode_label"] = "按底坡"
        case["section_type"] = {"rectangular": "矩形", "trapezoidal": "梯形"}.get(case.get("section_type"), case.get("section_type", "梯形"))
        if "profile_mode_label" not in case and case.get("profile_mode"):
            case["profile_mode_label"] = {
                "END_DEPTH_BY_LENGTH": "已知长度求末端水深",
                "LENGTH_BY_TWO_DEPTHS": "已知两端水深求长度",
                "FULL_CURVE_TO_NORMAL": "推至正常水深附近",
            }.get(case["profile_mode"], "已知长度求末端水深")
        # 旧版把同一个指定水深按其来源拆成多个选项。
        control = case.get("control_depth_mode_label") or case.get("control_depth_mode")
        depth_keys = ["manual_start_depth", "start_depth"]
        if control in ("进口控制", "inlet_control"):
            depth_keys.insert(0, "inlet_control_depth")
        elif control in ("模型试验", "model_test"):
            depth_keys.insert(0, "model_test_start_depth")
        depth = next((case[key] for key in depth_keys if case.get(key) not in (None, "")), "")
        manual = control in ("人工指定", "手动指定", "manual", "进口控制", "inlet_control", "模型试验", "model_test")
        case["control_depth_mode_label"] = "手动指定" if manual or (not control and depth != "") else "自动取临界水深"
        case["manual_start_depth"] = depth
        if "inlet_enabled" not in case:
            case["inlet_enabled"] = any(case.get(key) not in (None, "") for key in ("inlet_weir_width", "inlet_head"))
        if case["section_type"] != "矩形":
            case["basin_enabled"] = False
        elif "basin_enabled" not in case:
            case["basin_enabled"] = case.get("downstream_tailwater_depth") not in (None, "")
        for unused in ("ui_mode_label", "detail_enabled", "flow_cases_text", "upstream_normal_depth",
                       "start_depth", "inlet_control_depth", "model_test_start_depth"):
            case.pop(unused, None)
        alpha_candidates = ("alpha_profile", "profile_energy_alpha", "alpha_e")
        alpha_value = next((case.get(key) for key in alpha_candidates if case.get(key) not in (None, "")), "")
        if alpha_value in (None, ""):
            case["alpha_profile"] = 1.1
            case["legacy_alpha_profile_migrated"] = True
        else:
            case["alpha_profile"] = alpha_value
            case["legacy_alpha_profile_migrated"] = False
        has_connection = case.get("inlet_connection_type_label") not in (None, "") or case.get("inlet_connection_type") not in (None, "")
        raw_connection = case.get("inlet_connection_type_label") or case.get("inlet_connection_type")
        manual_coefficient = case.get("weir_coefficient")
        legacy_manual_coefficient = case.get("inlet_discharge_coefficient") or case.get("mu")
        has_manual_coefficient = manual_coefficient not in (None, "") or legacy_manual_coefficient not in (None, "")
        if not has_connection and has_manual_coefficient:
            case["inlet_connection_type_label"] = MANUAL_INLET_COEFFICIENT_LABEL
            case["weir_coefficient"] = manual_coefficient if manual_coefficient not in (None, "") else legacy_manual_coefficient
            case["legacy_inlet_coefficient_migrated"] = False
        else:
            case["inlet_connection_type_label"] = cls._normalize_inlet_connection_label(raw_connection)
        if not has_connection and not has_manual_coefficient:
            case["legacy_inlet_coefficient_migrated"] = True
            case["weir_coefficient"] = ""
        if "contraction_coefficient" not in case:
            case["contraction_coefficient"] = case.get("inlet_contraction_coefficient", case.get("epsilon", 1.0))
        return case

    def _build_ui(self) -> None:
        """构建左右布局。"""
        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 8, 10, 8)
        splitter = QSplitter(Qt.Horizontal)
        splitter.setChildrenCollapsible(False)
        layout.addWidget(splitter)

        input_scroll = QScrollArea()
        input_scroll.setWidgetResizable(True)
        input_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        input_scroll.setStyleSheet("QScrollArea{border:none;background:transparent;}")
        input_container = QWidget()
        self._build_inputs(input_container)
        input_scroll.setWidget(input_container)
        input_sidebar = QWidget()
        sidebar_layout = QVBoxLayout(input_sidebar)
        sidebar_layout.setContentsMargins(0, 0, 0, 0)
        sidebar_layout.setSpacing(4)
        sidebar_layout.addWidget(input_scroll, 1)
        sidebar_layout.addWidget(self._action_bar)
        splitter.addWidget(input_sidebar)

        output_container = QWidget()
        self._build_outputs(output_container)
        splitter.addWidget(output_container)
        apply_design_input_sidebar_policy(input_sidebar, splitter)

    def _build_inputs(self, container: QWidget) -> None:
        """构建输入区。"""
        layout = QVBoxLayout(container)
        layout.setContentsMargins(5, 5, 5, 5)
        layout.setSpacing(4)

        self._case_strip = CaseWorkbenchStrip(container)
        self._case_strip.add_requested.connect(self._add_case)
        self._case_strip.case_switched.connect(self._switch_case)
        self._case_strip.case_renamed.connect(self._rename_case)
        self._case_strip.apply_to_all_requested.connect(self._apply_to_all_cases)
        self._case_strip.copy_from_prev_requested.connect(self._copy_from_prev_case)
        self._case_strip.remove_current_requested.connect(self._remove_current_case)
        layout.addWidget(self._case_strip)

        group = QGroupBox("输入参数")
        self._input_group = group
        group.setTitle("")
        form = QVBoxLayout(group)
        form.setSpacing(3)

        form.addWidget(self._slbl("基本参数"))
        self._combo(form, "section_type", "断面形式", ["梯形", "矩形"])
        self._field(form, "design_flow", "设计流量 Q (m³/s)", "20.0")
        self._input_fields["design_flow"].textChanged.connect(self._refresh_increase_hint)
        self._field(form, "channel_width", "渠底宽 b (m)", "1.0")
        self._field(form, "side_slope", "边坡系数 m", "1.5")
        slope_grid = QGridLayout()
        slope_grid.setColumnStretch(1, 1)
        slope_grid.setSpacing(form.spacing())
        for row, key, label, default in (
            (0, "chute_length", "陡槽长度 L (m)", "80.0"),
            (1, "bed_slope", "底坡 i", "0.02"),
            (1, "bed_drop", "落差 ΔZ (m)", ""),
            (2, "roughness", "糙率 n", "0.014"),
        ):
            text_label, edit = self._make_field(key, label, default)
            slope_grid.addWidget(text_label, row, 0)
            slope_grid.addWidget(edit, row, 1, 1, 1 if row == 1 else 2)
        self._input_fields["bed_slope"].setPlaceholderText("如 0.02、1:50、2%")
        slope_grid.addWidget(self._make_combo("slope_input_mode_label", "底坡输入方式", ["按底坡", "按落差"]), 1, 2)
        form.addLayout(slope_grid)

        self._check(form, "inlet_enabled", "校核入口过流能力")
        self.inlet_group = QWidget()
        inlet_form = QVBoxLayout(self.inlet_group)
        inlet_form.setContentsMargins(8, 0, 0, 3)
        self._field(inlet_form, "inlet_weir_width", "入口宽 bc (m)")
        self._field(inlet_form, "inlet_head", "堰上总水头 H₀ (m)")
        self._combo(inlet_form, "inlet_connection_type_label", "入口连接形式", INLET_CONNECTION_TYPES)
        self._field(inlet_form, "weir_coefficient", "流量系数 μ")
        self._field(inlet_form, "contraction_coefficient", "侧收缩系数 ε", "1.0")
        form.addWidget(self.inlet_group)

        basin_row = QHBoxLayout()
        self._check(basin_row, "basin_enabled", "初拟矩形消力池与出口整流")
        self.basin_hint = self._hint("仅适用等宽矩形断面")
        basin_row.addWidget(self.basin_hint)
        basin_row.addStretch()
        form.addLayout(basin_row)
        self.basin_group = QWidget()
        basin_form = QVBoxLayout(self.basin_group)
        basin_form.setContentsMargins(8, 0, 0, 3)
        self._field(basin_form, "downstream_tailwater_depth", "下游尾水深 hs (m)").setPlaceholderText("输入对应工况的下游水深")
        self._field(basin_form, "downstream_channel_width", "下游渠宽 (m)").setPlaceholderText("默认取渠底宽")
        self._field(basin_form, "pool_depth_factor", "池深系数 λ", "1.10").setPlaceholderText("1.10～1.15")
        self._field(basin_form, "outlet_transition_angle_deg", "出口渐变角 θ (°)", "12.0").setPlaceholderText("1～20")
        self._field(basin_form, "outlet_rectification_factor", "整流长度系数 η", "10.0").setPlaceholderText("8～15")
        form.addWidget(self.basin_group)

        self.advanced_group = CollapsibleGroupBox("高级参数", collapsed=True)
        advanced_form = QVBoxLayout(self.advanced_group.content_widget())
        advanced_form.setContentsMargins(5, 7, 5, 7)
        self._field(advanced_form, "project_name", "工程名称", "未命名工程")
        self.use_increase_cb = self._check(advanced_form, "use_increase", "考虑加大流量", checked=True)
        self.inc_cb = self.use_increase_cb
        self.use_increase_cb.stateChanged.connect(self._on_inc_toggle)
        self.inc_mode_row = QWidget()
        self.inc_mode_row_lay = QHBoxLayout(self.inc_mode_row)
        self.inc_mode_row_lay.setContentsMargins(0, 0, 0, 0)
        self.inc_mode_row_lay.setSpacing(10)
        self.inc_mode_row_lay.addWidget(self._hint("输入方式:"))
        self.inc_mode_group = QButtonGroup(self)
        self.inc_mode_percent_rb = QRadioButton("按比例")
        self.inc_mode_q_rb = QRadioButton("按Q加大")
        self.inc_mode_group.addButton(self.inc_mode_percent_rb)
        self.inc_mode_group.addButton(self.inc_mode_q_rb)
        self.inc_mode_percent_rb.setChecked(True)
        self.inc_mode_percent_rb.toggled.connect(self._on_inc_mode_changed)
        self.inc_mode_q_rb.toggled.connect(self._on_inc_mode_changed)
        self.inc_mode_row_lay.addWidget(self.inc_mode_percent_rb)
        self.inc_mode_row_lay.addWidget(self.inc_mode_q_rb)
        self.inc_mode_row_lay.addStretch()
        advanced_form.addWidget(self.inc_mode_row)
        self._field(advanced_form, "increase_percent", "流量加大比例 (%)")
        self._field(advanced_form, "increase_flow", "加大流量 Q加大 (m³/s)")
        self.inc_lbl, self.inc_edit = self._input_rows["increase_percent"]
        self.inc_q_lbl, self.inc_q_edit = self._input_rows["increase_flow"]
        self.inc_edit.textChanged.connect(self._refresh_increase_hint)
        self.inc_q_edit.textChanged.connect(self._refresh_increase_hint)
        self.inc_hint = self._hint("")
        self.inc_derived_hint = self.inc_hint
        advanced_form.addWidget(self.inc_hint)
        self._field(advanced_form, "start_bed_elevation", "起点渠底高程 (m)", "100.0")
        self._field(advanced_form, "start_station", "起点桩号 (m)", "0.0")
        self._combo(advanced_form, "control_depth_mode_label", "起点水深", ["自动取临界水深", "手动指定"])
        self._field(advanced_form, "manual_start_depth", "指定水深 (m)")
        self._combo(advanced_form, "profile_mode_label", "水面线求解方式", ["已知长度求末端水深", "已知两端水深求长度", "推至正常水深附近"])
        self._field(advanced_form, "end_depth", "目标末端水深 (m)")
        self._field(advanced_form, "material_allow_velocity", "材料允许流速 (m/s)")
        self._field(advanced_form, "alpha_profile", "动能修正系数 αₑ", "1.1")
        self._field(advanced_form, "aeration_coefficient", "掺气系数 ζ", "1.2")
        self._field(advanced_form, "sidewall_freeboard_m", "侧墙安全超高 Fb (m)", "0.4")
        form.addWidget(self.advanced_group)

        # 操作区固定在滚动区外，展开参数或高缩放时也能直接计算。
        self._results_dirty = False
        self._action_bar = QWidget()
        action_layout = QVBoxLayout(self._action_bar)
        action_layout.setContentsMargins(7, 5, 7, 5)
        action_layout.setSpacing(5)
        button_row = QHBoxLayout()
        self.load_example_btn = PushButton("载入教学算例")
        self.clear_btn = PushButton("清空结果")
        self.calculate_btn = PrimaryPushButton("计算")
        self.load_example_btn.clicked.connect(self.load_teaching_example)
        self.clear_btn.clicked.connect(self._clear)
        self.calculate_btn.clicked.connect(self.calculate)
        button_row.addWidget(self.load_example_btn)
        button_row.addWidget(self.clear_btn)
        button_row.addWidget(self.calculate_btn)
        action_layout.addLayout(button_row)

        export_row = QHBoxLayout()
        self.export_word_btn = PushButton("导出Word")
        self.export_excel_btn = PushButton("导出Excel")
        self.export_word_btn.clicked.connect(self.export_word)
        self.export_excel_btn.clicked.connect(self.export_excel)
        export_row.addWidget(self.export_word_btn)
        export_row.addWidget(self.export_excel_btn)
        action_layout.addLayout(export_row)
        self.stale_label = QLabel("参数已变，请重新计算。")
        action_layout.addWidget(self.stale_label)
        self._refresh_result_actions()

        layout.addWidget(group)
        layout.addStretch(1)

    def _build_outputs(self, container: QWidget) -> None:
        """构建输出页签。"""
        layout = QVBoxLayout(container)
        layout.setContentsMargins(0, 0, 0, 0)
        self.notebook = QTabWidget()
        layout.addWidget(self.notebook)

        result_page = QWidget()
        result_layout = QVBoxLayout(result_page)
        result_layout.setContentsMargins(8, 8, 8, 8)
        self._result_case_nav = CaseResultNavigationBar(result_page)
        self._result_case_nav.case_requested.connect(self._switch_case)
        result_layout.addWidget(self._result_case_nav)
        actions = QHBoxLayout()
        actions.addStretch()
        self.multi_flow_btn = PushButton("多流量消能比选")
        self.multi_flow_btn.clicked.connect(self._show_multi_flow)
        actions.addWidget(self.multi_flow_btn)
        self.formula_btn = PushButton("查看计算公式与依据")
        self.formula_btn.clicked.connect(self._show_formulas)
        actions.addWidget(self.formula_btn)
        result_layout.addLayout(actions)
        self.result_text = QTextBrowser()
        self.result_text.setStyleSheet("QTextBrowser{background:white;border:1px solid #DCE5EE;border-radius:8px;}")
        self.result_text.document().setDocumentMargin(18)
        result_layout.addWidget(self.result_text)
        self.notebook.addTab(result_page, "计算结果")

        figure_page = QWidget()
        figure_layout = QVBoxLayout(figure_page)
        self.profile_fig = Figure(figsize=(8, 5.4), dpi=100)
        self.section_fig = self.profile_fig
        self.profile_canvas = FigureCanvas(self.profile_fig)
        self.section_canvas = self.profile_canvas
        self.section_toolbar = NavToolbar(self.profile_canvas, figure_page)
        figure_layout.addWidget(self.section_toolbar)
        self._section_plot_scroll = create_section_plot_scroll_area(self.profile_canvas)
        figure_layout.addWidget(self._section_plot_scroll)
        figure_tab_index = self.notebook.addTab(figure_page, "纵断面图")
        connect_section_tab_refresh(self, figure_tab_index)

        self.profile_table = QTableWidget(0, 8)
        self.profile_table.setHorizontalHeaderLabels([
            "桩号 (m)", "渠底高程 (m)", "水深 (m)", "水位 (m)", "流速 (m/s)", "Fr", "掺气水深 (m)", "侧墙顶高程 (m)",
        ])
        self._configure_table(self.profile_table)
        self.notebook.addTab(self.profile_table, "沿程水面线")

        comparison_page = QWidget()
        comparison_layout = QVBoxLayout(comparison_page)
        self.comparison_hint = QLabel("计算后可比较各工况的水力指标。")
        comparison_layout.addWidget(self.comparison_hint)
        self.comparison_hydraulic_table = QTableWidget(0, len(_HYDRAULIC_COLUMNS))
        self._configure_table(self.comparison_hydraulic_table)
        # 水面线型按完整名称定宽，其余列分配剩余空间。
        self.comparison_hydraulic_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeToContents)
        comparison_layout.addWidget(self.comparison_hydraulic_table)
        self.basin_comparison_title = QLabel("消力池与出口整流")
        comparison_layout.addWidget(self.basin_comparison_title)
        self.comparison_layout_table = QTableWidget()
        self._configure_table(self.comparison_layout_table)
        comparison_layout.addWidget(self.comparison_layout_table)
        self.notebook.addTab(comparison_page, "工况对比")
        self._refresh_comparison_tables()

    def _make_field(self, key: str, label: str, default: str) -> tuple[QLabel, LineEdit]:
        text_label = QLabel(label)
        text_label.setMinimumWidth(128)
        text_label.setStyleSheet(INPUT_LABEL_STYLE)
        edit = LineEdit()
        edit.setAccessibleName(label)
        edit.setText(default)
        edit.textChanged.connect(self._on_input_changed)
        self._input_fields[key] = edit
        self._input_rows[key] = [text_label, edit]
        return text_label, edit

    def _field(self, layout: QVBoxLayout, key: str, label: str, default: str = "") -> LineEdit:
        """添加一行输入框。"""
        text_label, edit = self._make_field(key, label, default)
        row = QHBoxLayout()
        row.addWidget(text_label)
        row.addWidget(edit, 1)
        layout.addLayout(row)
        return edit

    def _combo(self, layout: QVBoxLayout, key: str, label: str, items: list[str]) -> ComboBox:
        """添加一行下拉框。"""
        row = QHBoxLayout()
        text_label = QLabel(label)
        text_label.setMinimumWidth(128)
        text_label.setStyleSheet(INPUT_LABEL_STYLE)
        row.addWidget(text_label)
        combo = self._make_combo(key, label, items)
        row.addWidget(combo, 1)
        layout.addLayout(row)
        return combo

    def _make_combo(self, key: str, label: str, items: list[str]) -> ComboBox:
        combo = ComboBox()
        combo.setAccessibleName(label)
        combo.addItems(items)
        combo.currentTextChanged.connect(self._on_input_changed)
        self._combo_fields[key] = combo
        return combo

    def _check(self, layout: QVBoxLayout | QHBoxLayout, key: str, text: str, *, checked: bool = False) -> CheckBox:
        """添加复选框。"""
        check = CheckBox(text)
        check.setChecked(checked)
        check.stateChanged.connect(self._on_input_changed)
        layout.addWidget(check)
        self._check_fields[key] = check
        return check

    def _slbl(self, text: str) -> QLabel:
        """生成输入分组标题。"""
        label = QLabel(text)
        label.setStyleSheet(INPUT_SECTION_STYLE)
        return label

    def _hint(self, text: str) -> QLabel:
        """生成输入说明。"""
        label = QLabel(text)
        label.setStyleSheet(INPUT_HINT_STYLE)
        label.setWordWrap(True)
        label.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Minimum)
        return label

    def _current_increase_mode(self) -> str:
        """读取当前加大流量输入方式。"""
        return INCREASE_MODE_Q_INCREASED if self.inc_mode_q_rb.isChecked() else INCREASE_MODE_PERCENT

    def _set_increase_mode(self, mode: Any) -> None:
        """设置加大流量输入方式，旧数据默认按比例。"""
        if mode == INCREASE_MODE_Q_INCREASED:
            self.inc_mode_q_rb.setChecked(True)
        else:
            self.inc_mode_percent_rb.setChecked(True)
        self._on_inc_toggle(None)

    def _on_inc_mode_changed(self, checked: bool) -> None:
        """切换加大流量输入方式后刷新显隐与缓存。"""
        self._on_inc_toggle(None)
        if checked and not self._suppress_case_save:
            self._on_input_changed()

    def _on_inc_toggle(self, _state: Any) -> None:
        """根据加大流量开关和输入方式显示对应控件。"""
        enabled = self.use_increase_cb.isChecked()
        is_percent_mode = self._current_increase_mode() == INCREASE_MODE_PERCENT
        self.inc_mode_row.setVisible(enabled)
        self.inc_lbl.setVisible(enabled and is_percent_mode)
        self.inc_edit.setVisible(enabled and is_percent_mode)
        self.inc_q_lbl.setVisible(enabled and not is_percent_mode)
        self.inc_q_edit.setVisible(enabled and not is_percent_mode)
        self.inc_hint.setVisible(enabled)
        self._refresh_increase_hint()

    def _refresh_increase_hint(self) -> None:
        """刷新加大流量输入提示。"""
        if not hasattr(self, "inc_hint"):
            return
        self.inc_hint.setText(
            build_increase_hint_text(
                use_increase=self.use_increase_cb.isChecked(),
                mode=self._current_increase_mode(),
                design_q_text=self._input_fields["design_flow"].text(),
                percent_text=self.inc_edit.text(),
                q_increased_text=self.inc_q_edit.text(),
            )
        )

    def _configure_table(self, table: QTableWidget) -> None:
        """设置表格通用交互样式。"""
        table.verticalHeader().setVisible(False)
        table.setAlternatingRowColors(True)
        table.setEditTriggers(QTableWidget.NoEditTriggers)
        table.setSelectionBehavior(QTableWidget.SelectRows)
        table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)

    def _set_row_visible(self, key: str, visible: bool) -> None:
        """按输入键隐藏或显示一行控件。"""
        for widget in self._input_rows[key]:
            widget.setVisible(visible)

    def _apply_mode_visibility(self) -> None:
        """按所选断面、任务和边界条件更新输入区。"""
        rectangular = self._combo_fields["section_type"].currentText() == "矩形"
        self._set_row_visible("side_slope", not rectangular)
        by_drop = self._combo_fields["slope_input_mode_label"].currentText() == "按落差"
        self._set_row_visible("bed_slope", not by_drop)
        self._set_row_visible("bed_drop", by_drop)

        self.inlet_group.setVisible(self._check_fields["inlet_enabled"].isChecked())
        manual_coefficient = self._combo_fields["inlet_connection_type_label"].currentText() == MANUAL_INLET_COEFFICIENT_LABEL
        self._set_row_visible("weir_coefficient", manual_coefficient)

        basin = self._check_fields["basin_enabled"]
        if not rectangular and basin.isChecked():
            with QSignalBlocker(basin):
                basin.setChecked(False)
        basin.setEnabled(rectangular)
        self.basin_hint.setVisible(not rectangular)
        self.basin_group.setVisible(rectangular and basin.isChecked())

        self._set_row_visible("manual_start_depth", self._combo_fields["control_depth_mode_label"].currentText() == "手动指定")
        self._set_row_visible("end_depth", self._combo_fields["profile_mode_label"].currentText() == "已知两端水深求长度")

    def _on_input_changed(self, *_args) -> None:
        """输入变化后更新工况缓存。"""
        if self._suppress_case_save:
            return
        self._apply_mode_visibility()
        self._save_current_case()
        self._clear_results_after_input_change()
        self.data_changed.emit()

    def _clear_results_after_input_change(self) -> None:
        if self._all_results:
            self._results_dirty = True
            self._refresh_result_actions()

    def _refresh_result_actions(self):
        available = any(result.get("success") for _, _, result in self._all_results)
        self.clear_btn.setEnabled(bool(self._all_results))
        self.stale_label.setVisible(self._results_dirty)
        self.export_word_btn.setEnabled(available and not self._results_dirty)
        self.export_excel_btn.setEnabled(available and not self._results_dirty)

    @staticmethod
    def _parse_bed_slope(text: str) -> float:
        """兼容小数、百分数及一比若干的常见底坡写法。"""
        normalized = text.strip().replace("：", ":").replace("％", "%")
        if normalized.endswith("%"):
            value = float(normalized[:-1]) / 100.0
        elif ":" in normalized:
            numerator, denominator = normalized.split(":", 1)
            denominator_value = float(denominator)
            if denominator_value <= 0:
                raise ValueError("坡比的分母必须大于 0")
            value = float(numerator) / denominator_value
        else:
            value = float(normalized)
        if not math.isfinite(value) or value <= 0:
            raise ValueError("底坡必须为正数")
        return value

    def _collect_inputs(self) -> dict[str, Any]:
        """读取并校验当前输入。"""
        params = {key: combo.currentText() for key, combo in self._combo_fields.items()}
        params.update({key: check.isChecked() for key, check in self._check_fields.items()})
        use_increase = params["use_increase"]
        inc_mode = self._current_increase_mode()
        manual_depth = params["control_depth_mode_label"] == "手动指定"
        rectangular = params["section_type"] == "矩形"
        by_drop = params["slope_input_mode_label"] == "按落差"
        active = {
            "side_slope": not rectangular,
            "bed_slope": not by_drop,
            "bed_drop": by_drop,
            "manual_start_depth": manual_depth,
            "end_depth": params["profile_mode_label"] == "已知两端水深求长度",
            "increase_percent": use_increase and inc_mode == INCREASE_MODE_PERCENT,
            "increase_flow": use_increase and inc_mode == INCREASE_MODE_Q_INCREASED,
            "inlet_weir_width": params["inlet_enabled"],
            "inlet_head": params["inlet_enabled"],
            "contraction_coefficient": params["inlet_enabled"],
            "weir_coefficient": params["inlet_enabled"] and params["inlet_connection_type_label"] == MANUAL_INLET_COEFFICIENT_LABEL,
            "downstream_tailwater_depth": params["basin_enabled"],
            "downstream_channel_width": params["basin_enabled"],
            "pool_depth_factor": params["basin_enabled"],
            "outlet_transition_angle_deg": params["basin_enabled"],
            "outlet_rectification_factor": params["basin_enabled"],
        }
        for key, field in self._input_fields.items():
            text = field.text().strip() if active.get(key, True) else ""
            if key == "project_name":
                params[key] = text
            elif text == "":
                params[key] = ""
            else:
                try:
                    params[key] = self._parse_bed_slope(text) if key == "bed_slope" else float(text)
                    if not math.isfinite(params[key]):
                        raise ValueError("请输入有限数值")
                except ValueError as exc:
                    label = field.accessibleName() or key
                    raise ValueError(f"{label}输入无效，请填写有效数字") from exc
        params["inc_mode"] = inc_mode
        params["inc_pct_text"] = self.inc_edit.text().strip()
        params["inc_q_text"] = self.inc_q_edit.text().strip()

        section_type = "rectangular" if rectangular else "trapezoidal"
        profile_mode_map = {
            "已知长度求末端水深": "END_DEPTH_BY_LENGTH",
            "已知两端水深求长度": "LENGTH_BY_TWO_DEPTHS",
            "推至正常水深附近": "FULL_CURVE_TO_NORMAL",
        }
        design_flow = float(params.get("design_flow") or 0.0)
        chute_length = float(params.get("chute_length") or 0.0)
        bed_slope = float(params.get("bed_slope") or 0.0)
        for key in ("design_flow", "channel_width", "roughness"):
            if params[key] == "" or float(params[key]) <= 0:
                raise ValueError(f"请填写大于 0 的{self._input_fields[key].accessibleName()}")
        if params.get("profile_mode_label") == "已知长度求末端水深" and chute_length <= 0:
            raise ValueError("请填写大于 0 的陡槽长度")
        if section_type == "trapezoidal" and (params["side_slope"] == "" or float(params["side_slope"]) < 0):
            raise ValueError("请填写不小于 0 的边坡系数")
        if by_drop:
            bed_drop = float(params.get("bed_drop") or 0.0)
            if chute_length <= 0 or bed_drop <= 0:
                raise ValueError("按落差和长度计算底坡时，陡槽长度和渠底落差必须大于 0")
            bed_slope = bed_drop / chute_length
        elif bed_slope <= 0:
            raise ValueError("请填写底坡，例如 0.02、1:50 或 2%")
        increase_resolution = resolve_increase_input(
            use_increase=use_increase,
            mode=params.get("inc_mode", INCREASE_MODE_PERCENT),
            design_q=design_flow,
            percent_text=params.get("inc_pct_text", ""),
            q_increased_text=params.get("inc_q_text", ""),
            disabled_percent=0.0,
        )
        q_increased = increase_resolution.q_increased_value
        if manual_depth and (params["manual_start_depth"] == "" or params["manual_start_depth"] <= 0):
            raise ValueError("请填写大于 0 的起点控制水深")
        if params["inlet_enabled"]:
            if not params["inlet_weir_width"] or not params["inlet_head"]:
                raise ValueError("入口校核需要同时填写大于 0 的入口宽度和堰上总水头")
            if params["inlet_weir_width"] < 0 or params["inlet_head"] < 0:
                raise ValueError("入口宽度和堰上总水头必须大于 0")
            if params["contraction_coefficient"] != "" and params["contraction_coefficient"] <= 0:
                raise ValueError("侧收缩系数必须大于 0")
            if active["weir_coefficient"] and (params["weir_coefficient"] == "" or params["weir_coefficient"] <= 0):
                raise ValueError("请填写大于 0 的流量系数")
        if params["basin_enabled"]:
            if params["downstream_tailwater_depth"] == "" or params["downstream_tailwater_depth"] < 0:
                raise ValueError("请填写大于或等于 0 的下游尾水深")
            if params["downstream_channel_width"] != "" and params["downstream_channel_width"] <= 0:
                raise ValueError("下游渠宽必须大于 0")
            for key, minimum, maximum in (
                ("pool_depth_factor", 1.10, 1.15),
                ("outlet_transition_angle_deg", 1, 20),
                ("outlet_rectification_factor", 8, 15),
            ):
                if params[key] != "" and not minimum <= params[key] <= maximum:
                    field = self._input_fields[key]
                    raise ValueError(f"{field.accessibleName()}取值范围为 {field.placeholderText()}")

        params.update(
            {
                "custom_label": self._case_label(self._cases[self._current_case_idx], self._current_case_idx),
                "structure_name": params.get("project_name") or "泄水渠与陡坡",
                "section_type": section_type,
                "Q": design_flow,
                "b": float(params.get("channel_width") or 0.0),
                "m": 0.0 if section_type == "rectangular" else float(params.get("side_slope") or 0.0),
                "L": chute_length,
                "i": bed_slope,
                "n": float(params.get("roughness") or 0.0),
                "profile_mode": profile_mode_map.get(params.get("profile_mode_label"), "END_DEPTH_BY_LENGTH"),
                "control_depth_mode": "manual" if manual_depth else "critical_depth",
                "inlet_connection_type": params["inlet_connection_type_label"],
                "contraction_coefficient": float(params["contraction_coefficient"]) if params.get("contraction_coefficient") not in (None, "") else 1.0,
                "alpha_profile": float(params["alpha_profile"]) if params.get("alpha_profile") not in (None, "") else 1.1,
                "legacy_inlet_coefficient_migrated": bool(
                    self._cases[self._current_case_idx].get("legacy_inlet_coefficient_migrated")
                ),
                "legacy_alpha_profile_migrated": bool(
                    self._cases[self._current_case_idx].get("legacy_alpha_profile_migrated")
                ),
                "start_depth": params["manual_start_depth"],
                "flow_cases": self._build_auto_flow_cases(design_flow, q_increased) if params["basin_enabled"] else [],
                "flow_case_refinement": {
                    "enabled": params["basin_enabled"],
                    "coarse_step_ratio": 0.10,
                    "refine_step_ratio": 0.01,
                },
                "use_increase": use_increase,
                "inc_mode": increase_resolution.mode,
                "increase_percent": increase_resolution.engine_increase_percent if use_increase else "",
                "manual_increase": increase_resolution.manual_increase_percent,
                "Q_increased": q_increased if use_increase else "",
                "increase_flow": q_increased if use_increase else "",
                "upstream_connection_mode": "free_to_steep",
                "upstream_channel_slope_type": "mild",
            }
        )
        return params

    @staticmethod
    def _build_auto_flow_cases(design_flow: float, q_increased: float | None = None) -> list[dict[str, float]]:
        """按10%递增自动生成消力池控制工况流量。"""
        cases: list[dict[str, float]] = []
        seen: list[float] = []

        def add_case(name: str, q_value: float) -> None:
            """加入一个不重复的流量工况。"""
            if q_value <= 0:
                return
            rounded_q = round(q_value, 6)
            if any(abs(rounded_q - existed) <= 1.0e-6 for existed in seen):
                return
            seen.append(rounded_q)
            cases.append({"name": name, "Q": rounded_q})

        for step in range(1, 11):
            add_case(f"{step * 10}%设计流量", design_flow * step / 10.0)
        if q_increased is not None:
            add_case("加大流量", q_increased)
        return cases

    def _apply_inputs(self, params: dict[str, Any]) -> None:
        """把项目、算例或工况输入写回界面。"""
        params = {**self._default_case(), **self._normalize_case_fields(dict(params))}
        previous_suppression = self._suppress_case_save
        self._suppress_case_save = True
        try:
            for key, field in self._input_fields.items():
                if key in params:
                    field.setText("" if params.get(key) is None else str(params.get(key)))
            for key, combo in self._combo_fields.items():
                value = params.get(key)
                if value is not None:
                    idx = combo.findText(str(value))
                    if idx >= 0:
                        combo.setCurrentIndex(idx)
            for key, check in self._check_fields.items():
                if key in params:
                    check.setChecked(bool(params.get(key)))
            self.inc_edit.setText(str(params.get("inc_pct_text") or ""))
            self.inc_q_edit.setText(str(params.get("inc_q_text") or ""))
            self._set_increase_mode(params.get("inc_mode", INCREASE_MODE_PERCENT))
        finally:
            self._suppress_case_save = previous_suppression
        self._apply_mode_visibility()

    def _save_current_case(self) -> None:
        """保存当前工况输入。"""
        if not (0 <= self._current_case_idx < len(self._cases)):
            return
        case = dict(self._cases[self._current_case_idx])
        for key, field in self._input_fields.items():
            case[key] = field.text().strip()
        for key, combo in self._combo_fields.items():
            case[key] = combo.currentText()
        for key, check in self._check_fields.items():
            case[key] = check.isChecked()
        case["inc_mode"] = self._current_increase_mode()
        case["inc_pct_text"] = self.inc_edit.text().strip()
        case["inc_q_text"] = self.inc_q_edit.text().strip()
        self._cases[self._current_case_idx] = case
        self._refresh_case_strip()

    def _load_case(self, index: int) -> None:
        """加载指定工况。"""
        if not (0 <= index < len(self._cases)):
            return
        self._current_case_idx = index
        self._apply_inputs(self._cases[index])
        self._refresh_case_strip()

    @staticmethod
    def _auto_case_label(idx: int) -> str:
        """生成未重命名工况的默认显示名。"""
        return f"工况{idx + 1}"

    def _case_label(self, case: dict[str, Any], idx: int) -> str:
        """读取工况显示名，未重命名时使用自动序号名。"""
        custom = str(case.get("custom_label") or "").strip()
        return custom or self._auto_case_label(idx)

    def _case_view(self, case: dict[str, Any], idx: int) -> dict[str, str]:
        """生成工况标签显示信息。"""
        label = self._case_label(case, idx)
        flow = case.get("design_flow", "")
        return {"label": str(label), "compact_label": f"{idx + 1}. {label}", "tooltip": f"{label}｜设计流量 {flow}"}

    def _refresh_case_strip(self) -> None:
        """刷新工况条。"""
        if hasattr(self, "_case_strip"):
            self._case_strip.sync_cases(self._cases, self._current_case_idx, self._case_view)
            self._case_strip.set_remove_enabled(len(self._cases) > 1)

    def _add_case(self) -> None:
        """新增工况。"""
        self._save_current_case()
        new_case = dict(self._cases[self._current_case_idx] if self._cases else self._default_case())
        new_case["custom_label"] = None
        self._cases.append(new_case)
        self._load_case(len(self._cases) - 1)
        self._clear_results_after_input_change()
        self.data_changed.emit()

    def _switch_case(self, index: int) -> None:
        """切换工况。"""
        self._save_current_case()
        self._load_case(index)
        self._set_current_result_for_case(index)
        self._display_current_result()

    def _rename_case(self, index: int, new_name: str) -> None:
        """重命名工况。"""
        if 0 <= index < len(self._cases):
            self._cases[index]["custom_label"] = new_name
            if index == self._current_case_idx:
                self._input_fields["project_name"].setText(new_name)
            self._refresh_case_strip()
            self.data_changed.emit()

    def _remove_current_case(self) -> None:
        """删除当前工况。"""
        if len(self._cases) <= 1:
            self._show_tip("提示", "至少保留一个工况。", "warning")
            return
        del self._cases[self._current_case_idx]
        self._load_case(min(self._current_case_idx, len(self._cases) - 1))
        self._clear_results_after_input_change()
        self.data_changed.emit()

    def _apply_to_all_cases(self) -> None:
        """把当前工况参数复制到其他工况，保留各自名称和流量。"""
        self._save_current_case()
        source = dict(self._cases[self._current_case_idx])
        for idx, case in enumerate(self._cases):
            if idx == self._current_case_idx:
                continue
            keep = {"custom_label": case.get("custom_label"), "project_name": case.get("project_name"), "design_flow": case.get("design_flow")}
            merged = dict(source)
            merged.update({k: v for k, v in keep.items() if k != "custom_label" and v not in (None, "")})
            merged["custom_label"] = keep["custom_label"]
            self._cases[idx] = merged
        self._refresh_case_strip()
        self._clear_results_after_input_change()
        self._show_tip("已复制", "当前参数已复制到其他工况。", "success")

    def _copy_from_prev_case(self) -> None:
        """从上一个工况复制参数。"""
        if self._current_case_idx <= 0:
            self._show_tip("提示", "当前已是第一个工况。", "warning")
            return
        current_name = self._cases[self._current_case_idx].get("custom_label")
        self._cases[self._current_case_idx] = dict(self._cases[self._current_case_idx - 1])
        self._cases[self._current_case_idx]["custom_label"] = current_name or None
        self._load_case(self._current_case_idx)
        self._clear_results_after_input_change()
        self._show_tip("已复制", "已从上一个工况复制参数。", "success")

    def load_teaching_example(self) -> None:
        """载入内置教学算例。"""
        params = {
            **self._default_case(), **teaching_example(),
            "custom_label": self._cases[self._current_case_idx].get("custom_label"),
        }
        self._cases[self._current_case_idx] = self._normalize_case_fields(params)
        self._load_case(self._current_case_idx)
        self._save_current_case()
        self._clear_results_after_input_change()
        self.data_changed.emit()

    def calculate(self) -> None:
        """逐工况调用算法内核并刷新结果。"""
        self._save_current_case()
        active_idx = self._current_case_idx
        results: list[tuple[int, dict[str, Any], dict[str, Any]]] = []
        for idx, _case in enumerate(self._cases):
            self._load_case(idx)
            try:
                params = self._collect_inputs()
                result = self._call_kernel(params)
            except Exception as exc:  # noqa: BLE001 - 前端需要把错误清楚显示给用户
                params = self._safe_current_case_params()
                result = {"success": False, "summary": {"计算状态": "失败", "错误": str(exc)}, "risks": [str(exc)], "profile_points": []}
            result.setdefault("case_label", params.get("custom_label") or params.get("project_name") or f"工况{idx + 1}")
            results.append((idx, params, result))

        self._results_dirty = False
        self._all_results = results
        self._load_case(active_idx)
        self._set_current_result_for_case(active_idx)
        self._display_all_results()
        self.notebook.setCurrentIndex(0)
        self.data_changed.emit()

    def _result_for_case(self, index: int) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
        """按工况序号读取对应参数和结果。"""
        for case_idx, params, result in self._all_results:
            if case_idx == index:
                return params, result
        return None, None

    def _set_current_result_for_case(self, index: int) -> None:
        """把当前结果同步到当前工况。"""
        params, result = self._result_for_case(index)
        self.input_params = params or {}
        self.current_result = result

    def _safe_current_case_params(self) -> dict[str, Any]:
        """在计算异常时尽量保存当前表单值。"""
        try:
            return self._collect_inputs()
        except Exception:
            return dict(self._cases[self._current_case_idx])

    def _call_kernel(self, params: dict[str, Any]) -> Any:
        """兼容单字典签名和关键字签名。"""
        try:
            calc_signature = signature(quick_calculate_spillway_steep_chute)
            parameters = list(calc_signature.parameters.values())
        except (TypeError, ValueError):
            parameters = []

        if (
            len(parameters) == 1
            and parameters[0].kind in {Parameter.POSITIONAL_OR_KEYWORD, Parameter.KEYWORD_ONLY}
            and parameters[0].name in {"input_data", "data", "params"}
        ):
            return quick_calculate_spillway_steep_chute(params)
        return quick_calculate_spillway_steep_chute(**params)

    def _display_all_results(self) -> None:
        """刷新所有结果页。"""
        self._refresh_result_actions()
        nav_items = [
            {
                "case_idx": idx,
                "label": self._case_label(params, idx),
                "summary": f"Q={params['Q']}" if "Q" in params else "",
                "is_error": not result.get("success", True),
            }
            for idx, params, result in self._all_results
        ]
        sync_case_result_nav_bar(self._result_case_nav, nav_items)
        self._display_current_result()
        self._refresh_comparison_tables()

    def _display_current_result(self) -> None:
        """结果、图表和公式均跟随当前工况。"""
        result = self.current_result
        if result:
            body = self._case_result_html(self._current_case_idx, self.input_params, result)
            self.result_text.setHtml(body)
            self.formula_btn.setVisible(result.get("success", True))
            _, basin_enabled = enabled_extensions(result)
            flows = (result.get("multi_flow_control") or {}).get("cases") or []
            self.multi_flow_btn.setVisible(basin_enabled and any(row.get("recommended_pool_depth_m") is not None for row in flows))
        else:
            self._show_initial_help()
        self._refresh_tables()
        self._refresh_plot()

    def _case_result_html(self, idx: int, params: dict[str, Any], result: dict[str, Any]) -> str:
        label = self._case_label(params, idx)
        project = params.get("project_name")
        if project and project not in (label, "未命名工程"):
            label = f"{label} · {project}"
        parts = [f"<h2>{html.escape(label)}</h2>"]
        if not result.get("success", True):
            messages = result.get("errors") or result.get("risks") or [(result.get("summary") or {}).get("错误", "")]
            parts.append("<h3>计算失败</h3><ul>" + "".join(f"<li>{html.escape(str(msg))}</li>" for msg in messages) + "</ul>")
        else:
            status = "水面线未形成" if (result.get("profile") or {}).get("available") is False else "计算完成"
            parts.append(f"<p class='status'>{status}</p>")
            parts.append(self._metric_table(core_metrics(result)))
            for title, values in optional_sections(result).items():
                parts.extend([f"<h3>{html.escape(title)}</h3>", self._metric_table(values)])
            alerts = result_alerts(result)
            if alerts:
                parts.append("<h3>校核提示</h3><ul>")
                for name, message in alerts:
                    parts.append(f"<li><b>{html.escape(name)}</b>　{html.escape(message)}</li>")
                parts.append("</ul>")
        return self._result_css() + "".join(parts)

    @staticmethod
    def _metric_table(values: dict[str, str]) -> str:
        if not values:
            return ""
        cells = [
            f'<td width="33%" bgcolor="#F3F7FB"><span class="label">{html.escape(str(name))}</span>'
            f'<br><strong class="value">{html.escape(str(value))}</strong></td>'
            for name, value in values.items()
        ]
        rows = ["<tr>" + "".join(cells[start:start + 3]) + "</tr>" for start in range(0, len(cells), 3)]
        return '<table width="100%" cellspacing="5" cellpadding="9">' + "".join(rows) + "</table>"

    def _show_formulas(self) -> None:
        if not self.current_result:
            return
        items = build_calculation_principles(self.current_result)
        parts = []
        for item in items:
            parts.append(f"<h3>{html.escape(item['step'])}</h3>")
            for key in ("formula_text", "substitution", "result", "source"):
                if item.get(key):
                    lines = render_principle_inline_html(item[key]).replace("\n", "<br>")
                    parts.append(f"<p class='{key}'>{lines}</p>")
        view = QTextBrowser()
        view.document().setDocumentMargin(18)
        view.setHtml(self._result_css() + "".join(parts))
        self._show_result_dialog("计算公式与依据", view)

    def _show_multi_flow(self) -> None:
        multi = (self.current_result or {}).get("multi_flow_control") or {}
        cases = multi.get("cases") or []
        if not cases:
            return
        table = QTableWidget()
        self._configure_table(table)
        columns = _MULTI_FLOW_COLUMNS
        if any(case.get("recommended_pool_depth_m") is None for case in cases):
            columns += (ComparisonColumn("outcome", "状态", "", None),)
            cases = [dict(case, outcome=flow_case_status(case)) for case in cases]
        fill_comparison_table(table, columns, cases)
        self._show_result_dialog("多流量消能比选", table, flow_boundary_note(self.current_result))

    def _show_result_dialog(self, title: str, content: QWidget, note: str = "") -> None:
        dialog = QDialog(self)
        dialog.setWindowTitle(f"{self._case_label(self.input_params, self._current_case_idx)} · {title}")
        dialog.resize(780, 560)
        layout = QVBoxLayout(dialog)
        if note:
            layout.addWidget(QLabel(note))
        layout.addWidget(content)
        close = PushButton("关闭")
        close.clicked.connect(dialog.accept)
        layout.addWidget(close, 0, Qt.AlignRight)
        dialog.exec()
        dialog.deleteLater()

    def _refresh_tables(self) -> None:
        """刷新当前工况的沿程断面。"""
        view = normalize_result(self.current_result or {})
        profile_rows = [
            [
                point.get("station_m", point.get("x", "")),
                point.get("bed_elevation_m", point.get("bed_elevation", "")),
                point.get("depth_m", point.get("depth", "")),
                point.get("water_elevation_m", point.get("water_elevation", "")),
                point.get("velocity_ms", ""),
                point.get("froude", ""),
                point.get("aerated_depth_m", ""),
                point.get("sidewall_top_elevation_m", ""),
            ]
            for point in view.profile_points
        ]
        self._fill_table(self.profile_table, profile_rows)

    def _refresh_plot(self) -> None:
        """刷新纵断面图。"""
        result = self.current_result or {}
        configure_section_grid_canvas(self, 1)
        draw_longitudinal_profile(self.profile_fig, result)
        self.profile_canvas.draw_idle()

    def _update_section_plot_all(self) -> None:
        """供共享画布布局在页签显示或窗口变化时刷新纵断面图。"""
        self._refresh_plot()

    def _comparison_rows(self) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """整理两张工况对比表。"""
        hydraulic_rows = []
        basin_rows = []
        for idx, params, result in self._all_results:
            if not result.get("success", True):
                continue
            label = self._case_label(params, idx)
            case = result.get("case_result") or {}
            profile = result.get("profile") or {}
            jump = result.get("hydraulic_jump") or {}
            available = profile.get("available") is not False
            max_velocity = case.get("max_velocity_ms")
            if available and max_velocity is None:
                previous_rows = build_comparison_rows(result)
                max_velocity = previous_rows[0].get("max_v") if previous_rows else None
            hydraulic_rows.append({
                "case": label,
                "flow": params.get("Q", params.get("design_flow")),
                "profile_type": slope_profile_label(result),
                "end_depth": profile.get("end_depth_m") if available else None,
                "max_velocity": max_velocity if available else None,
                "max_froude": case.get("max_froude") if available else None,
                "sidewall_height": (result.get("aeration_and_sidewall") or {}).get("recommended_sidewall_height_m") if available else None,
                "jump_depth": jump.get("conjugate_depth_m") if available else None,
            })
            _, basin_enabled = enabled_extensions(result)
            if basin_enabled and jump.get("design_available"):
                basin_rows.append({
                    "case": label,
                    "pool_length": jump.get("recommended_pool_length_m"),
                    "pool_depth": jump.get("recommended_pool_depth_m"),
                    "transition": jump.get("recommended_transition_length_m"),
                    "tailwater": jump.get("tailwater_judgement"),
                })
        return hydraulic_rows, basin_rows

    def _refresh_comparison_tables(self) -> None:
        hydraulic_rows, basin_rows = self._comparison_rows()
        fill_comparison_table(self.comparison_hydraulic_table, _HYDRAULIC_COLUMNS, hydraulic_rows)
        fill_comparison_table(self.comparison_layout_table, _BASIN_COLUMNS, basin_rows)
        self.basin_comparison_title.setVisible(bool(basin_rows))
        self.comparison_layout_table.setVisible(bool(basin_rows))
        self.comparison_hint.setVisible(not hydraulic_rows)

    def _fill_table(self, table: QTableWidget, rows: list[list[Any]]) -> None:
        """把二维数据写入表格。"""
        table.setRowCount(len(rows))
        for row_idx, row in enumerate(rows):
            for col_idx, value in enumerate(row):
                text = f"{value:.3f}" if isinstance(value, (float, int)) else str(value or "")
                item = QTableWidgetItem(text)
                item.setTextAlignment(Qt.AlignCenter)
                table.setItem(row_idx, col_idx, item)

    def _show_initial_help(self) -> None:
        """展示初始帮助页。"""
        self.formula_btn.hide()
        self.multi_flow_btn.hide()
        self.result_text.setHtml(self._result_css() + "<h2>泄水渠与陡坡</h2><p>填写基本参数后点击“计算”，查看水面线、侧墙高度和跃后共轭水深。</p>")

    @staticmethod
    def _result_css() -> str:
        return """<style>
            h2 { color:#16446C; font-size:20px; }
            h3 { color:#234761; font-size:15px; margin-top:16px; }
            p,li { color:#334155; font-size:14px; }
            .status { color:#28634E; }
            .label,.source { color:#52677C; font-size:13px; }
            .value,.formula_text { color:#123F66; font-size:16px; }
        </style>"""

    def _show_tip(self, title: str, content: str, level: str = "info") -> None:
        """显示轻量提示。"""
        if InfoBar is not None:
            fn = getattr(InfoBar, level, None) or getattr(InfoBar, "info")
            position = getattr(InfoBarPosition, "TOP", None) if InfoBarPosition is not None else None
            fn(title=title, content=content, parent=self, position=position, duration=2500)
            return
        QMessageBox.information(self, title, content)

    def reset_to_default(self) -> None:
        """恢复到新项目默认状态。"""
        self._suppress_case_save = True
        try:
            self._cases = [self._default_case()]
            self._current_case_idx = 0
            self._all_results = []
            self.input_params = {}
            self.current_result = None
            self._apply_inputs(self._cases[0])
            self.advanced_group.set_collapsed(True)
        finally:
            self._suppress_case_save = False
        self._refresh_case_strip()
        self._display_all_results()
        self.notebook.setCurrentIndex(0)

    def _clear(self) -> None:
        """清空当前计算结果，保留用户输入和多工况。"""
        self._results_dirty = False
        self._show_tip("已清空", "计算结果已清空。", "success")
        self._save_current_case()
        self._all_results = []
        self.input_params = {}
        self.current_result = None
        self._display_all_results()
        self.data_changed.emit()

    def _case_label_for_export(self, idx: int, params: dict[str, Any]) -> str:
        """生成导出使用的工况名称。"""
        return self._case_label(params, idx)

    @staticmethod
    def _path_with_suffix(path: str, suffix: str) -> str:
        """确保导出路径带有正确文件后缀。"""
        output_path = Path(path)
        normalized_suffix = suffix if suffix.startswith(".") else f".{suffix}"
        if output_path.suffix.lower() != normalized_suffix.lower():
            output_path = output_path.with_suffix(normalized_suffix)
        return str(output_path)

    @staticmethod
    def _safe_filename_part(text: Any, fallback: str) -> str:
        """把工程名或工况名整理成可用于文件名的文本。"""
        raw = str(text or "").strip() or fallback
        invalid_chars = '<>:"/\\|?*'
        chars = [
            "_" if char in invalid_chars or ord(char) < 32 else char
            for char in raw
        ]
        name = "".join(chars).strip(" ._")
        return (name or fallback)[:80]

    def _default_export_path(
        self,
        *,
        suffix_text: str,
        extension: str,
        scope: str = "current",
        current_label: str = "",
        current_params: dict[str, Any] | None = None,
        case_count: int = 1,
    ) -> str:
        """生成保存对话框中的默认导出文件名。"""
        params = current_params or {}
        summary = (self.current_result or {}).get("summary") if isinstance(self.current_result, dict) else {}
        label = current_label or str(
            params.get("custom_label")
            or params.get("project_name")
            or params.get("structure_name")
            or (summary or {}).get("工程名称")
            or "泄水渠与陡坡"
        )
        if scope == "all" and case_count > 1:
            label = f"{label}等{case_count}个工况"
        prefix = self._safe_filename_part(label, "泄水渠与陡坡")
        filename = f"{prefix}_{suffix_text}.{extension.lstrip('.')}"
        return os.path.join(os.getcwd(), filename)

    def _build_export_payload(self, scope: str) -> dict[str, Any] | None:
        """按导出范围整理当前或全部工况结果。"""
        if scope == "current" or len(self._all_results) <= 1:
            return self.current_result
        export_cases = [
            {
                "index": idx,
                "label": self._case_label_for_export(idx, params),
                "params": params,
                "result": result,
            }
            for idx, params, result in self._all_results
        ]
        return {"export_cases": export_cases}

    def export_word(self) -> None:
        """导出计算书。"""
        if self._results_dirty or not self.current_result:
            self._show_tip("提示", "请先完成计算。", "warning")
            return
        meta = load_meta()
        current_params = self.input_params or self._safe_current_case_params()
        case_count = len(self._all_results) if self._all_results else 1
        current_label = self._case_label_for_export(self._current_case_idx, current_params)
        auto_purpose = build_calc_purpose(
            "spillway_steep_chute",
            project=meta.project_name,
            name=str(current_params.get("project_name") or current_params.get("structure_name") or ""),
            section_type=str(current_params.get("section_type") or ""),
        )
        dialog = ExportConfirmDialog(
            "spillway_steep_chute",
            "泄水渠与陡坡计算书",
            auto_purpose,
            parent=self,
            n_cases=case_count,
            current_case_label=current_label,
        )
        if dialog.exec() != QDialog.Accepted:
            return
        export_scope = dialog.get_export_scope()
        path, _ = choose_export_path(
            self,
            "导出计算书",
            self._default_export_path(
                suffix_text="泄水渠与陡坡计算书",
                extension=".docx",
                scope=export_scope,
                current_label=current_label,
                current_params=current_params,
                case_count=case_count,
            ),
            "Word文档 (*.docx);;所有文件 (*.*)",
        )
        if path:
            path = self._path_with_suffix(path, ".docx")
            payload = self._build_export_payload(export_scope)
            export_spillway_steep_chute_word(
                path,
                payload,
                meta=dialog.get_meta(),
                calc_purpose=dialog.get_calc_purpose(),
                references=dialog.get_references(),
            )
            ask_open_file(path, self)

    def export_excel(self) -> None:
        """导出表格成果。"""
        if self._results_dirty or not self.current_result:
            self._show_tip("提示", "请先完成计算。", "warning")
            return
        current_params = self.input_params or self._safe_current_case_params()
        case_count = len(self._all_results) if self._all_results else 1
        current_label = self._case_label_for_export(self._current_case_idx, current_params)
        path, _ = choose_export_path(
            self,
            "导出表格",
            self._default_export_path(
                suffix_text="泄水渠与陡坡计算表",
                extension=".xlsx",
                scope="all",
                current_label=current_label,
                current_params=current_params,
                case_count=case_count,
            ),
            "Excel文件 (*.xlsx);;所有文件 (*.*)",
        )
        if path:
            path = self._path_with_suffix(path, ".xlsx")
            export_spillway_steep_chute_excel(path, self._build_export_payload("all"))
            ask_open_file(path, self)

    def to_project_dict(self) -> dict[str, Any]:
        """导出项目保存状态。"""
        self._save_current_case()
        input_params: dict[str, Any] = {}
        input_params_error = ""
        try:
            input_params = self._collect_inputs()
        except Exception as exc:  # noqa: BLE001 - 保存项目不能因临时输入中断
            input_params_error = str(exc)
        state = {
            "panel_key": self._panel_key,
            "cases": self._cases,
            "current_case_idx": self._current_case_idx,
            "input_params": input_params,
            "all_results": self._all_results,
            "results_dirty": self._results_dirty,
            "current_result": self.current_result,
            "result_tab": self.notebook.tabText(self.notebook.currentIndex()),
            "advanced_expanded": not self.advanced_group.is_collapsed(),
        }
        if input_params_error:
            state["input_params_error"] = input_params_error
        return state

    def from_project_dict(self, data: dict[str, Any] | None) -> None:
        """从项目保存状态恢复面板。"""
        payload = data or {}
        cases = payload.get("cases")
        if cases:
            self._cases = [self._normalize_case_fields(dict(case)) for case in cases]
        else:
            legacy_input = dict(payload.get("input_params") or {})
            if "inc_mode" not in legacy_input and legacy_input.get("increase_flow") not in (None, ""):
                legacy_input["inc_mode"] = INCREASE_MODE_Q_INCREASED
            self._cases = [{**self._default_case(), **self._normalize_case_fields(legacy_input)}]
        self._current_case_idx = int(payload.get("current_case_idx") or 0)
        self._current_case_idx = max(0, min(self._current_case_idx, len(self._cases) - 1))
        self._load_case(self._current_case_idx)
        # 老工程首次打开时展示已指定的水深边界，新工程恢复保存的展开状态。
        custom_boundary = (
            self._combo_fields["control_depth_mode_label"].currentText() == "手动指定"
            or self._combo_fields["profile_mode_label"].currentText() != "已知长度求末端水深"
        )
        self.advanced_group.set_collapsed(not payload.get("advanced_expanded", custom_boundary))
        self._all_results = [
            (int(item[0]), dict(item[1]), dict(item[2]))
            for item in payload.get("all_results") or []
            if isinstance(item, (list, tuple)) and len(item) >= 3
        ]
        self._results_dirty = bool(payload.get("results_dirty"))
        self.current_result = payload.get("current_result")
        if self.current_result and not self._all_results:
            self._all_results = [(self._current_case_idx, self._safe_current_case_params(), self.current_result)]
        self._set_current_result_for_case(self._current_case_idx)
        self._display_all_results()
        legacy_tabs = {2: "沿程水面线", 3: "纵断面图", 5: "工况对比"}
        tab_name = payload.get("result_tab") or legacy_tabs.get(payload.get("notebook_idx"), "计算结果")
        index = next((i for i in range(self.notebook.count()) if self.notebook.tabText(i) == tab_name), 0)
        self.notebook.setCurrentIndex(index)
        self.data_changed.emit()
