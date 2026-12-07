"""DXF paper-scale selector shared by section and longitudinal drawing exports."""
from PySide6.QtWidgets import QComboBox, QInputDialog


class DrawingScale(QComboBox):
    def __init__(self, value=1000, *, allow_auto=False, parent=None):
        super().__init__(parent)
        self._allow_auto = allow_auto
        if allow_auto:
            self.addItem("自动适配", 0)
        for denominator in (20, 50, 100, 200, 250, 500, 1000, 2000, 5000, 10000):
            self.addItem(f"1:{denominator}", denominator)
        self.addItem("自定义比例…", None)
        self.setValue(value)
        self.activated.connect(self._choose_value)

    def value(self):
        return self.currentData() if self.currentData() is not None else self._last_value

    def setValue(self, denominator):
        denominator = int(denominator)
        if not (1 <= denominator <= 100000 or denominator == 0 and self._allow_auto):
            raise ValueError("比例分母须在 1 至 100000 之间")
        index = self.findData(denominator)
        if index < 0:
            index = self.count() - 1
            self.insertItem(index, f"1:{denominator}", denominator)
        self.setCurrentIndex(index)
        self._last_value = denominator

    def _choose_value(self, index):
        denominator = self.itemData(index)
        if denominator is None:
            denominator, accepted = QInputDialog.getInt(self, "自定义出图比例", "比例分母（1:N）",
                                                        self._last_value or 1000, 1, 100000)
            if not accepted:
                denominator = self._last_value
        self.setValue(denominator)
