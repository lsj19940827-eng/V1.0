# -*- coding: utf-8 -*-
"""
结构形式分类选择面板

双击"结构形式"单元格时弹出，按类别展示所有可用的结构类型。
用户点击对应按钮即可选中，直观且美观。
"""

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QDialog, QGridLayout, QGroupBox, QLabel, QLineEdit, QPushButton,
    QScrollArea, QVBoxLayout, QWidget,
)


# ============================================================
# 结构类型分类定义
# ============================================================
STRUCTURE_CATEGORIES = [
    {
        "name": "明渠",
        "color": "#1976D2",
        "items": ["明渠-梯形", "明渠-矩形", "明渠-圆形", "明渠-U形"],
        "desc": "开敞式渠道断面",
    },
    {
        "name": "渡槽",
        "color": "#00897B",
        "items": ["渡槽-U形", "渡槽-矩形"],
        "desc": "跨越障碍的输水建筑物",
    },
    {
        "name": "隧洞",
        "color": "#5E35B1",
        "items": ["隧洞-圆形", "隧洞-平底圆形", "隧洞-圆拱直墙型", "隧洞-马蹄形Ⅰ型", "隧洞-马蹄形Ⅱ型"],
        "desc": "穿越山体的输水建筑物",
    },
    {
        "name": "暗涵",
        "color": "#6D4C41",
        "items": ["暗涵-矩形", "暗涵-圆拱直墙型"],
        "desc": "封闭式输水暗涵",
    },
    {
        "name": "水闸",
        "color": "#E65100",
        "items": ["分水闸", "分水口", "节制闸", "泄水闸", "退水闸"],
        "desc": "流量段分界 / 过闸水头损失",
    },
    {
        "name": "倒虹吸",
        "color": "#AD1457",
        "items": ["倒虹吸"],
        "desc": "穿越河流/道路的压力管道",
    },
    {
        "name": "泄水渠与陡坡",
        "color": "#2E7D32",
        "items": ["泄水渠与陡坡"],
        "desc": "自由水面泄水建筑物",
    },
]


class StructureTypeSelector(QDialog):
    """
    结构形式分类选择弹窗

    用法：
        dlg = StructureTypeSelector(parent)
        dlg.set_current(current_type)  # 可选，高亮当前值
        if dlg.exec() == QDialog.Accepted:
            selected = dlg.selected_type
    """

    type_selected = Signal(str)

    def __init__(self, parent=None, excluded_items=None):
        super().__init__(parent)
        self.selected_type = ""
        self._category_panels = {}
        self._item_cards = {}
        excluded = {str(item).strip() for item in (excluded_items or set()) if str(item).strip()}
        self._categories = []
        for category in STRUCTURE_CATEGORIES:
            items = [item for item in category["items"] if item not in excluded]
            if items:
                new_category = dict(category)
                new_category["items"] = items
                self._categories.append(new_category)
        self._init_ui()

    def _init_ui(self):
        self.setWindowTitle("选择结构形式")
        self.resize(610, 545)
        root = QVBoxLayout(self)
        self.search = QLineEdit()
        self.search.setPlaceholderText("搜索结构形式")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._filter)
        self.search.returnPressed.connect(self._choose_match)
        root.addWidget(self.search)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        body = QWidget()
        groups = QVBoxLayout(body)
        for category in self._categories:
            name = category["name"]
            group = QGroupBox("水闸" if name == "闸" else name)
            grid = QGridLayout(group)
            for index, item in enumerate(category["items"]):
                button = QPushButton(item)
                button.setAutoDefault(False)
                button.setCheckable(True)
                button.clicked.connect(lambda checked=False, value=item: self._choose(value))
                grid.addWidget(button, index // 3, index % 3)
                self._item_cards[item] = button
            self._category_panels[name] = group
            groups.addWidget(group)
        self.no_match = QLabel("没有匹配的结构形式")
        self.no_match.hide()
        groups.addWidget(self.no_match)
        groups.addStretch()
        scroll.setWidget(body)
        root.addWidget(scroll)
        self.search.setFocus()

    def _filter(self, text):
        needle = text.strip().casefold()
        found = False
        for category in self._categories:
            matches = []
            for item in category["items"]:
                visible = needle in (self._category_panels[category["name"]].title() + item).casefold()
                self._item_cards[item].setVisible(visible)
                matches.append(visible)
            self._category_panels[category["name"]].setVisible(any(matches))
            found |= any(matches)
        self.no_match.setVisible(not found)

    def _choose_match(self):
        matches = [name for name, card in self._item_cards.items() if not card.isHidden()]
        if matches:
            self._choose(self.selected_type if self.selected_type in matches else matches[0])

    def _choose(self, name):
        self.selected_type = name
        self.type_selected.emit(name)
        self.accept()

    def reject(self):
        self.selected_type = ""
        super().reject()

    def set_current(self, current_type):
        self.selected_type = current_type if current_type in self._item_cards else ""
        for name, button in self._item_cards.items():
            button.setChecked(name == self.selected_type)
