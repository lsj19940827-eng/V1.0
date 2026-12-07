"""在目标渡槽自己的轴线、布跨、地形和逐墩覆盖值上预检下部结构参数。"""
from copy import deepcopy
from itertools import accumulate

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QHBoxLayout, QPushButton, QComboBox, QDialog, QDialogButtonBox, QHeaderView, QLabel, QTableWidget,
    QTableWidgetItem, QVBoxLayout,
)

from 土石方计算.services.aqueduct_body import BODY_TYPES
from 土石方计算.services.aqueduct_body_copy import body_flow_section
from 土石方计算.services.aqueduct_body_presets import reference_spans
from 土石方计算.services.aqueduct_body_supports import body_support_stations
from 土石方计算.services.aqueduct_frames import generate_aqueduct_frames
from 土石方计算.services.aqueduct_substructure_presets import default_layout
from 土石方计算.services.section_scheme_bindings import _root, _route
from .aqueduct_widgets import order_dialog_actions
from .theme import WORKBENCH_STYLE


def preview_substructure(source, target, tin, alignment):
    adopted = source["section"]["aqueduct_frame_layout"]
    previous = target.get("section", {}).get("aqueduct_frame_layout") or {}
    if previous and previous.get("schema_version") != 2:
        raise ValueError("请先升级并核对目标原有的排架柱及基础尺寸")
    config = deepcopy(previous or default_layout())
    config.pop("generated_snapshot", None)
    if not previous:
        offset = target.get("station_offset", 0.)
        stations = [s-offset for s in body_support_stations(target,include_ends=True)]
        if not stations:
            start, end = target["station_start"]-offset, target["station_end"]-offset
            spans = reference_spans(end-start, 15)
            stations = [start+v for v in accumulate(spans,initial=0.)]
            stations[-1] = end
        config["stations"] = stations
        config["piers"] = [dict(station=s,preset_id="YDS_END_BASE" if i in (0,len(stations)-1) else "auto")
                           for i,s in enumerate(stations)]
    local_zones = config["auto_selection_rules"].get("q4_zones", [])
    for field in ("auto_selection_rules","geology","pit_defaults"):
        config[field] = deepcopy(adopted[field])
    config["auto_selection_rules"]["q4_zones"] = local_zones
    rules = config["auto_selection_rules"]
    references = {rules.get("uniform_preset")}
    for band in rules["bands"]:
        references.update((band["spread_preset"],band["pile_preset"]))
    for field in ("custom_presets", "preset_snapshots"):
        for key, record in adopted.get(field, {}).items():
            if key not in references:
                continue
            for group in ("custom_presets", "preset_snapshots"):
                existing = config.get(group, {}).get(key)
                if existing is not None and existing != record:
                    raise ValueError("目标已有不同版本的同编号分档预设，请先核对")
            config.setdefault(field, {})[key] = deepcopy(record)
    return generate_aqueduct_frames(target,tin,layout=config,alignment=alignment)


class CopySubstructureDialog(QDialog):
    def __init__(self, inputs, source, route_id, tin, parent):
        super().__init__(parent)
        self.setWindowTitle("复用下部结构到其他渡槽")
        self.setStyleSheet(WORKBENCH_STYLE)
        self.resize(780,460)
        self.selected_assets = {}
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("复制高度分档、地质埋深和基坑参数。目标沿用本身的支承桩号、第四系覆盖层区段及逐墩修改。"))
        scope = QComboBox()
        toolbar = QHBoxLayout()
        toolbar.addWidget(scope, 1)
        select_all, clear = QPushButton("全选"), QPushButton("清空")
        toolbar.addWidget(select_all)
        toolbar.addWidget(clear)
        layout.addLayout(toolbar)
        table = QTableWidget(0,3)
        table.setHorizontalHeaderLabels(["选择","线路 / 渡槽","按目标地形预检"])
        table.horizontalHeader().setSectionResizeMode(1,QHeaderView.Stretch)
        table.horizontalHeader().setSectionResizeMode(2,QHeaderView.Stretch)
        layout.addWidget(table)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        order_dialog_actions(buttons,"应用到所选渡槽")
        ok = buttons.button(QDialogButtonBox.Ok)
        layout.addWidget(buttons)
        targets = []
        records = []
        src_flow = body_flow_section(source)
        for route in inputs.get("networks",()):
            rid = _route(route)
            for asset in route.get("assets",()):
                if asset.get("section_type") not in BODY_TYPES or (rid==route_id and _root(asset)==_root(source)):
                    continue
                level = 0 if rid==route_id and src_flow and body_flow_section(asset)==src_flow else 1 if rid==route_id else 2
                targets.append((asset,route.get("alignment")))
                message = "正在按当前地形预检…"
                i = table.rowCount()
                table.insertRow(i)
                check = QTableWidgetItem()
                check.setFlags(Qt.NoItemFlags)
                check.setCheckState(Qt.Unchecked)
                table.setItem(i,0,check)
                for j,value in ((1,f"{route.get('name') or rid} / {asset.get('name') or asset['asset_id']}"),(2,message)):
                    item = QTableWidgetItem(value)
                    item.setToolTip(value)
                    item.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
                    table.setItem(i,j,item)
                records.append((level,(rid,str(asset["asset_id"])),None,check))
        for index,label in enumerate(("同流量段","当前线路","全工程")):
            scope.addItem(f"{label} · {sum(r[0]<=index for r in records)}")
        def refresh(*_):
            self.selected_assets = {}
            for row,(level,key,updated,check) in enumerate(records):
                visible = level<=scope.currentIndex()
                table.setRowHidden(row,not visible)
                if visible and updated is not None and check.checkState()==Qt.Checked:
                    self.selected_assets[key] = updated
            ok.setEnabled(bool(self.selected_assets))
        scope.setCurrentIndex(min((r[0] for r in records),default=2))
        scope.currentIndexChanged.connect(refresh)
        def select_visible(state):
            table.blockSignals(True)
            try:
                for row, (_, _, updated, check) in enumerate(records):
                    if updated is not None and not table.isRowHidden(row):
                        check.setCheckState(state)
            finally:
                table.blockSignals(False)
            refresh()
        select_all.clicked.connect(lambda: select_visible(Qt.Checked))
        clear.clicked.connect(lambda: select_visible(Qt.Unchecked))
        table.itemChanged.connect(refresh)
        refresh()
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        if not targets:
            table.setRowCount(1)
            table.setItem(0,1,QTableWidgetItem("工程中没有其他渡槽"))
            return
        from app_渠系计算前端.task_runner import TaskRunner
        self.runner = TaskRunner(self)
        def compute(token):
            values = []
            for asset,alignment in targets:
                token.raise_if_cancelled()
                try:
                    updated = preview_substructure(source,asset,tin,alignment)
                    count = len(updated["section"]["aqueduct_frame_layout"]["piers"])
                    action = "更新已采用参数" if asset.get("section",{}).get("aqueduct_frame_layout") else "新建排架基础"
                    values.append((updated,f"{count} 处支承 · {action}"))
                except (KeyError,TypeError,ValueError) as error:
                    values.append((None,str(error)))
            return values
        def done(values):
            table.blockSignals(True)
            for i,(updated,message) in enumerate(values):
                level,key,_,check = records[i]
                records[i] = level,key,updated,check
                check.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled if updated else Qt.NoItemFlags)
                table.item(i,2).setText(message)
                table.item(i,2).setToolTip(message)
            table.blockSignals(False)
            refresh()
        self.finished.connect(lambda _: self.runner.invalidate())
        self.runner.submit(compute,on_success=done,on_error=lambda exc: done([(None,str(exc))]*len(targets)))
