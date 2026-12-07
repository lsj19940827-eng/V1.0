"""Pipe parameters and explicitly selected batch targets in the preparation overview."""
from __future__ import annotations

from PySide6.QtCore import QSignalBlocker, Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QHBoxLayout, QHeaderView, QLabel, QPushButton, QTableWidget,
    QTableWidgetItem, QVBoxLayout, QWidget,
)

from 土石方计算.services.pipe_batch_parameters import (
    length_material_batch_overrides, pipe_batch_field_values, pipe_batch_objects,
)
from 土石方计算.services.pipe_dimensions import construction_pipe_dimension_values
from 土石方计算.services.pipe_general_section import effective_pipe_sections
from 土石方计算.services.pipe_special_route_overview import pipe_special_route_overview
from 土石方计算.services.pipe_special_segments import segment_records
from 土石方计算.services.section_scheme_bindings import format_station
from 土石方计算.services.special_pipe_materials import list_special_material_groups
from .pipe_profile_sources import profile_source_badge
from .pipe_section_form import construction_value_text, excavation_side_text, excavation_slope_text, paired_values
from .readiness_widgets import STATUS_ROLE, StatusPillDelegate
from .section_preparation import asset_root, building_display_name, route_identity
from .theme import set_role
from .theme import set_role


def _joined(values):
    return " / ".join(dict.fromkeys(values)) or "—"


def _size(values, field, scale=1):
    return _joined(f"{row[field] * scale:g}" if row.get(field) is not None else "—" for row in values)


def _batch_values(parts, field):
    return _joined(construction_value_text(value) for part in parts for value in pipe_batch_field_values([part], field))


def _with_length_values(text, parts, rows, field):
    if not rows:
        return text
    differences = []
    for side, label in (("left", "左"), ("right", "右")):
        name = field + "_" + side
        path = "construction." + name
        if field == "excavation_slope":
            ordinary = {excavation_side_text(part, side) for part in parts}
        else:
            ordinary = {construction_value_text((part.get("construction") or {}).get(name)) for part in parts}
        explicit = [construction_value_text(row[path]) for row in rows if path in row]
        if explicit and set(explicit) != ordinary:
            differences.append(label + " " + _joined(explicit))
    return text + "（长度特殊段 " + "，".join(differences) + "）" if differences else text


_HEADERS = ("线路", "管段名称", "起止桩号", "管轴长（m）", "纵断面来源", "DN（mm）",
            "壁厚（mm）", "施工外径（m）", "砂垫层基底厚（m）", "开挖坡比（左 / 右）",
            "砂垫层包角（°）", "工作面宽（左 / 右，m）", "人工夯实至管顶以上（m）", "特殊段数 / 占比", "状态")
_SPECIAL_COLUMN = _HEADERS.index("特殊段数 / 占比")
_STATUS_COLUMN = _HEADERS.index("状态")


class PipeOverview(QWidget):
    object_requested = Signal(object)
    section_requested = Signal(object, str)
    batch_requested = Signal(object)

    def __init__(self):
        super().__init__()
        self._pending = None
        self._rendered = None
        self._rendered_inputs = None
        self._rendered_objects = None
        self._rendered_readiness = None
        self._rendered_drafts = frozenset()
        self._status_filter = ""
        self._batch_enabled = False
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 8, 0, 0)
        layout.setSpacing(8)
        self.table = QTableWidget()
        self.table.setAccessibleName("全线管道参数总览表")
        self.table.setColumnCount(len(_HEADERS))
        self.table.setHorizontalHeaderLabels(_HEADERS)
        header = self.table.horizontalHeader()
        header.moveSection(header.visualIndex(_STATUS_COLUMN), 0)
        header.setToolTip("双击管段参数可打开对应设置页")
        header.setSectionResizeMode(QHeaderView.Interactive)
        header.setStretchLastSection(False)
        header.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        header.setMinimumSectionSize(48)
        self.details_toggle = QCheckBox("显示详细施工参数")
        self.details_toggle.toggled.connect(self._set_details_visible)
        top_row = QHBoxLayout()
        top_row.setContentsMargins(0, 0, 0, 0)
        top_row.setSpacing(12)
        top_row.addWidget(self.details_toggle)
        hint = QLabel("双击任一行可直达对应设置页；勾选多段可批量设参。")
        set_role(hint, "subtitle")
        top_row.addWidget(hint)
        top_row.addStretch(1)
        layout.addLayout(top_row)
        self.select_all = QCheckBox("线路", header.viewport())
        self.select_all.setStyleSheet("QCheckBox {background:transparent; color:#5B6B7F; padding-left:4px;}")
        self.select_all.setToolTip("选择全部可见管段")
        self.select_all.setAccessibleName("全选可见管段")
        self.select_all.clicked.connect(self.set_all_checked)
        self.select_all.hide()
        header.geometriesChanged.connect(self._position_select_all)
        header.sectionResized.connect(self._position_select_all)
        self.table.horizontalScrollBar().valueChanged.connect(self._position_select_all)
        self.table.setItemDelegateForColumn(_STATUS_COLUMN, StatusPillDelegate(self.table))
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setWordWrap(False)
        self.table.setTextElideMode(Qt.ElideRight)
        self.table.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.table.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(34)
        self.table.setAlternatingRowColors(True)
        self.table.setMinimumHeight(140)
        self.table.cellDoubleClicked.connect(self._open_column)
        self._set_details_visible(False)
        layout.addWidget(self.table, 1)
        self.batch_bar = QWidget()
        buttons = QHBoxLayout(self.batch_bar)
        buttons.setContentsMargins(0, 2, 0, 0)
        self.batch = QPushButton("批量设置施工参数")
        set_role(self.batch, "primary")
        self.batch.clicked.connect(lambda: self.batch_requested.emit(self.checked_keys()))
        self.batch.setEnabled(False)
        self.table.itemChanged.connect(self._selection_changed)
        self.selection_count = QLabel("已选 0 段")
        set_role(self.selection_count, "subtitle")
        buttons.addWidget(self.selection_count)
        buttons.addStretch(1)
        buttons.addWidget(self.batch)
        self.batch_bar.hide()
        layout.addWidget(self.batch_bar)

    def _set_details_visible(self, visible):
        for column in (8, 9, 10, 11, 12):
            self.table.setColumnHidden(column, not visible)
        if self._rendered is not None:
            self._fit_columns()

    def _fit_columns(self):
        header = self.table.horizontalHeader()
        self.table.resizeColumnsToContents()
        visible = [col for col in range(self.table.columnCount()) if not self.table.isColumnHidden(col)]
        for col in visible:
            header_w = header.sectionSizeHint(col) + 8
            content_w = self.table.columnWidth(col) + 8
            width = max(header_w, content_w)
            if col == 0 and self._batch_enabled:
                width = max(width, self.select_all.sizeHint().width() + 14)
            elif col == 1:
                width = max(width, 100)
            elif col in (8, 9, 10, 11, 12, 13):
                width = min(max(width, header_w), 260)
            self.table.setColumnWidth(col, width)
        viewport_w = self.table.viewport().width()
        total_w = sum(self.table.columnWidth(col) for col in visible)
        if viewport_w > total_w and 1 in visible:
            self.table.setColumnWidth(1, self.table.columnWidth(1) + (viewport_w - total_w))
        self._position_select_all()

    def refresh_layout(self):
        if self._rendered is not None:
            self._fit_columns()
        else:
            self._position_select_all()

    def checked_keys(self, *, visible_only=True):
        if not self._batch_enabled:
            return ()
        keys = []
        for row in range(self.table.rowCount()):
            item = self.table.item(row, 0)
            if item and (not visible_only or not self.table.isRowHidden(row)) and item.checkState() == Qt.Checked:
                keys.extend(map(tuple, item.data(Qt.UserRole) or ()))
        return tuple(dict.fromkeys(keys))

    def _open_column(self, row, column):
        item = self.table.item(row, 1)
        if item is not None:
            key = tuple(item.data(Qt.UserRole))
            page = "source" if column == _HEADERS.index("纵断面来源") else "special" if column == _SPECIAL_COLUMN else "general"
            self.object_requested.emit(key)
            self.section_requested.emit(key, page)

    def _position_select_all(self, *_):
        if not self._batch_enabled:
            self.select_all.hide()
            return
        header = self.table.horizontalHeader()
        x = header.sectionViewportPosition(0)
        width = max(0, header.sectionSize(0) - 2)
        height = header.height() or header.sizeHint().height()
        self.select_all.setGeometry(x, 0, width, height)
        self.select_all.setVisible(x + width > 0)

    def set_all_checked(self, checked, *, visible_only=True):
        if not self._batch_enabled:
            return
        with QSignalBlocker(self.table):
            for index in range(self.table.rowCount()):
                item = self.table.item(index, 0)
                if item and item.data(Qt.UserRole) and (not visible_only or not self.table.isRowHidden(index)):
                    item.setCheckState(Qt.Checked if checked else Qt.Unchecked)
        self._selection_changed()

    def _selection_changed(self, *_):
        if not self._batch_enabled:
            self.selection_count.setText("已选 0 段")
            self.batch.setEnabled(False)
            self.select_all.setEnabled(False)
            return
        count = len(self.checked_keys())
        available = sum(bool(self.table.item(i, 0).data(Qt.UserRole))
                        for i in range(self.table.rowCount()) if not self.table.isRowHidden(i))
        self.selection_count.setText(f"已选 {count} 段")
        self.batch.setEnabled(count > 0)
        self.select_all.setEnabled(available > 0)
        with QSignalBlocker(self.select_all):
            self.select_all.setCheckState(Qt.Unchecked if not count else Qt.Checked if count == available else Qt.PartiallyChecked)

    def filter_status(self, state):
        self._status_filter = state
        for row in range(self.table.rowCount()):
            cell = self.table.item(row, _STATUS_COLUMN)
            self.table.setRowHidden(row, bool(state and state not in (cell.data(Qt.UserRole) or ())))
        self._selection_changed()

    def set_context(self, inputs, objects, readiness, draft_members=()):
        self._pending = inputs, objects, readiness, frozenset(draft_members)
        if self.isVisible():
            self._populate()

    def showEvent(self, event):
        super().showEvent(event)
        self._populate()
        QTimer.singleShot(0, self.refresh_layout)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._position_select_all()

    def _populate(self):
        if self._pending is None:
            return
        inputs, objects, readiness, draft_members = self._pending
        snapshot = readiness.snapshot
        if self._rendered is snapshot and self._rendered_inputs is inputs and self._rendered_objects is objects:
            if self._rendered_readiness is not readiness or self._rendered_drafts != draft_members:
                self._refresh_statuses(readiness, draft_members)
            return
        checked = set(self.checked_keys(visible_only=False))
        available = pipe_batch_objects(inputs)
        states = {(row.route_id, row.asset_id): row for row in snapshot.rows}
        try:
            groups = list_special_material_groups(inputs) if objects else []
        except (ValueError, TypeError, KeyError) as exc:
            # Incomplete historical settings remain openable from their object row.
            groups = []
            issue = str(exc)
        else:
            issue = ""
        segments = {}
        all_members = [member for members in objects.values() for member in members]
        effective = effective_pipe_sections(part for _, part in all_members)
        for (owner, source), part in zip(all_members, effective, strict=True):
            segments.setdefault((route_identity(owner), asset_root(source)), []).append((owner, part))
        from 土石方计算.services.pipe_construction_objects import pipe_trenchless_records
        from 土石方计算.services.earthwork_scope import trenchless_exclusions
        excluded = trenchless_exclusions(inputs)
        bore_counts = {}
        for members in objects.values():
            count = len(pipe_trenchless_records(inputs, members, excluded))
            if count:
                for owner, asset in members:
                    bore_counts[(route_identity(owner), asset_root(asset))] = count
        length_overrides = length_material_batch_overrides(inputs, segments, groups=groups, include_fixed_slopes=True)
        allow_batch = sum(1 for target in segments if target in available) > 1
        self._batch_enabled = allow_batch
        self.batch_bar.setVisible(allow_batch)
        self.select_all.setVisible(allow_batch)
        self.table.horizontalHeaderItem(0).setText("" if allow_batch else "线路")
        blocker = QSignalBlocker(self.table)
        self.table.setRowCount(len(segments))
        for row, (target, members) in enumerate(segments.items()):
            keys = (target,)
            material_groups = [group for group in groups if not group.get("source_groups")
                               and (group["route_id"], group["asset_id"]) == target]
            records = [record for group in material_groups for record in segment_records(group)]
            info = pipe_special_route_overview(inputs, keys, records)
            pooled = [group for group in groups if group.get("source_groups") and group.get("rows")
                      and any((route, root) == target for route, root, _ in group.get("part_scopes", ()))]
            parts = [part for _, part in members]
            dimensions = [value for part in parts for value in construction_pipe_dimension_values(part)]
            first = next((states[key] for key in keys if key in states), None)
            prefix = members[0][0].get("station_prefix") or "K"
            bounds = (info["station_start"], info["station_end"])
            span = " ～ ".join(format_station(n, prefix, fixed_precision=True) for n in bounds) if None not in bounds else "待补"
            percent, length = info["special_percent"], info["axis_length_m"]
            special = f"{len(records)} / " + (f"{percent:.1f}%" if percent is not None else "—")
            if pooled:
                pooled_records = [record for group in pooled for record in segment_records(group)]
                pooled_length = pooled[0].get("whole_pipe_axis_length_m")
                share = (f"{sum(record['length'] for record in pooled_records) / pooled_length:.1%}"
                         if pooled_length and all(r["length"] is not None for r in pooled_records) else "待生成")
                special += f"（另有整管 {len(pooled_records)} 条 / {share}）"
            overrides = length_overrides.get(target, ())
            slopes = _joined(excavation_slope_text(part) for part in parts)
            spaces = _joined(paired_values(part.get("construction") or {}, "working_space") for part in parts)
            values = (first.route_name if first else target[0], building_display_name(parts[0]) + (f" · 非开挖 {bore_counts[target]} 段" if target in bore_counts else ""), span,
                      f"{length:.3f}" if length is not None else "待生成",
                      _joined(profile_source_badge(part) for part in parts),
                      _size(dimensions, "nominal_diameter_m", 1000),
                      _size(dimensions, "construction_wall_thickness_m", 1000),
                      _size(dimensions, "outer_diameter"), _batch_values(parts, "bedding_thickness"),
                      _with_length_values(slopes, parts, overrides, "excavation_slope"), _batch_values(parts, "bedding_angle"),
                      _with_length_values(spaces, parts, overrides, "working_space"),
                      _batch_values(parts, "manual_backfill_height"),
                      "待核对" if issue else special,
                      "")
            for column, value in enumerate(values):
                item = QTableWidgetItem(value)
                item.setToolTip(issue if column == _SPECIAL_COLUMN and issue else value)
                if column == 0:
                    editable = [key for key in keys if key in available] if allow_batch else []
                    item.setData(Qt.UserRole, editable)
                    if editable:
                        item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
                        item.setCheckState(Qt.Checked if checked.issuperset(editable) else Qt.Unchecked)
                    else:
                        item.setFlags(item.flags() & ~Qt.ItemIsUserCheckable)
                if column == 1:
                    item.setData(Qt.UserRole, target)
                self.table.setItem(row, column, item)
        self._refresh_statuses(readiness, draft_members)
        self._fit_columns()
        blocker.unblock()
        self._rendered, self._rendered_inputs = snapshot, inputs
        self._rendered_objects = objects

    def _refresh_statuses(self, readiness, draft_members):
        from .workbench_readiness import object_readiness_badge
        statuses = {}
        for entry in readiness.rows:
            label, _ = object_readiness_badge((entry,),design_stale=readiness.design_stale)
            if entry.status != "excluded" and (entry.row.route_id, entry.row.asset_id) in draft_members:
                label += "，有未应用修改"
            states = [key for key, spans in (("ready", entry.ready_spans), ("pending", entry.pending_spans),
                                             ("excluded", entry.excluded_spans)) if spans]
            statuses[entry.row.route_id, entry.row.asset_id] = label, states
        with QSignalBlocker(self.table):
            for row in range(self.table.rowCount()):
                target = tuple(self.table.item(row, 1).data(Qt.UserRole))
                cell = self.table.item(row, _STATUS_COLUMN)
                label, states = statuses.get(target, ("待补资料", ["pending"]))
                cell.setText(label)
                cell.setToolTip(label)
                cell.setData(Qt.UserRole, states)
                cell.setData(STATUS_ROLE, "pending" if "pending" in states else "ready" if "ready" in states else "excluded")
        self.filter_status(self._status_filter)
        self._rendered_readiness = readiness
        self._rendered_drafts = draft_members
