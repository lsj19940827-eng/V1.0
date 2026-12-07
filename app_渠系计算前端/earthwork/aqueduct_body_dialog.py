"""施工图渡槽的净空复核、构造尺寸和逐跨工程量。"""
from copy import deepcopy
from itertools import groupby
import math
import re

from PySide6.QtCore import QEvent, Qt, QTimer
from calc_渠系计算算法内核.velocity_limits import UNLIMITED_VELOCITY
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QDialog, QDialogButtonBox,
    QFormLayout, QGraphicsOpacityEffect, QGroupBox, QHBoxLayout, QHeaderView,
    QLabel, QLineEdit, QMenu, QPushButton, QScrollArea, QSplitter,
    QTableWidget, QTableWidgetItem, QToolButton, QVBoxLayout, QWidget,
)

from 土石方计算.services.aqueduct_body import (
    BODY_TEMPLATES, RECT_TEMPLATE, body_parameters, body_section_outline, format_body_spans, rect_source_dimensions,
)
from 土石方计算.services.aqueduct_body_presets import (
    PRESET_SCOPES, adopted_preset_metadata, builtin_presets, commit_local_preset_changes,
    list_local_presets, make_preset, normalized_preset, preset_reference_span, preset_summary,
    reference_spans, update_preset_list,
)
from 土石方计算.services.aqueduct_body_hydraulics import (
    aqueduct_hydraulic_inputs, aqueduct_hydraulic_status, calculate_aqueduct_hydraulics,
    effective_tie_rod_height,
)
from 土石方计算.services.aqueduct_body_takeoff import body_waterstop_stations, preview_body_range, validate_body_components
from 土石方计算.services.section_scheme_bindings import format_station
from .aqueduct_body_view import AqueductBodyView, BodySpanNavigator
from .aqueduct_widgets import CollapsibleSection, order_dialog_actions
from .aqueduct_body_preset_dialogs import (
    ManageBodyPresetsDialog, PresetChoiceDelegate, SaveBodyPresetDialog, SCOPE_ROLE, SUMMARY_ROLE,
)
from .theme import WORKBENCH_STYLE, set_role, set_state


_HYDRO_FIELDS = (("Q", "设计流量 Q（m³/s）"), ("n", "糙率 n"), ("slope_inv", "水力坡降 1/N"))
_BEAM = (("Wing", "顶梁外挑总宽"), ("LipH1", "顶梁直边高"), ("LipH2", "顶梁斜边高"),
         ("WalkIn", "人行板内挑宽"), ("WalkT", "人行板厚"))
_RIB = (("EndT", "端肋顺水厚"), ("EndH1", "上直段高"), ("EndH2", "下斜段高"),
        ("EndBottom", "肋底总宽"), ("EndCenter", "肋底中段宽"),
        ("EndChamfer", "底部倒角宽"), ("EndStep", "底部台阶高"))
_HAUNCH = (("HaunchL", "加腋顺水长"), ("HaunchT", "加腋新增厚"))


def _span_lengths(text):
    values = []
    text = re.sub(r"\s*([×xX*])\s*", r"\1", text)
    for term in re.split(r"[,，、;+；＋\s]+", text.strip()):
        if not term:
            continue
        parts = re.split(r"[×xX*]", term)
        try:
            length = float(parts[0])
            count = int(parts[1]) if len(parts) == 2 else 1
        except ValueError:
            raise ValueError("跨长请按 15×3 + 12 的格式输入") from None
        if len(parts) > 2 or not math.isfinite(length) or length <= 0 or not 1 <= count <= 10000-len(values):
            raise ValueError("逐跨长度和跨数须为正，最多可输入 10000 跨")
        values.extend([length]*count)
    if not values:
        raise ValueError("请输入实际跨长，或按参考跨度生成布跨")
    return values



def _template_for(radius, flow, span, *, trial=False):
    def distance(code):
        template = BODY_TEMPLATES[code]
        if radius:
            size = abs(template["radius"] - float(radius))
        elif flow:
            size = abs(template["design_flow"] - float(flow))
        else:
            size = 0.
        reference = template["span"]
        count = max(1, round(span / reference)) if trial else 1
        return bool(radius and template["radius"] < float(radius) - 1e-9), size, abs(span - count * reference)
    return min((code for code in BODY_TEMPLATES if code != RECT_TEMPLATE), key=distance)


def _note(role="muted"):
    label = QLabel()
    label.setWordWrap(True)
    return set_role(label, role)


def _form(widget):
    form = QFormLayout(widget)
    form.setContentsMargins(6, 4, 6, 5)
    form.setSpacing(5)
    form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
    return form


def _row(form, text, field):
    label = QLabel(text)
    label.setMinimumWidth(128)
    label.setBuddy(field)
    form.addRow(label, field)


def _columns(fields):
    row = QHBoxLayout()
    row.setSpacing(8)
    for caption, edit in fields:
        column = QVBoxLayout()
        column.setSpacing(2)
        label = QLabel(caption)
        label.setBuddy(edit)
        column.addWidget(label)
        column.addWidget(edit)
        row.addLayout(column, 1)
    return row


def _button(text, slot):
    button = QPushButton(text)
    button.setAutoDefault(False)
    button.clicked.connect(slot)
    return button


def _span_measure(value, *, signed=False):
    text = (f"{value:+.3f}" if signed else f"{value:.3f}").rstrip("0")
    return text + "0" if text.endswith(".") else text


class _SpanQuantityTable(QTableWidget):
    """Keep the displayed precision of each quantity when the preview gets narrower."""

    def __init__(self):
        self._content_widths = []
        super().__init__(0, 7)
        self.setObjectName("aqueductSpanTable")
        self.setWordWrap(False)
        self.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel)
        header = self.horizontalHeader()
        header.setObjectName("aqueductSpanHeader")
        header.setHighlightSections(False)
        header.setSectionResizeMode(QHeaderView.Fixed)
        header.setResizeContentsPrecision(-1)

    def measure_columns(self):
        header = self.horizontalHeader()
        self._content_widths = [
            max(header.sectionSizeHint(i), self.sizeHintForColumn(i))
            for i in range(self.columnCount())
        ]
        # Reserve the vertical scrollbar gutter so adding spans doesn't hide the total.
        needed = sum(self._content_widths) + 2*self.frameWidth() + self.verticalScrollBar().sizeHint().width()
        self.setMinimumWidth(min(needed, self.window().minimumWidth() // 2))
        self._fit_columns()

    def _fit_columns(self):
        if not self._content_widths:
            return
        # Keep the span number compact; share spare space among the six measurement columns.
        extra = max(0, self.viewport().width() - sum(self._content_widths))
        share, remainder = divmod(extra, len(self._content_widths) - 1)
        for i, minimum in enumerate(self._content_widths):
            width = minimum if i == 0 else minimum + share + int(i <= remainder)
            if self.columnWidth(i) != width:
                self.setColumnWidth(i, width)

    def viewportEvent(self, event):
        handled = super().viewportEvent(event)
        if event.type() == QEvent.Resize:
            self._fit_columns()
        return handled

    def changeEvent(self, event):
        super().changeEvent(event)
        if self._content_widths and event.type() in (QEvent.FontChange, QEvent.ApplicationFontChange, QEvent.StyleChange):
            self.measure_columns()

    def showEvent(self, event):
        super().showEvent(event)
        self.measure_columns()


class AqueductBodyDialog(QDialog):
    def __init__(self, asset, *, station_prefix="K", project_presets=None, parent=None):
        super().__init__(parent)
        self.asset = deepcopy(asset)
        self.saved = deepcopy(asset.get("section", {}).get("aqueduct_body") or {})
        self.rectangular = asset.get("section_type") == "aqueduct_rectangular"
        self.net_key = "B" if self.rectangular else "R"
        self.height_label = "净高" if self.rectangular else "直段高"
        self.project_presets = deepcopy(project_presets or [])
        self._catalog_errors = []
        self._catalogs = {"builtin": builtin_presets(), "project": [], "local": []}
        for record in self.project_presets:
            try:
                self._catalogs["project"].append(normalized_preset(record, "project"))
            except ValueError as exc:
                self._catalog_errors.append(str(exc))
        self._local_catalog_error = None
        try:
            self._catalogs["local"] = list_local_presets()
        except (ValueError, OSError) as exc:
            self._local_catalog_error = str(exc)
            self._catalog_errors.append(str(exc))
        self._initial_local = deepcopy(self._catalogs["local"])
        self._detached_preset = None
        offset = float(asset.get("station_offset", 0.))
        self.start = self.saved.get("station_start", asset["station_start"] - offset)
        self.end = self.saved.get("station_end", asset["station_end"] - offset)
        self.source_start = self.start - float(self.saved.get("inlet_inset_m", 0))
        self.source_end = self.end + float(self.saved.get("outlet_inset_m", 0))
        self.is_slice = (abs(self.source_start + offset - asset["station_start"]) > 1e-6
                         or abs(self.source_end + offset - asset["station_end"]) > 1e-6)
        self.prefix = station_prefix
        self._hydro_source = aqueduct_hydraulic_inputs(asset)
        self._hydro_result = self._hydro_key = self._result = self._config = None
        self._hydro_error = ""
        self._loading = True
        self.edits, self.switches, self.hydro_edits = {}, {}, {}
        self._fold_for, self._field_keys = {}, {}
        self._rib_rows = []
        self._last_dimension = None
        self._folds = {}
        self._suggested_template = None
        self._changed_dimensions = set()
        self._changed_tie_layout = False

        self.setWindowTitle(("矩形" if self.rectangular else "U 形") + "渡槽槽身尺寸与布跨")
        self.setMinimumSize(800, 560)
        screen = parent.screen() if parent else self.screen()
        if screen is not None:
            area = screen.availableGeometry()
            self.resize(min(1180, area.width() - 32), min(820, area.height() - 70))
        else:
            self.resize(1180, 820)
        self.setStyleSheet(WORKBENCH_STYLE)
        root = QVBoxLayout(self)
        title = set_role(QLabel(asset.get("name") or "渡槽"), "objectTitle")
        extent = (f"{format_station(self.source_start + offset, self.prefix, fixed_precision=True)} ～ "
                  f"{format_station(self.source_end + offset, self.prefix, fixed_precision=True)}　全长 {_span_measure(self.source_end-self.source_start)} m")
        if self.is_slice:
            extent += (f"　当前计量 {format_station(asset['station_start'], self.prefix, fixed_precision=True)} ～ "
                       f"{format_station(asset['station_end'], self.prefix, fixed_precision=True)}")
        header = QHBoxLayout()
        header.addWidget(title)
        header.addWidget(set_role(QLabel(extent), "muted"), 1)
        root.addLayout(header)
        splitter = QSplitter(Qt.Horizontal)
        root.addWidget(splitter, 1)
        self.scroll = set_role(QScrollArea(), "editorScroll")
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        left = QWidget()
        self.flow = QVBoxLayout(left)
        self.flow.setContentsMargins(4, 0, 6, 4)
        self.flow.setSpacing(4)
        self.scroll.setWidget(left)
        splitter.addWidget(self.scroll)
        self._make_hydraulic_fields()
        self._make_structure_fields()
        self._make_tie_fields()
        self._make_detail_fields()
        self.flow.addStretch()
        self._make_preview(splitter)
        splitter.setCollapsible(0, False)
        splitter.setCollapsible(1, False)
        splitter.setSizes([420, 740])
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)

        self.notice = _note("warning")
        root.addWidget(self.notice)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.action_buttons = buttons
        self.apply_button = set_role(buttons.button(QDialogButtonBox.Ok), "primary")
        order_dialog_actions(buttons)
        buttons.accepted.connect(self._apply)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(150)
        self.timer.timeout.connect(self.refresh)
        self.spans_edit.textChanged.connect(self._queue)
        for edit in (self.inlet_inset, self.outlet_inset, self.grade_edit, self.stop_material, self.stop_length):
            edit.textChanged.connect(self._queue)
        self.inset_check.toggled.connect(self._queue)
        self.waterstop_check.toggled.connect(self._queue)
        self.template_choice.currentIndexChanged.connect(self._change_template)
        for key, edit in self.edits.items():
            edit.textChanged.connect(lambda _, field=key: self._dimension_changed(field))
        for key, check in self.switches.items():
            check.toggled.connect(lambda _, field=key: self._dimension_changed(field))
        for combo in (self.tie_mode, self.end_distance):
            combo.currentIndexChanged.connect(self._tie_layout_changed)
        for check in (self.tie_on, self.first_distance):
            check.toggled.connect(self._tie_layout_changed)
        self.tie_positions.textChanged.connect(self._tie_layout_changed)
        for edit in self.hydro_edits.values():
            edit.textChanged.connect(self._water_input_changed)
        self._load_configuration()
        self._active_preset = self.current_preset()
        self._initial_form = self._form_signature()
        if self._catalog_errors:
            self.notice.setText("；".join(self._catalog_errors))
            self.notice.show()

    def _card(self, title):
        box = QGroupBox(title)
        self.flow.addWidget(box)
        return _form(box)

    def _fold(self, title, parent_layout):
        group = CollapsibleSection(title)
        self._folds[title] = group
        if isinstance(parent_layout, QFormLayout):
            parent_layout.addRow(group)
        else:
            parent_layout.addWidget(group)
        return group.header_button(), _form(group.content)

    def _dimension(self, key, label, fold=None):
        edit = QLineEdit()
        edit.setMinimumWidth(44)
        edit.setAccessibleName(label)
        self.edits[key] = edit
        self._field_keys[edit] = key
        edit.installEventFilter(self)
        if fold is not None:
            self._fold_for[key] = fold
        return edit

    def _make_hydraulic_fields(self):
        form = self._card("水力与净空")
        for key, label in _HYDRO_FIELDS:
            edit = QLineEdit()
            edit.setMinimumWidth(42)
            edit.setAccessibleName(label)
            self.hydro_edits[key] = edit
        form.addRow(_columns([(label, self.hydro_edits[key]) for key, label in _HYDRO_FIELDS]))
        from 土石方计算.services.aqueduct_body_hydraulics import aqueduct_profile_slope
        self.profile_slope = aqueduct_profile_slope(self.asset)
        self.slope_button = _button("", lambda: self.hydro_edits["slope_inv"].setText(
            _span_measure(self.profile_slope)))
        if self.profile_slope:
            self.slope_button.setText(f"按纵断高程差带入 1/{_span_measure(self.profile_slope)}")
        form.addRow(self.slope_button)
        _, options = self._fold("水力选型参数" if self.rectangular else "加大比例与流速限值", form)
        limits = [
            ("manual_increase_percent", "加大比例（%）", "按流量确定"),
            ("v_min", "不淤流速（m/s）", "0.1"), ("v_max", "不冲流速（m/s）", "留空不限，按衬砌材料填写"),
        ]
        if self.rectangular:
            limits.append(("depth_width_ratio", "优选净宽时的深宽比", "0.8"))
        for key, label, placeholder in limits:
            edit = QLineEdit()
            edit.setPlaceholderText(placeholder)
            edit.setAccessibleName(label)
            self.hydro_edits[key] = edit
            _row(options, label, edit)
        self.hydro_button = _button(f"按流量自动优选 {self.net_key}", self._solve)
        form.addRow(self.hydro_button)
        form.addRow(_columns([(label, self._dimension(key, label)) for key, label in
                              ((self.net_key, "净宽 B（m）" if self.rectangular else "内半径 R（m）"),
                               ("Straight", self.height_label+"（m）"))]))
        if self.rectangular:
            form.addRow(_columns([(label, self._dimension(key, label)) for key, label in
                                  (("InnerChamfer", "底部内倒角宽（m）"), ("ChamferAngle", "倒角角度（°）"))]))
        self.hydro_status = _note()
        form.addRow(self.hydro_status)
        self.hydro_action = _button("", self._resolve_hydraulic_warning)
        form.addRow(self.hydro_action)
        self.source_size_action = _button("采纳水面线净尺寸", self._use_source_dimensions)
        form.addRow(self.source_size_action)

    def _make_structure_fields(self):
        form = self._card("构造预设、主尺寸与布跨")
        self.template_choice = QComboBox()
        self.template_choice.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.template_choice.setMinimumContentsLength(8)
        self.template_choice.setItemDelegate(PresetChoiceDelegate(self.template_choice))
        choice_row = QWidget()
        choices = QHBoxLayout(choice_row)
        choices.setContentsMargins(0, 0, 0, 0)
        choices.setSpacing(4)
        choices.addWidget(self.template_choice, 1)
        self.preset_menu_button = QToolButton()
        self.preset_menu_button.setText("管理")
        self.preset_menu_button.setToolTip("构造预设操作")
        self.preset_menu_button.setAccessibleName("构造预设操作")
        self.preset_menu_button.setPopupMode(QToolButton.InstantPopup)
        menu = QMenu(self.preset_menu_button)
        menu.addAction("将当前构造存为预设…", self._open_save_preset)
        menu.addAction("管理预设…", self._manage_presets)
        self.restore_preset_action = menu.addAction("恢复为所选预设默认值", self.restore_preset_defaults)
        menu.aboutToShow.connect(self._update_restore_action)
        self.preset_menu_button.setMenu(menu)
        choices.addWidget(self.preset_menu_button)
        _row(form, "构造预设", choice_row)
        self.preset_summary = _note()
        form.addRow(self.preset_summary)
        self._populate_presets()
        self.match_button = _button("", self._match_template)
        form.addRow(self.match_button)
        form.addRow(_columns([(label, self._dimension(key, label)) for key, label in
                              (("Wall", "槽壁厚（m）"), ("BottomT", "槽底厚（m）"), ("Joint", "每跨接缝（m）"))]))
        switches = QHBoxLayout()
        for key, label in (("BottomOn", "槽底加厚"), ("TopBeamOn", "顶梁与人行板"), ("EndOn", "端肋")):
            self.switches[key] = check = QCheckBox(label)
            switches.addWidget(check)
        self.switches["BottomOn"].setVisible(not self.rectangular)
        self.switches["BottomOn"].toggled.connect(self._update_bottom_thickness)
        form.addRow(switches)
        section = self.asset.get("section") or {}
        grade = self.saved.get("material_grade") or ((section.get("material_specs") or {}).get("concrete") or {}).get("grade")
        self.grade_edit = QLineEdit(grade or section.get("material_grade") or "C40")
        _row(form, "混凝土等级", self.grade_edit)
        self.waterstop_check = QCheckBox("按跨缝同步计入止水带")
        manual_stop = any(item.get("scope_category") == "joint_waterstop" and item.get("enabled", True)
                          for field in ("quantity_rules", "discrete_components", "component_specs")
                          for item in section.get(field, ()))
        new_stop = not self.saved and not manual_stop and "joint_waterstop" not in section.get("quantity_scope_not_applicable", ())
        self.waterstop_check.setChecked(bool((self.saved.get("waterstop") or {}).get("enabled", new_stop)))
        if "joint_waterstop" in (section.get("quantity_scope_not_applicable") or ()) and not self.waterstop_check.isChecked():
            self.waterstop_check.setEnabled(False)
            self.waterstop_check.setToolTip("在附属分项与范围核对中恢复接缝止水后可计入。")
        self._waterstop_in_scope = hasattr(self.parentWidget(), "scope_panel")
        form.addRow(self.waterstop_check)
        form.setRowVisible(self.waterstop_check, not self._waterstop_in_scope)
        if self._waterstop_in_scope:
            state = "计入" if self.waterstop_check.isChecked() else "未计入"
            form.addRow("跨缝止水带", QLabel(state + " · 在「附属与范围」设置"))
        stop = self.saved.get("waterstop") or {}
        self.stop_material = QLineEdit(stop.get("material") or "橡胶止水带 651 型")
        length = stop.get("length_per_joint_m")
        self.stop_length = QLineEdit("" if length is None else f"{float(length):.3f}")
        self.stop_length.setPlaceholderText("留空按槽身外周长")
        _row(form, "止水带材质", self.stop_material)
        _row(form, "单缝止水带长度（m）", self.stop_length)
        self.stop_form = form
        for field in (self.stop_material, self.stop_length):
            form.setRowVisible(field, self.waterstop_check.isChecked() and not self._waterstop_in_scope)
        self.inset_check = QCheckBox("首末扣除进出口渐变段 / 槽台")
        self.inlet_inset = QLineEdit(_span_measure(self.saved.get("inlet_inset_m", 0.)))
        self.outlet_inset = QLineEdit(_span_measure(self.saved.get("outlet_inset_m", 0.)))
        self.inset_check.setChecked(bool(self.saved.get("inlet_inset_m") or self.saved.get("outlet_inset_m")))
        form.addRow(self.inset_check)
        inset_fields = QWidget()
        inset_fields.setLayout(_columns([("进口内缩（m）", self.inlet_inset), ("出口内缩（m）", self.outlet_inset)]))
        form.addRow(inset_fields)
        self.inset_check.toggled.connect(inset_fields.setVisible)
        inset_fields.setVisible(self.inset_check.isChecked())
        self.spans_edit = QLineEdit()
        self.spans_edit.setAccessibleName("各跨名义长度")
        self.spans_edit.setPlaceholderText("如 15×3 + 8，按桩号顺序")
        _row(form, "各跨名义长度（m）", self.spans_edit)
        self.span_source = _note()
        form.addRow(self.span_source)
        self.swap_button = _button("", self._swap_span)
        form.addRow(self.swap_button)
        actions = QHBoxLayout()
        self.layout_button = _button("按参考跨度试排", self._suggest_spans)
        self.sync_button = _button("按排架桩号同步", self._sync_spans)
        actions.addWidget(self.layout_button)
        actions.addWidget(self.sync_button)
        form.addRow(actions)
        self.tail_button = _button("", self._complete_tail)
        form.addRow(self.tail_button)

    def _make_tie_fields(self):
        self.tie_form = form = self._card("拉杆布置")
        self.tie_on = QCheckBox("计入拉杆")
        form.addRow(self.tie_on)
        self.tie_mode = QComboBox()
        for label, mode in (("按控制间距均布", 3), ("按每跨固定根数", 0), ("逐根指定中心位置", 2)):
            self.tie_mode.addItem(label, mode)
        _row(form, "布置方式", self.tie_mode)
        self.first_distance = QCheckBox("指定首根端距")
        self.end_distance = QComboBox()
        for label, mode in (("两端等距", 5), ("首末分别指定", 0), ("全跨每格居中", 4)):
            self.end_distance.addItem(label, mode)
        for key, label in (("TiePitch", "中心间距（m）"), ("TieN", "每跨根数（根）")):
            _row(form, label, self._dimension(key, label))
        form.addRow(self.first_distance)
        _row(form, "端距方式", self.end_distance)
        for key, label in (("TieEdge", "首根中心距端面（m）"), ("TieEndEdge", "末根中心距端面（m）")):
            _row(form, label, self._dimension(key, label))
        self.tie_positions = QLineEdit()
        self.tie_positions.setAccessibleName("各中心位置")
        self.tie_positions.setPlaceholderText("距净长起点，逗号或分号分隔")
        self._field_keys[self.tie_positions] = "TiePositions"
        self.tie_positions.installEventFilter(self)
        _row(form, "各中心位置（m）", self.tie_positions)
        self.tie_summary, self.tie_warning = _note(), _note("warning")
        form.addRow(self.tie_summary)
        form.addRow(self.tie_warning)
        self.pitch_button = _button("改按控制间距均布", self._use_pitch)
        form.addRow(self.pitch_button)

    def _make_detail_fields(self):
        for title, fields, toggle, link, suffix in (
            ("槽底加厚", (("BottomFlat", "底平段宽"),), "BottomOn", None, None),
            ("顶梁与人行板", _BEAM, "TopBeamOn", "SideLink", "_R"),
            ("端肋", _RIB, "EndOn", "EndLink", "_2"),
            ("两端加腋", _HAUNCH, None, None, "_2"),
            ("拉杆截面", (("TieW", "顺水宽"), ("TieH", "拉杆高")), None, None, None),
        ):
            fold, form = self._fold(title, self.flow)
            if self.rectangular and title == "槽底加厚":
                self._folds[title].hide()
            if title == "拉杆截面":
                self.tie_detail_fold = fold
            if link:
                self.switches[link] = check = QCheckBox("左右采用相同尺寸" if link == "SideLink" else "两端采用相同构造")
                form.addRow(check)
            for key, label in fields:
                edit = self._dimension(key, label, fold)
                _row(form, label + "（m）", edit)
                if title == "端肋":
                    self._rib_rows.append((form,edit,"start"))
            if suffix is None:
                continue
            alternate = QGroupBox("右侧" + title if suffix == "_R" else "末端" + title.removeprefix("两端"))
            other = _form(alternate)
            if toggle == "EndOn":
                self.switches["EndOn_2"] = check = QCheckBox("计入末端端肋")
                other.addRow(check)
            for key, label in fields:
                qualified = ("右侧" if suffix == "_R" else "末端") + label
                edit = self._dimension(key + suffix, qualified, fold)
                _row(other, label + "（m）", edit)
                if title == "端肋":
                    self._rib_rows.append((other,edit,"end"))
            form.addRow(alternate)
            self.switches["SideLink" if suffix == "_R" else "EndLink"].toggled.connect(alternate.setHidden)

    def _make_preview(self, splitter):
        right = QWidget()
        display = QVBoxLayout(right)
        display.setContentsMargins(6, 0, 0, 0)
        header = QHBoxLayout()
        self.section_choice = QComboBox()
        for label, key in (("标准横断面", "standard"), ("起端端肋横断面", "start_rib"), ("末端端肋横断面", "end_rib")):
            self.section_choice.addItem(label, key)
        self.section_choice.currentIndexChanged.connect(self._draw)
        header.addWidget(self.section_choice)
        header.addStretch()
        header.addWidget(set_role(QLabel("点击尺寸编辑"), "muted"))
        display.addLayout(header)
        self.navigator = BodySpanNavigator()
        self.navigator.spanRequested.connect(self.select_span)
        display.addWidget(self.navigator)
        self.view = AqueductBodyView()
        self.view.parameterRequested.connect(self.focus_parameter)
        display.addWidget(self.view, 3)
        self.total_label = _note("cardTitle")
        display.addWidget(self.total_label)
        self.table = _SpanQuantityTable()
        self.table.setHorizontalHeaderLabels(["跨号", "净长 m", "槽壳", "端肋", "加腋", "拉杆", "合计 m³"])
        self.table.horizontalHeaderItem(2).setToolTip("标准槽壳混凝土，含底部加厚、顶梁和人行板")
        self.table.verticalHeader().hide()
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setMinimumHeight(90)
        self.table.setAlternatingRowColors(True)
        self.table.setAccessibleName("逐跨混凝土明细，净长单位米，工程量单位立方米")
        self.table.currentCellChanged.connect(self._draw)
        display.addWidget(self.table, 1)
        splitter.addWidget(right)
        self._stale_diagram = QGraphicsOpacityEffect(self.view)
        self._stale_diagram.setEnabled(False)
        self._stale_diagram.setOpacity(.55)
        self.view.setGraphicsEffect(self._stale_diagram)

    def _show_stale_preview(self, stale):
        self._stale_diagram.setEnabled(stale)
        set_state(self.table, "ewStale", stale)

    def preset_catalog(self, scope):
        return [entry for entry in self._catalogs[scope]
                if (entry["base_template_id"] == RECT_TEMPLATE) == self.rectangular]

    def preset_record(self, scope, preset_id):
        return next((r for r in self.preset_catalog(scope) if r["preset_id"] == preset_id), None)

    def current_preset(self):
        scope = self.template_choice.currentData(SCOPE_ROLE)
        if scope == "adopted":
            return self._detached_preset
        return self.preset_record(scope, self.template_choice.currentData())

    def _populate_presets(self, preferred=None):
        choice = self.template_choice
        previous = choice.blockSignals(True)
        choice.clear()
        widest = 0
        index = -1
        fallback = -1
        for scope, title in PRESET_SCOPES.items():
            choice.addItem("内置标准预设" if scope=="builtin" else title+"（完整替换）")
            heading = choice.model().item(choice.count()-1)
            heading.setEnabled(False)
            records = self.preset_catalog(scope)
            for record in records + ([self._detached_preset] if scope == "project" and self._detached_preset else []):
                detached = record is self._detached_preset
                membership = "adopted" if detached else scope
                name = record["name"] + ("（当前区段）" if detached else "")
                summary = preset_summary(record)
                choice.addItem(name, record["preset_id"])
                row = choice.count()-1
                choice.setItemData(row, membership, SCOPE_ROLE)
                choice.setItemData(row, summary, SUMMARY_ROLE)
                choice.setItemData(row, summary, Qt.ToolTipRole)
                widest = max(widest, choice.fontMetrics().horizontalAdvance(summary))
                if fallback < 0:
                    fallback = row
                if preferred and record["preset_id"] == preferred["preset_id"]:
                    if index < 0 or membership == preferred["scope"]:
                        index = row
        choice.setCurrentIndex(index if index >= 0 else fallback)
        choice.blockSignals(previous)
        screen = self.screen()
        limit = screen.availableGeometry().width()-48 if screen else 760
        choice.view().setMinimumWidth(min(widest + 40, limit))
        self._active_preset = self.current_preset()
        self._show_preset_summary()

    def _show_preset_summary(self):
        summary = preset_summary(self.current_preset())
        self.preset_summary.setText(summary)
        self.template_choice.setToolTip(summary)

    def use_preset(self, preset_id, scope=None):
        """Select an available construction preset while retaining the current span layout."""
        for i in range(self.template_choice.count()):
            if self.template_choice.itemData(i) == preset_id and (
                    scope is None or self.template_choice.itemData(i, SCOPE_ROLE) == scope):
                self.template_choice.setCurrentIndex(i)
                return True
        return False

    def _open_save_preset(self):
        try:
            spans = _span_lengths(self.spans_edit.text())
            span = max(spans)
        except ValueError:
            span = self.current_preset()["reference_span"]
        wall = self.edits["Wall"].text()
        bottom = self.edits["BottomT"].text() if self.switches["BottomOn"].isChecked() else wall
        name = f"{self.asset.get('name') or '渡槽'} · {span:g} m 跨 · 槽壁 {wall} / 槽底 {bottom} m"
        SaveBodyPresetDialog(self, name=name, span=span).exec()

    def _manage_presets(self):
        ManageBodyPresetsDialog(self).exec()

    def save_current_preset(self, name, reference_span, *, include_net_dimensions=False, also_local=False):
        record = make_preset(name, self.current_preset()["base_template_id"], self._geometry_values(),
                             reference_span, include_net_dimensions=include_net_dimensions)
        project = update_preset_list(self.project_presets, record)
        if also_local:
            if self._local_catalog_error:
                raise ValueError(self._local_catalog_error)
            self._catalogs["local"] = update_preset_list(self._catalogs["local"],normalized_preset(record,"local"))
        self.project_presets = project
        self._catalogs["project"] = update_preset_list(self._catalogs["project"], record)
        self._detached_preset = None
        self._populate_presets(record)
        self._changed_dimensions.clear()
        self._changed_tie_layout = False
        self.refresh()
        return deepcopy(record)

    def restore_preset(self, record):
        scope = record["scope"]
        if scope=="local":
            self._catalogs[scope] = update_preset_list(self._catalogs[scope],normalized_preset(record,"local"))
        else:
            self.project_presets = update_preset_list(self.project_presets,record)
            self._catalogs[scope] = update_preset_list(self._catalogs[scope],record)
        self._populate_presets(record)
        self.refresh()

    def edit_preset(self, scope, preset_id, *, new_name=None):
        if scope not in ("project", "local"):
            raise ValueError("内置预设为只读")
        record = self.preset_record(scope, preset_id)
        if record is None:
            raise ValueError("所选预设已删除")
        current = self.current_preset()
        if scope == "local":
            if new_name is None:
                self._catalogs[scope] = [r for r in self._catalogs[scope] if r["preset_id"]!=preset_id]
            else:
                self._catalogs[scope] = update_preset_list(self._catalogs[scope],dict(record,name=new_name))
        elif new_name is None:
            self.project_presets = [r for r in self.project_presets if not isinstance(r, dict) or r.get("preset_id") != preset_id]
            self._catalogs[scope] = [r for r in self.preset_catalog(scope) if r["preset_id"] != preset_id]
        else:
            raw = next(r for r in self.project_presets if isinstance(r, dict) and r.get("preset_id") == preset_id)
            self.project_presets = update_preset_list(self.project_presets, dict(raw, name=new_name))
            self._catalogs[scope] = update_preset_list(self.preset_catalog(scope), dict(record, name=new_name))
        if new_name is None and current is record and not any(
                self.preset_record(s, preset_id) for s in PRESET_SCOPES):
            self._detached_preset = current
        self._populate_presets(current)
        self.refresh()

    def _load_configuration(self):
        source = dict(self._hydro_source)
        saved_inputs = self.saved.get("hydraulics") or {}
        for field in self.saved.get("hydraulic_user_input_fields", ()):
            source.pop(field, None)
        source.update(saved_inputs)
        for key, edit in self.hydro_edits.items():
            if source.get(key) is not None and not (key == "v_max" and source[key] == UNLIMITED_VELOCITY):
                edit.setText(f"{source[key]:.9g}")
        if self.profile_slope and source.get("slope_inv") == self.profile_slope:
            self.hydro_edits['slope_inv'].setToolTip('由纵断高程差推算')
        radius = source.get("manual_"+self.net_key)
        frame_spans = self._frame_spans()
        spans = self.saved.get("spans") or frame_spans
        self.sync_button.setEnabled(bool(frame_spans))
        if not frame_spans:
            self.sync_button.setToolTip("生成排架后可按柱位同步布跨")
        key = self.saved.get("template_id") or (RECT_TEMPLATE if self.rectangular else _template_for(
            radius, source.get("Q"), max(spans) if spans else self.end-self.start, trial=not spans))
        pid = self.saved.get("preset_id")
        if pid and not self.use_preset(pid, self.saved.get("preset_scope")) and not self.use_preset(pid):
            self._detached_preset = normalized_preset({
                "preset_id": pid, "name": self.saved.get("preset_name") or pid, "base_template_id": key,
                "parameters": self.saved.get("overrides", {}), "reference_span": preset_reference_span(self.saved),
                "reference_tie_pitch": self.saved.get("preset_reference_tie_pitch", BODY_TEMPLATES[key]["reference_tie_pitch"]),
                "include_net_dimensions": self.saved.get("preset_include_net_dimensions", False),
            }, self.saved.get("preset_scope", "project"))
            self._populate_presets(self._detached_preset)
        elif not pid:
            self.use_preset(key, "builtin")
        self._show_preset_summary()
        overrides = dict(self.saved.get("overrides", {}))
        if not self.saved and self.rectangular:
            overrides.update(rect_source_dimensions(self.asset.get("section") or {}))
        elif not self.saved and radius:
            overrides["R"] = radius
            height = self.asset.get("section", {}).get("inner_height")
            try:
                height = float(height)
                if math.isfinite(height) and height >= radius:
                    overrides["Straight"] = round(height-radius, 10)
            except (TypeError, ValueError, OverflowError):
                pass
            from 土石方计算.services.aqueduct_body import fit_u_starter
            overrides.update(fit_u_starter(key, overrides))
        if not self.saved and source.get("tie_rod_height", 0) > 0:
            overrides["TieH"] = source["tie_rod_height"]
        reference = self._template_values(key, new=not self.saved)
        resolved = body_parameters(key, {**reference, **overrides})
        self._changed_dimensions.update(k for k in overrides if reference[k] != resolved[k])
        self._changed_tie_layout = bool(self.saved)
        self._keep_net = bool(radius or self.saved)
        self._fill_dimensions(resolved)
        if spans:
            self.spans_edit.setText(format_body_spans(spans))
        else:
            self._suggest_spans()
        complete = all(source.get(k) for k, _ in _HYDRO_FIELDS)
        self.hydraulic_mode = self.saved.get("hydraulic_mode", "fixed" if complete else "manual")
        if complete and self.hydraulic_mode == "manual":
            self.hydraulic_mode = "fixed"
        self._loading = False
        if complete and not radius and not self.saved:
            self._solve(fit_starter=True)
        else:
            self.refresh()

    @staticmethod
    def _template_values(key, *, new):
        template = BODY_TEMPLATES[key]
        values = dict(template["parameters"])
        if new:
            values.update(TieMode=3, TiePitch=template["reference_tie_pitch"])
        return values

    def _update_bottom_thickness(self, enabled):
        edit = self.edits["BottomT"]
        if self.rectangular:
            return
        edit.setEnabled(enabled)
        if enabled:
            if not edit.text():
                edit.setText(getattr(self, "_inactive_bottom", "") or self.edits["Wall"].text())
        else:
            self._inactive_bottom = edit.text()
            edit.clear()
            edit.setPlaceholderText("同槽壁厚")

    def _fill_dimensions(self, values):
        if self.rectangular and not values["BottomOn"]:
            values = {**values, "BottomT":values["Wall"], "BottomOn":1}
        self._loaded_numbers = dict(values)
        for key, edit in self.edits.items():
            edit.setText(f"{values[key]:.3f}".rstrip("0").rstrip("."))
        for key, check in self.switches.items():
            check.setChecked(True if self.rectangular and key == "BottomOn" else bool(values[key]))
        if not self.rectangular and not self.switches["BottomOn"].isChecked() and self.edits["BottomT"].text():
            self._update_bottom_thickness(False)
        mode = int(values["TieMode"])
        self.tie_mode.setCurrentIndex(self.tie_mode.findData(2 if mode == 2 else 3 if mode in (1, 3) else 0))
        self.end_distance.setCurrentIndex(self.end_distance.findData(mode if mode in (0, 4, 5) else 5))
        self.first_distance.setChecked(mode == 1)
        positions = values["TiePositions"]
        self.tie_positions.setText(positions if isinstance(positions, str) else ", ".join(map(str, positions)))
        self.tie_on.setChecked(bool(self.tie_positions.text().strip()) if mode == 2 else
                               mode in (1, 3) or values["TieN"] > 0)
        if not self.tie_on.isChecked() and values["TieN"] == 0:
            self.edits["TieN"].setText("11")
        self._show_tie_rows()

    def _dimension_changed(self, key):
        if self._loading:
            return
        self._changed_dimensions.add(key)
        self._last_dimension = key
        self._loaded_numbers.pop(key, None)
        if key in (self.net_key, "Straight"):
            self._keep_net = True
        if key == self.net_key:
            self.hydraulic_mode = "fixed"
        self._queue()

    def _water_input_changed(self):
        if self._loading:
            return
        self.hydraulic_mode = "fixed"
        self._queue()

    def _tie_layout_changed(self, *_):
        if self._loading:
            return
        self._changed_tie_layout = True
        self._show_tie_rows()
        self._queue()

    def _tie_code(self):
        family = self.tie_mode.currentData()
        if family == 3:
            return 1 if self.first_distance.isChecked() else 3
        if family == 0:
            return self.end_distance.currentData()
        return 2

    def _show_tie_rows(self):
        enabled, code = self.tie_on.isChecked(), self._tie_code()
        edge = self.edits["TieEdge"]
        edge_label = "两端距端面（m）" if code == 5 else "首根中心距端面（m）"
        self.tie_form.labelForField(edge).setText(edge_label)
        edge.setAccessibleName(edge_label)
        for field, active in (
            (self.tie_mode, True), (self.first_distance, code in (1, 3)),
            (self.end_distance, code in (0, 4, 5)), (self.tie_positions, code == 2),
            (self.edits["TiePitch"], code in (1, 3)), (self.edits["TieN"], code in (0, 4, 5)),
            (self.edits["TieEdge"], code in (0, 1, 5)), (self.edits["TieEndEdge"], code == 0),
            (self.tie_summary, True),
        ):
            self.tie_form.setRowVisible(field, enabled and active)
        self._folds['拉杆截面'].setVisible(enabled)
        if not enabled:
            self.tie_detail_fold.setChecked(False)
            self.tie_warning.hide()
            self.pitch_button.hide()

    def _use_pitch(self):
        self.first_distance.setChecked(False)
        self.tie_mode.setCurrentIndex(self.tie_mode.findData(3))
        self.refresh()

    def _construction_state(self, preset):
        return dict(preset=(preset["preset_id"],preset["scope"]), texts={k:w.text() for k,w in self.edits.items()},
                    switches={k:w.isChecked() for k,w in self.switches.items()},
                    tie=(self.tie_on.isChecked(),self.first_distance.isChecked(),self.tie_mode.currentIndex(),
                         self.end_distance.currentIndex(),self.tie_positions.text()),
                    changed=set(self._changed_dimensions), tie_changed=self._changed_tie_layout,
                    keep_net=self._keep_net, mode=self.hydraulic_mode, numbers=dict(self._loaded_numbers),
                    bottom=getattr(self,"_inactive_bottom",""))

    def _restore_construction(self, state):
        self._loading = True
        try:
            if not self.use_preset(*state["preset"]) and not self.use_preset(state["preset"][0]):
                return False
            for key, checked in state["switches"].items():
                self.switches[key].setChecked(checked)
            for key, value in state["texts"].items():
                self.edits[key].setText(value)
            on, first, family, end, positions = state["tie"]
            self.tie_on.setChecked(on)
            self.first_distance.setChecked(first)
            self.tie_mode.setCurrentIndex(family)
            self.end_distance.setCurrentIndex(end)
            self.tie_positions.setText(positions)
            self._changed_dimensions = set(state["changed"])
            self._changed_tie_layout = state["tie_changed"]
            self._keep_net = state["keep_net"]
            self.hydraulic_mode = state["mode"]
            self._loaded_numbers = dict(state["numbers"])
            self._inactive_bottom = state["bottom"]
        finally:
            self._loading = False
        self._active_preset = self.current_preset()
        self._show_preset_summary()
        self._show_tie_rows()
        self.refresh()
        return True

    def _offer_preset_undo(self, prior):
        if prior is None or not self.isVisible():
            return
        from .undo_feedback import offer_undo
        after = self._construction_state(self.current_preset())
        if after != prior:
            def restore():
                return self._construction_state(self.current_preset()) == after and self._restore_construction(prior)
            offer_undo(self, f"已采用“{self.current_preset()['name']}”构造参数", restore)

    def _change_template(self):
        if self._loading:
            return
        prior = self._construction_state(self._active_preset) if hasattr(self,"_initial_form") else None
        record = self.current_preset()
        self._active_preset = record
        self._show_preset_summary()
        if record["scope"] != "builtin":
            self._reset_construction(include_net=record["include_net_dimensions"])
            self._offer_preset_undo(prior)
            return
        key = record["base_template_id"]
        values = self._template_values(key, new=True)
        changed = dict.fromkeys(self._changed_dimensions)
        if self._keep_net:
            changed.update({self.net_key: None, "Straight": None})
        preserved_text = {k: self.edits[k].text() for k in changed if k in self.edits}
        for field in changed:
            if field in self.switches:
                values[field] = self.switches[field].isChecked()
        if self._changed_tie_layout:
            values.update(TieMode=self._tie_code(), TiePositions=self.tie_positions.text())
        on = self.tie_on.isChecked()
        self._loading = True
        self._fill_dimensions(values)
        for field, value in preserved_text.items():
            self.edits[field].setText(value)
        if self._changed_tie_layout:
            self.tie_on.setChecked(on)
        self._loading = False
        self._show_tie_rows()
        self.refresh()
        self._offer_preset_undo(prior)

    def restore_preset_defaults(self):
        previous = self._construction_state(self.current_preset())
        self._reset_construction(include_net=False)
        self._offer_preset_undo(previous)

    def _preset_parameters(self):
        record = self.current_preset()
        return body_parameters(record["base_template_id"], record["parameters"])

    def _reset_construction(self, *, include_net):
        values = self._preset_parameters()
        net = {key: self.edits[key].text() for key in (self.net_key, "Straight")}
        self._loading = True
        self._fill_dimensions(values)
        if include_net:
            self.hydraulic_mode = "fixed"
        else:
            for key, text in net.items():
                self.edits[key].setText(text)
        self._loading = False
        self._changed_dimensions.clear()
        self._changed_tie_layout = False
        self._keep_net = True
        self.refresh()

    def _update_restore_action(self):
        reference = self._preset_parameters()
        try:
            values = self._geometry_values(compare_construction=True)
        except ValueError:
            self.restore_preset_action.setEnabled(True)
            return
        def centres(raw):
            if isinstance(raw, (tuple, list)):
                return [str(v) for v in raw]
            return [v for v in re.split(r"[,，;；\s]+", str(raw).strip()) if v]
        changed = any(values[k] != v for k, v in reference.items() if k not in ("R", "B", "Straight", "TiePositions"))
        self.restore_preset_action.setEnabled(changed or centres(values["TiePositions"]) != centres(reference["TiePositions"]))

    def _match_template(self):
        if self._suggested_template:
            self.template_choice.setCurrentIndex(self.template_choice.findData(self._suggested_template))

    def _frame_spans(self):
        from 土石方计算.services.aqueduct_body_supports import spans_from_frame_stations
        return spans_from_frame_stations(self.asset, self.start, self.end)

    def _sync_spans(self):
        try:
            self._read_bounds()
        except ValueError:
            self.refresh()
            return
        spans = self._frame_spans()
        if spans:
            self.spans_edit.setText(format_body_spans(spans))
            self.refresh()

    def _suggest_spans(self):
        span = self.current_preset()["reference_span"]
        try:
            self._read_bounds()
            length = self.end-self.start
            spans = reference_spans(length, span)
        except ValueError as exc:
            self.notice.setText(str(exc))
            self.notice.show()
            return
        self.spans_edit.setText(format_body_spans(spans))
        if not self._loading:
            self.refresh()

    def _complete_tail(self):
        try:
            spans = _span_lengths(self.spans_edit.text())
        except ValueError:
            self.refresh()
            return
        remaining = self.end-self.start-math.fsum(spans)
        if remaining > 1e-6:
            self.spans_edit.setText(format_body_spans([*spans, remaining]))
            self.refresh()

    def _queue(self):
        if not self._loading:
            self.timer.start()

    def _hydraulic_values(self):
        values = {}
        for key, edit in self.hydro_edits.items():
            raw = edit.text().strip()
            if not raw:
                continue
            try:
                number = float(raw)
                if not math.isfinite(number) or number < 0 or (number == 0 and key not in ("v_min", "manual_increase_percent")):
                    raise ValueError
            except ValueError:
                raise ValueError(f"请填写有效的{edit.accessibleName()}") from None
            values[key] = number
        if "v_max" in values and values.get("v_min", .1) >= values["v_max"]:
            raise ValueError("不淤流速须小于不冲流速")
        values["tie_rod_height"] = effective_tie_rod_height({
            "TieMode": self._tie_code() if self.tie_on.isChecked() else 0,
            "TieN": self.edits["TieN"].text() if self.tie_on.isChecked() else 0,
            "TieH": self.edits["TieH"].text(), "TiePositions": self.tie_positions.text(),
        })
        if self.rectangular:
            try:
                angle = float(self.edits["ChamferAngle"].text())
                length = float(self.edits["InnerChamfer"].text())
            except ValueError:
                raise ValueError("请填写矩形槽内倒角尺寸与角度") from None
            values.update(section_type="aqueduct_rectangular", chamfer_angle=angle, chamfer_length=length)
        return values

    def _solve(self, *, fit_starter=False):
        try:
            h = calculate_aqueduct_hydraulics(self._hydraulic_values())
        except ValueError as exc:
            self.refresh()
            self.hydro_status.setText(f"自动优选 {self.net_key}：" + str(exc).splitlines()[0])
            self.hydro_status.setToolTip(str(exc))
            set_role(self.hydro_status, "warning")
            return
        self._loading = True
        if fit_starter and not self.rectangular:
            from 土石方计算.services.aqueduct_body import fit_u_starter
            key = _template_for(h["R"], None, self.end-self.start, trial=True)
            self.use_preset(key,"builtin")
            reference = self._template_values(key, new=True)
            fitted = fit_u_starter(key,{"R":h["R"],"Straight":h["f"]})
            self._fill_dimensions({**reference, **fitted})
            self._show_preset_summary()
        self.edits[self.net_key].setText(f"{h[self.net_key]:.3f}".rstrip("0").rstrip("."))
        self.edits["Straight"].setText(f"{h['f']:.3f}".rstrip("0").rstrip("."))
        self._loaded_numbers.update({self.net_key: round(h[self.net_key], 10), "Straight": h["f"]})
        self._keep_net = True
        self.hydraulic_mode = "auto"
        self._loading = False
        self.refresh()

    def _source_dimensions(self):
        size = self._hydro_source.get("manual_"+self.net_key)
        height = (self.asset.get("section") or {}).get("inner_height")
        try:
            size, height = float(size), float(height)
        except (TypeError, ValueError):
            return {}
        straight = height if self.rectangular else height-size
        return {self.net_key:size,"Straight":straight} if math.isfinite(size) and math.isfinite(straight) and size>0 and straight>=0 else {}

    def _use_source_dimensions(self):
        for key,value in self._source_dimensions().items():
            self.edits[key].setText(_span_measure(value))
            self._loaded_numbers[key] = value
        self.refresh()

    def _resolve_hydraulic_warning(self):
        if self._hydro_state == "low_straight":
            self.edits["Straight"].setText(f"{self._hydro_result['f']:.3f}".rstrip("0").rstrip("."))
            self._loaded_numbers["Straight"] = self._hydro_result["f"]
            self.refresh()
        elif self._hydro_state == "capacity":
            self._solve()

    def _check_hydraulics(self, inputs):
        complete = all(k in inputs for k, _ in _HYDRO_FIELDS)
        self.hydro_button.setEnabled(complete)
        try:
            radius, straight = (float(self.edits[k].text()) for k in (self.net_key, "Straight"))
        except ValueError:
            radius = straight = math.nan
        valid = complete and math.isfinite(radius) and radius > 0
        signature = (tuple(sorted(inputs.items())), radius) if valid else None
        if signature != self._hydro_key or not valid:
            self._hydro_result, self._hydro_error = None, ""
            self._hydro_key = signature
            if valid:
                try:
                    self._hydro_result = calculate_aqueduct_hydraulics(
                        {**inputs, "manual_"+self.net_key: radius}, fixed_radius=True)
                except ValueError as exc:
                    self._hydro_error = str(exc)
        state, label = aqueduct_hydraulic_status({
            "template_id": self.current_preset()["base_template_id"],
            "overrides": {self.net_key: radius, "Straight": straight}, "hydraulic_result": self._hydro_result,
            "hydraulic_refresh_error": self._hydro_error,
        })
        dims = self._source_dimensions()
        self.source_size_action.setVisible(bool(self.saved.get("hydraulic_refresh_note") and dims and any(
            not math.isclose(a,b,abs_tol=1e-6) for a,b in zip((radius,straight),dims.values()))))
        self._hydro_state = state
        h = self._hydro_result
        self.hydro_action.hide()
        message = "未提供完整水力参数，按手工净尺寸计算槽身方量。"
        tooltip = self.saved.get("hydraulic_refresh_note", "") if state == "manual" else ""
        if h:
            delta = round(straight-h["f"], 10)
            depth = (f"加大 {h['increase_percent']:g}%　设计水深 {h['h_design']:.2f} m"
                     f"（{h['V_design']:.2f} m/s）　加大水深 {h['h_increased']:.2f} m"
                     f"（{h['V_increased']:.2f} m/s）")
            clearance = (0. if self.rectangular else radius) + straight - h["tie_rod_height"] - h["h_increased"]
            measure = f"所需{self.height_label} {h['f']:.2f} m　余量 {delta:+.2f} m"
            if h["tie_rod_height"] > 0:
                measure += f"　拉杆高 {h['tie_rod_height']:.2f} m，杆底净空 {clearance:.2f} m"
            lead = label
            if state == "low_straight":
                lead = f"{self.height_label}偏低　当前 {straight:g} m，差 {-delta:.2f} m"
                self.hydro_action.setText(f"采纳{self.height_label} {h['f']:.2f} m")
                self.hydro_action.show()
            elif state == "velocity":
                lead = h.get("velocity_warning") or label
            message = f"{lead} · {depth}\n{measure}"
            tooltip = h.get("warning_message") or ""
        elif self._hydro_error:
            message = f"当前 {self.net_key}={radius:g} m 的断面未通过 Q={inputs['Q']:g} m³/s 复核"
            tooltip = self._hydro_error
            self.hydro_action.setText("自动优选 "+self.net_key)
            self.hydro_action.show()
        elif self.saved.get("hydraulic_refresh_note"):
            message += "\n" + self.saved["hydraulic_refresh_note"]
        set_role(self.hydro_status, {"passed": "success", "manual": "muted", "capacity": "danger"}.get(state, "warning"))
        self.hydro_status.setText(message)
        self.hydro_status.setToolTip(tooltip)

    def _geometry_values(self, *, compare_construction=False):
        template = self._preset_parameters()
        values = {**template, **(self.saved.get("overrides") or {})}
        values.update({key: int(check.isChecked()) for key, check in self.switches.items()})
        inactive = set()
        if not values["TopBeamOn"]:
            inactive.update(k+s for k,_ in _BEAM for s in ("","_R"))
        for suffix in ("", "_2"):
            if not values["EndOn" + ("" if values["EndLink"] else suffix)]:
                inactive.update(k+suffix for k,_ in _RIB)
        code = self._tie_code()
        active_ties = {"TieW", "TieH"}
        if code in (1, 3):
            active_ties.add("TiePitch")
        if code in (0, 4, 5):
            active_ties.add("TieN")
        if code in (0, 1, 5):
            active_ties.add("TieEdge")
        if code == 0:
            active_ties.add("TieEndEdge")
        for key, edit in self.edits.items():
            if key in inactive or (compare_construction and key in (self.net_key, "Straight")):
                continue
            try:
                raw = (getattr(self,"_inactive_bottom","") if key == "BottomT" and not values["BottomOn"] else edit.text())
                number = float(raw)
                if not math.isfinite(number):
                    raise ValueError
            except ValueError:
                if key.startswith("Tie") and (not self.tie_on.isChecked() or key not in active_ties):
                    continue
                if key.endswith("_R") and values["SideLink"] or key.endswith("_2") and values["EndLink"]:
                    continue
                if key in ("BottomT", "BottomFlat") and not values["BottomOn"]:
                    continue
                raise ValueError(f"请填写{edit.accessibleName()}的数值") from None
            loaded = self._loaded_numbers.get(key)
            if loaded is not None and number == round(loaded, 3):
                number = loaded
            values[key] = number
        values["TieMode"] = code
        values["TiePositions"] = self.tie_positions.text().strip()
        if not self.tie_on.isChecked():
            if code == 2:
                values["TiePositions"] = ""
            else:
                values["TieMode"] = code if code in (0, 4, 5) else 0
                values["TieN"] = 0.
        if self.rectangular:
            values["R"] = values["B"]/2
        return values

    def _read_bounds(self):
        try:
            inlet, outlet = (float(edit.text()) if self.inset_check.isChecked() else 0.
                             for edit in (self.inlet_inset, self.outlet_inset))
        except ValueError:
            raise ValueError("请填写进出口内缩长度") from None
        if not all(math.isfinite(v) and v >= 0 for v in (inlet, outlet)):
            raise ValueError("进出口内缩须为非负数")
        if inlet + outlet >= self.source_end-self.source_start:
            raise ValueError("进出口内缩合计须小于渡槽全长")
        self.start, self.end = self.source_start+inlet, self.source_end-outlet
        return inlet, outlet

    def _swap_span(self):
        self.spans_edit.setText(self._corrected_expression)
        self.refresh()

    def _read_spans(self):
        self.tail_button.hide()
        self.swap_button.hide()
        self._read_bounds()
        try:
            spans = _span_lengths(self.spans_edit.text())
        except ValueError as exc:
            self.span_source.setText(str(exc))
            set_role(self.span_source, "warning")
            raise
        extent = self.end-self.start
        length = math.fsum(spans)
        remaining = extent-length
        matches = abs(remaining) <= 1e-6
        terms = [f"{v:g} m × {sum(1 for _ in group)} 跨" for v, group in groupby(spans)]
        message = (f"解析为 {' + '.join(terms)}（共 {len(spans)} 跨）\n"
                   f"当前合长 {_span_measure(length)} m / 布跨长 {_span_measure(extent)} m")
        reference = self.current_preset()["reference_span"]
        expression = self.spans_edit.text()
        for match in re.finditer(r"(?<![.\d])(\d+)\s*[×xX*]\s*(\d+)(?![.\d])", expression):
            first, second = map(int, match.groups())
            if abs(second-reference) < abs(first-reference) and second > 1 and first > 1:
                replacement = f"{second}×{first}"
                self._corrected_expression = expression[:match.start()]+replacement+expression[match.end():]
                self.swap_button.setText(f"若为 {first} 跨 × {second} m，改为 {replacement}")
                self.swap_button.show()
                break
        if not matches:
            message += f"（差 {_span_measure(remaining, signed=True)} m）"
        self.span_source.setText(message)
        set_role(self.span_source, "muted" if matches else "warning")
        if not matches:
            if remaining > 1e-6 and len(spans) < 10000:
                self.tail_button.setText(f"补齐尾跨（+{_span_measure(remaining)} m）")
                self.tail_button.show()
            raise ValueError("各跨合长须等于区段长")
        return spans

    def refresh(self):
        self.timer.stop()
        if getattr(self, "_invalid_edit", None) is not None:
            self._invalid_edit.setStyleSheet("")
            self._invalid_edit = None
        self._update_restore_action()
        self._folds["顶梁与人行板"].setVisible(self.switches["TopBeamOn"].isChecked())
        start_rib = self.switches["EndOn"].isChecked()
        end_rib = start_rib if self.switches["EndLink"].isChecked() else self.switches["EndOn_2"].isChecked()
        for form, field, end in self._rib_rows:
            form.setRowVisible(field, start_rib if end == "start" else end_rib)
        self._folds["槽底加厚"].setVisible(not self.rectangular and self.switches["BottomOn"].isChecked())
        # Keep independent end controls reachable when only the second rib is active.
        self._folds["端肋"].setVisible(start_rib or end_rib or not self.switches["EndLink"].isChecked())
        choices = [("标准横断面", "standard")]
        if start_rib:
            choices.append(("起端端肋横断面", "start_rib"))
        if end_rib:
            choices.append(("末端端肋横断面", "end_rib"))
        if [self.section_choice.itemData(i) for i in range(self.section_choice.count())] != [key for _,key in choices]:
            previous = self.section_choice.currentData()
            self.section_choice.blockSignals(True)
            self.section_choice.clear()
            for name,key in choices:
                self.section_choice.addItem(name,key)
            self.section_choice.setCurrentIndex(max(0,self.section_choice.findData(previous)))
            self.section_choice.blockSignals(False)
        self.notice.hide()
        self.slope_button.setVisible(bool(self.profile_slope and not self.hydro_edits["slope_inv"].text().strip()))
        ends = "起末端" if start_rib and end_rib else "起端" if start_rib else "末端" if end_rib else ""
        def dimension(key):
            edit = self.edits.get(key)
            return (edit.text().strip() if edit is not None else "") or "待补"
        head = dimension("HaunchL") + " × " + dimension("HaunchT")
        tail = head if self.switches["EndLink"].isChecked() else dimension("HaunchL_2") + " × " + dimension("HaunchT_2")
        haunch = ("两端 " + head if head == tail else "起端 " + head + " / 末端 " + tail) + " m"
        bottom = "厚 " + dimension("BottomT") + " m · 平段宽 " + dimension("BottomFlat") + " m"
        for key, text in (("端肋", ends+"已计入" if ends else "关闭"),
                          ("两端加腋", haunch),
                          ("拉杆截面", self.edits["TieW"].text()+" × "+self.edits["TieH"].text()+" m"),
                          ("顶梁与人行板", "开启" if self.switches["TopBeamOn"].isChecked() else "关闭"),
                          ("槽底加厚", bottom if self.switches["BottomOn"].isChecked() else "关闭")):
            self._folds[key].set_summary(text)
        self._has_valid_draft = False
        config = None
        self.match_button.hide()
        try:
            try:
                inputs = self._hydraulic_values()
            except ValueError as exc:
                self._hydro_key, self._hydro_result = None, None
                self.hydro_button.setEnabled(False)
                self.hydro_action.hide()
                self.hydro_status.setText(str(exc))
                set_role(self.hydro_status, "danger")
                raise
            self._check_hydraulics(inputs)
            spans = self._read_spans()
            values = self._geometry_values()
            preset = self.current_preset()
            key = preset["base_template_id"]
            self._suggested_template = key if self.rectangular else _template_for(values["R"], None, max(spans))
            if preset["scope"] == "builtin" and self._suggested_template != key:
                name = BODY_TEMPLATES[self._suggested_template]["display_name"]
                self.match_button.setText(f"切换为{name}")
                self.match_button.show()
            config = {"template_id": key, "overrides": values, "spans": spans,
                      "station_start": self.start, "station_end": self.end}
            if self.inset_check.isChecked():
                config["inlet_inset_m"], config["outlet_inset_m"] = self._read_bounds()
            grade = self.grade_edit.text().strip()
            if not grade:
                raise ValueError("请填写槽身混凝土等级")
            config["material_grade"] = grade
            if self.waterstop_check.isChecked() or self.saved.get("waterstop"):
                config["waterstop"] = {**(self.saved.get("waterstop") or {}), "enabled": self.waterstop_check.isChecked()}
            preview_asset = {**self.asset, "section": {**self.asset.get("section", {}), "aqueduct_body": config}}
            show_stop = self.waterstop_check.isChecked() and bool(body_waterstop_stations(preview_asset))
            for field in (self.stop_material, self.stop_length):
                self.stop_form.setRowVisible(field, show_stop and not self._waterstop_in_scope)
            if self.waterstop_check.isChecked():
                config["waterstop"]["material"] = self.stop_material.text().strip()
                if show_stop:
                    if not config["waterstop"]["material"]:
                        raise ValueError("请填写止水带材质")
                    raw = self.stop_length.text().strip()
                    try:
                        length = float(raw) if raw else None
                    except ValueError:
                        raise ValueError("单缝止水带长度须为正数") from None
                    if length is not None and (not math.isfinite(length) or length <= 0):
                        raise ValueError("单缝止水带长度须为正数")
                    if raw or "length_per_joint_m" in config["waterstop"]:
                        config["waterstop"]["length_per_joint_m"] = length
            if preset["scope"] != "builtin":
                config.update(adopted_preset_metadata(preset))
            result = preview_body_range(self.asset, config)
        except ValueError as exc:
            self._show_invalid_parameter(str(exc))
            self.apply_button.setEnabled(False)
            if hasattr(self,"copy_action"):
                self.copy_action.setEnabled(False)
            self.tie_warning.hide()
            self.pitch_button.hide()
            if self._result:
                self.notice.setText(f"{exc}。图表显示上次有效结果。")
                self._show_stale_preview(True)
            else:
                self.notice.setText(str(exc))
                self._draw_draft()
            self.notice.show()
            return
        self._has_valid_draft = True
        self._config, self._result = config, result
        self._preview_hydraulics = self._hydro_result
        self._show_stale_preview(False)
        previous = max(0, self.table.currentRow())
        rows = result["spans"]
        self.navigator.set_spans(rows)
        self.table.blockSignals(True)
        self.table.setRowCount(len(rows))
        for i, row in enumerate(rows):
            cells = [str(row["span_index"]), f"{row['net_length']:.3f}", *[f"{row[k]:.3f}"
                     for k in ("shell_m3", "ribs_m3", "haunches_m3", "ties_m3", "total_m3")]]
            tooltip = (f"{format_station(row['station_start'], self.prefix, fixed_precision=True)} ～ "
                       f"{format_station(row['station_end'], self.prefix, fixed_precision=True)}")
            for j, value in enumerate(cells):
                item = self.table.item(i, j)
                if item is None:
                    item = QTableWidgetItem()
                    item.setTextAlignment(Qt.AlignCenter)
                    self.table.setItem(i, j, item)
                item.setText(value)
                item.setToolTip(tooltip)
        self.table.measure_columns()
        self.select_span(previous)
        self.table.blockSignals(False)
        self.total_label.setText(f"{len(rows)} 跨混凝土合计　{result['total_m3']:.3f} m³"
                                 f"　　 标准断面面积　{result['standard_area_m2']:.4f} m²")
        self._draw()
        self._update_tie_warning(rows)
        self.apply_button.setEnabled(True)
        if hasattr(self,"copy_action"):
            self.copy_action.setEnabled(True)

    def _draw_draft(self):
        key = self.current_preset()["base_template_id"]
        try:
            values = self._geometry_values()
            outline = body_section_outline(key, values)
        except ValueError:
            self.view.show_geometry([], {}, {})
        else:
            self.view.show_geometry(outline, values, {}, hydraulics=self._hydro_result, station_prefix=self.prefix)

    def _show_invalid_parameter(self, message):
        if "止水带材质" in message or "单缝止水带长度" in message:
            field = self.stop_material if "材质" in message else self.stop_length
            self._invalid_edit = field
            field.setStyleSheet("border:1px solid #BC472F")
            self.scroll.ensureWidgetVisible(field)
            field.setFocus()
            return
        key = next((key for key, edit in self.edits.items() if edit.accessibleName() in message), None)
        last = self._last_dimension
        if (not key and last in self._fold_for and any(last.startswith(prefix) and label in message
                for prefix, label in (("Haunch", "加腋"), ("End", "端肋"), ("Lip", "顶梁"),
                                      ("Walk", "人行板"), ("Tie", "拉杆")))):
            key = last
        if not key:
            key = next((key for word, key in (("端肋与加腋长度", "HaunchL"), ("端肋", "EndT"), ("加腋", "HaunchL"), ("顶梁", "Wing"),
                                              ("人行板", "WalkIn"), ("底部加厚", "BottomFlat"))
                        if word in message), None)
        if key and key in self._fold_for:
            was_closed = not self._fold_for[key].isChecked()
            self._fold_for[key].setChecked(True)
            self.edits[key].setStyleSheet("border:1px solid #BC472F;")
            self._invalid_edit = self.edits[key]
            if was_closed and self.isVisible():
                self.focus_parameter(key)

    def _update_tie_warning(self, rows):
        warning = ""
        if self.tie_on.isChecked() and self._tie_code() in (0, 4, 5) and rows:
            shortest = min(row["span"] for row in rows)
            longest = max(row["span"] for row in rows)
            for row in rows:
                centers = row["tie_positions"]
                if len(centers) < 2:
                    continue
                spacing = centers[1]-centers[0]
                if spacing < .7 or (row["span"] == shortest and shortest/longest < .75):
                    warning = (f"第 {row['span_index']} 跨（{row['span']:g} m）实距 {spacing:.2f} m，"
                               "建议按控制间距均布。")
                    break
        self.tie_warning.setText(warning)
        self.tie_warning.setVisible(bool(warning))
        self.pitch_button.setVisible(bool(warning))

    def select_span(self, index):
        if self.table.rowCount():
            self.table.selectRow(max(0, min(index, self.table.rowCount()-1)))

    def _draw(self, *_):
        if not self._result or not self._result["spans"]:
            return
        key, values = self._config["template_id"], self._config["overrides"]
        cut = self.section_choice.currentData()
        end_flag = "EndOn_2" if cut == "end_rib" and not values["EndLink"] else "EndOn"
        if not values[end_flag]:
            cut = "standard"
        outline = body_section_outline(key, values, section=cut)
        row = self._result["spans"][max(0, self.table.currentRow())]
        self.navigator.current = max(0, self.table.currentRow())
        self.navigator.update()
        self.view.show_geometry(outline, values, row, cut, self._preview_hydraulics, station_prefix=self.prefix)
        positions = row["tie_positions"]
        text = f"第 {row['span_index']} 跨（净长 {row['net_length']:g} m） · {len(positions)} 根"
        if positions:
            if len(positions) >= 2:
                distances = [b-a for a, b in zip(positions, positions[1:])]
                low, high = min(distances), max(distances)
                step = f"{low:.2f}" if high-low < 1e-7 else f"{low:.2f}～{high:.2f}"
                text += f" · 实距 {step} m"
            first, last = positions[0], row["net_length"]-positions[-1]
            if abs(first-last) < 1e-7:
                text += f" · 两端距端面 {first:.2f} m"
            else:
                text += f" · 首末端距 {first:.2f} / {last:.2f} m"
        self.tie_summary.setText(text)

    def _highlight(self, key):
        if key.startswith("End") and key not in ("EndLink", "EndOn", "EndOn_2"):
            on_linked_end = self.switches["EndLink"].isChecked() and self.section_choice.currentData() == "end_rib"
            cut = "end_rib" if key.endswith("_2") or on_linked_end else "start_rib"
        elif key.removesuffix("_R") in {k for k, _ in _BEAM} | {"BottomT", "BottomFlat"}:
            cut = "standard"
        else:
            cut = self.section_choice.currentData()
        self.section_choice.setCurrentIndex(self.section_choice.findData(cut))
        self.view.set_highlighted_parameter(key)

    def eventFilter(self, watched, event):
        if event.type() == QEvent.FocusIn and watched in self._field_keys:
            self._highlight(self._field_keys[watched])
        return super().eventFilter(watched, event)

    def focus_parameter(self, key):
        edit = self.tie_positions if key == "TiePositions" else self.edits.get(key)
        if edit is None:
            return
        fold = self._fold_for.get(key)
        if fold:
            fold.setChecked(True)
        self._highlight(key)
        edit.setFocus(Qt.OtherFocusReason)
        edit.selectAll()
        self.scroll.ensureWidgetVisible(edit)
        QTimer.singleShot(0, self, lambda: self.scroll.ensureWidgetVisible(edit))

    def validated_asset(self):
        """Build the adopted asset from the current form for Apply and the copy preview."""
        self.refresh()
        if not self._has_valid_draft:
            return
        values = self._hydraulic_values()
        complete = all(k in values for k, _ in _HYDRO_FIELDS)
        mode = self.hydraulic_mode if complete else "manual"
        if mode == "fixed":
            values["manual_"+self.net_key] = self._config["overrides"][self.net_key]
        self._config.update(hydraulic_mode=mode, hydraulics=values, hydraulic_result=self._hydro_result)
        if self._hydro_error:
            self._config["hydraulic_refresh_error"] = self._hydro_error
        old_fields = set(self.saved.get("hydraulic_user_input_fields") or ())
        edited = {k for k in self.hydro_edits if values.get(k) != self._hydro_source.get(k)
                  or (k in old_fields and values.get(k) == self.saved.get("hydraulics", {}).get(k))}
        if mode == "fixed":
            edited.add("manual_"+self.net_key)
        if edited:
            self._config["hydraulic_user_input_fields"] = sorted(edited)
        section = {**self.asset.get("section", {}), "aqueduct_body": deepcopy(self._config)}
        try:
            validate_body_components({**self.asset, "section": section})
        except ValueError as exc:
            self.notice.setText(str(exc))
            self.notice.show()
            return
        return {**self.asset, "section": section}

    def _apply(self):
        updated = self.validated_asset()
        if updated is not None:
            self.asset = updated
            self.accept()

    def _form_signature(self):
        edits = [*self.edits.values(),*self.hydro_edits.values(),self.spans_edit,self.inlet_inset,self.outlet_inset,
                 self.grade_edit,self.tie_positions,self.stop_material,self.stop_length]
        switches = [*self.switches.values(),self.tie_on,self.first_distance,self.inset_check,self.waterstop_check]
        return ([w.text() for w in edits],[w.isChecked() for w in switches],self.tie_mode.currentData(),
                self.end_distance.currentData(),self.template_choice.currentData(),deepcopy(self.project_presets),deepcopy(self._catalogs["local"]))

    def accept(self):
        from 土石方计算.services.aqueduct_body_presets import local_presets_path
        def by_id(items):
            return {r["preset_id"]:r for r in items}
        try:
            if getattr(self, "before_apply", None):
                self.before_apply()
            commit_local_preset_changes(local_presets_path(),by_id(self._initial_local),by_id(self._catalogs["local"]),
                                        list_local_presets,as_list=True)
        except (OSError, ValueError) as error:
            self.notice.setText(str(error))
            self.notice.show()
            return
        self._initial_local = deepcopy(self._catalogs["local"])
        super().accept()

    def reject(self):
        from .aqueduct_widgets import confirm_aqueduct_change
        if self.isVisible() and self._form_signature() != self._initial_form and not confirm_aqueduct_change(
                self,"放弃本次修改？","槽身参数、布跨和工程预设尚未应用。","放弃修改"):
            return
        super().reject()

    def done(self, result):
        self.timer.stop()
        super().done(result)
