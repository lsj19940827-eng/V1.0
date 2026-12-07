"""Engineering section board: source fidelity, guided ranges and isolated edits."""
from __future__ import annotations

import copy
import json
import math
from pathlib import Path

from PySide6.QtCore import QEvent, Qt, QTimer, QElapsedTimer, Signal
from PySide6.QtGui import QColor, QIcon, QKeySequence, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QDialog, QDialogButtonBox, QHBoxLayout,
    QComboBox, QHeaderView, QLabel, QLineEdit, QListWidget, QPlainTextEdit, QScrollArea,
    QSplitter, QStackedWidget, QTabBar, QTabWidget, QTableView, QVBoxLayout, QWidget, QPushButton,
    QFormLayout, QCheckBox, QGroupBox, QToolButton, QTableWidget, QTableWidgetItem, QCompleter, QSizePolicy, QStyle)

from app_渠系计算前端.task_runner import TaskRunner
from .theme import set_role, set_state
from .aqueduct_scope import AQUEDUCT_TYPES, AqueductScopePanel
from .section_scheme_view import SectionSchemeView, DrawingPreview
from .parameter_section_view import ParameterSectionView, supports_parameter_section

from 土石方计算.services.engineering_drawings import (
    catalog_path, list_drawings,
)
from 土石方计算.services.section_scheme_catalog import is_selectable_section_scheme
from 土石方计算.services.topsoil_quantities import (
    DEFAULT_TOPSOIL_STRIPPING_THICKNESS_M, TOPSOIL_STRIPPING_THICKNESS_KEY, topsoil_stripping_applicable,
)

_SAVED_SECTION_MESSAGE = "本段沿用工程已保存的构造参数。选择型号可预览新的断面。"


def _unavailable_adopted_scheme(part):
    binding = (part or {}).get("section_scheme_binding") or {}
    saved = binding.get("scheme_snapshot")
    identity = binding.get("scheme_id") or (part or {}).get("section_scheme_id")
    if not saved and not identity:
        return False
    return not is_selectable_section_scheme(saved or {"scheme_id": identity}, part.get("section_type"))


def _display(value):
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False, indent=2)


from .construction_editor_layout import ConstructionEditorLayout
from .construction_parameter_form import (
    ConstructionParameterForm,
    _BodyDrawingArea, _BodyFrameAlignment, _ORDINARY_BODY_FIELDS, _body_config, _body_summary,
    _field_label, _get_path, _net_field, _required_paths, edit_discrete_components, edit_section_profile,
)


from .aqueduct_workspace_controller import AqueductWorkspaceController


class ConstructionSectionWorkspace(AqueductWorkspaceController, ConstructionParameterForm, ConstructionEditorLayout, QWidget):
    """Isolated drafts, with explicit adoption for dialog and embedded use."""

    inputs_applied = Signal(object)
    draft_changed = Signal()
    request_calculation = Signal()
    terrain_requested = Signal()
    pipe_special_requested = Signal(str, str)

    def __init__(self, parent=None, *, inputs=None, preview_callback=None, library_path=None, terrain=None,
                 prepare_defaults=True):
        super().__init__(parent)
        self.setAttribute(Qt.WA_StyledBackground)
        self.setWindowFlags(Qt.Widget)
        set_role(self, "embeddedEditor")
        self.setAccessibleName("施工断面工作区")
        self.library_path = Path(library_path or catalog_path())
        self.scheme_path = self.library_path.with_name("section_schemes.json")
        self.updated_inputs = copy.deepcopy(inputs or {"networks": []})
        self.has_changes = False
        self._preview_callback = preview_callback
        self._terrain = terrain
        self._overrides = {}
        self._parameter_edits = {}
        self._parameter_baseline = {}
        self._replacement_rows = {}
        self._parameter_actions = {}
        self._inspection_mode = False
        self._inline_parameters = False
        self._special_range_view = False
        self._terrain_basis_cache = None
        self.quantity_result = lambda: None
        self.navigate_with_draft = None
        self._explicit_scheme = False
        self._editing_defaults_ready = False
        self.default_report = {"changed": False, "errors": []}
        self._preview_candidate = False
        self._building = False
        self._suppress_draft_changed = True
        self._closed = False
        self._epoch = 0
        self._record = None
        self._report = None
        self._preview_pending = False
        self._component_navigation_epoch = None
        self._groups = []
        self.schemes = []
        self.drawings = []
        self._visible_schemes = []
        self._active_asset_identity = None
        self.runner = TaskRunner(self)
        self.runner.running_changed.connect(self._runner_changed)
        self._debounce = QTimer(self)
        self._debounce.setSingleShot(True)
        self._debounce.setInterval(320)
        self._debounce.timeout.connect(self._start_preview)
        self._clock = QElapsedTimer()
        self._progress_timer = QTimer(self)
        self._progress_timer.setInterval(1000)
        self._progress_timer.timeout.connect(self._update_elapsed)
        self._build_ui()
        try:
            from 土石方计算.services.section_scheme_catalog import load_section_schemes
            self.schemes = load_section_schemes(self.scheme_path)
            self.drawings = list_drawings(self.library_path)
        except (ImportError, ValueError, OSError) as error:
            self.library_status.setText("断面目录未就绪：" + str(error))
        if prepare_defaults:
            self._prepare_editing_defaults()
        self._refresh_assets()
        self._suppress_draft_changed = False

    def _prepare_editing_defaults(self):
        from 土石方计算.services.default_section_schemes import ensure_default_section_schemes

        self.updated_inputs, self.default_report = ensure_default_section_schemes(self.updated_inputs, self.schemes)
        self._editing_defaults_ready = True
        if self.default_report["changed"]:
            self.has_changes = True
            self.notice.setText("未指定地段采用一般埋管断面。应用修改后，重新算量生成新成果。")

    def _notify_draft_changed(self):
        if not self._building and not self._suppress_draft_changed and not self._closed:
            self.draft_changed.emit()

    def set_preview_context(self, callback, terrain):
        """Replace external preview resources without rebuilding the draft form."""
        self._preview_callback = callback
        self._terrain = terrain
        self._terrain_basis_cache = None
        self._update_aqueduct_component_ui()
        self._record = None
        self._schedule_preview()

    def export_workspace_state(self):
        """Serialize the editing surface separately from adopted project inputs."""
        group = self._asset() or {}
        checked = []
        for row in range(self.ranges_table.rowCount()):
            item = self.ranges_table.item(row, 0)
            if item and item.checkState() == Qt.Checked:
                part = item.data(Qt.UserRole)
                checked.append([part.get("asset_id"), part.get("station_start"), part.get("station_end")])
        state = {
            "version": 1,
            "pipe_dimension_unit": "mm",
            "route_id": group.get("route_id"), "group_id": group.get("asset_id"),
            "part_id": self.selected_asset_id(),
            "structure_group": self.structure_choice.currentText(),
            "scheme_id": (self._scheme() or {}).get("scheme_id"),
            "station_text": self.station_edit.text(), "side": self.side_choice.currentData(),
            "start_text": self.start_edit.text(), "end_text": self.end_edit.text(),
            "batch": self.batch_check.isChecked(), "checked_ranges": checked,
            "overrides": copy.deepcopy(self._overrides),
            "parameter_text": {path: edit.text() for path, edit in self._parameter_edits.items()
                               if path not in self._replacement_rows
                               or self._replacement_rows[path].source_record()["user_override"]},
            "parameter_baseline": copy.deepcopy(self._parameter_baseline),
            "net_override": self.net_override.isChecked(), "source_review": self.source_review.isChecked(),
            "aqueduct_component": self._aqueduct_component_kind(), "view_mode": self.view_mode.currentData(),
            "preview_candidate": self._preview_candidate,
            "explicit_scheme": self._explicit_scheme,
            "special_range_view": self._special_range_view,
            "pending_draft": self.has_pending_draft(),
            "parameters_open": True,
            "ranges_open": True,
            "special_materials_workspace": self.materials_widget.export_draft(),
            "aqueduct_waterstop_drafts": self.scope_panel.export_draft(group) if hasattr(self, "scope_panel") else {},
        }
        return json.loads(json.dumps(state, ensure_ascii=False, allow_nan=False))

    def restore_workspace_state(self, state):
        """Restore raw draft text without adopting it or invalidating results."""
        previous = self._suppress_draft_changed
        self._suppress_draft_changed = True
        try:
            return self._restore_workspace_state(state)
        finally:
            self._suppress_draft_changed = previous

    def _restore_workspace_state(self, state):
        if not isinstance(state, dict) or state.get("version") != 1 or self._closed:
            return False
        group_index = next((index for index, group in enumerate(self._groups)
            if (group["route_id"], group["asset_id"]) == (state.get("route_id"), state.get("group_id"))), None)
        if group_index is None:
            return False
        group = self._groups[group_index]
        if state.get("part_id") not in {part.get("asset_id") for part in group.get("parts", [])}:
            return False
        scheme = next((item for item in self.schemes if item.get("scheme_id") == state.get("scheme_id")
                       and item.get("structure_group", "其他结构") == state.get("structure_group")), None)
        explicit_scheme = bool(state.get("explicit_scheme", state.get("preview_candidate")))
        if (not self._inline_parameters or explicit_scheme) and not is_selectable_section_scheme(scheme, group.get("section_type")):
            return False
        texts = state.get("parameter_text")
        baseline = state.get("parameter_baseline")
        checked = state.get("checked_ranges")
        if (not isinstance(texts, dict) or not all(isinstance(key, str) and isinstance(value, str)
                for key, value in texts.items()) or not isinstance(baseline, dict)
                or not all(value is None or isinstance(value, (int, float)) for value in baseline.values())
                or not isinstance(state.get("overrides"), dict) or not isinstance(checked, list)
                or not all(isinstance(row, list) and len(row) == 3 for row in checked)
                or not all(isinstance(state.get(key), str) for key in ("station_text", "start_text", "end_text"))
                or state.get("side") not in {"left", "right"}
                or state.get("view_mode") not in {"current", "source", "model"}
                or state.get("aqueduct_component") not in {"body", "columns", "foundation", "scope"}):
            return False
        known_ranges = [[part.get("asset_id"), part.get("station_start"), part.get("station_end")]
                        for part in group.get("parts", [])]
        if any(row not in known_ranges for row in checked):
            return False
        try:
            state = json.loads(json.dumps(state, ensure_ascii=False, allow_nan=False))
        except (TypeError, ValueError):
            return False

        self._debounce.stop()
        self.runner.invalidate()
        self._record = None
        # This is intentional restoration, so bypass navigation's draft guard.
        self._active_asset_identity = group["route_id"], group["asset_id"]
        self._building = True
        self.asset_choice.setCurrentIndex(group_index)
        self._building = False
        self._asset_changed()
        self._building = True
        self.station_edit.setText(state["station_text"])
        self.side_choice.setCurrentIndex(self.side_choice.findData(state["side"]))
        self.start_edit.setText(state["start_text"])
        self.end_edit.setText(state["end_text"])
        self.batch_check.setChecked(bool(state.get("batch")))
        self.structure_choice.setCurrentIndex(self.structure_choice.findText(state["structure_group"]))
        self._building = False
        self._structure_changed(user_change=False)
        self._building = True
        self.scheme_list.setCurrentRow(next((index for index, item in enumerate(self._visible_schemes)
                                            if item.get("scheme_id") == state["scheme_id"]), -1))
        for row in range(self.ranges_table.rowCount()):
            item = self.ranges_table.item(row, 0)
            part = item.data(Qt.UserRole)
            identity = [part.get("asset_id"), part.get("station_start"), part.get("station_end")]
            item.setCheckState(Qt.Checked if identity in checked else Qt.Unchecked)
        self._overrides = copy.deepcopy(state["overrides"])
        self._preview_candidate = bool(state.get("preview_candidate"))
        self._explicit_scheme = explicit_scheme
        bounds = self._format(group["station_start"]), self._format(group["station_end"])
        self._special_range_view = state.get("special_range_view", (state["start_text"], state["end_text"]) != bounds)
        self._update_source_review()
        self._load_parameters(extra_fields=state["parameter_baseline"])
        self._building = True
        for path, text in state["parameter_text"].items():
            if path in self._parameter_edits:
                # Earlier drafts serialized the displayed dimensions as plain text too.
                if path in self._replacement_rows and path not in state["overrides"]:
                    old = baseline.get(path)
                    if text == ("" if old is None else f"{old:g}"):
                        continue
                if state.get("pipe_dimension_unit", "m") == "m" and self._parameter_scale(path) == 1000:
                    try:
                        text = self._parameter_text(path, float(text))
                    except ValueError:
                        pass
                self._parameter_edits[path].setText(text)
        for control in self._shared_dimensions:
            control.refresh_from_fields()
        self._parameter_baseline.update({path: value for path, value in baseline.items() if path in self._parameter_edits})
        self.net_override.setChecked(bool(state.get("net_override")))
        blocked = self.source_review.blockSignals(True)
        self.source_review.setChecked(bool(state.get("source_review")))
        self.source_review.blockSignals(blocked)
        component = state["aqueduct_component"]
        if getattr(self, "_workbench_navigation", False) and group.get("section_type") in AQUEDUCT_TYPES:
            self._special_range_view = False
            if component == "foundation":
                component = "columns"
        self.aqueduct_component_choice.setCurrentIndex(self.aqueduct_component_choice.findData(component))
        self.view_mode.setCurrentIndex(self.view_mode.findData(state["view_mode"]))
        self.parameters_toggle.setChecked(bool(state.get("parameters_open")))
        self._building = False
        self._net_mode_changed(self.net_override.isChecked())
        self.description.setText(str((scheme or {}).get("description") or "")[:220])
        self.description.setToolTip(str((scheme or {}).get("description") or ""))
        self._update_aqueduct_component_ui()
        if hasattr(self, "scope_panel"):
            self.scope_panel.restore_draft(group, state.get("aqueduct_waterstop_drafts") or {})
        if state.get("special_materials_workspace"):
            self.materials_widget.restore_draft(state["special_materials_workspace"])
        self._update_impact()
        self.notice.setStyleSheet("")
        self.notice.setText("已恢复未应用的修改，请核对后应用到指定范围。" if self.has_pending_draft()
                            else "已恢复断面工作区的查看位置与范围。")
        self._schedule_preview()
        self._component_navigation_epoch = self._epoch if self._aqueduct_component_kind() != "body" else None
        return True

    def selected_asset_id(self):
        return (self._current_part() or self._asset() or {}).get("asset_id")

    def selected_route_id(self):
        return (self._asset() or {}).get("route_id") or ""

    def select_asset(self, asset_id, *, route_id=None, drafts=None):
        """Select a root or split-part identity; retain any unapplied draft."""
        target = str(asset_id)
        for index, group in enumerate(self._groups):
            if route_id is not None and str(group["route_id"]) != str(route_id):
                continue
            part_row = next((row for row, part in enumerate(group.get("parts", []))
                             if target == str(part.get("asset_id"))), None)
            if target == str(group["asset_id"]) or part_row is not None:
                split_part = part_row is not None and target != str(group["asset_id"])
                same_group = index == self.asset_choice.currentIndex()
                target_key = group["route_id"], target if split_part else group["asset_id"]
                if drafts is not None:
                    current = self._remember_object_draft(drafts)
                    if target_key in drafts:
                        if current == target_key and self.has_pending_draft():
                            drafts.pop(current, None)
                            return True
                        if self.restore_workspace_state(drafts[target_key]):
                            drafts.pop(target_key)
                            return True
                    if same_group and not split_part:
                        drafts.pop(current, None)
                        return True
                elif self.has_pending_draft():
                    if same_group and not split_part:
                        return True
                    self._show_pending_draft()
                    return False
                self._switching_saved_draft = drafts is not None
                try:
                    self.asset_choice.setCurrentIndex(index)
                finally:
                    self._switching_saved_draft = False
                if split_part:
                    self._select_range(part_row)
                return True
        return False

    def _remember_object_draft(self, drafts):
        if not self.has_pending_draft():
            return None
        state = self.export_workspace_state()
        part = getattr(self, "_parameter_owner", None)
        if part and part[0] == state["route_id"] and part[1] == state["group_id"]:
            state["part_id"] = part[2]
            # The station editor may already contain the destination station.
            if self.selected_asset_id() != part[2]:
                state["station_text"] = part[3]
        key = state["route_id"], state["part_id"] or state["group_id"]
        drafts[key] = state
        return key

    def set_inspection_mode(self, inspect):
        """Show the current section and adopted values before exposing editors."""
        if inspect and self.has_pending_draft():
            self._show_pending_draft()
            return
        if not inspect and not self._editing_defaults_ready and not self._inline_parameters:
            # Section queries already apply defaults to the selected object in
            # their worker. Prepare the full editing model only on entry to edit.
            group = self._asset()
            identity = (group["route_id"], group["asset_id"]) if group else None
            part_id = self.selected_asset_id()
            station = self.station_edit.text()
            self._prepare_editing_defaults()
            self._refresh_assets(identity)
            if part_id:
                self.select_asset(part_id, route_id=identity[0] if identity else None)
            self.station_edit.setText(station)
            self._station_changed()
        self._inspection_mode = bool(inspect)
        if inspect:
            if self._aqueduct_component_kind() != "body":
                self.aqueduct_component_choice.setCurrentIndex(0)
            self.view_mode.setCurrentIndex(0)
        self._update_aqueduct_component_ui()

    def open_inline_parameters(self):
        if self._inline_parameters:
            return
        self._inline_parameters = True
        self._inspection_mode = False
        self.inspection_edit.hide()
        self.section_heading.hide()
        self.asset_range.hide()
        if not self.has_pending_draft():
            if supports_parameter_section(self._current_part()):
                model_index = self.view_mode.findData("model")
                if self.view_mode.currentIndex() == model_index:
                    self._view_mode_changed()
                else:
                    self.view_mode.setCurrentIndex(model_index)
            self._update_source_review()
            self._load_parameters()
        self._update_aqueduct_component_ui()
        self._update_impact()

    def _toggle_inline_options(self, checked):
        self._update_aqueduct_component_ui()
        self.inline_options.setText("收起断面方案" if checked else "断面方案")
        if checked and not getattr(self, "_workbench_navigation", False):
            self.main_splitter.setSizes([210, 550, 270, 0])

    def _editing_current_structure(self):
        return (self._inline_parameters or _body_config(self._current_part()) is not None) and not self._explicit_scheme

    def _parameter_scheme(self):
        if self._editing_current_structure():
            return ((self._current_part() or {}).get("section_scheme_binding") or {}).get("scheme_snapshot")
        return self._scheme()

    def focus_parameter(self, path):
        edit = self._parameter_edits.get(path)
        if edit is None or not edit.isEnabled():
            return False
        local_toggle = self.parameter_scroll.widget().findChild(QToolButton, "localEarthworkToggle")
        if local_toggle is not None:
            local_toggle.setChecked(True)
        if not edit.isVisibleTo(self.parameter_scroll) and getattr(self, "_extra_parameters", None):
            self._extra_parameters.setChecked(True)
        self.parameter_scroll.ensureWidgetVisible(edit)
        edit.setFocus()
        return True

    def _start_special_range(self):
        if getattr(self, "_workbench_navigation", False) and (self._current_part() or {}).get("section_type") in AQUEDUCT_TYPES:
            return
        if self._request_focused_pipe_editor():
            return
        self.set_inspection_mode(False)
        if self._inline_parameters:
            self.inline_options.setChecked(True)
        self._add_special_range()

    def _request_focused_pipe_editor(self):
        if not getattr(self, "use_focused_pipe_editor", False):
            return False
        from .pipe_special_segments import is_special_pipe_object
        group = self._asset() or {}
        if not any(is_special_pipe_object(part) for part in group.get("parts", [])):
            return False
        self.pipe_special_requested.emit(group["route_id"], group["asset_id"])
        return True

    def _update_inspection_ui(self):
        inspect = self._inspection_mode
        inline = self._inline_parameters and not inspect
        options = self.inline_options.isChecked()
        changing = self.inspection_panel.isHidden() == inspect
        self.inspection_edit.setText("编辑断面与参数" if inspect else "查看断面")
        self.inspection_tools.setVisible(inspect)
        self.main_splitter.widget(0).setVisible(not inspect and (not inline or options))
        self.inspection_panel.setVisible(inspect)
        self.inline_options.setVisible(inline)
        self.inspection_edit.setVisible(not self._inline_parameters)
        workbench = getattr(self, "_workbench_navigation", False)
        self.asset_choice.setVisible(not inspect and not workbench)
        self.asset_choice_label.setVisible(not inspect and not workbench)
        self.inspection_object.setVisible(inspect and not workbench)
        if workbench:
            self.section_heading.setText(str((self._asset() or {}).get("name") or "施工断面"))
        self.notice.setVisible(not inspect)
        part = self._current_part() or {}
        self.inspection_special.setEnabled(bool(part))
        self.inspection_special.setVisible(not workbench or part.get("section_type") not in AQUEDUCT_TYPES)
        if inline:
            self.side_choice.setVisible(len((self._asset() or {}).get("parts", ())) > 1)
            scheme = self._parameter_scheme() or {}
            title = (_body_summary(part)[0] if _body_config(part) is not None else
                     str(scheme.get("title") or "当前区段参数"))
            self.parameter_heading.setText(title)
            self.parameter_heading.setToolTip(self.parameter_heading.text())
            for control in (self.description, self.add_special_button, self.restore_default_button,
                            self.batch_check, self.ranges_toggle, self.range_panel):
                if not options:
                    control.hide()
        if not inspect:
            if changing:
                self.main_splitter.setSizes([210, 550, 270, 0])
            self.discard_draft_button.show()
            if workbench:
                body = self._aqueduct_component_kind() == "body"
                ranges = body and self._special_range_view
                self.inline_options.hide()
                self.aqueduct_component_panel.hide()
                self.main_splitter.widget(0).hide()
                self.scheme_bar.setVisible(ranges)
                self.scheme_choice.setCurrentIndex(self.scheme_list.currentRow())
                self.description.hide()
                self.scheme_choice.setToolTip(self.description.toolTip())
                self._sync_station_controls()
                for widget in (self.start_label, self.start_edit, self.start_hint, self.end_label,
                               self.end_edit, self.end_hint, self.length_hint, self.impact_button,
                               self.impact, self.range_panel, self.add_special_button, self.batch_check):
                    widget.setVisible(ranges)
                if body and not ranges:
                    self.impact.setVisible(self._standard_application_error())
                self.ranges_toggle.setVisible(ranges)
                self.range_panel.setVisible(ranges and self.ranges_toggle.isChecked())
                self.restore_default_button.setVisible(ranges and self._default_scheme() is not None)
                self.dn_button.setVisible(ranges and self.dn_button.isEnabled())
                self.discard_draft_button.setVisible(body or bool(self.scope_panel.export_draft(self._asset() or {})))
            return
        self.inspection_object.setText(str((self._asset() or {}).get("name") or self.asset_choice.currentText()))
        for control in (self.parameter_panel, self.materials_widget, self.ranges_toggle,
                        self.add_special_button, self.restore_default_button, self.batch_check,
                        self.range_panel, self.start_label, self.start_edit, self.start_hint,
                        self.end_label, self.end_edit, self.end_hint, self.length_hint,
                        self.impact, self.impact_button, self.apply_button,
                        self.discard_draft_button, self.locate_button, self.source_review, self.description):
            control.hide()
        self.main_splitter.show()
        if changing:
            self.main_splitter.setSizes([0, 900, 0, 260])
        self._update_inspection_values()

    def _update_inspection_values(self):
        if not self._inspection_mode:
            return
        part = self._current_part() or {}
        scheme = self._scheme() or {}
        rows = []
        binding = part.get("section_scheme_binding") or {}
        adopted_scheme = binding.get("title") or (binding.get("scheme_snapshot") or {}).get("title")
        parametric_body = _body_config(part) is not None
        if parametric_body:
            title, dimensions = _body_summary(part)
            rows.extend((title, dimensions))
        else:
            rows.append("断面方案  " + str(adopted_scheme or scheme.get("title") or "当前结构断面"))
        sources = part.get("parameter_sources") or {}
        section = part.get("section") or {}
        construction = part.get("construction") or {}
        envelope_only = section.get("earthwork_envelope_only")
        nominal = section.get("nominal_diameter_m")
        if envelope_only and nominal:
            rows.append(f"公称直径  DN{1000 * nominal:g}")
        seat = construction.get("pipe_seat") or construction.get("pipe_support") or {}
        has_seat_base = seat.get("enabled", True) and isinstance(seat.get("base_thickness"), (int, float))
        for key in ("inner_diameter", "outer_diameter", "inner_width", "inner_height",
                    "inner_radius", "bottom_width", "base_thickness", "lining_thickness",
                    "bedding_thickness", "working_space_left", "working_space_right"):
            if key in ("inner_diameter", "outer_diameter", "inner_width", "inner_height", "inner_radius", "bottom_width"):
                if not isinstance(section.get(key), (int, float)) or section[key] <= 0:
                    continue
            if key == "inner_radius" and section.get("inner_diameter"):
                continue
            if key == "inner_diameter" and envelope_only:
                continue
            if key == "bedding_thickness" and has_seat_base and not construction.get(key):
                continue
            group = "construction" if key in {"bedding_thickness", "working_space_left", "working_space_right"} else "section"
            if parametric_body and group == "section":
                continue
            value = (part.get(group) or {}).get(key)
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                path = f"{group}.{key}"
                source = sources.get(path)
                label = "施工外径" if key == "outer_diameter" and envelope_only else _field_label(path)
                rows.append(f"{label}  {value:g} m" + (f"\n{source}" if source else ""))
        if has_seat_base:
            label = "砂垫层基底厚度" if seat.get("material_role") == "bedding" else "管座基底厚度"
            rows.append(f"{label}  {seat['base_thickness']:g} m")
        self.inspection_values.setText("\n\n".join(rows))
        self.side_choice.setVisible(len((self._asset() or {}).get("parts", ())) > 1)

    def has_pending_draft(self):
        """Include unfinished/invalid text, which is absent from numeric overrides."""
        if hasattr(self,"scope_panel") and self.scope_panel.export_draft(self._asset() or {}):
            return True
        if hasattr(self, "materials_widget") and self.materials_widget.has_pending_draft():
            return True
        if self._material_length_view():
            return False
        return self._has_parameter_draft() or bool(self._preview_candidate and
            (self._scheme() or {}).get("structure_group") != "边坡支护")

    def _has_parameter_draft(self):
        if self._overrides:
            return True
        for path, edit in self._parameter_edits.items():
            if path in self._replacement_rows:
                try:
                    if self._replacement_rows[path].changes():
                        return True
                except ValueError:
                    return True
                continue
            baseline = self._parameter_baseline.get(path)
            expected = self._parameter_text(path, baseline)
            if edit.isEnabled() and edit.text().strip() != expected:
                try:
                    if baseline is not None and float(edit.text()) == float(baseline) * self._parameter_scale(path):
                        continue
                except ValueError:
                    pass
                return True
        return False

    def _show_pending_draft(self):
        self.notice.setText("当前有未应用修改")
        self.notice.setStyleSheet("color:#9F5715;")
        self.discard_draft_button.setEnabled(True)

    def _can_leave_draft(self):
        if not self.has_pending_draft():
            return True
        if self.navigate_with_draft:
            return self.navigate_with_draft()
        self._show_pending_draft()
        return False

    def discard_pending_draft(self):
        """Restore adopted data without changing history or emitting a commit."""
        group = self._asset()
        identity = (group["route_id"], group["asset_id"]) if group else None
        self.materials_widget.discard_drafts()
        if hasattr(self, "scope_panel"):
            self.scope_panel.restore_draft(group or {}, {})
        self._refresh_assets(identity)
        self.notice.setStyleSheet("")
        self.notice.setText("已放弃未应用修改，当前显示已采用的区段参数。")
        self.discard_draft_button.setEnabled(False)
        self._notify_draft_changed()

    def _finish_workspace(self):
        if not self._can_leave_draft():
            return
        self.request_calculation.emit()

    def _emit_inputs_applied(self):
        self.notice.setStyleSheet("")
        self.discard_draft_button.setEnabled(self.has_pending_draft())
        self.inputs_applied.emit(copy.deepcopy(self.updated_inputs))


    def use_workbench_navigation(self):
        self._workbench_navigation = True
        self.setMinimumWidth(560)
        self.channel_tabs = QTabBar()
        self.channel_tabs.setObjectName("channelConstructionTabs")
        self.channel_tabs.setExpanding(False)
        self.channel_tabs.setDrawBase(False)
        marker = QPixmap(7, 7)
        marker.fill(QColor("#BB621C"))
        self._stale_frame_marker = QIcon(marker)
        self.channel_tabs.currentChanged.connect(self._change_channel_tab)
        self.section_toolbar = QWidget()
        toolbar = QHBoxLayout(self.section_toolbar)
        toolbar.setContentsMargins(0, 0, 0, 0)
        toolbar.addWidget(self.channel_tabs)
        toolbar.addStretch(1)
        toolbar.addWidget(self.support_button)
        self.layout().insertWidget(0, self.section_toolbar)
        self.aqueduct_completion = set_role(QLabel(), "chip")
        self.aqueduct_completion.setWordWrap(True)
        self.aqueduct_completion.hide()
        self.layout().insertWidget(1, self.aqueduct_completion)
        self.aqueduct_legacy_banner = set_role(
            QLabel("当前渡槽沿用旧版排架数据，点击“编辑排架与基础…”将提示升级为新版下部结构。"), "warning")
        self.aqueduct_legacy_banner.setWordWrap(True)
        self.aqueduct_legacy_banner.hide()
        self.layout().insertWidget(2, self.aqueduct_legacy_banner)
        self.substructure_panel = set_role(QScrollArea(), "editorScroll")
        self.substructure_panel.setWidgetResizable(True)
        self.substructure_panel.setWidget(self.aqueduct_component_details)
        self.substructure_panel.setMinimumWidth(226)
        self.substructure_panel.setMaximumWidth(330)
        self.main_splitter.addWidget(self.substructure_panel)
        self.aqueduct_component_details.layout().addStretch(1)
        set_role(self.frame_button, "primary")
        self.aqueduct_component_choice.addItem("附属分项与范围核对", "scope")
        from .aqueduct_assembly_panel import AqueductAssemblyPanel
        self.assembly_panel = AqueductAssemblyPanel()
        self.assembly_panel.completion.hide()
        self.preview_stack.addWidget(self.assembly_panel)
        self.preview_stack.currentChanged.connect(lambda _: self.assembly_panel.cancel_estimate()
                                                 if self.preview_stack.currentWidget() is not self.assembly_panel else None)
        self.assembly_panel.selected.connect(self._display_selected_pier)
        self.assembly_panel.pit_summary_changed.connect(self._display_pit_quantities)
        self.assembly_panel.edit_requested.connect(lambda i: self._edit_aqueduct_frames(initial_pier=i))
        self.assembly_panel.configure_requested.connect(self._edit_aqueduct_frames)
        self.scope_panel = AqueductScopePanel()
        self.preview_stack.addWidget(self.scope_panel)
        self.scope_panel.changed.connect(self._apply_aqueduct_scope)
        self.scope_panel.manual_requested.connect(self._edit_aqueduct_accessories)
        self.scope_panel.body_requested.connect(self._configure_body_from_scope)
        self.scope_panel.frames_requested.connect(self._configure_frames_from_scope)
        self.scope_panel.draft_changed.connect(self._notify_draft_changed)
        self.aqueduct_component_guide.hide()
        self.notice.clear()
        self.done_button.hide()
        self.ranges_toggle.setCheckable(True)
        self.ranges_toggle.setChecked(False)
        self.ranges_toggle.setText(f"区段清单（{self.ranges_table.rowCount()}）")
        self.batch_check.toggled.connect(lambda checked: self.ranges_toggle.setChecked(True) if checked else None)
        self.view_mode.setItemText(self.view_mode.findData("current"), "实测桩号断面")
        self.view_mode.setItemText(self.view_mode.findData("source"), "原图对照")
        if hasattr(self, "view_tabs"):
            for index in range(self.view_mode.count()):
                self.view_tabs.setTabText(index, self.view_mode.itemText(index))
        self.locate_button.setText("定位")
        station_bar = QHBoxLayout()
        station_bar.addWidget(self.station_label)
        station_bar.addWidget(self.station_edit)
        station_bar.addWidget(self.station_error)
        station_bar.addWidget(self.locate_button)
        station_bar.addWidget(self.side_choice)
        station_bar.addStretch(1)
        self.plot_layout.insertLayout(0, station_bar)
        self.scheme_bar = QWidget()
        choices = QHBoxLayout(self.scheme_bar)
        choices.setContentsMargins(0, 0, 0, 0)
        self.scheme_bar_label = QLabel("当前方案")
        choices.addWidget(self.scheme_bar_label)
        choices.addWidget(self.structure_choice)
        self.scheme_choice = QComboBox()
        self.scheme_choice.setAccessibleName("工况与构造方案")
        self.scheme_choice.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.scheme_choice.setModel(self.scheme_list.model())
        self.scheme_choice.setCurrentIndex(self.scheme_list.currentRow())
        self.scheme_choice.activated.connect(self._choose_workbench_scheme)
        self.scheme_list.currentRowChanged.connect(self.scheme_choice.setCurrentIndex)
        from .choice_display import ChoiceDisplay
        self.scheme_display = ChoiceDisplay(self.scheme_choice)
        choices.addWidget(self.scheme_display, 1)
        choices.addWidget(self.dn_button)
        self.layout().insertWidget(1, self.scheme_bar)
        self.structure_parameters_button.hide()
        self.construction_parameters_button.hide()
        self.advanced_parameters_button.show()
        self.parameter_panel.setMaximumWidth(285)
        self.main_splitter.setStretchFactor(1, 1)
        self.main_splitter.setStretchFactor(2, 0)
        if not self.library_status.text().startswith("断面目录未就绪"):
            self.library_status.hide()
        self.open_inline_parameters()
        self._update_aqueduct_component_ui()

    def _choose_workbench_scheme(self, index):
        if _body_config(self._current_part()) is not None and not self._special_range_view:
            return
        if index != self.scheme_list.currentRow():
            self.scheme_list.setCurrentRow(index)
        else:
            self._activate_inline_scheme(None)

    def _change_channel_tab(self, index):
        if self._building or index < 0:
            return
        role = self.channel_tabs.tabData(index)
        part = self._current_part() or {}
        self._special_range_view = role == "range"
        self.inline_options.setChecked(self._special_range_view)
        component = role if role in ("columns", "scope") else "body"
        if component == "columns" and part:
            from 土石方计算.services.aqueduct_body_supports import body_frame_stations
            centres = [s + float(part.get("station_offset", 0.)) for s in body_frame_stations(part)]
            if centres:
                try:
                    station = self._parse(self.station_edit.text())
                except ValueError:
                    station = part["station_start"]
                nearest = min(centres, key=lambda value: abs(station-value))
                self.station_edit.setText(self._format(nearest))
        self.aqueduct_component_choice.setCurrentIndex(self.aqueduct_component_choice.findData(component))
        if not self._special_range_view and part and not self.has_pending_draft():
            self._building = True
            self.start_edit.setText(self._format(part["station_start"]))
            self.end_edit.setText(self._format(part["station_end"]))
            self.batch_check.setChecked(False)
            self._building = False
        self._update_aqueduct_component_ui()
        self._update_impact()

    def _set_channel_tabs(self, part, component, stale):
        is_aqueduct = part.get("section_type") in {"aqueduct_rectangular", "aqueduct_u"}
        tabs = [("body", "上部槽身与布跨" if is_aqueduct else "标准断面与参数")]
        if is_aqueduct:
            suffix = " · 需重新生成" if stale else ""
            tabs.extend((("columns", "排架、基础与基坑" + suffix), ("scope", "附属分项与范围核对")))
        else:
            tabs.append(("range", "分段特殊做法"))
        bar = self.channel_tabs
        blocked = bar.blockSignals(True)
        while bar.count() > len(tabs):
            bar.removeTab(bar.count()-1)
        for index, (role, label) in enumerate(tabs):
            if index == bar.count():
                bar.addTab(label)
            bar.setTabText(index, label)
            bar.setTabData(index, role)
            bar.setTabTextColor(index, QColor("#A14F13") if stale and role in ("columns", "foundation") else QColor())
            bar.setTabIcon(index, self._stale_frame_marker if stale and role in ("columns", "foundation") else QIcon())
            if role == ("range" if self._special_range_view and component == "body" else component):
                bar.setCurrentIndex(index)
        bar.blockSignals(blocked)
        group = self._asset() or {}
        owner = group.get("route_id"), group.get("asset_id")
        count = sum((row.get("route_id"), row.get("asset_id")) in (owner, (None, None), (owner[0], None))
                    for row in self.updated_inputs.get("slope_support_rows", ()))
        self.support_button.setText(f"坡面支护清单（已配 {count} 条）")
        self.support_button.setVisible(part.get("kind") == "open_channel" or
            part.get("section_type") in {"u_channel", "trapezoidal_channel", "rectangular_channel", "compound_trapezoidal_channel"}
            or self.structure_choice.currentText() == "边坡支护")


    def _toggle_ranges(self, checked):
        if getattr(self, "_workbench_navigation", False):
            self.range_panel.setVisible(checked and self._special_range_view and self._aqueduct_component_kind() == "body")
            self.ranges_toggle.setArrowType(Qt.DownArrow if checked else Qt.RightArrow)
            return
        self.range_panel.setVisible(self._aqueduct_component_kind() == "body")
        self.ranges_toggle.setArrowType(Qt.NoArrow)


    def _material_length_view(self):
        widget = getattr(self, "materials_widget", None)
        return bool(widget and widget.group() and widget.current_mode() == "length"
                    and self._aqueduct_component_kind() == "body")

    def _update_material_mode_ui(self):
        widget = getattr(self, "materials_widget", None)
        if widget is None:
            return
        length_view = self._material_length_view()
        has_group = bool(widget.group())
        widget.setVisible((has_group or widget.has_invalid_configurations()) and self._aqueduct_component_kind() == "body")
        self.main_splitter.setMinimumHeight(80 if has_group else 140)
        self.main_splitter.setVisible(not length_view)
        if length_view:
            for control in (self.ranges_toggle, self.add_special_button, self.restore_default_button,
                    self.batch_check, self.range_panel, self.start_label, self.start_edit, self.start_hint,
                    self.end_label, self.end_edit, self.end_hint, self.length_hint, self.impact,
                    self.impact_button, self.apply_button):
                control.hide()

    def _material_view_changed(self, mode):
        if not hasattr(self, "apply_button"):
            return
        self._record = None
        self._update_aqueduct_component_ui()
        self._update_impact()
        self.discard_draft_button.setEnabled(self.has_pending_draft())
        self._schedule_preview()

    def _material_draft_changed(self):
        self.discard_draft_button.setEnabled(self.has_pending_draft())
        self._notify_draft_changed()

    def _show_material_soil_preview(self):
        if self._record is None:
            self.notice.setText("当前桩号的原土方断面尚未生成；请先导入地形或等待预览完成。长度材料设置不改变此断面。")
            self._schedule_preview()
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("原土方依据断面 · 长度材料未定位到此桩号")
        dialog.resize(1150, 720)
        layout = QVBoxLayout(dialog)
        label = QLabel("查看桩号：" + self.station_edit.text() + "\n当前图以此桩号实际采用的原施工构造及真实地形为准；特殊长度材料不映射到此桩号。")
        label.setWordWrap(True)
        layout.addWidget(label)
        view = SectionSchemeView(dialog)
        view.set_section(self._record)
        layout.addWidget(view, 1)
        close = QDialogButtonBox(QDialogButtonBox.Close)
        close.rejected.connect(dialog.reject)
        layout.addWidget(close)
        dialog.setAttribute(Qt.WA_DeleteOnClose)
        dialog.show()

    def _apply_material_inputs(self, inputs):
        if inputs == self.updated_inputs:
            return
        asset = self._asset()
        identity = (asset["route_id"], asset["asset_id"]) if asset else None
        station_draft = self.export_workspace_state() if self._has_parameter_draft() or self._preview_candidate else None
        action_notice = self.materials_widget.take_apply_notice()
        self.updated_inputs = copy.deepcopy(inputs)
        self.has_changes = True
        self.materials_widget.adopt_current_group()
        self._refresh_assets(identity)
        if station_draft:
            station_draft["special_materials_workspace"] = self.materials_widget.export_draft()
            self.restore_workspace_state(station_draft)
        self.notice.setText(action_notice or "特殊材料设置已应用，需重新算量；原桩号土方依据保留，回填未随长度材料作位置修正。")
        self._emit_inputs_applied()


    def _asset(self):
        index = self.asset_choice.currentIndex()
        return self._groups[index] if 0 <= index < len(self._groups) else None

    def _scheme(self):
        index = self.scheme_list.currentRow()
        scheme = self._visible_schemes[index] if 0 <= index < len(self._visible_schemes) else None
        if scheme and not self._preview_candidate:
            saved = ((self._current_part() or {}).get("section_scheme_binding") or {}).get("scheme_snapshot")
            if (is_selectable_section_scheme(saved, (self._asset() or {}).get("section_type"))
                    and saved.get("scheme_id") == scheme.get("scheme_id")):
                return saved
        return scheme

    def _prefix(self):
        asset = self._asset() or {}
        for network in self.updated_inputs.get("networks", []):
            if asset.get("route_id") in (network.get("route_id"), network.get("network_id")):
                return network.get("station_prefix") or "K"
        return asset.get("station_prefix") or "K"

    def _format(self, value):
        from 土石方计算.services.section_scheme_bindings import format_station
        return format_station(value, self._prefix(), fixed_precision=True)

    def _parse(self, text):
        from 土石方计算.services.section_scheme_bindings import parse_station
        station = parse_station(text, prefix=self._prefix())
        group = self._asset()
        # Display stations in millimetres, retaining the surveyed boundary for
        # location, application and replay. A finer typed station stays exact.
        if not group or station != round(station, 3):
            return station
        boundaries = (part[key] for part in group["parts"] for key in ("station_start", "station_end"))
        return min((value for value in boundaries if round(value, 3) == station),
                   key=lambda value: abs(value - station), default=station)

    def _refresh_assets(self, identity=None):
        from 土石方计算.services.section_scheme_bindings import list_asset_groups
        self._groups = list_asset_groups(self.updated_inputs, skip_incomplete=True)
        known = {s.get("scheme_id") for s in self.schemes}
        for group in self._groups:
            for part in group.get("parts", []):
                saved = (part.get("section_scheme_binding") or {}).get("scheme_snapshot")
                if is_selectable_section_scheme(saved, part.get("section_type")) and saved.get("scheme_id") not in known:
                    self.schemes.append(copy.deepcopy(saved))
                    known.add(saved["scheme_id"])
        self._building = True
        self.asset_choice.clear()
        for group in self._groups:
            self.asset_choice.addItem(str(group.get("route_name") or group["route_id"]) + " / " + str(group.get("name") or group["asset_id"]))
        if identity:
            for index, group in enumerate(self._groups):
                if (group["route_id"], group["asset_id"]) == identity:
                    self.asset_choice.setCurrentIndex(index)
                    break
        self._building = False
        self._asset_changed()

    def _asset_changed(self, *_):
        if self._building:
            return
        asset = self._asset()
        identity = (asset["route_id"], asset["asset_id"]) if asset else None
        previous_identity = self._active_asset_identity
        if (previous_identity and identity != previous_identity and self.has_pending_draft()
                and not getattr(self, "_switching_saved_draft", False)):
            for index, previous in enumerate(self._groups):
                if (previous["route_id"], previous["asset_id"]) == previous_identity:
                    self.asset_choice.blockSignals(True)
                    self.asset_choice.setCurrentIndex(index)
                    self.asset_choice.blockSignals(False)
                    self._show_pending_draft()
                    return
        self._active_asset_identity = identity
        if previous_identity != identity:
            self._special_range_view = False
            self.inline_options.setChecked(False)
        self.dn_button.setEnabled(bool(asset and asset.get("section_type") in {"circular_channel", "circular_culvert", "circular_siphon"}))
        self._overrides = {}
        self._preview_candidate = False
        self._record = None
        self._building = True
        self.structure_choice.clear()
        self._asset_schemes = [s for s in self.schemes if is_selectable_section_scheme(s, (asset or {}).get("section_type"))]
        groups = list(dict.fromkeys(s.get("structure_group", "其他结构") for s in self._asset_schemes))
        for group in groups:
            self.structure_choice.addItem(group)
        if asset:
            from 土石方计算.services.section_scheme_bindings import scheme_candidates
            candidates = scheme_candidates(asset, self.schemes)
            preferred = self._default_scheme() or (candidates[0] if candidates else None)
            current = self._current_part()
            saved = ((current or {}).get("section_scheme_binding") or {}).get("scheme_snapshot")
            if is_selectable_section_scheme(saved, asset.get("section_type")):
                preferred = saved
            if preferred:
                index = self.structure_choice.findText(preferred.get("structure_group", ""))
                self.structure_choice.setCurrentIndex(max(0, index))
            self.asset_range.setText(f"可设置范围  {self._format(asset['station_start'])} ～ {self._format(asset['station_end'])}")
            self.start_edit.setText(self._format(asset["station_start"]))
            self.end_edit.setText(self._format(asset["station_end"]))
            station = (asset["station_start"] + asset["station_end"]) / 2
            if asset.get("section_type") in AQUEDUCT_TYPES and identity == previous_identity:
                try:
                    current_station = self._parse(self.station_edit.text())
                    if asset["station_start"] <= current_station <= asset["station_end"]:
                        station = current_station
                except ValueError:
                    pass
            self.station_edit.setText(self._format(station))
            stations = sorted({float(p[k]) for p in asset.get("parts", []) for k in ("station_start", "station_end")})
            for edit in (self.start_edit, self.end_edit, self.station_edit):
                completer = QCompleter([self._format(s) for s in stations], edit)
                completer.setCaseSensitivity(Qt.CaseInsensitive)
                edit.setCompleter(completer)
        else:
            self.asset_range.setText("未加载工程 · 可浏览原图，加载水面线和地形后匹配区段")
            self.view_mode.setCurrentIndex(1)
            self.start_edit.clear()
            self.end_edit.clear()
            self.station_edit.clear()
        for widget in (self.start_edit, self.end_edit, self.station_edit, self.locate_button, self.side_choice,
                       self.batch_check, self.parameters_toggle, self.add_special_button):
            widget.setEnabled(bool(asset))
        self._building = False
        self._refresh_ranges()
        self._structure_changed(user_change=False)
        if (self._inline_parameters and previous_identity and identity != previous_identity
                and self.view_mode.currentData() == "model"):
            self._view_mode_changed()
        if self._editing_defaults_ready and not getattr(self, "_workbench_navigation", False):
            self.materials_widget.set_context(self.updated_inputs, identity, self.schemes)

    def _structure_changed(self, *_, user_change=True):
        if self._building:
            return
        self._building = True
        self.aqueduct_component_choice.blockSignals(True)
        self.aqueduct_component_choice.setCurrentIndex(0)
        self.aqueduct_component_choice.blockSignals(False)
        self.scheme_list.clear()
        group = self.structure_choice.currentText()
        self._visible_schemes = [s for s in self._asset_schemes if s.get("structure_group", "其他结构") == group]
        from .drawing_material_details import drawing_option_title
        for scheme in self._visible_schemes:
            title = drawing_option_title(scheme)
            if scheme.get("structure_group") == "边坡支护":
                title = title.replace("（本轮未计）", "（按长度计量）")
            self.scheme_list.addItem(title)
        if self._visible_schemes:
            current_type = (self._asset() or {}).get("section_type")
            selected = next((i for i, s in enumerate(self._visible_schemes) if current_type in s.get("section_types", [])), 0)
            part = self._current_part()
            binding = (part or {}).get("section_scheme_binding", {})
            scheme_id = binding.get("scheme_id") or (part or {}).get("section_scheme_id") or (self._default_scheme() or {}).get("scheme_id")
            for index, scheme in enumerate(self._visible_schemes):
                if scheme.get("scheme_id") == scheme_id:
                    selected = index
                    break
            self.scheme_list.setCurrentRow(-1 if not user_change and _unavailable_adopted_scheme(part) else selected)
        self._building = False
        self._scheme_changed(user_change=user_change)

    def _scheme_changed(self, *_, user_change=True):
        if self._building:
            return
        self._overrides = {}
        self._preview_candidate = bool(user_change and self._asset())
        self._explicit_scheme = self._preview_candidate
        self._record = None
        scheme = self._scheme()
        if scheme:
            description = str(scheme.get("description") or "")
            if scheme.get("structure_group") == "边坡支护":
                description = "打开「坡面支护清单」，按原图类型配置坡面和每延米用量，再填写支护长度。"
            source = next((d.get("title", "") for d in self.drawings if d.get("drawing_id") == scheme.get("drawing_id")), "")
            self.description.setText(description[:220] + ("\n来源：" + source if source and "来源" not in description else ""))
            self.description.setToolTip(description)
        elif _unavailable_adopted_scheme(self._current_part()):
            self.description.setText(_SAVED_SECTION_MESSAGE)
            self.description.setToolTip("")
        else:
            self.description.setText("该结构暂无可选断面方案。")
            self.description.setToolTip("")
        self._update_source_review()
        self._load_parameters()
        self._update_impact()
        self._schedule_preview()
        self._update_aqueduct_component_ui()
        if user_change and self._asset():
            self._notify_draft_changed()

    def _activate_inline_scheme(self, _):
        if not self._preview_candidate and not self.has_pending_draft():
            self._scheme_changed()

    def _update_source_review(self):
        scheme = self._parameter_scheme() or {}
        warning = scheme.get("source_review_required")
        self.source_review.blockSignals(True)
        self.source_review.setVisible(bool(warning) and self._aqueduct_component_kind() == "body")
        self.source_review.setText("原图效力待核：" + (str(warning) if isinstance(warning, str) else "原图有作废或待复核标记") + "  ｜已核定本工程可以采用")
        self.source_review.setToolTip(str(warning or ""))
        self.source_review.setChecked(bool(_get_path(self._candidate_asset(), "section.source_review_confirmed")))
        self.source_review.setEnabled(bool(self._asset()))
        self.source_review.blockSignals(False)

    def _source_review_changed(self, checked):
        self._overrides["section.source_review_confirmed"] = bool(checked)
        self._preview_candidate = True
        self._update_impact()
        self._schedule_preview()
        self._notify_draft_changed()

    def _current_part(self, station=None):
        asset = self._asset()
        if not asset:
            return None
        if station is None:
            try:
                station = self._parse(self.station_edit.text())
            except ValueError:
                station = asset["station_start"]
        parts = asset.get("parts", [])
        side = self.side_choice.currentData()
        ordered = parts if side == "left" else list(reversed(parts))
        return next((p for p in ordered if p["station_start"] - 1e-8 <= station <= p["station_end"] + 1e-8), parts[0] if parts else asset)

    def _refresh_ranges(self):
        from 土石方计算.services.special_pipe_materials import _special

        self._building = True
        parts = (self._asset() or {}).get("parts", [])
        self.ranges_table.setRowCount(len(parts))
        if getattr(self, "_workbench_navigation", False):
            self.ranges_toggle.setText(f"区段清单（{len(parts)}）")
            header = self.ranges_table.horizontalHeader().sizeHint().height()
            height = self.ranges_table.verticalHeader().defaultSectionSize() * min(3, len(parts))
            self.ranges_table.setFixedHeight(header + height + 4)
        for row, part in enumerate(parts):
            check = QTableWidgetItem()
            check.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled | Qt.ItemIsSelectable)
            check.setCheckState(Qt.Unchecked)
            check.setData(Qt.UserRole, part)
            self.ranges_table.setItem(row, 0, check)
            binding = part.get("section_scheme_binding") or {}
            name = (binding.get("scheme_snapshot") or {}).get("title") or binding.get("title") or binding.get("scheme_title") or part.get("section_scheme_title")
            identity = binding.get("scheme_id") or part.get("section_scheme_id")
            name = name or next((s["title"] for s in self.schemes if s["scheme_id"] == identity), self._base_section_label(part))
            if _unavailable_adopted_scheme(part):
                name = "工程已保存的构造"
            if _body_config(part) is not None:
                name = _body_summary(part)[0]
            condition = (binding.get("scheme_snapshot") or {}).get("condition")
            is_general = condition == "general" and not _special(part)
            pending_default = not binding and name == "一般埋管段" and bool(self.default_report.get("errors"))
            values = (f"{self._format(part['station_start'])} ～ {self._format(part['station_end'])}",
                      f"{part['station_end']-part['station_start']:.3f}", name,
                      ("一般段 · 待重算" if self.has_changes else "一般段") if is_general else
                      (("已设置 · 待重算" if self.has_changes else "已设置") if binding or _body_config(part) is not None else
                       "默认断面待补参" if pending_default else "默认采用"))
            for column, value in enumerate(values, 1):
                self.ranges_table.setItem(row, column, QTableWidgetItem(value))
        self._building = False
        self._refresh_default_summary()

    def _default_scheme(self):
        from 土石方计算.services.default_section_schemes import default_section_scheme
        group = self._asset() or {}
        representative = next(iter(group.get("parts", [])), group)
        return default_section_scheme(representative, self.schemes)

    @staticmethod
    def _base_section_label(part):
        from 土石方计算.services.earthwork_scope import trenchless_method
        if trenchless_method(part):
            return "非开挖段（保留原设置）"
        if not part.get("enabled", True):
            return "停用段（保留原设置）"
        mode = (part.get("construction") or {}).get("installation_mode", "buried")
        if mode in {"elevated", "above_ground"}:
            return "架空段（保留原设置）"
        if mode in {"exposed", "open"}:
            return "明管段（保留原设置）"
        if part.get("drawing_binding") or part.get("drawing_bindings"):
            return "已采用原图断面"
        if part.get("section_type") in {"circular_siphon", "circular_channel", "circular_culvert"}:
            from 土石方计算.services.default_section_schemes import needs_default_section_scheme
            if not needs_default_section_scheme(part):
                return "当前管道构造（保留原设置）"
            return "一般埋管段"
        return "当前结构断面"

    def _refresh_default_summary(self):
        group = self._asset() or {}
        default = self._default_scheme()
        from 土石方计算.services.special_pipe_materials import _special
        specials = [part for part in group.get("parts", []) if _special(part)]
        if default:
            text = f"默认：一般埋管段。未指定范围自动采用，无需逐段填写；已设特殊段 {len(specials)} 段。"
        else:
            text = "未指定范围沿用当前结构断面；只有需要不同构造的地段才填写起止桩号。"
        from 土石方计算.services.default_section_schemes import needs_default_section_scheme
        pending = [part for part in group.get("parts", []) if needs_default_section_scheme(part)]
        errors = getattr(self, "default_report", {}).get("errors", []) if pending else []
        if errors:
            text = "一般埋管默认断面尚有必要参数待补；特殊地段仍按起止桩号单独设置。 " + "；".join(str(item) for item in errors[:1])
        self.default_summary.setText(text)
        self.default_summary.setToolTip("默认断面：" + str((default or {}).get("title", "当前结构断面")) +
            "。已明确设置的方案、明管、架空、非开挖及停用段保留原设置。")
        self.restore_default_button.setEnabled(bool(group and default))

    def _sync_adopted_scheme(self, part):
        if _unavailable_adopted_scheme(part):
            self.scheme_list.blockSignals(True)
            self.scheme_list.setCurrentRow(-1)
            self.scheme_list.blockSignals(False)
            self.description.setText(_SAVED_SECTION_MESSAGE)
            self.description.setToolTip("")
            return
        binding = part.get("section_scheme_binding") or {}
        identity = binding.get("scheme_id") or part.get("section_scheme_id") or (self._default_scheme() or {}).get("scheme_id")
        scheme = next((item for item in self.schemes if item.get("scheme_id") == identity), None)
        if scheme is None:
            return
        group = self.structure_choice.findText(scheme.get("structure_group", "其他结构"))
        if group >= 0 and group != self.structure_choice.currentIndex():
            self.structure_choice.blockSignals(True)
            self.structure_choice.setCurrentIndex(group)
            self.structure_choice.blockSignals(False)
            self._structure_changed(user_change=False)
        for index, item in enumerate(self._visible_schemes):
            if item.get("scheme_id") == identity:
                self.scheme_list.blockSignals(True)
                self.scheme_list.setCurrentRow(index)
                self.scheme_list.blockSignals(False)
                break
        self.description.setText(str(scheme.get("description") or "")[:220])
        self.description.setToolTip(str(scheme.get("description") or ""))

    def _add_special_range(self):
        if getattr(self, "_workbench_navigation", False) and (self._current_part() or {}).get("section_type") in AQUEDUCT_TYPES:
            return
        if self._request_focused_pipe_editor():
            return
        if not self._asset():
            return
        if self.materials_widget.group():
            self.materials_widget.select_mode("station")
        if self._has_parameter_draft() and not self._can_leave_draft():
            return
        if not getattr(self, "_workbench_navigation", False):
            self.ranges_toggle.setChecked(True)
        self._building = True
        self.batch_check.setChecked(False)
        for row in range(self.ranges_table.rowCount()):
            self.ranges_table.item(row, 0).setCheckState(Qt.Unchecked)
        current_type = self._asset().get("section_type")
        if not self._scheme() or self._scheme().get("condition") == "general":
            selected = next((index for index, scheme in enumerate(self._visible_schemes)
                if scheme.get("condition") != "general" and current_type in scheme.get("section_types", [])
                and scheme.get("calculation_status") != "not_in_scope"), self.scheme_list.currentRow())
            self.scheme_list.setCurrentRow(selected)
        self.start_edit.clear()
        self.end_edit.clear()
        self._building = False
        self._scheme_changed(user_change=True)
        self.notice.setText("选择特殊断面，只填本段起止桩号；应用后可继续添加下一段。其余范围自动采用默认断面。")
        self.start_edit.setFocus()

    def _restore_default_range(self):
        if not self._asset() or not self._default_scheme():
            return
        if not self._can_leave_draft():
            return
        try:
            from 土石方计算.services.default_section_schemes import restore_default_section_range
            result = self.updated_inputs
            group = self._asset()
            for start, end in self._ranges():
                result = restore_default_section_range(result, route_id=group["route_id"],
                    asset_id=group["asset_id"], station_start=start, station_end=end, schemes=self.schemes)
        except (ValueError, TypeError, KeyError) as error:
            self.impact.setText("未恢复：" + self._friendly_error(error))
            return
        self.updated_inputs = result
        self.has_changes = True
        self._refresh_assets((group["route_id"], group["asset_id"]))
        self.notice.setText("所选范围已恢复一般埋管段，其他特殊段保留；正式工程量需重新计算。")
        self._emit_inputs_applied()

    def _select_range(self, row, column=1):
        if self._building or column == 0:
            return
        item = self.ranges_table.item(row, 0)
        if item is None:
            return
        part = item.data(Qt.UserRole)
        drafts = getattr(self, "object_drafts", None)
        if drafts is not None:
            current = self._remember_object_draft(drafts)
            key = self.selected_route_id(), part["asset_id"]
            if key in drafts:
                if current == key or self.restore_workspace_state(drafts[key]):
                    drafts.pop(key)
                    return
        elif self.has_pending_draft() and not self._can_leave_draft():
            return
        self._building = True
        self.start_edit.setText(self._format(part["station_start"]))
        self.end_edit.setText(self._format(part["station_end"]))
        self.station_edit.setText(self._format((part["station_start"] + part["station_end"]) / 2))
        self._building = False
        self._overrides = {}
        self._preview_candidate = False
        self._explicit_scheme = False
        self._sync_adopted_scheme(part)
        self._load_parameters()
        scheme = self._scheme() or {}
        description = str(scheme.get("description") or "")
        self.description.setText(_SAVED_SECTION_MESSAGE if _unavailable_adopted_scheme(part) else description[:220])
        self._update_source_review()
        self._update_impact()
        self._schedule_preview()

    def _station_changed(self, *_):
        if self._building:
            return
        self._record = None
        if (getattr(self, "_workbench_navigation", False) and self._aqueduct_component_kind() == "columns"
                and self._current_part() is self.assembly_panel._asset and self.assembly_panel.rows):
            station = self._valid_station()
            if station is not None:
                self.assembly_panel.select_nearest(station)
        if not self.has_pending_draft() and self._aqueduct_component_kind() == "body" and self._current_part():
            self._sync_adopted_scheme(self._current_part())
        if not (self.has_pending_draft()):
            self._load_parameters()
        self._update_inspection_values()
        self._schedule_preview()

    def _locate_station(self):
        station_text = self.station_edit.text()
        station = self._valid_station()
        if station is None:
            return
        part = self._current_part(station)
        if part and part["station_start"] - 1e-8 <= station <= part["station_end"] + 1e-8:
            drafts = getattr(self, "object_drafts", None)
            if drafts is not None and self.has_pending_draft():
                current = self._remember_object_draft(drafts)
                key = self.selected_route_id(), part["asset_id"]
                if current == key:
                    drafts.pop(key, None)
                    self._schedule_preview()
                    return
                if key in drafts and self.restore_workspace_state(drafts[key]):
                    drafts.pop(key)
                    return
                self._overrides = {}
                self._preview_candidate = self._explicit_scheme = False
            elif drafts is None and not self._can_leave_draft():
                return
            self._building = True
            self.station_edit.setText(station_text)
            self.start_edit.setText(self._format(part["station_start"]))
            self.end_edit.setText(self._format(part["station_end"]))
            self._building = False
            self._sync_adopted_scheme(part)
            self._load_parameters()
            self._update_impact()
            self._schedule_preview()
            self.start_edit.setFocus()
            self.start_edit.selectAll()
        else:
            self.station_error.setText("此桩号位于已有区段之间。请从区段表选择要设置的范围。")
            self.station_error.show()

    def _valid_station(self):
        asset = self._asset()
        if not asset:
            return None
        try:
            station = self._parse(self.station_edit.text())
            if not asset["station_start"] <= station <= asset["station_end"]:
                raise ValueError("查看桩号超出当前对象范围，请在上方可设置范围内选择。")
        except ValueError as error:
            self.station_error.setText(str(error))
            self.station_error.show()
            return None
        self.station_error.hide()
        return station

    def _ranges(self):
        panel = self.parameter_scroll.widget()
        if panel is not None and not self._special_range_view and panel.objectName() == "adoptedBodyDetails":
            return [tuple(panel.property("bodyRange"))]
        if self.batch_check.isChecked():
            ranges = []
            for row in range(self.ranges_table.rowCount()):
                item = self.ranges_table.item(row, 0)
                if item.checkState() == Qt.Checked:
                    part = item.data(Qt.UserRole)
                    ranges.append((part["station_start"], part["station_end"]))
            if not ranges:
                raise ValueError("请在区段表第一列勾选要批量应用的区段。")
            return ranges
        start = self._parse(self.start_edit.text())
        end = self._parse(self.end_edit.text())
        if end <= start:
            raise ValueError("终点必须大于起点；单桩定位后也需要明确一个有长度的范围。")
        return [(start, end)]

    def _range_edited(self, *_):
        if self._building:
            return
        self._notify_draft_changed()
        self._update_impact()
        if self._preview_candidate:
            try:
                ranges = self._ranges()
                station = self._parse(self.station_edit.text())
                if not any(start <= station <= end for start, end in ranges):
                    start, end = ranges[0]
                    self.station_edit.setText(self._format((start + end) / 2))
                    self._record = None
            except ValueError:
                pass
            self._schedule_preview()

    def _update_impact(self):
        self._refresh_application_preview()
        self.impact_button.setEnabled(bool(self._report))
        if not self._report or self.impact_button.isHidden():
            self.impact_button.setChecked(False)
        elif self.impact_button.isChecked():
            self._show_impact(True)
        if (self._current_part() or {}).get("section_type") not in AQUEDUCT_TYPES:
            self.discard_draft_button.setVisible(self.has_pending_draft() and not self._inspection_mode)
        local = self.parameter_scroll.widget()
        if local and local.objectName() == "adoptedBodyDetails":
            for name, action in (("applyLocalEarthwork", self.apply_button),
                                 ("discardLocalEarthwork", self.discard_draft_button)):
                control = local.findChild(QPushButton, name)
                if control is not None:
                    control.setEnabled(action.isEnabled())
        if (getattr(self, "_workbench_navigation", False) and not self._special_range_view
                and self._aqueduct_component_kind() == "body" and not self._inspection_mode):
            self.impact.setVisible(self._standard_application_error())

    def active_apply_button(self):
        if self.apply_button.isHidden() and self.parameter_scroll.widget() is not None:
            local = self.parameter_scroll.widget().findChild(QPushButton, "applyLocalEarthwork")
            if local is not None:
                return local
        return self.apply_button

    def _standard_application_error(self):
        return bool(self.has_pending_draft() and not self.apply_button.isEnabled()
                    and self.impact.text() and not self._material_length_view())

    def _refresh_application_preview(self):
        self._report = None
        self.apply_button.setEnabled(False)
        pending = self.has_pending_draft()
        self.discard_draft_button.setEnabled(pending)
        for path, edit in self._parameter_edits.items():
            baseline = self._parameter_baseline.get(path)
            text = edit.text().strip()
            try:
                changed = float(text) != baseline * self._parameter_scale(path)
            except (TypeError, ValueError):
                changed = text != self._parameter_text(path, baseline)
            set_state(edit, "ewDirty", pending and edit.isEnabled() and (changed or path in self._overrides))
        editing_current = self._editing_current_structure()
        for control in (self.structure_choice, self.scheme_list, self.add_special_button):
            control.setEnabled(not (editing_current and pending))
        if getattr(self, "_workbench_navigation", False):
            self.scheme_choice.setEnabled(self.scheme_list.isEnabled())
        self.apply_button.setText("应用修改")
        asset, scheme = self._asset(), self._parameter_scheme()
        self.restore_default_button.setEnabled(bool(asset and self._default_scheme() and not self.has_pending_draft()))
        if scheme and scheme.get("structure_group") == "边坡支护":
            self.impact.setText("打开「坡面支护清单」设置支护类型、每延米用量和计量长度。")
            self.length_hint.clear()
            return
        for edit, hint in ((self.start_edit, self.start_hint), (self.end_edit, self.end_hint)):
            try:
                value = self._parse(edit.text())
                if asset and not asset["station_start"] <= value <= asset["station_end"]:
                    raise ValueError("超出对象范围")
                hint.setText(self._format(value))
                hint.setStyleSheet("color:#56788C;")
                edit.setStyleSheet("")
            except ValueError as error:
                hint.setText("请输入桩号" if not edit.text().strip() else str(error))
                hint.setStyleSheet("color:#AE493D;")
                edit.setStyleSheet("border:1px solid #CF8A7E;" if edit.text() else "")
        if not asset:
            self.impact.setText("未加载工程。可查看原图；加载工程后再指定桩号范围。")
            self.length_hint.clear()
            return
        if not scheme and not editing_current:
            self.impact.setText("请选择与当前工程对象对应的断面方案。")
            return
        if not self._preview_candidate and not self.has_pending_draft():
            self.impact.setText("修改参数后应用到所填桩号范围。" if editing_current else
                                "当前显示已采用的断面。无需特殊设置时可直接算量；有特殊地段时点击“添加特殊地段”，只填写该段起止桩号。")
            self.length_hint.clear()
            self.apply_button.setEnabled(not editing_current)
            return
        if not self.batch_check.isChecked() and (not self.start_edit.text().strip() or not self.end_edit.text().strip()):
            self.impact.setText("请填写应用参数的起止桩号。" if editing_current else
                                f"为「{scheme['title']}」填写特殊地段的起止桩号，例如 180 和 220；其余范围继续采用默认断面。")
            self.length_hint.clear()
            return
        try:
            ranges = self._ranges()
            overrides = self._collect_overrides()
            from 土石方计算.services.section_scheme_bindings import edit_current_section_parameters, preview_scheme_application
            reports = []
            for start, end in ranges:
                arguments = dict(route_id=asset["route_id"], asset_id=asset["asset_id"],
                                 station_start=start, station_end=end, overrides=overrides)
                if editing_current:
                    _, report = edit_current_section_parameters(self.updated_inputs, **arguments)
                else:
                    report = preview_scheme_application(self.updated_inputs, scheme=scheme, **arguments)
                reports.append(report)
            errors = [self._friendly_error(e) for report in reports for e in report.get("errors", [])]
            total = sum(end - start for start, end in ranges)
            self.length_hint.setText(f"共 {total:g} m" + (f" / {len(ranges)} 段" if len(ranges) > 1 else ""))
            if errors or any(not r.get("valid") for r in reports):
                self.impact.setText("请先修正：" + "；".join(errors[:3]))
                if self._preview_candidate and any("补齐参数" in error for error in errors):
                    self.parameters_toggle.setChecked(True)
                return
            text = (f"将 {self._format(ranges[0][0])} ～ {self._format(ranges[0][1])}" if len(ranges) == 1 else
                    f"将勾选的 {len(ranges)} 个区段") + f"，共 {total:g} m"
            text += "，应用当前参数修改。" if editing_current else f"，设为「{scheme['title']}」。"
            replaced_rows = [r for report in reports for r in report.get("replaced_ranges", []) if r.get("scheme_id")]
            replaced = len(replaced_rows)
            if replaced:
                examples = [f"{self._format(r['station_start'])}～{self._format(r['station_end'])}「{r.get('title', '')}」" for r in replaced_rows[:2]]
                text += f"\n替换 {replaced} 处：" + "、".join(examples) + "；未覆盖部分保留。"
            warnings = list(dict.fromkeys(str(w) for r in reports for w in r.get("warnings", [])))
            pending = list(dict.fromkeys("实际判为" + item.get("label", "对应工况") + "时需" +
                "、".join(self._parameter_label(path) for path in item.get("fields", []))
                for report in reports for item in report.get("pending_terrain_requirements", [])))
            if pending:
                text += "\n" + "；".join(pending[:2])
            elif warnings:
                text += "\n" + "；".join(warnings[:2])
            self.impact.setToolTip("\n".join(warnings + pending))
            self.impact.setText(text)
            self._report = reports
            self.apply_button.setEnabled(True)
        except (ValueError, TypeError, KeyError) as error:
            self.impact.setText(self._friendly_error(error))
            self.length_hint.clear()

    def _friendly_error(self, error):
        text = str(error)
        paths = set(self._parameter_edits) | _required_paths(self._scheme() or {})
        for path in sorted(paths, key=len, reverse=True):
            text = text.replace(path, self._parameter_label(path))
        return text

    def _show_impact(self, expanded):
        show = bool(expanded and self._report)
        self.impact_details.setVisible(show)
        self.impact_button.setText("收起应用影响" if show else "查看应用影响")
        if not show:
            return
        rows = []
        for report in self._report:
            for item in report.get("replaced_ranges", []):
                rows.append((f"{self._format(item['station_start'])}～{self._format(item['station_end'])}",
                             "断面方案", item.get("title", "未匹配"), self._scheme()["title"]))
            for item in report.get("field_changes", []):
                path = item["field"]
                values = [self._parameter_text(path, item[key]) if self._parameter_scale(path) == 1000
                          and isinstance(item.get(key), (float, int)) else _display(item.get(key))
                          for key in ("before", "after")]
                rows.append((f"{self._format(item['station_start'])}～{self._format(item['station_end'])}",
                             self._parameter_label(path), *values))
            for item in report.get("preserved_ranges", []):
                rows.append((f"{self._format(item['station_start'])}～{self._format(item['station_end'])}", "范围保留", "原设置", "保持原设置"))
        self.impact_details.setRowCount(len(rows))
        for row, values in enumerate(rows):
            for column, value in enumerate(values):
                self.impact_details.setItem(row, column, QTableWidgetItem(str(value)))

    def _collect_overrides(self):
        from 土石方计算.services.construction_rules import validate_u_angle

        overrides = copy.deepcopy(self._overrides)
        for path, edit in self._parameter_edits.items():
            if path in self._replacement_rows:
                overrides.update(self._replacement_rows[path].changes())
                continue
            if not edit.isEnabled():
                continue
            text = edit.text().strip()
            baseline = self._parameter_baseline.get(path)
            if not text:
                if baseline is not None or path in overrides:
                    raise ValueError(f"请填写{self._parameter_label(path)}，或恢复原值。")
                continue
            try:
                value = float(text) / self._parameter_scale(path)
                if not math.isfinite(value) or value < 0:
                    raise ValueError
            except ValueError:
                raise ValueError(f"{self._parameter_label(path)}应为不小于零的数值。") from None
            validate_u_angle(path, value)
            if baseline is not None and text == self._parameter_text(path, baseline):
                continue
            if baseline is None or abs(value - float(baseline)) > 1e-12:
                overrides[path] = value
        return overrides

    def _restore_net(self):
        for path in self._parameter_edits:
            if _net_field(path):
                self._overrides[path] = None
        self._preview_candidate = True
        self._record = None
        self._load_parameters()
        self._building = True
        self.net_override.setChecked(False)
        self._building = False
        self._net_mode_changed(False)
        self._update_impact()
        self._schedule_preview()

    def _advanced_parameters(self, initial_tab=None, *, focus_path=None):
        if not self._asset() or self._aqueduct_component_kind() != "body":
            return
        from .workbench_parameters import AssetParameterDialog, scheme_parameter_overrides
        asset = self._candidate_asset()
        scheme = self._parameter_scheme()
        body = _body_config(asset) is not None
        if body and (initial_tab == "结构参数" or focus_path in _ORDINARY_BODY_FIELDS):
            self._edit_aqueduct_body()
            return
        editor = AssetParameterDialog(asset, self, initial_page=initial_tab or "construction", show_scope=False,
                                      preview_scheme=scheme, **({"defer_preview": True} if body else {}))
        if initial_tab in ("施工参数", "construction") and (group := editor.parameter_groups.get("分级与分层（选填）")):
            group.setExpanded(True)
        if body:
            for name in ("断面尺寸", "结构厚度"):
                editor.parameter_groups[name].hide()
        if focus_path and hasattr(editor, "parameter_preview"):
            editor.parameter_preview.focus_parameter(focus_path)
        editor.setWindowTitle("区段构造参数 · " + (scheme or {}).get("title", "当前断面"))
        if editor.exec() == QDialog.Accepted:
            values = {path: change["after"] for path, change in editor.changed_fields.items()
                      if not body or path not in _ORDINARY_BODY_FIELDS}
            if not values:
                return
            self._overrides.update(scheme_parameter_overrides(editor.asset, values))
            self._preview_candidate = True
            self._load_parameters()
            self._update_impact()
            self._schedule_preview()
            self._notify_draft_changed()

    def _application_inputs(self):
        asset, scheme = self._asset(), self._parameter_scheme()
        editing_current = self._editing_current_structure()
        if not asset or not scheme and not editing_current:
            return copy.deepcopy(self.updated_inputs)
        from 土石方计算.services.section_scheme_bindings import apply_section_scheme, edit_current_section_parameters
        result = copy.deepcopy(self.updated_inputs)
        overrides = self._collect_overrides()
        for start, end in self._ranges():
            arguments = dict(route_id=asset["route_id"], asset_id=asset["asset_id"],
                             station_start=start, station_end=end, overrides=overrides)
            if editing_current:
                result, _ = edit_current_section_parameters(result, **arguments)
            else:
                result = apply_section_scheme(result, scheme=scheme, **arguments)
        if result.get("special_pipe_materials") and not editing_current:
            from 土石方计算.services.special_pipe_materials import (
                _is_pipe_scope_id, list_special_material_groups, set_special_material_mode, validate_special_pipe_materials,
            )
            ranges = self._ranges()
            for group in list_special_material_groups(result):
                if not group.get("source_groups") and group["route_id"] == asset["route_id"] and group["asset_id"] == asset["asset_id"] and any(
                        float(part["station_end"]) > start and float(part["station_start"]) < end
                        for part in group.get("parts", []) for start, end in ranges):
                    result = set_special_material_mode(result, group["group_id"], "station")
            if any(map(_is_pipe_scope_id, result["special_pipe_materials"]["groups"])):
                validate_special_pipe_materials(result, raise_on_error=True)
        return result

    def _apply(self):
        if self._aqueduct_component_kind() != "body":
            return
        if not self._preview_candidate:
            self._preview_candidate = True
            self._record = None
            self._load_parameters()
            self._update_impact()
            self._schedule_preview()
            self._notify_draft_changed()
        self._update_impact()
        if not self._report or not self.apply_button.isEnabled():
            return
        try:
            result = self._application_inputs()
        except (ValueError, TypeError, KeyError) as error:
            self.impact.setText("未应用：" + str(error))
            set_role(self.impact, "warning")
            self.impact.show()
            return
        asset = self._asset()
        identity = asset["route_id"], asset["asset_id"]
        from 土石方计算.services.transition_connections import adopt_edited_estimates
        adopt_edited_estimates(result, previous_inputs=self.updated_inputs)
        self.updated_inputs = result
        self.has_changes = True
        self._refresh_assets(identity)
        self.notice.setText("区段设置已更新，正式工程量需重新计算；附属项目按清单及缺项说明核对。")
        self._emit_inputs_applied()


    def _edit_slope_support(self):
        if not self._can_leave_draft():
            return
        from .slope_support_dialog import SlopeSupportDialog
        scheme = self._scheme() or {}
        code = str(scheme.get("scheme_id", ""))[-1:].upper()
        group = self._asset() or {}
        owner = (group["route_id"], group["asset_id"]) if getattr(self, "_workbench_navigation", False) and group else None
        dialog = SlopeSupportDialog(self.updated_inputs, self, initial_type=code if code in "ABCD" and code else "A", owner=owner)
        if dialog.exec() != QDialog.Accepted or dialog.updated_inputs == self.updated_inputs:
            return
        asset = self._asset()
        identity = (asset["route_id"], asset["asset_id"]) if asset else None
        self.updated_inputs = copy.deepcopy(dialog.updated_inputs)
        self.has_changes = True
        self._refresh_assets(identity)
        self.notice.setText(f"已保存 {len(self.updated_inputs.get('slope_support_rows', []))} 条支护长度记录，正式工程量需重新计算。")
        self._emit_inputs_applied()


    def _use_dn_envelope(self):
        if not self._can_leave_draft():
            return
        from 土石方计算.services.pipe_dimensions import use_nominal_pipe_envelope
        group = self._asset()
        if not group: return
        candidate = copy.deepcopy(self.updated_inputs)
        part_ids = {p["asset_id"] for p in group.get("parts", [])}
        removed = set()
        for route in candidate.get("networks", []):
            rid = str(route.get("route_id") or route.get("network_id") or route.get("name", ""))
            if rid != group["route_id"]: continue
            for asset in route.get("assets", []):
                if asset["asset_id"] not in part_ids: continue
                try:
                    use_nominal_pipe_envelope(asset)
                except (ValueError, TypeError) as error:
                    self.notice.setText("施工外径未更新：" + str(error))
                    return
                from 土石方计算.services.section_scheme_bindings import _get
                for key in ("missing_fields", "source_missing_fields"):
                    if key in asset:
                        asset[key] = [p for p in asset[key] if not isinstance(p, str) or _get(asset, p) is None]
                removed.update((asset["asset_id"], p["field"]) for p in asset.get("pipe_dn_replaced_assumptions", []))
        if "construction_assumptions" in candidate:
            candidate["construction_assumptions"] = [r for r in candidate["construction_assumptions"]
                if (r.get("asset_id"), r.get("field")) not in removed]
        if candidate == self.updated_inputs:
            self.notice.setText("当前施工外径已取公称直径或已知实际外径。")
            return
        self.updated_inputs = candidate
        self.has_changes = True
        self._refresh_assets((group["route_id"], group["asset_id"]))
        self.notice.setText("已采用公称直径作为施工外径。已知实际外径的管段沿用实际值，缺少壁厚的管段仅计管外土方。")
        self._emit_inputs_applied()

    def _schedule_preview(self):
        if self._building or self._closed:
            return
        self._epoch += 1
        self._preview_pending = True
        if self.view_mode.currentData() == "current" and self._same_section_frame():
            self.preview.set_frame_notice("更新中…")
        self._debounce.start()
        if self.runner.isRunning():
            self.runner.invalidate()

    def eventFilter(self, watched, event):
        if event.type() == QEvent.FocusIn and self.preview_stack.currentWidget() is self.model_view:
            path = watched.property("parameter_path")
            if path:
                self.model_view.focusParameter(path)
        return super().eventFilter(watched, event)

    def _focus_model_parameter(self, path):
        if self._inspection_mode:
            return
        self.parameters_toggle.setChecked(True)
        target = self._parameter_edits.get(path) or self._parameter_actions.get(path)
        if target is None and path.startswith("section.pipes[1]."):
            key = "section." + path.rsplit(".", 1)[1]
            target = self._parameter_edits.get(key)
            if target is not None:
                path = key
        for control in self._shared_dimensions:
            if target in control.fields and not control.separate.isChecked():
                target = control.value
                break
        if target is None:
            self._advanced_parameters(focus_path=path)
            return
        if self.parameter_scroll.widget().isAncestorOf(target):
            if not target.isVisibleTo(self.parameter_scroll) and self._extra_parameters and target.isEnabled():
                self._extra_parameters.setChecked(True)
            self.parameter_scroll.ensureWidgetVisible(target)
        if target.isEnabled():
            target.setFocus()
            if isinstance(target, QLineEdit):
                target.selectAll()
        elif _net_field(path):
            self.view_status.setText(_field_label(path) + "沿用导入值，可在参数栏勾选手动调整")
            self.net_override.setFocus()

    def _show_parametric_model(self):
        from 土石方计算.services.section_parameter_decisions import section_parameter_decisions
        from 土石方计算.services.section_scheme_bindings import draft_current_section_parameters, draft_section_scheme_fields

        self.preview_stack.setCurrentWidget(self.model_view)
        self.progress.clear()
        part = self._current_part() or {}
        scheme = self._parameter_scheme() or {}
        editing_current = self._editing_current_structure()
        mismatched = self._preview_candidate and not editing_current and part.get("section_type") not in scheme.get("section_types", ())
        if _body_config(part) is not None:
            self._show_adopted_body_model(part)
            return
        if not supports_parameter_section(part) or mismatched:
            self.model_view.show_message("请选择与本段结构匹配的断面型号，可在原图对照中查看图纸。")
            self.view_status.setText("选择断面型号")
            return
        fields = None
        overrides = {}
        if self._preview_candidate:
            try:
                overrides = self._collect_overrides()
                if editing_current:
                    part, fields = draft_current_section_parameters(part, overrides)
                else:
                    part, fields = draft_section_scheme_fields(part, scheme, overrides)
            except (ValueError, TypeError, KeyError) as error:
                self.model_view.show_message(str(error))
                self.view_status.setText("请核对本段参数")
                return
        else:
            scheme = (part.get("section_scheme_binding") or {}).get("scheme_snapshot") or {}
        decisions = section_parameter_decisions(part, scheme, overrides=overrides, resolved_fields=fields)
        pending = [path for path, decision in decisions.items() if decision["required"] and decision["missing"]]
        self.model_view.set_section_parameters(part, scheme, pending)
        label = ("参数修改预览" if editing_current else "待采用方案") if self._preview_candidate else "本段已采用"
        self.view_status.setText(label + (f" · 待补 {len(pending)} 项参数" if pending else " · 点击尺寸定位参数"))


    def _sync_station_controls(self):
        if self._aqueduct_component_kind() == "body":
            visible = self.view_mode.currentData() not in {"source", "model"}
        else:
            visible = len((self._asset() or {}).get("parts", ())) > 1
        for control in (self.station_label, self.station_edit, self.locate_button):
            control.setVisible(visible)

    def _view_mode_changed(self, *_):
        self.empty_terrain_actions.hide()
        if self._building:
            return
        if self._aqueduct_component_kind() != "body":
            self._schedule_preview()
            return
        mode = self.view_mode.currentData()
        self._sync_station_controls()
        if mode in {"source", "model"}:
            self._debounce.stop()
            self._epoch += 1
            self._preview_pending = False
            self.runner.invalidate()
            self._progress_timer.stop()
            self.progress.clear()
            if mode == "source":
                self._show_source()
            else:
                self._show_parametric_model()
        else:
            self.preview_stack.setCurrentWidget(self.preview)
            self._schedule_preview()

    def _source_reference(self, scheme=None):
        from 土石方计算.services.section_scheme_bindings import _preview_names
        scheme = scheme or self._parameter_scheme() or {}
        case = (self._record or {}).get("terrain_case", {})
        if case.get("source_preview") in _preview_names(scheme):
            return case["source_preview"]
        code = case.get("code")
        variants = scheme.get("terrain_variants", {})
        variant = variants.get(code, {}) if isinstance(variants, dict) else next((v for v in variants if v.get("condition") == code), {})
        return variant.get("source_preview") or scheme.get("source_preview")

    def _show_source(self):
        if _body_config(self._current_part()) is not None and not self._special_range_view:
            self._show_parametric_model()
            return
        self.preview_stack.setCurrentWidget(self.preview)
        adopted = self._parameter_scheme()
        scheme = adopted or self._scheme() or {}
        status = self.preview.show_scheme_drawing(scheme, self._source_reference(scheme),
            self.library_path.parent, self.updated_inputs.get("input_files", []))
        if not adopted and scheme and self._asset():
            status = "参考原图 · " + status
        self.view_status.setText(status)

    def _same_section_frame(self):
        return self.preview.section_record is not None and getattr(self, "_frame_identity", None) == self._active_asset_identity

    def _preview_problem(self, text):
        if self._same_section_frame():
            self.preview.set_frame_notice("当前输入待修正 · 显示上次有效断面")
            self.view_status.setText(text)
        else:
            self.preview.show_message(text)

    def _start_preview(self):
        if self._closed:
            return
        component_view = self._aqueduct_component_kind() != "body"
        self.empty_terrain_actions.setVisible(not component_view and self.view_mode.currentData() == "current"
                                             and self._preview_callback is None)
        if component_view and getattr(self, "_stale_component", False):
            self._preview_pending = False
            self.preview_stack.setCurrentWidget(self.stale_panel)
            self.progress.clear()
            return
        if component_view and getattr(self, "_workbench_navigation", False):
            self._preview_pending = False
            self._show_aqueduct_page(self._current_part(), self._aqueduct_component_kind(),
                                     self._valid_station() is not None)
            return
        if self.view_mode.currentData() == "model" and not component_view:
            self._preview_pending = False
            self._show_parametric_model()
            return
        self.preview_stack.setCurrentWidget(self.preview)
        if self.runner.isRunning():
            self._preview_pending = True
            return
        self._preview_pending = False
        if self.view_mode.currentData() == "source" and not component_view:
            self._show_source()
            return
        asset = self._asset()
        if not asset:
            self.preview.show_message("未加载工程。请先加载水面线和地形；原图对照仍可浏览。")
            return
        if component_view and (self._current_part() or {}).get("section_type") not in {"aqueduct_u", "aqueduct_rectangular"}:
            self.preview.show_message("当前工程对象不是渡槽。请先选择实际渡槽工程对象，再查看排架柱或扩大基础。")
            self.view_status.setText("渡槽构件分类浏览")
            return
        station = self._valid_station()
        if station is None:
            self._preview_problem("请输入当前对象范围内的查看桩号。")
            return
        if self._preview_callback is None:
            self.preview.show_message("尚未加载当前工程地形，无法生成实际施工断面。\n原图对照可正常查看。")
            self.view_status.setText("当前施工断面待地形数据")
            return
        try:
            candidate = self._application_inputs() if self._preview_candidate and not component_view and not self._material_length_view() else copy.deepcopy(self.updated_inputs)
        except (ValueError, TypeError, KeyError) as error:
            self._preview_problem("候选断面待完善：" + self._friendly_error(error))
            return
        epoch, asset_id, side = self._epoch, asset["asset_id"], self.side_choice.currentData()
        route_id = asset["route_id"]
        navigation_preview = epoch == self._component_navigation_epoch
        callback = self._preview_callback
        self._clock.start()
        self._progress_timer.start()
        self.progress.setText(f"正在生成 {self._format(station)} 施工断面…")
        if self._same_section_frame():
            self.preview.set_frame_notice("更新中…")
            self.view_status.setText("更新中…")
        else:
            self.preview.show_message("正在读取该桩地形并生成施工断面…")
        self.cancel_preview_button.show()
        self.cancel_preview_button.setEnabled(True)
        def work(token):
            token.raise_if_cancelled()
            import inspect
            kwargs = {"side": side}
            parameters = inspect.signature(callback).parameters
            if "token" in parameters:
                kwargs["token"] = token
            if "route_id" in parameters:
                kwargs["route_id"] = route_id
            result = callback(candidate, asset_id, station, **kwargs)
            token.raise_if_cancelled()
            return result
        def done(record):
            if epoch == self._epoch and not self._closed:
                self._record = record
                if (not navigation_preview and not component_view
                        and self.focusWidget() not in self._parameter_edits.values()
                        and not self._has_parameter_draft()):
                    self._load_parameters()
                if self.view_mode.currentData() == "source" and not component_view:
                    self._show_source()
                else:
                    self._show_record(record)
                self.progress.setText("当前桩预览已完成 · 工程量尚未重新计算" if self.has_changes or (self._preview_candidate and not component_view) else "当前桩预览已完成")
        def failed(error):
            if epoch == self._epoch and not self._closed:
                self._preview_problem("当前断面无法生成：" + self._friendly_error(error))
                self.progress.clear()
        self.runner.submit(work, on_success=done, on_error=failed,
                           on_cancelled=lambda: self.progress.setText("预览已取消"))

    def _show_record(self, record):
        self._frame_identity = self._active_asset_identity
        self.preview_stack.setCurrentWidget(self.preview)
        part = record.get("effective_asset") or self._current_part() or {}
        reference = (part.get("design_profile") or {}).get("reference") or (part.get("alignment") or {}).get("elevation_reference")
        self.preview.set_section(record, elevation_reference=reference)
        case = record.get("terrain_case", {})
        label = case.get("label") or ""
        component = self._aqueduct_component_kind()
        state = (("排架柱" if component == "columns" else "扩大基础") + " · 当前实际区段断面" if component != "body"
                 else "候选预览 · 未应用" if self._preview_candidate else "当前已采用断面")
        self.view_status.setText(state + "  " + self._format(record["station"]) + (" · " + label + "（地形自动）" if label else ""))

    def _update_elapsed(self):
        if self.runner.isRunning():
            self.progress.setText(f"正在生成当前桩施工断面… 已用 {self._clock.elapsed() // 1000} 秒")

    def _runner_changed(self, running):
        if not running:
            self._progress_timer.stop()
            self.cancel_preview_button.hide()
            if self._preview_pending and not self._closed:
                self._debounce.start(20)

    def _cancel_preview(self):
        self._preview_pending = False
        self._debounce.stop()
        self.runner.cancel()
        self.progress.setText("正在取消当前桩预览…")
        if self._same_section_frame():
            self.preview.set_frame_notice("已取消更新 · 显示上次有效断面")
        self.cancel_preview_button.setEnabled(False)

    def _dispose(self, *_):
        self._closed = True
        if hasattr(self, "assembly_panel"):
            self.assembly_panel.cancel_estimate()
        self._debounce.stop()
        self._progress_timer.stop()
        self.runner.invalidate()

    def dispose_workspace(self):
        """Called by the owner only when replacing the project or closing it."""
        self._dispose()

    def closeEvent(self, event):
        self._dispose()
        super().closeEvent(event)
