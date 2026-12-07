# -*- coding: utf-8 -*-
"""
共享样式常量 —— 所有模块面板统一使用
"""

from PySide6.QtWidgets import QDialogButtonBox, QProxyStyle, QStyle, QToolButton, QWidget, QVBoxLayout, QHBoxLayout, QLabel, QGroupBox
from PySide6.QtCore import Qt, QPropertyAnimation, QEasingCurve, Property, Signal, QTimer
from PySide6.QtGui import QFont


class DialogActionStyle(QProxyStyle):
    """Use secondary actions on the left and the accepting action on the right."""

    def styleHint(self, hint, option=None, widget=None, returnData=None):
        if hint == QStyle.SH_DialogButtonLayout:
            return QDialogButtonBox.GnomeLayout.value
        return super().styleHint(hint, option, widget, returnData)


def order_dialog_actions(box, primary_text=None):
    style = DialogActionStyle("Fusion")
    style.setParent(box)
    box.setStyle(style)
    if primary_text:
        for button in box.buttons():
            if box.buttonRole(button) == QDialogButtonBox.AcceptRole:
                button.setText(primary_text)
                button.setDefault(True)
            elif box.buttonRole(button) == QDialogButtonBox.RejectRole:
                button.setText("取消")


def _order_fluent_actions(box):
    layout = box.buttonGroup.layout()
    if layout is not None:
        layout.removeWidget(box.yesButton)
        layout.addWidget(box.yesButton)


class CollapsibleGroupBox(QWidget):
    """可折叠的 GroupBox，点击标题栏切换展开/折叠。

    折叠后仅显示标题行（约24px高），展开后显示完整内容。
    """

    def __init__(self, title: str, parent=None, collapsed=False):
        super().__init__(parent)
        self._collapsed = collapsed

        # 标题栏
        self._header = QToolButton()
        self._header.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self._header.setCursor(Qt.PointingHandCursor)
        self._header.setFixedHeight(26)
        self._header.setCheckable(True)
        self._header.toggled.connect(lambda checked: self.set_collapsed(not checked))

        # 内容容器
        self._content = QWidget()

        # 布局
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self.header_layout = QHBoxLayout()
        self.header_layout.setContentsMargins(0, 0, 0, 0)
        self.header_layout.addWidget(self._header, 1)
        lay.addLayout(self.header_layout)
        lay.addWidget(self._content)

        self._title = title
        self._update_header()

        if collapsed:
            self._content.setVisible(False)

    def _update_header(self):
        self._header.setChecked(not self._collapsed)
        self._header.setText(self._title)
        self._header.setArrowType(Qt.RightArrow if self._collapsed else Qt.DownArrow)
        self._header.setStyleSheet(
            "QToolButton { text-align: left;"
            "  font-size: 13px; font-weight: bold; color: #1976D2;"
            "  background: #EEF2F7; border: 1px solid #E0E0E0;"
            "  border-radius: 4px; padding: 2px 6px;"
            "}"
            "QToolButton:hover { background: #E3EBF5; }"
        )

    toggled = Signal(bool)  # collapsed state

    def _refresh_layout_chain(self):
        """强制失效并重建从内容到父级的布局缓存链。"""
        content_layout = self._content.layout()
        if content_layout is not None:
            content_layout.invalidate()
            content_layout.activate()
        self._content.adjustSize()
        self._content.updateGeometry()

        own_layout = self.layout()
        if own_layout is not None:
            own_layout.invalidate()
            own_layout.activate()

        parent_widget = self.parentWidget()
        while parent_widget is not None:
            parent_layout = parent_widget.layout()
            if parent_layout is not None:
                parent_layout.invalidate()
                parent_layout.activate()
            parent_widget.updateGeometry()
            parent_widget = parent_widget.parentWidget()

        self.updateGeometry()

    def _apply_collapsed_state(self, collapsed: bool, emit_signal: bool = True):
        collapsed = bool(collapsed)
        if self._collapsed == collapsed:
            return

        self._collapsed = collapsed
        self._content.setVisible(not self._collapsed)
        self._update_header()
        self._refresh_layout_chain()

        if emit_signal:
            self.toggled.emit(self._collapsed)

    def toggle(self):
        self._apply_collapsed_state(not self._collapsed, emit_signal=True)

    def set_collapsed(self, collapsed: bool):
        self._apply_collapsed_state(collapsed, emit_signal=True)

    def is_collapsed(self) -> bool:
        return self._collapsed

    def header_button(self):
        return self._header

    def content_widget(self) -> QWidget:
        """返回内容容器，调用方在此容器上设置布局和子控件。"""
        return self._content

    def content_layout(self):
        """返回内容容器的布局（如已设置）。"""
        return self._content.layout()

# ============================================================
# 颜色常量
# ============================================================
P = "#1976D2"       # 主色（蓝）
S = "#2E7D32"       # 成功色（绿）
W = "#F57C00"       # 警告色（橙）
E = "#D32F2F"       # 错误色（红）
BG = "#F5F7FA"      # 背景色
CARD = "#FFFFFF"    # 卡片背景
BD = "#E0E0E0"      # 边框色
T1 = "#212121"      # 主文字色
T2 = "#424242"      # 次文字色


# Fusion 的菜单式弹出层从 QComboBox 读取选中色，列表式弹出层从视图读取。
_COMBO_SELECTION = "#225EA8"
COMBO_BOX_POPUP_STYLE = f"""
QComboBox, QComboBox QAbstractItemView {{
    selection-background-color: {_COMBO_SELECTION};
    selection-color: white;
}}
QComboBox QAbstractItemView {{
    background: palette(base);
    border: 1px solid #B9C9D8;
}}
QComboBox QAbstractItemView::item:selected {{ background: {_COMBO_SELECTION}; color: white; }}
"""


# ============================================================
# 全局QSS样式（仅覆盖QFluentWidgets不接管的原生组件）
# ============================================================
GLOBAL_STYLE = f"""
QMainWindow {{ background: {BG}; }}
QGroupBox {{
    font-family: 'Microsoft YaHei', sans-serif;
    font-size: 14px; font-weight: bold; color: {P};
    border: 1px solid {BD}; border-radius: 6px;
    margin-top: 12px; padding: 14px 10px 10px 10px; background: {CARD};
}}
QGroupBox::title {{ subcontrol-origin: margin; left: 12px; padding: 0 6px; background: {CARD}; }}
QLabel {{ font-family: 'Microsoft YaHei', sans-serif; color: {T1}; font-size: 13px; }}
QTextEdit {{ border: 1px solid {BD}; border-radius: 4px; background: white; }}
QTextEdit[readOnly="true"] {{ background: #f5f5f5; }}
QTabWidget::pane {{ border: 1px solid {BD}; border-radius: 4px; background: {CARD}; }}
QTabBar::tab {{ background: #E8EAF6; color: {T1}; padding: 8px 18px; margin-right: 2px; border-top-left-radius: 4px; border-top-right-radius: 4px; font-size: 12px; }}
QTabBar::tab:selected {{ background: {P}; color: white; font-weight: bold; }}
QStatusBar {{ background: {CARD}; border-top: 1px solid {BD}; font-size: 11px; color: {T2}; }}
{COMBO_BOX_POPUP_STYLE}
"""


# ============================================================
# 附录E HTML表格样式
# ============================================================
AE_CSS = """
<style>
table.ae { border-collapse:collapse; width:96%; margin:8px auto; font-family:'Microsoft YaHei',sans-serif; font-size:10pt; }
table.ae th { background:#f0f0f0; color:#1a1a1a; padding:6px 8px; border:1px solid #e0e0e0; text-align:center; font-weight:bold; }
table.ae td { padding:5px 8px; border:1px solid #e0e0e0; text-align:center; color:#333; }
tr.even { background:#fff; } tr.odd { background:#fafafa; }
tr.sel { background:#d6eaf8; color:#0055a3; font-weight:bold; }
tr.err { background:#fdf0e7; color:#a34400; }
pre { margin:0; padding:0; white-space:pre-wrap; font-family:Consolas,'Courier New',monospace; font-size:11pt; }
</style>
"""


# ============================================================
# 侧边导航栏样式
# ============================================================
def schedule_table_resize(table):
    """合并连续窗口缩放；计时器随表格销毁，避免关闭页面后访问失效控件。"""
    timer = getattr(table, '_column_resize_timer', None)
    if timer is None:
        timer = QTimer(table)
        timer.setSingleShot(True)
        timer.timeout.connect(lambda: auto_resize_table(table, measure_contents=False))
        table._column_resize_timer = timer
    timer.start(80)


def auto_resize_table(table, *, measure_contents=True):
    """根据内容自适应表格列宽，剩余空间按比例分配。
    数据刷新时测量内容；仅窗口变化时复用内容宽度，数据或字体变化后重新测量。"""
    if not getattr(table, '_column_width_observed', False):
        def invalidate(*_args):
            table._column_content_widths = None
        model = table.model()
        for name in ('dataChanged', 'headerDataChanged', 'rowsInserted', 'rowsRemoved',
                     'columnsInserted', 'columnsRemoved', 'modelReset', 'layoutChanged'):
            getattr(model, name).connect(invalidate)
        table._column_width_observed = True

    key = (table.columnCount(), table.font().toString(),
           table.horizontalHeader().font().toString(), table.styleSheet(),
           tuple(table.isColumnHidden(c) for c in range(table.columnCount())))
    cached = getattr(table, '_column_content_widths', None)
    if not measure_contents and cached is not None and cached[0] == key:
        _fit_table_columns(table, cached[1])
        return

    table.resizeColumnsToContents()
    # 补偿 resizeColumnsToContents 在冻结列表格等场景下可能宽度不足的问题：
    # 用字体度量逐列校验，确保每列至少能完整显示表头和数据内容。
    fm = table.fontMetrics()
    _pad = 26
    _row_count = table.rowCount()
    _step = max(1, _row_count // 60)
    for c in range(table.columnCount()):
        needed = 0
        hi = table.horizontalHeaderItem(c)
        if hi:
            needed = fm.horizontalAdvance(hi.text()) + _pad + 4
        for r in range(0, _row_count, _step):
            it = table.item(r, c)
            if it:
                txt = it.text()
                if txt:
                    w = fm.horizontalAdvance(txt) + _pad
                    if w > needed:
                        needed = w
        if needed > table.columnWidth(c):
            table.setColumnWidth(c, needed)
    widths = tuple(table.columnWidth(c) for c in range(table.columnCount()))
    table._column_content_widths = (key, widths)
    _fit_table_columns(table, widths)


def _fit_table_columns(table, widths):
    """使用未拉伸的内容列宽重新分配空间，避免缩窗后列宽无法回落。"""
    col_count = len(widths)
    if col_count == 0:
        return
    total_content_w = sum(widths)
    available_w = table.viewport().width()
    if available_w <= 0:
        available_w = table.width() - table.verticalHeader().width() - 4
    extra = max(0, available_w - total_content_w)
    for c, width in enumerate(widths):
        target = width + int(extra * width / total_content_w) if total_content_w else width
        if table.columnWidth(c) != target:
            table.setColumnWidth(c, target)


NAV_STYLE = f"""
#navPanel {{
    background: #F7F8FA;
    border-right: 1px solid #DFE3EA;
}}
#navBrandCard {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #FFFFFF, stop:1 #F9FAFC);
    border: 1px solid #E7EAF0;
    border-radius: 12px;
}}
#navBrandLogo {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #FCFEFF, stop:1 #F2F5FA);
    border: 1px solid #DCE3EE;
    border-radius: 11px;
}}
#navTitle {{
    font-size: 14px;
    font-weight: 700;
    color: #0F172A;
    padding: 0;
}}
#navSubtitle {{
    font-size: 12px;
    font-weight: 600;
    color: #3B4A63;
    padding: 0;
}}
#navVersion {{
    font-size: 11px;
    font-weight: 700;
    color: #5B6B7F;
    padding: 0;
}}
"""


# ============================================================
# QFluentWidgets 风格消息框辅助函数
# ============================================================

def fluent_info(parent, title, content):
    """信息/警告提示（仅确定按钮），替代 QMessageBox.warning / information"""
    from qfluentwidgets import MessageBox
    from PySide6.QtWidgets import QTextEdit
    w = MessageBox(title, content, parent)
    w.setAttribute(Qt.WA_DeleteOnClose)
    _order_fluent_actions(w)
    w.yesButton.setText("确定")
    w.cancelButton.hide()
    if len(content) > 500 or content.count('\n') > 15:
        w.contentLabel.hide()
        te = QTextEdit()
        te.setPlainText(content)
        te.setReadOnly(True)
        te.setMinimumHeight(280)
        te.setMaximumHeight(420)
        te.setStyleSheet(
            "QTextEdit { border: 1px solid #e0e0e0; border-radius: 6px;"
            " background: #fafafa; padding: 8px;"
            " font-family: 'Microsoft YaHei', 'Consolas', monospace;"
            " font-size: 13px; line-height: 1.5; }"
        )
        w.textLayout.addWidget(te)
        w.widget.setFixedWidth(880)
    w.exec()


def fluent_batch_result(parent, title, summary, details):
    """批量计算结果弹窗：左右分栏 + 可调整大小。
    summary: 汇总文本（总计/成功/失败/跳过）
    details: 详细失败原因文本
    """
    from PySide6.QtWidgets import (
        QDialog, QHBoxLayout, QVBoxLayout, QTextEdit,
        QLabel, QSplitter, QFrame,
    )
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QFont

    dlg = QDialog(parent)
    dlg.setWindowTitle(title)
    dlg.setMinimumSize(900, 480)
    dlg.resize(1200, 620)
    dlg.setSizeGripEnabled(True)

    main_lay = QVBoxLayout(dlg)
    main_lay.setContentsMargins(20, 16, 20, 16)
    main_lay.setSpacing(12)

    title_lbl = QLabel(title)
    title_lbl.setFont(QFont("Microsoft YaHei", 13, QFont.Weight.Bold))
    title_lbl.setStyleSheet("color: #1a1a2e; padding-bottom: 4px;")
    main_lay.addWidget(title_lbl)

    splitter = QSplitter(Qt.Orientation.Horizontal)
    splitter.setHandleWidth(6)
    splitter.setStyleSheet("QSplitter::handle { background: #dde1e7; border-radius: 3px; }")

    # ---- 左侧：汇总 ----
    left_w = QFrame()
    left_w.setStyleSheet(
        "QFrame { background: #f5f7fa; border: 1px solid #dde1e7; border-radius: 8px; }"
    )
    left_lay = QVBoxLayout(left_w)
    left_lay.setContentsMargins(12, 10, 12, 10)
    left_lay.setSpacing(6)

    lbl_sum = QLabel("计算汇总")
    lbl_sum.setFont(QFont("Microsoft YaHei", 11, QFont.Weight.Bold))
    lbl_sum.setStyleSheet("color: #333; background: transparent; border: none;")
    left_lay.addWidget(lbl_sum)

    te_sum = QTextEdit()
    te_sum.setReadOnly(True)
    te_sum.setPlainText(summary)
    te_sum.setStyleSheet(
        "QTextEdit { border: none; background: transparent; padding: 4px;"
        " font-family: 'Microsoft YaHei'; font-size: 14px; line-height: 1.8; }"
    )
    left_lay.addWidget(te_sum)
    splitter.addWidget(left_w)

    # ---- 右侧：详细错误 ----
    right_w = QFrame()
    right_w.setStyleSheet(
        "QFrame { background: #fffbf0; border: 1px solid #ffe0a0; border-radius: 8px; }"
    )
    right_lay = QVBoxLayout(right_w)
    right_lay.setContentsMargins(12, 10, 12, 10)
    right_lay.setSpacing(6)

    lbl_det = QLabel("详细失败原因及建议")
    lbl_det.setFont(QFont("Microsoft YaHei", 11, QFont.Weight.Bold))
    lbl_det.setStyleSheet("color: #8b4000; background: transparent; border: none;")
    right_lay.addWidget(lbl_det)

    te_det = QTextEdit()
    te_det.setReadOnly(True)
    te_det.setPlainText(details)
    te_det.setStyleSheet(
        "QTextEdit { border: none; background: transparent; padding: 4px;"
        " font-family: 'Microsoft YaHei', 'Consolas', monospace; font-size: 13px; }"
    )
    right_lay.addWidget(te_det)
    splitter.addWidget(right_w)

    splitter.setSizes([320, 760])
    main_lay.addWidget(splitter, 1)

    try:
        from qfluentwidgets import PrimaryPushButton
        ok_btn = PrimaryPushButton("确定")
    except Exception:
        from PySide6.QtWidgets import QPushButton
        ok_btn = QPushButton("确定")
    ok_btn.setFixedWidth(120)
    ok_btn.clicked.connect(dlg.accept)

    btn_lay = QHBoxLayout()
    btn_lay.addStretch()
    btn_lay.addWidget(ok_btn)
    main_lay.addLayout(btn_lay)

    dlg.exec()


def fluent_error(parent, title, content):
    """错误提示（仅确定按钮），替代 QMessageBox.critical"""
    from qfluentwidgets import MessageBox
    w = MessageBox(title, content, parent)
    _order_fluent_actions(w)
    w.yesButton.setText("确定")
    w.cancelButton.hide()
    w.exec()


def fluent_question(parent, title, content, yes_text="是", no_text="否"):
    """询问对话框（是/否），替代 QMessageBox.question
    返回 True 表示点击了"是"按钮"""
    from qfluentwidgets import MessageBox
    w = MessageBox(title, content, parent)
    _order_fluent_actions(w)
    w.yesButton.setText(yes_text)
    w.cancelButton.setText(no_text)
    return bool(w.exec())


def file_action_prompt(parent, title, content, action_text, cancel_text):
    """成果文件操作确认框，默认关闭，可按需同步或异步显示。"""
    from qfluentwidgets import MessageBox

    box = MessageBox(title, content, parent.window())
    box.setAttribute(Qt.WA_DeleteOnClose)
    box.contentLabel.setTextFormat(Qt.PlainText)
    box.setContentCopyable(True)
    _order_fluent_actions(box)
    box.yesButton.setText(action_text)
    box.yesButton.setAutoDefault(False)
    box.cancelButton.setText(cancel_text)
    box.cancelButton.setDefault(True)
    box.cancelButton.setFocus()
    return box


def fluent_select(parent, title, content, items, default_index=0):
    """下拉选择对话框，替代 QInputDialog.getItem
    返回 (selected_text, ok) 元组"""
    from qfluentwidgets import MessageBox, ComboBox
    w = MessageBox(title, content, parent)
    combo = ComboBox()
    combo.addItems(items)
    combo.setCurrentIndex(default_index)
    combo.setFixedWidth(200)
    w.textLayout.addWidget(combo)
    _order_fluent_actions(w)
    w.yesButton.setText("确定")
    w.cancelButton.setText("取消")
    ok = bool(w.exec())
    return combo.currentText(), ok


def fluent_save_discard_cancel(parent, title, content, save_text="保存", discard_text="放弃", cancel_text="取消"):
    """三按钮对话框（保存/放弃/取消），Win11 Fluent Design风格
    返回值：'save', 'discard', 或 'cancel'"""
    from PySide6.QtWidgets import QDialog, QVBoxLayout, QHBoxLayout, QLabel, QGraphicsDropShadowEffect
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QColor
    from qfluentwidgets import PrimaryPushButton, PushButton
    
    class SaveDiscardCancelDialog(QDialog):
        def __init__(self, parent, title, content, save_text, discard_text, cancel_text):
            super().__init__(parent)
            self.result_value = 'cancel'
            self.setWindowTitle(title)
            self.setMinimumWidth(440)
            
            # 设置窗口标志，使用Win11风格
            self.setWindowFlags(Qt.Dialog | Qt.WindowCloseButtonHint | Qt.MSWindowsFixedSizeDialogHint)
            
            # 设置为模态对话框
            self.setModal(True)
            
            # 主布局
            layout = QVBoxLayout(self)
            layout.setContentsMargins(24, 20, 24, 20)
            layout.setSpacing(16)
            
            # 标题
            title_label = QLabel(title)
            title_label.setStyleSheet(
                "font-size: 18px; font-weight: 600; color: #1F1F1F; "
                "font-family: 'Microsoft YaHei', 'Segoe UI Variable Display', sans-serif;"
            )
            layout.addWidget(title_label)
            
            # 内容
            content_label = QLabel(content)
            content_label.setWordWrap(True)
            content_label.setStyleSheet(
                "font-size: 14px; color: #605E5C; line-height: 20px; "
                "font-family: 'Microsoft YaHei', 'Segoe UI Variable Text', sans-serif;"
            )
            layout.addWidget(content_label)
            
            layout.addSpacing(8)
            
            # 按钮行
            button_layout = QHBoxLayout()
            button_layout.setSpacing(10)
            button_layout.addStretch()
            
            # 保存按钮（主按钮）
            save_btn = PrimaryPushButton(save_text)
            save_btn.setFixedHeight(32)
            save_btn.setMinimumWidth(88)
            save_btn.clicked.connect(lambda: self._on_button_clicked('save'))
            
            # 放弃按钮（次要按钮）
            discard_btn = PushButton(discard_text)
            discard_btn.setFixedHeight(32)
            discard_btn.setMinimumWidth(88)
            discard_btn.clicked.connect(lambda: self._on_button_clicked('discard'))
            
            # 取消按钮（次要按钮）
            cancel_btn = PushButton(cancel_text)
            cancel_btn.setFixedHeight(32)
            cancel_btn.setMinimumWidth(88)
            cancel_btn.clicked.connect(lambda: self._on_button_clicked('cancel'))
            button_layout.addWidget(cancel_btn)
            button_layout.addWidget(discard_btn)
            button_layout.addWidget(save_btn)
            
            layout.addLayout(button_layout)
            
            # 设置对话框样式 - Win11 Fluent Design
            self.setStyleSheet("""
                QDialog {
                    background-color: #F3F3F3;
                    border: 1px solid #E5E5E5;
                    border-radius: 8px;
                }
            """)
            
            # 添加阴影效果（仅在有父窗口时）
            if parent:
                shadow = QGraphicsDropShadowEffect()
                shadow.setBlurRadius(20)
                shadow.setColor(QColor(0, 0, 0, 60))
                shadow.setOffset(0, 4)
                self.setGraphicsEffect(shadow)
        
        def _on_button_clicked(self, result):
            self.result_value = result
            self.accept()
        
        def closeEvent(self, event):
            """关闭对话框时返回cancel"""
            self.result_value = 'cancel'
            super().closeEvent(event)
    
    dialog = SaveDiscardCancelDialog(parent, title, content, save_text, discard_text, cancel_text)
    dialog.exec()
    return dialog.result_value


# QDialog 统一样式（让弹窗中的 QGroupBox / QLabel 等组件风格一致）
DIALOG_STYLE = f"""
QDialog {{
    background: {CARD};
}}
QGroupBox {{
    font-family: 'Microsoft YaHei', sans-serif;
    font-size: 14px; font-weight: bold; color: {P};
    border: 1px solid {BD}; border-radius: 6px;
    margin-top: 12px; padding: 14px 10px 10px 10px; background: {CARD};
}}
QGroupBox::title {{ subcontrol-origin: margin; left: 12px; padding: 0 6px; background: {CARD}; }}
QLabel {{ font-family: 'Microsoft YaHei', sans-serif; color: {T1}; font-size: 13px; }}
QTextEdit {{ border: 1px solid {BD}; border-radius: 4px; background: white; }}
QTextEdit[readOnly="true"] {{ background: #f5f5f5; }}
"""


# ============================================================
# 输入面板组件样式（四个断面计算面板统一使用）
# ============================================================
INPUT_LABEL_STYLE = f"font-family: 'Microsoft YaHei', sans-serif; font-size: 13px; color: {T1};"
INPUT_SECTION_STYLE = f"font-family: 'Microsoft YaHei', sans-serif; font-size: 14px; font-weight: bold; color: {P};"
INPUT_HINT_STYLE = f"font-family: 'Microsoft YaHei', sans-serif; font-size: 11px; color: {T2};"
