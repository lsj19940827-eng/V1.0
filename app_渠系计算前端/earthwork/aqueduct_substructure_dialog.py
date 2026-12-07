"""施工图下部结构编辑器。草稿保存设计输入，表格和图形共用本次生成的逐墩成果。"""
from copy import deepcopy
import math
import re
import uuid
from bisect import bisect_left, bisect_right
from itertools import accumulate

from PySide6.QtCore import QEvent, Qt, QThreadPool, QTimer
from app_渠系计算前端.styles import fluent_select
from PySide6.QtGui import QColor, QKeySequence, QPalette, QShortcut
from qfluentwidgets import FluentIcon
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout,
    QGraphicsOpacityEffect, QGroupBox, QHeaderView, QHBoxLayout, QLabel, QLayout, QLineEdit, QMenu, QPlainTextEdit, QPushButton,
    QScrollArea, QSizePolicy, QStyledItemDelegate, QSplitter, QStackedWidget, QTabBar, QTableWidget, QTableWidgetItem,
    QTabWidget, QToolButton, QVBoxLayout, QWidget,
)

from 土石方计算.services.aqueduct_body_supports import body_support_interfaces, body_support_stations
from 土石方计算.services.aqueduct_body_presets import reference_spans
from 土石方计算.services.aqueduct_frames import generate_aqueduct_frames
from 土石方计算.services.aqueduct_substructure_generation import project_preset
from 土石方计算.services.aqueduct_substructure_presets import (
    DIMENSION_LABELS as _NAMES, SIDES, apply_pier_overrides, builtin_presets, default_layout, save_custom_preset,
)
from 土石方计算.services.section_scheme_bindings import format_station, parse_station
from .aqueduct_substructure_view import AqueductSubstructureView
from .aqueduct_pit_preview import PitEstimateJob
from .aqueduct_results import STEEP_PIT_REACH_M, centerline_pit_reach
from .aqueduct_substructure_library import local_presets
from 土石方计算.services.aqueduct_body_presets import commit_local_preset_changes
from .aqueduct_widgets import CollapsibleSection, align_form_labels, order_dialog_actions
from .theme import WORKBENCH_STYLE, PRIMARY_PRESSED, TINT, set_role, set_state



_MAIN = {"col_spacing_y","col_spacing_x","col_width_y","col_depth_x","cap_width_y","cap_depth_x",
         "beam_y_height","beam_clear_vertical","tiers","cap_length_x","cap_thickness","pile_diameter",
         "pile_spacing_y","pile_spacing_x","tie_beam_width_x","tie_beam_height","width_y","length_x","thickness"}
_ROW_KEYS = {5:"frame_height_m", 6:"foundation_bottom_elevation", 7:"beam_tiers", 8:"pile_length_m"}
_ELEVATIONS = (("按地质条件建基","weathering"), ("指定排架高","explicit_height"),
               ("指定建基面高程","explicit_base_elevation"), ("基础顶相对地面高差","ground_offset"))


def _text(value):
    if value is None:
        return ""
    if isinstance(value,float):
        return f"{value:.3f}".rstrip("0").rstrip(".") or "0"
    return str(value)


def _num(value, label, integer=False):
    try:
        n = float(value)
        if not math.isfinite(n) or integer and n != int(n):
            raise ValueError
        return int(n) if integer else n
    except (ValueError, TypeError, OverflowError) as error:
        raise ValueError(f"请填写有效的{label}") from error


def _combo(choices, value=None):
    widget = QComboBox()
    for label, key in choices:
        widget.addItem(label,key)
    i = widget.findData(value)
    if i >= 0:
        widget.setCurrentIndex(i)
    return widget


class _InheritedPitValues(QStyledItemDelegate):
    def initStyleOption(self, option, index):
        super().initStyleOption(option, index)
        if not option.text and index.data(Qt.UserRole) is not None:
            option.text = index.data(Qt.UserRole)
            option.palette.setColor(QPalette.Text, QColor("#667888"))


def _group(parent_layout, title, *, folded=False, summary="", summaries=None):
    box = CollapsibleSection(title, summary) if folded else QGroupBox(title)
    box.setSizePolicy(QSizePolicy.Preferred,QSizePolicy.Maximum)
    if summaries is not None:
        summaries[title] = box
    content = box.content if folded else box
    form = QFormLayout(content)
    toggle = box.header_button() if folded else None
    content.expand_toggle = toggle
    parent_layout.addWidget(box)
    return form, toggle


class AqueductSubstructureDialog(QDialog):
    def __init__(self, asset, tin=None, *, alignment=None, station_prefix="K", initial_component="columns", initial_pier=0, parent=None):
        super().__init__(parent)
        self.asset = deepcopy(asset)
        self._source, self._tin, self._alignment = deepcopy(asset), tin, alignment
        self._station_offset = float(asset.get("station_offset",0.))
        self._station_prefix = station_prefix or "K"
        self.initial_component = initial_component
        saved = asset.get("section",{}).get("aqueduct_frame_layout") or {}
        self._local_error = None
        try:
            self._local_records = local_presets()
        except (ValueError,OSError) as error:
            self._local_records = {}
            self._local_error = str(error)
        self._initial_local = deepcopy(self._local_records)
        self._already_adopted = saved.get("schema_version")==2
        self._cfg = deepcopy(saved) if saved.get("schema_version")==2 else default_layout()
        self._rows = self._cfg.pop("generated_snapshot",{}).get("piers",[])
        self._actual_by_station = {r["station"]:r for r in self._rows}
        self._last_models = {r["station"]:r["preset_id"] for r in self._rows}
        self._pier_archive = {}
        self._undo_layouts, self._redo_layouts = [], []
        if saved.get("schema_version") != 2:
            weathering = saved.get("weathering_foundation") or {}
            for key in ("strong_top_depth_m","strong_bottom_depth_m","weak_bottom_depth_m","bearing_layer"):
                if weathering.get(key) is not None:
                    self._cfg["geology"][key] = weathering[key]
            if weathering.get("strong_top_depth_m") is not None:
                self._cfg["geology"]["overburden_thickness_m"] = weathering["strong_top_depth_m"]
            if saved.get("layout_id"):
                self._cfg["layout_id"] = saved["layout_id"]
            stations = sorted({c["station"] for c in saved.get("generated_snapshot",{}).get("columns",[])}
                              or set(saved.get("stations",[])))
            if not stations:
                stations = [s-self._station_offset for s in body_support_stations(asset,include_ends=True)]
                self._draft_source = "槽身布跨" if stations else "15 m 标准跨"
                if not stations:
                    start,end = (asset[k]-self._station_offset for k in ("station_start","station_end"))
                    spans = reference_spans(end-start,15)
                    stations = [start+length for length in accumulate(spans,initial=0.)]
                    stations[-1] = end
                self._cfg["piers"] = [dict(station=s, label=f"{i+1}#", pier_id=f"pier-{s:.12g}",
                    preset_id="YDS_END_BASE" if i in (0,len(stations)-1) else "auto", overrides={})
                    for i,s in enumerate(stations)]
            self._cfg["stations"] = stations
        self._manual_rib_depth = _text(self._cfg["top_interface"].get("invert_to_rib_bottom_m"))
        self._busy = True
        self._global_edits, self._param_edits, self._toggles = {}, {}, {}
        self._global_summaries = {}
        self._pier = initial_pier
        self._revision, self._job, self._pit_estimates, self._pit_error = 0,None,{},""
        self.finished.connect(lambda _: self._cancel_estimate())
        self._timer = QTimer(self, singleShot=True, interval=120)
        self._timer.timeout.connect(self.preview)
        self.setWindowTitle("渡槽 · 排架与基础")
        self.setStyleSheet(WORKBENCH_STYLE)
        root = QVBoxLayout(self)
        header = QHBoxLayout()
        self.identity = set_role(QLabel(asset.get("name") or "渡槽"),"objectTitle")
        header.addWidget(self.identity)
        extent = (f"{format_station(asset['station_start'], self._station_prefix, fixed_precision=True)} ～ "
                  f"{format_station(asset['station_end'], self._station_prefix, fixed_precision=True)}　全长 {_text(asset['station_end']-asset['station_start'])} m")
        header.addWidget(set_role(QLabel(extent),"muted"),1)
        self.reference = QPushButton("标准工程参考预设")
        self.reference_menu = QMenu(self.reference)
        self.reference.setMenu(self.reference_menu)
        header.addWidget(self.reference)
        self.manage_presets_button = QPushButton("管理构造预设…")
        self.manage_presets_button.clicked.connect(self._manage_presets)
        save_preset = QPushButton("将当前下部构造存为预设…")
        save_preset.clicked.connect(self._save_current_preset)
        header.addWidget(save_preset)
        header.addWidget(self.manage_presets_button)
        self.body_stations_button = QPushButton("按槽身布跨同步支承")
        self.body_stations_button.setEnabled(bool(body_support_stations(self.asset,include_ends=True)))
        self.body_stations_button.clicked.connect(lambda: self._confirm_overwrite("同步槽身支承", self.read_body_stations))
        self.include_ends = QCheckBox("含首末端部支承")
        from 土石方计算.services.aqueduct_body_supports import layout_includes_end_supports
        self.include_ends.setChecked(layout_includes_end_supports(asset) if self._already_adopted else True)
        self.include_ends.setVisible(self.body_stations_button.isEnabled())
        self.include_ends.toggled.connect(self._toggle_end_supports)
        header.addWidget(self.include_ends)
        header.addWidget(self.body_stations_button)
        root.addLayout(header)
        if hasattr(self,"_draft_source"):
            self.draft_note = QLabel(f"已按{self._draft_source}生成初拟方案，请按地勘核改地质埋深")
            self.draft_note.setStyleSheet(f"background:{TINT};color:{PRIMARY_PRESSED};padding:4px 8px;border-radius:4px")
            root.addWidget(self.draft_note)
        split = QSplitter(Qt.Horizontal)
        root.addWidget(split,1)
        self.left_tabs = QTabWidget()
        split.addWidget(self.left_tabs)
        self.scroll = set_role(QScrollArea(),"editorScroll")
        self.scroll.setWidgetResizable(True)
        pane = QWidget()
        self.left = QVBoxLayout(pane)
        self.left.setSizeConstraint(QLayout.SetMinAndMaxSize)
        self.scroll.setWidget(pane)
        self.left_tabs.addTab(self.scroll,"全线布置与地质")
        self._build_position()
        self._build_conditions()
        self.left.addStretch()
        self.pier_scroll = set_role(QScrollArea(),"editorScroll")
        self.pier_scroll.setWidgetResizable(True)
        self.left_tabs.addTab(self.pier_scroll,"当前墩构造")
        pier_page = QWidget()
        self.pier_layout = QVBoxLayout(pier_page)
        self.pier_layout.setSizeConstraint(QLayout.SetMinAndMaxSize)
        self.parameter_pane = QWidget()
        self.pier_layout.addWidget(self.parameter_pane)
        self.pier_layout.addStretch()
        self.pier_scroll.setWidget(pier_page)
        right = QWidget()
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(0,0,0,0)
        self.views = QTabBar()
        self.views.addTab("全线纵剖总装图")
        self.views.addTab("当前墩三视图")
        self.views.addTab("当前墩基坑剖面")
        set_role(self.views,"segmented")
        right_layout.addWidget(self.views)
        self.view = AqueductSubstructureView()
        self.view.set_site(self.asset, self._tin, self._alignment)
        self.views.currentChanged.connect(lambda i: self.view.set_mode(("profile","pier","pit")[i]))
        self.view.set_mode("profile")
        self.view.parameterRequested.connect(self.focus_parameter)
        split_right = QSplitter(Qt.Vertical)
        split_right.addWidget(self.view)
        lower = QWidget()
        lower_layout = QVBoxLayout(lower)
        lower_layout.setContentsMargins(0,0,0,0)
        self.ledger = QLabel()
        self.ledger.setWordWrap(True)
        lower_layout.addWidget(self.ledger)
        self.filter = QCheckBox("仅显示有提示的墩")
        self.filter.toggled.connect(self._filter_rows)
        tools = QHBoxLayout()
        tools.addWidget(self.filter)
        tools.addStretch()
        batch = QPushButton("批量修改所选墩")
        batch.clicked.connect(lambda: self._batch_menu(self.table.viewport().mapFromGlobal(batch.mapToGlobal(batch.rect().bottomLeft()))))
        tools.addWidget(batch)
        self.column_button = QPushButton("显示列设置")
        tools.addWidget(self.column_button)
        lower_layout.addLayout(tools)
        self.table = QTableWidget(0,13)
        self.table.setHorizontalHeaderLabels(["墩号","中心桩号","型式","槽底 / 排架顶","地面 / 基础顶",
                                             "H (m)","建基面 (m)","层数","桩长 (m)","排架砼","基础砼","校核","基坑挖方 m³"])
        for col in (2,*_ROW_KEYS):
            header_item = self.table.horizontalHeaderItem(col)
            header_item.setIcon(FluentIcon.EDIT.icon())
            header_item.setToolTip("可编辑 · 选中多墩后可右键批量修改")
        self.table.verticalHeader().hide()
        self.table.setAlternatingRowColors(True)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._batch_menu)
        for i in (3,4,9,10):
            self.table.hideColumn(i)
        columns = QMenu(self.column_button)
        self.column_button.setMenu(columns)
        for index in (3,4,9,10):
            action = columns.addAction(self.table.horizontalHeaderItem(index).text())
            action.setCheckable(True)
            action.toggled.connect(lambda show, i=index: self.table.setColumnHidden(i, not show))
        hdr = self.table.horizontalHeader()
        hdr.setMinimumSectionSize(29)
        hdr.setSectionResizeMode(QHeaderView.Stretch)
        for col,width in ((0,40),(1,103),(5,62),(6,86),(7,52),(8,72),(11,57),(12,92)):
            hdr.setSectionResizeMode(col,QHeaderView.Interactive)
            self.table.setColumnWidth(col,width)
        hdr.moveSection(hdr.visualIndex(12),hdr.visualIndex(11))
        lower_layout.addWidget(self.table)
        split_right.addWidget(lower)
        split_right.setSizes([390,290])
        right_layout.addWidget(split_right,1)
        split.addWidget(right)
        split.setStretchFactor(1,1)
        split.setSizes([420,830])
        self.table.currentCellChanged.connect(self._select)
        self.table.itemChanged.connect(self._row_edited)
        self.view.pierRequested.connect(self.table.selectRow)
        self.view.pierActivated.connect(self._open_pier)
        bar = QHBoxLayout()
        self.status_label = QLabel()
        self.status_label.setWordWrap(True)
        bar.addWidget(self.status_label,1)
        self.issue_button = QPushButton("定位校核提示")
        self.issue_button.clicked.connect(self._next_warning)
        bar.addWidget(self.issue_button)
        self.advice_button = QPushButton("采纳当前墩构造建议")
        self.advice_button.clicked.connect(self._accept_advice)
        bar.addWidget(self.advice_button)
        self.undo_layout_button = QPushButton("撤销上一步")
        self.undo_layout_button.clicked.connect(lambda: self._step_layout_history(False))
        self.undo_layout_button.setEnabled(False)
        bar.insertWidget(0,self.undo_layout_button)
        for sequence,redo in ((QKeySequence.Undo,False),(QKeySequence.Redo,True)):
            shortcut = QShortcut(sequence,self)
            shortcut.activated.connect(lambda use_redo=redo: self._undo_focused_edit(use_redo))
        root.addLayout(bar)
        self.buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.ok = self.buttons.button(QDialogButtonBox.Ok)
        order_dialog_actions(self.buttons)
        self.reuse_selection = {}
        self.select_reuse_targets = None
        self.reuse_button = self.buttons.addButton("应用并复用下部结构…", QDialogButtonBox.ActionRole)
        self.reuse_button.hide()
        self.reuse_button.clicked.connect(self._apply_and_reuse)
        self.buttons.accepted.connect(self.apply)
        self.buttons.rejected.connect(self.reject)
        root.addWidget(self.buttons)
        screen = self.screen().availableGeometry()
        self.resize(min(1390,screen.width()-24),min(865,screen.height()-48))
        self._stale_effects = []
        for widget in (self.view, self.table):
            effect = QGraphicsOpacityEffect(widget)
            effect.setOpacity(.55)
            effect.setEnabled(False)
            widget.setGraphicsEffect(effect)
            self._stale_effects.append(effect)
        self._busy = False
        self._set_stations(self._cfg.get("stations",[]))
        self.preview()
        self._initial_layout = self._edit_signature()
        self._last_edit = self._initial_layout
        self._restoring_history = False
        self._focus_app = QApplication.instance()
        if self._focus_app is not None:
            self._focus_app.focusChanged.connect(self._finish_text_edit)
            self.finished.connect(self._disconnect_focus_watcher)
        for form in self.findChildren(QFormLayout):
            align_form_labels(form)
        if initial_component=="foundation" and self._draft():
            QTimer.singleShot(0,self._focus_foundation)

    def _choices(self, automatic=False):
        available = {**builtin_presets(),**self._cfg.get("custom_presets",{})}
        templates = {**available,**self._cfg.get("preset_snapshots",{})}
        choices = [(p["name"] if k in available else p["name"]+"（已采用）",k) for k,p in templates.items()]
        return ([("按全线规则","auto")] if automatic else []) + choices

    def _open_pier(self,index):
        self.table.selectRow(index)
        self.left_tabs.setCurrentIndex(1)
        self.views.setCurrentIndex(1)

    def _next_warning(self):
        rows = [i for i,r in enumerate(self._rows) if self._warnings(r)]
        if rows:
            index = next((i for i in rows if i>self._pier),rows[0])
            self.table.selectRow(index)
            self.views.setCurrentIndex(2 if any("陡坡" in msg for msg in self._warnings(self._rows[index])) else 1)
            self.status_label.setText(self._rows[index]["label"]+"　"+"；".join(self._warnings(self._rows[index])))

    def _global(self, form, path, label, *, optional=False):
        value = self._cfg
        for key in path.split("."):
            value = value.get(key) if isinstance(value,dict) else None
        edit = QLineEdit(_text(value))
        if optional:
            edit.setPlaceholderText("可选")
        self._global_edits[path] = (edit, label, optional)
        edit.setProperty("substructureField",path)
        edit.installEventFilter(self)
        edit.textChanged.connect(self._queue)
        form.addRow(label,edit)
        return edit

    def _build_position(self):
        f,_ = _group(self.left,"支承定位与顶部接口")
        self.reference_button = self.reference_menu.addAction("山区高排架混合基础参考参数", lambda: self._confirm_overwrite("采用参考参数", self._use_reference))
        self.reference_layout_button = self.reference_menu.addAction("206 m · 16 墩参考布置", lambda: self._confirm_overwrite("采用 16 墩布置", self._read_reference_layout))
        same_extent = math.isclose(self.asset["station_end"]-self.asset["station_start"],206.,abs_tol=1e-6)
        self.reference_layout_button.setVisible(same_extent)
        self.reference_layout_button.setToolTip("按施工图采用逐墩型式、排架高及 13 m 设计桩长")
        self.position_mode = _combo([("逐排指定桩号","explicit"),("等间距","interval")],self._cfg.get("mode"))
        f.addRow("支承定位",self.position_mode)
        self.station_pages = QStackedWidget()
        self.stations_edit = QPlainTextEdit()
        self.stations_edit.setMaximumHeight(62)
        self.stations_edit.setPlaceholderText("每行或用逗号输入中心桩号")
        self.station_pages.addWidget(self.stations_edit)
        interval = QWidget()
        line = QFormLayout(interval)
        self.start_edit,self.end_edit,self.spacing_edit = QLineEdit(),QLineEdit(),QLineEdit()
        for widget,key,label in ((self.start_edit,"station_start","首排中心"),(self.end_edit,"station_end","末排上限"),
                                 (self.spacing_edit,"spacing","间距 m")):
            value = self._cfg.get(key)
            if value is None:
                value = 15. if key=="spacing" else self.asset[key] - self._station_offset
            widget.setText(self._station_label(value) if key != "spacing" else _text(value))
            line.addRow(label,widget)
        self.station_pages.addWidget(interval)
        self.position_mode.currentIndexChanged.connect(self.station_pages.setCurrentIndex)
        self.station_pages.setCurrentIndex(self.position_mode.currentIndex())
        def fit_station_page(index):
            height = 66 if index==0 else interval.sizeHint().height()
            self.station_pages.setFixedHeight(height)
        self.position_mode.currentIndexChanged.connect(fit_station_page)
        fit_station_page(self.position_mode.currentIndex())
        self.position_mode.currentIndexChanged.connect(self._queue)
        self.stations_edit.textChanged.connect(self._queue)
        for edit in (self.start_edit,self.end_edit,self.spacing_edit):
            edit.textChanged.connect(self._queue)
        f.addRow(self.station_pages)
        self.rib_edit = self._global(f,"top_interface.invert_to_rib_bottom_m","槽内底至端肋底 m")
        self._global(f,"top_interface.bearing_and_pad_height_m","支座与垫石总高 m")
        self.sync = QCheckBox("随槽身同步端肋底和双脚中心距")
        has_interface = bool(body_support_interfaces(self.asset))
        self.sync.setChecked(bool(self._cfg["top_interface"].get("sync_from_body",False) and has_interface))
        self.sync.setVisible(has_interface)
        self.sync.toggled.connect(self._switch_interface)
        self.rib_edit.textEdited.connect(lambda text: setattr(self,"_manual_rib_depth",text))
        self.sync.toggled.connect(lambda checked: self.rib_edit.setDisabled(checked and has_interface))
        self.rib_edit.setDisabled(self.sync.isChecked() and has_interface)
        f.addRow(self.sync)
        f,_ = _group(self.left,"支座及垫石构造",folded=True,summaries=self._global_summaries,summary=f"每墩 {self._cfg['top_interface']['bearing_pad_count']} 套")
        for key,label in (("bearing_pad_count","支座套数"),("bearing_pad_length_m","垫石顺长 m"),
                          ("bearing_pad_width_m","垫石横宽 m"),("bearing_design_capacity_mn","竖向承载力 MN")):
            self._global(f,"top_interface."+key,label)
        bearing_form = f
        bearing = self._global(f,"top_interface.bearing_height_m","厂家支座高（m，可选）",optional=True)
        self._global(f,"top_interface.bearing_pad_grade","垫石混凝土等级",optional=True)
        self.pad = QCheckBox("单计垫石混凝土")
        self.pad.setChecked(self._cfg["top_interface"].get("bearing_pad_include_in_concrete",False))
        self.pad.toggled.connect(self._queue)
        f.addRow(self.pad)
        def bearing_label(checked):
            bearing_form.labelForField(bearing).setText("实际支座高度（m，必填）" if checked else "厂家支座高（m，可选）")
        self.pad.toggled.connect(bearing_label)
        bearing_label(self.pad.isChecked())

    def _build_conditions(self):
        f,_ = _group(self.left,"地质条件与选型")
        rules = self._cfg["auto_selection_rules"]
        selections = [("按排架高与覆盖层自动分档","auto"),("按统一型式","fixed")]
        self.selection = _combo(selections,"auto" if rules.get("enabled") else "fixed")
        self.uniform = _combo(self._choices(),rules.get("uniform_preset"))
        f.addRow("全线选型",self.selection)
        f.addRow("统一型式",self.uniform)
        f.setRowVisible(self.uniform, self.selection.currentData()=="fixed")
        self.selection.currentIndexChanged.connect(lambda _, form=f: form.setRowVisible(self.uniform,self.selection.currentData()=="fixed"))
        self.selection.currentIndexChanged.connect(self._queue)
        self.uniform.currentIndexChanged.connect(self._queue)
        self._global(f,"geology.strong_top_depth_m","强风化顶埋深（成孔）m")
        self._global(f,"geology.strong_bottom_depth_m","弱风化顶埋深 m")
        self._global(f,"geology.weak_bottom_depth_m","弱风化底埋深 m",optional=True)
        self.bearing_layer = _combo([("强风化","strong"),("弱风化","weak")],self._cfg["geology"].get("bearing_layer","strong"))
        self.bearing_layer.currentIndexChanged.connect(self._queue)
        f.addRow("板基持力层",self.bearing_layer)
        self._global(f,"geology.overburden_thickness_m","基坑覆盖层厚（兼作选型）m")
        self._global(f,"auto_selection_rules.pile_switch_overburden_m","桩基切换厚度 m")
        f,_ = _group(self.left,"高度分档与地质控制",folded=True,summaries=self._global_summaries,summary=f"{len(rules['bands'])} 档")
        self.bands = QTableWidget(len(rules["bands"]),3)
        self.bands.setHorizontalHeaderLabels(["H 上限 m","浅覆盖层","厚覆盖层"])
        self.bands.verticalHeader().hide()
        self.bands.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.bands.setMaximumHeight(128)
        for i,band in enumerate(rules["bands"]):
            self.bands.setItem(i,0,QTableWidgetItem(_text(band["max_H_m"])))
            for j,key in enumerate(("spread_preset","pile_preset"),1):
                c = _combo(self._choices(),band[key])
                self.bands.setCellWidget(i,j,c)
                c.currentIndexChanged.connect(self._queue)
        self.bands.itemChanged.connect(self._queue)
        f.addRow(self.bands)
        self.q4_zones = QPlainTextEdit()
        self.q4_zones.setMaximumHeight(58)
        self.q4_zones.setPlaceholderText("每行一段，例如 K14+560 ～ K14+673")
        self.q4_zones.setPlainText("\n".join(
            f"{self._station_label(zone['station_start'])} ～ {self._station_label(zone['station_end'])}"
            for zone in rules.get("q4_zones",[])))
        self.q4_zones.textChanged.connect(self._queue)
        f.addRow("第四系厚覆盖层桩基段（Q₄）",self.q4_zones)
        self.q4_zones.setToolTip("填写采用桩基的第四系厚覆盖层起止桩号。")
        self.slope_check = QCheckBox("陡坡段扩大基础自动加深判别")
        self.slope_check.setToolTip("按基岩高差、入岩深度和下坡水平覆岩校核建基面。")
        self.slope_check.setChecked(self._cfg["geology"]["bedrock_slope_check"]["enabled"])
        self.slope_check.toggled.connect(self._queue)
        f.addRow(self.slope_check)
        for k,l in (("slope_diff_threshold_m","顺槽高差阈值"),("flat_embedment_m","平坡入岩"),
                    ("slope_center_embedment_m","中心入岩"),("slope_edge_embedment_m","边缘入岩"),
                    ("slope_horizontal_cover_m","下坡水平覆岩")):
            field = self._global(f,"geology.bedrock_slope_check."+k,l+" m")
            f.setRowVisible(field, self.slope_check.isChecked())
            self.slope_check.toggled.connect(lambda checked, form=f, w=field: form.setRowVisible(w, checked))
        for k,l in (("min_socket_depth_m","最小嵌岩深"),("min_pile_length_m","最短桩长"),
                    ("length_round_step_m","桩长取整模数")):
            self._global(f,"geology.pile_rock_socket."+k,l+" m")
        f,_ = _group(self.left,"四侧基坑与回填",folded=True,summaries=self._global_summaries,summary="工作面、坡比、回填顶")
        self.pit_table = self._pit_table(self._cfg["pit_defaults"])
        self.pit_table.itemChanged.connect(self._queue)
        f.addRow(self.pit_table)
        self._global(f,"pit_defaults.backfill_top_clearance_below_frame_top_m","回填顶低于排架顶 m")

    @staticmethod
    def _pit_table(pit, inherited=None):
        t = QTableWidget(4,3)
        t.setVerticalHeaderLabels(["左侧","右侧","前侧","后侧"])
        t.setHorizontalHeaderLabels(["工作面 m","覆盖层 1:m","基岩 1:m"])
        t.setMaximumHeight(148)
        t.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        if inherited:
            t.setItemDelegate(_InheritedPitValues(t))
        for i,side in enumerate(SIDES):
            for j,key in enumerate(("working_space","overburden_slope","rock_slope")):
                item = QTableWidgetItem(_text(pit.get(key,{}).get(side)))
                if inherited:
                    item.setData(Qt.UserRole, _text(inherited[key][side]))
                t.setItem(i,j,item)
        return t

    def _queue(self,*_):
        if not self._busy:
            self._timer.start()

    def _cancel_estimate(self):
        if self._job:
            self._job.cancel.set()
            self._job = None

    def _edit_signature(self):
        try:
            return deepcopy(self.layout_values())
        except (KeyError,TypeError,ValueError):
            config = deepcopy(self._cfg)
            config["_raw_form"] = {
                "stations": self.stations_edit.toPlainText(), "q4": self.q4_zones.toPlainText(),
                "interval": [w.text() for w in (self.start_edit,self.end_edit,self.spacing_edit)],
                "globals": {k:w.text() for k,(w,_,_) in self._global_edits.items()},
                "choices": [w.currentData() for w in (self.position_mode,self.selection,self.uniform,self.bearing_layer)],
                "flags": [w.isChecked() for w in (self.include_ends,self.sync,self.pad,self.slope_check)],
                "bands": [(self.bands.item(i,0).text(),self.bands.cellWidget(i,1).currentData(),self.bands.cellWidget(i,2).currentData())
                          for i in range(self.bands.rowCount())],
                "pit": [[self.pit_table.item(i,j).text() for j in range(3)] for i in range(len(SIDES))],
            }
            return config

    def reject(self):
        from .aqueduct_widgets import confirm_aqueduct_change
        if self.isVisible() and (self._edit_signature() != self._initial_layout or self._local_records!=self._initial_local) and not confirm_aqueduct_change(
                self,"放弃本次修改？","逐墩参数、全线布置与工程预设尚未应用。","放弃修改"):
            return
        super().reject()

    def _toggle_end_supports(self, enabled):
        if self._busy or not self.body_stations_button.isEnabled():
            return
        def set_flag(value):
            previous = self.include_ends.blockSignals(True)
            self.include_ends.setChecked(value)
            self.include_ends.blockSignals(previous)
        set_flag(not enabled)
        def adopt():
            set_flag(enabled)
            self.read_body_stations()
        self._confirm_overwrite("同步端部支承", adopt)

    def _confirm_overwrite(self, title, action):
        from .aqueduct_widgets import confirm_aqueduct_change
        from .undo_feedback import offer_undo
        count = len(self._cfg.get("piers", ()))
        before = self._edit_signature()
        if self.isVisible() and not confirm_aqueduct_change(self,title,f"将更新当前渡槽的布置或构造参数，当前共 {count} 处支承。",title):
            return
        self._checkpoint(before)
        action()
        after = self._edit_signature()
        offer_undo(self, f"已{title}（原有 {count} 墩）",lambda: self._edit_signature()==after and self._step_layout_history(False), shortcut=False)

    def _checkpoint(self, before=None):
        prior = before if before is not None else self._edit_signature()
        if prior is not None and (not self._undo_layouts or prior != self._undo_layouts[-1]):
            self._undo_layouts.append(prior)
            del self._undo_layouts[:-20]
            self._redo_layouts.clear()
            self.undo_layout_button.setEnabled(True)

    def _disconnect_focus_watcher(self, *_):
        if getattr(self, "_focus_app", None) is not None:
            try:
                self._focus_app.focusChanged.disconnect(self._finish_text_edit)
            except (RuntimeError, TypeError):
                pass
            self._focus_app = None

    def _finish_text_edit(self, previous, current):
        from shiboken6 import isValid
        if not isValid(self) or previous is None or not isValid(previous):
            return
        if isinstance(previous, (QLineEdit, QPlainTextEdit)) and self.isAncestorOf(previous):
            self._record_completed_edit()

    def _undo_focused_edit(self, redo):
        field = self.focusWidget()
        if isinstance(field, (QLineEdit, QPlainTextEdit)) and not field.isReadOnly():
            document = field.document() if isinstance(field, QPlainTextEdit) else field
            if document.isRedoAvailable() if redo else document.isUndoAvailable():
                (field.redo if redo else field.undo)()
                return
        self._step_layout_history(redo)

    def _step_layout_history(self, redo):
        self._record_completed_edit()
        history, back = (self._redo_layouts,self._undo_layouts) if redo else (self._undo_layouts,self._redo_layouts)
        if not history:
            return False
        current = self._edit_signature()
        if current is not None:
            back.append(current)
        restore = history.pop()
        self._timer.stop()
        self._restoring_history = True
        try:
            self._load_layout(restore)
            self._last_edit = self._edit_signature()
        finally:
            self._restoring_history = False
        self.undo_layout_button.setEnabled(bool(self._undo_layouts))
        return True

    def _load_layout(self, config):
        self._busy = True
        config = deepcopy(config)
        raw = config.pop("_raw_form", None)
        self._cfg = config
        self._manual_rib_depth = _text(config["top_interface"].get("invert_to_rib_bottom_m"))
        self._pier_archive = {}
        try:
            self._set_stations(config.get("stations", ()))
            self.position_mode.setCurrentIndex(self.position_mode.findData(config.get("mode","explicit")))
            self.include_ends.setChecked(config.get("include_end_supports",True))
            for w,k in ((self.start_edit,"station_start"),(self.end_edit,"station_end"),(self.spacing_edit,"spacing")):
                v = config.get(k, 15. if k=="spacing" else self.asset[k] - self._station_offset)
                w.setText(self._station_label(v) if k != "spacing" else _text(v))
            for path,(w,_,_) in self._global_edits.items():
                value = config
                for key in path.split("."):
                    value = value.get(key) if isinstance(value,dict) else None
                w.setText(_text(value))
            rules = config["auto_selection_rules"]
            self.selection.setCurrentIndex(self.selection.findData("auto" if rules.get("enabled") else "fixed"))
            self.uniform.clear()
            for name,key in self._choices():
                self.uniform.addItem(name,key)
            self.uniform.setCurrentIndex(max(0,self.uniform.findData(rules.get("uniform_preset"))))
            self.bearing_layer.setCurrentIndex(self.bearing_layer.findData(config["geology"].get("bearing_layer","strong")))
            self.slope_check.setChecked(config["geology"]["bedrock_slope_check"]["enabled"])
            self.sync.setChecked(config["top_interface"].get("sync_from_body",False) and bool(body_support_interfaces(self.asset)))
            self.pad.setChecked(config["top_interface"].get("bearing_pad_include_in_concrete",False))
            self.bands.setRowCount(len(rules["bands"]))
            for i,band in enumerate(rules["bands"]):
                self.bands.setItem(i,0,QTableWidgetItem(_text(band["max_H_m"])))
                for j,key in enumerate(("spread_preset","pile_preset"),1):
                    c = _combo(self._choices(), band[key])
                    self.bands.setCellWidget(i,j,c)
                    c.currentIndexChanged.connect(self._queue)
            self.q4_zones.setPlainText("\n".join(f"{self._station_label(z['station_start'])} ～ {self._station_label(z['station_end'])}" for z in rules.get("q4_zones",())))
            for i,side in enumerate(SIDES):
                for j,key in enumerate(("working_space","overburden_slope","rock_slope")):
                    self.pit_table.item(i,j).setText(_text(config["pit_defaults"][key][side]))
            if raw:
                self.stations_edit.setPlainText(raw["stations"])
                self.q4_zones.setPlainText(raw["q4"])
                for w,value in zip((self.start_edit,self.end_edit,self.spacing_edit),raw["interval"]):
                    w.setText(value)
                for key,value in raw["globals"].items():
                    self._global_edits[key][0].setText(value)
                for w,value in zip((self.position_mode,self.selection,self.uniform,self.bearing_layer),raw["choices"]):
                    w.setCurrentIndex(w.findData(value))
                for w,value in zip((self.include_ends,self.sync,self.pad,self.slope_check),raw["flags"]):
                    w.setChecked(value)
                for i,(height,shallow,deep) in enumerate(raw["bands"]):
                    self.bands.item(i,0).setText(height)
                    for j,value in ((1,shallow),(2,deep)):
                        combo = self.bands.cellWidget(i,j)
                        combo.setCurrentIndex(combo.findData(value))
                for i,values in enumerate(raw["pit"]):
                    for j,value in enumerate(values):
                        self.pit_table.item(i,j).setText(value)
            self._parameter_ident = None
        finally:
            self._busy = False
        self.preview()

    def _estimate_ready(self,revision,values,error):
        if revision != self._revision:
            return
        self._job, self._pit_estimates, self._pit_error = None, values, error
        self._update_estimate_display()

    def _warnings(self,row):
        warnings = list(row.get("warnings",()))
        estimate = self._pit_estimates.get(row.get("pier_id"),{})
        reach = centerline_pit_reach(row)
        if reach is not None and reach>STEEP_PIT_REACH_M:
            warnings.append(f"陡坡大开挖 · 顺槽中心剖面最远开口 {reach:.3f} m")
        if self._pit_error or estimate.get("error"):
            warnings.append(self._pit_error or estimate["error"])
        return warnings

    def _visible_neighbor(self, direction):
        stop = self.table.rowCount() if direction > 0 else -1
        return next((i for i in range(self._pier+direction, stop, direction) if not self.table.isRowHidden(i)),None)

    def _step_pier(self, direction):
        neighbor = self._visible_neighbor(direction)
        if neighbor is not None:
            self.table.selectRow(neighbor)

    def _filter_rows(self):
        for i,draft in enumerate(self._cfg.get("piers",())):
            actual = self._actual(draft)
            self.table.setRowHidden(i,self.filter.isChecked() and bool(actual) and not self._warnings(actual))
        if self.table.currentRow() >= 0 and self.table.isRowHidden(self.table.currentRow()):
            index = next((i for i in range(self.table.rowCount()) if not self.table.isRowHidden(i)),None)
            if index is not None:
                self.table.selectRow(index)
        for direction, button in zip((-1,1),getattr(self,"pier_navigation",())):
            button.setEnabled(self._visible_neighbor(direction) is not None)

    def _update_estimate_display(self):
        self._busy = True
        try:
            for i,draft in enumerate(self._cfg.get("piers",())):
                row = self._actual(draft)
                warnings = self._warnings(row)
                estimate = self._pit_estimates.get(row.get("pier_id"))
                status = self.table.item(i,11)
                status.setText(f"待核 {len(warnings)}" if warnings else "通过" if row else "待生成")
                status.setToolTip("；".join(warnings) or status.text())
                status.setForeground(QColor("#9F6018" if warnings else "#21806B"))
                amount = self.table.item(i,12)
                amount.setText(f"{estimate['cut']:.3f}" if estimate and not estimate.get("error") else "…" if self._job else "—")
                amount.setToolTip((estimate or {}).get("error") or self._pit_error or (
                    f"土方 {estimate['soil']:.3f} m³　石方 {estimate['rock']:.3f} m³\n"
                    f"回填 {estimate['fill']:.3f} m³　全坑顺向最远开口 {estimate['reach']:.3f} m"
                    if estimate else "基于当前地形及分级开挖面的断面预估量"))
            q = [r["quantities"] for r in self._rows]
            piles = [p["length_m"] for r in self._rows for p in r.get("piles",())]
            upper = sum(v["frame_total"] for v in q)
            lower = sum(v["foundation_total"]-v["piles"] for v in q)
            summary = (f"支承 {len(q)} 处　排架砼 {upper:.3f} m³　基础砼 {lower:.3f} m³　"
                       f"灌注桩 {len(piles)} 根 / {_text(sum(piles))} m / {sum(v['piles'] for v in q):.3f} m³")
            estimates = list(self._pit_estimates.values())
            errors = [v for v in estimates if v.get("error")]
            estimates = [v for v in estimates if not v.get("error")]
            if estimates:
                summary += (f"\n基坑预估　土方 {sum(v['soil'] for v in estimates):.3f} m³　"
                            f"石方 {sum(v['rock'] for v in estimates):.3f} m³　回填 {sum(v['fill'] for v in estimates):.3f} m³")
            elif self._job:
                summary += "　基坑量计算中…"
            elif self._pit_error or estimates:
                summary += "　基坑量待复核"
            if errors:
                summary += f"　另有 {len(errors)} 处基坑待复核"
            self.ledger.setText(summary)
            issues = sum(bool(self._warnings(r)) for r in self._rows)
            self.filter.setText(f"仅显示有提示的墩（{issues} / {len(q)}）")
            self.issue_button.setVisible(issues>0)
            self.filter.setVisible(issues>0)
            if not issues:
                self.filter.setChecked(False)
            if self._rows:
                self.status_label.setText(f"已生成 {len(q)} 处支承" + (f"，{issues} 处有校核提示" if issues else ""))
                set_role(self.status_label,"warning" if issues else "success")
        finally:
            self._busy = False
        self._filter_rows()

    def _use_reference(self):
        defaults = default_layout()
        current = deepcopy(self._cfg)
        for key in ("top_interface", "geology", "pit_defaults", "auto_selection_rules"):
            current[key] = defaults[key]
        self._load_layout(current)

    def _read_reference_layout(self):
        from 土石方计算.services.aqueduct_substructure_presets import yingdingshan_piers
        piers = yingdingshan_piers(self.asset["station_start"]-self._station_offset)
        self._cfg["piers"] = piers
        self._cfg["stations"] = [p["station"] for p in piers]
        self._cfg["mode"] = "explicit"
        self.include_ends.blockSignals(True)
        self.include_ends.setChecked(True)
        self.include_ends.blockSignals(False)
        self.position_mode.setCurrentIndex(0)
        self._set_stations([p["station"] for p in piers])
        self._use_reference()

    def _station_label(self, value):
        return format_station(value + self._station_offset, self._station_prefix, fixed_precision=True)

    def _set_stations(self, stations):
        blocked = self.stations_edit.blockSignals(True)
        self._station_values = {self._station_label(s):s for s in stations}
        self.stations_edit.setPlainText("\n".join(self._station_label(s) for s in stations))
        self.stations_edit.blockSignals(blocked)

    def read_body_stations(self):
        stations = body_support_stations(self.asset,include_ends=self.include_ends.isChecked())
        if not stations:
            if not self.asset.get("section", {}).get("aqueduct_body"):
                self.status_label.setText("请先配置槽身与布跨。")
                return
            self._cancel_estimate()
            self._revision += 1
            self.position_mode.setCurrentIndex(0)
            self._cfg["include_end_supports"] = self.include_ends.isChecked()
            self._set_stations([])
            self._read_positions()
            self._rows = []
            self._actual_by_station = {}
            self._pit_estimates = {}
            self.view.set_piers([], -1)
            self._update_table()
            self._parameters(force=True)
            self.ledger.setText("当前范围 0 处支承")
            self.ok.setEnabled(False)
            self.status_label.setText("当前范围没有中间支承。可勾选端部支承，或填写实际支承桩号。")
            set_role(self.status_label, "warning")
            return
        config = self.asset["section"]["aqueduct_body"]
        self.position_mode.setCurrentIndex(0)
        self._cfg["include_end_supports"] = self.include_ends.isChecked()
        self._set_stations([s-self._station_offset for s in stations])
        self._read_positions()
        for pier in self._cfg["piers"]:
            if pier.get("preset_id","auto") == "auto" and any(
                    abs(pier["station"]-config[k])<1e-6 for k in ("station_start","station_end")):
                pier["preset_id"] = "YDS_END_BASE"
        interfaces = body_support_interfaces(self.asset)
        if interfaces:
            self.sync.setChecked(True)
            self.rib_edit.setText(_text(max(end["invert_to_rib_bottom_m"] for end in interfaces.values())))
        self.preview()

    def _read_positions(self):
        def station(s):
            if s.strip() in self._station_values:
                return self._station_values[s.strip()]
            return parse_station(s.strip(),prefix=self._station_prefix)-self._station_offset
        mode = self.position_mode.currentData()
        if mode == "interval":
            def endpoint(key, field):
                original = self._cfg.get(key)
                if original is not None and field.text().strip() == self._station_label(original):
                    return original
                return station(field.text())
            start,end = endpoint("station_start",self.start_edit),endpoint("station_end",self.end_edit)
            step = _num(self.spacing_edit.text(),"间距")
            if step<=0 or end<start or (end-start)/step>=10000:
                raise ValueError("等间距布局须有正间距，支承处数须在 1 至 10000 之间")
            stations = [start+i*step for i in range(1+math.floor((end-start)/step+1e-10))]
            self._cfg.update(station_start=start,station_end=end,spacing=step)
        else:
            stations = [station(s) for s in re.split(r"[，,;；、\s]+",self.stations_edit.toPlainText().strip()) if s]
        if len(set(stations))!=len(stations):
            raise ValueError("支承中心桩号重复")
        self._pier_archive.update({row["station"]:row for row in self._cfg.get("piers",[])})
        self._cfg["mode"] = mode
        self._cfg["stations"] = sorted(stations)
        previous = sorted(self._pier_archive)
        reserved = set(stations) & self._pier_archive.keys()
        rows = []
        for number, s in enumerate(sorted(stations), 1):
            old = s if s in reserved else None
            if old is None:
                left, right = bisect_left(previous,s-.001), bisect_right(previous,s+.001)
                candidates = [v for v in previous[left:right] if v not in reserved]
                if candidates:
                    old = min(candidates, key=lambda v: abs(v-s))
                    reserved.add(old)
            row = self._pier_archive[old] if old is not None else dict(label=f"{number}#",pier_id=f"pier-{s:.12g}",preset_id="auto",overrides={})
            rows.append(row if row.get("station")==s else dict(row,station=s))
            if old is not None and old != s:
                self._pier_archive.pop(old,None)
        self._cfg["piers"] = rows

    def layout_values(self):
        self._read_positions()
        if not self._cfg["piers"]:
            raise ValueError("请填写支承中心桩号，或按槽身布跨读取支承。")
        config = deepcopy(self._cfg)
        config["include_end_supports"] = self.include_ends.isChecked()
        for path,(edit,label,optional) in self._global_edits.items():
            if path=="top_interface.invert_to_rib_bottom_m" and self.sync.isChecked():
                continue
            groups = path.split(".")
            target = config
            for group in groups[:-1]:
                target = target[group]
            value = edit.text().strip()
            if groups[-1] == "bearing_pad_grade":
                if value:
                    target[groups[-1]] = value
                else:
                    target.pop(groups[-1], None)
                continue
            if value or not optional:
                original = target.get(groups[-1])
                if original is None or _text(original)!=value:
                    target[groups[-1]] = _num(value,label,groups[-1]=="bearing_pad_count")
            elif groups[-1] in target:
                target[groups[-1]] = None
        if self.selection.currentData() is None and any(r.get("preset_id","auto")=="auto" for r in config["piers"]):
            raise ValueError("请选择全线选型规则，或逐墩指定构造模板。")
        config["top_interface"].update(sync_from_body=self.sync.isChecked(), bearing_pad_include_in_concrete=self.pad.isChecked())
        config["geology"]["bedrock_slope_check"]["enabled"] = self.slope_check.isChecked()
        config["geology"]["bearing_layer"] = self.bearing_layer.currentData()
        if self.selection.currentData()=="fixed":
            config["auto_selection_rules"]["uniform_preset"] = self.uniform.currentData()
        config["auto_selection_rules"].update(enabled=self.selection.currentData()=="auto",
            bands=[dict(max_H_m=_num(self.bands.item(i,0).text(),"分档高度"),
                        spread_preset=self.bands.cellWidget(i,1).currentData(),pile_preset=self.bands.cellWidget(i,2).currentData())
                   for i in range(self.bands.rowCount())])
        zones = []
        for line in self.q4_zones.toPlainText().splitlines():
            if line.strip():
                pair = re.split(r"[，,~～至\s]+",line.strip())
                if len(pair)!=2:
                    raise ValueError("Q4 桩基区段每行须填写起桩与终桩")
                saved = next((z for z in self._cfg["auto_selection_rules"].get("q4_zones", ())
                              if pair == [self._station_label(z[k]) for k in ("station_start","station_end")]), None)
                start,end = ((saved["station_start"],saved["station_end"]) if saved else
                             [parse_station(s,prefix=self._station_prefix)-self._station_offset for s in pair])
                if end<=start:
                    raise ValueError("Q4 桩基区段终桩须大于起桩")
                zones.append(dict(station_start=start,station_end=end))
        if zones or "q4_zones" in config["auto_selection_rules"]:
            config["auto_selection_rules"]["q4_zones"] = zones
        for i,side in enumerate(SIDES):
            for j,key in enumerate(("working_space","overburden_slope","rock_slope")):
                config["pit_defaults"][key][side] = _num(self.pit_table.item(i,j).text(),"工作面 / 坡比")
        return config

    def _draft(self):
        rows = self._cfg.get("piers",[])
        return rows[self._pier] if 0 <= self._pier < len(rows) else None

    def _actual(self, row):
        return self._actual_by_station.get(row["station"],{}) if row else {}

    def _preset_id(self, row):
        key = row.get("preset_id","auto")
        if key == "auto":
            return self._last_models.get(row["station"], self.uniform.currentData() if self.selection.currentData()=="fixed" else None)
        return key

    def _mark_invalid_field(self, message):
        for edit,label,_ in self._global_edits.values():
            if label in message:
                field, scroll = edit, self.scroll
                break
        else:
            field = self.focusWidget()
            if not isinstance(field,QLineEdit) or field not in self._param_edits.values():
                return
            scroll = self.pier_scroll
        set_state(field,"ewInvalid",True)
        self._invalid_field = field
        scroll.ensureWidgetVisible(field)
        field.setFocus(Qt.OtherFocusReason)

    def _record_completed_edit(self):
        if self._busy or not hasattr(self, "_last_edit") or self._restoring_history:
            return
        current = self._edit_signature()
        if current != self._last_edit:
            self._checkpoint(self._last_edit)
            self._last_edit = current

    def preview(self):
        count = self._global_edits["top_interface.bearing_pad_count"][0].text().strip() or "待补"
        threshold = self._global_edits["auto_selection_rules.pile_switch_overburden_m"][0].text().strip() or "待补"
        widths = [self.pit_table.item(i, 0).text().strip() or "待补" for i in range(self.pit_table.rowCount())]
        self._global_summaries["支座及垫石构造"].set_summary(f"每墩 {count} 套")
        self._global_summaries["高度分档与地质控制"].set_summary(f"{self.bands.rowCount()} 档 · 桩基切换厚度 {threshold} m")
        self._global_summaries["四侧基坑与回填"].set_summary("工作面 " + " / ".join(dict.fromkeys(widths)) + " m")
        if not isinstance(self.focusWidget(), (QLineEdit, QPlainTextEdit)):
            self._record_completed_edit()
        elif hasattr(self, "_last_edit"):
            self.undo_layout_button.setEnabled(bool(self._undo_layouts) or self._edit_signature() != self._last_edit)
        from shiboken6 import isValid
        previous_field = getattr(self, "_invalid_field", None)
        if previous_field is not None and isValid(previous_field):
            set_state(previous_field,"ewInvalid",False)
        self._invalid_field = None
        self._timer.stop()
        self._cancel_estimate()
        self._revision += 1
        focused = self.focusWidget()
        focused_key = focused.property("substructureField") if isinstance(focused,QLineEdit) else None
        if self._param_edits.get(focused_key) is not focused:
            focused_key = None
        position = focused.cursorPosition() if focused_key else 0
        updated = None
        try:
            config = self.layout_values()
            if self._tin is None or self._tin.is_empty:
                raise ValueError("请先载入原地形，再按墩位取高。")
            updated = generate_aqueduct_frames(self._source,self._tin,layout=config,alignment=self._alignment)
        except (ValueError,TypeError,KeyError) as error:
            self._mark_invalid_field(str(error))
            if self._rows:
                self.ok.setEnabled(False)
                self.table.setEnabled([r["station"] for r in self._rows] == [
                    r["station"] for r in self._cfg.get("piers", ())])
                self.status_label.setText(f"{error}。图表保留上次有效结果。")
                set_role(self.status_label,"warning")
                for effect in self._stale_effects:
                    effect.setEnabled(True)
                self.view.setEnabled(False)
                return None
            self.status_label.setText(str(error))
            set_role(self.status_label,"warning")
        else:
            for effect in self._stale_effects:
                effect.setEnabled(False)
            self.view.setEnabled(True)
            self.table.setEnabled(True)
            self._pit_estimates, self._pit_error = {}, ""
            self._rows = updated["section"]["aqueduct_frame_layout"]["generated_snapshot"]["piers"]
        self.ok.setEnabled(updated is not None)
        self._actual_by_station = {r["station"]:r for r in self._rows}
        self._last_models.update({r["station"]:r["preset_id"] for r in self._rows})
        if updated is not None:
            self._job = PitEstimateJob(self._revision,updated,self._tin,self._alignment)
            self._job.signals.ready.connect(self._estimate_ready)
            QThreadPool.globalInstance().start(self._job)
        self._update_table()
        self._update_estimate_display()
        self._parameters()
        self._show_interface()
        if self._draft() and self._draft().get("elevation_mode","weathering")=="weathering" and hasattr(self,"automatic_levels"):
            actual = self._actual(self._draft())
            self.automatic_levels.setText(f"H = {_text(actual.get('frame_height_m')) or '—'} m · "
                                          f"建基面 {_text(actual.get('foundation_bottom_elevation')) or '—'} m")
        if "lowest_clear_height" in self._param_edits:
            self._param_edits["lowest_clear_height"].setText(_text(self._actual(self._draft()).get("bottom_clearance_m")))
        replacement = self._param_edits.get(focused_key)
        if isinstance(replacement,QLineEdit) and replacement is not focused:
            replacement.setFocus(Qt.OtherFocusReason)
            replacement.setCursorPosition(min(position,len(replacement.text())))
        for field in ("frame_height_m","foundation_bottom_elevation","beam_tiers","pile_length_m"):
            widget = self._param_edits.get(field)
            value = self._actual(self._draft()).get(field)
            if widget:
                widget.setPlaceholderText("自动 · "+_text(value) if value is not None else "自动")
        self.view.set_piers(self._rows,self._pier)
        self.view.set_zones(config["auto_selection_rules"].get("q4_zones",[]) if updated else [])
        return updated

    def apply(self):
        updated = self.preview()
        if updated is not None:
            try:
                from .aqueduct_substructure_library import library_path
                commit_local_preset_changes(library_path(),self._initial_local,self._local_records,local_presets)
            except (OSError,ValueError) as error:
                self.status_label.setText(str(error))
                return
            self._initial_local = deepcopy(self._local_records)
            self.asset = updated
            self.accept()

    def _update_table(self):
        self._busy = True
        rows = self._cfg.get("piers",[])
        self._pier = min(max(self._pier,0),len(rows)-1)
        self.table.setRowCount(len(rows))
        for i,row in enumerate(rows):
            actual = self._actual(row)
            q = actual.get("quantities",{})
            ov = row.get("overrides",{})
            def levels(*keys):
                return " / ".join(f"{actual[k]:.3f}" if actual.get(k) is not None else "—" for k in keys)
            frame = sum(q.get(k,0.) for k in ("cap","columns","beams_x","beams_y"))
            foundation = sum(q.get(k,0.) for k in ("footing","bedding","tie_net","piles","underfill"))
            def display_override(key):
                val = ov.get(key)
                if val is None:
                    val = actual.get(key)
                return f"{val:.3f}".rstrip("0").rstrip(".") if isinstance(val,float) else _text(val)
            texts = [row.get("label",f"{i+1}#"),self._station_label(row["station"]),"",
                     levels("invert_elevation","frame_top_elevation"), levels("ground_elevation","foundation_top_elevation"),
                     *(display_override(k) for k in _ROW_KEYS.values()),
                     f"{frame:.3f}" if q else "—",f"{foundation:.3f}" if q else "—",
                     "",""]
            for j,s in enumerate(texts):
                if j==2:
                    widget = self.table.cellWidget(i,j)
                    if widget is None or widget.count()!=len(self._choices(True)):
                        widget = _combo(self._choices(True))
                        widget.installEventFilter(self)
                        widget.setProperty("pierTypeSelector", True)
                        self.table.setCellWidget(i,j,widget)
                        widget.currentIndexChanged.connect(lambda _,r=i: self._choose_row(r))
                    widget.setCurrentIndex(widget.findData(row.get("preset_id","auto")))
                    if row.get("preset_id","auto")=="auto" and actual:
                        widget.setItemText(0,"自动 · "+actual["preset"]["name"])
                    else:
                        widget.setItemText(0,"按全线规则")
                    continue
                item = self.table.item(i,j)
                if not item:
                    item = QTableWidgetItem()
                    self.table.setItem(i,j,item)
                if j not in (0,*_ROW_KEYS):
                    item.setFlags(item.flags() & ~Qt.ItemIsEditable)
                item.setText(s)
                if j in _ROW_KEYS:
                    key = _ROW_KEYS[j]
                    manual = ov.get(key) is not None
                    item.setToolTip("手动指定，清空后恢复自动计算" if manual else "自动计算，双击指定本墩数值")
                    item.setForeground(QColor("#154E81" if manual else "#586E7C"))
                    allowed = self._field_applies(key,actual.get("preset"))
                    item.setFlags((item.flags() | Qt.ItemIsEditable) if allowed else (item.flags() & ~Qt.ItemIsEditable))
                    if not allowed:
                        item.setText("—")
                elif j!=11:
                    item.setToolTip(s)
                if j==11:
                    item.setToolTip(s)
                    item.setForeground(QColor("#9F6018" if actual.get("warnings") else "#21806B"))
            self.table.item(i,1).setToolTip(f"槽底 / 排架顶　{texts[3]} m\n地面 / 基础顶　{texts[4]} m\n"
                                            f"排架砼 {texts[9]} m³　基础及桩砼 {texts[10]} m³")
            if i==self._pier:
                self.table.selectRow(i)
        self._busy = False

    def _choose_row(self, i):
        if self._busy:
            return
        self._checkpoint()
        self._scope = "current"
        self._pier = i
        row = self._draft()
        self._set_row_type(row,self.table.cellWidget(i,2).currentData())
        self.preview()

    @staticmethod
    def _field_applies(key,preset):
        if not preset:
            return True
        if key == "pile_length_m":
            return preset["foundation"]["foundation_kind"] in ("pile_tie_beam","pile_cap")
        if key in ("frame_height_m","beam_tiers"):
            return preset["frame"]["frame_kind"] != "none" and (key!="beam_tiers" or preset["frame"].get("beam_enabled"))
        return True

    def _set_row_type(self,row,preset_id):
        row["preset_id"] = preset_id
        for key in ("frame","foundation"):
            row.setdefault("overrides",{}).pop(key,None)
        if preset_id != "auto":
            preset = project_preset(preset_id,self._cfg)
            if preset["frame"]["frame_kind"] == "none":
                row["elevation_mode"] = "weathering"
                for key in ("frame_height_m","foundation_bottom_elevation","foundation_top_offset_m","ground_offset_m"):
                    row["overrides"].pop(key,None)
            for key in ("frame_height_m","beam_tiers","pile_length_m"):
                if not self._field_applies(key,preset):
                    self._instance_override(row,key,None)

    def _batch_menu(self,position):
        rows = sorted(index.row() for index in self.table.selectionModel().selectedRows() if not self.table.isRowHidden(index.row()))
        if not rows:
            return
        menu = QMenu(self)
        actions = {menu.addAction(title):key for title,key in (("设置所选墩桩长…","pile_length_m"),
            ("设置所选墩横梁层数…","beam_tiers"),("设置所选墩型式…","preset_id"),("恢复所选墩自动计算","auto"))}
        key = actions.get(menu.exec(self.table.viewport().mapToGlobal(position)))
        if not key:
            return
        value = None
        if key=="preset_id":
            choices = self._choices(True)
            names = [name for name,_ in choices]
            name,ok = fluent_select(self, "批量修改型式", "采用型式", names)
            if not ok:
                return
            value = choices[names.index(name)][1]
        elif key in ("beam_tiers","pile_length_m"):
            from qfluentwidgets import MessageBox, SpinBox, DoubleSpinBox
            integer = key == "beam_tiers"
            title = "横梁层数" if integer else "桩长（m）"
            box = MessageBox("批量设置" + title, title, self)
            field = SpinBox(box) if integer else DoubleSpinBox(box)
            if not integer:
                field.setDecimals(3)
            field.setRange(0 if integer else .001, 1000)
            field.setValue(1 if integer else 13.)
            box.textLayout.addWidget(field)
            if not box.exec():
                return
            value = field.value()
        self._batch_apply(rows,key,value)

    def _batch_apply(self,rows,key,value=None):
        self._checkpoint()
        for i in rows:
            draft = self._cfg["piers"][i]
            if key=="preset_id":
                self._set_row_type(draft,value)
            elif key=="auto":
                for k in (*_ROW_KEYS.values(),"foundation_top_offset_m"):
                    self._instance_override(draft,k,None)
                draft.get("overrides",{}).pop("ground_offset_m",None)
                draft["elevation_mode"] = "weathering"
            elif self._field_applies(key,self._actual(draft).get("preset")):
                self._instance_override(draft,key,value)
        self._parameter_ident = None
        self.preview()

    def _row_edited(self,item):
        if self._busy:
            return
        i,j = item.row(),item.column()
        row = self._cfg["piers"][i]
        if j==0:
            row["label"] = item.text().strip()
        elif j in _ROW_KEYS:
            key = _ROW_KEYS[j]
            text = item.text().strip()
            val = self._edit_value(text,integer=key=="beam_tiers")
            self._instance_override(row,key,val)
            self._parameter_ident = None
        else:
            return
        self.preview()

    @staticmethod
    def _instance_override(row, key, value):
        ov = row.setdefault("overrides",{})
        if value is None:
            ov.pop(key,None)
        else:
            ov[key] = value
        modes = {"frame_height_m":"explicit_height", "foundation_bottom_elevation":"explicit_base_elevation",
                 "foundation_top_offset_m":"ground_offset"}
        mode = modes.get(key)
        if mode:
            ov.pop("ground_offset_m",None)
            if value is None:
                if row.get("elevation_mode")==mode:
                    row["elevation_mode"] = "weathering"
            else:
                row["elevation_mode"] = mode
                for other in modes:
                    if other!=key:
                        ov.pop(other,None)

    @staticmethod
    def _edit_value(text, *, integer=False, string=False):
        if string:
            return text.strip()
        if not text.strip():
            return None
        try:
            return _num(text,"数值",integer)
        except ValueError:
            return text

    def _select(self,row,*_):
        if self._busy or row<0:
            return
        self._scope = "current"
        self._pier = row
        self._parameters(force=True)
        self._show_interface()
        self.view.set_piers(self._rows,row)

    def _switch_interface(self, follow):
        self._parameter_ident = None
        if not follow:
            self.rib_edit.setText(self._manual_rib_depth)
            self.rib_edit.setToolTip("")
        self._queue()

    def _show_interface(self):
        if self.sync.isChecked() and self._draft():
            row = self._actual(self._draft())
            value = (row.get("top_interface") or {}).get("invert_to_rib_bottom_m")
            if value is not None:
                old = self.rib_edit.blockSignals(True)
                self.rib_edit.setText(_text(value))
                self.rib_edit.blockSignals(old)
                self.rib_edit.setToolTip("跟随槽身 · 当前墩支承接口")

    def _focus_foundation(self):
        for key in ("foundation.tiers","foundation.cap_width_y","foundation.tie_beam_width_x","foundation.width_y"):
            if key in self._param_edits:
                self.focus_parameter(key)
                break

    def _parameters(self, force=False):
        pier = self._draft()
        actual = self._actual(pier)
        self.advice_button.setVisible(bool(self._advice(actual)))
        if not pier:
            ident = None
            key = None
        else:
            key = self._preset_id(pier)
            rows_longitudinal = pier.get("overrides",{}).get("frame",{}).get("rows_longitudinal")
            ident = (pier["station"],key,pier.get("elevation_mode","weathering"),rows_longitudinal,len(self._cfg["custom_presets"]))
        if getattr(self,"_parameter_ident",object())==ident and not force:
            return
        self._parameter_ident = ident
        old = self.parameter_pane
        scroll_position = self.pier_scroll.verticalScrollBar().value()
        expanded = {t.text() for t in old.findChildren(QToolButton) if t.isChecked()}
        self.parameter_pane = QWidget()
        self.pier_layout.replaceWidget(old,self.parameter_pane)
        old.hide()
        old.deleteLater()
        container = QVBoxLayout(self.parameter_pane)
        container.setSizeConstraint(QLayout.SetMinimumSize)
        container.setContentsMargins(0,0,0,0)
        self._param_edits,self._toggles = {},{}
        if not pier:
            return
        preset = apply_pier_overrides(project_preset(key,self._cfg),pier.get("overrides")) if key else None
        self.left_tabs.setTabText(1,"当前墩构造 · "+pier.get("label",""))
        nav = QHBoxLayout()
        prev,nxt = QPushButton("上一墩"),QPushButton("下一墩")
        for btn,d in ((prev,-1),(nxt,1)):
            btn.setEnabled(self._visible_neighbor(d) is not None)
            btn.clicked.connect(lambda _, direction=d: self._step_pier(direction))
        self.pier_navigation = (prev,nxt)
        nav.addWidget(prev)
        nav.addWidget(QLabel(self._station_label(pier["station"])),1,Qt.AlignCenter)
        nav.addWidget(nxt)
        container.addLayout(nav)
        f,_ = _group(container,f"{pier.get('label','当前墩')} · 构造与建基")
        count = sum(self._preset_id(p)==key for p in self._cfg.get("piers", ()))
        self.scope = _combo([("仅改当前墩","current"),(f"同步到同型式墩（共 {count} 处，仅同步排架/基础构造尺寸）","type")],getattr(self,"_scope","current"))
        self.scope.currentIndexChanged.connect(lambda: setattr(self,"_scope",self.scope.currentData()))
        f.addRow("构造修改范围",self.scope)
        self.preset = _combo(self._choices(True),pier.get("preset_id","auto"))
        self.preset.currentIndexChanged.connect(lambda: self.table.cellWidget(self._pier,2).setCurrentIndex(
            self.table.cellWidget(self._pier,2).findData(self.preset.currentData())))
        f.addRow("当前墩型式",self.preset)
        mode = pier.get("elevation_mode","weathering")
        end_base = preset and preset["frame"]["frame_kind"]=="none"
        modes = [(("按端部支座接口定位" if end_base and k == "weathering" else s), k)
                 for s,k in _ELEVATIONS if not end_base or k in ("weathering",mode)]
        self.elevation = _combo(modes,mode)
        def set_mode():
            selected = self.elevation.currentData()
            ov = pier.setdefault("overrides",{})
            ov.pop("ground_offset_m",None)
            for k,m in (("frame_height_m","explicit_height"),("foundation_bottom_elevation","explicit_base_elevation"),
                        ("foundation_top_offset_m","ground_offset")):
                if selected!=m:
                    ov.pop(k,None)
                elif ov.get(k) is None:
                    value = actual.get(k)
                    if k=="foundation_top_offset_m" and actual:
                        value = actual["foundation_top_elevation"]-actual["ground_elevation"]
                    if value is not None:
                        ov[k] = value
            pier["elevation_mode"] = selected
            self.preview()
        self.elevation.currentIndexChanged.connect(set_mode)
        f.addRow("高程确定方式",self.elevation)
        if mode=="weathering":
            self.automatic_levels = QLabel()
            f.addRow("自动推算",self.automatic_levels)
        for field,label in (("frame_height_m","手定排架高 H"),("foundation_bottom_elevation","手定建基面"),
                            ("foundation_top_offset_m","基础顶相对地面高差"),("beam_tiers","手定横梁层数"),("pile_length_m","设计桩长（m）")):
            ov = pier.get("overrides",{})
            wanted = {"frame_height_m":"explicit_height","foundation_bottom_elevation":"explicit_base_elevation",
                      "foundation_top_offset_m":"ground_offset"}.get(field)
            if (wanted and mode!=wanted) or not self._field_applies(field,preset):
                continue
            w = QLineEdit(_text(ov.get(field)))
            w.setPlaceholderText("自动 · "+_text(actual[field]) if actual.get(field) is not None else "自动")
            def changed(text,k=field):
                value = self._edit_value(text,integer=k=="beam_tiers")
                targets = self._targets() if k == "pile_length_m" else [pier]
                for target in targets:
                    if value is None:
                        target.setdefault("overrides",{}).pop(k,None)
                    else:
                        self._instance_override(target,k,value)
                self._queue()
            w.textChanged.connect(changed)
            self._register(field,w)
            f.addRow(label,w)
            if field != "pile_length_m":
                w.setToolTip("仅应用于当前墩")
            elif preset:
                length_mode = pier.get("overrides",{}).get("foundation",{}).get("pile_length_mode",preset["foundation"].get("pile_length_mode"))
                control = _combo([("按嵌岩深度","rock_socket"),("指定长度","explicit")], length_mode)
                control.currentIndexChanged.connect(lambda: self._dimension("foundation.pile_length_mode",control.currentData()))
                self._register("foundation.pile_length_mode",control)
                f.addRow("桩长模式",control)
        if not preset:
            return
        if preset["frame"].get("beam_enabled") and not end_base:
            clearance = QLineEdit(_text(actual.get("bottom_clearance_m")))
            clearance.setReadOnly(True)
            self._register("lowest_clear_height",clearance)
            f.addRow("底层净高（m）",clearance)
        source = QLabel(preset["source"])
        source.setWordWrap(True)
        f.addRow("参考图",source)
        kind = preset["foundation"]["foundation_kind"]
        rows_longitudinal = (pier.get("overrides",{}).get("frame",{}).get("rows_longitudinal")
                             or preset["frame"].get("rows_longitudinal",0))
        foundation_title = {"stepped_spread":"扩大基础","pile_cap":"桩承台","pile_tie_beam":"桩顶系梁","end_abutment":"端部基础"}[kind]
        main_title = "无柱端基" if end_base else ("单排架" if rows_longitudinal == 1 else f"{rows_longitudinal} 排架") + "与" + foundation_title
        main,_ = _group(container,main_title + "尺寸（m）")
        detail_title = "端部基础材料与构造" if end_base else "盖梁、横梁与基础材料"
        detail, toggle = _group(container,detail_title,folded=True,summary=preset["frame"].get("concrete_grade",""))
        for group in ("frame","foundation"):
            if group=="frame" and preset["frame"]["frame_kind"]=="none":
                continue
            values = {**preset[group],**pier.get("overrides",{}).get(group,{})}
            grades = {"concrete_grade_frame":"concrete_grade"} if group=="frame" else {
                "concrete_grade_foundation":"concrete_grade", "concrete_grade_bedding":"bedding_grade",
                "concrete_grade_pile":"concrete_grade_pile"}
            for alias,attr in grades.items():
                if alias in pier.get("overrides",{}):
                    values[attr] = pier["overrides"][alias]
            if group == "foundation":
                default_grade = values.get("concrete_grade_cap", values.get("concrete_grade_tie", values.get("concrete_grade")))
                values["concrete_grade"] = pier.get("overrides", {}).get("concrete_grade_foundation", default_grade)
            for k,value in values.items():
                if k in ("pile_length_m","pile_length_mode","concrete_grade_cap","concrete_grade_tie") or (k in {"col_spacing_x","beam_x_width_y","beam_x_height"} and values.get("rows_longitudinal") in (None, 0, 1)):
                    continue
                if group == "frame" and k.startswith("keeper_") and not values.get("cap_enabled"):
                    continue
                if group == "frame" and k == "cap_seat_clear_y" and not values.get("keeper_enabled"):
                    continue
                if any(k.startswith(prefix) and k != switch and values.get(switch) is False
                       for prefix,switch in (("cap_","cap_enabled"),("keeper_","keeper_enabled"),("beam_","beam_enabled"),
                                             ("underfill_","underfill_enabled"),("tie_beam_","tie_beam_enabled"))):
                    continue
                field = group+"."+k
                target = main if k in _MAIN else detail
                expand = None if target is main else toggle
                if k=="tiers":
                    self._tier_editor(target,value)
                elif k in _NAMES:
                    foundation_grade = ("承台与系梁等级" if preset["foundation"]["foundation_kind"] in ("pile_cap","pile_tie_beam")
                                        else "基础混凝土等级")
                    label = {"foundation.cap_width_y":"承台横宽","frame.concrete_grade":"排架混凝土等级",
                             "foundation.concrete_grade":foundation_grade}.get(field,_NAMES[k])
                    if k == "col_spacing_y" and self.sync.isChecked():
                        value = (actual.get("preset") or {}).get("frame",{}).get(k,value)
                    if isinstance(value,bool):
                        w = QCheckBox()
                        w.setChecked(value)
                        w.toggled.connect(lambda checked,path=field: self._dimension(path,checked))
                    elif k == "pile_length_mode":
                        w = _combo([("按嵌岩深度","rock_socket"),("指定长度","explicit")],value)
                        w.currentIndexChanged.connect(lambda _,wg=w,path=field: self._dimension(path,wg.currentData()))
                    else:
                        w = QLineEdit(_text(value))
                        string = "grade" in k
                        integer = isinstance(preset[group].get(k),int)
                        w.textChanged.connect(lambda text,path=field,s=string,n=integer:
                                              self._dimension(path,self._edit_value(text,string=s,integer=n)))
                    if k == "col_spacing_y" and self.sync.isChecked() and k not in pier.get("overrides",{}).get("frame",{}):
                        w.setReadOnly(True)
                        w.setToolTip("跟随槽身支承接口")
                    self._register(field,w,expand)
                    target.addRow(label,w)
        geof, geotoggle = _group(container,"当前墩地质及基坑覆盖值",folded=True,summary="逐墩覆盖" if any(pier.get("overrides",{}).get(k) for k in ("geology","pit_defaults")) else "沿用全线")
        for key,label in (("overburden_thickness_m","基坑覆盖层厚（兼作选型）m"),("strong_top_depth_m","强风化顶埋深（成孔）m"),
                          ("strong_bottom_depth_m","弱风化顶埋深 m")):
            value = pier.get("overrides",{}).get("geology",{}).get(key)
            w = QLineEdit(_text(value))
            w.setPlaceholderText("沿用全线")
            w.textChanged.connect(lambda text,path="geology."+key: self._dimension(path,self._edit_value(text)))
            self._register("geology."+key,w,geotoggle)
            geof.addRow(label,w)
        inherited = {key:{side:self.pit_table.item(i,j).text() for i,side in enumerate(SIDES)}
                     for j,key in enumerate(("working_space","overburden_slope","rock_slope"))}
        local_pit = self._pit_table(pier.get("overrides",{}).get("pit_defaults",{}), inherited)
        def change_pit(item):
            k = ("working_space","overburden_slope","rock_slope")[item.column()]
            self._dimension("pit_defaults."+k+"."+SIDES[item.row()],self._edit_value(item.text()))
        local_pit.itemChanged.connect(change_pit)
        for side in SIDES:
            for key in ("working_space","overburden_slope","rock_slope"):
                self._register("pit_defaults."+key+"."+side,local_pit,geotoggle)
        geof.addRow("四侧留空沿用全线",local_pit)
        actions = QHBoxLayout()
        mix = QPushButton("替换基础型式…")
        mix.clicked.connect(self._replace_foundation)
        actions.addWidget(mix)
        container.addLayout(actions)
        for form in self.parameter_pane.findChildren(QFormLayout):
            align_form_labels(form)
        for toggle in self.parameter_pane.findChildren(QToolButton):
            if toggle.isCheckable() and toggle.text() in expanded:
                toggle.setChecked(True)
        self.pier_scroll.verticalScrollBar().setValue(scroll_position)

    def _targets(self):
        pier = self._draft()
        if self.scope.currentData() != "type":
            return [pier]
        key = self._preset_id(pier)
        return [p for p in self._cfg["piers"] if self._preset_id(p)==key]

    def _dimension(self,path,value):
        targets = [self._draft()] if path.startswith(("geology.", "pit_defaults.")) else self._targets()
        for row in targets:
            dest = row.setdefault("overrides",{})
            alias = {"frame.concrete_grade":"concrete_grade_frame","foundation.concrete_grade":"concrete_grade_foundation",
                     "foundation.bedding_grade":"concrete_grade_bedding","foundation.concrete_grade_pile":"concrete_grade_pile"}.get(path)
            if path == "foundation.concrete_grade":
                dest["concrete_grade_foundation"] = value
            elif alias:
                dest.pop(alias,None)
            parts = path.split(".")
            for k in parts[:-1]:
                dest = dest.setdefault(k,{})
            if value is None and parts[0] in ("geology","pit_defaults"):
                dest.pop(parts[-1],None)
            else:
                dest[parts[-1]] = deepcopy(value)
        if path.endswith("_enabled") or path in ("frame.rows_longitudinal","frame.cols_transverse"):
            self._parameter_ident = None
        self._queue()

    def _tier_editor(self,form,tiers):
        t = QTableWidget(len(tiers),3)
        t.setHorizontalHeaderLabels(["横宽 m","顺长 m","厚 m"])
        t.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        t.setVerticalHeaderLabels([f"第{i+1}阶" for i in range(len(tiers))])
        t.setMaximumHeight(128)
        fields = ("width_y","length_x","thickness")
        for i,tier in enumerate(tiers):
            for j,k in enumerate(fields):
                t.setItem(i,j,QTableWidgetItem(_text(tier.get(k))))
        def save(*_):
            values = [{k:self._edit_value(t.item(i,j).text() if t.item(i,j) else "") for j,k in enumerate(fields)}
                      for i in range(t.rowCount())]
            self._dimension("foundation.tiers",values)
        t.itemChanged.connect(save)
        form.addRow("台阶（自下而上）",t)
        self._register("foundation.tiers",t)
        buttons = QHBoxLayout()
        add,remove = QPushButton("增加上阶"),QPushButton("移除顶阶")
        def limits():
            add.setEnabled(t.rowCount() < 3)
            remove.setEnabled(t.rowCount() > 1)
        limits()
        def resize(delta):
            n = t.rowCount()+delta
            if 1<=n<=3:
                t.setRowCount(n)
                t.setVerticalHeaderLabels([f"第{i+1}阶" for i in range(n)])
                if delta>0:
                    for j in range(3):
                        t.setItem(n-1,j,QTableWidgetItem(""))
                limits()
                save()
        add.clicked.connect(lambda: resize(1))
        remove.clicked.connect(lambda: resize(-1))
        buttons.addWidget(add)
        buttons.addWidget(remove)
        form.addRow(buttons)

    def _register(self,field,widget,toggle=None):
        widget.setProperty("substructureField",field)
        widget.installEventFilter(self)
        self._param_edits[field] = widget
        if toggle:
            self._toggles[field] = toggle

    def focus_parameter(self,field):
        drawing_field = field
        if field == "foundation.pile_length_m":
            field = "pile_length_m"
        if field.startswith("foundation.tiers."):
            _,_,row,key = field.split(".")
            table = self._param_edits.get("foundation.tiers")
            if table is not None:
                table.setCurrentCell(int(row),("width_y","length_x","thickness").index(key))
            field = "foundation.tiers"
        if field in ("frame_height_m","foundation_bottom_elevation") and field not in self._param_edits:
            self.left_tabs.setCurrentIndex(1)
            self.pier_scroll.ensureWidgetVisible(self.elevation)
            self.elevation.setFocus(Qt.OtherFocusReason)
            self.view.set_highlight(field)
            return
        local = field in self._param_edits
        self.left_tabs.setCurrentIndex(1 if local else 0)
        widget = self._param_edits.get(field) or self._global_edits.get(field,(None,))[0]
        if widget is None:
            return
        toggle = self._toggles.get(field) or getattr(widget.parentWidget(),"expand_toggle",None)
        if toggle:
            toggle.setChecked(True)
        (self.pier_scroll if local else self.scroll).ensureWidgetVisible(widget)
        if field.startswith("pit_defaults.") and isinstance(widget,QTableWidget):
            _, group, side = field.split(".")
            widget.setCurrentCell(SIDES.index(side),("working_space","overburden_slope","rock_slope").index(group))
        widget.setFocus(Qt.OtherFocusReason)
        if isinstance(widget,QLineEdit):
            widget.selectAll()
        self.view.set_highlight(drawing_field)

    def eventFilter(self,obj,event):
        if event.type()==QEvent.Wheel and obj.property("pierTypeSelector") and not obj.view().isVisible():
            return True
        if event.type()==QEvent.FocusIn and obj.property("substructureField"):
            self.view.set_highlight(obj.property("substructureField"))
        return super().eventFilter(obj,event)

    def _resolved(self):
        pier = self._draft()
        return apply_pier_overrides(project_preset(self._preset_id(pier),self._cfg),pier.get("overrides"))

    def save_pier_preset(self,scope,name):
        if not name.strip():
            raise ValueError("请填写预设名称")
        record = self._resolved()
        key = scope+"-"+uuid.uuid4().hex
        record.update(name=name.strip(),preset_id=key)
        if scope == "local":
            if self._local_error:
                raise ValueError(self._local_error)
            self._local_records = save_custom_preset(self._local_records,record)
        elif not self._adopt_custom(record):
            raise ValueError(self.status_label.text())
        self.status_label.setText(f"预设“{name.strip()}”将在应用时保存。")
        set_role(self.status_label,"success")
        return key

    def _apply_and_reuse(self):
        candidate = self.preview()
        if candidate is None or self.select_reuse_targets is None:
            return
        targets = self.select_reuse_targets(candidate)
        if targets:
            self.reuse_selection = targets
            self.apply()
            if self.result() != QDialog.Accepted:
                self.reuse_selection = {}

    def _save_current_preset(self):
        from .aqueduct_body_preset_dialogs import SaveSubstructurePresetDialog
        SaveSubstructurePresetDialog(self).exec()

    def _manage_presets(self):
        from .aqueduct_body_preset_dialogs import ManageSubstructurePresetsDialog
        ManageSubstructurePresetsDialog(self).exec()

    def _delete_project_preset(self, key):
        record = self._cfg["custom_presets"].pop(key)
        refs = {r.get("preset_id") for r in self._cfg.get("piers", ())}
        refs.add(self.uniform.currentData())
        refs.update(self.bands.cellWidget(i,j).currentData() for i in range(self.bands.rowCount()) for j in (1,2))
        if key in refs:
            self._cfg.setdefault("preset_snapshots", {})[key] = record
        self._refresh_choices()
        self.preview()

    def _refresh_choices(self):
        for combo in [self.uniform, *(self.bands.cellWidget(i,j) for i in range(self.bands.rowCount()) for j in (1,2))]:
            selected = combo.currentData()
            blocked = combo.blockSignals(True)
            combo.clear()
            for name,key in self._choices():
                combo.addItem(name,key)
            combo.setCurrentIndex(max(0,combo.findData(selected)))
            combo.blockSignals(blocked)
        for i in range(self.table.rowCount()):
            self.table.removeCellWidget(i,2)
        self._parameter_ident = None

    def _replace_foundation(self):
        choices = self._choices()
        labels = [label for label,_ in choices]
        name,ok = fluent_select(self, "组合构造", "采用哪套模板的基础", labels)
        if ok:
            preset = self._resolved()
            other = project_preset(choices[labels.index(name)][1],self._cfg)
            preset.update(preset_id="project-"+uuid.uuid4().hex[:12],name=preset["name"]+" / "+name,
                          foundation=deepcopy(other["foundation"]),source=preset["source"]+" · "+other["source"])
            self._adopt_custom(preset)

    def _adopt_custom(self,preset):
        key = preset["preset_id"]
        existing = self._cfg.get("custom_presets",{}).get(key) or self._cfg.get("preset_snapshots",{}).get(key)
        if existing and existing!=preset:
            preset = dict(preset,preset_id="project-"+uuid.uuid4().hex[:12])
        try:
            catalog = save_custom_preset(self._cfg["custom_presets"],preset)
        except (ValueError,TypeError) as e:
            self.status_label.setText(str(e))
            return
        self._checkpoint()
        self._cfg["custom_presets"] = catalog
        self._cfg.get("preset_snapshots",{}).pop(preset["preset_id"],None)
        for row in self._targets():
            self._set_row_type(row,preset["preset_id"])
        self._refresh_choices()
        self.preview()
        return True

    def _accept_advice(self):
        pier = self._draft()
        if not pier:
            return
        ov = pier.setdefault("overrides",{})
        for key in self._advice(self._actual(pier)):
            if key=="weathering":
                pier["elevation_mode"] = "weathering"
                for k in ("foundation_bottom_elevation","frame_height_m","foundation_top_offset_m"):
                    ov.pop(k,None)
            elif key=="pile_length_m":
                ov.pop(key,None)
                ov.setdefault("foundation",{})["pile_length_mode"] = "rock_socket"
            elif key.startswith("template_grade."):
                _,group,field,alias = key.split(".")
                ov.pop(alias,None)
                ov.setdefault(group,{})[field] = project_preset(self._preset_id(pier),self._cfg)[group][field]
            else:
                ov.pop(key,None)
        self._parameter_ident = None
        self.preview()

    def _advice(self,actual):
        warnings = " ".join(actual.get("warnings",[]))
        actions = []
        if actual.get("beam_tiers") != actual.get("rule_beam_tiers") and warnings:
            actions.append("beam_tiers")
        if "入弱风化" in warnings:
            actions.append("pile_length_m")
        if "基底高于" in warnings:
            actions.append("weathering")
        if "表列建基面" in warnings:
            actions.append("foundation_bottom_elevation")
        if "表列排架高" in warnings:
            actions.append("frame_height_m")
        if "等级待填写" in warnings:
            template = project_preset(actual["preset_id"],self._cfg)
            for label,group,field,alias in (
                    ("排架","frame","concrete_grade","concrete_grade_frame"),
                    ("基础","foundation","concrete_grade","concrete_grade_foundation"),
                    ("垫层","foundation","bedding_grade","concrete_grade_bedding"),
                    ("桩身","foundation","concrete_grade_pile","concrete_grade_pile")):
                if label+"混凝土等级待填写" in warnings and template[group].get(field):
                    actions.append(f"template_grade.{group}.{field}.{alias}")
        return actions
