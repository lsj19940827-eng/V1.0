"""保存与管理渡槽槽身构造预设。"""
from PySide6.QtCore import QRect, QSize, Qt
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPalette
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout,
    QLabel, QLineEdit, QPlainTextEdit, QPushButton,
    QStyle, QStyledItemDelegate, QStyleOptionViewItem, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)

from 土石方计算.services.aqueduct_body_presets import PRESET_SCOPES, preset_summary
from .theme import MUTED, SURFACE, set_role
from .aqueduct_widgets import align_form_labels, order_dialog_actions


SCOPE_ROLE = Qt.UserRole + 1
SUMMARY_ROLE = Qt.UserRole + 2


class PresetChoiceDelegate(QStyledItemDelegate):
    """The popup shows specifications; the collapsed control shows only the name."""

    def _subtitle_font(self, font):
        small = QFont(font)
        if small.pointSizeF() > 0:
            small.setPointSizeF(max(8, small.pointSizeF()-1))
        elif small.pixelSize() > 0:
            small.setPixelSize(max(10, small.pixelSize()-1))
        return small

    def sizeHint(self, option, index):
        size = super().sizeHint(option, index)
        height = option.fontMetrics.height() + 6
        if index.data(SUMMARY_ROLE):
            height += QFontMetrics(self._subtitle_font(option.font)).height()
        return QSize(size.width(), height)

    def paint(self, painter, option, index):
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        title, subtitle = opt.text, index.data(SUMMARY_ROLE)
        painter.save()
        if not subtitle:
            painter.fillRect(opt.rect, QColor(SURFACE))
            painter.setPen(QColor(MUTED))
            painter.drawText(opt.rect.adjusted(6, 0, -4, 0), Qt.AlignVCenter, title)
        else:
            opt.text = ""
            opt.widget.style().drawControl(QStyle.CE_ItemViewItem, opt, painter, opt.widget)
            selected = bool(opt.state & QStyle.State_Selected)
            ink = opt.palette.color(QPalette.HighlightedText if selected else QPalette.Text)
            width = max(0, opt.rect.width()-16)
            line = QRect(opt.rect.x()+10, opt.rect.y()+3, width, opt.fontMetrics.height())
            painter.setFont(opt.font)
            painter.setPen(ink)
            painter.drawText(line, Qt.AlignVCenter, opt.fontMetrics.elidedText(title, Qt.ElideRight, width))
            painter.setFont(self._subtitle_font(opt.font))
            painter.setPen(ink if selected else QColor(MUTED))
            metrics = painter.fontMetrics()
            detail = QRect(line.x(), line.bottom()+1, width, metrics.height())
            painter.drawText(detail, Qt.AlignVCenter, metrics.elidedText(subtitle, Qt.ElideRight, width))
        painter.restore()


class SaveBodyPresetDialog(QDialog):
    def __init__(self, owner, *, name, span):
        super().__init__(owner)
        self.setWindowTitle("将当前构造存为预设")
        layout = QVBoxLayout(self)
        form = QFormLayout()
        self.name_edit = QLineEdit(name)
        self.name_edit.selectAll()
        self.span_edit = QLineEdit(f"{span:g}")
        self.net_check = QCheckBox("包含净宽 B 和净高 H" if owner.rectangular else "包含内半径 R 和直段高")
        self.scope_choice = QComboBox()
        self.scope_choice.addItem("仅本工程", False)
        self.scope_choice.addItem("本工程，同时存为本机预设", True)
        destination = QWidget()
        scope_layout = QVBoxLayout(destination)
        scope_layout.setContentsMargins(0, 0, 0, 0)
        scope_layout.addWidget(self.scope_choice)
        self.scope_note = set_role(QLabel(), "muted")
        self.scope_note.setWordWrap(True)
        scope_layout.addWidget(self.scope_note)
        self.scope_choice.currentIndexChanged.connect(self._scope_note)
        self._scope_note()
        for caption, field in (("预设名称", self.name_edit), ("参考跨度（m）", self.span_edit),
                               ("净尺寸", self.net_check), ("保存范围", destination)):
            form.addRow(caption, field)
        align_form_labels(form)
        layout.addLayout(form)
        self.message = set_role(QLabel(), "warning")
        self.message.setWordWrap(True)
        self.message.hide()
        layout.addWidget(self.message)
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        order_dialog_actions(buttons, "保存预设")
        buttons.accepted.connect(self._save)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _scope_note(self):
        note = "点击“应用到当前渡槽”时保存工程预设。"
        if self.scope_choice.currentData():
            note = "点击“应用到当前渡槽”时，同时保存本工程与本机预设。"
        self.scope_note.setText(note)

    def _save(self):
        try:
            self.parentWidget().save_current_preset(
                self.name_edit.text(), self.span_edit.text(), include_net_dimensions=self.net_check.isChecked(),
                also_local=self.scope_choice.currentData())
        except (ValueError, OSError) as exc:
            self.message.setText(str(exc))
            self.message.show()
            return
        self.accept()


class ManageBodyPresetsDialog(QDialog):
    def __init__(self, owner):
        super().__init__(owner)
        self.setWindowTitle("管理槽身构造预设")
        self.resize(680, 390)
        layout = QVBoxLayout(self)
        panes = QHBoxLayout()
        self.tree = QTreeWidget()
        self.tree.setHeaderHidden(True)
        self.tree.currentItemChanged.connect(self._selected)
        panes.addWidget(self.tree, 2)
        self.detail = QPlainTextEdit()
        self.detail.setReadOnly(True)
        self.detail.setAccessibleName("预设参数摘要")
        panes.addWidget(self.detail, 3)
        layout.addLayout(panes)
        self.message = set_role(QLabel(), "warning")
        self.message.hide()
        layout.addWidget(self.message)
        self.rename_field = QLineEdit()
        self.rename_field.setPlaceholderText("输入预设新名称，按回车保存")
        self.rename_field.hide()
        self.rename_field.returnPressed.connect(self._commit_name)
        layout.addWidget(self.rename_field)
        controls = self.controls = QHBoxLayout()
        self.rename_button = QPushButton("重命名…")
        self.rename_button.clicked.connect(self._rename)
        self.delete_button = QPushButton("删除…")
        self.delete_button.clicked.connect(self._delete)
        controls.addWidget(self.rename_button)
        controls.addWidget(self.delete_button)
        controls.addStretch()
        close = QPushButton("关闭")
        close.clicked.connect(self.accept)
        controls.addWidget(close)
        layout.addLayout(controls)
        preset = self._initial_record()
        self._reload((preset["scope"], preset["preset_id"]) if preset else None)

    def _initial_record(self):
        return self.parentWidget().current_preset()

    def records(self, scope):
        return self.parentWidget().preset_catalog(scope)

    def _reload(self, preferred=None):
        self.tree.clear()
        selected = first = None
        for scope, title in PRESET_SCOPES.items():
            group = QTreeWidgetItem(self.tree, [title])
            group.setFlags(Qt.ItemIsEnabled)
            for record in self.records(scope):
                row = QTreeWidgetItem(group, [record["name"]])
                identity = (scope, record["preset_id"])
                row.setData(0, Qt.UserRole, list(identity))
                if first is None:
                    first = row
                if identity == preferred:
                    selected = row
            group.setExpanded(True)
        self.tree.setCurrentItem(selected or first)

    def _record(self):
        item = self.tree.currentItem()
        identity = item.data(0, Qt.UserRole) if item is not None else None
        if identity:
            scope, key = identity
            return next((r for r in self.records(scope) if r["preset_id"]==key),None)
        return None

    def _selected(self, *_):
        record = self._record()
        writable = bool(record and record["scope"] != "builtin")
        self.rename_button.setEnabled(writable)
        self.delete_button.setEnabled(writable)
        if not record:
            self.detail.clear()
            return
        self.rename_field.hide()
        self.detail.setPlainText(self._preview(record))

    def _preview(self, record):
        owner = self.parentWidget()
        labels = {key: widget.accessibleName() for key, widget in owner.edits.items()}
        labels.update({key: widget.text() for key, widget in owner.switches.items()})
        labels.update(TieMode="拉杆布置方式", TiePositions="各中心位置（m）")
        lines = [record["name"], f"参考跨度 {record['reference_span']:g} m", preset_summary(record), ""]
        for key, value in record["parameters"].items():
            if key in owner.switches:
                value = "是" if value else "否"
            elif key == "TieMode":
                value = ("固定根数，分别指定端距", "按间距，指定首根端距", "逐根指定中心位置",
                         "按控制间距均布", "固定根数，每格居中", "固定根数，两端等距")[int(value)]
            elif isinstance(value, (int, float)):
                value = f"{value:g}"
            if value != "":
                lines.append(f"{labels.get(key, key)}　{value}")
        return "\n".join(lines)

    def _rename(self):
        record = self._record()
        if not record or record["scope"] == "builtin":
            return
        self.rename_field.setText(record["name"])
        self.rename_field.show()
        self.rename_field.setFocus()
        self.rename_field.selectAll()

    def _commit_name(self):
        record = self._record()
        if record:
            name = self.rename_field.text().strip()
            if self._edit(record, name) and record["name"] != name:
                from .undo_feedback import offer_undo
                def restore():
                    current = next((r for r in self.records(record["scope"]) if r["preset_id"]==record["preset_id"]),None)
                    return bool(current and current["name"]==name and self._edit(current,record["name"]))
                offer_undo(self,f"已将“{record['name']}”改为“{name}”",restore)

    def _delete(self):
        record = self._record()
        if not record or record["scope"] == "builtin":
            return
        from .undo_feedback import offer_undo
        if self._edit(record, None):
            def restore():
                try:
                    self._restore_record(record)
                except (OSError,ValueError) as exc:
                    self.message.setText(str(exc))
                    self.message.show()
                    return False
                self._reload((record["scope"],record["preset_id"]))
            offer_undo(self, f"已删除预设“{record['name']}”", restore)

    def _set_record_name(self, record, name):
        self.parentWidget().edit_preset(record["scope"], record["preset_id"], new_name=name)

    def _restore_record(self, record):
        self.parentWidget().restore_preset(record)

    def _edit(self, record, name):
        try:
            self._set_record_name(record, name)
        except (OSError, ValueError) as exc:
            self.message.setText(str(exc))
            self.message.show()
            return
        self.message.hide()
        self._reload((record["scope"], record["preset_id"]))
        return True


class ManageSubstructurePresetsDialog(ManageBodyPresetsDialog):
    def __init__(self, owner):
        super().__init__(owner)
        self.setWindowTitle("管理排架与基础构造预设")
        self._saving_scope = None
        self.save_name = QPushButton("保存预设名称")
        self.save_name.hide()
        self.save_name.clicked.connect(self._commit_name)
        self.controls.insertWidget(0,self.save_name)
        for name,slot in (("另存为工程预设",lambda: self._start_save("project")),
                          ("另存为本机预设",lambda: self._start_save("local")),("应用到当前墩",self._adopt)):
            button = QPushButton(name)
            button.setEnabled(bool(owner._draft() and owner._preset_id(owner._draft())))
            button.clicked.connect(slot)
            self.controls.insertWidget(0,button)

    def _start_save(self, scope):
        from 土石方计算.services.aqueduct_substructure_presets import validate_preset
        owner = self.parentWidget()
        record = owner._resolved()
        try:
            validate_preset(record)
        except (ValueError,TypeError,KeyError) as error:
            self.message.setText(f"请先核对当前墩参数。{error}")
            self.message.show()
            return
        frame = record["frame"]
        size = (f"柱 {frame['col_width_y']:g} × {frame['col_depth_x']:g} m"
                if frame["frame_kind"] != "none" else record["foundation"].get("concrete_grade",""))
        self._saving_scope = scope
        self.detail.setPlainText(self._preview(record))
        self.rename_field.setText(f"{owner.asset.get('name') or '渡槽'} · {record['name']} · {size}")
        self.rename_field.show()
        self.save_name.show()
        self.rename_field.setFocus()
        self.rename_field.selectAll()

    def _selected(self, *_):
        self._saving_scope = None
        if hasattr(self,"save_name"):
            self.save_name.hide()
        super()._selected()

    def _rename(self):
        self._saving_scope = None
        self.save_name.hide()
        super()._rename()

    def _commit_name(self):
        scope = getattr(self,"_saving_scope",None)
        if not scope:
            return super()._commit_name()
        try:
            key = self.parentWidget().save_pier_preset(scope,self.rename_field.text())
        except (ValueError, KeyError, OSError) as error:
            self.message.setText(str(error))
            self.message.show()
            self.rename_field.setFocus()
            return
        self._reload((scope,key))
        self.message.setText("预设已暂存，点击“应用到当前渡槽”后保存。")
        self.message.show()

    def _initial_record(self):
        return None

    def records(self, scope):
        from 土石方计算.services.aqueduct_substructure_presets import builtin_presets
        items = (builtin_presets() if scope=="builtin" else self.parentWidget()._cfg["custom_presets"]
                 if scope=="project" else self.parentWidget()._local_records)
        return [dict(row,scope=scope) for row in items.values()]

    def _preview(self, record):
        from .aqueduct_substructure_dialog import _NAMES
        lines = [record["name"],record.get("source","")]
        for group in ("frame","foundation"):
            for key,val in record[group].items():
                if key=="tiers":
                    for i,tier in enumerate(val,1):
                        lines.append(f"第{i}阶基础横宽 × 顺长 × 厚  {tier['width_y']:g} × {tier['length_x']:g} × {tier['thickness']:g} m")
                elif key in _NAMES:
                    label = {("foundation","cap_width_y"):"承台横宽",("frame","concrete_grade"):"排架混凝土等级",
                             ("foundation","concrete_grade"):"基础混凝土等级"}.get((group,key),_NAMES[key])
                    lines.append(f"{label}  {('启用' if val else '关闭') if isinstance(val,bool) else val}")
        return "\n".join(lines)

    def _adopt(self):
        record = self._record()
        if not record:
            return
        owner = self.parentWidget()
        if record["scope"]=="builtin":
            owner._checkpoint()
            for row in owner._targets():
                owner._set_row_type(row,record["preset_id"])
            owner.preview()
        else:
            owner._adopt_custom({k:v for k,v in record.items() if k!="scope"})
        self.accept()

    def _set_record_name(self, record, name):
        from 土石方计算.services.aqueduct_substructure_presets import save_custom_preset
        owner = self.parentWidget()
        key = record["preset_id"]
        if name is not None and not name.strip():
            raise ValueError("请填写预设名称")
        if record["scope"]=="local":
            if name is None:
                owner._local_records.pop(key,None)
            else:
                owner._local_records = save_custom_preset(owner._local_records,dict(owner._local_records[key],name=name))
        elif name is None:
            owner._delete_project_preset(key)
        else:
            self._restore_record(dict(record,name=name.strip()))

    def _restore_record(self, record):
        from 土石方计算.services.aqueduct_substructure_presets import save_custom_preset
        payload = {k:v for k,v in record.items() if k!="scope"}
        if record["scope"]=="local":
            owner = self.parentWidget()
            owner._local_records = save_custom_preset(owner._local_records,payload)
        else:
            owner = self.parentWidget()
            owner._cfg["custom_presets"] = save_custom_preset(owner._cfg["custom_presets"],payload)
            owner._cfg.get("preset_snapshots",{}).pop(record["preset_id"],None)
            owner._refresh_choices()
            owner.preview()

class SaveSubstructurePresetDialog(QDialog):
    def __init__(self, editor):
        super().__init__(editor)
        self.setWindowTitle("将当前下部构造存为预设")
        form = QFormLayout(self)
        name = QLineEdit()
        scope = QComboBox()
        scope.addItem("本工程", "project")
        scope.addItem("本机", "local")
        form.addRow("预设名称", name)
        form.addRow("保存位置", scope)
        note = QLabel("点击排架编辑器的“应用修改”时保存预设。")
        form.addRow(note)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        order_dialog_actions(buttons, "确定（暂存）")
        form.addRow(buttons)
        buttons.button(QDialogButtonBox.Ok).setEnabled(False)
        name.textChanged.connect(lambda value: buttons.button(QDialogButtonBox.Ok).setEnabled(bool(value.strip())))
        def save():
            try:
                editor.save_pier_preset(scope.currentData(), name.text())
            except ValueError as error:
                note.setText(str(error))
                return
            self.accept()
        buttons.accepted.connect(save)
        buttons.rejected.connect(self.reject)
