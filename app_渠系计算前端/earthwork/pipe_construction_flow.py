"""Pipe sources and per-building construction settings in the earthwork workbench."""
from __future__ import annotations

from copy import deepcopy
from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtWidgets import QTabBar, QVBoxLayout, QWidget

from 土石方计算.services.section_scheme_bindings import format_station
from 土石方计算.services.workbench_automatic_ranges import restore_workbench_automatic_ranges

from .workbench_history import records_edit
from .section_preparation import _display_routes, asset_root, building_display_name, flow_section_label, route_identity
from .object_workspace_header import ObjectWorkspaceHeader
from .pipe_construction_objects import construction_objects, profile_source_groups, source_scope_asset, source_scope_key
from .pipe_profile_mapping import profile_key, profile_objects


class PipeConstructionFlowMixin:
    def _build_pipe_overview(self):
        from .pipe_overview import PipeOverview
        self.pipe_overview = PipeOverview()
        self.pipe_overview.section_requested.connect(self._open_pipe_overview_page)
        self.pipe_overview.batch_requested.connect(lambda keys: self._guard(
            lambda: self._run_workspace_action(lambda: self._open_pipe_batch(keys))))
        return self.pipe_overview

    def _open_pipe_overview_page(self, key, page):
        open_page = {"source": self._show_pipe_source, "special": self._show_pipe_specials,
                     "general": self._show_pipe_segments}[page]
        self._guard(lambda: open_page(*key, whole=False))

    def _draft_member_keys(self):
        draft_members = set(self._section_drafts)
        if self._connection_draft_state:
            ids = self._connection_draft_state.get("rows", {})
            draft_members.update((row.route_id, row.asset_id) for row in self._section_preparation().rows
                                 if row.transition_id in ids)
        editor = self._section_workspace
        if editor and editor.has_pending_draft():
            draft_members.add((editor.selected_route_id(), editor.selected_asset_id()))
        saved = (self._pending_workspace_state or {}).get("editor", {})
        if saved.get("pending_draft"):
            draft_members.add((saved.get("route_id"), saved.get("part_id") or saved.get("group_id")))
        draft_members.update(self.pipe_general.unapplied_member_keys())
        draft_members.update(self.pipe_segments.unapplied_member_keys())
        draft_members.update(tuple(draft["key"]) for draft in self.gate_page.export_drafts() if draft["fields"])
        for draft in self.section_bore_card.export_drafts():
            row = self._trenchless_draft_row(tuple(draft["key"]))
            if row:
                draft_members.add((row.route_id, row.asset_id))
        for draft in self.pipe_profile_editor.export_drafts():
            entry = self._pipe_source_entry(*draft.get("member", draft["key"]))
            if entry:
                scope, owner, asset = entry
                targets = [(owner, asset)] if draft.get("exact") else self._pipe_rows[scope]
                draft_members.update((route_identity(owner), asset_root(asset)) for owner, asset in targets)
        return draft_members

    def _refresh_pipe_overview(self, readiness):
        draft_members = self._draft_member_keys() if readiness.has_draft else set()
        self.pipe_overview.set_context(self._pipe_inputs, self._pipe_construction_groups, readiness, draft_members)

    def _open_pipe_batch(self, keys):
        from .pipe_batch_parameters import PipeBatchParametersDialog
        dialog = PipeBatchParametersDialog(self._pipe_inputs, self, selected_keys=keys, lock_targets=True)
        if dialog.exec() and dialog.updated_inputs is not None:
            self._apply_pipe_batch_changes(dialog.updated_inputs)

    def _build_pipe_construction(self):
        from .pipe_general_section import PipeGeneralSectionWidget
        from .pipe_profile_sources import PipeProfileSourcesWidget
        from .pipe_special_segments import PipeSpecialSegmentsWidget
        from .route_design_profile import RouteDesignProfilePage

        self._pipe_rows = {}
        self._channel_profile_groups = {}
        self._channel_profile_key = None
        self._pipe_key = None
        self._pipe_profile_member = None
        self._pipe_exact_profile = False
        self._pipe_inputs = {}
        self._pipe_source_index = {}
        self._pipe_construction_groups = {}
        self._pipe_construction_index = {}
        self._pipe_general_context = None
        self._pipe_special_key = None
        self._pipe_special_context = None
        self._pipe_tab_target = None
        self._pipe_whole_object = False
        self.pipe_page = QWidget()
        self.pipe_page.setObjectName("pipeConstructionPage")
        workspace = QVBoxLayout(self.pipe_page)
        workspace.setContentsMargins(12, 9, 9, 6)
        workspace.setSpacing(6)
        self.pipe_segments = PipeSpecialSegmentsWidget(before_commit=self._pipe_special_edit_ready)
        self.pipe_general = PipeGeneralSectionWidget()
        for comparison in (self.pipe_general.comparison, self.pipe_segments.comparison):
            comparison.station_requested.connect(lambda view=comparison: self._query_pipe_station(view))
        self.pipe_general.inputs_applied.connect(self._apply_pipe_changes)
        self.pipe_general.draft_changed.connect(self._workspace_draft_changed)
        self.pipe_general.conflicting_draft_requested.connect(
            lambda scope: self._guard(lambda: self._open_pipe_general_draft(*scope)))
        workspace.addWidget(self.pipe_general, 1)

        self.pipe_special_page = QWidget()
        self.pipe_special_page.setObjectName("pipeSpecialWorkspace")
        special_workspace = QVBoxLayout(self.pipe_special_page)
        special_workspace.setContentsMargins(12, 9, 9, 6)
        special_workspace.setSpacing(6)
        self.pipe_segments.inputs_applied.connect(self._apply_pipe_changes)
        self.pipe_segments.draft_changed.connect(self._workspace_draft_changed)
        special_workspace.addWidget(self.pipe_segments, 1)
        self.pipe_profile_page = QWidget()
        self.pipe_profile_page.setObjectName("pipeProfileWorkspace")
        profile_workspace = QVBoxLayout(self.pipe_profile_page)
        profile_workspace.setContentsMargins(12, 9, 9, 6)
        profile_workspace.setSpacing(6)
        self.pipe_profile_editor = PipeProfileSourcesWidget()
        self.pipe_profile_editor.inputs_applied.connect(lambda inputs, key: self._guard(
            lambda: self._on_pipe_profile_applied(inputs, key), notice="设计纵断面"))
        self.pipe_profile_editor.import_terrain.clicked.connect(lambda: self.choose_terrain() if self._navigate_workflow(0) else None)
        self.pipe_profile_editor.cover_preview_requested.connect(self._on_pipe_cover_preview_requested)
        self.pipe_profile_editor.cover_generation_requested.connect(lambda key: self._guard(
            lambda: self._prepare_object_cover(key, exact=self._pipe_exact_profile), notice="覆土纵断面"))
        self.pipe_profile_editor.draft_changed.connect(self._workspace_draft_changed)
        profile_workspace.addWidget(self.pipe_profile_editor, 1)
        self.section_views.addWidget(self.pipe_page)
        self.section_views.addWidget(self.pipe_special_page)
        self.section_views.addWidget(self.pipe_profile_page)
        self.pipe_tabs = QTabBar()
        self.pipe_tabs.setAccessibleName("管道断面与施工")
        self.pipe_tabs.setExpanding(False)
        for label in ("纵断面来源", "一般施工段", "特殊施工段"):
            self.pipe_tabs.addTab(label)
        self.pipe_tabs.hide()
        self.pipe_header = ObjectWorkspaceHeader()
        self.pipe_scope = QTabBar()
        self.pipe_scope.addTab("整条管线")
        self.pipe_scope.addTab("仅当前子段")
        self.pipe_scope.currentChanged.connect(self._switch_pipe_scope)
        self.pipe_header.actions.addWidget(self.pipe_scope)
        self.pipe_title = self.pipe_header.title
        self.pipe_span = self.pipe_header.meta
        self.pipe_special_span = self.pipe_span
        self.pipe_header.hide()
        self.section_page.layout().insertWidget(0, self.pipe_header)
        self.section_page.layout().insertWidget(1, self.pipe_tabs)
        self.pipe_tabs.currentChanged.connect(self._switch_pipe_tab)
        self.section_views.currentChanged.connect(self._sync_pipe_tabs)
        self.route_profile_page = RouteDesignProfilePage()
        self.section_views.addWidget(self.route_profile_page)
        self.route_profile_page.precise_requested.connect(lambda: self._guard(self.open_centerline_profile, notice="精确剖切与导出"))
        self.route_profile_page.source_selected.connect(self._change_route_source_member)
        self.route_profile_page.connection_selected.connect(lambda key: self._guard(lambda: self._show_connection_editor(key)))

    def _sync_pipe_tabs(self, *_):
        pages = (self.pipe_profile_page, self.pipe_page, self.pipe_special_page)
        page = self.section_views.currentWidget()
        self.pipe_header.setVisible(page in pages)
        self.pipe_tabs.setVisible(page in pages)
        if page in pages:
            target = self._pipe_tab_target or self._workbench_object
            with QSignalBlocker(self.pipe_scope):
                self.pipe_scope.setCurrentIndex(0 if self._pipe_whole_object else 1)
            self.pipe_scope.show()
            with QSignalBlocker(self.pipe_tabs):
                self.pipe_tabs.setTabEnabled(0, bool(target and self._pipe_source_entry(*target)))
                for index in (1, 2):
                    self.pipe_tabs.setTabEnabled(index, bool(target and self._pipe_entry(*target)))
                self.pipe_tabs.setCurrentIndex(pages.index(page))

    def _query_pipe_station(self, view):
        from 土石方计算.services.section_scheme_bindings import parse_station
        members = self._pipe_preview_members
        prefix = members[0][0].get("station_prefix") or "K"
        try:
            station = parse_station(view.station.text(), prefix)
        except ValueError as error:
            view.measured.show_message(str(error))
            return
        matches = [(owner, part) for owner, part in members
                   if part.get("station_start") is not None and part.get("station_end") is not None
                   and part["station_start"] <= station <= part["station_end"]]
        if not matches:
            view.measured.show_message("当前管段未覆盖此桩号。")
            return
        callback = self._workspace_preview_context(self._terrain_request(), self._accuracy())
        if not callback or self.runner.isRunning():
            view.measured.show_message("请先导入地形。" if not callback else "当前任务完成后可定位断面。")
            return
        owner, part = max(matches, key=lambda pair: pair[1]["station_start"])
        scope, station_text = view.station_key, view.station.text()
        inputs = self._pipe_inputs
        def current():
            return scope == view.station_key and station_text == view.station.text() and inputs is self._pipe_inputs
        def done(record):
            if current():
                if record.get("skip_code") and not record.get("review_section"):
                    view.measured.show_message(record.get("reason") or "该桩位于未计范围。")
                else:
                    view.measured.set_section(record.get("review_section") or record)
        self._submit_task(lambda token: callback(inputs, part["asset_id"], station,
                          "left" if station == part["station_end"] else "right", token, route_identity(owner)),
                          title="实测桩号断面", on_success=done,
                          on_error=lambda error: current() and view.measured.show_message(str(error)), transient_success=True)

    def _set_pipe_header(self, members, *, exact=False):
        self._pipe_preview_members = members
        owner, first = members[0]
        start, end = first.get("station_start"), first.get("station_end")
        initial = format_station((start + end) / 2, owner.get("station_prefix") or "K", fixed_precision=True) if start is not None and end is not None else ""
        scope = (self._input_revision, tuple(profile_key(n, a) for n, a in members))
        for comparison in (self.pipe_general.comparison, self.pipe_segments.comparison):
            comparison.set_station_scope(scope, initial)
        from .pipe_profile_sources import profile_scope_details, profile_source_badge
        self.pipe_span.setToolTip(profile_scope_details(members))
        owner, asset = members[0]
        route = _display_routes(self._pipe_inputs, self._source_channel_name).get(route_identity(owner), ("", ""))[1]
        flows = list(dict.fromkeys(flow_section_label(item.get("flow_section")) for _, item in members))
        sources = {profile_source_badge(item) for _, item in members}
        name, span, length = self._pipe_scope_labels(members, exact=exact)
        self.pipe_title.setText(name)
        source_label = sources.pop() if len(sources) == 1 else "分段纵断面"
        self.pipe_span.setText(" · ".join(filter(None, (route, "、".join(filter(None, flows)), span, length, source_label))))
        from .workbench_readiness import object_readiness_badge
        keys = {(route_identity(network), asset_root(part)) for network,part in members}
        readiness = self._workbench_readiness()
        rows = [r for r in readiness.rows if (r.row.route_id,r.row.asset_id) in keys]
        self.pipe_header.set_status(*object_readiness_badge(rows, design_stale=readiness.design_stale))

    def _leave_pipe_editor(self):
        page = self.section_views.currentWidget()
        if page is self.pipe_page:
            editor = self.pipe_general
            def pending():
                group = editor._group()
                return bool(group and editor._active_draft(group))
            apply, discard = editor.save_button.click, editor.cancel_button.click
        elif page is self.pipe_special_page:
            editor = self.pipe_segments
            def pending():
                return editor._draft_owner in editor._unapplied_owners()
            apply, discard = editor.save, editor.cancel
        elif page is self.pipe_profile_page:
            editor = self.pipe_profile_editor
            def pending():
                return (editor.object_choice.currentData(), editor._requested_exact) in editor._drafts
            apply, discard = editor.apply.click, editor.cancel.click
        else:
            return True
        if not pending():
            return True
        decision = self._draft_leave_decision()
        if decision not in {"apply", "discard"}:
            return False
        self._resolving_draft = True
        try:
            (apply if decision == "apply" else discard)()
            if pending():
                self._focus_invalid_draft()
                return False
            return True
        finally:
            self._resolving_draft = False

    def _switch_pipe_scope(self, index):
        target = self._pipe_tab_target
        if target and self._leave_pipe_editor():
            page = self.section_views.currentWidget()
            whole = index == 0
            if page is self.pipe_profile_page:
                self._guard(lambda: self._show_pipe_source(*target, whole=whole, exact=not whole))
            else:
                action = self._show_pipe_specials if page is self.pipe_special_page else self._show_pipe_segments
                self._guard(lambda: action(*target, whole=whole))
        self._sync_pipe_tabs()

    def _switch_pipe_tab(self, index):
        target = self._pipe_tab_target
        if target and self._leave_pipe_editor():
            whole = self._pipe_whole_object
            if index == 0:
                self._guard(lambda: self._show_pipe_source(*target, whole=whole, exact=not whole))
            else:
                action = self._show_pipe_segments if index == 1 else self._show_pipe_specials
                self._guard(lambda: action(*target, whole=whole))
        self._sync_pipe_tabs()

    def _profile_target_for_bore(self, row):
        candidates, matching = [], []
        displayed_routes = _display_routes(self._pipe_inputs, self._source_channel_name)
        for key, members in self._pipe_rows.items():
            if not any(route_identity(owner) == row.route_id or
                       displayed_routes.get(route_identity(owner), (None,))[0] == row.route_group for owner, _ in members):
                continue
            extent = source_scope_asset(members, self._pipe_inputs)
            left, right = extent["station_start"], extent["station_end"]
            if left is not None and right is not None and row.start is not None and left <= row.start <= right:
                matching.append(key)
            candidates.append(key)
        choices = matching or candidates
        return choices[0] if len(choices) == 1 else None

    def _refresh_pipe_objects(self):
        from .route_design_profile import channel_profile_groups

        inputs = restore_workbench_automatic_ranges(self._inputs)
        self._pipe_inputs = inputs
        self._pipe_general_context = None
        self._pipe_special_context = None
        self.pipe_segments.invalidate_material_groups()
        self._pipe_rows = profile_source_groups(inputs)
        self._channel_profile_groups = channel_profile_groups(inputs, _display_routes(inputs, self._source_channel_name))
        self._pipe_source_index = {}
        for scope, members in self._pipe_rows.items():
            for owner, asset in members:
                profile_route, asset_id = profile_key(owner, asset)
                for route in (route_identity(owner), profile_route):
                    for identifier in (asset_id, asset_root(asset)):
                        self._pipe_source_index.setdefault((route, identifier), (scope, owner, asset))
        self._pipe_construction_groups = construction_objects(inputs)
        member_sets = [self._pipe_member_ids(key) for key in self._pipe_construction_groups]
        member_sets += [(member,) for group in member_sets for member in group]
        self.pipe_general.set_live_inputs(inputs, member_sets=member_sets)
        self._pipe_construction_index = {}
        for identity, parts in self._pipe_construction_groups.items():
            for owner, asset in parts:
                route_id = route_identity(owner)
                member = (identity, owner, asset)
                self._pipe_construction_index[(route_id, asset["asset_id"])] = member
                self._pipe_construction_index[profile_key(owner, asset)] = member
                self._pipe_construction_index.setdefault((route_id, asset_root(asset)), member)
        page = self.section_views.currentWidget()
        if page is self.pipe_special_page:
            if self._pipe_special_key and (entry := self._pipe_entry(*self._pipe_special_key)):
                self._bind_pipe_specials(inputs, entry[0], member=None if self._pipe_whole_object else entry[1:])
                return
            self._pipe_special_key = None
        elif page is self.pipe_profile_page:
            if self._pipe_profile_member and (source := self._pipe_source_entry(*self._pipe_profile_member)):
                self._bind_pipe_profile(inputs, source, exact=self._pipe_exact_profile)
                return
            self._pipe_profile_member = None
        elif page is self.route_profile_page:
            if scope := self._channel_profile_groups.get(self._channel_profile_key):
                self._bind_route_profile(scope)
                return
            self._channel_profile_key = None
        elif page is self.pipe_page:
            selection = self._workbench_object or self._pipe_key
            if selection and (entry := self._pipe_entry(*selection)):
                self._bind_pipe_section(inputs, selection, entry)
                return
        else:
            return
        self.section_views.setCurrentWidget(self.section_scroll)
        self._workbench_object = None
        if self.workflow_stack.currentWidget() is self.section_page:
            self.show_project_and_terrain()

    def _pipe_entry(self, route_id, identifier):
        return self._pipe_construction_index.get((route_id, identifier))

    def _pipe_source_entry(self, route_id, identifier):
        return self._pipe_source_index.get((route_id, identifier))

    def _pending_pipe_profile(self):
        return self.pipe_profile_editor.first_unapplied_edit(self._pipe_inputs)

    def _is_exact_pipe_source_member(self, selection):
        entry = self._pipe_source_entry(*selection)
        if not entry:
            return False
        _, _, asset = entry
        return selection[1] == asset["asset_id"] and bool(asset.get("parent_asset_id"))

    def _show_pipe_object(self, scope):
        from .pipe_profile_sources import _profile_mode
        if self._pipe_source_entry(*scope) and any(_profile_mode(asset) in {"", "pending", "mismatch", "water_parts", "pending_gap"}
                for _, asset in self._pipe_construction_groups[scope]):
            return self._show_pipe_source(*scope, whole=True)
        return self._show_pipe_segments(*scope, whole=True)

    def _show_pipe_segments(self, route_id, identifier, *, add=False, whole=False):
        if add:
            return self._show_pipe_specials(route_id, identifier, add=True, whole=whole)
        selection = route_id, identifier
        entry = self._pipe_entry(*selection)
        if not entry:
            raise ValueError("请从工程对象列表选择有压管道、圆管涵或倒虹吸。")
        self._navigate_workflow(1, prepare=False)
        self._pipe_whole_object = whole
        self._bind_pipe_section(self._pipe_inputs, selection, entry)
        self._pipe_tab_target = selection
        self.section_views.setCurrentWidget(self.pipe_page)
        self._sync_pipe_tabs()
        self._sync_workbench_navigation()
        return True

    def _pipe_special_labels(self, key):
        return self._pipe_scope_labels(self._pipe_construction_groups[key])[:2]

    def _pipe_scope_labels(self, members, *, exact=False):
        owner = members[0][0]
        asset = source_scope_asset(members, None if exact else self._pipe_inputs)
        start, end = asset["station_start"], asset["station_end"]
        prefix = owner.get("station_prefix") or "K"
        span = (f"{format_station(start, prefix, fixed_precision=True)} ～ {format_station(end, prefix, fixed_precision=True)}"
                if start is not None and end is not None else "")
        length = f"区间长 {end-start:g} m" if start is not None and end is not None else ""
        return building_display_name(asset), span, length

    def _show_pipe_specials(self, route_id, identifier, *, add=False, whole=False):
        entry = self._pipe_entry(route_id, identifier)
        if not entry:
            raise ValueError("请从工程对象列表选择管线的特殊施工段。")
        key, owner, asset = entry
        self._navigate_workflow(1, prepare=False)
        self._pipe_whole_object = whole
        self._bind_pipe_specials(self._pipe_inputs, key, member=None if whole else (owner, asset))
        if not whole:
            self._workbench_object = (route_id, identifier)
        self._pipe_tab_target = route_id, identifier
        self._select_pipe_table_row(profile_key(owner, asset))
        self.section_views.setCurrentWidget(self.pipe_special_page)
        self._sync_pipe_tabs()
        self._sync_workbench_navigation()
        if add:
            self.pipe_segments.open_add()
        return True

    def _bind_pipe_specials(self, inputs, key, member=None):
        self._pipe_special_key = self._workbench_object = key
        members = [member] if member is not None else self._pipe_construction_groups[key]
        self._set_pipe_header(members, exact=member is not None)
        target = (route_identity(member[0]), asset_root(member[1])) if member is not None else key
        context = key, target, member is None
        if self._pipe_special_context != context and self.pipe_segments.set_context(
                inputs, *target, member_identities=self._pipe_member_ids(key) if member is None else (target,),
                route_level=member is None):
            self._pipe_special_context = context

    def _bind_pipe_section(self, inputs, selection, entry):
        self._pipe_key, owner, asset = entry
        member = route_identity(owner), asset_root(asset)
        preferred = selection[1] if selection[1] != member[1] else None
        if self._pipe_whole_object:
            self._workbench_object = self._pipe_key
            self._set_pipe_header(self._pipe_construction_groups[self._pipe_key])
            self._select_pipe_table_row(profile_key(owner, asset))
            self._set_pipe_general_context(inputs, self._pipe_member_ids(self._pipe_key))
            return
        self._workbench_object = (member[0], asset["asset_id"]) if preferred else member
        self._select_pipe_table_row(profile_key(owner, asset))
        self._set_pipe_header([(owner, asset)], exact=True)
        self._set_pipe_general_context(inputs, (member,), preferred)

    def _bind_pipe_profile(self, inputs, source, *, exact):
        scope, owner, asset = source
        self._pipe_profile_member = self._workbench_object = profile_key(owner, asset) if exact else scope
        self._pipe_exact_profile = exact
        members = [(owner, asset)] if exact else self._pipe_rows[scope]
        self._set_pipe_header(members, exact=exact)
        self.pipe_profile_editor.set_context(
            inputs, selected=self._pipe_profile_member, terrain=self._tin, exact=exact)

    def _refresh_visible_design_profile(self):
        if self.workflow_stack.currentIndex() != 1:
            return
        page = self.section_views.currentWidget()
        if (page is self.pipe_profile_page and self._pipe_profile_member
                and (source := self._pipe_source_entry(*self._pipe_profile_member))):
            self._bind_pipe_profile(self._pipe_inputs, source, exact=self._pipe_exact_profile)
        elif page is self.route_profile_page and (scope := self._channel_profile_groups.get(self._channel_profile_key)):
            self._bind_route_profile(scope)

    def _bind_route_profile(self, group, selected=None):
        self.route_profile_page.set_context(group, terrain=self._tin)
        choices = {}
        for owner, part in group.members:
            key = profile_key(owner, part)
            if not self._pipe_source_entry(*key):
                continue
            start, end = part["station_start"], part["station_end"]
            prefix = group.station_prefix
            choices[key] = f"{building_display_name(part)}　{format_station(start, prefix, fixed_precision=True)} ～ {format_station(end, prefix, fixed_precision=True)}"
        selected = selected or self._pipe_profile_member
        selected = selected if selected in choices else next(iter(choices), None)
        ranges = {profile_key(owner, part): (part["station_start"], part["station_end"])
                  for owner, part in group.members if profile_key(owner, part) in choices}
        self.route_profile_page.set_source_choices(choices, ranges, selected)

    def _change_route_source_member(self, selected):
        if selected:
            self._show_pipe_source(*selected, exact=True)

    def _pipe_member_ids(self, key):
        return tuple(dict.fromkeys((route_identity(owner), asset_root(asset))
                                   for owner, asset in self._pipe_construction_groups[key]))

    def _set_pipe_general_context(self, inputs, members, preferred_asset_id=None):
        context = members, preferred_asset_id
        if self._pipe_general_context == context:
            return
        self.pipe_general.set_context(inputs, members, preferred_asset_id=preferred_asset_id)
        self._pipe_general_context = context

    def _open_pipe_general_draft(self, member, scopes):
        if not self._show_pipe_segments(*member):
            return False
        self._set_pipe_general_context(self._pipe_inputs, scopes)
        self.pipe_general.select_unapplied_group(member, scopes)
        if self.pipe_general.error.isHidden():
            self.pipe_general.error.setText("请应用或放弃一般施工段的修改后继续。")
            self.pipe_general.error.show()
        self.pipe_general.parameter_scroll.ensureWidgetVisible(self.pipe_general.error)
        return True

    def _pipe_special_edit_ready(self):
        members = self._pipe_member_ids(self._pipe_special_key)
        pending = self.pipe_general.first_unapplied_edit(include_scope=True, member_scope=members)
        if pending is None:
            return True
        self._open_pipe_general_draft(*pending)
        return False

    def _require_applied_special_segment(self):
        if not self.pipe_segments.finish_inline_edit():
            if self._pipe_special_key:
                self._show_pipe_specials(*self._pipe_special_key)
            return False
        pending = self.pipe_segments.first_unapplied_edit()
        if pending and self._pipe_entry(*pending):
            self._show_pipe_specials(*pending)
            self.pipe_segments.error.setText("请应用或放弃本段修改后继续算量。")
            self.pipe_segments.error.show()
            self.pipe_segments.scroll.ensureWidgetVisible(self.pipe_segments.error)
            return False
        return True

    def _show_pipe_source(self, route_id, identifier, *, exact=None, whole=False):
        source = self._pipe_source_entry(route_id, identifier)
        if not source:
            if self._pipe_entry(route_id, identifier):
                return self._show_pipe_segments(route_id, identifier)
            raise ValueError("当前管线的来源区段已变化，请重新选择对象。")
        if exact is None:
            exact = not whole and self._is_exact_pipe_source_member((route_id, identifier))
        whole = not exact
        self._navigate_workflow(1, prepare=False)
        self._pipe_whole_object = whole
        self._bind_pipe_profile(self._pipe_inputs, source, exact=exact)
        self._pipe_tab_target = route_id, identifier
        self._select_pipe_table_row(self._pipe_profile_member)
        self.section_views.setCurrentWidget(self.pipe_profile_page)
        self._sync_pipe_tabs()
        self._sync_workbench_navigation()
        if not self._restoring and not self.runner.isRunning():
            self._restore_map_tin()
        self.pipe_profile_editor.source.setFocus(Qt.OtherFocusReason)
        return True

    def _show_channel_profile(self, key):
        scope = self._channel_profile_groups.get(key)
        if scope is None:
            raise ValueError("当前线路已变化，请重新选择设计纵断面。")
        self._navigate_workflow(1, prepare=False)
        self._channel_profile_key = key
        self._workbench_object = None
        self._bind_route_profile(scope)
        self.section_views.setCurrentWidget(self.route_profile_page)
        self._sync_workbench_navigation()
        if not self._restoring and not self.runner.isRunning():
            self._restore_map_tin()
        return True

    def _select_pipe_table_row(self, key):
        for row, (network, asset) in enumerate(self._all_assets()):
            if network and profile_key(network, asset) == tuple(key):
                self.table.selectRow(row)
                return True
        return False

    def _on_pipe_profile_applied(self, inputs, selected):
        editing = self.section_views.currentWidget() is self.pipe_profile_page
        exact = self._pipe_exact_profile
        self._apply_pipe_changes(inputs)
        if selected:
            if (editing and self.section_views.currentWidget() is not self.pipe_profile_page
                    and self._pipe_source_entry(*selected)):
                self._show_pipe_source(*selected, exact=exact)
            self._select_pipe_table_row(selected)
            self._prepare_object_cover(selected, exact=exact)

    def _on_pipe_cover_preview_requested(self, inputs, key, candidate, candidates):
        exact = self._pipe_exact_profile
        self._guard(lambda: self.generate_cover(source_inputs=inputs, source_key=key, candidate=candidate,
            candidates=candidates, on_applied=lambda: self.pipe_profile_editor.discard_draft(key, exact=exact)),
            notice="覆土纵断面")

    def _commit_pipe_changes(self, inputs):
        from .workbench_panel import restore_inputs
        from 土石方计算.services.transition_connections import adopt_edited_estimates
        updated = restore_inputs(inputs)
        adopt_edited_estimates(updated, previous_inputs=self._inputs)
        self._inputs = updated
        self._refresh_source_diagnostics()
        self._invalidate()
        self._refresh_assets()
        self._rebase_auxiliary_draft()

    @records_edit("应用管道与施工参数")
    def _apply_pipe_changes(self, inputs):
        self._commit_pipe_changes(inputs)

    @records_edit("批量设置管道施工参数")
    def _apply_pipe_batch_changes(self, inputs):
        self._commit_pipe_changes(inputs)

    @records_edit("批量设置施工参数")
    def _apply_channel_batch_changes(self, inputs):
        self._commit_pipe_changes(inputs)

    @records_edit("应用边坡支护")
    def _apply_slope_support_changes(self, inputs):
        self._commit_pipe_changes(inputs)

    def _prepare_object_cover(self, key, *, exact=False):
        """Resolve the measured pipe length from the chosen depth and current terrain."""
        from 土石方计算.services.batch_cover_profiles import needs_cover_generation, prepare_batch_cover_profiles

        key = tuple(key)
        if exact:
            member = profile_objects(self._pipe_inputs).get(key)
            entry = (member,) if member else ()
        else:
            entry = self._pipe_rows.get(source_scope_key(self._pipe_rows, key))
        if not entry or self.runner.isRunning():
            return
        if self._tin is None and not self.terrain_path.text():
            self.pipe_profile_editor.import_terrain.show()
            self.pipe_profile_editor.status.setText("请先在「1 工程与地形」导入地形图，再应用覆土厚度。")
            self.pipe_profile_editor.status.show()
            return
        request = self._cover_request()
        networks = {}
        for owner, part in entry:
            if ((part.get("pipe_profile_choice") == "cover_depth" or part.get("cover_confirmation")
                 or (part.get("siphon_axis_choice") or {}).get("mode") == "cover_depth")
                    and needs_cover_generation(part, owner, request, self._tin)):
                networks.setdefault(id(owner), {**owner, "assets": []})["assets"].append(part)
        if not networks:
            return
        source = restore_workbench_automatic_ranges(self._inputs)
        scoped = {"networks": deepcopy(list(networks.values()))}
        project, revision = self.project_id, self._input_revision

        def work(token):
            tin = self._ensure_tin(token, request)
            if not getattr(tin, "import_report", {}).get("cache_sha256"):
                tin = self._cache_tin(tin, token, request["options"])
            result, report = prepare_batch_cover_profiles(tin, scoped, cover_depth=None,
                sample_step=request["cover_sample_step"], terrain_request=request, raise_on_error=False,
                cancelled=lambda:token.is_cancelled)
            return tin, result, report

        def finish_progress():
            self.pipe_profile_editor.set_cover_progress(())
            self.pipe_segments.set_cover_generation(())

        def accept(outcome):
            finish_progress()
            if project != self.project_id or revision != self._input_revision:
                return
            tin, prepared, report = outcome
            parts_by_key = profile_objects(prepared)
            completed = {(row["route_id"], row["asset_id"]) for row in report["completed"]}
            if completed:
                self._accept_tin(tin)
                refreshed = []
                for owner in source["networks"]:
                    assets = []
                    for part in owner.get("assets", ()):
                        key = profile_key(owner, part)
                        if key in parts_by_key and (route_identity(owner), key[1]) in completed:
                            part = parts_by_key[key][1]
                        assets.append(part)
                    refreshed.append({**owner, "assets": assets})
                self._apply_pipe_changes({**source, "networks": refreshed})
            if report["failures"]:
                message = "；".join(row["message"] for row in report["failures"])
                self.feedback.fail(message)
                self._log(message)

        self.pipe_profile_editor.set_cover_progress(profile_key(owner, part) for owner, part in entry)
        self.pipe_segments.set_cover_generation((route_identity(owner), asset_root(part)) for owner, part in entry)
        def failed(error):
            finish_progress()
            self.feedback.fail(str(error))
            self._log(str(error))
        self._submit_task(work, title="管顶覆土纵断面", message="正在按当前地形生成管轴并计算实际长度。",
                          on_success=accept, on_error=failed, on_cancelled=finish_progress,
                          success_message="已生成管顶覆土纵断面。")


