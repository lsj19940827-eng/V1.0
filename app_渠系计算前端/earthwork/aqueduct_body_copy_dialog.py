"""在目标渡槽的水力和布跨条件下预览、选择施工图槽身构造。"""
from copy import deepcopy

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QDialog, QDialogButtonBox, QHBoxLayout,
    QHeaderView, QLabel, QPushButton, QTabBar, QTableWidget, QTableWidgetItem, QVBoxLayout,
)

from 土石方计算.services.aqueduct_body import body_parameters, format_body_spans
from 土石方计算.services.aqueduct_body_copy import body_flow_section, copy_body_targets, preview_body_copy
from 土石方计算.services.aqueduct_body_presets import preset_display_name
from 土石方计算.services.section_scheme_bindings import _route, format_station
from 土石方计算.services.aqueduct_frames import frame_source_changes
from . import theme
from .aqueduct_widgets import order_dialog_actions


def _station_range(asset, prefix):
    try:
        return f"{format_station(asset['station_start'], prefix, fixed_precision=True)} ～ {format_station(asset['station_end'], prefix, fixed_precision=True)}"
    except (ValueError, KeyError, TypeError):
        return "桩号待补"


class CopyAqueductBodyDialog(QDialog):
    def __init__(self, inputs, source_asset, *, source_route_id, station_prefix="K", terrain_basis=None, terrain_available=None, parent=None):
        super().__init__(parent)
        self.alignments = {_route(n):n.get("alignment") for n in inputs.get("networks", ())}
        self.terrain_basis = terrain_basis
        self.terrain_available = terrain_available
        self.source = source_asset
        self.route_id = str(source_route_id)
        self.flow_section = body_flow_section(source_asset)
        self.targets = copy_body_targets(inputs, source_asset, source_route_id=source_route_id)
        self.accepted_configs = {}
        self.previews = []
        self.setWindowTitle("复制构造到其他渡槽")
        self.setStyleSheet(theme.WORKBENCH_STYLE)
        self.resize(1060, 540)
        layout = QVBoxLayout(self)
        config = source_asset["section"]["aqueduct_body"]
        title = QLabel(f"来源　{source_asset.get('name') or source_asset['asset_id']}　"
                       f"{_station_range(source_asset, station_prefix)}　·　{preset_display_name(config)}")
        title.setWordWrap(True)
        layout.addWidget(title)
        self.scope = QTabBar()
        theme.set_role(self.scope, "segmented")
        self.scope.setExpanding(False)
        self.scope.setAccessibleName("目标范围")
        same_route = [target for target in self.targets if target.route_id == self.route_id]
        same_flow = [target for target in same_route if self.flow_section and target.flow_section == self.flow_section]
        for label, count, key in ((f"同流量段（{self.flow_section or '未标明'}）", len(same_flow), "flow"),
                                  ("当前线路", len(same_route), "route"), ("全工程", len(self.targets), "project")):
            index = self.scope.addTab(f"{label} · {count}")
            self.scope.setTabData(index, key)
        self.scope.setCurrentIndex(0 if same_flow else 1 if same_route else 2)
        layout.addWidget(self.scope)
        settings = QHBoxLayout()
        layout.addLayout(settings)
        self.copy_net = QCheckBox("同时复制净尺寸")
        try:
            p = body_parameters(config.get("template_id"), config.get("overrides"))
        except (TypeError, ValueError) as exc:
            self.copy_net.setEnabled(False)
            self.copy_net.setToolTip(str(exc))
        else:
            size = f"净宽 {p['B']:g} m · 净高" if "B" in p else f"R {p['R']:g} m · 直段高"
            self.copy_net.setText(f"同时复制净尺寸（{size} {p['Straight']:g} m）")
        settings.addWidget(self.copy_net)
        settings.addStretch()
        self.select_all_button = QPushButton("选择待建且无水力告警的区段")
        self.clear_button = QPushButton("清空选择")
        settings.addWidget(self.select_all_button)
        settings.addWidget(self.clear_button)
        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(["选用", "渡槽与起止桩号", "长度（m）", "拟用布跨（m）",
                                             "目标净空与水力复核", "预检结果"])
        self.table.setAccessibleName("复制槽身构造目标区段")
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().hide()
        header = self.table.horizontalHeader()
        for col in (0, 2):
            header.setSectionResizeMode(col, QHeaderView.ResizeToContents)
        for col in (1, 3, 4, 5):
            header.setSectionResizeMode(col, QHeaderView.Stretch)
        layout.addWidget(self.table, 1)
        self.empty = QLabel()
        theme.set_role(self.empty, "muted")
        layout.addWidget(self.empty)
        actions = QHBoxLayout()
        layout.addLayout(actions)
        self.count = QLabel()
        actions.addWidget(self.count)
        actions.addStretch()
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.apply_button = buttons.button(QDialogButtonBox.Ok)
        order_dialog_actions(buttons, "应用到所选渡槽")
        actions.addWidget(buttons)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        self.table.itemChanged.connect(self._count_selected)
        self.scope.currentChanged.connect(self._refresh)
        self.copy_net.toggled.connect(self._refresh)
        self.select_all_button.clicked.connect(lambda: self._select_all(True))
        self.clear_button.clicked.connect(lambda: self._select_all(False))
        self._refresh()

    def _visible(self, target):
        scope = self.scope.tabData(self.scope.currentIndex())
        if scope == "project":
            return True
        return target.route_id == self.route_id and (scope == "route" or
                                                     bool(self.flow_section) and target.flow_section == self.flow_section)

    def _checked(self):
        return [preview for row, preview in enumerate(self.previews)
                if preview.config is not None and self.table.item(row, 0).checkState() == Qt.Checked]

    def _refresh(self, *_):
        selected = {preview.target.key for preview in self._checked()}
        self.previews = [preview_body_copy(self.source, target, copy_net=self.copy_net.isChecked())
                         for target in self.targets if self._visible(target)]
        self.table.blockSignals(True)
        self.table.setRowCount(len(self.previews))
        for row, preview in enumerate(self.previews):
            target, asset = preview.target, preview.target.asset
            section = asset.get("section") or {}
            changed = []
            if preview.config is not None and (section.get("aqueduct_frame_layout") or {}).get("generated_snapshot"):
                candidate = {**asset, "section":{**section, "aqueduct_body":preview.config}}
                changed = frame_source_changes(candidate, alignment=self.alignments.get(target.route_id), terrain_basis=self.terrain_basis)
                if changed and self.terrain_available is False:
                    preview.message = "请先导入地形，以便同步刷新已有排架（" + "、".join(changed) + "）"
                    preview.config = None
            selectable = preview.config is not None
            check = QTableWidgetItem()
            check.setFlags(Qt.ItemIsEnabled | Qt.ItemIsUserCheckable if selectable else Qt.NoItemFlags)
            check.setCheckState(Qt.Checked if selectable and target.key in selected else Qt.Unchecked)
            self.table.setItem(row, 0, check)
            name = f"{target.route_name} · {asset.get('name') or asset['asset_id']}"
            if target.flow_section:
                name += f" · 流量段 {target.flow_section}"
            extent = _station_range(asset, target.station_prefix)
            try:
                length = f"{float(asset['station_end']) - float(asset['station_start']):.3f}".rstrip("0").rstrip(".")
            except (KeyError, TypeError, ValueError):
                length = "—"
            status = preview.message
            if selectable:
                action = "覆盖已有槽身（需手动勾选）" if asset.get("section", {}).get("aqueduct_body") else "新建施工图槽身"
                status = f"{action} · 混凝土 {preview.total_m3:.3f} m³"
                if changed:
                    status += " · 同步刷新已有排架（" + "、".join(changed) + "）"
                if preview.message != "可应用":
                    status += "\n" + preview.message
            else:
                status = "不可应用 · " + status
            spans = "\n".join(filter(None, (format_body_spans(preview.spans), preview.span_source)))
            hydraulic = "\n".join(filter(None, (preview.net_size, preview.hydraulic_status)))
            texts = (f"{name}\n{extent}", length, spans or "—", hydraulic or "待补目标净尺寸", status)
            for col, text in enumerate(texts, 1):
                item = QTableWidgetItem(text)
                item.setToolTip(text)
                if col == 4:
                    if preview.hydraulic_detail:
                        item.setToolTip(f"{text}\n{preview.hydraulic_detail}")
                    if preview.hydraulic_status and preview.hydraulic_status not in ("校核通过", "手工净尺寸"):
                        item.setForeground(QColor(theme.WARNING))
                if col == 5 and (not selectable or preview.message != "可应用" or asset.get("section", {}).get("aqueduct_body")):
                    item.setForeground(QColor(theme.WARNING if selectable else theme.DANGER))
                self.table.setItem(row, col, item)
        self.table.resizeRowsToContents()
        self.table.blockSignals(False)
        self.empty.setText("本范围内没有其他同断面类型渡槽，可切换目标范围。")
        self.empty.setVisible(not self.previews)
        self._count_selected()

    @staticmethod
    def _safe_target(preview):
        return (preview.config is not None and not preview.target.asset.get("section", {}).get("aqueduct_body")
                and preview.hydraulic_status in ("校核通过", "手工净尺寸"))

    def _select_all(self, checked):
        self.table.blockSignals(True)
        for row, preview in enumerate(self.previews):
            if self._safe_target(preview) or not checked:
                self.table.item(row, 0).setCheckState(Qt.Checked if checked else Qt.Unchecked)
        self.table.blockSignals(False)
        self._count_selected()

    def _count_selected(self, *_):
        count = len(self._checked())
        valid = sum(p.config is not None for p in self.previews)
        self.count.setText(f"可用 {valid} / {len(self.previews)} 个区段　·　已选 {count} 个")
        self.select_all_button.setEnabled(any(self._safe_target(p) and self.table.item(i,0).checkState()!=Qt.Checked
                                             for i,p in enumerate(self.previews)))
        self.clear_button.setEnabled(count > 0)
        self.apply_button.setText(f"应用到 {count} 个区段")
        self.apply_button.setEnabled(count > 0)

    def accept(self):
        chosen = self._checked()
        if chosen:
            self.accepted_configs = {preview.target.key: deepcopy(preview.config) for preview in chosen}
            super().accept()
