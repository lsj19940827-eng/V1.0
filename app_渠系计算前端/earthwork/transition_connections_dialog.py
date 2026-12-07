"""Review detected transition connections without editing the source design."""
from __future__ import annotations

from copy import deepcopy
import hashlib
import json

from app_渠系计算前端.styles import order_dialog_actions
from .theme import WORKBENCH_STYLE, set_role

from PySide6.QtCore import QSignalBlocker, Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView, QButtonGroup, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QGridLayout,
    QGroupBox, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QPlainTextEdit, QPushButton,
    QTableWidget, QTableWidgetItem, QVBoxLayout,
)

from 土石方计算.io.concise_quantities import connection_estimate_note
from 土石方计算.services.transition_connections import (
    CONNECTION_SECTION_KINDS, adjoining_connection_sections, connection_needs_settings, connection_source_label,
    confirmed_connection_category, connection_state_label, transition_section_defaults,
)

from .channel_size_calculator import RectangularChannelCalculator
from .connection_comparison import _SECTION_LABELS, _number, _text, midpoint_ground, side_description, span_description
from .draft_prompt import confirm_draft_leave

_STATUS_LABELS = {
    "ready": "可采用", "needs_parameters": "参数待明确", "applied": "已采用",
    "automatic": "已自动采用", "covered": "已有对象覆盖，不重复计量",
    "estimated": "采用默认估算",
}
_OPEN_SECTIONS = ("rectangular_channel", "trapezoidal_channel", "u_channel", "compound_trapezoidal_channel")
_CLOSED_SECTIONS = ("circular_culvert", "rectangular_culvert", "arch_culvert")
_RECTANGULAR_SECTIONS = {"rectangular_channel", "rectangular_culvert"}
_REPLACEABLE_STATUSES = {"applied", "automatic", "estimated"}
_DIMENSIONS = {
    "inner_width": ("净底宽（m）", None), "inner_height": ("净高（m）", None),
    "inner_radius": ("净内半径（m）", None), "inner_side_slope": ("内边坡比 1:m（填水平系数 m）", None),
    "u_arc_angle_degrees": ("底弧圆心角（°）", 180), "u_side_angle_degrees": ("侧墙外倾角（°）", 0),
    "compound_lower_height": ("下段高度（m）", None), "compound_bench_width": ("平台宽（m）", None),
    "compound_upper_slope": ("上段边坡比 1:m（填水平系数 m）", None),
    "compound_lower_slope": ("下段边坡比 1:m（填水平系数 m）", None),
    "compound_right_slope": ("右侧边坡比 1:m（填水平系数 m）", None),
    "wall_height": ("直墙净高（m）", None), "arch_angle_degrees": ("拱圆心角（°）", 180),
}
_SECTION_FIELDS = {
    "rectangular_channel": ("inner_width", "inner_height"),
    "trapezoidal_channel": ("inner_width", "inner_height", "inner_side_slope"),
    "u_channel": ("inner_radius", "inner_height", "u_arc_angle_degrees", "u_side_angle_degrees"),
    "compound_trapezoidal_channel": ("inner_width", "inner_height", "compound_lower_height",
                                   "compound_bench_width", "compound_upper_slope",
                                   "compound_lower_slope", "compound_right_slope"),
    "rectangular_culvert": ("inner_width", "inner_height"),
    "arch_culvert": ("inner_width", "wall_height", "arch_angle_degrees"),
}
_LINING_LABELS = {
    "base_thickness": "底板厚（m）", "u_bottom_thickness": "底弧厚（m）",
    "wall_thickness": "圆涵壁厚（m）", "wall_thickness_left": "左墙衬砌厚（m）",
    "wall_thickness_right": "右墙衬砌厚（m）", "roof_thickness": "顶板或拱衬厚（m）",
}
_SIDE_FIELDS = ("wall_thickness_left", "wall_thickness_right")


def _lining_fields(shape):
    if shape == "circular_culvert":
        return ("wall_thickness",)
    if shape == "u_channel":
        return ("u_bottom_thickness", *_SIDE_FIELDS)
    if shape in _SECTION_FIELDS:
        top = ("roof_thickness",) if shape in _CLOSED_SECTIONS else ()
        return ("base_thickness", *_SIDE_FIELDS, *top)
    return ()


_COVER_FIELDS = {
    "final_cover_depth": ("涵顶覆土（m）", 0.5),
    "bank_slope_left": ("左侧填筑坡比 1:m（填水平系数 m）", 1.5),
    "bank_slope_right": ("右侧填筑坡比 1:m（填水平系数 m）", 1.5),
    "bank_top_width_left": ("左侧平台宽（m）", 0.),
    "bank_top_width_right": ("右侧平台宽（m）", 0.),
}
_INVERT_FIELDS = {"start_invert": ("起桩净内底高程（m）", None), "end_invert": ("终桩净内底高程（m）", None)}


def _station(value, prefix):
    from 土石方计算.services.section_scheme_bindings import format_station

    number = _number(value)
    return "待明确" if number is None else format_station(number, prefix, fixed_precision=True)


def _profile_description(candidate):
    profile = candidate.get("adopted_profile") or candidate.get("profile") or {}
    points = profile.get("points") or []
    if not points:
        return "缺少可靠源高程"
    first, last = points[0], points[-1]
    reference = profile.get("reference")
    label = {"inner_invert": "内底", "pipe_axis": "管轴"}.get(reference, reference or "基准待定")
    return f"{label} {_text(first.get('elevation'))} → {_text(last.get('elevation'))}"


def _source_inverts(candidate):
    values = dict(candidate.get("source_inverts") or {})
    profile = candidate.get("adopted_profile") or candidate.get("profile") or {}
    points = profile.get("points") or []
    if points:
        values.update(start_invert=points[0].get("elevation"), end_invert=points[-1].get("elevation"))
    return values


def _candidate_basis(candidates):
    sources = [{key: value for key, value in row.items() if key not in {"channel_inputs", "source_inverts"}}
               for row in candidates]
    encoded = json.dumps(sources, ensure_ascii=False, sort_keys=True, default=str, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf8")).hexdigest()


class TransitionConnectionsDialog(QDialog):
    """Stage candidate choices; ``updated_inputs`` is set only after apply succeeds.

    ``draft_state()`` is JSON-safe and can be saved in the host's UI state, then
    passed back on reopen. Candidate-source changes prevent replaying old edits.
    The service owns all geometry, construction inheritance and duplicate checks.
    """

    draft_changed = Signal()
    decision_applied = Signal(dict)

    def __init__(self, inputs, parent=None, *, draft_state=None, candidate_id=None, inline=False, terrain=None):
        super().__init__(parent)
        self.setStyleSheet(WORKBENCH_STYLE)
        self.inline = inline
        self.terrain = terrain
        self._ground = {}
        self._neighbors = {}
        self._calculator_open = {}
        if inline:
            self.setWindowFlags(Qt.Widget)
        self.inputs = deepcopy(inputs)
        self._asset_prefixes = {asset.get("asset_id"): network["station_prefix"]
            for network in self.inputs.get("networks", []) if network.get("station_prefix")
            for asset in network.get("assets", []) if asset.get("asset_id")}
        prefixes = set(self._asset_prefixes.values())
        self._default_prefix = next(iter(prefixes)) if len(prefixes) == 1 else "K"
        self.current_inputs = lambda: self.inputs
        self.updated_inputs = None
        self.report = None
        self.candidates = deepcopy(inputs.get("transition_candidates") or [])
        self.focus_id = candidate_id if any(c.get("candidate_id") == candidate_id for c in self.candidates) else None
        self._basis = _candidate_basis(self.candidates)
        self._other_drafts = {}
        self._saved_batch_kind = "adjacent"
        if inline and self.focus_id:
            self.candidates = [c for c in self.candidates if c.get("candidate_id") == self.focus_id]
            if draft_state and draft_state.get("basis") == self._basis:
                self._other_drafts = {k: deepcopy(v) for k, v in draft_state.get("rows", {}).items() if k != self.focus_id}
        self._default_draft = None
        self._discarded = False
        self._applied_rows = set()
        self._unmatched_draft = None
        self._manual_rows = set()
        self._replacement_rows = set()
        self._row_settings = {}
        self._section_defaults = {}
        self._form_defaults = {}
        self._index_connection_assets()
        self.setWindowTitle("连接段设置")
        self.resize(1180, 780)
        layout = QVBoxLayout(self)
        introduction = QLabel(
            "已有估算直接参与算量。待补连接可先保留，继续计算已就绪区段。"
            "选择一行可核对断面、尺寸和高程。")
        introduction.setWordWrap(True)
        layout.addWidget(introduction)
        self.draft_label = QLabel("当前有未应用修改")
        self.draft_label.setStyleSheet("color:#9f5715;font-weight:600;")
        self.draft_label.hide()
        layout.addWidget(self.draft_label)
        self.summary_label = QLabel()
        self.summary_label.setWordWrap(True)
        layout.addWidget(self.summary_label)

        self.filters = QButtonGroup(self)
        filter_bar = QHBoxLayout()
        for label in ("全部", "待设置", "默认估算", "已采用", "不计"):
            button = QPushButton(label)
            button.setCheckable(True)
            self.filters.addButton(button)
            button.setChecked(label == "全部")
            button.setVisible(not self.focus_id)
            filter_bar.addWidget(button)
        filter_bar.addStretch()
        self.filters.buttonClicked.connect(lambda button: self._filter_rows(button.text()))
        layout.addLayout(filter_bar)
        self.table = QTableWidget(len(self.candidates), 8)
        self.table.setHorizontalHeaderLabels([
            "采用", "连接段 / 来源", "起止桩号", "长度（m）", "源高程（m）", "采用断面", "圆涵外径（m）", "状态 / 待核事项"])
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
        self.table.horizontalHeader().setStretchLastSection(True)
        for column, width in enumerate((48, 170, 185, 75, 180, 125, 90, 245)):
            self.table.setColumnWidth(column, width)
        self.table.setMinimumHeight(220)
        self.table.setWordWrap(True)
        self._section_choices = [None] * len(self.candidates)
        for row, candidate in enumerate(self.candidates):
            self._reset_row_settings(row, candidate)
            self._populate_row(row, candidate)
        layout.addWidget(self.table, 1)

        actions = QHBoxLayout()
        self.select_ready_button = QPushButton("勾选当前筛选")
        self.select_ready_button.clicked.connect(self.select_ready)
        actions.addWidget(self.select_ready_button)
        self.clear_button = QPushButton("清除勾选")
        self.clear_button.clicked.connect(self.clear_selection)
        actions.addWidget(self.clear_button)
        self.edit_existing_button = QPushButton("修改已采用连接")
        self.edit_existing_button.clicked.connect(self._enable_replacement)
        self.edit_existing_button.hide()
        self.manual_profile_button = QPushButton("填写缺失高程")
        self.manual_profile_button.clicked.connect(self._enable_manual_profile)
        actions.addWidget(self.manual_profile_button)
        actions.addStretch()
        self.batch_kind = QComboBox()
        for label, method in (("沿用相邻明渠", "adjacent"), ("沿用上游断面", "upstream"), ("沿用下游断面", "downstream"),
                              ("矩形明渠", "rectangular_channel"), ("梯形明渠", "trapezoidal_channel"),
                              ("矩形暗涵", "rectangular_culvert"), ("圆管涵", "circular_culvert"),
                              ("标记不计", "omit"), ("恢复计量", "restore")):
            self.batch_kind.addItem(label, method)
        self.batch_diameter = QLineEdit()
        self.batch_height = QLineEdit()
        self.batch_slope_label = QLabel("内边坡比 m")
        self.batch_slope = QLineEdit()
        self.batch_slope_label.setBuddy(self.batch_slope)
        self.batch_slope.setAccessibleName("内边坡比 m")
        self.batch_slope.setMaximumWidth(86)
        self.batch_slope.setPlaceholderText("沿用参考")
        self.batch_slope.setToolTip("内边坡 1:m 的水平系数，留空采用各段参考值")
        self.batch_button = QPushButton("批量设置所选")
        for control in (self.batch_kind, self.batch_diameter, self.batch_height, self.batch_slope_label,
                        self.batch_slope, self.batch_button):
            actions.addWidget(control)
        self.batch_height.setMaximumWidth(100)
        self.batch_diameter.setMaximumWidth(100)
        self.batch_button.clicked.connect(self._batch_set)
        self.batch_kind.currentIndexChanged.connect(self._batch_fields)
        self._batch_fields()
        layout.addLayout(actions)

        topology = QHBoxLayout()
        self.side_cards = {}
        self.side_buttons = {}
        self.depth_label = QLabel()
        self.depth_label.setAlignment(Qt.AlignCenter)
        self.depth_label.setWordWrap(True)
        for side, label in (("upstream", "上游"), ("downstream", "下游")):
            if side == "downstream":
                topology.addWidget(self.depth_label, 1)
            card = QGroupBox(label)
            column = QVBoxLayout(card)
            self.side_cards[side] = caption = QLabel()
            caption.setTextFormat(Qt.PlainText)
            caption.setWordWrap(True)
            column.addWidget(caption)
            self.side_buttons[side] = button = QPushButton("沿用" + label + "断面")
            button.clicked.connect(lambda _, key=side: self._use_side(self.table.currentRow(), key))
            column.addWidget(button)
            topology.addWidget(card, 2)
        layout.addLayout(topology)
        self.state_note = QLabel()
        self.state_note.setWordWrap(True)
        layout.addWidget(self.state_note)
        tools = QHBoxLayout()
        self.confirm_button = QPushButton("按当前估算转正")
        self.confirm_button.clicked.connect(lambda: self._decide([self.table.currentRow()], "confirm_estimate"))
        self.omit_button = QPushButton("本次不计")
        self.omit_button.clicked.connect(self._toggle_omission)
        self.calculator_toggle = QPushButton("水力计算选型")
        self.calculator_toggle.setCheckable(True)
        self.calculator_toggle.clicked.connect(self._toggle_calculator)
        self.symmetry = QCheckBox("左右对称")
        self.symmetry.clicked.connect(self._toggle_symmetry)
        self.outlines = QCheckBox("叠画相邻断面")
        self.outlines.setToolTip("上游蓝色虚线，下游紫色虚线，按净内底对齐")
        self.outlines.clicked.connect(self._refresh_live)
        for control in (self.confirm_button, self.omit_button, self.calculator_toggle, self.symmetry):
            tools.addWidget(control)
        tools.addStretch()
        if inline:
            tools.addWidget(self.outlines)
        layout.addLayout(tools)

        self.parameters = QGroupBox("当前连接参数")
        form = QVBoxLayout(self.parameters)
        self.parameter_layout = QGridLayout()
        form.addLayout(self.parameter_layout)
        if inline:
            self.source_note = set_role(QLabel(), "muted")
            self.source_note.setWordWrap(True)
            self.source_note.setTextFormat(Qt.PlainText)
            form.addWidget(self.source_note)
        self.parameter_layout.setAlignment(Qt.AlignTop)
        self.fields = {}
        labels = {key: label for key, (label, _) in {**_DIMENSIONS, **_COVER_FIELDS, **_INVERT_FIELDS}.items()}
        for key, label in {**labels, **_LINING_LABELS}.items():
            field = QLineEdit()
            field.setObjectName("connection_" + key)
            field.setMaximumWidth(135)
            field.textChanged.connect(lambda value, name=key: self._change_parameter(name, value))
            self.fields[key] = (QLabel(label), field)
        self.outer_size = QLineEdit()
        self.outer_size.setAccessibleName("圆涵外径（m）")
        self.outer_size.textEdited.connect(self._change_outer_diameter)
        self.fields["outer_diameter"] = (QLabel("圆涵外径（m）"), self.outer_size)
        self.table.setColumnHidden(6, True)
        self.target_label = QLabel("暗涵回填")
        self.target_mode = QComboBox()
        self.target_mode.setObjectName("connectionTargetMode")
        self.target_mode.addItem("回填至原地表", "restore_terrain")
        self.target_mode.addItem("涵顶覆土，可高于原地表", "cover_above_terrain")
        self.target_mode.currentIndexChanged.connect(self._change_target)
        parameter_area = QHBoxLayout()
        parameter_area.addWidget(self.parameters, 2 if inline else 1)
        self.calculator = RectangularChannelCalculator()
        self.calculator.dimensions_applied.connect(self._use_channel_dimensions)
        self.calculator.inputs_edited.connect(self._refresh_draft_label)
        self._calculator_row = None
        if inline:
            from .parameter_section_view import ParameterSectionView
            self.preview = ParameterSectionView()
            self.preview.setMinimumWidth(240)
            parameter_area.addWidget(self.preview, 3)
            parameter_area.setAlignment(self.parameters, Qt.AlignTop)
            layout.addWidget(self.calculator)
        else:
            parameter_area.addWidget(self.calculator)
        layout.addLayout(parameter_area)

        self.details = QPlainTextEdit()
        self.details.setReadOnly(True)
        self.details.setMaximumHeight(94)
        self.details.setPlaceholderText("未明确条件将在这里集中列出；选择一行可查看来源与高程依据。")
        self.details.setParent(self)
        self.details.hide()
        self.state_note.setToolTip(self.details.toPlainText())
        self.status_label = QLabel()
        self.status_label.setWordWrap(True)
        layout.addWidget(self.status_label)
        buttons = QDialogButtonBox(QDialogButtonBox.Apply | QDialogButtonBox.Cancel)
        order_dialog_actions(buttons, "应用修改")
        self.apply_button = buttons.button(QDialogButtonBox.Apply)
        self.apply_button.setText("应用修改")
        set_role(self.apply_button, "primary")
        self.apply_button.setToolTip("采用所有已勾选连接段")
        self.apply_button.clicked.connect(self.apply)
        self.apply_current_button = buttons.addButton("应用当前连接", QDialogButtonBox.ActionRole)
        self.apply_current_button.clicked.connect(self._apply_current)
        self.discard_button = buttons.button(QDialogButtonBox.Cancel)
        self.discard_button.setText("放弃修改")
        buttons.rejected.connect(self._discard)
        layout.addWidget(buttons)

        self.table.itemChanged.connect(self._refresh_status)
        self.table.itemSelectionChanged.connect(self._refresh_details)
        self.batch_diameter.textChanged.connect(self._refresh_status)
        self.batch_height.textChanged.connect(self._refresh_status)
        self.batch_slope.textChanged.connect(self._refresh_status)
        self._refresh_status()
        if self.candidates:
            row = next((index for index, candidate in enumerate(self.candidates)
                        if candidate.get("candidate_id") == candidate_id), 0)
            self.table.selectRow(row)
            self.table.scrollToItem(self.table.item(row, 1))
            if self.focus_id:
                for other in range(self.table.rowCount()):
                    self.table.setRowHidden(other, other != row)
                self.table.setColumnHidden(0, True)
                self.table.setMinimumHeight(96)
                self.table.setMaximumHeight(125)
                for control in (self.summary_label, self.apply_button, self.select_ready_button,
                                self.clear_button, self.batch_button, self.batch_diameter, self.batch_height, self.batch_kind):
                    control.hide()
                candidate = self.candidates[row]
                self.setWindowTitle(candidate.get("name") or "连接段设置")
                adjacent = " → ".join(str(kind) for kind in candidate.get("source_types", ()) if kind)
                introduction.setText("　".join(filter(None, (self.windowTitle(), adjacent))))
                self.apply_current_button.setText("应用修改")
                set_role(self.apply_current_button, "primary")
                if inline:
                    self.table.hide()
                    layout.removeWidget(introduction)
                    layout.removeWidget(buttons)
                    actions.removeWidget(self.manual_profile_button)
                    heading = QHBoxLayout()
                    heading.addWidget(introduction, 1)
                    heading.addWidget(self.manual_profile_button)
                    heading.addWidget(buttons)
                    layout.insertLayout(0, heading)
                    self.inline_shape = QComboBox()
                    choice = self._section_choices[row]
                    for i in range(choice.count()):
                        if choice.itemData(i):
                            self.inline_shape.addItem(choice.itemText(i), choice.itemData(i))
                    self.inline_shape.setCurrentIndex(self.inline_shape.findData(choice.currentData()))
                    self.inline_shape.activated.connect(lambda i: choice.setCurrentIndex(
                        choice.findData(self.inline_shape.itemData(i))))
                    self.inline_shape.setEnabled(choice.isEnabled())
                    tools.insertWidget(0, self.inline_shape)
                    introduction.setText(f"{self.windowTitle()}　{self.table.item(row, 2).text()}　{connection_source_label(candidate)}")
                self.resize(1080, 570)
        self._refresh_details()
        default_draft = self.draft_state()
        self._calculator_row = None
        self.restore_draft_state(draft_state)
        self._refresh_details()
        self._default_draft = default_draft
        self._refresh_status()

    def _index_connection_assets(self):
        self._estimates = {item["asset_id"]: item for item in self.inputs.get("connector_estimates", [])}
        self._adopted_assets = {}
        current_assets = {}
        assets_by_id = {}
        for network in self.inputs.get("networks", []):
            for asset in network.get("assets", []):
                if asset.get("asset_id"):
                    assets_by_id[asset["asset_id"]] = asset
                identifier = asset.get("transition_candidate_id")
                if identifier:
                    current_assets.setdefault(identifier, []).append(asset)
        for candidate in self.candidates:
            identifier = candidate.get("candidate_id")
            assets = current_assets.get(identifier, [])
            if candidate.get("status") == "estimated":
                assets = [assets_by_id[key] for key in candidate.get("estimated_asset_ids", []) if key in assets_by_id]
            if len(assets) == 1 and assets[0].get("station_start") == candidate.get("station_start") and (
                    assets[0].get("station_end") == candidate.get("station_end")):
                self._adopted_assets[identifier] = assets[0]

    def _has_draft(self):
        if self._default_draft is None or self._discarded:
            return False
        state = self.draft_state()
        if self.focus_id:
            return state["rows"].get(self.focus_id) != self._default_draft["rows"].get(self.focus_id)
        return any(state[key] != self._default_draft[key]
                   for key in ("rows", "batch_diameter", "batch_height", "batch_slope"))

    def _discard(self):
        self._discarded = True
        super().reject()

    def reject(self):
        if not self.isModal() or not self._has_draft():
            super().reject()
            return
        decision = confirm_draft_leave(self, "连接段参数有未应用修改。", closing=True)
        if decision == "apply":
            if self.focus_id:
                self._apply_current()
            else:
                self.apply()
        elif decision == "discard":
            self._discard()

    def _closed_candidate(self, candidate):
        return not connection_needs_settings(candidate)

    def _can_select(self, candidate, row=None):
        if candidate.get("status") in {"excluded", "disabled", "covered"} or candidate.get("omit_from_quantity"):
            return False
        if self._closed_candidate(candidate) and row not in self._replacement_rows:
            return False
        return bool((candidate.get("adopted_profile") or candidate.get("profile") or {}).get("points")
                    or row in self._manual_rows)

    def _reset_row_settings(self, row, candidate):
        self._row_settings.pop(row, None)
        self._replacement_rows.discard(row)
        self._manual_rows.discard(row)
        if candidate.get("status") in _REPLACEABLE_STATUSES:
            self._replacement_rows.add(row)
        profile = candidate.get("adopted_profile") or candidate.get("profile") or {}
        if candidate.get("plan_alignment") and not profile.get("points"):
            self._manual_rows.add(row)
            self._stored_settings(row)["profile"] = {
                key: _text(value) for key, value in _source_inverts(candidate).items() if _number(value) is not None}

    def _populate_row(self, row, candidate):
        suggested = self._defaults_for(row)
        adopted = self._adopted(candidate)
        section = adopted.get("section") or suggested.get("section") or {}
        diameter = section.get("outer_diameter") or section.get("nominal_diameter_m") or suggested.get("diameter_m")
        check = QTableWidgetItem()
        check.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
        if self._can_select(candidate, row) or candidate.get("omit_from_quantity") or candidate.get("plan_alignment") and candidate.get("status") != "covered":
            check.setFlags(check.flags() | Qt.ItemIsUserCheckable)
            check.setCheckState(Qt.Unchecked if (not self._can_select(candidate, row) or row in self._replacement_rows or row in self._manual_rows or candidate.get("source_kind") == "missing_ip_gap") else Qt.Checked)
        else:
            check.setCheckState(Qt.Unchecked)
            check.setToolTip("可用操作见下方按钮。")
        self.table.setItem(row, 0, check)
        source = "、".join(str(item) for item in candidate.get("source_types") or [])
        source = (connection_source_label(candidate) + " · " + source).rstrip(" · ")
        prefix = candidate.get("station_prefix") or self._asset_prefixes.get(suggested.get("reference_asset_id"), self._default_prefix)
        values = {
            1: str(candidate.get("name") or candidate.get("candidate_id") or "连接段") + ("\n" + source if source else ""),
            2: f"{_station(candidate.get('station_start'), prefix)}～{_station(candidate.get('station_end'), prefix)}",
            3: _text((_number(candidate.get("station_end")) or 0) - (_number(candidate.get("station_start")) or 0)),
            4: _profile_description(candidate),
            6: _text(diameter),
            7: ("不计" if candidate.get("omit_from_quantity") else _STATUS_LABELS.get(candidate.get("status"), "需核对")) + ("\n" + "；".join(candidate.get("reasons") or []) if candidate.get("reasons") else ""),
        }
        for column, text in values.items():
            item = QTableWidgetItem(text)
            item.setToolTip(text)
            if column != 6 or not self._can_select(candidate, row):
                item.setFlags(item.flags() & ~Qt.ItemIsEditable)
            self.table.setItem(row, column, item)
        choice = QComboBox()
        if candidate.get("status") == "estimated":
            shapes = [self._estimates.get(key, {}).get("section_type") for key in candidate.get("estimated_asset_ids", [])]
            labels = list(dict.fromkeys(_SECTION_LABELS.get(shape, "估算断面") for shape in shapes))
            choice.addItem("、".join(labels) or "估算断面", "")
        shape = adopted.get("section_type") or suggested.get("section_type") or "circular_culvert"
        for key in (*_CLOSED_SECTIONS, *_OPEN_SECTIONS):
            choice.addItem(_SECTION_LABELS[key], key)
        if choice.findData(shape) < 0:
            choice.addItem(_SECTION_LABELS.get(shape, "沿用源断面"), shape)
        choice.setCurrentIndex(choice.findData(shape))
        choice.setEnabled(self._can_select(candidate, row))
        choice.currentIndexChanged.connect(lambda _index, selected=row: self._section_changed(selected))
        self._section_choices[row] = choice
        self.table.setCellWidget(row, 5, choice)
        self._update_diameter_editability(row)
        self.table.setRowHeight(row, 62)

    def _adopted(self, candidate):
        return self._adopted_assets.get(candidate.get("candidate_id")) or {
            "section_type": candidate.get("adopted_section_type"),
            "section": candidate.get("adopted_section"),
            "construction": candidate.get("adopted_construction"),
        }

    def selected_rows(self):
        return [row for row, candidate in enumerate(self.candidates)
                if not self.table.isRowHidden(row) and self._can_select(candidate, row) and self.table.item(row, 0).checkState() == Qt.Checked]

    def select_ready(self):
        with QSignalBlocker(self.table):
            for row, candidate in enumerate(self.candidates):
                if not self.table.isRowHidden(row) and self.table.item(row, 0).flags() & Qt.ItemIsUserCheckable:
                    self.table.item(row, 0).setCheckState(Qt.Checked)
        self._refresh_status()

    def clear_selection(self):
        with QSignalBlocker(self.table):
            for row in range(len(self.candidates)):
                self.table.item(row, 0).setCheckState(Qt.Unchecked)
        self._refresh_status()

    def _filter_rows(self, label):
        shown = []
        for row, candidate in enumerate(self.candidates):
            state = connection_state_label(candidate)
            visible = label == "全部" or label == state or label == "已采用" and state in {"已自动采用", "已有对象覆盖"}
            self.table.setRowHidden(row, not visible)
            if visible:
                shown.append(row)
        if self.table.currentRow() not in shown:
            self.table.setCurrentCell(shown[0] if shown else -1, 1)
        self._refresh_details()
        self._refresh_status()

    def _batch_fields(self):
        method = self.batch_kind.currentData()
        for row, candidate in enumerate(self.candidates):
            item = self.table.item(row, 0)
            scope_editable = (method == "omit" and connection_state_label(candidate) not in {"不计", "已有对象覆盖"}
                              or method == "restore" and candidate.get("omit_from_quantity"))
            editable = scope_editable if method in {"omit", "restore"} else self._can_select(candidate, row)
            with QSignalBlocker(self.table):
                item.setFlags(item.flags() | Qt.ItemIsUserCheckable if editable else item.flags() & ~Qt.ItemIsUserCheckable)
        two = method in {"rectangular_channel", "rectangular_culvert", "trapezoidal_channel"}
        self.batch_diameter.setVisible(not self.focus_id and (two or method == "circular_culvert"))
        self.batch_height.setVisible(not self.focus_id and two)
        self.batch_slope.setVisible(not self.focus_id and method == "trapezoidal_channel")
        self.batch_slope_label.setVisible(not self.batch_slope.isHidden())
        self.batch_height.setPlaceholderText("净高 m")
        self.batch_diameter.setPlaceholderText("净底宽 m" if two else "外径 m")
        self.batch_button.setText({"omit": "将所选标记不计", "restore": "恢复所选计量"}.get(method, "批量设置所选"))
        if hasattr(self, "apply_button"):
            self._refresh_status()

    def _batch_set(self):
        rows = [r for r in range(len(self.candidates)) if not self.table.isRowHidden(r)
                and self.table.item(r, 0).flags() & Qt.ItemIsUserCheckable
                and self.table.item(r, 0).checkState() == Qt.Checked]
        if not rows:
            self.status_label.setText("请先勾选连接段。")
            return
        method = self.batch_kind.currentData()
        if method in {"omit", "restore"}:
            self._decide(rows, method)
            return
        if any(not self._can_select(self.candidates[r], r) for r in rows):
            self.status_label.setText("请先恢复所选连接的计量范围并核对源资料。")
            return
        if method == "circular_culvert":
            self.set_selected_circular()
            return
        if method in {"upstream", "downstream", "adjacent"}:
            sides = []
            for row in rows:
                side = method
                if side == "adjacent":
                    side = next((key for key, asset in self._sides(row).items()
                                 if self._supported(asset) and asset["kind"] == "open_channel"), None)
                if not self._supported(self._sides(row).get(side)):
                    self.status_label.setText(self.candidates[row]["name"] + "缺少所选侧的可沿用断面。")
                    return
                sides.append(side)
            for row, side in zip(rows, sides):
                self._use_side(row, side)
        else:
            width, height = _number(self.batch_diameter.text()), _number(self.batch_height.text())
            if min(width or 0, height or 0) <= 0:
                self.status_label.setText("请填写大于零的净底宽和净高。")
                return
            entered_slope = self.batch_slope.text().strip()
            if method == "trapezoidal_channel":
                for row in rows:
                    value = entered_slope or self._initial_section(row, method).get("inner_side_slope")
                    slope = _number(value)
                    if slope is None or slope < 0:
                        name = self.candidates[row].get("name") or self.table.item(row, 2).text()
                        self.status_label.setText(f"{name}：请填写内边坡比 m（大于或等于零），或沿用已有梯形断面的边坡比。")
                        self.batch_slope.setFocus()
                        return
            for row in rows:
                choice = self._section_choices[row]
                choice.setCurrentIndex(choice.findData(method))
                draft = self._shape_draft(row)
                draft.update(inner_width=_text(width), inner_height=_text(height))
                if method == "trapezoidal_channel":
                    if entered_slope:
                        draft["inner_side_slope"] = _text(entered_slope)
                    else:
                        draft.pop("inner_side_slope", None)
        self._refresh_parameters()
        self._refresh_status()
        self.status_label.setText(f"已设置 {len(rows)} 个连接段，可核对参数后应用。")

    def _decide(self, rows, decision):
        rows = [r for r in rows if r >= 0 and self.candidates[r].get("status") != "covered"
                and (decision == "restore") == bool(self.candidates[r].get("omit_from_quantity"))]
        self._apply_rows(rows, decision)

    def _toggle_omission(self):
        row = self.table.currentRow()
        if row >= 0:
            self._decide([row], "restore" if self.candidates[row].get("omit_from_quantity") else "omit")

    def _reference_side(self, row, shape):
        return self._stored_settings(row).get("reference_sides", {}).get(shape)

    def _sides(self, row):
        if row not in self._neighbors:
            self._neighbors[row] = adjoining_connection_sections(self.inputs, self.candidates[row])
        return self._neighbors[row]

    @staticmethod
    def _supported(asset):
        return bool(asset and asset.get("section_type") in CONNECTION_SECTION_KINDS and
                    CONNECTION_SECTION_KINDS[asset["section_type"]] == asset.get("kind"))

    def _use_side(self, row, side):
        asset = self._sides(row).get(side)
        if not self._supported(asset):
            return
        shape = asset["section_type"]
        stored = self._stored_settings(row)
        stored.setdefault("reference_sides", {})[shape] = side
        stored.pop(shape, None)
        stored.pop("symmetric", None)
        self._section_defaults.pop((row, shape), None)
        self._form_defaults.pop((row, shape), None)
        choice = self._section_choices[row]
        choice.setCurrentIndex(choice.findData(shape))
        if shape == "circular_culvert":
            self.table.item(row, 6).setText(_text(self._defaults_for(row, shape).get("diameter_m")))
        self.table.item(row, 0).setCheckState(Qt.Checked)
        self._refresh_parameters()
        self._refresh_status()

    def _toggle_calculator(self, checked):
        row = self.table.currentRow()
        self._calculator_open[row, self._section_choices[row].currentData()] = checked
        self._refresh_parameters()

    def _toggle_symmetry(self, checked):
        row = self.table.currentRow()
        self._stored_settings(row)["symmetric"] = checked
        if checked:
            for key, value in self._shape_settings(row).items():
                if key.endswith("_left"):
                    self._shape_draft(row)[key[:-4] + "right"] = value
            self.table.item(row, 0).setCheckState(Qt.Checked)
        self._refresh_parameters()
        self._refresh_status()

    def _refresh_live(self):
        row = self.table.currentRow()
        valid = 0 <= row < len(self.candidates) and not self.table.isRowHidden(row)
        for control in (self.state_note, self.depth_label, self.calculator_toggle, self.omit_button):
            control.setVisible(valid)
        for card in self.side_cards.values():
            card.parentWidget().setVisible(valid)
        self.confirm_button.setVisible(valid and self.candidates[row].get("status") == "estimated"
                                       and not self.candidates[row].get("omit_from_quantity"))
        if not valid:
            self.symmetry.hide()
            return
        candidate = self.candidates[row]
        sides = self._sides(row)
        state = connection_state_label(candidate)
        active = self._can_select(candidate, row)
        self.calculator_toggle.setEnabled(active)
        self.omit_button.setEnabled(candidate.get("status") not in {"covered", "disabled", "excluded"})
        self.omit_button.setText("恢复计量" if candidate.get("omit_from_quantity") else "本次不计（另项计列）")
        note = state
        if state == "默认估算":
            shapes = [self._estimates[key].get("section_type") for key in candidate.get("estimated_asset_ids", ())
                      if key in self._estimates]
            categories = dict.fromkeys(confirmed_connection_category(shape) for shape in shapes if shape)
            destination = "、".join(categories) or "对应结构分类"
            note = f"当前单列于「连接段估算」，按当前估算转正后计入「{destination}」。"
        elif state == "不计":
            note = "本次不计 · 另项计列或无需计量"
        elif state == "待设置" and candidate.get("reasons"):
            note += "　" + "；".join(candidate["reasons"])
        self.state_note.setText(note)
        inverts = _source_inverts(candidate)
        if row in self._manual_rows:
            inverts.update(self._stored_settings(row).get("profile", {}))
        for i, (side, invert_key) in enumerate((("upstream", "start_invert"), ("downstream", "end_invert"))):
            asset = sides.get(side, {})
            self.side_cards[side].setText(side_description(candidate, i, asset, inverts.get(invert_key)))
            self.side_buttons[side].setEnabled(active and self._supported(asset))
        show_ground = self.terrain is not None
        if show_ground and row not in self._ground:
            self._ground[row] = midpoint_ground(self.terrain, candidate)
        self.depth_label.setText(span_description(candidate, inverts, show_ground=show_ground, ground=self._ground.get(row)))
        if active:
            self._update_field_badges(row)
        if self.inline and hasattr(self, "preview"):
            self._refresh_preview(row, active)

    def _update_field_badges(self, row):
        from .field_applicability import parameter_badge
        shape = self._section_choices[row].currentData()
        candidate = self.candidates[row]
        reference_id = self._defaults_for(row, shape).get("reference_asset_id")
        reference = next((a for a in self._sides(row).values() if a.get("asset_id") == reference_id), {})
        adopted = self._adopted(candidate)
        use_adopted = (candidate.get("status") in {"applied", "automatic"} and
                       adopted.get("section_type") == shape and not self._reference_side(row, shape))
        asset = adopted if use_adopted else reference
        section = asset.get("section") or {}
        edits = self._shape_draft(row)
        for key, (label, field) in self.fields.items():
            if field.isHidden():
                continue
            if not label.property("fieldTitle"):
                label.setProperty("fieldTitle", label.text())
            path = ("construction." if key in _COVER_FIELDS else "section.") + key
            source = (asset.get("parameter_sources") or {}).get(path)
            changed = key in edits or key in _INVERT_FIELDS and field.text() != _text(_source_inverts(candidate).get(key))
            if use_adopted and asset.get("parameter_source") == "user_confirmed" and key in section and not source:
                changed = True
            basis = {**asset, "parameter_sources": {path: "用户核定"}} if changed else asset
            hydraulic = (key in section and not source) or key in _INVERT_FIELDS
            badge, color = parameter_badge(basis, path, field.text(), hydraulic=hydraulic)
            title = label.property("fieldTitle")
            if self.symmetry.isChecked() and key.endswith("_left"):
                title = title.replace("左侧", "两侧").replace("左墙", "两墙")
            label.setText(title + " · " + badge)
            label.setStyleSheet(f"color:{color}")
            field.setAccessibleName(title)

    def _refresh_preview(self, row, active):
        shape = self._section_choices[row].currentData()
        if hasattr(self, "inline_shape"):
            self.inline_shape.setCurrentIndex(self.inline_shape.findData(shape))
        if not active:
            self.preview.show_message(connection_state_label(self.candidates[row]))
            return
        defaults = self._defaults_for(row, shape)
        section = dict(self._initial_section(row, shape))
        settings = self._shape_settings(row)
        for key in (*_SECTION_FIELDS.get(shape, ()), *_lining_fields(shape)):
            section[key] = _number(settings.get(key))
        if shape == "circular_culvert":
            outer = _number(self.table.item(row, 6).text())
            if outer:
                section["outer_diameter"] = outer
                if section.get("wall_thickness"):
                    section["inner_diameter"] = outer - 2 * section["wall_thickness"]
                elif not section.get("inner_diameter"):
                    section.update(nominal_diameter_m=outer, earthwork_envelope_only=True)
        construction = {**(defaults.get("construction") or {}), **{
            k: _number(settings[k]) for k in _COVER_FIELDS if _number(settings.get(k)) is not None},
            "target_mode": settings.get("target_mode")}
        references = []
        for side, title, color in (("upstream", "上游断面", "#338cb0"), ("downstream", "下游断面", "#9766aa")):
            asset = self._sides(row).get(side)
            if self.outlines.isChecked() and self._supported(asset):
                references.append((asset, title, color))
        self.preview.set_section_parameters({"kind": CONNECTION_SECTION_KINDS.get(shape), "section_type": shape,
                                             "section": section, "construction": construction}, reference_sections=references)

    def set_selected_circular(self):
        diameter = _number(self.batch_diameter.text())
        if diameter is None or diameter <= 0:
            self.status_label.setText("请填写大于零的明确设计直径，再批量设置所选连接段。")
            return
        rows = self.selected_rows()
        if not rows:
            self.status_label.setText("请先勾选需要设置的连接段。")
            return
        for row in rows:
            choice = self._section_choices[row]
            choice.setCurrentIndex(choice.findData("circular_culvert"))
            self.table.item(row, 6).setText(_text(diameter))
        self.status_label.setText(f"已将 {len(rows)} 个所选连接设为 D{_text(diameter)} 圆管涵；点击应用后参与算量。")

    def _enable_replacement(self):
        row = self.table.currentRow()
        if row < 0:
            return
        self._replacement_rows.add(row)
        self._enable_row(row)
        if not self._section_choices[row].currentData():
            shape = (self._adopted(self.candidates[row]).get("section_type")
                     or self._defaults_for(row).get("section_type")
                     or "circular_culvert")
            choice = self._section_choices[row]
            choice.setCurrentIndex(choice.findData(shape))
        self._refresh_details()

    def _enable_manual_profile(self):
        row = self.table.currentRow()
        if row < 0:
            return
        draft = self._stored_settings(row).setdefault("profile", {})
        for key, value in _source_inverts(self.candidates[row]).items():
            if _number(value) is not None:
                draft.setdefault(key, _text(value))
        self._manual_rows.add(row)
        self._enable_row(row)
        self._refresh_details()

    def _enable_row(self, row):
        candidate = self.candidates[row]
        can_select = self._can_select(candidate, row)
        check = self.table.item(row, 0)
        check.setFlags(check.flags() | Qt.ItemIsUserCheckable if can_select else check.flags() & ~Qt.ItemIsUserCheckable)
        self._section_choices[row].setEnabled(can_select)
        self._update_diameter_editability(row)
        if can_select:
            check.setCheckState(Qt.Checked)

    def _update_diameter_editability(self, row):
        item = self.table.item(row, 6)
        editable = self._can_select(self.candidates[row], row) and self._section_choices[row].currentData() == "circular_culvert"
        item.setFlags(item.flags() | Qt.ItemIsEditable if editable else item.flags() & ~Qt.ItemIsEditable)

    def _section_changed(self, row):
        if self._section_choices[row].currentData() == "circular_culvert" and not self.table.item(row, 6).text():
            self.table.item(row, 6).setText(_text(self._defaults_for(row, "circular_culvert").get("diameter_m")))
        self._update_diameter_editability(row)
        if self.table.currentRow() != row:
            self.table.selectRow(row)
        self._refresh_parameters()
        self._refresh_status()

    def _stored_settings(self, row):
        return self._row_settings.setdefault(row, {})

    def _defaults_for(self, row, shape=None):
        key = row, shape
        if key not in self._section_defaults:
            side = self._stored_settings(row).get("reference_sides", {}).get(shape)
            self._section_defaults[key] = transition_section_defaults(self.inputs, self.candidates[row], shape, reference_side=side)
        return self._section_defaults[key]

    def _initial_section(self, row, shape):
        suggested = self._defaults_for(row, shape)
        candidate = self.candidates[row]
        adopted = self._adopted(candidate)
        section = suggested.get("section") or {}
        if shape == adopted.get("section_type") and not self._reference_side(row, shape):
            adopted_section = {key: value for key, value in (adopted.get("section") or {}).items() if value is not None}
            if (candidate.get("status") == "estimated" and suggested.get("reference_asset_id")
                    and adopted.get("parameter_source") != "user_confirmed"
                    and not any(adopted.get(key) for key in ("drawing_user_overrides", "section_scheme_user_overrides"))):
                return {**adopted_section, **section}
            section = {**section, **adopted_section}
        return section

    def _channel_defaults(self, row, shape, section):
        candidate = self.candidates[row]
        values = {"flow": _number(candidate.get("design_flow")), **(candidate.get("channel_inputs") or {})}
        if shape in _RECTANGULAR_SECTIONS and (_number(section.get("inner_width")) or 0.) > 0.:
            values["bottom_width"] = section["inner_width"]
        return values

    def _default_shape_settings(self, row, shape):
        from 土石方计算.services.construction_defaults import apply_assumed_construction

        suggested = self._defaults_for(row, shape)
        section = deepcopy(self._initial_section(row, shape))
        construction = dict(suggested.get("construction") or {})
        adopted = self._adopted(self.candidates[row])
        if shape == adopted.get("section_type"):
            construction.update(adopted.get("construction") or {})

        if shape in _RECTANGULAR_SECTIONS:
            missing = [key for key in ("inner_width", "inner_height") if (_number(section.get(key)) or 0.) <= 0.]
            if missing:
                dimensions = self.calculator.suggest_dimensions(self._channel_defaults(row, shape, section))
                if dimensions:
                    for key, value in zip(("inner_width", "inner_height"), dimensions):
                        if key in missing:
                            section[key] = value

        # Opening a form previews the same construction defaults used on apply.
        # A known outside diameter alone does not determine a circular wall.
        if shape in _SECTION_FIELDS:
            asset = {"asset_id": "connection-form", "kind": suggested["kind"], "section_type": shape,
                     "section": section, "construction": construction}
            apply_assumed_construction({"networks": [{"assets": [asset]}]})
            if shape == "u_channel" and section.get("u_bottom_thickness") is None:
                section["u_bottom_thickness"] = section.get("base_thickness")
        elif shape == "circular_culvert" and _number(section.get("wall_thickness")) is None:
            inner, outer = (_number(section.get(key)) for key in ("inner_diameter", "outer_diameter"))
            lining = _number(section.get("lining_thickness")) or 0.
            if not section.get("earthwork_envelope_only") and inner is not None and outer is not None:
                thickness = (outer - inner) / 2. - lining
                if inner > 0. and thickness > 0.:
                    section["wall_thickness"] = thickness

        values = {key: _text(section.get(key, _DIMENSIONS[key][1])) for key in _SECTION_FIELDS.get(shape, ())}
        values.update({key: _text(section.get(key, section.get("wall_thickness") if key in _SIDE_FIELDS else None))
                       for key in _lining_fields(shape)})
        if shape == "circular_culvert" and (wall := _number(section.get("wall_thickness"))) is not None:
            values["wall_thickness"] = _text(wall)
        values.update({key: _text(construction.get(key, default)) for key, (_, default) in _COVER_FIELDS.items()})
        target = construction.get("target_mode")
        values["target_mode"] = "cover_above_terrain" if target in {"cover_above_terrain", "finished_profile"} else "restore_terrain"
        return values

    def _shape_draft(self, row):
        shape = self._section_choices[row].currentData()
        return self._stored_settings(row).setdefault(shape, {})

    def _shape_settings(self, row):
        shape = self._section_choices[row].currentData()
        key = row, shape
        if key not in self._form_defaults:
            self._form_defaults[key] = self._default_shape_settings(row, shape)
        return {**self._form_defaults[key], **self._shape_draft(row)}

    def _change_outer_diameter(self, text):
        row = self.table.currentRow()
        if row >= 0:
            self.table.item(row, 6).setText(text)
            self.table.item(row, 0).setCheckState(Qt.Checked)

    def _change_parameter(self, key, value):
        row = self.table.currentRow()
        if row < 0:
            return
        if key in _INVERT_FIELDS:
            self._stored_settings(row).setdefault("profile", {})[key] = value
        else:
            self._shape_draft(row)[key] = value
            if key.endswith("_left") and self.symmetry.isChecked():
                self._shape_draft(row)[key[:-4] + "right"] = value
        self.table.item(row, 0).setCheckState(Qt.Checked)
        self._refresh_status()

    def _change_target(self, *_):
        row = self.table.currentRow()
        if row < 0:
            return
        settings = self._shape_draft(row)
        settings["target_mode"] = self.target_mode.currentData()
        settings["target_changed"] = True
        self.table.item(row, 0).setCheckState(Qt.Checked)
        self._refresh_status()
        self._refresh_parameters()

    def _refresh_parameters(self):
        self.calculator.hide()
        for label, field in (*self.fields.values(), (self.target_label, self.target_mode)):
            self.parameter_layout.removeWidget(label)
            self.parameter_layout.removeWidget(field)
            label.hide()
            field.hide()
        row = self.table.currentRow()
        if row < 0 or self.table.isRowHidden(row):
            self.manual_profile_button.setEnabled(False)
            self.edit_existing_button.setEnabled(False)
            self.apply_current_button.setEnabled(False)
            self.manual_profile_button.hide()
            self.parameters.hide()
            return
        candidate = self.candidates[row]
        self.edit_existing_button.setEnabled(
            candidate.get("status") in _REPLACEABLE_STATUSES and row not in self._replacement_rows)
        profile = candidate.get("adopted_profile") or candidate.get("profile")
        self.manual_profile_button.setVisible(bool(profile) and bool(candidate.get("plan_alignment")) and row not in self._manual_rows)
        self.manual_profile_button.setText("调整已有起终桩高程")
        self.manual_profile_button.setEnabled(
            bool(candidate.get("plan_alignment")) and row not in self._manual_rows
            and (not self._closed_candidate(candidate) or row in self._replacement_rows))
        shape = self._section_choices[row].currentData()
        active = self._can_select(candidate, row)
        self.apply_current_button.setEnabled(active)
        if not active:
            self.parameters.hide()
            return
        settings = self._shape_settings(row)
        fields = [*_SECTION_FIELDS.get(shape, ()), *_lining_fields(shape)]
        if shape == "circular_culvert":
            fields.insert(0, "outer_diameter")
        defaults = self._defaults_for(row, shape)
        reference = defaults.get("reference_name")
        neighbors = self._sides(row)
        origin = next((label for side, label in (("upstream", "上游"), ("downstream", "下游"))
                       if neighbors.get(side, {}).get("asset_id") and
                       neighbors[side]["asset_id"] == defaults.get("reference_asset_id")), "")
        self.parameters.setTitle(f"当前连接参数 · 参考{origin} {reference}" if reference else "当前连接参数")
        if shape == self._adopted(candidate).get("section_type") and not self._reference_side(row, shape):
            confirmed_side = candidate.get("adopted_reference_side")
            origin = {"upstream": " · 沿用上游", "downstream": " · 沿用下游"}.get(confirmed_side, "")
            if candidate.get("status") in {"automatic", "applied"}:
                self.parameters.setTitle("已采用连接参数" + origin)
        section = self._initial_section(row, shape)
        required = _SECTION_FIELDS.get(shape, ())
        has_dimensions = (bool(_number(defaults.get("diameter_m")) or section.get("outer_diameter"))
                          if shape == "circular_culvert" else
                          bool(required) and all(_number(section.get(key, _DIMENSIONS[key][1])) is not None
                                                 for key in required))
        open_calculator = self._calculator_open.get((row, shape), not has_dimensions and not self.inline)
        self.calculator_toggle.setChecked(open_calculator)
        if open_calculator:
            slot = row, shape
            if self._calculator_row != slot:
                self._save_calculator_values()
                self._calculator_row = slot
                self.calculator.set_values(self._stored_settings(row).get("calculator", {}),
                                           defaults=self._channel_defaults(row, shape, section))
            rectangular = shape in _RECTANGULAR_SECTIONS
            self.calculator.apply_button.setText("采用净宽和净高" if rectangular else "采用为矩形明渠")
            self.calculator.show()
        if shape in _CLOSED_SECTIONS:
            fields += ["target_mode"]
            if settings["target_mode"] == "cover_above_terrain":
                fields.extend(_COVER_FIELDS)
        if row in self._manual_rows:
            fields.extend(_INVERT_FIELDS)
        self.parameters.setVisible(bool(fields))
        pairs = [(key, key[:-4] + "right") for key in fields if key.endswith("_left") and key[:-4] + "right" in fields]
        symmetric = self._stored_settings(row).get("symmetric", all(settings.get(a) == settings.get(b) for a, b in pairs))
        self.symmetry.setVisible(bool(pairs))
        self.symmetry.setChecked(symmetric)
        if symmetric:
            fields = [key for key in fields if key not in {b for a, b in pairs}]
        for index, key in enumerate(fields):
            if key == "target_mode":
                label, field = self.target_label, self.target_mode
                with QSignalBlocker(field):
                    field.setCurrentIndex(field.findData(settings[key]))
            else:
                label, field = self.fields[key]
                values = self._stored_settings(row).get("profile", {}) if key in _INVERT_FIELDS else settings
                with QSignalBlocker(field):
                    field.setText(self.table.item(row, 6).text() if key == "outer_diameter" else str(values.get(key, "")))
            columns = 1 if self.inline else 3
            grid_row, column = divmod(index, columns)
            self.parameter_layout.addWidget(label, grid_row, column * 2)
            self.parameter_layout.addWidget(field, grid_row, column * 2 + 1)
            label.show()
            field.show()

    def _save_calculator_values(self):
        if self._calculator_row is not None:
            self._stored_settings(self._calculator_row[0])["calculator"] = self.calculator.values()

    def _use_channel_dimensions(self, width, height):
        row = self.table.currentRow()
        if row < 0 or not self._can_select(self.candidates[row], row):
            return
        choice = self._section_choices[row]
        if choice.currentData() not in _RECTANGULAR_SECTIONS:
            choice.setCurrentIndex(choice.findData("rectangular_channel"))
        settings = self._shape_draft(row)
        settings.update(inner_width=f"{width:.12g}", inner_height=f"{height:.12g}")
        self._refresh_parameters()
        self._refresh_status()

    def _override_for(self, row):
        candidate = self.candidates[row]
        shape = self._section_choices[row].currentData()
        override = {"section_type": shape}
        settings = self._shape_settings(row)
        edits = self._shape_draft(row)
        adopted = self._adopted(candidate)
        side = self._reference_side(row, shape)
        if side:
            override["reference_side"] = side
        same_shape = shape == adopted.get("section_type")
        existing_section = deepcopy(self._initial_section(row, shape))
        existing_construction = deepcopy(adopted.get("construction") or {}) if same_shape else {}
        lining = {}
        for key in _lining_fields(shape):
            text = settings.get(key, "").strip()
            if text:
                value = _number(text)
                if value is None or value < 0. or shape in _CLOSED_SECTIONS and value == 0.:
                    condition = "大于零" if shape in _CLOSED_SECTIONS else "大于等于零"
                    raise ValueError(f"{_LINING_LABELS[key]}须{condition}")
                if key in edits:
                    lining[key] = value
        if shape == "circular_culvert":
            diameter = _number(self.table.item(row, 6).text())
            if diameter is None or diameter <= 0:
                raise ValueError("请填写大于零的明确圆管涵直径")
            prior_section = existing_section or self._initial_section(row, shape)
            prior_diameter = (prior_section.get("outer_diameter") or prior_section.get("nominal_diameter_m")
                              or self._defaults_for(row, shape).get("diameter_m"))
            wall = lining.get("wall_thickness")
            same_diameter = prior_diameter is not None and abs(float(prior_diameter) - diameter) <= 1e-6
            if wall is not None and (not same_diameter or _text(wall) != _text(prior_section.get("wall_thickness"))):
                if diameter <= 2. * wall:
                    raise ValueError("圆涵外径须大于两倍壁厚")
                override["section"] = {"outer_diameter": diameter, "inner_diameter": diameter - 2. * wall,
                                       "wall_thickness": wall}
            elif same_diameter and prior_section:
                override["section"] = deepcopy(prior_section)
            else:
                override["diameter_m"] = diameter
        elif shape in _SECTION_FIELDS:
            section = existing_section
            for key in _SECTION_FIELDS[shape]:
                number = _number(settings.get(key))
                allow_zero = key.endswith("_slope") or key in {"u_side_angle_degrees", "compound_bench_width", "wall_height"}
                if number is None or number < 0 or (number == 0 and not allow_zero):
                    raise ValueError("请填写" + _DIMENSIONS[key][0])
                if key in edits or _number(section.get(key)) is None or _text(section[key]) != settings[key]:
                    section[key] = number
            override["section"] = {**section, **lining}
        elif not shape or shape != (candidate.get("suggested_section") or {}).get("section_type"):
            raise ValueError("请选择连接断面")
        if existing_construction:
            override["construction"] = existing_construction
        if shape in _CLOSED_SECTIONS:
            target = settings["target_mode"]
            if target == "cover_above_terrain":
                construction = {**existing_construction, "target_mode": target}
                for key in _COVER_FIELDS:
                    number = _number(settings.get(key))
                    if number is None or number < 0:
                        raise ValueError("请填写" + _COVER_FIELDS[key][0])
                    construction[key] = number
                for side in ("left", "right"):
                    slope = "bank_slope_" + side
                    if construction[slope] != existing_construction.get(slope):
                        construction.pop("bank_stages_" + side, None)
                override["construction"] = construction
            elif shape != "circular_culvert" or settings.get("target_changed") or existing_construction:
                override["construction"] = {**existing_construction, "target_mode": target}
        if row in self._manual_rows:
            values = self._stored_settings(row).get("profile") or {}
            source_inverts = _source_inverts(candidate)
            endpoints = []
            for key, station in (("start_invert", "station_start"), ("end_invert", "station_end")):
                elevation = _number(values.get(key))
                if elevation is None:
                    raise ValueError("请填写" + _INVERT_FIELDS[key][0])
                if _text(source_inverts.get(key)) == values[key]:
                    elevation = _number(source_inverts[key])
                endpoints.append({"station": candidate[station], "elevation": elevation})
            profile = candidate.get("adopted_profile") or candidate.get("profile") or {}
            points = [endpoints[0], *(profile.get("points") or [])[1:-1], endpoints[-1]]
            override["profile"] = {"reference": "inner_invert", "points": points, "basis": "用户填写起终桩净内底"}
        if row in self._replacement_rows:
            override["replace_existing"] = True
            if same_shape and not side and candidate.get("adopted_reference_side") in self._sides(row):
                override["reference_side"] = candidate["adopted_reference_side"]
            if "profile" not in override:
                profile = adopted.get("connection_profile_override")
                if not profile and not candidate.get("profile"):
                    profile = candidate.get("adopted_profile")
                if profile:
                    override["profile"] = deepcopy(profile)
        return override

    def _refresh_status(self, *_):
        if not hasattr(self, "apply_button"):
            return
        checked = sum(not self.table.isRowHidden(r) and bool(self.table.item(r, 0).flags() & Qt.ItemIsUserCheckable)
                      and self.table.item(r, 0).checkState() == Qt.Checked
                      for r in range(len(self.candidates)))
        omitted = sum(connection_state_label(c) == "不计" for c in self.candidates)
        applied = sum(self._closed_candidate(item) for item in self.candidates) - omitted
        missing = sum(not self._closed_candidate(item) and not self._can_select(item, row)
                      for row, item in enumerate(self.candidates))
        self.summary_label.setText(f"检测到 {len(self.candidates)} 个连接段，已采用、估算或覆盖 {applied} 个，"
                                   f"不计 {omitted} 个，当前勾选 {checked} 个，源高程待明确 {missing} 个。")
        self.apply_button.setEnabled(bool(self.selected_rows()) and self.batch_kind.currentData() not in {"omit", "restore"})
        # The source candidate status describes detection, whereas this column
        # must describe the user's current staged configuration. Keep original
        # warnings in the source detail rather than showing them as unfilled D.
        with QSignalBlocker(self.table):
            for row, candidate in enumerate(self.candidates):
                if not self._can_select(candidate, row):
                    continue
                if row in self._replacement_rows and self.table.item(row, 0).checkState() != Qt.Checked:
                    self.table.item(row, 7).setText(_STATUS_LABELS.get(candidate.get("status"), "已采用"))
                    continue
                try:
                    self._override_for(row)
                    status = ("已设置，待应用" if self.table.item(row, 0).checkState() == Qt.Checked
                              else "已设置，未勾选")
                except ValueError as error:
                    status = "参数待明确 · " + str(error)
                item = self.table.item(row, 7)
                item.setText(status)
                reasons = "；".join(candidate.get("reasons") or [])
                item.setToolTip(status + ("\n源资料提示：" + reasons if reasons else ""))
        self._refresh_draft_label()
        self._refresh_live()
        if self._default_draft is not None:
            self.draft_changed.emit()

    def _refresh_draft_label(self):
        self.draft_label.setVisible(self._has_draft())

    def _refresh_details(self):
        lines = []
        for row, candidate in enumerate(self.candidates):
            if self.focus_id and self.focus_id != candidate.get("candidate_id"):
                continue
            if not self._closed_candidate(candidate) and (candidate.get("reasons") or not self._can_select(candidate, row)):
                reasons = "；".join(candidate.get("reasons") or []) or "缺少可靠源高程，待补设计资料。"
                lines.append(f"源资料提示｜{candidate.get('name') or candidate.get('candidate_id')}：{reasons}")
        selected = self.table.currentRow()
        if 0 <= selected < len(self.candidates):
            candidate = self.candidates[selected]
            profile = candidate.get("adopted_profile") or candidate.get("profile") or {}
            lines.append("\n当前连接：" + str(candidate.get("name") or candidate.get("candidate_id")))
            nodes = "、".join(str(item) for item in candidate.get("source_node_ids") or [] if item is not None)
            provenance = ["源节点：" + (nodes or "未提供"), "高程依据：" + str(profile.get("basis") or "待补")]
            lines.extend(provenance)
            if self.inline:
                self.source_note.setText("\n".join(provenance))
            if candidate.get("status") == "estimated":
                for key in candidate.get("estimated_asset_ids", []):
                    estimate = self._estimates.get(key)
                    if estimate:
                        note = connection_estimate_note(estimate)
                        if note:
                            lines.append("估算依据：" + note)
            else:
                lines.append("施工构造应用后可在“断面与施工”查看。")
        self.details.setPlainText("\n".join(lines))
        self.state_note.setToolTip(self.details.toPlainText())
        self._refresh_parameters()
        self._refresh_live()

    def draft_state(self):
        if self._discarded and not self.focus_id:
            return None
        settings = deepcopy(self._row_settings)
        if self._calculator_row is not None:
            settings.setdefault(self._calculator_row[0], {})["calculator"] = self.calculator.values()
        basis = (_candidate_basis(self.updated_inputs.get("transition_candidates", ()))
                 if self.updated_inputs is not None else self._basis)
        return {"version": 1, "wall_thickness_unit": "m", "basis": basis,
                "batch_kind": self._saved_batch_kind if self.focus_id else self.batch_kind.currentData(),
                "batch_diameter": self.batch_diameter.text(), "batch_height": self.batch_height.text(),
                "batch_slope": self.batch_slope.text(),
                "rows": {str(candidate.get("candidate_id")): {
                    "selected": self.table.item(row, 0).checkState() == Qt.Checked,
                    "section_type": self._section_choices[row].currentData(),
                    "diameter": self.table.item(row, 6).text(),
                    "settings": {key: value for key, value in settings.get(row, {}).items() if value},
                    "replace_existing": row in self._replacement_rows,
                    "manual_profile": row in self._manual_rows,
                } for row, candidate in enumerate(self.candidates) if row not in self._applied_rows
                    and not (self._discarded and candidate.get("candidate_id") == self.focus_id)},
                **({"unmatched_prior": deepcopy(self._unmatched_draft)} if self._unmatched_draft else {})}

    def pending_state(self):
        state = self.draft_state()
        if not state or not self._default_draft:
            return state
        defaults = self._default_draft["rows"]
        state["rows"] = {key: value for key, value in state["rows"].items() if value != defaults.get(key)}
        state["rows"].update(self._other_drafts)
        batch_changed = any(state[key] != self._default_draft[key]
                            for key in ("batch_diameter", "batch_height", "batch_slope"))
        if state["rows"] or state.get("unmatched_prior") or (batch_changed and not self._applied_rows):
            return state
        return None

    def restore_draft_state(self, state):
        if not state:
            return True
        if state.get("basis") != self._basis:
            self._unmatched_draft = deepcopy(state)
            self.status_label.setText("设计来源已变化，原连接段草稿仍保留；本次显示新检测结果，请重新核对。")
            return False
        self._saved_batch_kind = state.get("batch_kind", "adjacent")
        if not self.focus_id:
            self.batch_kind.setCurrentIndex(max(0, self.batch_kind.findData(self._saved_batch_kind)))
        for row, candidate in enumerate(self.candidates):
            saved = (state.get("rows") or {}).get(str(candidate.get("candidate_id")))
            if not saved:
                continue
            if saved.get("replace_existing") and candidate.get("status") in _REPLACEABLE_STATUSES:
                self._replacement_rows.add(row)
            if saved.get("manual_profile") and candidate.get("plan_alignment"):
                self._manual_rows.add(row)
            if not self._can_select(candidate, row):
                check = self.table.item(row, 0)
                if not self.focus_id and self._saved_batch_kind in {"omit", "restore"} and check.flags() & Qt.ItemIsUserCheckable:
                    check.setCheckState(Qt.Checked if saved.get("selected") else Qt.Unchecked)
                continue
            self._row_settings[row] = deepcopy(saved.get("settings") or {})
            for shape in self._row_settings[row].get("reference_sides", {}):
                self._section_defaults.pop((row, shape), None)
                self._form_defaults.pop((row, shape), None)
            culvert = self._row_settings[row].get("circular_culvert") or {}
            if state.get("wall_thickness_unit", "m") == "mm" and (wall := _number(culvert.get("wall_thickness"))) is not None:
                culvert["wall_thickness"] = _text(wall / 1000)
            self._enable_row(row)
            self.table.item(row, 0).setCheckState(Qt.Checked if saved.get("selected") else Qt.Unchecked)
            self.table.item(row, 6).setText(str(saved.get("diameter", "")))
            choice = self._section_choices[row]
            index = choice.findData(saved.get("section_type"))
            if index >= 0:
                choice.setCurrentIndex(index)
        self.batch_diameter.setText(str(state.get("batch_diameter", "")))
        self.batch_height.setText(str(state.get("batch_height", "")))
        self.batch_slope.setText(str(state.get("batch_slope", "")))
        if not self.focus_id:
            self._batch_fields()
        self._unmatched_draft = deepcopy(state.get("unmatched_prior"))
        return True

    def _apply_current(self):
        row = self.table.currentRow()
        if row >= 0 and self._can_select(self.candidates[row], row):
            self._apply_rows([row])

    def apply(self):
        self._apply_rows(self.selected_rows())

    def _apply_rows(self, rows, decision=None):
        from 土石方计算.services.transition_connections import apply_transition_candidates

        if not rows:
            self.status_label.setText("请勾选至少一个资料完整的连接段。")
            return
        overrides = {}
        for row in rows:
            candidate = self.candidates[row]
            try:
                overrides[candidate["candidate_id"]] = {"decision": decision} if decision else self._override_for(row)
            except ValueError as error:
                self.table.selectRow(row)
                self.status_label.setText(f"{candidate.get('name') or candidate.get('candidate_id')}：{error}。")
                return
        current = self.current_inputs()
        if current is None:
            return
        try:
            updated, report = apply_transition_candidates(
                current, [self.candidates[row]["candidate_id"] for row in rows],
                confirmed=True, overrides=overrides)
        except (ValueError, TypeError, KeyError) as exc:
            self.status_label.setText("连接段未应用：" + str(exc))
            return
        self.report = report
        if not report.get("valid"):
            failures = report.get("failures") or []
            self.status_label.setText("连接段未应用：" + "；".join(str(item.get("message") or item) for item in failures))
            return
        self.updated_inputs = updated
        if decision and not self.focus_id and not self.inline:
            self._refresh_decided_rows(updated, rows)
            self.decision_applied.emit(updated)
            action = {"omit": "已标记为本次不计", "restore": "已恢复计量", "confirm_estimate": "已按当前估算转正"}[decision]
            self.status_label.setText(f"{len(rows)} 个连接段{action}。")
            return
        self._applied_rows.update(rows)
        self.accept()

    def _refresh_decided_rows(self, updated, rows):
        self.inputs = updated
        self.candidates = updated["transition_candidates"]
        self._basis = _candidate_basis(self.candidates)
        self._index_connection_assets()
        self._section_defaults.clear()
        self._form_defaults.clear()
        self._neighbors.clear()
        if self._calculator_row and self._calculator_row[0] in rows:
            self._calculator_row = None
        with QSignalBlocker(self.table):
            for row in rows:
                candidate = self.candidates[row]
                self._reset_row_settings(row, candidate)
                self._populate_row(row, candidate)
            self._batch_fields()
        self._filter_rows(self.filters.checkedButton().text())
        fresh_rows = self.draft_state()["rows"]
        for row in rows:
            key = self.candidates[row]["candidate_id"]
            self._default_draft["rows"][key] = fresh_rows[key]
        self._refresh_draft_label()
