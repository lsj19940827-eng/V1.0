"""Pipe parameters and explicitly selected batch targets in the preparation overview."""
from __future__ import annotations

from PySide6.QtCore import QSignalBlocker, Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QHBoxLayout, QHeaderView, QLabel, QPushButton, QTableWidget,
    QTableWidgetItem, QVBoxLayout, QWidget,
)

from 土石方计算.services.pipe_batch_parameters import pipe_batch_objects
from 土石方计算.services.pipe_dimensions import construction_pipe_dimension_values
from 土石方计算.services.pipe_special_route_overview import pipe_special_route_overview
from 土石方计算.services.pipe_special_segments import segment_records
from 土石方计算.services.section_scheme_bindings import _get, format_station
from 土石方计算.services.special_pipe_materials import list_special_material_groups
from .pipe_profile_sources import profile_source_badge
from .readiness_widgets import STATUS_ROLE, StatusPillDelegate
from .section_preparation import asset_root, building_display_name, route_identity


def _joined(values):
    return " / ".join(dict.fromkeys(values)) or "—"


def _size(values, field, scale=1):
    return _joined(f"{row[field] * scale:g}" if row.get(field) is not None else "—" for row in values)


class PipeOverview(QWidget):
    object_requested = Signal(object)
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
        layout = QVBoxLayout(self)
        self.table = QTableWidget()
        self.table.setAccessibleName("全线管道参数总览表")
        headers = ["线路", "管段名称", "起止桩号", "管轴长（m）", "纵断面来源", "DN（mm）",
                   "壁厚（mm）", "施工外径（m）", "垫层厚（m）", "开挖坡比（左 / 右）", "特殊段数 / 占比", "状态"]
        self.table.setColumnCount(len(headers))
        self.table.setHorizontalHeaderLabels(headers)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(1, QHeaderView.Stretch)
        self.select_all = QCheckBox("线路", header.viewport())
        self.select_all.setToolTip("选择全部可见管段")
        self.select_all.setAccessibleName("全选可见管段")
        self.select_all.clicked.connect(self._toggle_all)
        header.geometriesChanged.connect(self._position_select_all)
        header.sectionResized.connect(self._position_select_all)
        self.table.horizontalScrollBar().valueChanged.connect(self._position_select_all)
        self.table.horizontalHeaderItem(0).setText("")
        self.table.setItemDelegateForColumn(11, StatusPillDelegate(self.table))
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.verticalHeader().hide()
        self.table.setAlternatingRowColors(True)
        self.table.setMinimumHeight(110)
        self.table.cellDoubleClicked.connect(
            lambda row, _: self.object_requested.emit(tuple(self.table.item(row, 1).data(Qt.UserRole))))
        layout.addWidget(self.table)
        buttons = QHBoxLayout()
        self.batch = QPushButton("批量设置施工参数")
        self.batch.clicked.connect(lambda: self.batch_requested.emit(self.checked_keys()))
        self.batch.setEnabled(False)
        self.table.itemChanged.connect(self._selection_changed)
        self.selection_count = QLabel("已选 0 段")
        buttons.addWidget(self.selection_count)
        buttons.addStretch(1)
        buttons.addWidget(self.batch)
        layout.addLayout(buttons)

    def checked_keys(self, *, visible_only=True):
        keys = []
        for row in range(self.table.rowCount()):
            item = self.table.item(row, 0)
            if item and (not visible_only or not self.table.isRowHidden(row)) and item.checkState() == Qt.Checked:
                keys.extend(map(tuple, item.data(Qt.UserRole)))
        return tuple(dict.fromkeys(keys))

    def _position_select_all(self, *_):
        header = self.table.horizontalHeader()
        x = header.sectionViewportPosition(0) + 4
        self.select_all.setGeometry(x, 0, max(0, header.sectionSize(0) - 5), header.height())

    def _toggle_all(self, checked):
        with QSignalBlocker(self.table):
            for index in range(self.table.rowCount()):
                item = self.table.item(index, 0)
                if not self.table.isRowHidden(index) and item and item.data(Qt.UserRole):
                    item.setCheckState(Qt.Checked if checked else Qt.Unchecked)
        self._selection_changed()

    def _selection_changed(self, *_):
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
            cell = self.table.item(row, 11)
            self.table.setRowHidden(row, bool(state and state not in (cell.data(Qt.UserRole) or ())))
        self._selection_changed()

    def set_context(self, inputs, objects, readiness, draft_members=()):
        self._pending = inputs, objects, readiness, frozenset(draft_members)
        if self.isVisible():
            self._populate()

    def showEvent(self, event):
        super().showEvent(event)
        self._populate()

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
        for members in objects.values():
            for owner, part in members:
                segments.setdefault((route_identity(owner), asset_root(part)), []).append((owner, part))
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
            span = " ～ ".join(format_station(n, prefix) for n in bounds) if None not in bounds else "待补"
            percent, length = info["special_percent"], info["axis_length_m"]
            bedding = [_get(part, "construction.pipe_seat.base_thickness") for part in parts]
            for i, value in enumerate(bedding):
                if value is None:
                    bedding[i] = _get(parts[i], "construction.bedding_thickness")
            special = f"{len(records)} / " + (f"{percent:.1f}%" if percent is not None else "—")
            if pooled:
                pooled_records = [record for group in pooled for record in segment_records(group)]
                pooled_length = pooled[0].get("whole_pipe_axis_length_m")
                share = (f"{sum(record['length'] for record in pooled_records) / pooled_length:.1%}"
                         if pooled_length and all(r["length"] is not None for r in pooled_records) else "待生成")
                special += f"（另有整管 {len(pooled_records)} 条 / {share}）"
            slopes = [_get(part, "construction.excavation_slope_" + side)
                      for part in parts for side in ("left", "right")]
            values = (first.route_name if first else target[0], building_display_name(parts[0]), span,
                      f"{length:.3f}" if length is not None else "待生成",
                      _joined(profile_source_badge(part) for part in parts),
                      _size(dimensions, "nominal_diameter_m", 1000),
                      _size(dimensions, "construction_wall_thickness_m", 1000),
                      _size(dimensions, "outer_diameter"), _joined("—" if n is None else f"{n:g}" for n in bedding),
                      _joined(" / ".join("—" if n is None else str(n) for n in pair)
                              for pair in zip(slopes[::2], slopes[1::2])),
                      "待核对" if issue else special,
                      "")
            for column, value in enumerate(values):
                item = QTableWidgetItem(value)
                item.setToolTip(issue if column == 10 and issue else value)
                if column == 0:
                    editable = [key for key in keys if key in available]
                    item.setData(Qt.UserRole, editable)
                    if editable:
                        item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
                        item.setCheckState(Qt.Checked if checked.issuperset(editable) else Qt.Unchecked)
                if column == 1:
                    item.setData(Qt.UserRole, target)
                self.table.setItem(row, column, item)
        self._refresh_statuses(readiness, draft_members)
        header = self.table.horizontalHeader()
        header.setMinimumSectionSize(header.sectionSizeHint(1))
        self.table.resizeColumnsToContents()
        self.table.setColumnWidth(0, max(self.table.columnWidth(0), self.select_all.sizeHint().width() + 14))
        self._position_select_all()
        blocker.unblock()
        self._rendered, self._rendered_inputs = snapshot, inputs
        self._rendered_objects = objects

    def _refresh_statuses(self, readiness, draft_members):
        names = {"ready": "可算", "partial": "部分可算", "pending": "待补资料", "excluded": "本次不计"}
        statuses = {}
        for entry in readiness.rows:
            label = names[entry.status]
            if entry.status != "excluded":
                if readiness.design_stale:
                    label = "待更新水面线成果"
                elif entry.awaiting_terrain:
                    label += "，待补地形"
                if (entry.row.route_id, entry.row.asset_id) in draft_members:
                    label += "，有未应用修改"
            states = [key for key, spans in (("ready", entry.ready_spans), ("pending", entry.pending_spans),
                                             ("excluded", entry.excluded_spans)) if spans]
            statuses[entry.row.route_id, entry.row.asset_id] = label, states
        with QSignalBlocker(self.table):
            for row in range(self.table.rowCount()):
                target = tuple(self.table.item(row, 1).data(Qt.UserRole))
                cell = self.table.item(row, 11)
                label, states = statuses.get(target, ("待补资料", ["pending"]))
                cell.setText(label)
                cell.setToolTip(label)
                cell.setData(Qt.UserRole, states)
                cell.setData(STATUS_ROLE, "pending" if "pending" in states else "ready" if "ready" in states else "excluded")
        self.filter_status(self._status_filter)
        self._rendered_readiness = readiness
        self._rendered_drafts = draft_members
