"""Review and set the construction axis of every siphon in the workbench."""
from __future__ import annotations

from app_渠系计算前端.export_utils import choose_input_path

from copy import deepcopy
from pathlib import Path

from app_渠系计算前端.styles import order_dialog_actions
from .theme import WORKBENCH_STYLE

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QDialog, QDialogButtonBox,
    QFileDialog, QFormLayout, QGroupBox, QHBoxLayout, QHeaderView, QLabel,
    QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout,
)

from .profile_file import DXF_PROFILE_FILTER, read_dxf_curves


MODES = (
    ("自动优先采用轴线，缺轴线按覆土", "auto"),
    ("按源桩号或等长匹配", "exact"),
    ("按起桩对齐", "align_start"),
    ("按终桩对齐", "align_end"),
    ("按管顶覆土生成", "cover_depth"),
    ("暂列待计", "pending"),
)
MODE_LABELS = dict((key, label) for label, key in MODES)
STATUS_LABELS = {
    "actual": "已匹配", "aligned": "已对齐", "cover_estimate": "按覆土估算",
    "cover_generated": "覆土轴线已生成", "mismatch": "桩号待核对", "pending": "待计", "missing": "缺轴线",
}


def siphon_rows(inputs):
    from 土石方计算.services.siphon_axis_choices import is_siphon_axis_asset

    return [(network, asset) for network in inputs.get("networks", [])
            for asset in network.get("assets", []) if is_siphon_axis_asset(asset)]


def _span(values, prefix):
    from 土石方计算.services.section_scheme_bindings import format_station

    if not values or any(value is None for value in values):
        return "—"
    return " ～ ".join(format_station(value, prefix, fixed_precision=True) for value in values)


class SiphonProfilesDialog(QDialog):
    """Persist only the settings applied by the user, one object at a time."""

    def __init__(self, inputs, parent=None):
        super().__init__(parent)
        self.setStyleSheet(WORKBENCH_STYLE)
        from 土石方计算.services.siphon_axis_choices import describe_siphon_axis
        self.inputs = inputs
        self.rows = siphon_rows(inputs)
        self.changed_assets = {}
        self.reports = [describe_siphon_axis(asset) for _, asset in self.rows]
        self.setWindowTitle("倒虹吸桩号对齐与暂列待计")
        self.resize(1130, 650)
        layout = QVBoxLayout(self)
        self.summary = QLabel()
        self.summary.setWordWrap(True)
        layout.addWidget(self.summary)
        self.table = QTableWidget(len(self.rows), 7)
        self.table.setObjectName("siphonProfilesTable")
        self.table.setHorizontalHeaderLabels(["倒虹吸 / 线路", "计量桩号", "源轴线桩号", "轴线来源",
                                              "长度差 m", "计量方式", "状态"])
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
        self.table.horizontalHeader().setStretchLastSection(True)
        for column, width in enumerate((175, 185, 185, 130, 82, 175)):
            self.table.setColumnWidth(column, width)
        self.table.setAlternatingRowColors(True)
        layout.addWidget(self.table, 1)

        self.editor = QGroupBox("当前倒虹吸")
        form = QFormLayout(self.editor)
        self.mode = QComboBox()
        self.mode.setObjectName("siphonProfileMode")
        self.mode.setPlaceholderText("选择桩号处理方式")
        self.mode.setMaximumWidth(440)
        self.mode.setToolTip("按起桩或终桩对齐时，平移源桩号并裁切或延续端部坡度。")
        form.addRow("桩号处理", self.mode)
        import_row = QHBoxLayout()
        import_row.addWidget(QLabel("管道中心线（图纸单位自动识别）"))
        self.import_button = QPushButton("导入 DXF")
        self.import_button.setObjectName("siphonImportProfile")
        from app_渠系计算前端.task_runner import TaskRunner
        self.import_runner = TaskRunner(self)
        self.import_runner.running_changed.connect(self.import_button.setDisabled)
        self.finished.connect(lambda _: self.import_runner.invalidate())
        self.import_button.clicked.connect(self._import_file)
        import_row.addWidget(self.import_button)
        import_row.addStretch()
        form.addRow("补充轴线", import_row)
        self.details = QLabel()
        self.details.setWordWrap(True)
        self.details.setTextInteractionFlags(Qt.TextSelectableByMouse)
        form.addRow(self.details)
        layout.addWidget(self.editor)

        buttons = QDialogButtonBox(QDialogButtonBox.Apply | QDialogButtonBox.Cancel)
        order_dialog_actions(buttons, "应用修改")
        self.apply_button = buttons.button(QDialogButtonBox.Apply)
        self.apply_button.setText("应用修改")
        self.apply_button.setEnabled(False)
        self.apply_button.clicked.connect(self.accept)
        buttons.button(QDialogButtonBox.Cancel).setText("放弃修改")
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.table.currentCellChanged.connect(self._load_selection)
        self.mode.currentIndexChanged.connect(self._update_choice)
        for row in range(len(self.rows)):
            self._display_row(row)
        self._refresh_summary()
        if self.rows:
            self.table.selectRow(0)
        else:
            self.editor.setEnabled(False)

    def _asset(self, row):
        return self.changed_assets.get(row, self.rows[row][1])

    def _display_row(self, row):
        network, _ = self.rows[row]
        asset, report = self._asset(row), self.reports[row]
        name = str(asset.get("name") or asset.get("asset_id") or "")
        route = str(network.get("name") or "")
        cover = report.get("cover_depth_m")
        mode = MODE_LABELS.get(report.get("mode"), MODE_LABELS["auto"])
        if cover is not None and (report.get("status") in {"cover_estimate", "cover_generated"}
                                  or report.get("mode") == "cover_depth"):
            mode = f"管顶覆土 {cover:g} m"
        difference = report.get("length_difference_m")
        difference_label = "—" if difference is None else f"{difference:+.3f}" if round(difference, 3) else "0.000"
        values = (
            f"{name}\n{route}" if route and route != name else name,
            _span(report.get("asset_station_range_m"), network.get("station_prefix") or "K"),
            _span(report.get("axis_station_range_m"), network.get("station_prefix") or "K"),
            report.get("source_label") or "—",
            difference_label,
            mode,
            STATUS_LABELS.get(report.get("status"), report.get("message") or "待核对"),
        )
        for column, value in enumerate(values):
            item = QTableWidgetItem(value)
            item.setToolTip((report.get("message") or value) if column == 6 else value)
            self.table.setItem(row, column, item)
        self.table.setRowHeight(row, 44)

    def _refresh_summary(self):
        statuses = [report.get("status") for report in self.reports]
        axes = statuses.count("actual") + statuses.count("aligned")
        estimates = statuses.count("cover_estimate") + statuses.count("cover_generated")
        self.summary.setText(f"倒虹吸 {len(statuses)} 项 · 采用轴线 {axes} 项 · 覆土估算 {estimates} 项 · 待核或待计 {len(statuses) - axes - estimates} 项")

    def _load_selection(self, *_):
        row = self.table.currentRow()
        if row < 0:
            return
        report = self.reports[row]
        with QSignalBlocker(self.mode):
            self.mode.clear()
            for label, key in MODES:
                if key in {"exact", "align_start", "align_end"} and not report.get("axis_station_range_m"):
                    continue
                if key in {"align_start", "align_end"} and abs(report.get("length_difference_m") or 0) <= .001 and key != report.get("mode"):
                    continue
                self.mode.addItem(label, key)
            self.mode.setCurrentIndex(self.mode.findData(report.get("mode")))
        source = report.get("source") or {}
        adjustment = report.get("adjustment") or {}
        details = [report.get("message"), source.get("filename") or source.get("path")]
        for key, label in (("station_offset_m", "桩号平移"), ("trim_start_m", "起端裁切"),
                           ("trim_end_m", "终端裁切"), ("extend_start_m", "起端延伸"),
                           ("extend_end_m", "终端延伸")):
            delta = adjustment.get(key)
            if delta is not None and abs(delta) > .001:
                details.append(f"{label} {delta:+.3f} m")
        self.details.setText(" · ".join(part for part in details if part))

    def _set_choice(self, row, mode, **source):
        from 土石方计算.services.siphon_axis_choices import configure_siphon_axis

        asset = deepcopy(self._asset(row))
        report = configure_siphon_axis(asset, mode=mode, strict=False, **source)
        self.changed_assets[row] = asset
        self.reports[row] = report
        self._display_row(row)
        self._load_selection()
        self._refresh_summary()
        self.apply_button.setEnabled(True)

    def reject(self):
        if self.changed_assets and self.isVisible():
            from app_渠系计算前端.styles import file_action_prompt
            if not file_action_prompt(self, "倒虹吸纵断面有未应用修改", "关闭后将放弃本次对齐设置。", "放弃修改", "留在此页").exec():
                return
        super().reject()

    def _update_choice(self, *_):
        row = self.table.currentRow()
        if row >= 0:
            try:
                self._set_choice(row, self.mode.currentData())
            except (ValueError, TypeError, KeyError) as error:
                self.details.setText(str(error))

    def _import_file(self):
        row = self.table.currentRow()
        if row < 0:
            return
        paths, _ = choose_input_path(self, "导入倒虹吸纵断面轴线", "", DXF_PROFILE_FILTER, multiple=True)
        if not paths:
            return
        mode = self.mode.currentData()
        self.details.setText("正在读取 DXF 轴线和图纸单位…")
        self.import_runner.submit(lambda token: read_dxf_curves(paths, token),
            on_success=lambda loaded: self._review_import(row, mode, paths, loaded),
            on_error=lambda exc: self.details.setText(f"图纸未能读取。请核对文件后重试。{exc}"))

    def _review_import(self, row, mode, paths, loaded):
        curves, errors = loaded
        if not curves:
            self.details.setText("\n".join(errors))
            return
        if len(paths) == len(curves) == 1:
            curve = curves[0]
            if curve.get("error"):
                self.details.setText(curve["error"])
                return
            source = dict(curve["source"], kind="quantity_dxf", handle=curve["handle"],
                          layer=curve["layer"], coordinate_units=curve["units"])
            try:
                self._set_choice(row, mode if mode not in {None, "pending", "cover_depth"} else "exact",
                                 profile=curve["profile"], source=source, source_units=curve["units"])
            except (ValueError, TypeError, KeyError) as error:
                self.details.setText(str(error))
            return
        from .pipe_profile_mapping import profile_key, profile_objects
        from .pipe_profile_sources import DxfProfileMappingDialog
        from 土石方计算.services.siphon_axis_choices import describe_siphon_axis

        staged = deepcopy(self.inputs)
        indexed = profile_objects(staged)
        for index, changed in self.changed_assets.items():
            target = indexed[profile_key(*self.rows[index])][1]
            target.clear()
            target.update(deepcopy(changed))
        dialog = DxfProfileMappingDialog(staged, profile_key(*self.rows[row]), paths, self,
                                         loaded=(curves, errors))
        if dialog.exec() == QDialog.Accepted and dialog.updated_inputs is not None:
            result = profile_objects(dialog.updated_inputs)
            for index, pair in enumerate(self.rows):
                updated = result[profile_key(*pair)][1]
                if updated != self._asset(index):
                    self.changed_assets[index] = updated
                    self.reports[index] = describe_siphon_axis(updated)
                    self._display_row(index)
            self._load_selection()
            self._refresh_summary()
            self.apply_button.setEnabled(bool(self.changed_assets))
        dialog.deleteLater()
