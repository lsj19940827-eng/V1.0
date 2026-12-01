# -*- coding: utf-8 -*-
"""独立算量建筑物施工参数编辑。"""

import copy
import math

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox,
    QFormLayout, QHeaderView, QHBoxLayout, QLabel, QMessageBox,
    QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout,
)

from 土石方计算.services.construction_rules import normalize_asset_construction, validate_u_angle


_SECTION_NAMES = {
    "trapezoidal_channel": "梯形明渠", "rectangular_channel": "矩形明渠",
    "u_channel": "U 形明渠", "compound_trapezoidal_channel": "复式梯形明渠",
    "circular_channel": "圆形明渠（完整圆断面非满流）",
    "circular_culvert": "圆形暗涵", "rectangular_culvert": "矩形暗涵",
    "arch_culvert": "圆拱直墙暗涵", "circular_siphon": "圆形倒虹管",
    "box_foundation": "矩形基础",
}


class StagedSlopeDialog(QDialog):
    """按左右侧逐级录入实际施工放坡和马道。"""

    def __init__(self, construction, parent=None):
        super().__init__(parent)
        self.setWindowTitle("分级开挖边坡与马道")
        self.resize(640, 440)
        self.stages = copy.deepcopy(construction)
        layout = QVBoxLayout(self)
        note = QLabel("每侧按坡脚向外的顺序填写；末级继续延伸至地面交点。未填写某侧时，沿用该侧单一开挖坡比。")
        note.setWordWrap(True)
        layout.addWidget(note)
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["左右侧", "级高(m)", "坡比(水平/竖直)", "马道宽(m)"])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        layout.addWidget(self.table)
        for side, key in (("左", "excavation_stages_left"), ("右", "excavation_stages_right")):
            for stage in construction.get(key, []):
                self.add_stage(side, stage)
        buttons_row = QHBoxLayout()
        for side in ("左", "右"):
            button = QPushButton("增加" + side + "侧一级")
            button.clicked.connect(lambda _checked=False, side=side: self.add_stage(side))
            buttons_row.addWidget(button)
        remove = QPushButton("删除选中级")
        remove.clicked.connect(lambda: self.table.removeRow(self.table.currentRow()) if self.table.currentRow() >= 0 else None)
        buttons_row.addWidget(remove)
        layout.addLayout(buttons_row)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText("保存分级边坡")
        buttons.button(QDialogButtonBox.Cancel).setText("取消")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def add_stage(self, side, stage=None):
        stage = stage or {"height": 1.0, "slope": 0.5, "berm_width": 0.0}
        row = self.table.rowCount()
        self.table.insertRow(row)
        for column, value in enumerate((side, stage.get("height"), stage.get("slope"), stage.get("berm_width", 0))):
            item = QTableWidgetItem(str(value))
            if column == 0:
                item.setFlags(item.flags() & ~Qt.ItemIsEditable)
            self.table.setItem(row, column, item)

    def accept(self):
        result = {"excavation_stages_left": [], "excavation_stages_right": []}
        try:
            for row in range(self.table.rowCount()):
                side = self.table.item(row, 0).text()
                values = [float(self.table.item(row, column).text()) for column in (1, 2, 3)]
                if any(not math.isfinite(value) or value < 0 for value in values) or values[0] <= 0:
                    raise ValueError("级高必须为正数，坡比和马道宽必须为有限非负数")
                result["excavation_stages_left" if side == "左" else "excavation_stages_right"].append(
                    dict(zip(("height", "slope", "berm_width"), values)))
        except ValueError as exc:
            QMessageBox.warning(self, "分级边坡参数无效", str(exc))
            return
        self.stages = result
        super().accept()


class ParameterDialog(QDialog):
    """以中文字段编辑已有模板参数，不让普通操作依赖 JSON。"""

    # 路径与单位明确列示，缺省值只用于编辑展示，不自动写入工程。
    FIELDS = (
        ("section.inner_width", "净底宽", "m"),
        ("section.inner_height", "净高 / 结构总高", "m"),
        ("section.inner_side_slope", "内边坡水平比", ""),
        ("section.inner_radius", "内半径", "m"),
        ("section.u_arc_angle_degrees", "U形底圆弧圆心角 θ", "°"),
        ("section.u_side_angle_degrees", "U形直墙外倾角 α（相对竖直）", "°"),
        ("section.inner_diameter", "水力内径", "m"),
        ("section.wall_thickness", "侧墙 / 衬砌 / 管壁厚度", "m"),
        ("section.base_thickness", "底板厚度", "m"),
        ("section.roof_thickness", "顶板 / 拱圈厚度", "m"),
        ("section.wall_height", "拱涵直墙高度", "m"),
        ("section.arch_angle_degrees", "拱涵圆拱角度", "°"),
        ("section.pipe_count", "并行管数", "根"),
        ("section.pipe_spacing", "管间净距", "m"),
        ("section.compound_lower_height", "复式下层高度", "m"),
        ("section.compound_bench_width", "复式平台宽度", "m"),
        ("section.compound_upper_slope", "复式上层边坡水平比", ""),
        ("section.compound_lower_slope", "复式下层边坡水平比", ""),
        ("section.compound_right_slope", "复式右侧边坡水平比", ""),
        ("section.foundation_width", "支墩 / 镇墩基础宽度", "m"),
        ("section.foundation_height", "支墩 / 镇墩基础高度", "m"),
        ("construction.bedding_thickness", "垫层厚度", "m"),
        ("construction.bedding_extension", "垫层每侧外伸宽度", "m"),
        ("construction.working_space_left", "左侧施工工作面", "m"),
        ("construction.working_space_right", "右侧施工工作面", "m"),
        ("construction.excavation_slope_left", "左开挖边坡水平比", ""),
        ("construction.excavation_slope_right", "右开挖边坡水平比", ""),
        ("construction.bank_top_width_left", "左渠堤顶宽", "m"),
        ("construction.bank_top_width_right", "右渠堤顶宽", "m"),
        ("construction.bank_slope_left", "左渠堤外边坡水平比", ""),
        ("construction.bank_slope_right", "右渠堤外边坡水平比", ""),
    )

    def __init__(self, asset, parent=None):
        super().__init__(parent)
        self.setWindowTitle("施工参数 · " + str(asset.get("name", "建筑物")))
        self.resize(540, 520)
        self.asset = copy.deepcopy(asset)
        asset = copy.deepcopy(asset)
        normalize_asset_construction(asset)
        self._staged_slopes = {key: copy.deepcopy(asset.get("construction", {}).get(key, []))
                               for key in ("excavation_stages_left", "excavation_stages_right")}
        layout = QVBoxLayout(self)
        notice = QLabel("空白表示未提供。长度单位为米，角度单位为度；坡比填写每 1 米竖向高度对应的水平距离。"
                        "U形缺省为底圆弧180°、直墙外倾0°。")
        notice.setWordWrap(True)
        layout.addWidget(notice)
        form = QFormLayout()
        self.enabled = QCheckBox("纳入本次计算")
        self.enabled.setChecked(asset.get("enabled", True))
        self.section_type = QComboBox()
        for key, label in _SECTION_NAMES.items():
            self.section_type.addItem(label, key)
        if self.section_type.findData(asset.get("section_type")) < 0:
            self.section_type.addItem("未支持 / 保留原记录", asset.get("section_type", "unsupported"))
        self.section_type.setCurrentIndex(self.section_type.findData(asset.get("section_type", "unsupported")))
        self.target_mode = QComboBox()
        for label, mode in (("保持原地形并形成渠堤", "union_terrain"), ("恢复至原地面", "restore_terrain"), ("已提供明确设计地面", "finished_profile")):
            self.target_mode.addItem(label, mode)
        target_mode = asset.get("construction", {}).get("target_mode") or ("union_terrain" if asset.get("kind") == "open_channel" else "restore_terrain")
        self.target_mode.setCurrentIndex(max(0, self.target_mode.findData(target_mode)))
        form.addRow("参与计算", self.enabled)
        form.addRow("施工断面", self.section_type)
        form.addRow("最终土体", self.target_mode)
        self.installation_mode = QComboBox()
        for label, mode in (("埋地管沟", "buried"), ("明管（基础另列）", "exposed"), ("架空管（基础另列）", "elevated")):
            self.installation_mode.addItem(label, mode)
        self.installation_mode.setCurrentIndex(max(0, self.installation_mode.findData(asset.get("construction", {}).get("installation_mode", "buried"))))
        form.addRow("管道施工形式", self.installation_mode)
        layout.addLayout(form)
        self.table = QTableWidget(len(self.FIELDS), 3)
        self.table.setHorizontalHeaderLabels(["工程参数", "数值", "单位"])
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        for row, (path, name, unit) in enumerate(self.FIELDS):
            group, key = path.split(".")
            value = asset.get(group, {}).get(key)
            if asset.get("section_type") == "u_channel" and value is None:
                value = {"u_arc_angle_degrees": 180.0, "u_side_angle_degrees": 0.0}.get(key)
            for column, label in ((0, name), (2, unit)):
                item = QTableWidgetItem(label)
                item.setFlags(item.flags() & ~Qt.ItemIsEditable)
                self.table.setItem(row, column, item)
            self.table.setItem(row, 1, QTableWidgetItem("" if value is None else str(value)))
        def update_bedding_rows():
            for row,(path,_name,_unit) in enumerate(self.FIELDS):
                if path in {"construction.bedding_thickness","construction.bedding_extension"}:
                    self.table.setRowHidden(row,self.section_type.currentData()=="u_channel")
        self.section_type.currentIndexChanged.connect(update_bedding_rows)
        update_bedding_rows()
        layout.addWidget(self.table)
        slopes_button = QPushButton("设置左右分级开挖边坡与马道")
        slopes_button.clicked.connect(self.edit_staged_slopes)
        layout.addWidget(slopes_button)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText("应用修改")
        buttons.button(QDialogButtonBox.Cancel).setText("放弃修改")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def edit_staged_slopes(self):
        dialog = StagedSlopeDialog(self._staged_slopes, self)
        if dialog.exec() == QDialog.Accepted:
            self._staged_slopes = dialog.stages

    def accept(self):
        try:
            candidate = copy.deepcopy(self.asset)
            for row, (path, _name, _unit) in enumerate(self.FIELDS):
                group, key = path.split(".")
                raw = self.table.item(row, 1).text().strip()
                if raw:
                    value = float(raw)
                    if not 0 <= value < float("inf"):
                        raise ValueError(f"{_name} 必须为有限非负数")
                    if key == "pipe_count":
                        if not value.is_integer() or value < 1:
                            raise ValueError("并行管数必须为正整数")
                        value = int(value)
                    candidate.setdefault(group, {})[key] = value
                else:
                    candidate.setdefault(group, {}).pop(key, None)
            candidate["parameter_source"] = "用户编辑"
            candidate["enabled"] = self.enabled.isChecked()
            candidate["section_type"] = self.section_type.currentData()
            if candidate["section_type"] == "u_channel":
                section = candidate.get("section", {})
                validate_u_angle("section.u_arc_angle_degrees", section.get("u_arc_angle_degrees", 180.0))
                validate_u_angle("section.u_side_angle_degrees", section.get("u_side_angle_degrees", 0.0))
            if candidate["section_type"] in _SECTION_NAMES:
                candidate["kind"] = ("support" if candidate["section_type"] == "box_foundation" else
                                     "open_channel" if candidate["section_type"].endswith("channel") else
                                     "siphon" if candidate["section_type"].endswith("siphon") else "culvert")
            candidate.setdefault("construction", {})["target_mode"] = self.target_mode.currentData()
            candidate["construction"]["installation_mode"] = self.installation_mode.currentData()
            for key, stages in self._staged_slopes.items():
                if stages:
                    candidate["construction"][key] = copy.deepcopy(stages)
                else:
                    candidate["construction"].pop(key, None)
            candidate.pop("geometry_sections", None)
            normalize_asset_construction(candidate)
            self.asset = candidate
        except ValueError as exc:
            QMessageBox.warning(self, "参数无效", str(exc))
            return
        super().accept()
