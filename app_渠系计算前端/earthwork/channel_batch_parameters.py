"""Select same-type channel reaches and apply construction changes atomically."""
from __future__ import annotations

import math

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtWidgets import QCheckBox, QComboBox, QLabel, QListWidgetItem

from 土石方计算.io.network_exporter import SECTION_NAMES
from 土石方计算.services.section_scheme_bindings import batch_edit_current_section_parameters, format_station, _get, _root, _route
from 土石方计算.services.workbench_automatic_ranges import restore_workbench_automatic_ranges
from .batch_parameters_dialog import BatchParametersDialog
from .choice_display import ChoiceDisplay
from copy import deepcopy
from 土石方计算.adapters.workbench_sources import gate_user_override_paths


CHANNEL_TYPES = ("trapezoidal_channel", "rectangular_channel", "u_channel", "compound_trapezoidal_channel")
FIELDS = {"working_space": "每侧工作面宽（m）", "excavation_slope": "开挖坡比 1:m",
          "bank_top_width": "每侧渠顶平台宽（m）", "bank_slope": "外填坡比 1:m"}


CULVERT_TYPES = ("rectangular_culvert", "arch_culvert", "circular_culvert")
TUNNEL_TYPES = ("arch_tunnel", "circular_tunnel", "flat_bottom_tunnel", "horseshoe_tunnel")
BATCH_TYPES = CHANNEL_TYPES + CULVERT_TYPES + TUNNEL_TYPES + ("sluice_gate",)
FIELDS.update(rock_class="围岩类别", lining_thickness="衬砌厚度（m）", shotcrete_thickness="喷射混凝土厚度（m）", excavation_clearance="洞周超挖预留（m）", base_thickness="底板厚度（m）",
              gate_length="闸长（m）", gate_lining_multiplier="衬砌厚度倍率")


def supports_batch_parameters(asset):
    return (asset.get("section_type") in BATCH_TYPES and
            not (asset.get("section_type") == "circular_culvert" and asset.get("kind") in {"pressure_pipe", "pipe", "siphon"}))


def _paths(key):
    if key in {"base_thickness", "rock_class", "lining_thickness", "shotcrete_thickness"}:
        return ("section." + key,)
    if key in ("gate_length", "gate_lining_multiplier", "excavation_clearance"):
        return ("construction." + key,)
    return tuple(f"construction.{key}_{side}" for side in ("left", "right"))


class ChannelBatchParametersDialog(BatchParametersDialog):
    def __init__(self, inputs, parent=None, *, source=None):
        super().__init__(parent)
        self.inputs = restore_workbench_automatic_ranges(inputs)
        self.setWindowTitle("按结构类型批量设置施工参数")
        self.resize(550, 480)
        self.toolbar.insertWidget(0, QLabel("结构类型"))
        self.shape = QComboBox()
        self.entries = [(network, asset) for network in self.inputs.get("networks", ())
                        for asset in network.get("assets", ()) if asset.get("enabled", True)
                        and supports_batch_parameters(asset) and (asset.get("section_type") == "sluice_gate"
                        or asset.get("station_start") is not None and asset.get("station_end") is not None
                        and asset["station_end"] > asset["station_start"])]
        for shape in BATCH_TYPES:
            if any(asset["section_type"] == shape for _, asset in self.entries):
                self.shape.addItem(SECTION_NAMES.get(shape, "闸室"), shape)
        self.toolbar.insertWidget(1, ChoiceDisplay(self.shape))
        for key, label in FIELDS.items():
            if key == "rock_class":
                self._add_rock_class_field(label)
            else:
                self._add_field(key, label)
        self.shape.currentIndexChanged.connect(self._show_type)
        if source:
            self.shape.setCurrentIndex(max(0, self.shape.findData(source.get("section_type"))))
        self._show_type()
        if source:
            for key, (check, edit) in self.fields.items():
                values = {_get(source, path) for path in _paths(key)}
                if not check.isHidden() and len(values) == 1 and None not in values:
                    val = str(values.pop())
                    if isinstance(edit, QComboBox):
                        index = edit.findData(val)
                        if index >= 0:
                            edit.setCurrentIndex(index)
                        else:
                            edit.setCurrentText(val)
                    else:
                        edit.setText(val)
                    self._typed.add(key)

    def _add_rock_class_field(self, title):
        row = self.form.rowCount()
        check = QCheckBox(title)
        combo = QComboBox()
        combo.setEditable(True)
        combo.setAccessibleName(title)
        combo.lineEdit().setPlaceholderText("选择围岩类别")
        self.fields["rock_class"] = check, combo
        def edited(*_):
            if combo.currentText().strip():
                self._typed.add("rock_class")
                check.setChecked(True)
        combo.activated.connect(edited)
        combo.lineEdit().textEdited.connect(edited)
        self.form.addWidget(check, row, 0)
        self.form.addWidget(combo, row, 1)
        return check, combo

    def _show_type(self):
        shape = self.shape.currentData()
        active = ({"rock_class", "lining_thickness", "shotcrete_thickness", "excavation_clearance", "base_thickness"} if shape in TUNNEL_TYPES else
                  {"gate_length", "gate_lining_multiplier", "base_thickness"} if shape == "sluice_gate" else
                  {"excavation_slope", "working_space", "base_thickness"} if shape in CULVERT_TYPES else
                  {"excavation_slope", "bank_top_width", "bank_slope"} | ({"working_space"} if shape == "rectangular_channel" else set()))
        from .field_applicability import field_applies
        if shape in CHANNEL_TYPES and field_applies("construction.working_space_left", shape):
            active.add("working_space")
        active = {key for key in active if field_applies(_paths(key)[0], shape)}
        for key, (check, edit) in self.fields.items():
            check.setVisible(key in active)
            edit.setVisible(key in active)
            if key not in active:
                check.setChecked(False)
        with QSignalBlocker(self.targets):
            self.targets.clear()
            for index, (network, asset) in enumerate(self.entries):
                if asset["section_type"] != self.shape.currentData():
                    continue
                prefix = network.get("station_prefix") or "K"
                span = " ～ ".join(format_station(asset[key], prefix, fixed_precision=True) for key in ("station_start", "station_end") if asset.get(key) is not None)
                if not span and asset.get("gate_station") is not None:
                    span = format_station(asset["gate_station"], prefix, fixed_precision=True)
                item = QListWidgetItem(f"{network.get('name') or _route(network)} / {asset.get('name') or _root(asset)}　{span}")
                item.setData(Qt.UserRole, index)
                item.setCheckState(Qt.Checked)
                self.targets.addItem(item)
        self._refresh_values()
        if not self.targets.count():
            self._show_error("当前工程没有可批量设置的区段。")

    def _applies(self, key, asset):
        construction = asset.get("construction") or {}
        if key == "excavation_slope":
            return not (construction.get("excavation_layer_mode") == "surface_thickness"
                        or any(construction.get("excavation_stages_" + side) for side in ("left", "right")))
        if key == "bank_slope":
            return not any(construction.get("bank_stages_" + side) for side in ("left", "right"))
        return True

    def _refresh_values(self):
        selected = self._keys()
        self.targets_label.setText(f"应用对象（已选 {len(selected)} / {self.targets.count()}）")
        self.message.hide()
        prefills = self._current_values(selected)
        for key, (check, edit) in self.fields.items():
            count = sum(self._applies(key, self.entries[i][1]) for i in selected)
            applicable = count > 0
            check.setEnabled(applicable)
            edit.setEnabled(applicable)
            if not applicable:
                check.setChecked(False)
            skip_kind = "分级填坡" if key == "bank_slope" else "分级或分层放坡"
            suffix = f" · 跳过 {len(selected)-count} 段{skip_kind}" if count < len(selected) else ""
            check.setText(f"{FIELDS[key]}　{count} 段{suffix}")
            if key == "rock_class":
                options = []
                for i in selected:
                    options.extend((self.entries[i][1].get("source_tunnel_lining_options") or {}).keys())
                choices = list(dict.fromkeys(options or ["Ⅰ类", "Ⅱ类", "Ⅲ类", "Ⅳ类", "Ⅴ类", "Ⅵ类"]))
                current_text = edit.currentText()
                with QSignalBlocker(edit):
                    edit.clear()
                    edit.addItem("", None)
                    for rock in choices:
                        edit.addItem(rock, rock)
                    if key in self._typed:
                        edit.setCurrentText(current_text)
                    else:
                        classes = {_get(self.entries[i][1], "section.rock_class") for i in selected}
                        val = str(next(iter(classes)) or "") if len(classes) == 1 else ""
                        idx = edit.findData(val)
                        if idx >= 0:
                            edit.setCurrentIndex(idx)
                        else:
                            edit.setCurrentText(val)
                continue
            if key in self._typed:
                continue
            values = prefills[key]
            value = next(iter(values)) if len(values) == 1 else None
            edit.setText(f"{value:g}" if isinstance(value, (float, int)) else "")
            edit.setPlaceholderText("各段当前值不同" if len(values) > 1 else "填写设计值")

    def _current_values(self, selected):
        return {key: {_get(self.entries[index][1], path) for index in selected
                      for path in _paths(key)} for key in FIELDS}

    def accept(self):
        selected = self._keys()
        if not selected:
            self._show_error("请勾选要设置的建筑物。")
            return
        overrides = {}
        for key, (check, edit) in self.fields.items():
            if check.isChecked():
                if key == "rock_class":
                    value = (edit.currentText() if isinstance(edit, QComboBox) else edit.text()).strip()
                    if not value:
                        self._show_error("请选择或填写围岩类别。", edit.lineEdit() if isinstance(edit, QComboBox) else edit)
                        return
                    overrides["section.rock_class"] = value
                    continue
                try:
                    value = float(edit.text())
                    if not math.isfinite(value) or value < 0:
                        raise ValueError
                except ValueError:
                    self._show_error(f"{FIELDS[key]}须填写有限的非负数。", edit)
                    return
                if self.shape.currentData() == "sluice_gate" and value <= 0:
                    self._show_error(f"{FIELDS[key]}须大于零。", edit)
                    return
                overrides.update(dict.fromkeys(_paths(key), value))
        if not overrides:
            self._show_error("请勾选要修改的施工参数。")
            return
        if self.shape.currentData() == "sluice_gate":
            self.updated_inputs = deepcopy(self.inputs)
            keys = {(_route(self.entries[i][0]), _root(self.entries[i][1])) for i in selected}
            for owner in self.updated_inputs["networks"]:
                for asset in owner.get("assets", []):
                    if (_route(owner), _root(asset)) in keys and asset.get("section_type") == "sluice_gate":
                        asset["gate_user_overrides"] = sorted(gate_user_override_paths(asset) | overrides.keys())
                        for path, value in overrides.items():
                            group, key = path.split(".")
                            asset.setdefault(group, {})[key] = value
            super().accept()
            return
        batches = {}
        for index in selected:
            owner, asset = self.entries[index]
            changes = dict(overrides)
            for gated in ("excavation_slope", "bank_slope"):
                if not self._applies(gated, asset):
                    for path in _paths(gated):
                        changes.pop(path, None)
            if rock := changes.get("section.rock_class"):
                options = asset.get("source_tunnel_lining_options") or {}
                if options:
                    if rock not in options:
                        self._show_error(f"{asset.get('name') or _root(asset)} 的水面线没有 {rock} 方案。")
                        return
                    from 土石方计算.services.tunnel_source_parameters import LINING_FIELDS
                    for field, alias in LINING_FIELDS.items():
                        changes.setdefault("section." + field, options[rock][alias])
            if changes:
                batch = batches.setdefault(tuple(changes.items()), [])
                batch.append({"route_id": _route(owner), "asset_id": _root(asset),
                              "station_start": asset["station_start"], "station_end": asset["station_end"]})
        if not batches:
            self._show_error("所选参数没有适用区段。")
            return
        try:
            result = self.inputs
            for changes, ranges in batches.items():
                result = batch_edit_current_section_parameters(result, ranges, dict(changes))
            self.updated_inputs = result
        except (ValueError, KeyError, TypeError) as error:
            self._show_error(error)
            return
        super().accept()
