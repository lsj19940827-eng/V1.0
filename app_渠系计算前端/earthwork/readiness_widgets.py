"""Compact, actionable scope summaries shared by preparation and confirmation."""
from PySide6.QtCore import QRect, Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QHBoxLayout, QHeaderView, QPushButton, QSizePolicy, QStyle, QStyledItemDelegate,
    QStyleOptionViewItem, QTreeWidget, QTreeWidgetItem, QWidget,
)


STATUS_ROLE = Qt.UserRole + 8
STATUS_BADGE_ROLE = Qt.UserRole + 10
SCOPE_REMINDER_ROLE = Qt.UserRole + 12
STATUS_COLORS = {
    "ready": ("#E8F5F1", "#11644F"),
    "pending": ("#FFF5E6", "#9A5412"),
    "excluded": ("#EEF1F5", "#546274"),
}


class StatusPillDelegate(QStyledItemDelegate):
    def sizeHint(self, option, index):
        size = super().sizeHint(option, index)
        size.setWidth(size.width() + 18)
        size.setHeight(max(size.height(), option.fontMetrics.height() + 6))
        return size

    def paint(self, painter, option, index):
        status = index.data(STATUS_ROLE)
        if status not in STATUS_COLORS:
            return super().paint(painter, option, index)
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        label = index.data(STATUS_BADGE_ROLE) or opt.text
        description = opt.text.removeprefix(label).lstrip(" ·") if label != opt.text else ""
        opt.text = ""
        opt.widget.style().drawControl(QStyle.CE_ItemViewItem, opt, painter, opt.widget)
        rect = opt.rect.adjusted(5, 2, -5, -2)
        metrics = opt.fontMetrics
        width = min(rect.width(), metrics.horizontalAdvance(label) + 14)
        height = min(rect.height(), metrics.height() + 4)
        pill = QRect(rect.x(), rect.center().y() - height // 2, width, height)
        background, foreground = STATUS_COLORS["pending" if index.data(SCOPE_REMINDER_ROLE) else status]
        painter.save()
        painter.setRenderHint(painter.RenderHint.Antialiasing)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(background))
        painter.drawRoundedRect(pill, 5, 5)
        painter.setPen(QColor(foreground))
        painter.drawText(pill, Qt.AlignCenter, metrics.elidedText(label, Qt.ElideRight, max(0, width - 10)))
        if description:
            rect.setLeft(pill.right() + 6)
            painter.setPen(QColor("#536478"))
            painter.drawText(rect, Qt.AlignVCenter | Qt.AlignLeft,
                             metrics.elidedText(description, Qt.ElideRight, max(0, rect.width())))
        painter.restore()


class ScopeSummary(QWidget):
    filter_changed = Signal(str)

    def __init__(self, *, confirmation=False):
        super().__init__()
        self.confirmation = confirmation
        self.active_filter = ""
        self.buttons = {}
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        for key, (bg, fg) in STATUS_COLORS.items():
            button = self.buttons[key] = QPushButton()
            button.setCheckable(True)
            button.setStyleSheet(f"""
                QPushButton {{background:{bg};color:{fg};border:1px solid {bg};
                    border-radius:6px;padding:6px 10px;font-weight:600;}}
                QPushButton:hover, QPushButton:checked {{border:1px solid {fg};}}
                """)
            button.clicked.connect(lambda checked, status=key: self._set_filter(status if checked else ""))
            row.addWidget(button)
        row.addStretch(1)

    def _set_filter(self, selection):
        self.active_filter = selection
        for key, button in self.buttons.items():
            button.setChecked(key == selection)
        self.filter_changed.emit(selection)

    def set_readiness(self, readiness):
        ready = "资料齐备" if readiness.has_draft else "本次可算"
        for key, title, count in (("ready", ready, sum(entry.ready_parts for entry in readiness.rows)),
                                  ("pending", "待补", sum(entry.pending_parts for entry in readiness.rows)),
                                  ("excluded", "本次不计", sum(entry.excluded_parts for entry in readiness.rows))):
            button = self.buttons[key]
            button.setText(f"{title} {count} 段")
            button.setToolTip(f"按计量区段统计，同一建筑物可分为多段。点击筛选{title}的区段，再次点击显示全部")
            if self.confirmation and key == "pending" and readiness.pending_support:
                button.setText(f"待补 {count} 段、{len(readiness.pending_support)} 项支护")
                button.setToolTip("筛选待补区段与未归属的坡面支护，再次点击显示全部")
        self.setAccessibleName(self.text())

    def text(self):
        separator = "　　" if self.confirmation else "   ·   "
        return separator.join(button.text() for button in self.buttons.values())


class PreparationActions(QTreeWidget):
    action_requested = Signal(object)

    def __init__(self):
        super().__init__()
        self.setAccessibleName("待处理事项")
        self.setHeaderLabels(("待处理事项", "操作"))
        self.setHeaderHidden(True)
        self.setRootIsDecorated(False)
        self.setWordWrap(True)
        self.header().setStretchLastSection(False)
        self.header().setSectionResizeMode(0, QHeaderView.Stretch)
        self.header().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setStyleSheet("""
            QTreeWidget {background:#FFF5E6;border:1px solid #F5D5A8;border-radius:5px;}
            QTreeWidget::item {padding:3px 6px;}
        """)
        self.itemClicked.connect(lambda item, _: self.action_requested.emit(item.data(0, Qt.UserRole)))
        self.itemActivated.connect(lambda item, _: self.action_requested.emit(item.data(0, Qt.UserRole)))

    def set_tasks(self, tasks, draft=""):
        self.clear()
        if draft:
            self._add("draft", draft, "处理修改")
        for task in tasks:
            self._add(task, f"待设置　{task.route_name} · {task.name} · {task.span}\n{task.message}", task.action_label)
        self.setVisible(bool(tasks or draft))
        self.setFixedHeight(min(198, sum(max(43, self.sizeHintForRow(i))
                                         for i in range(self.topLevelItemCount())) + 4))

    def _add(self, target, text, action):
        item = QTreeWidgetItem(self, [text, ""])
        item.setToolTip(0, text)
        item.setData(0, Qt.UserRole, target)
        button = QPushButton(action)
        button.setAccessibleName(f"{action} · {text}")
        button.clicked.connect(lambda: self.action_requested.emit(target))
        self.setItemWidget(item, 1, button)
