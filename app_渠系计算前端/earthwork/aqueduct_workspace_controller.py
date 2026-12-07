"""渡槽工作区的槽身、排架基础、计量范围与项目提交。"""
import copy

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QDialog, QDialogButtonBox
from .aqueduct_scope import AQUEDUCT_TYPES
from .construction_parameter_form import _BodyDrawingArea, _BodyFrameAlignment, _body_config
from .theme import set_role


class AqueductWorkspaceController:
    def _aqueduct_component_kind(self):
        if getattr(self, "_workbench_navigation", False):
            part = self._current_part()
            if not part or part.get("section_type") not in AQUEDUCT_TYPES:
                return "body"
            component = self.aqueduct_component_choice.currentData()
            return "columns" if component == "foundation" else component or "body"
        return self.aqueduct_component_choice.currentData() if self.structure_choice.currentText() == "渡槽" else "body"

    def _aqueduct_component_changed(self, *_):
        if self._building:
            return
        self._update_aqueduct_component_ui()
        # Navigation queries actual adopted geometry while preserving the
        # independent, possibly unfinished body-scheme candidate and its fields.
        self._schedule_preview()
        self._component_navigation_epoch = self._epoch

    def _update_aqueduct_component_ui(self):
        workbench = getattr(self, "_workbench_navigation", False)
        selected_part = self._current_part() or {}
        aqueduct = selected_part.get("section_type") in {"aqueduct_u", "aqueduct_rectangular"} if workbench else self.structure_choice.currentText() == "渡槽"
        component = self._aqueduct_component_kind()
        body = component == "body"
        self.aqueduct_component_panel.setVisible(aqueduct)
        self.aqueduct_component_spacer.setVisible(aqueduct and not body)
        self.aqueduct_component_details.setVisible(aqueduct and not body)
        scope = workbench and aqueduct and component == "scope"
        if workbench:
            self.substructure_panel.setVisible(aqueduct and not body and not scope)
        self.frame_button.setVisible(aqueduct and not body and not scope)
        self.aqueduct_manual_button.setVisible(aqueduct and not body and not workbench)
        if workbench:
            self.scheme_bar_label.setText("当前方案")
            self.frame_button.setText("编辑排架与基础…" if selected_part.get("section",{}).get("aqueduct_frame_layout")
                                      else "配置排架与基础…")
        else:
            self.frame_button.setText("设置扩大基础…" if component == "foundation" else "设置排架柱…")
        self.scheme_header.setText(("") + ("槽身工况与构造方案" if aqueduct else "工况与构造方案"))
        for widget in (self.scheme_header, self.scheme_list, self.terrain_hint, self.support_button,
                       self.dn_button, self.view_selector, self.description, self.parameters_toggle,
                       self.ranges_toggle, self.add_special_button, self.restore_default_button,
                       self.batch_check, self.start_label, self.start_edit,
                       self.start_hint, self.end_label, self.end_edit, self.end_hint, self.length_hint,
                       self.impact, self.impact_button, self.apply_button):
            widget.setVisible(body)
        self.parameters_toggle.setVisible(False)
        self.parameter_panel.setVisible(body)
        self.range_panel.setVisible(body)
        self.source_review.setVisible(body and bool((self._parameter_scheme() or {}).get("source_review_required")))
        self.restore_default_button.setVisible(body and self._default_scheme() is not None)
        part = selected_part
        try:
            station = self._parse(self.station_edit.text())
            if not part or not part["station_start"]-1e-8 <= station <= part["station_end"]+1e-8:
                part = None
        except (TypeError, ValueError):
            part = None
        editable = bool(aqueduct and not body and part and part.get("section_type") in {"aqueduct_u", "aqueduct_rectangular"})
        self.frame_button.setEnabled(editable)
        self.copy_substructure.setVisible(bool(editable and (part.get("section", {}).get("aqueduct_frame_layout") or {}).get("schema_version") == 2))
        self.foundation_card.hide()
        self.aqueduct_manual_button.setEnabled(editable)
        stale = []
        if workbench and aqueduct and selected_part.get("section", {}).get("aqueduct_frame_layout"):
            from 土石方计算.services.aqueduct_frames import frame_source_changes, _height_terrain_basis
            owner = next((n for n in self.updated_inputs.get("networks", ())
                          if str(n.get("route_id") or n.get("network_id")) == self.selected_route_id()), {})
            if self._terrain is not None and self._terrain_basis_cache is None:
                self._terrain_basis_cache = _height_terrain_basis(self._terrain)
            previous = getattr(self, "_frame_source_status", None)
            if (previous is None or previous[0] is not selected_part or previous[1] is not self._terrain_basis_cache
                    or previous[2] is not owner.get("alignment")):
                stale = frame_source_changes(selected_part, alignment=owner.get("alignment"), terrain_basis=self._terrain_basis_cache)
                self._frame_source_status = selected_part, self._terrain_basis_cache, owner.get("alignment"), stale
            else:
                stale = previous[3]
        if not editable:
            self.aqueduct_component_summary.setText("仅浏览渡槽构件分类。请先选择实际渡槽工程对象，并定位其有效桩号区段。")
        else:
            section = part.get("section", {})
            saved = section.get("aqueduct_frame_layout") or {}
            snapshot = saved.get("generated_snapshot") or {}
            members = section.get("discrete_components") or []
            columns = snapshot.get("columns") or []
            foundations = sum(bool(member.get("generated_aqueduct_foundation_member")) for member in members)
            summary = (f"当前实际区段：{part.get('name') or part['asset_id']}\n"
                       f"{self._format(part['station_start'])} ～ {self._format(part['station_end'])}\n")
            if saved.get("schema_version") == 2 and snapshot.get("piers"):
                from .aqueduct_substructure_summary import substructure_summaries
                support, foundation = substructure_summaries(part)
                summary += support
                self.foundation_summary.setText(foundation)
                self.foundation_card.show()
            elif saved:
                rows = len({column.get("station") for column in columns})
                summary += f"排架 {rows} 排 · 柱 {len(columns)} 根 · 扩大基础 {foundations} 座"
                heights = [column["height_m"] for column in columns if column.get("height_m") is not None]
                if heights:
                    summary += f" · 柱高 {min(heights):g}～{max(heights):g} m"
                weathering = saved.get("weathering_foundation") or {}
                if weathering:
                    layer = "强风化" if weathering.get("bearing_layer") == "strong" else "弱风化"
                    top = weathering.get("strong_top_depth_m" if layer == "强风化" else "strong_bottom_depth_m")
                    if top is not None:
                        summary += f"\n{layer}持力层顶埋深 {top:g} m，基底进入 {weathering['embedment_m']:g} m"
                if foundations:
                    volume = sum(row.get("foundation_volume_m3", 0.) for row in snapshot.get("foundations", ()))
                    summary += f"\n基础混凝土 {volume:g} m³"
                    result = self.quantity_result() or {}
                    pits = [row for row in result.get("rows", ()) if row.get("generated_aqueduct_foundation")
                            and row.get("parent_route_id") == self.selected_route_id()
                            and row.get("parent_component_id") in {
                                member["component_id"] for member in members if member.get("generated_aqueduct_foundation_member")}]
                    if pits:
                        cut = sum(row["excavation_volume"] for row in pits)
                        fill = sum(row["backfill_volume"] for row in pits)
                        summary += f" · 基坑开挖 {cut:.3f} m³ · 回填 {fill:.3f} m³"
                    else:
                        summary += " · 基坑挖填待算"
            else:
                summary += ("尚未配置排架与基础。按槽身布跨或施工图桩号建立支承，逐墩选用构造模板。"
                            if workbench else "尚未配置排架与基础。")
            self.aqueduct_component_summary.setText(summary)
            if workbench:
                self.aqueduct_component_summary.setMinimumHeight(
                    self.aqueduct_component_summary.fontMetrics().lineSpacing() * (summary.count("\n")+1) + 4)
        self._update_material_mode_ui()
        self._update_inspection_ui()
        self._update_body_panel(selected_part, part is not None, body)
        self.frame_alignment.set_asset(selected_part if editable else {}, self._format)
        content = self.parameter_scroll.widget()
        alignment = content.findChild(_BodyFrameAlignment) if content is not None else None
        if alignment is not None:
            alignment.set_asset(selected_part if part and body else {}, self._format)
        if workbench:
            set_role(self.frame_button, "secondary" if stale else "primary")
            for summary_label in (self.aqueduct_component_summary, self.foundation_summary, self.pit_summary):
                set_role(summary_label, "muted" if stale else "")
            if stale:
                self.aqueduct_component_summary.setText("刷新前旧快照 · " + self.aqueduct_component_summary.text())
            if aqueduct and selected_part:
                from .aqueduct_scope import aqueduct_overview, waterstop_status
                owner = next((n for n in self.updated_inputs.get("networks", ())
                              if str(n.get("route_id") or n.get("network_id") or n.get("name", "")) == self.selected_route_id()), {})
                body_text, lower_text, _ = aqueduct_overview(selected_part, alignment=owner.get("alignment"))
                self.aqueduct_completion.setText(
                    f"① 上部槽身 · {body_text}　② 下部排架与基坑 · {lower_text}　③ 附属与范围 · {waterstop_status(selected_part)}")
                self.aqueduct_completion.show()
                layout_cfg = (selected_part.get("section") or {}).get("aqueduct_frame_layout") or {}
                self.aqueduct_legacy_banner.setVisible(bool(layout_cfg and layout_cfg.get("schema_version") != 2))
            else:
                self.aqueduct_completion.hide()
                self.aqueduct_legacy_banner.hide()
            self._set_channel_tabs(selected_part, component, stale)
            self._stale_component = bool(editable and stale and not scope)
            if self._stale_component:
                self.stale_message.setText("、".join(stale) + "已变化，请按当前资料刷新排架与基础。")
                self.regenerate_button.setText("按当前资料刷新取高")
                self.preview_stack.setCurrentWidget(self.stale_panel)
                self.progress.clear()
                self.view_status.setText("排架与基础需重新生成")
            elif aqueduct and not body:
                self._show_aqueduct_page(selected_part, component, editable, stale=bool(stale))
            elif self.preview_stack.currentWidget() in (self.stale_panel, self.scope_panel, self.assembly_panel):
                self.preview_stack.setCurrentWidget(self.preview)
            for button in self.zoom_buttons:
                button.setVisible(body)
            self.view_status.setVisible(body or self._stale_component)
        self._sync_station_controls()

    def _configure_frames_from_scope(self, category):
        self.channel_tabs.setCurrentIndex(1)
        self._edit_aqueduct_frames("foundation" if category == "foundation" else "columns",
                                   initial_field="top_interface.bearing_pad_count" if category == "support" else None)

    def _configure_body_from_scope(self):
        self.channel_tabs.setCurrentIndex(0)
        self._edit_aqueduct_body()

    def _show_aqueduct_page(self, part, component, editable, *, stale=False):
        self.progress.clear()
        if component == "scope":
            self.scope_panel.set_asset(part, self.selected_route_id(), self.quantity_result(), stale=stale)
            self.scope_panel.setEnabled(editable)
            self.preview_stack.setCurrentWidget(self.scope_panel)
            self.view_status.setText("附属分项与计量范围")
            return
        owner = next((n for n in self.updated_inputs.get("networks", ())
                      if str(n.get("route_id") or n.get("network_id") or n.get("name", "")) == self.selected_route_id()), {})
        self.preview_stack.setCurrentWidget(self.assembly_panel)
        self.assembly_panel.set_asset(part, self._terrain, owner.get("alignment"),
                                      self._valid_station() if editable else part["station_start"], self._format,
                                      route_id=self.selected_route_id())
        self.assembly_panel.configure_button.setEnabled(editable)
        self.assembly_panel.show_pit_quantities(self.quantity_result(), self.selected_route_id())
        self.view_status.setText("排架、基础与基坑")

    def _display_pit_quantities(self, text):
        self.pit_summary.setText(text)
        self.pit_summary.setVisible(bool(text))

    def _display_selected_pier(self, index):
        rows = self.assembly_panel.rows
        self.pier_summary.setVisible(0 <= index < len(rows))
        if 0 <= index < len(rows):
            row = rows[index]
            self.pier_summary.setText(f"当前 {self.assembly_panel.choice.currentText()}\n{row['preset']['name']}")

    def apply_waterstop_draft(self):
        group = self._asset() or {}
        drafts = self.scope_panel.export_draft(group)
        for part in group.get("parts", ()):
            if part.get("asset_id") not in drafts:
                continue
            self.station_edit.setText(self._format((part["station_start"] + part["station_end"]) / 2))
            self.aqueduct_component_choice.setCurrentIndex(self.aqueduct_component_choice.findData("scope"))
            self._update_aqueduct_component_ui()
            if not self.scope_panel.generate.isEnabled() or not self.scope_panel._save_waterstop(True):
                return False
        return True

    def _apply_aqueduct_scope(self, updated, message):
        part = self._current_part()
        if part and self._aqueduct_component_kind() == "scope" and self._valid_station() is not None:
            self._commit_aqueduct_part(part, updated, "scope", message)

    def _edit_aqueduct_accessories(self):
        from .workbench_parameters import AssetParameterDialog
        part = self._current_part()
        if not part or self._valid_station() is None:
            return
        dialog = AssetParameterDialog(part, self, initial_page="渡槽附属构件", show_scope=False, defer_preview=True)
        for index in range(dialog.tabs.count()):
            dialog.tabs.setTabVisible(index, dialog.tabs.tabText(index) in {"渡槽附属构件", "其他分项计量"})
        if dialog.exec() == QDialog.Accepted:
            updated = copy.deepcopy(part)
            for key in ("discrete_components", "quantity_rules"):
                new = dialog.asset["section"].get(key, [])
                if new != dialog.original_asset["section"].get(key, []):
                    updated["section"][key] = new
            from 土石方计算.services.aqueduct_body_takeoff import validate_body_components
            try:
                if _body_config(updated):
                    validate_body_components(updated)
            except ValueError as error:
                self.notice.setText(str(error))
            else:
                self._apply_aqueduct_scope(updated, "手工构件与分项已更新。")
        dialog.deleteLater()

    def _update_body_panel(self, part, valid_station, body):
        workbench = getattr(self, "_workbench_navigation", False)
        body_page = body and part.get("section_type") in AQUEDUCT_TYPES and not self._special_range_view
        simple_name = "简化矩形断面" if part.get("section_type") == "aqueduct_rectangular" else "简化 U 形断面"
        self.body_mode.setTabText(0, simple_name)
        editing = body_page and not self._inspection_mode
        adopted = body_page and _body_config(part) is not None
        for control in (self.body_mode_label, self.body_mode, self.aqueduct_body_button):
            control.setVisible(editing)
        self.body_mode.setEnabled(valid_station)
        blocked = self.body_mode.blockSignals(True)
        self.body_mode.setCurrentIndex(1 if adopted else 0)
        self.body_mode.blockSignals(blocked)
        self.simple_body_button.hide()
        self.simple_body_button.setEnabled(valid_station)
        self.aqueduct_body_button.setEnabled(valid_station)
        self.aqueduct_body_button.setText("编辑槽身尺寸与布跨…" if adopted else "启用施工图槽身算量…")
        self.copy_body_button.setVisible(bool(editing and adopted and self._has_body_copy_targets(part)))
        self.copy_body_button.setEnabled(valid_station)
        if editing:
            self.parameter_panel.show()
            self.parameters_toggle.hide()
            self.parameter_heading.setText(simple_name + "参数")
        self.parameter_heading.setVisible(not adopted)
        self.advanced_parameters_button.setVisible(workbench and not adopted)
        self.structure_parameters_button.setVisible(not workbench and not adopted)
        self.construction_parameters_button.setVisible(not workbench and not adopted)
        source_row = self.view_mode.findData("source")
        self.view_mode.model().item(source_row).setEnabled(not adopted)
        self.view_mode.view().setRowHidden(source_row, adopted)
        if hasattr(self, "view_tabs"):
            self.view_tabs.setTabVisible(source_row, not adopted)
        if adopted and self.view_mode.currentData() == "source":
            self.view_mode.setCurrentIndex(self.view_mode.findData("model"))
        if adopted:
            for control in (self.scheme_header, self.scheme_list, self.description, self.terrain_hint,
                            self.source_review, self.advanced_parameters_button, self.impact_button,
                            self.apply_button, self.discard_draft_button):
                control.hide()
            if not self._inspection_mode:
                self.inline_options.hide()
            if not workbench:
                for control in (self.ranges_toggle, self.add_special_button, self.restore_default_button,
                                self.batch_check, self.range_panel, self.start_label, self.start_edit,
                                self.start_hint, self.end_label, self.end_edit, self.end_hint, self.length_hint):
                    control.hide()
        
    def _body_mode_changed(self, index):
        part = self._current_part() or {}
        adopted = _body_config(part) is not None
        # The editor owns a draft. Keep showing the applied mode until it is accepted.
        blocked = self.body_mode.blockSignals(True)
        self.body_mode.setCurrentIndex(int(adopted))
        self.body_mode.blockSignals(blocked)
        if index != int(adopted):
            if index == 1:
                self._edit_aqueduct_body()
            else:
                self._switch_to_simple_body()

    def _switch_to_simple_body(self):
        if not self._can_leave_draft():
            return
        station = self._valid_station()
        if station is None:
            return
        part = self._current_part(station)
        if _body_config(part) is None or not part["station_start"] <= station <= part["station_end"]:
            return
        updated = copy.deepcopy(part)
        updated["section"]["archived_aqueduct_body"] = updated["section"].pop("aqueduct_body")
        self._commit_aqueduct_part(part, updated, "body", "本区段已切换回简化断面。")

    def _restore_aqueduct_component(self, component):
        self.aqueduct_component_choice.blockSignals(True)
        self.aqueduct_component_choice.setCurrentIndex(max(0, self.aqueduct_component_choice.findData(component)))
        self.aqueduct_component_choice.blockSignals(False)
        self._update_aqueduct_component_ui()

    def _updated_aqueduct_inputs(self, source_key, updated, copies, project_presets):
        """Stage source, selected target bodies and the project catalog in one snapshot."""
        from 土石方计算.services.section_scheme_bindings import _route

        expected = {source_key, *copies}
        found = set()
        networks = []
        changed = False
        for route in self.updated_inputs.get("networks", []):
            route_id = _route(route)
            assets = list(route.get("assets", ()))
            route_changed = False
            for index, original in enumerate(assets):
                key = route_id, str(original.get("asset_id", ""))
                if key not in expected:
                    continue
                if key in found:
                    raise ValueError("渡槽区段标识重复，请核对目标后重新应用。")
                found.add(key)
                if key == source_key:
                    replacement = updated
                else:
                    replacement = {**original, "section": {**original.get("section", {}), "aqueduct_body": copies[key]}}
                    layout = replacement["section"].get("aqueduct_frame_layout") or {}
                    if layout.get("generated_snapshot"):
                        from 土石方计算.services.aqueduct_frames import frame_sources_changed, generate_aqueduct_frames
                        if frame_sources_changed(replacement, alignment=route.get("alignment"), terrain_basis=self._terrain_basis_cache):
                            if self._terrain is None:
                                raise ValueError("请先导入地形，以便同步刷新目标渡槽的排架与基础。")
                            replacement = generate_aqueduct_frames(replacement, self._terrain, alignment=route.get("alignment"))
                if replacement != original:
                    assets[index] = copy.deepcopy(replacement)
                    route_changed = True
            networks.append({**route, "assets": assets} if route_changed else route)
            changed |= route_changed
        if found != expected:
            raise ValueError("所选渡槽区段已变化，请重新打开预演。")
        presets_changed = project_presets is not None and project_presets != self.updated_inputs.get("aqueduct_body_presets", [])
        if not changed and not presets_changed:
            return self.updated_inputs
        result = {**self.updated_inputs, "networks": networks}
        if presets_changed:
            result["aqueduct_body_presets"] = copy.deepcopy(project_presets)
        return result

    def _commit_aqueduct_part(self, part, updated, component, notice, *, copied_bodies=None, project_presets=None, prepared_inputs=None):
        group = self._asset()
        if not group:
            return
        key = group["route_id"], str(part["asset_id"])
        try:
            result = prepared_inputs if prepared_inputs is not None else self._updated_aqueduct_inputs(key, updated, copied_bodies or {}, project_presets)
        except ValueError as exc:
            self.notice.setText(str(exc))
            return
        if result is self.updated_inputs:
            return
        draft = {"station": self.station_edit.text(), "side": self.side_choice.currentIndex(),
            "start": self.start_edit.text(), "end": self.end_edit.text(), "batch": self.batch_check.isChecked(),
            "ranges_open": self.ranges_toggle.isChecked(), "parameters_open": self.parameters_toggle.isChecked(),
            "view_mode": self.view_mode.currentIndex(), "scheme_id": (self._scheme() or {}).get("scheme_id"),
            "overrides": copy.deepcopy(self._overrides), "candidate": self._preview_candidate,
            "explicit_scheme": self._explicit_scheme,
            "parameter_edits": self._parameter_edits, "parameter_baseline": self._parameter_baseline,
            "parameter_widget": self.parameter_scroll.takeWidget(), "net_override": self.net_override.isChecked(),
            "review_checked": self.source_review.isChecked(), "description": self.description.text(),
            "description_tip": self.description.toolTip(), "report": self._report,
            "impact": self.impact.text(), "impact_tip": self.impact.toolTip(),
            "range_hints": [(widget.text(), widget.styleSheet()) for widget in (self.start_hint, self.end_hint, self.length_hint)],
            "range_styles": (self.start_edit.styleSheet(), self.end_edit.styleSheet()),
            "apply_enabled": self.apply_button.isEnabled(), "apply_text": self.apply_button.text(),
            "checked_ranges": {(item.data(Qt.UserRole).get("asset_id"), item.data(Qt.UserRole).get("station_start"),
                item.data(Qt.UserRole).get("station_end")) for row in range(self.ranges_table.rowCount())
                if (item := self.ranges_table.item(row, 0)).checkState() == Qt.Checked}}
        self.updated_inputs = result
        self.has_changes = True
        self._refresh_assets((group["route_id"], group["asset_id"]))
        # Rebuilding asset rows must not move a component edit to another part
        # or discard the independently unfinished body-scheme form.
        self._building = True
        self.station_edit.setText(draft["station"])
        self.side_choice.setCurrentIndex(draft["side"])
        self.start_edit.setText(draft["start"])
        self.end_edit.setText(draft["end"])
        self.batch_check.setChecked(draft["batch"])
        self.ranges_toggle.setChecked(draft["ranges_open"])
        self.parameters_toggle.setChecked(draft["parameters_open"])
        self.view_mode.setCurrentIndex(draft["view_mode"])
        self.scheme_list.blockSignals(True)
        for row, scheme in enumerate(self._visible_schemes):
            if scheme.get("scheme_id") == draft["scheme_id"]:
                self.scheme_list.setCurrentRow(row)
                break
        self.scheme_list.blockSignals(False)
        self.ranges_table.blockSignals(True)
        for row in range(self.ranges_table.rowCount()):
            item = self.ranges_table.item(row, 0)
            data = item.data(Qt.UserRole)
            item.setCheckState(Qt.Checked if (data.get("asset_id"), data.get("station_start"), data.get("station_end")) in draft["checked_ranges"] else Qt.Unchecked)
        self.ranges_table.blockSignals(False)
        fresh = self.parameter_scroll.takeWidget()
        if fresh:
            fresh.deleteLater()
        self.parameter_scroll.setWidget(draft["parameter_widget"])
        self._parameter_edits = draft["parameter_edits"]
        self._parameter_baseline = draft["parameter_baseline"]
        self.net_override.blockSignals(True)
        self.net_override.setChecked(draft["net_override"])
        self.net_override.blockSignals(False)
        self.source_review.blockSignals(True)
        self.source_review.setChecked(draft["review_checked"])
        self.source_review.blockSignals(False)
        self._overrides = draft["overrides"]
        self._preview_candidate = draft["candidate"]
        self._explicit_scheme = draft["explicit_scheme"]
        self._record = None
        self._report = draft["report"]
        self.description.setText(draft["description"])
        self.description.setToolTip(draft["description_tip"])
        self.impact.setText(draft["impact"])
        self.impact.setToolTip(draft["impact_tip"])
        for widget, (text, style) in zip((self.start_hint, self.end_hint, self.length_hint), draft["range_hints"]):
            widget.setText(text)
            widget.setStyleSheet(style)
        for widget, style in zip((self.start_edit, self.end_edit), draft["range_styles"]):
            widget.setStyleSheet(style)
        self.apply_button.setEnabled(draft["apply_enabled"])
        self.apply_button.setText(draft["apply_text"])
        self._building = False
        if _body_config(part) != _body_config(updated):
            self._load_parameters()
            self._update_impact()
            self._update_inspection_values()
        self._restore_aqueduct_component(component)
        self._schedule_preview()
        self._component_navigation_epoch = self._epoch
        self.notice.setText(notice)
        self._emit_inputs_applied()

    def _copy_substructure(self):
        from .aqueduct_substructure_copy import CopySubstructureDialog
        from 土石方计算.services.section_scheme_bindings import _route
        if not self._can_write_aqueduct_batch():
            return
        source = self._current_part()
        if not source or self._terrain is None:
            self.notice.setText("请先导入地形并配置来源渡槽的排架与基础。")
            return
        dialog = CopySubstructureDialog(self.updated_inputs,source,self.selected_route_id(),self._terrain,self)
        if dialog.exec() == QDialog.Accepted and dialog.selected_assets:
            group = self._asset()
            selected = dialog.selected_assets
            self.updated_inputs = {**self.updated_inputs,"networks":[{**route,"assets":[
                selected.get((_route(route),str(a.get("asset_id"))),a) for a in route.get("assets",())]}
                for route in self.updated_inputs.get("networks",())]}
            self.has_changes = True
            self._refresh_assets((group["route_id"],group["asset_id"]))
            self._restore_aqueduct_component("columns")
            self.notice.setText(f"已将下部结构参数应用到 {len(selected)} 个目标区段。")
            self._emit_inputs_applied()
        dialog.deleteLater()

    def _can_write_aqueduct_batch(self):
        return self.navigate_with_draft() if self.navigate_with_draft else self._can_leave_draft()

    def _refresh_all_stale_frames(self):
        from 土石方计算.services.aqueduct_frames import frame_sources_changed, generate_aqueduct_frames
        from 土石方计算.services.section_scheme_bindings import _route
        if not self._can_write_aqueduct_batch():
            return
        if self._terrain is None:
            self.stale_message.setText("请先在第 1 步导入地形。")
            return
        replacements = []
        networks = []
        route_id = self.selected_route_id()
        for route in self.updated_inputs.get("networks", ()):
            if _route(route) != route_id:
                networks.append(route)
                continue
            assets = []
            for part in route.get("assets", ()):
                if frame_sources_changed(part, alignment=route.get("alignment"), terrain_basis=self._terrain_basis_cache):
                    try:
                        part = generate_aqueduct_frames(part, self._terrain, alignment=route.get("alignment"))
                    except ValueError as error:
                        self.stale_message.setText(f"{part.get('name') or part['asset_id']}：{error}")
                        return
                    replacements.append(part)
                assets.append(part)
            networks.append({**route,"assets":assets})
        if replacements:
            group = self._asset()
            self.updated_inputs = {**self.updated_inputs, "networks":networks}
            self.has_changes = True
            self._refresh_assets((group["route_id"],group["asset_id"]))
            self._restore_aqueduct_component("columns")
            self.notice.setText(f"已按当前资料刷新本线路 {len(replacements)} 个渡槽区段的排架与基础。")
            self._emit_inputs_applied()

    def _regenerate_aqueduct_frames(self):
        from 土石方计算.services.aqueduct_frames import generate_aqueduct_frames
        part = self._current_part()
        if not getattr(self, "_stale_component", False) or not part:
            return
        route = next((item for item in self.updated_inputs.get("networks", ())
                      if str(item.get("route_id") or item.get("network_id")) == self.selected_route_id()), {})
        try:
            updated = generate_aqueduct_frames(part, self._terrain, alignment=route.get("alignment"))
        except ValueError as error:
            self.stale_message.setText(str(error))
            return
        self._commit_aqueduct_part(part, updated, self._aqueduct_component_kind(), "排架与基础已按当前资料重新生成。")

    def _has_body_copy_targets(self, part):
        from 土石方计算.services.aqueduct_body_copy import copy_body_targets

        return bool(copy_body_targets(self.updated_inputs, part, source_route_id=self.selected_route_id()))

    def _preview_body_copy(self, source, parent):
        from .aqueduct_body_copy_dialog import CopyAqueductBodyDialog

        dialog = CopyAqueductBodyDialog(self.updated_inputs, source, source_route_id=self.selected_route_id(),
                                        station_prefix=self._prefix(), terrain_available=self._terrain is not None,
                                        terrain_basis=self._terrain_basis_cache, parent=parent)
        accepted = dialog.exec() == QDialog.Accepted
        configs = dialog.accepted_configs if accepted else {}
        dialog.deleteLater()
        return configs

    def _copy_aqueduct_body(self):
        if not self._can_write_aqueduct_batch() or self._valid_station() is None:
            return
        part = self._current_part()
        if _body_config(part) is None:
            return
        configs = self._preview_body_copy(part, self)
        if configs:
            self._commit_aqueduct_part(part, part, "body", f"已将槽身构造应用到 {len(configs)} 个目标区段。",
                                       copied_bodies=configs)

    def _sync_body_and_frames(self, target):
        if not self._can_leave_draft():
            return
        self._special_range_view = False
        self._restore_aqueduct_component(target)
        self._schedule_preview()
        if target == "body":
            self._edit_aqueduct_body(sync_frames=True)
        else:
            self._edit_aqueduct_frames("columns", read_body=True)

    def _edit_aqueduct_body(self, dimension=None, *, sync_frames=False):
        from .aqueduct_body_dialog import AqueductBodyDialog
        from 土石方计算.services.aqueduct_body_takeoff import adopted_layout, locate_span

        if self._aqueduct_component_kind() != "body" or not self._can_leave_draft():
            return
        station = self._valid_station()
        if station is None:
            return
        part = self._current_part(station)
        if not part or part.get("section_type") not in AQUEDUCT_TYPES or not part["station_start"] <= station <= part["station_end"]:
            return
        editor_asset = copy.deepcopy(part)
        section = editor_asset["section"]
        if "aqueduct_body" not in section and "archived_aqueduct_body" in section:
            section["aqueduct_body"] = section.pop("archived_aqueduct_body")
        dialog = AqueductBodyDialog(editor_asset, station_prefix=self._prefix(), parent=self,
                                    project_presets=self.updated_inputs.get("aqueduct_body_presets", []))
        copies = {}
        prepared = {}
        def prepare():
            source = dialog.asset
            detail = ""
            route_id = self.selected_route_id()
            route = next((n for n in self.updated_inputs.get("networks", ()) if _route(n) == route_id), {})
            if (source["section"].get("aqueduct_frame_layout") or {}).get("generated_snapshot") and self._terrain is not None:
                from 土石方计算.services.aqueduct_frames import frame_sources_changed, generate_aqueduct_frames
                if frame_sources_changed(source, alignment=route.get("alignment"), terrain_basis=self._terrain_basis_cache):
                    source = generate_aqueduct_frames(source, self._terrain, alignment=route.get("alignment"))
                    detail = " 已同步刷新排架与基础。"
            result = self._updated_aqueduct_inputs((route_id, str(part["asset_id"])), source, copies, dialog.project_presets)
            prepared.update(inputs=result, source=source, detail=detail)
        from 土石方计算.services.section_scheme_bindings import _route
        dialog.before_apply = prepare
        if self._has_body_copy_targets(part):
            button = dialog.action_buttons.addButton("应用并复用构造…", QDialogButtonBox.ActionRole)
            dialog.copy_action = button
            button.setEnabled(dialog.apply_button.isEnabled())
            button.setToolTip("预演其他渡槽，确认后一次应用当前区段和勾选的目标。")

            def copy_draft():
                if not self._can_write_aqueduct_batch():
                    return
                source = dialog.validated_asset()
                if source is None:
                    return
                selected = self._preview_body_copy(source, dialog)
                if selected:
                    copies.update(selected)
                    dialog.asset = source
                    dialog.accept()
                    if dialog.result() != QDialog.Accepted:
                        copies.clear()

            button.clicked.connect(copy_draft)
        if _body_config(part) is not None:
            try:
                _, offsets, origin = adopted_layout(part)
            except (TypeError, ValueError, KeyError):
                pass  # The editor exposes invalid saved geometry for correction.
            else:
                current, _ = locate_span(offsets, station-origin, self.side_choice.currentData())
                first, _ = locate_span(offsets, part["station_start"]-origin, "right")
                dialog.select_span(max(0, current-first))
        if sync_frames:
            dialog._sync_spans()
        if isinstance(dimension, str):
            dialog.focus_parameter(dimension)
        if dialog.exec() == QDialog.Accepted:
            notice = f"已应用当前槽身，并将构造复用到 {len(copies)} 个目标区段。" if copies else "施工图槽身已应用到当前区段。"
            if not prepared:
                try:
                    prepare()
                except ValueError as error:
                    self.notice.setText(str(error))
                    dialog.deleteLater()
                    return
            self._commit_aqueduct_part(part, prepared["source"], "body", notice + prepared["detail"],
                                       copied_bodies=copies, project_presets=dialog.project_presets, prepared_inputs=prepared["inputs"])
            self.view_mode.setCurrentIndex(self.view_mode.findData("model"))
            self._view_mode_changed()
        dialog.deleteLater()

    def _edit_aqueduct_frames(self, component=None, *, read_body=False, initial_pier=None, initial_field=None):
        from .aqueduct_substructure_dialog import AqueductSubstructureDialog
        component = component or self._aqueduct_component_kind()
        group, part = self._asset(), self._current_part()
        if (component not in {"columns", "foundation"}
                or not self.frame_button.isEnabled() or not group or not part
                or part.get("section_type") not in {"aqueduct_u", "aqueduct_rectangular"}):
            return
        if self._terrain is None:
            self.notice.setText("请先导入地形，再按墩位取高。")
            if getattr(self,"_workbench_navigation",False):
                self.terrain_requested.emit()
            return
        route = next((n for n in self.updated_inputs.get("networks", [])
            if str(n.get("route_id") or n.get("network_id") or n.get("name", "")) == group["route_id"]), None)
        if route is None:
            self.notice.setText("当前渡槽缺少可核对的线路平面，无法定位排架。")
            return
        layout = part.get("section", {}).get("aqueduct_frame_layout") or {}
        if layout and layout.get("schema_version") != 2:
            from .aqueduct_widgets import confirm_aqueduct_change
            if not confirm_aqueduct_change(self, "升级排架与基础", "将旧排架布置转入逐墩构造编辑，应用修改后保存。", "升级并编辑"):
                return
        if initial_pier is None and hasattr(self, "assembly_panel"):
            initial_pier = self.assembly_panel.choice.currentIndex()
        dialog = AqueductSubstructureDialog(part, self._terrain, alignment=route.get("alignment"),
            station_prefix=self._prefix(), initial_component=component, parent=self, initial_pier=max(0, initial_pier or 0))
        from .aqueduct_substructure_copy import CopySubstructureDialog
        from 土石方计算.services.section_scheme_bindings import _route
        def select_targets(candidate):
            picker = CopySubstructureDialog(self.updated_inputs, candidate, self.selected_route_id(), self._terrain, dialog)
            try:
                return picker.selected_assets if picker.exec() == QDialog.Accepted else {}
            finally:
                picker.deleteLater()
        dialog.select_reuse_targets = select_targets
        dialog.reuse_button.setVisible(any(other is not part and other.get("section_type") in {"aqueduct_u", "aqueduct_rectangular"}
                                           for network in self.updated_inputs.get("networks", ()) for other in network.get("assets", ())))
        if read_body:
            dialog.read_body_stations()
        if initial_field and hasattr(dialog, "focus_parameter"):
            QTimer.singleShot(0, dialog, lambda: dialog.focus_parameter(initial_field))
        if dialog.exec() == QDialog.Accepted and (dialog.asset != part or dialog.reuse_selection):
            selected = dict(dialog.reuse_selection)
            selected[group["route_id"], str(part["asset_id"])] = dialog.asset
            prepared = {**self.updated_inputs, "networks": [
                {**network, "assets": [selected.get((_route(network), str(item.get("asset_id"))), item)
                                       for item in network.get("assets", ())]}
                for network in self.updated_inputs.get("networks", ())]}
            message = f"已应用排架与基础修改，共 {len(selected)} 处渡槽区段。"
            self._commit_aqueduct_part(part, dialog.asset, component, message, prepared_inputs=prepared)
        dialog.deleteLater()

    def _show_adopted_body_model(self, part):
        from .aqueduct_body_view import AqueductBodyView
        from 土石方计算.services.aqueduct_body import body_parameters, body_section_outline
        from 土石方计算.services.aqueduct_body_takeoff import adopted_layout, locate_span

        cfg = _body_config(part)
        try:
            takeoff, offsets, origin = adopted_layout(part)
            station = self._parse(self.station_edit.text())
            if not part["station_start"]-1e-8 <= station <= part["station_end"]+1e-8:
                raise ValueError("请选择区段内的桩号查看槽身布跨。")
            if station < origin-1e-8 or station > origin+offsets[-1]+1e-8:
                self.preview_stack.setCurrentWidget(self.model_view)
                self.model_view.show_message("当前桩号位于进出口渐变段或槽台。")
                self.view_status.setText("槽身布跨范围外")
                return
            index, _ = locate_span(offsets, station-origin, self.side_choice.currentData())
            row = {**takeoff["spans"][index], "span_index": index+1, "span_start": origin+offsets[index],
                   "span_end": origin+offsets[index+1]}
            params = body_parameters(cfg["template_id"], cfg.get("overrides"))
            outline = body_section_outline(cfg["template_id"], params)
        except (TypeError, ValueError, KeyError) as exc:
            self.preview_stack.setCurrentWidget(self.model_view)
            self.model_view.show_message(str(exc))
            self.view_status.setText("请核对槽身尺寸与布跨")
            return
        if not hasattr(self, "body_model_view"):
            self.body_diagram = AqueductBodyView()
            self.body_diagram.parameterRequested.connect(self._edit_aqueduct_body)
            self.body_model_view = _BodyDrawingArea(self.body_diagram)
            self.preview_stack.addWidget(self.body_model_view)
        self.body_diagram.show_geometry(outline, params, row, hydraulics=cfg.get("hydraulic_result"),
                                        station_prefix=self._prefix())
        self.preview_stack.setCurrentWidget(self.body_model_view)
        self.view_status.setText(f"施工图槽身 · 标准横断面及第 {index+1} 跨平面")
