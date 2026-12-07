"""单建筑物计算面板的固定操作栏和成果状态。"""
from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget


class HydraulicActionBar(QWidget):
    def __init__(self, calculate, clear, exports):
        super().__init__()
        self.clear_button = clear
        self.export_buttons = exports
        row = QHBoxLayout(self)
        row.setContentsMargins(4, 4, 4, 4)
        for button in (*exports, clear, calculate):
            row.addWidget(button)
        self.update_state(False, False)

    def update_state(self, has_results, can_export):
        self.clear_button.setEnabled(has_results)
        for button in self.export_buttons:
            button.setEnabled(can_export)

    def attach(self, scroll):
        sidebar = QWidget()
        layout = QVBoxLayout(sidebar)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(scroll, 1)
        layout.addWidget(self)
        return sidebar


def successful_results(entries):
    for entry in entries:
        result = entry.get("result") if isinstance(entry, dict) else entry[-1]
        if isinstance(result, dict):
            if result.get("success"):
                return True
        elif getattr(result, "recommended", None) is not None:
            return True
    return False


def mark_numeric_fields(*fields):
    """在用户输入无效数字时就地标记，清空可选输入可恢复自动取值。"""
    import math

    def update(field, text):
        try:
            valid = not text.strip() or math.isfinite(float(text))
        except ValueError:
            valid = False
        if valid != field.property("numberValid"):
            field.setProperty("numberValid", valid)
            field.style().unpolish(field)
            field.style().polish(field)

    for field in fields:
        field.setStyleSheet(field.styleSheet() + ' QLineEdit[numberValid="false"] { border: 1px solid #AF352D; }')
        field.textChanged.connect(lambda text, field=field: update(field, text))
