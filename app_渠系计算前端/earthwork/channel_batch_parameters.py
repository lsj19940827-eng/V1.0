"""Select same-type channel reaches and apply construction changes atomically."""
from __future__ import annotations

import math

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtWidgets import QComboBox, QLabel, QListWidgetItem

from 土石方计算.io.network_exporter import SECTION_NAMES
from 土石方计算.services.section_scheme_bindings import batch_edit_current_section_parameters, format_station, _get, _root, _route
from 土石方计算.services.workbench_automatic_ranges import restore_workbench_automatic_ranges
from .batch_parameters_dialog import BatchParametersDialog


CHANNEL_TYPES = ("trapezoidal_channel", "rectangular_channel", "u_channel", "compound_trapezoidal_channel")
FIELDS = {"working_space": "每侧工作面宽（m）", "excavation_slope": "开挖坡比 1:m",
          "bank_top_width": "每侧渠顶平台宽（m）", "bank_slope": "外填坡比 1:m"}


class ChannelBatchParametersDialog(BatchParametersDialog):
    def __init__(self, inputs, parent=None):
        super().__init__(parent)
        self.inputs = restore_workbench_automatic_ranges(inputs)
        self.setWindowTitle("按结构类型批量设置渠道施工参数")
        self.resize(550, 480)
        self.toolbar.insertWidget(0, QLabel("结构类型"))
        self.shape = QComboBox()
        self.entries = [(network, asset) for network in self.inputs.get("networks", ())
                        for asset in network.get("assets", ()) if asset.get("enabled", True)
                        and asset.get("section_type") in CHANNEL_TYPES and asset.get("station_start") is not None
                        and asset.get("station_end") is not None and asset["station_end"] > asset["station_start"]]
        for shape in CHANNEL_TYPES:
            if any(asset["section_type"] == shape for _, asset in self.entries):
                self.shape.addItem(SECTION_NAMES[shape], shape)
        self.toolbar.insertWidget(1, self.shape)
        for key, label in FIELDS.items():
            self._add_field(key, label)
        self.shape.currentIndexChanged.connect(self._show_type)
        self._show_type()

    def _show_type(self):
        with QSignalBlocker(self.targets):
            self.targets.clear()
            for index, (network, asset) in enumerate(self.entries):
                if asset["section_type"] != self.shape.currentData():
                    continue
                prefix = network.get("station_prefix") or "K"
                span = " ～ ".join(format_station(asset[key], prefix) for key in ("station_start", "station_end"))
                item = QListWidgetItem(f"{network.get('name') or _route(network)} / {asset.get('name') or _root(asset)}　{span}")
                item.setData(Qt.UserRole, index)
                item.setCheckState(Qt.Checked)
                self.targets.addItem(item)
        self._refresh_values()
        if not self.targets.count():
            self._show_error("当前工程没有可设置的明渠区段。")

    def _current_values(self, selected):
        return {key: {_get(self.entries[index][1], f"construction.{key}_{side}") for index in selected
                      for side in ("left", "right")} for key in FIELDS}

    def accept(self):
        selected = self._keys()
        if not selected:
            self._show_error("请勾选要设置的渠道区段。")
            return
        overrides = {}
        for key, (check, edit) in self.fields.items():
            if check.isChecked():
                try:
                    value = float(edit.text())
                    if not math.isfinite(value) or value < 0:
                        raise ValueError
                except ValueError:
                    self._show_error(f"{FIELDS[key]}须填写有限的非负数。", edit)
                    return
                overrides.update({f"construction.{key}_{side}": value for side in ("left", "right")})
        if not overrides:
            self._show_error("请勾选要修改的施工参数。")
            return
        ranges = []
        for index in selected:
            owner, asset = self.entries[index]
            ranges.append({"route_id": _route(owner), "asset_id": _root(asset),
                           "station_start": asset["station_start"], "station_end": asset["station_end"]})
        try:
            self.updated_inputs = batch_edit_current_section_parameters(self.inputs, ranges, overrides)
        except (ValueError, KeyError, TypeError) as error:
            self._show_error(error)
            return
        super().accept()
