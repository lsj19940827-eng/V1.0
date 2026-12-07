"""工作台和独立算量共用的分级放坡与马道编辑器。"""
import math

from app_渠系计算前端.styles import order_dialog_actions
from .theme import WORKBENCH_STYLE
from .input_feedback import input_warning

from PySide6.QtWidgets import (
    QCheckBox, QDialog, QDialogButtonBox, QHeaderView, QHBoxLayout, QLabel,
    QPushButton, QTableWidget, QTableWidgetItem, QTabWidget, QVBoxLayout, QWidget,
)

from .undo_feedback import offer_undo


class SlopeStagesDialog(QDialog):
    """末级留空时从上一级继续放坡至原地面。"""

    def __init__(self, stages_by_side, parent=None, *, allow_empty=False):
        super().__init__(parent)
        self.setStyleSheet(WORKBENCH_STYLE)
        self.allow_empty = allow_empty
        self.setWindowTitle("分级放坡与马道")
        self.resize(560, 380)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("按从下到上顺序填写。末级级高留空，表示继续放坡至原地面。"))
        tabs = QTabWidget()
        self.tables = {}
        for side, stages in stages_by_side.items():
            page = QWidget()
            form = QVBoxLayout(page)
            table = QTableWidget(0, 3)
            table.setHorizontalHeaderLabels(["坡比 1:m（填水平系数 m）", "级高 m（末级可留空）", "顶部马道宽 m"])
            table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
            if not stages and not allow_empty:
                stages = [{"ratio": 1, "height": None, "berm_width": 0}]
            for stage in stages or ():
                row = table.rowCount()
                table.insertRow(row)
                values = (stage.get("ratio", stage.get("slope", 1)), stage.get("height"), stage.get("berm_width", 0))
                for column, value in enumerate(values):
                    table.setItem(row, column, QTableWidgetItem("" if value is None else str(value)))
            form.addWidget(table)
            buttons = QHBoxLayout()
            add = QPushButton("增加一级")
            add.clicked.connect(lambda checked=False, t=table: self._add_stage(t))
            remove = QPushButton("删除选中级")
            remove.clicked.connect(lambda checked=False, t=table: self._remove_stage(t))
            buttons.addWidget(add)
            buttons.addWidget(remove)
            form.addLayout(buttons)
            tabs.addTab(page, side)
            self.tables[side] = table
        tabs.tabBar().setVisible(len(self.tables) > 1)
        self.symmetric = QCheckBox("左右对称")
        sides = list(self.tables)
        if len(sides) == 2:
            self.symmetric.setChecked(stages_by_side[sides[0]] == stages_by_side[sides[1]])
            self.symmetric.toggled.connect(lambda checked: tabs.setTabEnabled(1, not checked))
            tabs.setTabEnabled(1, not self.symmetric.isChecked())
            layout.addWidget(self.symmetric)
        layout.addWidget(tabs)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        order_dialog_actions(buttons, "确定（暂存）")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _add_stage(self, table):
        row = table.rowCount()
        previous = table.item(row - 1, 0) if row else None
        table.insertRow(row)
        for column, value in enumerate((previous.text() if previous else "1", "", "0")):
            table.setItem(row, column, QTableWidgetItem(value))
        table.setCurrentCell(row, 1)

    def _remove_stage(self, table):
        row = table.currentRow()
        if row < 0:
            return
        cells = [table.takeItem(row, column) for column in range(3)]
        table.removeRow(row)

        def restore():
            idx = min(row, table.rowCount())
            table.insertRow(idx)
            for column, cell in enumerate(cells):
                if cell is not None:
                    table.setItem(idx, column, cell)

        offer_undo(self, f"已删除第 {row + 1} 级边坡", restore)

    def accept(self):
        try:
            result = {}
            for side, table in self.tables.items():
                if result and self.symmetric.isChecked():
                    result[side] = [dict(stage) for stage in next(iter(result.values()))]
                    continue
                stages = []
                if not self.allow_empty and not table.rowCount():
                    raise ValueError(f"{side}至少需要一级边坡")
                for row in range(table.rowCount()):
                    cells = [table.item(row, column) for column in range(3)]
                    slope, rise, width = [cell.text().strip() if cell else "" for cell in cells]
                    label = f"{side}第 {row + 1} 级"
                    try:
                        ratio = float(slope)
                        height = float(rise) if rise else None
                        berm = float(width or 0)
                    except ValueError:
                        raise ValueError(f"请核对{label}的数字，坡比 1:m 填水平系数 m") from None
                    if not all(math.isfinite(v) and v >= 0 for v in (ratio, berm)):
                        raise ValueError(f"{label}的坡比和马道宽度应为非负数")
                    if height is not None and (not math.isfinite(height) or height <= 0):
                        raise ValueError(f"{label}的级高应大于零")
                    if height is None and row != table.rowCount() - 1:
                        raise ValueError(f"请填写{label}的级高，仅末级可留空")
                    stages.append({"ratio": ratio, "height": height, "berm_width": berm})
                result[side] = stages
            self.stages = result
        except ValueError as error:
            input_warning(self, "边坡参数", str(error))
            return
        super().accept()
