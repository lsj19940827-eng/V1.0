"""Edit the excavation diameter and radial clearance of a trenchless span."""
from __future__ import annotations

from collections import Counter

from PySide6.QtCore import QPointF, QRectF, QSignalBlocker, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QComboBox, QFormLayout, QFrame, QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout, QWidget

from .pipe_section_form import section_label, watch_nominal_mm
from .theme import set_role, set_state

from 土石方计算.services.contracts import finite_number
from 土石方计算.services.earthwork_scope import (
    TRENCHLESS_RADIAL_CLEARANCE_M, _bore_length, trenchless_bore_values, trenchless_edit_key,
)
from 土石方计算.services.section_scheme_bindings import parse_station


_LENGTH_BASIS = {
    "design_profile_spatial": "设计纵断面空间长度",
    "plan_chainage": "平面桩号差",
}
_KEY_FIELDS = ("route_id", "source_identity", "construction_method", "station_start", "station_end")


def _label():
    label = QLabel()
    label.setTextFormat(Qt.PlainText)
    label.setWordWrap(True)
    return label


def _number_text(value):
    return f"{value:.12g}" if value is not None else ""


class BoreSketch(QWidget):
    def __init__(self):
        super().__init__()
        self.setMinimumSize(184, 162)
        self.setAccessibleName("非开挖圆孔施工断面")
        self.values = None, None

    def set_dimensions(self, nominal, bore):
        self.values = nominal, bore
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.fillRect(self.rect(), QColor("#F4F8FA"))
        nominal, bore = self.values
        if not bore:
            painter.drawText(self.rect(), Qt.AlignCenter, "填写尺寸后预览圆孔")
            return
        radius = min(self.width() * .31, (self.height() - 54) / 2)
        centre = QPointF(self.width() / 2, 9 + radius)
        painter.setPen(QPen(QColor("#92683E"), 2))
        painter.setBrush(QColor("#F1DFB9"))
        painter.drawEllipse(centre, radius, radius)
        if nominal and nominal <= bore:
            pipe = radius * nominal / bore
            painter.setPen(QPen(QColor("#23608A"), 2))
            painter.setBrush(QColor("#E4F2FB"))
            painter.drawEllipse(centre, pipe, pipe)
            painter.drawText(QRectF(0, centre.y()-10, self.width(), 20), Qt.AlignCenter, f"DN {nominal*1000:g}")
            painter.drawLine(centre + QPointF(pipe, 0), centre + QPointF(radius, 0))
        label = f"开挖洞径 Ø{bore:.2f} m"
        if nominal and nominal <= bore:
            label += f"\n单侧预留 {(bore-nominal)/2:g} m"
        painter.setPen(QColor("#263747"))
        painter.drawText(QRectF(0, centre.y()+radius+3, self.width(), 41), Qt.AlignCenter, label)


class TrenchlessSectionCard(QFrame):
    save_requested = Signal(object, object, object, object, object)
    source_requested = Signal()
    draft_changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._drafts = {}
        self._section_rows = ()
        self._keys = ()
        self._excluded = False
        self._row = None
        self._key = None
        self._override_text = None
        self._clearance_text = ""
        self._nominal_text = ""
        self._station_texts = ("", "")
        self._profile_available = False
        self._incomplete_sources = {}
        self._parameters = None
        self.setObjectName("trenchlessSectionCard")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 11, 18, 11)
        layout.setSpacing(8)
        self.span_selector = QWidget()
        span_form = QFormLayout(self.span_selector)
        span_form.setContentsMargins(0, 0, 0, 0)
        span_form.setRowWrapPolicy(QFormLayout.WrapLongRows)
        span_form.setHorizontalSpacing(24)
        self.span_choice = QComboBox()
        self.span_choice.currentIndexChanged.connect(self._load_span)
        span_form.addRow("计量区段", self.span_choice)
        self.span_selector.hide()
        layout.addWidget(self.span_selector)

        self.form = QFormLayout()
        self.form.setRowWrapPolicy(QFormLayout.WrapLongRows)
        self.form.setHorizontalSpacing(24)
        self.form.addRow(section_label("管体尺寸（mm）"))
        self.nominal_diameter = QLineEdit()
        self.nominal_diameter.setMaximumWidth(180)
        self.nominal_diameter.textEdited.connect(self._nominal_edited)
        self.form.addRow("公称直径 DN（mm）", self.nominal_diameter)
        self.form.addRow(watch_nominal_mm(self.nominal_diameter))
        self.nominal_source = _label()
        self.form.addRow("尺寸来源", self.nominal_source)
        self.form.addRow(section_label("圆孔开挖参数"))
        self.clearance_edit = QLineEdit()
        self.clearance_edit.setMaximumWidth(180)
        self.clearance_edit.setToolTip("修改开挖直径时按公称直径反算单侧预留。修改单侧预留时按公式更新开挖直径。")
        self.clearance_edit.textEdited.connect(self._clearance_edited)
        self.form.addRow("单侧预留（m）", self.clearance_edit)
        self.form.addRow(QLabel("开挖洞径 = 公称直径 DN + 2 × 单侧预留（均按 m 换算）"))
        self.diameter_edit = QLineEdit()
        self.diameter_edit.setMaximumWidth(180)
        self.diameter_edit.textEdited.connect(self._diameter_edited)
        self.form.addRow("开挖直径（m）", self.diameter_edit)
        self.station_edits = []
        for title in ("起点桩号", "终点桩号"):
            edit = QLineEdit()
            edit.setMaximumWidth(180)
            edit.textEdited.connect(self._stations_edited)
            self.form.addRow(title, edit)
            self.station_edits.append(edit)
        self.length = _label()
        self.volume = _label()
        self.form.addRow("计量长度", self.length)
        self.form.addRow("计量结果", self.volume)
        pair = QHBoxLayout()
        self.sketch = BoreSketch()
        pair.addWidget(self.sketch, 3)
        pair.addLayout(self.form, 2)
        layout.addLayout(pair)
        self.profile_button = QPushButton("设置本管道纵断面来源")
        self.profile_button.clicked.connect(self.source_requested)
        layout.insertWidget(0, self.profile_button, 0, Qt.AlignRight)

        self.error = _label()
        self.error.setStyleSheet("color:#A32632;")
        self.error.hide()
        layout.addWidget(self.error)
        self.actions = QWidget()
        buttons = QHBoxLayout(self.actions)
        buttons.setContentsMargins(0, 0, 0, 0)
        self.restore_button = QPushButton("恢复自动直径")
        self.restore_button.clicked.connect(self._restore_auto)
        self.cancel_button = QPushButton("放弃修改")
        self.cancel_button.clicked.connect(self._cancel)
        self.save_button = QPushButton("应用修改")
        set_role(self.save_button, "primary")
        self.save_button.clicked.connect(self._save)
        buttons.addWidget(self.restore_button)
        buttons.addStretch(1)
        set_role(self.cancel_button, "ghostDanger")
        buttons.addWidget(self.cancel_button)
        buttons.addSpacing(16)
        buttons.addWidget(self.save_button)
        layout.addWidget(self.actions)
        self._load_span()

    def set_section(self, section_rows, *, excluded, profile_available=False, incomplete_sources=None):
        selected = self._key
        self._section_rows = tuple(section_rows)
        self._excluded = excluded
        self._profile_available = profile_available
        self._incomplete_sources = incomplete_sources or {}
        keys = [trenchless_edit_key(row, allow_incomplete=True) if row.get("editable", True) else None
                for _, row in self._section_rows]
        counts = Counter(keys)
        self._keys = tuple(key if not excluded and counts[key] == 1 else None for key in keys)
        index = self._keys.index(selected) if selected is not None and selected in self._keys else 0
        with QSignalBlocker(self.span_choice):
            self.span_choice.clear()
            for span, _ in self._section_rows:
                self.span_choice.addItem(span)
            self.span_choice.setCurrentIndex(index)
        self.span_selector.setVisible(len(self._section_rows) > 1)
        self._load_span()

    def _saved_texts(self):
        row = self._row or {}
        override = row.get("bore_diameter_override_m")
        clearance = row.get("radial_clearance_m", TRENCHLESS_RADIAL_CLEARANCE_M)
        nominal = row.get("pipe_diameter_m")
        return (_number_text(override) if override is not None else None, _number_text(clearance),
                _number_text(1000 * nominal) if nominal else "",
                tuple(_number_text(row.get(name)) for name in ("station_start", "station_end")))

    def _load_span(self, *_):
        index = self.span_choice.currentIndex()
        self._row = self._section_rows[index][1] if index >= 0 else None
        self._key = self._keys[index] if index >= 0 else None
        row = self._row or {}
        editable = self._key is not None
        self.diameter_edit.setReadOnly(not editable)
        self.clearance_edit.setReadOnly(not editable)
        self.actions.setVisible(editable)
        saved = self._saved_texts()
        draft = self._drafts.get(self._key, saved)
        self._override_text, self._clearance_text = draft[:2]
        self._nominal_text = draft[2] if draft[2] is not None else saved[2]
        self._station_texts = draft[3] if draft[3] is not None else saved[3]
        self.nominal_diameter.setReadOnly(not editable)
        self.nominal_diameter.setText(self._nominal_text)
        self._editable_stations = self._row is not None and (row.get("length_m") is None or "source_station_range" in row)
        for edit, text in zip(self.station_edits, self._station_texts):
            edit.setText(text)
            edit.setReadOnly(not editable)
            self.form.setRowVisible(edit, self._editable_stations)
        self.nominal_diameter.setPlaceholderText("待补公称直径" if self._row else "—")
        self.clearance_edit.setText(self._clearance_text if self._row else "")
        self.clearance_edit.setPlaceholderText("—")
        self.diameter_edit.setText(_number_text(row.get("bore_diameter_m")))
        self.diameter_edit.setPlaceholderText("待补公称直径" if self._row else "—")
        length = row.get("length_m")
        basis = _LENGTH_BASIS.get(row.get("length_basis"), "")
        self.length.setText(f"{length:.3f} m · {basis}" if length is not None else "待核起止桩号" if self._row else "—")
        self.length.setToolTip(basis)
        self.profile_button.setVisible(self._profile_available)
        self.profile_button.setText("返回管线纵断面" if row.get("length_basis") == "design_profile_spatial" else "设置本管道纵断面来源")
        self._preview()

    def _diameter_edited(self, text):
        self._override_text = text
        self._remember()

    def _nominal_edited(self, text):
        self._nominal_text = text
        self._remember()

    def _stations_edited(self, *_):
        self._station_texts = tuple(edit.text() for edit in self.station_edits)
        self._remember()

    def _clearance_edited(self, text):
        self._override_text = None
        self._clearance_text = text
        self._remember()

    def _restore_auto(self):
        self._clearance_text = self.clearance_edit.text() or self._clearance_text
        self._override_text = None
        self._remember()

    def _remember(self):
        if self._key is None:
            return
        draft = self._override_text, self._clearance_text, self._nominal_text, self._station_texts
        previous = self._drafts.get(self._key)
        if draft == self._saved_texts():
            self._drafts.pop(self._key, None)
        else:
            self._drafts[self._key] = draft
        self._preview()
        if previous != self._drafts.get(self._key):
            self.draft_changed.emit()

    def _automatic_clearance(self):
        clearance = finite_number(self._clearance_text, "单侧预留")
        if clearance < 0:
            raise ValueError("单侧预留不能小于 0 m。")
        return clearance

    def _preview(self):
        row = self._row or {}
        volume = row.get("trenchless_excavation_volume")
        self._parameters = None
        error = ""
        diameter, nominal = row.get("bore_diameter_m"), row.get("pipe_diameter_m")
        nominal_manual = row.get("nominal_override_m") is not None
        if self._key is not None:
            manual = self._override_text is not None
            clearance_text = "" if manual else self._clearance_text
            try:
                source_dn = row.get("source_nominal_diameter_m", nominal)
                nominal = finite_number(self._nominal_text, "公称直径（mm）") / 1000 if self._nominal_text.strip() else source_dn
                if nominal is not None and nominal <= 0:
                    raise ValueError("公称直径须大于 0 mm。")
                nominal_manual = nominal != source_dn
                length = row.get("length_m")
                span = None
                if self._editable_stations:
                    self.length.setText("待核起止桩号")
                    self.length.setToolTip("")
                    span = tuple(parse_station(value) for value in self._station_texts)
                    if span[1] <= span[0]:
                        raise ValueError("终点桩号须大于起点桩号。")
                    length, basis = _bore_length(self._incomplete_sources.get(self._key, {}), *span)
                    self.length.setText(f"{length:.3f} m · {_LENGTH_BASIS[basis]}")
                    self.length.setToolTip(_LENGTH_BASIS[basis])
                    self.profile_button.setVisible(self._profile_available)
                    self.profile_button.setText("返回管线纵断面" if basis == "design_profile_spatial" else "设置本管道纵断面来源")
                override = finite_number(self._override_text, "开挖直径") if manual else None
                if manual and nominal is not None:
                    if override < nominal:
                        error = f"开挖直径不能小于公称直径 {_number_text(nominal * 1000)} mm。"
                        if self._key in self._drafts:
                            raise ValueError(error)
                    else:
                        clearance_text = _number_text((override - nominal) / 2)
                try:
                    clearance = self._automatic_clearance()
                except ValueError:
                    if not manual:
                        raise
                    clearance = row.get("radial_clearance_m", TRENCHLESS_RADIAL_CLEARANCE_M)
                diameter, _, volume = trenchless_bore_values(nominal, length, clearance, override)
                self._parameters = override, clearance, nominal if nominal_manual else None, span
            except ValueError as exc:
                diameter = volume = None
                error = str(exc)
            text = self._override_text if self._override_text is not None else _number_text(diameter)
            if text != self.diameter_edit.text():
                self.diameter_edit.setText(text)
            if clearance_text != self.clearance_edit.text():
                self.clearance_edit.setText(clearance_text)
            self.diameter_edit.setPlaceholderText("待补公称直径" if not manual and nominal is None else "—")
            self.clearance_edit.setPlaceholderText("待补公称直径" if manual and nominal is None else "—")
        self.nominal_source.setText("手工补录" if nominal_manual else
                                   row.get("nominal_source_label", "工程设计资料") if nominal else "待补公称直径")
        self.sketch.set_dimensions(nominal, diameter)
        saved = self._saved_texts()
        for edit, value, baseline in zip(
                (self.diameter_edit, self.clearance_edit, self.nominal_diameter, *self.station_edits),
                (self._override_text, self._clearance_text, self._nominal_text, *self._station_texts),
                (*saved[:3], *saved[3])):
            set_state(edit, "ewDirty", self._key in self._drafts and value != baseline)
        self.error.setText(error)
        self.error.setVisible(bool(self.error.text()))
        if volume is not None:
            result = f"{volume:.3f} m³"
        elif self._excluded:
            result = "本次不计"
        else:
            result = "待计量" if self._row else "待补施工资料"
        self.volume.setText(result)
        dirty = self._key in self._drafts
        self.restore_button.setEnabled(self._override_text is not None)
        self.restore_button.setVisible(self._override_text is not None)
        self.cancel_button.setEnabled(dirty)
        self.cancel_button.setVisible(dirty)
        self.save_button.setEnabled(dirty and self._parameters is not None)

    def _save(self):
        if self._key in self._drafts and self._parameters is not None:
            self.save_requested.emit(self._key, *self._parameters)

    def _cancel(self):
        self.accept_edit(self._key)

    def accept_edit(self, key):
        if self._drafts.pop(key, None) is not None:
            if key == self._key:
                self._load_span()
            self.draft_changed.emit()

    def first_unapplied_edit(self):
        if self._key in self._drafts:
            return self._key
        return next(iter(self._drafts), None)

    def select_edit(self, key):
        if key is None or key not in self._keys:
            return False
        self.span_choice.setCurrentIndex(self._keys.index(key))
        return True

    def retain_drafts(self, valid_keys):
        removed = self._drafts.keys() - valid_keys
        for key in removed:
            del self._drafts[key]
        if self._key in removed:
            self._load_span()

    def export_drafts(self):
        return [{"key": list(key), "diameter_override": override, "clearance": clearance,
                 "nominal_mm": nominal, "stations": stations}
                for key, (override, clearance, nominal, stations) in self._drafts.items()]

    def restore_drafts(self, state):
        self._drafts.clear()
        for item in state if isinstance(state, (list, tuple)) else ():
            if not isinstance(item, dict):
                continue
            raw_key, override, clearance = item.get("key"), item.get("diameter_override"), item.get("clearance")
            if (isinstance(raw_key, (list, tuple)) and len(raw_key) == len(_KEY_FIELDS)
                    and isinstance(clearance, str) and (override is None or isinstance(override, str))):
                key = trenchless_edit_key(dict(zip(_KEY_FIELDS, raw_key)), allow_incomplete=True)
                if key is not None:
                    nominal, stations = item.get("nominal_mm"), item.get("stations")
                    self._drafts[key] = (override, clearance, nominal if isinstance(nominal, str) else None,
                        tuple(stations) if isinstance(stations, (list, tuple)) and len(stations) == 2
                        and all(isinstance(value, str) for value in stations) else None)
        self._load_span()

    def reset_context(self):
        self._drafts.clear()
        self.set_section((), excluded=False)
