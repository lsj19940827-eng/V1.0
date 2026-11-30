"""Visible, honest feedback for a cancellable background task."""
from __future__ import annotations

import math
import time

from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import QWidget, QHBoxLayout, QLabel, QProgressBar, QSizePolicy, QToolButton


class TaskFeedbackWidget(QWidget):
    """Keep elapsed time moving even when a calculation has no measurable total.

    Worker callbacks must arrive on the GUI thread. A stage percentage describes
    that stage/iteration only; successful publication is a separate terminal state.
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.active = False
        self.generation = 0
        self._cancel_requested = False
        self._started = self._last_progress = None
        self._title = ""
        self.setObjectName("taskFeedback")
        self.setAttribute(Qt.WA_StyledBackground)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Maximum)
        self.setMinimumHeight(36)
        self.setStyleSheet("""
            QWidget#taskFeedback { background:#F5F8FC; border-radius:5px; }
            QProgressBar { background:#DCE6F1; border:0; border-radius:2px; }
            QProgressBar::chunk { background:#1976D2; border-radius:2px; }
            QToolButton { border:0; color:#53667A; background:transparent; font-size:17px; }
            QToolButton:hover { background:#E1EAF3; border-radius:4px; }
        """)
        row = QHBoxLayout(self)
        row.setContentsMargins(10, 2, 6, 2)
        row.setSpacing(8)
        self.header_layout = row
        self.state_label = QLabel("尚未开始计算")
        self.state_label.setStyleSheet("font-weight:600;color:#24364A")
        self.elapsed_label = QLabel()
        self.elapsed_label.setStyleSheet("color:#52677F")
        row.addWidget(self.state_label)
        self.message_label = QLabel("开始后会显示当前步骤和已用时间。")
        self.message_label.setTextFormat(Qt.PlainText)
        self.message_label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        row.addWidget(self.message_label, 1)
        self.waiting_label = QLabel()
        self.waiting_label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.waiting_label.setStyleSheet("color:#8A5A16")
        self.waiting_label.hide()
        row.addWidget(self.waiting_label, 1)
        self.bar = QProgressBar()
        self.bar.setRange(0, 100)
        self.bar.setValue(0)
        self.bar.setFormat("等待开始")
        self.bar.setToolTip("百分比表示当前处理阶段或计算轮次；全流程结束后会单独提示完成。")
        self.bar.setTextVisible(False)
        self.bar.setFixedSize(76, 4)
        row.addWidget(self.bar)
        row.addWidget(self.elapsed_label)
        self.dismiss = QToolButton()
        self.dismiss.setText("×")
        self.dismiss.setFixedSize(26, 26)
        self.dismiss.setToolTip("关闭提示")
        self.dismiss.setAccessibleName("关闭任务提示")
        self.dismiss.clicked.connect(self.hide)
        self.dismiss.hide()
        row.addWidget(self.dismiss)
        self._success_timer = QTimer(self)
        self._success_timer.setSingleShot(True)
        self._success_timer.setInterval(3500)
        self._success_timer.timeout.connect(self.hide)
        self._timer = QTimer(self)
        self._timer.setTimerType(Qt.PreciseTimer)
        self._timer.setInterval(1000)
        self._timer.timeout.connect(self._tick)

    @staticmethod
    def _duration(seconds):
        seconds = max(0, int(seconds))
        minutes, seconds = divmod(seconds, 60)
        hours, minutes = divmod(minutes, 60)
        if hours:
            return f"{hours}小时{minutes:02d}分{seconds:02d}秒"
        if minutes:
            return f"{minutes}分{seconds:02d}秒"
        return f"{seconds}秒"

    def start(self, title, message=""):
        # Chained calculation -> delivery keeps the full one-click elapsed time.
        now = time.monotonic()
        if not self.active:
            self._started = now
        self.active = True
        self.generation += 1
        self._cancel_requested = False
        self._title = title
        self._last_progress = now
        self._success_timer.stop()
        self.show()
        self.dismiss.hide()
        self.elapsed_label.show()
        self.bar.show()
        self.message_label.setWordWrap(False)
        self.setMaximumHeight(36)
        self.state_label.setText(title + "进行中")
        self._set_message(message or "正在准备，请稍候。")
        self.bar.setRange(0, 0)
        self.waiting_label.hide()
        self._tick()
        self._timer.start()
        return self.generation

    def _set_message(self, message):
        self.message_label.setText(str(message))
        self.message_label.setToolTip(str(message))
        self.message_label.show()
        self.waiting_label.hide()

    def update_progress(self, stage, fraction, message):
        if not self.active or self._cancel_requested:
            return
        self._last_progress = time.monotonic()
        self._set_message(message)
        # Unknown totals and stage-completion checkpoints stay animated until
        # the next stage or the explicit final callback; never leave a false 100%.
        value = float(fraction)
        if not math.isfinite(value) or value <= 0 or value >= 1:
            self.bar.setRange(0, 0)
        else:
            self.bar.setRange(0, 100)
            self.bar.setFormat("本轮计算 %p%" if stage in {"sections", "integration", "convergence"} else "当前步骤 %p%")
            self.bar.setValue(min(99, round(value * 100)))
        self._tick()

    def _tick(self):
        if self._started is None:
            return
        now = time.monotonic()
        self.elapsed_label.setText("已用 " + self._duration(now - self._started))
        if self.active and not self._cancel_requested and now - self._last_progress >= 15:
            self.bar.setRange(0, 0)
            self.waiting_label.setText("当前步骤 " + self._duration(now - self._last_progress) + "未返回新进度")
            self.waiting_label.setToolTip(self.message_label.text())
            self.message_label.hide()
            self.waiting_label.show()

    def request_cancel(self):
        if not self.active:
            return
        self._cancel_requested = True
        self.state_label.setText("正在取消" + self._title)
        self._set_message("已收到取消请求，正在等待当前步骤响应。")
        self.bar.setRange(0, 0)
        self.waiting_label.hide()

    def _finish(self, title, message, *, success):
        self._tick()
        self.active = False
        self._timer.stop()
        self._success_timer.stop()
        self.state_label.setText(title)
        self.message_label.setWordWrap(not success)
        self.setMaximumHeight(36 if success else 16777215)
        self._set_message(message)
        self.bar.setRange(0, 100)
        self.bar.setValue(100 if success else 0)
        self.bar.setFormat("已完成" if success else title)
        self.bar.hide()
        self.elapsed_label.hide()
        self.dismiss.show()
        if success:
            self._success_timer.start()

    def succeed(self, message=""):
        self._finish(self._title + "完成", message or "处理完成，可以继续操作。", success=True)

    def fail(self, message):
        self._finish(self._title + "未完成", message, success=False)

    def cancelled(self, message=""):
        self._finish("已取消" + self._title, message or "本次任务已取消，可以修改输入后重新开始。", success=False)

    def stop(self):
        self.generation += 1
        if self.active:
            self._finish("任务已停止", "工程或输入已切换，旧任务的进度不再显示。", success=False)
        else:
            self._timer.stop()
