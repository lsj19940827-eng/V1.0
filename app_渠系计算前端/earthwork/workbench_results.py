"""Calculation confirmation, result review, and delivery for the workbench."""
from math import fsum

from filesystem_paths import filesystem_path

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QKeySequence, QShortcut, QValidator
from PySide6.QtWidgets import (
    QAbstractItemView, QAbstractScrollArea, QCheckBox, QComboBox, QDoubleSpinBox, QFrame, QHBoxLayout,
    QHeaderView, QLabel, QLineEdit, QPlainTextEdit, QPushButton, QSizePolicy,
    QStackedWidget, QTableWidget, QTableWidgetItem, QTabWidget, QToolButton,
    QVBoxLayout, QWidget,
)

from .choice_display import ChoiceDisplay
from .aqueduct_results import is_aqueduct, pit_position, quantity_groups, steep_pits
from .readiness_widgets import PreparationActions, ScopeSummary, STATUS_BADGE_ROLE, STATUS_ROLE, StatusPillDelegate
from 土石方计算.services.quantity_terms import quantity_message, route_display_name
from .theme import set_role
from .section_preparation import (
    _display_routes, building_display_name, flow_section_label, pending_connection_entries, route_identity,
)


def _saved_buildings(source):
    buildings = {(route_identity(network), str(asset["asset_id"])): asset
                 for network in source.get("networks", ()) for asset in network.get("assets", ())
                 if asset.get("asset_id")}
    buildings.update({("independent_pits", str(asset["asset_id"])): asset
                      for asset in source.get("pits", ()) if asset.get("asset_id")})
    return buildings


def _result_building_name(row, buildings):
    route = str(row.get("route_id") or row.get("network_id") or "")
    for field in ("original_asset_id", "asset_id"):
        asset = buildings.get((route, str(row.get(field) or "")))
        if asset is not None:
            break
    asset = asset or row
    return " · ".join(filter(None, (building_display_name(asset), flow_section_label(asset.get("flow_section")))))


def _label(text="", *, wrap=False, heading=False):
    label = QLabel(text)
    label.setTextFormat(Qt.PlainText)
    label.setWordWrap(wrap)
    if heading:
        label.setStyleSheet("font-size:16px;font-weight:600;color:#17365D")
    return label


class ReviewStationSpin(QDoubleSpinBox):
    station_prefix = None

    def set_station_prefix(self, prefix):
        if prefix == self.station_prefix:
            return
        self.station_prefix = prefix
        self.setSuffix("" if prefix else " m")
        self.lineEdit().setText(self.textFromValue(self.value()) + self.suffix())

    def textFromValue(self, value):
        if self.station_prefix:
            from 土石方计算.services.section_scheme_bindings import format_station
            return format_station(value,self.station_prefix,fixed_precision=True)
        return super().textFromValue(value)

    def valueFromText(self, text):
        if self.station_prefix:
            from 土石方计算.services.section_scheme_bindings import parse_station
            try:
                return parse_station(text, self.station_prefix)
            except ValueError:
                return self.value()
        return super().valueFromText(text)

    def validate(self, text, pos):
        if not self.station_prefix:
            return super().validate(text,pos)
        from 土石方计算.services.section_scheme_bindings import parse_station
        try:
            value = parse_station(text,self.station_prefix)
            state = QValidator.Acceptable if self.minimum() <= value <= self.maximum() else QValidator.Intermediate
        except ValueError:
            state = QValidator.Intermediate
        return state,text,pos


class _QuantityTable(QTableWidget):
    _minimum_widths = ()

    def fit_result(self, rows, numeric_columns):
        font = self.fontMetrics()
        em = font.horizontalAdvance("量")
        widths = []
        for column in range(self.columnCount()):
            heading = self.horizontalHeaderItem(column)
            heading.setTextAlignment((Qt.AlignRight if column in numeric_columns else Qt.AlignHCenter) | Qt.AlignVCenter)
            header_width = self.horizontalHeader().fontMetrics().horizontalAdvance(heading.text()) + 20
            natural = max((font.horizontalAdvance(str(row[column])) for row in rows), default=0) + 16
            if column < 2:
                natural = min(max(natural, 7 * em), 16 * em)
                if column == 1:
                    controls = (self.cellWidget(i, column) for i in range(self.rowCount()))
                    control_width = max((w.sizeHint().width() for w in controls if w is not None), default=0)
                    natural = max(natural, min(control_width, 24 * em))
            elif column in numeric_columns:
                natural = max(natural, font.horizontalAdvance("100,000.000") + 16)
            widths.append(max(natural, header_width, self.horizontalHeader().minimumSectionSize()))
        self._minimum_widths = widths
        self._distribute_width()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._distribute_width()

    def _distribute_width(self):
        if not self._minimum_widths:
            return
        spare = max(0, self.viewport().width() - sum(self._minimum_widths))
        weights = (3, 3, 3) + (2,) * (len(self._minimum_widths) - 3)
        used = 0
        for column, (width, weight) in enumerate(zip(self._minimum_widths, weights)):
            extra = spare - used if column == len(weights) - 1 else spare * weight // sum(weights)
            self.setColumnWidth(column, width + extra)
            used += extra


def _table(headers, stretch, table_type=QTableWidget):
    table = table_type(0, len(headers))
    table.setHorizontalHeaderLabels(headers)
    table.setEditTriggers(QAbstractItemView.NoEditTriggers)
    table.setSelectionBehavior(QAbstractItemView.SelectRows)
    table.setSelectionMode(QAbstractItemView.SingleSelection)
    table.setAlternatingRowColors(True)
    table.verticalHeader().hide()
    header = table.horizontalHeader()
    header.setMinimumSectionSize(48)
    header.setSectionResizeMode(QHeaderView.ResizeToContents)
    for column in stretch:
        header.setSectionResizeMode(column, QHeaderView.Stretch)
    return table


def _fill(table, rows, numeric_columns=()):
    table.setRowCount(len(rows))
    for index, values in enumerate(rows):
        for column, value in enumerate(values):
            text = str(value)
            item = QTableWidgetItem(text)
            item.setToolTip(text)
            if column in numeric_columns:
                item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
            table.setItem(index, column, item)


def _confirmation_rows(readiness):
    rows = []
    ready_label = "资料齐备" if readiness.has_draft else "本次计量"
    whole_pipes = {key for scope in readiness.snapshot.schedules
                   if scope.field == "special_pipe_materials" and scope.whole_object for key in scope.members}
    for entry in readiness.rows:
        row = entry.row
        terrain = set(entry.terrain_spans)
        bores = set(entry.bore_spans)
        whole_pipe_spans = {part.span for part in row.parts if (row.route_id, part.asset_id) in whole_pipes}
        for spans, status, label in (
            (entry.ready_spans, "ready", ready_label),
            (entry.pending_spans, "pending", "待更新设计" if readiness.design_stale else "待补"),
            (entry.excluded_spans, "excluded", "本次不计"),
        ):
            for span in spans:
                detail = label
                if status == "pending" and span in terrain:
                    detail = "待补地形"
                elif status == "ready" and span in bores:
                    detail = f"{ready_label} · 非开挖"
                elif status == "ready" and span in whole_pipe_spans:
                    detail += " · 整管折算，悬空或地形缺测时该管暂缓"
                if status == "pending" and span in dict(entry.schedule_reasons):
                    detail += " · " + dict(entry.schedule_reasons)[span]
                rows.append((row.route_name, row.name, span, detail, status))
    rows.extend(("工程", "未归属的坡面支护", "—", reason, "pending") for reason in readiness.pending_support)
    return tuple(rows)


def _range_text(start, end):
    return f"{start:.3f} ～ {end:.3f}" if start is not None and end is not None else "—"


def _route_prefixes(source):
    return {str(n.get("route_id") or n.get("network_id") or n.get("name") or f"route-{i}"):
            n.get("station_prefix") or "K" for i, n in enumerate(source.get("networks") or (), 1)}


def _station_prefix(record, prefixes):
    if (record.get("coordinate_kind") == "pit_local_slice" or record.get("section_type") == "rectangular_pit"
            or record.get("kind") == "pit" or record.get("route_id") == "independent_pits"):
        return None
    return record.get("station_prefix") or prefixes.get(str(record.get("route_id") or record.get("network_id") or ""), "K")


def _station_text(value, prefix):
    from 土石方计算.services.section_scheme_bindings import format_station

    return f"{value:.3f} m" if prefix is None else format_station(value, prefix, fixed_precision=True)


def _result_span(row, prefixes):
    start, end = row.get("station_start"), row.get("station_end")
    if row.get("generated_aqueduct_foundation") and (located := pit_position(row, prefixes)):
        return located
    if start is None or end is None:
        return "—"
    prefix = _station_prefix(row, prefixes)
    if prefix is None:
        return f"{_range_text(start, end)} m"
    return f"{_station_text(start, prefix)} ～ {_station_text(end, prefix)}"


class WorkbenchResultsMixin:
    def _build_results_page(self):
        from .workbench_panel import default_delivery_root

        self._results_calculating = False
        self._results_preparing = False
        self._results_preparation_key = None
        self._rendered_result = None
        self._result_scope_targets = []
        self._result_review_rows = ()
        self._historical_review_id = None
        self._result_setting_mode = ""
        self._skipped_section_message = None

        self.results_page = QWidget()
        self.results_page.setObjectName("workbenchResults")
        page = QVBoxLayout(self.results_page)
        page.setContentsMargins(0, 0, 0, 0)
        title_row = QHBoxLayout()
        self.results_title = _label("确认算量范围", heading=True)
        title_row.addWidget(self.results_title)
        self.results_stale_reason = _label("", wrap=True)
        set_role(self.results_stale_reason, "warning")
        title_row.addWidget(self.results_stale_reason)
        title_row.addStretch(1)
        self.results_history_button = QPushButton("返回上次成果")
        self.results_history_button.clicked.connect(self._view_historical_result)
        title_row.addWidget(self.results_history_button)
        self.results_recalculate_button = QPushButton("确认算量范围")
        self.results_recalculate_button.clicked.connect(lambda: self._guard(self._start_from_confirmation if self._workbench_readiness().can_calculate else self._open_workbench_readiness_action))
        # The calculation action stays in the footer during review.
        page.addLayout(title_row)

        self.result_states = QStackedWidget()
        page.addWidget(self.result_states, 1)
        self.result_preflight = QWidget()
        preflight = QVBoxLayout(self.result_preflight)
        preflight.setContentsMargins(0, 0, 0, 0)
        self.result_states.addWidget(self.result_preflight)
        confirmation_header = QHBoxLayout()
        self.preflight_count = ScopeSummary(confirmation=True)
        self.preflight_count.filter_changed.connect(self._filter_confirmation)
        confirmation_header.addWidget(self.preflight_count, 1)
        self.results_source_button = QPushButton()
        self.results_source_button.setProperty("workspaceAction", True)
        self.results_source_button.clicked.connect(self._return_to_results_source)
        confirmation_header.addWidget(self.results_source_button)
        self.result_scope_button = QPushButton("调整计量范围")
        self.result_scope_button.setProperty("workspaceAction", True)
        self.result_scope_button.clicked.connect(lambda: self._guard(self._open_section_scope, notice="计量范围"))
        confirmation_header.addWidget(self.result_scope_button)
        preflight.addLayout(confirmation_header)
        self.partial_scope_note = _label("", wrap=True)
        set_role(self.partial_scope_note, "warning")
        preflight.addWidget(self.partial_scope_note)
        self.result_preflight_table = _table(("线路", "建筑物", "计量区段", "本次范围"), (1,))
        self.result_preflight_table.setAccessibleName("本次计量范围")
        self.result_preflight_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Interactive)
        self.result_preflight_table.setColumnWidth(0, 138)
        self.result_preflight_table.setItemDelegateForColumn(3, StatusPillDelegate(self.result_preflight_table))
        preflight.addWidget(self.result_preflight_table, 1)
        self.results_task_table = PreparationActions()
        self.results_task_table.action_requested.connect(lambda task: self._guard(
            lambda: self._open_section_task(task), notice="施工待补"))
        preflight.addWidget(self.results_task_table)
        self.results_draft_button = QPushButton("处理未应用修改")
        self.results_draft_button.setProperty("workspaceAction", True)
        self.results_draft_button.clicked.connect(lambda: self._guard(
            lambda: self._open_workbench_readiness_action("draft")))
        preflight.addWidget(self.results_draft_button)
        self.result_preflight_empty = _label("读取设计资料后，即可核对线路、建筑物和本次计量范围。", wrap=True)
        set_role(self.result_preflight_empty, "muted")
        self.result_preflight_empty.setAlignment(Qt.AlignCenter)
        preflight.addWidget(self.result_preflight_empty, 1)
        self.empty_project_actions = QWidget()
        empty_actions = QHBoxLayout(self.empty_project_actions)
        empty_actions.addStretch()
        for source in (self.import_button, self.load_button):
            quick = QPushButton(source.text())
            quick.clicked.connect(source.click)
            quick.setEnabled(source is not self.import_button or self._project_provider is not None)
            empty_actions.addWidget(quick)
        empty_actions.addStretch()
        preflight.addWidget(self.empty_project_actions)
        preflight.addStretch()
        self.results_progress_page = QWidget()
        running = QVBoxLayout(self.results_progress_page)
        running.addWidget(_label("正在计算本次计量范围。", wrap=True))
        running.addStretch()
        self.result_states.addWidget(self.results_progress_page)

        self.result_tabs = QTabWidget()
        self.result_states.addWidget(self.result_tabs)
        quantities_page = QWidget()
        quantities = QVBoxLayout(quantities_page)
        quantities.setContentsMargins(6, 7, 6, 6)
        self.result_metric_strip = QWidget()
        metric_strip = QHBoxLayout(self.result_metric_strip)
        metric_strip.setContentsMargins(0, 0, 0, 0)
        self.result_metric_values = {}
        self.result_metric_tiles = {}
        for key, label in (("total_excavation_volume", "总挖方（含洞挖）"), ("open_excavation_volume", "明挖土石方"),
                           ("overburden_volume", "土方开挖"), ("bedrock_volume", "石方开挖"),
                           ("backfill_volume", "回填"), ("embankment_volume", "填筑"),
                           ("all_concrete_volume", "结构混凝土合计")):
            tile = self.result_metric_tiles[key] = QFrame()
            tile.setObjectName("quantityMetric")
            tile.setStyleSheet("QFrame#quantityMetric {background:#F5F8FC;border:1px solid #DFE6ED;border-radius:6px;}")
            metric = QVBoxLayout(tile)
            metric.setContentsMargins(11, 6, 11, 6)
            metric.setSpacing(1)
            metric.addWidget(_label(label + "（m³）"))
            value = self.result_metric_values[key] = _label()
            value.setStyleSheet("font-size:22px;font-weight:700;color:#203449;")
            metric.addWidget(value)
            if key == "all_concrete_volume":
                self.result_pile_summary = _label()
                set_role(self.result_pile_summary, "subtitle")
                metric.addWidget(self.result_pile_summary)
            metric_strip.addWidget(tile, 1)
        quantities.addWidget(self.result_metric_strip)
        detail_row = QHBoxLayout()
        self.result_metric_chips = {}
        for key in ("tunnel_excavation_volume", "topsoil_stripping_volume", "trenchless_excavation_volume", "all_concrete_volume"):
            chip = self.result_metric_chips[key] = _label()
            set_role(chip, "chip")
            detail_row.addWidget(chip)
        detail_row.addStretch(1)
        self.result_basis = _label("", wrap=True)
        set_role(self.result_basis, "subtitle")
        self.result_basis.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        detail_row.addWidget(self.result_basis, 1)
        quantities.addLayout(detail_row)
        self.result_metrics = _label("", wrap=True)
        set_role(self.result_metrics, "subtitle")
        quantities.addWidget(self.result_metrics)
        self.summary = _label("尚无计算成果", wrap=True)
        self.summary.hide()  # The full status remains available to the workbench and process records.
        quantities.addWidget(self.summary)
        self.result_quantity_heading = _label("分建筑物工程量", heading=True)
        quantities.addWidget(self.result_quantity_heading)
        self.result_quantity_table = _table(
            ("线路", "建筑物", "起止桩号", "开挖（m³）", "回填（m³）", "填筑（m³）"), (), _QuantityTable)
        self.result_quantity_table.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
        self.result_quantity_table.setWordWrap(False)
        self.result_quantity_table.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel)
        quantities.addWidget(_label("双击任一行可查看该建筑物逐桩断面图。"))
        quantities.addWidget(self.result_quantity_table, 3)
        self.result_quantity_table.cellDoubleClicked.connect(self._review_quantity_row)
        issue_page = QWidget()
        issues = QVBoxLayout(issue_page)
        issue_header = QHBoxLayout()
        self.result_issue_heading = _label("本次未计范围", heading=True)
        issue_header.addWidget(self.result_issue_heading, 1)
        self.result_locate_button = QPushButton("查看选中区段")
        self.result_locate_button.clicked.connect(lambda: self._locate_result_issue(self._result_issue_index()))
        issue_header.addWidget(self.result_locate_button)
        self.issue_filters = {}
        for category in ("全部", "地形缺测", "悬空", "隧洞露顶", "待补", "本次不计"):
            button = QPushButton(category)
            button.setCheckable(True)
            button.clicked.connect(lambda _, value=category: self._filter_result_issues(value))
            self.issue_filters[category] = button
            issue_header.addWidget(button)
        self.issue_filters["全部"].setChecked(True)
        issues.addLayout(issue_header)
        self.result_issue_table = _table(("事项", "线路 / 建筑物", "起止桩号", "长度（m）"), (1,))
        self.result_issue_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Interactive)
        self.result_issue_table.setColumnWidth(0, 180)
        self.result_issue_table.setItemDelegateForColumn(0, StatusPillDelegate(self.result_issue_table))
        self.result_issue_table.cellDoubleClicked.connect(lambda row, _column: self._locate_result_issue(row))
        self.result_issue_table.itemSelectionChanged.connect(self._refresh_issue_action)
        issues.addWidget(self.result_issue_table, 1)
        self.result_issue_empty = _label("本次没有未计范围")
        self.result_issue_empty.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        issues.addWidget(self.result_issue_empty, 1)
        for table in (self.result_quantity_table, self.result_issue_table):
            table.setSizeAdjustPolicy(QAbstractScrollArea.AdjustToContents)
            table.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        detail_actions = QHBoxLayout()
        self.component_button = QPushButton("材料构件明细")
        self.component_button.clicked.connect(lambda: self._guard(self.show_component_quantities, notice="材料构件明细"))
        detail_actions.addWidget(self.component_button)
        self.trenchless_button = QPushButton("非开挖洞挖明细")
        self.trenchless_button.clicked.connect(lambda: self._guard(self.show_trenchless_quantities, notice="非开挖洞挖明细"))
        detail_actions.addWidget(self.trenchless_button)
        detail_actions.addStretch()
        quantities.insertLayout(quantities.indexOf(self.result_quantity_table), detail_actions)
        self.result_tabs.addTab(quantities_page, "工程量")
        self.result_tabs.addTab(issue_page, "未计范围（0）")

        review_page = QWidget()
        for key, offset in ((Qt.Key_Left, -1), (Qt.Key_Right, 1)):
            shortcut = QShortcut(QKeySequence(key), review_page)
            shortcut.setContext(Qt.WidgetWithChildrenShortcut)
            shortcut.activated.connect(lambda delta=offset: self._step_review(delta))
        self.result_review_layout = QVBoxLayout(review_page)
        self.result_review_layout.setContentsMargins(6, 7, 6, 6)
        review_header = QHBoxLayout()
        review_header.addWidget(_label("建筑物"))
        self.result_review_picker = QComboBox()
        self.result_review_picker.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.result_review_picker.setMinimumContentsLength(14)
        self.result_review_picker.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.result_review_picker.setPlaceholderText("未计区段")
        self.result_review_picker.currentIndexChanged.connect(self._select_result_review_row)
        self.result_review_display = ChoiceDisplay(self.result_review_picker, wrap=True)
        review_header.addWidget(self.result_review_display, 65)
        self.result_pier_picker = QComboBox()
        self.result_pier_picker.setAccessibleName("按墩位复核基坑")
        self.result_pier_picker.currentIndexChanged.connect(self._select_review_pier)
        self.result_pier_picker.hide()
        self._review_piers = []
        self._review_pit_slices = []
        self._review_aqueduct = False
        self._review_station_prefix = None
        self._pier_review_key = None
        review_header.addWidget(self.result_pier_picker)
        self.back_to_body = QPushButton("返回槽身断面")
        self.back_to_body.clicked.connect(self._return_to_aqueduct_body)
        self.back_to_body.hide()
        review_header.addWidget(self.back_to_body)
        self.result_restore_review_button = QPushButton("返回已计断面")
        self.result_restore_review_button.clicked.connect(self._return_to_measured_sections)
        self.result_restore_review_button.hide()
        review_header.addWidget(self.result_restore_review_button)
        self.result_review_layout.addLayout(review_header)
        self.review_excluded_picker = QComboBox()
        self.review_excluded_picker.setPlaceholderText("定位缺测、悬空或隧洞露顶区段")
        self.review_excluded_picker.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.review_excluded_picker.activated.connect(
            lambda index: self._locate_result_issue(self.review_excluded_picker.itemData(index)))
        self.review_excluded_picker.hide()
        review_header.addWidget(self.review_excluded_picker, 35)
        self.result_tabs.addTab(review_page, "断面复核")

        self.result_files_page = QWidget()
        files = QVBoxLayout(self.result_files_page)
        files.setContentsMargins(6, 7, 6, 6)
        self.result_file_status = _label("", wrap=True)
        files.addWidget(self.result_file_status)
        self.result_files_table = _table(("文件", "内容", ""), (0, 1))
        self.result_files_table.cellDoubleClicked.connect(self._open_result_file)
        files.addWidget(self.result_files_table)
        file_actions = QHBoxLayout()
        self.retry_delivery_button = QPushButton("重新生成完整成果")
        self.retry_delivery_button.setToolTip("重新生成工程量表和图纸，保存到新目录。")
        self.retry_delivery_button.clicked.connect(lambda: self._guard(self.choose_export_all, notice="保存成果"))
        self.retry_delivery_button.hide()
        file_actions.addWidget(self.retry_delivery_button)
        file_actions.addStretch()
        files.addLayout(file_actions)
        files.addStretch(1)
        self.result_tabs.addTab(self.result_files_page, "成果文件")

        # Calculation settings and delivery settings have separate purposes.
        self.sampling_controls = QWidget()
        sampling = QHBoxLayout(self.sampling_controls)
        sampling.setContentsMargins(0, 0, 0, 0)
        sampling.addWidget(_label("计算横断面最大间距"))
        self.step = QDoubleSpinBox()
        self.step.setRange(.25, 10000)
        self.step.setValue(20)
        self.step.setSuffix(" m")
        self.step.setToolTip("弯道自动加密，新断面同时参与算量与开挖包络。")
        sampling.addWidget(self.step)
        self.sampling_note = _label("", wrap=True)
        sampling.addWidget(self.sampling_note, 1)
        page.addWidget(self.sampling_controls)
        self.step.valueChanged.connect(lambda _: self._invalidate(reason="断面间距已调整"))
        self.step.valueChanged.connect(self._sampling_changed)
        self._sampling_changed()

        self.result_save_controls = QWidget()
        saving = QHBoxLayout(self.result_save_controls)
        saving.setContentsMargins(0, 0, 0, 0)
        saving.addWidget(_label("成果目录"))
        self.output_directory = QLineEdit(str(default_delivery_root()))
        self.output_directory.setToolTip("每次保存整套成果时新建目录。")
        saving.addWidget(self.output_directory, 1)
        self.output_directory_button = QPushButton("更改")
        self.output_directory_button.clicked.connect(self.choose_output_directory)
        saving.addWidget(self.output_directory_button)
        self.auto_delivery = QCheckBox("算完自动保存成果")
        self.auto_delivery.setChecked(True)
        self.auto_delivery.toggled.connect(self._refresh_results_stage)
        saving.addWidget(self.auto_delivery)
        self.drawing_settings_button = QPushButton("出图设置")
        self.drawing_settings_button.clicked.connect(lambda: self._guard(self.drawing_settings))
        saving.addWidget(self.drawing_settings_button)
        self.save_copy_button = QPushButton("按当前设置另存")
        self.save_copy_button.clicked.connect(lambda: self._guard(self.choose_export_all, notice="另存成果"))
        saving.addWidget(self.save_copy_button)
        page.addWidget(self.result_save_controls)

        line = QFrame()
        line.setFixedHeight(1)
        line.setStyleSheet("background:#E2E8F0;")
        page.addWidget(line)
        footer = QHBoxLayout()
        self.results_settings_note = _label("", wrap=True)
        set_role(self.results_settings_note, "chip")
        footer.addWidget(self.results_settings_note)
        self.results_interval_button = QPushButton("计算设置")
        self.results_interval_button.setCheckable(True)
        self.results_interval_button.clicked.connect(lambda: self._toggle_results_settings("calculation"))
        footer.addWidget(self.results_interval_button)
        self.results_delivery_settings_button = QPushButton("成果设置")
        self.results_delivery_settings_button.setCheckable(True)
        self.results_delivery_settings_button.clicked.connect(lambda: self._toggle_results_settings("delivery"))
        footer.addWidget(self.results_delivery_settings_button)
        self.records_toggle = QToolButton()
        self.records_toggle.setText("过程记录")
        self.records_toggle.setCheckable(True)
        footer.addWidget(self.records_toggle)
        footer.addStretch(1)
        self.calculate_button = QPushButton("开始算量")
        self.calculate_button.clicked.connect(lambda: self._guard(self._start_from_confirmation, notice="算量准备"))
        set_role(self.calculate_button, "primary")
        footer.addWidget(self.results_recalculate_button)
        footer.addWidget(self.calculate_button)
        self.open_delivery_button = self.file_delivery_button = self.export_button = QPushButton()
        set_role(self.open_delivery_button, "primary")
        self.open_delivery_button.clicked.connect(self._activate_delivery_action)
        footer.addWidget(self.open_delivery_button)
        page.addLayout(footer)
        self.result_details = QWidget()
        records = QVBoxLayout(self.result_details)
        records.setContentsMargins(0, 0, 0, 0)
        self.messages = QPlainTextEdit()
        self.messages.setReadOnly(True)
        self.messages.setMaximumHeight(94)
        records.addWidget(self.messages)
        self.records_toggle.toggled.connect(self.result_details.setVisible)
        self.result_details.hide()
        page.addWidget(self.result_details)
        self.result_tabs.currentChanged.connect(self._refresh_results_stage)
        self.sampling_controls.hide()
        self.result_save_controls.hide()
        return self.results_page

    def _toggle_results_settings(self, mode):
        self._result_setting_mode = "" if self._result_setting_mode == mode else mode
        self._refresh_results_stage()

    def _view_historical_result(self):
        self._results_preparing = False
        self._refresh_results_stage()

    def _show_calculation_confirmation(self):
        self._results_preparing = True
        self._refresh_results_stage()

    def _return_to_results_source(self):
        readiness = self._workbench_readiness()
        action = "design" if readiness.action == "design" else readiness.terrain_action
        if action:
            return self._open_workbench_readiness_action(action)

    def _start_from_confirmation(self):
        if self._workbench_readiness().can_calculate:
            return self.start_calculation()

    def _activate_delivery_action(self):
        if self._delivery_action_opens_directory:
            return self._guard(self.open_delivery_directory)
        return self._guard(self.choose_export_all, notice="保存成果")

    def _step_review(self, delta):
        button = self.next if delta > 0 else self.previous
        if button.isVisible() and button.isEnabled():
            button.click()

    def _sync_review_area_chips(self):
        section = self._records[min(self.slider.value(), len(self._records) - 1)] if self._records else {}
        areas = section.get("roles") or {}
        visible = (bool(areas) and self.view_combo.currentData() == "section" and
                   self.result_pier_picker.currentIndex() <= 0 and
                   (not self._review_aqueduct or self.show_aqueduct_earthwork.isChecked()))
        for role, name in (("excavation", "开挖面积"), ("topsoil_stripping", "表土剥离"),
                           ("backfill", "净回填"), ("embankment", "填筑")):
            chip = self.review_area_chips[role]
            area = (areas.get(role) or {}).get("area", 0)
            show = visible and (role != "topsoil_stripping" or area > 0)
            chip.setVisible(show)
            if show:
                chip.setText(f"{name} {area:,.3f} m²")

    def _refresh_results_stage(self, *_, readiness=None):
        if not hasattr(self, "results_settings_note"):
            return
        busy = getattr(self, "_ui_busy", False) or self.runner.isRunning()
        complete = self._result is not None and not (self._results_preparing or self._results_calculating)
        before = not complete and not self._results_calculating
        if before or complete:
            readiness = readiness or self._workbench_readiness()
        if self._results_calculating:
            stage = self.results_progress_page
            title = "正在算量"
        elif complete:
            stage = self.result_tabs
            title = "算量完成" if self._valid else "上次成果 · 需重算"
        else:
            stage = self.result_preflight
            title = "确认算量范围" if readiness.can_calculate else "算量准备"
        self.result_states.setCurrentWidget(stage)
        self.results_title.setText(title)
        self.results_history_button.setVisible(before and self._result is not None)
        review_available = not busy or getattr(self, "_saving_delivery", False)
        self.result_review_picker.setEnabled(review_available)
        self.result_restore_review_button.setEnabled(review_available)
        if hasattr(self, "station_spin"):
            self.station_spin.setReadOnly(not review_available or self._viewing_historical_result())
        has_design = bool(complete or (readiness and readiness.has_design))
        self.records_toggle.setVisible(has_design)
        self.results_interval_button.setVisible(before and has_design)
        self.results_delivery_settings_button.setVisible(has_design and (before or complete))
        if not before:
            self.calculate_button.hide()
            self.calculate_button.setEnabled(complete and not busy and readiness.can_calculate)
        self.results_interval_button.setChecked(before and self._result_setting_mode == "calculation")
        self.results_delivery_settings_button.setChecked(self._result_setting_mode == "delivery")
        self.sampling_controls.setVisible(before and self._result_setting_mode == "calculation")
        self.result_save_controls.setVisible(self.results_delivery_settings_button.isVisibleTo(self.results_page)
                                             and self._result_setting_mode == "delivery")
        saved = bool(complete and self.last_delivery_path and filesystem_path(self.last_delivery_path).is_dir())
        self._delivery_action_opens_directory = saved
        self.save_copy_button.setVisible(saved and self._valid)
        self.save_copy_button.setEnabled(not busy)
        can_manage_delivery = complete and (saved or self._valid)
        action_text = "保存全部成果"
        if saved:
            action_text = "打开成果目录" if self._valid else "打开上次成果目录"
        set_role(self.open_delivery_button, "primary" if self._valid else "secondary")
        set_role(self.results_recalculate_button, "secondary" if self._valid else "primary")
        self.open_delivery_button.setText(action_text)
        self.open_delivery_button.setEnabled(can_manage_delivery and not busy)
        self.open_delivery_button.setVisible(complete)
        self.retry_delivery_button.setEnabled(saved and self._valid and not busy)
        note = ""
        if before:
            saving = "计算后自动保存" if self.auto_delivery.isChecked() else "计算后手动保存"
            note = f"最大间距 {self.step.value():g} m · 弯道自动加密 · {saving}"
        elif saved:
            note = "已有整套成果目录" if self._valid else "上次成果已保存"
        stale = complete and not self._valid
        self.results_stale_reason.setVisible(stale)
        if stale:
            reasons = list(getattr(self, "_result_stale_reasons", ()))
            if readiness.terrain_action and self.terrain_path.text():
                reasons.append("地形文件待恢复")
            if readiness.design_stale:
                reasons.append("水面线资料已变化")
            self.results_stale_reason.setText(" · ".join(dict.fromkeys(reasons)) or "当前计量输入已变化")
        self.results_settings_note.setText(note)
        self.results_settings_note.setVisible(has_design and bool(note))
        self.results_recalculate_button.setVisible(complete)
        if complete:
            self.results_recalculate_button.setText("重新算量" if readiness.can_calculate else self._workbench_action_text(readiness))
            self.results_recalculate_button.setEnabled(not busy)
            self._refresh_result_display(saved)
        elif before:
            self._refresh_calculation_confirmation(busy, readiness)

    def _refresh_calculation_confirmation(self, busy, readiness):
        tasks = readiness.snapshot.tasks
        rows = _confirmation_rows(readiness)
        self.preflight_count.setVisible(readiness.has_design)
        self.empty_project_actions.setVisible(not readiness.has_design)
        self.preflight_count.set_readiness(readiness)
        partial = readiness.can_calculate and readiness.pending_count > 0
        self.partial_scope_note.setVisible(partial)
        if partial:
            pending = sum(entry.pending_parts for entry in readiness.rows)
            ready = sum(entry.ready_parts for entry in readiness.rows)
            note = (f"本次将自动跳过 {pending} 处待补区段，" if pending else "本次将") + f"计量 {ready} 处已就绪区段。"
            if readiness.pending_support:
                note += f" 另有 {len(readiness.pending_support)} 项坡面支护待补。"
            self.partial_scope_note.setText(note)
        self.result_preflight_table.setVisible(bool(rows))
        self.result_preflight_empty.setVisible(not rows)
        key = (rows, tasks)
        if key != self._results_preparation_key:
            _fill(self.result_preflight_table, [row[:4] for row in rows])
            for index, row in enumerate(rows):
                item = self.result_preflight_table.item(index, 3)
                item.setData(STATUS_ROLE, row[4])
            self._filter_confirmation(self.preflight_count.active_filter)
            self.results_task_table.set_tasks(tasks)
            self._results_preparation_key = key
        self.results_task_table.setVisible(bool(tasks))
        self.results_task_table.setEnabled(not busy)
        action = readiness.action
        self.results_draft_button.setVisible(readiness.has_draft)
        self.results_draft_button.setEnabled(not busy)
        source_action = "design" if action == "design" else readiness.terrain_action
        self.results_source_button.setVisible(readiness.has_design and source_action is not None)
        self.results_source_button.setEnabled(not busy)
        if source_action is not None:
            self.results_source_button.setText(self._workbench_action_text(readiness, action=source_action))
        self.calculate_button.setVisible(readiness.can_calculate)
        self.calculate_button.setEnabled(not busy and readiness.can_calculate)
        submission_labels = {"partial_bore": "先算非开挖洞挖", "partial_ready": "先算已就绪区段"}
        self.calculate_button.setText(submission_labels.get(action, "开始算量"))
        has_scope = any(row.parts for row in readiness.snapshot.rows)
        self.result_scope_button.setVisible(has_scope)
        self.result_scope_button.setEnabled(has_scope and not busy)
        terrain_first = bool(readiness.terrain_action and sum(row.pending_parts for row in readiness.rows) > sum(row.ready_parts for row in readiness.rows))
        set_role(self.calculate_button, "secondary" if terrain_first else "primary")
        for button, primary in (
            (self.results_source_button, action == source_action or terrain_first),
            (self.result_scope_button, action == "scope"),
            (self.results_draft_button, action == "draft"),
        ):
            set_role(button, "primary" if primary else "secondary")

    def _filter_confirmation(self, state):
        table = self.result_preflight_table
        height = table.horizontalHeader().sizeHint().height() + 4
        for row in range(table.rowCount()):
            visible = not state or table.item(row, 3).data(STATUS_ROLE) == state
            table.setRowHidden(row, not visible)
            if visible:
                height += table.rowHeight(row)
        table.setMaximumHeight(height + 2)

    def _refresh_review_picker(self):
        historical = self._viewing_historical_result()
        detached = bool(self._skipped_section_message and self.result_review_picker.currentIndex() < 0)
        if historical:
            if self._query_view and self._records and self._records[0] is self._query_view["section"]:
                self._historical_review_id = self._records[0]["asset_id"]
            source = self._result.get("assets") or self._result.get("rows") or []
            inputs = (self._result.get("inputs") or {}).get("workbench") or {}
            buildings = _saved_buildings(inputs)
            names = {key: name for key, (_, name) in _display_routes(inputs, self._source_channel_name).items()}
            prefixes = _route_prefixes(inputs)
            rows = tuple((asset.get("asset_id"), names.get(str(asset.get("route_id"))) or asset.get("network_name")
                          or str(asset.get("route_id") or ""), _result_building_name(asset, buildings),
                          _result_span(asset, prefixes))
                         for asset in source if asset.get("asset_id") in self._section_groups)
            selection = self._historical_review_id
        else:
            names = {row.route_id: row.route_name for row in self._section_preparation().rows}
            prefixes = _route_prefixes(self._inputs)
            rows = tuple((index, names.get(route_identity(network), str((network or {}).get("name") or "")),
                          building_display_name(asset),
                          _result_span({**asset, "route_id": self._result_route_id(network)}, prefixes))
                         for index, (network, asset) in enumerate(self._all_assets()))
            selection = self.table.currentRow()
        picker = self.result_review_picker
        if not detached:
            picker.setPlaceholderText("未计区段")
        picker.blockSignals(True)
        if rows != self._result_review_rows:
            picker.clear()
            for key, *parts in rows:
                picker.addItem(" · ".join(value for value in parts if value), key)
            self._result_review_rows = rows
        index = picker.findData(selection)
        picker.setCurrentIndex(-1 if detached else max(0, index) if historical and rows else index)
        picker.setToolTip(picker.currentText())
        picker.blockSignals(False)
        self.result_review_display.refresh()
        if detached:
            active = getattr(self, "_skipped_range_record", None) or {}
            self.query_button.setEnabled(self._valid and active.get("code") in {"survey_terrain_unmeasured", "tunnel_exposed"})
        elif historical and picker.currentData() != self._historical_review_id:
            self._restore_review_records()

    def _select_result_review_row(self, _):
        row = self.result_review_picker.currentData()
        if self._viewing_historical_result():
            self._restore_review_records()
        elif row is not None and row == self.table.currentRow():
            self._selection_changed()
        elif row is not None:
            self.table.selectRow(row)

    def _set_aqueduct_review_owner(self, asset_id):
        """Read pier geometry from the same measured snapshot as the sections."""
        key = (id(self._result), asset_id)
        if self._pier_review_key == key and self._result is not None:
            return
        self._pier_review_key = key
        payload = self._result or {}
        rows = payload.get("assets") or payload.get("rows") or ()
        row = next((r for r in rows if r.get("asset_id") == asset_id), None)
        source = (payload.get("inputs") or {}).get("workbench") or self._inputs
        if row is None and asset_id is not None:
            try:
                owner, selected = self.selected_asset()
            except ValueError:
                pass
            else:
                row = {**selected, "route_id": self._result_route_id(owner)}
                source = self._inputs
        prefixes = _route_prefixes(source)
        self._review_station_prefix = _station_prefix(row, prefixes) if row else None
        self._review_aqueduct = is_aqueduct(row or {})
        self.station_spin.set_station_prefix(self._review_station_prefix)
        self.show_aqueduct_earthwork.blockSignals(True)
        self.show_aqueduct_earthwork.setChecked(False)
        self.show_aqueduct_earthwork.blockSignals(False)
        self._review_piers = [p for p in payload.get("aqueduct_substructure_piers") or ()
                              if p.get("asset_id") == asset_id]
        self._review_pit_slices = [r for r in rows if r.get("generated_aqueduct_foundation")
                                   and r.get("parent_asset_id") == asset_id and r.get("asset_id") in self._section_groups
                                   ] if self._review_aqueduct and not self._review_piers else []
        picker = self.result_pier_picker
        picker.blockSignals(True)
        picker.clear()
        if self._review_piers or self._review_pit_slices:
            picker.addItem("按墩位复核基坑…", None)
            for pier in self._review_piers:
                station = _station_text(pier["station"], prefixes.get(str(pier.get("route_id")), "K"))
                picker.addItem(f"{pier['label']} · {station}", pier["pier_id"])
            for pit in self._review_pit_slices:
                name = _result_building_name(pit, {}).removeprefix((row or {}).get("name", "") + " · ")
                picker.addItem(f"{name} · {_result_span(pit, prefixes)}", pit["asset_id"])
        self.back_to_body.setVisible(bool(row and row.get("generated_aqueduct_foundation") and row.get("parent_asset_id")))
        self._pit_parent = (row.get("parent_asset_id"), row.get("parent_route_id")) if row else (None,None)
        picker.setVisible(bool(self._review_piers or self._review_pit_slices))
        picker.blockSignals(False)

    def _return_to_aqueduct_body(self):
        asset_id, route = getattr(self, "_pit_parent", (None,None))
        if asset_id:
            if self._viewing_historical_result():
                self.result_review_picker.setCurrentIndex(self.result_review_picker.findData(asset_id))
            else:
                self._select_result_asset(asset_id, route)
        else:
            self.result_pier_picker.setCurrentIndex(0)

    def _select_review_pier(self, index):
        self.back_to_body.setVisible(index > 0)
        if index > 0 and self._review_pit_slices:
            pit = self._review_pit_slices[index - 1]
            if self._viewing_historical_result():
                self.result_review_picker.setCurrentIndex(self.result_review_picker.findData(pit["asset_id"]))
                self._restore_review_records()
            else:
                self._select_result_asset(pit["asset_id"], pit.get("route_id"))
            self.view_combo.setCurrentIndex(self.view_combo.findData("section"))
            if self._records:
                nearest = min(range(len(self._records)), key=lambda i: abs(self._records[i]["station"]))
                self.slider.setValue(nearest)
            return
        if index > 0:
            self.view_combo.setCurrentIndex(self.view_combo.findData("section"))
            self.result_pit_view.set_piers(self._review_piers, index - 1)
            self.result_pit_view.set_mode("pit")
            self._draw()
        else:
            self._browse_changed(self.slider.value())

    def _viewing_historical_result(self):
        return self._result is not None and not (self._valid or self._results_preparing or self._results_calculating)

    def _restore_review_records(self):
        if self._viewing_historical_result():
            self._historical_review_id = self.result_review_picker.currentData()
            self._set_review_records(self._historical_review_id)
        else:
            self._selection_changed()

    def _return_to_measured_sections(self):
        station = self.station_spin.value()
        self._restore_review_records()
        if self._records:
            nearest = min(range(len(self._records)), key=lambda i: abs(self._records[i]["station"] - station))
            self.slider.setValue(nearest)

    def _refresh_result_display(self, saved):
        payload = self._result
        basis = (payload.get("quantity_basis") or {}).get("label", "")
        from .workbench_panel import result_scope_prefix
        headline = result_scope_prefix(payload).rstrip("；") or basis or ("试算草稿" if payload.get("test_only") else "")
        section_count = len(payload.get("sections") or [])
        if section_count:
            headline = " · ".join(filter(None, (f"{section_count:,} 个计算断面", headline)))
        self.result_basis.setText(headline)
        self.result_basis.setVisible(bool(headline))
        saved_path = self.last_delivery_path if saved else ""
        failures = self._refresh_result_files(bool(section_count), saved_path)
        self.retry_delivery_button.setVisible(self._valid and bool(failures))
        status = f"输出目录：{saved_path}" if saved_path else (
            "成果待保存" if self._valid else "按当前输入完成算量后可保存成果。")
        if failures:
            status += "\n待补导图纸 " + "、".join(failures)
            self.results_settings_note.setText("工程量表已保存，部分图纸待补导")
        self.result_file_status.setText(status)
        self.result_file_status.setToolTip(self.result_file_status.text())
        self._refresh_review_picker()
        if payload is self._rendered_result:
            self._refresh_issue_action()
            return
        self._rendered_result = payload
        self._populate_quantity_result(payload)

    def _populate_quantity_result(self, payload):
        from 土石方计算.services.dedicated_structure_geometry import TUNNEL_TYPES

        validation = payload.get("validation") or {}
        no_sections = any(validation.get(key) for key in ("automatic_terrain_unmeasured_only",
                          "automatic_unsupported_only", "automatic_tunnel_exposed_only"))
        bore_rows = payload.get("trenchless_excavation_rows") or []
        pending_bores = sum(item.get("trenchless_excavation_volume") is None for item in bore_rows)
        notes = ["本次无已计施工断面"] if no_sections else []
        if (payload.get("special_pipe_materials") or {}).get("length_mode_active"):
            notes.append("特殊材料按录入长度计量，土方保留原断面依据。")
        if pending_bores:
            notes.append(f"{pending_bores} 段洞挖待补资料")
        rows = payload.get("assets") or payload.get("rows") or []
        structural = any(is_aqueduct(row) for row in rows) or bool(payload.get("aqueduct_substructure_piers"))
        if structural:
            unclassified = payload.get("unclassified_excavation_volume")
            if unclassified is None and payload.get("overburden_volume") is None and payload.get("bedrock_volume") is None:
                unclassified = payload.get("excavation_volume")
            if unclassified:
                notes.append(f"未分层开挖 {unclassified:,.3f} m³")
            if payload.get("embankment_volume", 0.) and payload["embankment_volume"] >= .0005:
                notes.append(f"填筑 {payload['embankment_volume']:,.3f} m³")
        has_topsoil = bool(payload.get("topsoil_stripping_ranges"))
        for key, name, applicable in (
                ("topsoil_stripping_volume", "表土剥离", has_topsoil),
                ("trenchless_excavation_volume", "已计非开挖洞挖" if pending_bores else "非开挖洞挖", bool(bore_rows)),
                ("all_concrete_volume", "混凝土合计", not structural and (
                    bool(payload.get("all_concrete_volume")) or validation.get("sluice_gate_only")))):
            value = payload.get(key)
            chip = self.result_metric_chips[key]
            chip.setVisible(bool(applicable and value is not None))
            if applicable and value is not None:
                chip.setText(f"{name}  {value:,.3f} m³")
        self.result_metrics.setText("　 · 　".join(notes))
        self.result_metrics.setVisible(bool(notes))
        section_excavation = payload.get("excavation_volume")
        mined = sum(row.get("excavation_volume") or 0.0 for row in rows
                    if row.get("section_type") in TUNNEL_TYPES or row.get("kind") == "tunnel")
        chip = self.result_metric_chips["tunnel_excavation_volume"]
        chip.setVisible(mined >= .0005)
        chip.setText(f"隧洞洞挖  {mined:,.3f} m³")
        metrics = {
            "open_excavation_volume": max(0.0, section_excavation - mined) if section_excavation is not None else None,
            "total_excavation_volume": payload.get("total_excavation_volume") if bore_rows else section_excavation,
            "backfill_volume": payload.get("backfill_volume"), "embankment_volume": payload.get("embankment_volume"),
        }
        has_non_aqueduct = any(not is_aqueduct(row) for row in rows)
        if structural and all(payload.get(key) is None for key in ("overburden_volume", "bedrock_volume")):
            if not has_non_aqueduct and mined < .0005:
                metrics.pop("open_excavation_volume")
            metrics["all_concrete_volume"] = payload.get("all_concrete_volume", 0.)
        elif structural and not has_non_aqueduct and mined < .0005:
            metrics = {key:payload.get(key) for key in (
                "overburden_volume", "bedrock_volume", "backfill_volume", "all_concrete_volume")}
        elif structural:
            metrics["all_concrete_volume"] = payload.get("all_concrete_volume", 0.)
        piles = [pile for pier in payload.get("aqueduct_substructure_piers") or () for pile in pier.get("piles") or ()]
        self.result_pile_summary.setVisible(bool(piles))
        if piles:
            length = fsum(p["length_m"] for p in piles)
            self.result_pile_summary.setText(f"灌注桩 {len(piles)} 根 / {length:,.3f} m")
        self.result_metric_strip.setVisible(any(v is not None for v in metrics.values()) and not (
            no_sections and not bore_rows or validation.get("sluice_gate_only")))
        for key, label in self.result_metric_values.items():
            self.result_metric_tiles[key].setVisible(key in metrics)
            label.setText(f"{metrics[key]:,.3f}" if metrics.get(key) is not None else "—")
        self._result_quantity_rows = rows
        source = (payload.get("inputs") or {}).get("workbench") or {}
        buildings = _saved_buildings(source)
        route_names = {key: name for key, (_, name) in _display_routes(source, self._source_channel_name).items()}
        prefixes = _route_prefixes(source)

        def amount(row, key):
            return f"{row[key]:,.3f}" if row.get(key) is not None else "—"

        groups = []
        warning_rows = []
        if bore_rows and not rows:
            self.result_quantity_heading.setText("非开挖洞挖明细")
            headers = ("线路", "建筑物", "起止桩号", "施工方式", "洞挖（m³）", "状态")
            numeric_columns = (4,)
            table_rows = []
            for item in bore_rows:
                route = str(item.get("route_id") or item.get("network_id") or "")
                status = "已计" if item.get("trenchless_excavation_volume") is not None else "待补资料"
                table_rows.append((route_names.get(route) or route_display_name(route), _result_building_name(item, buildings),
                                   _result_span(item, prefixes),
                                   item.get("construction_method") or "—", amount(item, "trenchless_excavation_volume"), status))
        else:
            self.result_quantity_heading.setText("分建筑物工程量")
            mixed_positions = any(row.get("coordinate_kind") == "pit_local_slice"
                                  or row.get("route_id") == "independent_pits" for row in rows)
            quantities = (("excavation_volume", "开挖合计（m³）" if has_topsoil else "开挖（m³）"),
                          ("backfill_volume", "净回填（m³）" if has_topsoil else "回填（m³）"),
                          ("embankment_volume", "填筑（m³）"))
            if has_topsoil:
                quantities += (("topsoil_stripping_volume", "表土剥离（m³）"),)
            headers = ("线路", "建筑物", "桩号 / 局部位置" if mixed_positions else "起止桩号",
                       *(label for _, label in quantities))
            numeric_columns = tuple(range(3, len(headers)))
            table_rows = []
            self._result_quantity_rows = []
            for row, pits in quantity_groups(rows):
                name = _result_building_name(row, buildings)
                line = route_names.get(str(row.get("route_id")), row.get("network_name", ""))
                total = dict(row)
                if pits:
                    for key, _ in quantities:
                        values = [member[key] for member in (row, *pits) if member.get(key) is not None]
                        total[key] = fsum(values) if values else None
                    name += f"（含 {len(pits)} 处下部基坑）"
                    groups.append((len(table_rows), len(pits), name, amount(row, "excavation_volume")))
                table_rows.append((line, name, _result_span(row, prefixes), *(amount(total, k) for k, _ in quantities)))
                self._result_quantity_rows.append(row)
                warnings = steep_pits(pits, payload.get("aqueduct_substructure_piers") or ())
                for pit in pits:
                    name = _result_building_name(pit, buildings).removeprefix(row.get("name", "") + " · ")
                    if pit["asset_id"] in warnings:
                        name += " · 陡坡大开挖"
                        warning_rows.append(len(table_rows))
                    table_rows.append((line, "　" + name, _result_span(pit, prefixes),
                                       *(amount(pit, k) for k, _ in quantities)))
                    self._result_quantity_rows.append(pit)
        self.result_quantity_table.setRowCount(0)
        self.result_quantity_table.setColumnCount(len(headers))
        self.result_quantity_table.setHorizontalHeaderLabels(headers)
        _fill(self.result_quantity_table, table_rows, numeric_columns)
        for row, count, name, parent_cut in groups:
            button = QToolButton()
            button.setCheckable(True)
            button.setAutoRaise(True)
            button.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
            button.setArrowType(Qt.RightArrow)
            button.setText(name)
            button.setToolTip(f"{name} · 槽身及接岸开挖 {parent_cut} m³")
            button.setAccessibleName(name)
            self.result_quantity_table.setCellWidget(row, 1, button)
            def toggle(expanded, first=row, length=count, control=button):
                control.setArrowType(Qt.DownArrow if expanded else Qt.RightArrow)
                for child in range(first + 1, first + length + 1):
                    self.result_quantity_table.setRowHidden(child, not expanded)
            button.toggled.connect(toggle)
            toggle(False)
        for row in warning_rows:
            self.result_quantity_table.item(row, 1).setForeground(QColor("#995C08"))
        self.result_quantity_table.fit_result(table_rows, numeric_columns)
        self.result_quantity_heading.setVisible(bool(table_rows))
        self.result_quantity_table.setVisible(bool(table_rows))
        components = [
            item for item in (payload.get("quantity_items") or ())
            if item.get("quantity") is None or float(item.get("quantity")) != 0.0
        ]
        self.component_button.setVisible(bool(components))
        self.component_button.setText(f"材料构件明细（{len(components)} 项）")
        self.trenchless_button.setVisible(bool(bore_rows))
        self.trenchless_button.setText(f"非开挖洞挖明细（{len(bore_rows)} 段）")
        self._populate_result_issues(payload, route_names)

    def _open_result_file(self, row, _column):
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices
        from qfluentwidgets import InfoBar
        item = self.result_files_table.item(row, 0)
        if item is None:
            return
        directory = item.data(Qt.UserRole)
        if directory and self._delivery_matches_result(directory, self._result):
            path = filesystem_path(directory) / item.text()
            if (item.text() not in self._result_drawing_failures and path.is_file()
                    and QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))):
                return
        InfoBar.warning("文件尚未打开", "请先保存该项成果，或检查成果目录中的文件。", parent=self)

    def _refresh_result_files(self, has_sections, saved_path):
        key = (has_sections, saved_path)
        if key == getattr(self, "_result_files_key", None):
            return self._result_drawing_failures

        from 土石方计算.services.workbench_delivery import read_delivery_manifest
        manifest = read_delivery_manifest(saved_path)
        failures = manifest.get("drawing_failures")
        if not isinstance(failures, dict):
            failures = {}
        files = [("工程量.xlsx", "分建筑物工程量、结构形式汇总及区段明细")]
        if has_sections:
            files.append(("施工断面.dxf", "施工断面与面积"))
            recorded = {record.get("path") for record in manifest.get("files") or () if isinstance(record, dict)}
            recorded.update(failures)
            if "开挖线.dxf" in recorded and "挖填平面外包络.dxf" not in recorded:
                files.append(("开挖线.dxf", "开挖开口线"))
            else:
                files.append(("挖填平面外包络.dxf", "开挖开口线、填筑边界线和挖填联合包络线"))
        failures = {name: failures[name] for name, _ in files if name in failures}
        _fill(self.result_files_table, [
            (name, f"待补导 · {failures[name]}" if name in failures else description)
            for name, description in files
        ])
        table = self.result_files_table
        for row_index, (name, _) in enumerate(files):
            table.item(row_index, 0).setData(Qt.UserRole, saved_path)
            button = QPushButton("打开")
            button.setAccessibleName("打开" + name)
            button.setEnabled(bool(saved_path and name not in failures and (filesystem_path(saved_path) / name).is_file()))
            button.clicked.connect(lambda checked=False, row=row_index: self._open_result_file(row, 0))
            table.setCellWidget(row_index, 2, button)
        table.setFixedHeight(table.horizontalHeader().sizeHint().height() +
                             sum(table.rowHeight(i) for i in range(table.rowCount())) + 4)
        self._result_files_key = key
        self._result_drawing_failures = failures
        return failures

    def _populate_result_issues(self, payload, route_names):
        from 土石方计算.io.unsupported_range_tables import skipped_range_building_name
        from 土石方计算.services.earthwork_scope import is_trenchless_exclusion
        from 土石方计算.services.unmeasured_terrain_scope import AUTOMATIC_TERRAIN_GAP_CODE
        from 土石方计算.services.unsupported_pipe_scope import AUTOMATIC_UNSUPPORTED_PIPE_CODE

        output = []
        targets = []
        seen = set()
        inputs = payload.get("inputs") or {}
        source = inputs.get("workbench") or {}
        prefixes = _route_prefixes(source)
        schedule_reasons = {}
        for issue in payload.get("quantity_scope_issues") or ():
            if issue.get("source_asset_ref") and issue.get("message"):
                schedule_reasons.setdefault(issue["source_asset_ref"], []).append(issue["message"])
        for item in payload.get("excluded_assets") or []:
            code = item.get("code")
            start, end = item.get("station_start"), item.get("station_end")
            route = str(item.get("route_id") or item.get("network_id") or "")
            name = item.get("name") or item.get("building_name") or item.get("asset_id") or "未命名建筑物"
            if code in (AUTOMATIC_TERRAIN_GAP_CODE, AUTOMATIC_UNSUPPORTED_PIPE_CODE):
                name = skipped_range_building_name(item, inputs)
            elif name in ("-", "—", "/", "未命名"):
                name = item.get("source_type") or ("倒虹吸" if item.get("kind") == "siphon" else "有压管道")
            source_id = item.get("source_asset_id") or item.get("parent_asset_id") or item.get("asset_id") or name
            if code in (AUTOMATIC_TERRAIN_GAP_CODE, AUTOMATIC_UNSUPPORTED_PIPE_CODE):
                kind = "地形缺测" if code == AUTOMATIC_TERRAIN_GAP_CODE else "悬空"
                label = (item.get("reason") or kind) if code == AUTOMATIC_TERRAIN_GAP_CODE else kind
                if reasons := schedule_reasons.get(item.get("source_asset_ref")):
                    label += " · " + "；".join(dict.fromkeys(reasons))
            elif code == "tunnel_exposed" and item.get("scope_status") == "automatic_excluded_interval":
                kind = "隧洞露顶待计"
                label = "待计 · " + (item.get("reason") or "隧洞开挖轮廓出露原地面")
            elif item.get("scope_status") == "automatic_deferred":
                kind = "pending"
                label = "待补 · " + (item.get("reason") or "施工资料")
            elif is_trenchless_exclusion(item):
                continue
            else:
                kind = ""
                label = "本次不计"
            key = (kind, route, source_id, start, end)
            if key in seen:
                continue
            seen.add(key)
            line = route_names.get(route) or item.get("route_name") or item.get("network_name") or route_display_name(route)
            place = " / ".join(str(value) for value in (line, name) if value)
            length = f"{end-start:,.3f}" if start is not None and end is not None else "—"
            output.append((quantity_message(label), place, _result_span(item, prefixes), length))
            targets.append((kind, item))
        displayed_routes = _display_routes(source, self._source_channel_name)
        for candidate, row in pending_connection_entries(source, displayed_routes, self._source_channel_name):
            if not row.issues:
                continue
            start, end = candidate.get("station_start"), candidate.get("station_end")
            length = f"{end-start:,.3f}" if start is not None and end is not None else "—"
            output.append((f"待补 · {row.detail}", f"{row.route_name} / {row.name}", _result_span(candidate, prefixes), length))
            targets.append(("transition", candidate))
        self._result_scope_targets = targets
        self.review_excluded_picker.clear()
        for index, (kind, _) in enumerate(targets):
            if kind in {"地形缺测", "悬空", "隧洞露顶待计"}:
                label, place, interval, _ = output[index]
                self.review_excluded_picker.addItem(f"{place} · {interval} · {label}", index)
        self.review_excluded_picker.setCurrentIndex(-1)
        self.review_excluded_picker.setVisible(self.review_excluded_picker.count() > 0)
        _fill(self.result_issue_table, output)
        for index, (kind, _) in enumerate(targets):
            cell = self.result_issue_table.item(index, 0)
            cell.setData(STATUS_ROLE, "pending" if kind else "excluded")
            cell.setData(STATUS_BADGE_ROLE, {"transition": "待补", "pending": "待补",
                                              "隧洞露顶待计": "隧洞露顶"}.get(kind, kind or "本次不计"))
        self.result_tabs.setTabText(1, f"未计范围（{len(output)}）")
        self._filter_result_issues(next((key for key, button in self.issue_filters.items() if button.isChecked()), "全部"))
        for button in self.issue_filters.values():
            button.setVisible(bool(output))
        self.result_issue_heading.show()
        self.result_locate_button.setVisible(any(kind for kind, _ in targets))
        self.result_issue_table.setCurrentCell(-1, -1)
        self._refresh_issue_action()

    def _filter_result_issues(self, category):
        for key, button in self.issue_filters.items():
            button.setChecked(key == category)
        self.result_issue_table.setCurrentCell(-1, -1)
        count = self.result_issue_table.rowCount()
        has_visible = False
        for row in range(count):
            badge = self.result_issue_table.item(row, 0).data(STATUS_BADGE_ROLE)
            matches = category == "全部" or category == badge
            self.result_issue_table.setRowHidden(row, not matches)
            has_visible |= matches
        self.result_issue_table.setVisible(has_visible)
        self.result_issue_empty.setText(f"没有“{category}”区段" if count else "本次没有未计范围")
        self.result_issue_empty.setVisible(not has_visible)

    def _refresh_issue_action(self):
        row = self._result_issue_index()
        kind = self._result_scope_targets[row][0] if 0 <= row < len(self._result_scope_targets) else ""
        pending = kind in {"pending", "transition"}
        self.result_locate_button.setEnabled(bool(kind) and not (pending and self._viewing_historical_result()))
        self.result_locate_button.setText("处理所选待补事项" if pending else "查看选中区段")

    def _result_issue_index(self):
        row = self.result_issue_table.currentRow()
        if row < 0 and len(self._result_scope_targets) == 1:
            return 0
        return row

    def _select_result_asset(self, asset_id, route_id=None, source_id=None):
        fallback = None
        for index, (network, asset) in enumerate(self._all_assets()):
            if route_id and str(route_id) != self._result_route_id(network):
                continue
            if asset_id is not None and self._measured_asset_id(network, asset) == asset_id:
                fallback = index
                break
            if fallback is None and source_id and source_id in (
                    asset.get("asset_id"), asset.get("source_asset_id"), asset.get("parent_asset_id"),
                    (asset.get("automatic_unsupported_pipe_origin") or {}).get("source_asset_id"),
                    (asset.get("automatic_terrain_gap_origin") or {}).get("source_asset_id"),
                    (asset.get("automatic_tunnel_exposure_origin") or {}).get("source_asset_id")):
                fallback = index
        if fallback is None:
            return False
        self.table.selectRow(fallback)
        self._restore_review_records()
        self._refresh_review_picker()
        return True

    def _review_quantity_row(self, row, _column):
        if 0 <= row < len(self._result_quantity_rows):
            item = self._result_quantity_rows[row]
            self.result_tabs.setCurrentIndex(2)
            pier_id = item.get("substructure_pier_id")
            if pier_id and any(p.get("asset_id") == item.get("parent_asset_id") and p.get("pier_id") == pier_id
                               for p in (self._result or {}).get("aqueduct_substructure_piers") or ()):
                parent = item["parent_asset_id"]
                if self._viewing_historical_result():
                    self.result_review_picker.setCurrentIndex(self.result_review_picker.findData(parent))
                    self._restore_review_records()
                else:
                    self._select_result_asset(parent, item.get("parent_route_id"))
                index = self.result_pier_picker.findData(pier_id)
                if index > 0:
                    self.result_pier_picker.setCurrentIndex(index)
                    return
            if self._viewing_historical_result():
                self.result_review_picker.setCurrentIndex(self.result_review_picker.findData(item.get("asset_id")))
                self._restore_review_records()
            else:
                self._select_result_asset(item.get("asset_id"), item.get("route_id"), item.get("original_asset_id"))

    def _locate_result_issue(self, row):
        if not 0 <= row < len(self._result_scope_targets):
            return
        kind, item = self._result_scope_targets[row]
        if kind == "transition":
            if not self._viewing_historical_result():
                self._guard(lambda: self._show_connection_editor(item["candidate_id"]), notice="连接段设置")
        elif kind == "pending":
            if self._viewing_historical_result():
                return
            route = str(item.get("route_id") or "")
            task = next((task for task in self._section_preparation().tasks
                         if task.route_id == route and task.asset_id == item.get("asset_id")), None)
            if task:
                self._guard(lambda: self._open_section_task(task), notice="施工待补")
            elif item.get("code") in {"missing_terrain", "section_terrain_unavailable"}:
                self._navigate_workflow(0, prepare=False)
                self.terrain_button.setFocus()
                self._show_workflow_hint("terrain", f"{self.result_issue_table.item(row, 1).text()} · {quantity_message(item.get('reason') or '计算地形待补')}。"
                                         "请导入覆盖该区段的地形后重新算量。")
            else:
                owner = item.get("source_asset_id") or item.get("asset_id")
                self._guard(lambda: self._open_section_preparation_item(route, owner), notice="施工待补")
        elif kind:
            self.result_tabs.setCurrentIndex(2)
            source = item.get("source_asset_id") or item.get("parent_asset_id") or item.get("asset_id")
            if self._viewing_historical_result():
                index = self.result_review_picker.findData(source)
                selected = index >= 0
                self.result_review_picker.setCurrentIndex(index)
            else:
                selected = self._select_result_asset(item.get("asset_id"), item.get("route_id"), source)
            if not selected:
                self.result_review_picker.blockSignals(True)
                self.result_review_picker.setCurrentIndex(-1)
                self.result_review_picker.blockSignals(False)
                self.result_review_display.refresh()
            self.view_combo.setCurrentIndex(self.view_combo.findData("section"))
            start, end = item["station_start"], item["station_end"]
            review = item.get("review_section") or {}
            self.station_spin.setValue(review.get("station", start))
            place = self.result_issue_table.item(row, 1).text()
            has_records = selected and bool(self._records)
            interval = self.result_issue_table.item(row, 2).text()
            self._show_skipped_section({"review_section": review, "excluded_range": item, "message": f"{place} · {item.get('reason') or kind} · "
                                                   f"{interval}（{end-start:.3f} m）"})
            self.result_restore_review_button.setVisible(has_records)
            if not selected:
                self.query_button.setEnabled(self._valid and kind in {"地形缺测", "隧洞露顶待计"})
