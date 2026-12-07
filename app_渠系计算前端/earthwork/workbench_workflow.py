"""Visible task navigation and the persistent section/construction workspace."""
from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path

from PySide6.QtCore import QEvent, Qt, QTimer
from PySide6.QtGui import QIcon, QKeySequence
from PySide6.QtWidgets import (QButtonGroup, QComboBox,
    QFrame, QToolButton, QHBoxLayout, QLabel, QLineEdit, QPushButton, QScrollArea,
    QSizePolicy, QSplitter, QStackedWidget, QToolButton, QVBoxLayout, QWidget)
from qfluentwidgets import FluentIcon

from app_渠系计算前端.task_feedback import TaskFeedbackWidget
from app_渠系计算前端.task_runner import TaskRunner
from 土石方计算.services.batch_cover_profiles import is_pressure_cover_asset
from 土石方计算.services.sluice_gate import gate_reference_asset, is_sluice_gate

from .workbench_history import records_edit
from .gate_section_page import GateSectionPage
from .draft_prompt import confirm_draft_leave
from .aqueduct_scope import AQUEDUCT_TYPES, aqueduct_overview, waterstop_status
from .object_workspace_header import ObjectWorkspaceHeader
from .section_preparation import SectionPreparationMixin, asset_root, building_display_name, route_identity
from .pipe_construction_flow import PipeConstructionFlowMixin
from .theme import WORKBENCH_STYLE, set_role
from .source_summary import coverage_route_key, design_summary, source_routes, terrain_coverage, terrain_statistics
from .workbench_readiness import object_readiness_badge, workbench_readiness


_SOURCE_ACTIONS = {"design", "terrain", "retry_terrain"}
_ACTION_LABELS = {
    "design": "读取设计资料",
    "terrain": "导入地形图",
    "retry_terrain": "恢复地形",
    "draft": "处理草稿",
    "task": "处理待办",
    "scope": "选择计量区段",
    "confirm": "确认算量范围",
}


def terrain_source_name(path):
    source = Path(path)
    stem = source.stem.lower()
    if len(stem) == 64 and all(char in "0123456789abcdef" for char in stem):
        suffix = source.suffix.lower()
        names = {".dwg": "地形图", ".dxf": "地形图", ".npz": "地形网格"}
        return "随工程保存的" + names.get(suffix, "地形资料")
    return source.name


def _numeric_text(value):
    try:
        float(value)
        return True
    except ValueError:
        return False


def _terrain_file_available(path):
    try:
        return bool(path and Path(path).is_file())
    except OSError:
        return False


def _source_card(title, badge):
    card = set_role(QFrame(), "sourceCard")
    card.setAccessibleName(title)
    body = QVBoxLayout(card)
    body.setContentsMargins(12, 10, 12, 10)
    header = QHBoxLayout()
    header.addWidget(set_role(QLabel(title), "cardTitle"))
    header.addStretch()
    header.addWidget(badge, 0, Qt.AlignVCenter)
    body.addLayout(header)
    return card, body


class _SectionWorkspaceContent(QWidget):
    def heightForWidth(self, width):
        # QScrollArea otherwise treats wrapped labels' preferred height as a
        # minimum and grows the whole editor beyond the viewport. Its middle
        # area already scrolls, so reserve only the actual minimum at this width.
        return max(self.minimumSizeHint().height(), self.layout().minimumHeightForWidth(width))


class WorkbenchWorkflowMixin(PipeConstructionFlowMixin, SectionPreparationMixin):
    def _build_workflow_header(self, root):
        self._section_workspace = None
        self._section_drafts = {}
        self._gate_objects = {}
        self._workspace_inputs = None
        self._workspace_source = None
        self._workspace_preview_basis = None
        self._applying_workspace = False
        self._pending_workspace_state = None
        self._workbench_object = None
        self._workbench_design_stale = False
        self._readiness_cache = None
        self.setStyleSheet(WORKBENCH_STYLE)
        self.workflow_stepper = QWidget()
        self.workflow_stepper.setObjectName("workflowStepper")
        heading = QHBoxLayout(self.workflow_stepper)
        heading.setContentsMargins(0, 0, 0, 4)
        heading.setSpacing(6)
        title = set_role(QLabel("工程量计算"), "moduleTitle")
        heading.addWidget(title)
        self.workbench_project_name = set_role(QLabel(), "subtitle")
        self.workbench_project_name.setTextFormat(Qt.PlainText)
        self.workbench_project_name.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        heading.addWidget(self.workbench_project_name, 1)
        self.workbench_calculate = QPushButton()
        self.workbench_calculate.setObjectName("workbenchCalculate")
        self.workbench_calculate.clicked.connect(lambda: self._guard(
            self._open_workbench_primary_action, notice="算量准备"))
        root.addWidget(self.workflow_stepper)

        shell = QSplitter(Qt.Horizontal)
        shell.setObjectName("earthworkWorkspace")
        shell.setChildrenCollapsible(False)
        shell.setHandleWidth(3)
        root.addWidget(shell, 1)
        rail = self.workbench_rail = QWidget()
        rail.setObjectName("earthworkObjectRail")
        rail.setMinimumWidth(248)
        self.workbench_rail_layout = QVBoxLayout(rail)
        self.workbench_rail_layout.setContentsMargins(8, 8, 8, 8)
        self.workbench_rail_layout.setSpacing(4)
        self.workflow_button_group = QButtonGroup(self)
        self.workflow_button_group.setExclusive(True)
        self.source_page_button = QPushButton("1 工程与地形")
        self.section_page_button = QPushButton("2 断面与施工")
        self.results_page_button = QPushButton("3 算量与成果")
        self.workflow_buttons = (self.source_page_button, self.section_page_button, self.results_page_button)
        self.step_pending_badge = set_role(QLabel(), "warning")
        for index, button, action in (
                (0, self.source_page_button, self.show_project_and_terrain),
                (1, self.section_page_button, self._show_preparation_overview),
                (2, self.results_page_button, self._show_workbench_results)):
            set_role(button, "step")
            button.setCheckable(True)
            button.setMinimumHeight(31)
            button.clicked.connect(lambda _checked=False, callback=action: self._guard(callback))
            self.workflow_button_group.addButton(button, index)
            heading.addWidget(button)
            if index == 1:
                heading.addWidget(self.step_pending_badge)
            if index < 2:
                heading.addWidget(set_role(QLabel("›"), "muted"))
        heading.addStretch(1)
        self.review_before_calculate = set_role(QPushButton("核对断面"), "secondary")
        self.review_before_calculate.clicked.connect(lambda: self._guard(self._show_preparation_overview))
        heading.addWidget(self.review_before_calculate)
        heading.addWidget(self.workbench_calculate)
        shell.addWidget(rail)
        main = QWidget()
        content = QVBoxLayout(main)
        content.setContentsMargins(0, 0, 0, 0)
        content.setSpacing(5)
        shell.addWidget(main)
        shell.setStretchFactor(0, 0)
        shell.setStretchFactor(1, 1)
        shell.setSizes([270, 912])
        rail.hide()
        # Older host integrations may still address the section-entry button.
        self.parameter_button = self.drawing_library_button = self.binding_button = self.section_page_button
        self.upstream_button = QPushButton()
        self.upstream_button.clicked.connect(lambda: self._upstream_action())
        self.upstream_button.hide()
        content.addWidget(self.upstream_button)
        self.workflow_hint = QLabel()
        self.workflow_hint.setWordWrap(True)
        set_role(self.workflow_hint, "subtitle")
        self.workflow_hint.hide()
        hint_row = QHBoxLayout()
        hint_row.addWidget(self.workflow_hint, 1)
        self.hint_dismiss = QToolButton()
        self.hint_dismiss.setText("×")
        self.hint_dismiss.setAccessibleName("关闭区段提示")
        self.hint_dismiss.clicked.connect(self._clear_workflow_hint)
        self.hint_dismiss.hide()
        hint_row.addWidget(self.hint_dismiss)
        content.addLayout(hint_row)
        self.draft_banner = QLabel()
        set_role(self.draft_banner, "warning")
        self.draft_banner.setWordWrap(True)
        self.draft_banner.hide()
        content.addWidget(self.draft_banner)
        self.feedback = TaskFeedbackWidget(self)
        self.progress = self.feedback.bar
        content.addWidget(self.feedback)
        self.feedback.hide()
        self.cancel_button = self.feedback.cancel_button
        self.cancel_button.setEnabled(False)
        self.cancel_button.clicked.connect(self._request_cancel)
        self.cancel_button.hide()
        self.workflow_stack = QStackedWidget()
        content.addWidget(self.workflow_stack, 1)

        # Each action stays with the source it changes.
        self.source_page = QWidget()
        self.source_page.setObjectName("workbenchSources")
        source_outer = QHBoxLayout(self.source_page)
        source_outer.setContentsMargins(0, 0, 0, 0)
        source_scroll = self.source_scroll = QScrollArea()
        source_scroll.setWidgetResizable(True)
        source_scroll.setFrameShape(QScrollArea.NoFrame)
        source_scroll.setFixedWidth(300)
        source_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        source_outer.addWidget(source_scroll)
        source_content = QWidget()
        source_content.setObjectName("workbenchSourceContent")
        source_scroll.setWidget(source_content)
        source = QVBoxLayout(source_content)
        source.setContentsMargins(0, 4, 0, 4)
        self.source_guidance = QLabel()
        self.source_guidance.setWordWrap(True)
        set_role(self.source_guidance, "subtitle")
        source.addWidget(self.source_guidance)
        self.design_badge = QLabel()
        project_group, project = _source_card("设计资料", self.design_badge)
        self.design_stale_label = QLabel("水面线成果需更新")
        self.design_stale_label.setStyleSheet("color:#895514;")
        self.design_stale_label.hide()
        project.addWidget(self.design_stale_label)
        self.input_label = QLabel("尚未读取设计资料。")
        self.input_label.setTextFormat(Qt.PlainText)
        self.input_label.setWordWrap(True)
        project.addWidget(self.input_label)
        self.design_summary = QLabel()
        self.design_summary.setWordWrap(True)
        self.design_summary.setTextFormat(Qt.PlainText)
        project.addWidget(self.design_summary)
        project_actions = QHBoxLayout()
        self.import_button = QPushButton("读取水面线成果")
        self.import_button.setProperty("sourceAction", True)
        self.import_button.setToolTip("带入当前工程中已计算的线路、桩号和设计断面。")
        self.import_button.clicked.connect(self._read_current_project_from_button)
        project_actions.addWidget(self.import_button)
        self.load_button = QPushButton("打开项目文件")
        self.load_button.setProperty("sourceAction", True)
        self.load_button.setToolTip("打开已保存的水面线或工程量计算项目。")
        self.load_button.clicked.connect(lambda: self._guard(lambda: self._run_workspace_action(self.choose_input)))
        project_actions.addWidget(self.load_button)
        project.addLayout(project_actions)
        source.addWidget(project_group)
        self.terrain_badge = QLabel()
        terrain_group, terrain = _source_card("计算地形", self.terrain_badge)
        self.terrain_path = QLineEdit()
        self.terrain_path.setReadOnly(True)
        self.terrain_path.setPlaceholderText("导入原始地形图，自动识别测点与等高线")
        self.terrain_path.setToolTip("支持DWG、DXF、测点表及已有地形网格")
        self.terrain_path.hide()
        self.terrain_source_label = QLabel("尚未导入地形")
        self.terrain_source_label.setTextFormat(Qt.PlainText)
        self.terrain_source_label.setWordWrap(True)
        terrain.addWidget(self.terrain_source_label)
        self.terrain_statistics = QLabel()
        self.terrain_statistics.setWordWrap(True)
        terrain.addWidget(self.terrain_statistics)
        self.terrain_coverage = QLabel()
        self.terrain_coverage.setTextFormat(Qt.PlainText)
        self.terrain_coverage.setWordWrap(True)
        terrain.addWidget(self.terrain_coverage)
        self.terrain_gap_button = QPushButton("查看地形缺测区段")
        self.terrain_gap_button.clicked.connect(lambda: self._guard(self._show_terrain_gap))
        self.terrain_gap_button.hide()
        terrain.addWidget(self.terrain_gap_button, alignment=Qt.AlignLeft)
        self.coverage_runner = TaskRunner(self)
        self._coverage_request_key = None
        self._coverage_pending = None
        self.coverage_runner.running_changed.connect(self._coverage_busy_changed)
        self.terrain_path.textChanged.connect(self._refresh_terrain_source_label)
        terrain_actions = QHBoxLayout()
        self.terrain_button = QPushButton("导入地形图")
        self.terrain_button.setProperty("sourceAction", True)
        self.terrain_button.setToolTip("支持地形图、测点表和已有地形网格。")
        self.terrain_button.clicked.connect(self.choose_terrain)
        terrain_actions.addWidget(self.terrain_button)
        self.terrain_recovery = QWidget()
        recovery_actions = QHBoxLayout(self.terrain_recovery)
        recovery_actions.setContentsMargins(0, 0, 0, 0)
        self.terrain_retry_button = QPushButton("重试地形")
        self.terrain_retry_button.setProperty("sourceAction", True)
        self.terrain_retry_button.clicked.connect(self._retry_pending_terrain)
        recovery_actions.addWidget(self.terrain_retry_button)
        self.keep_terrain_button = QPushButton("沿用当前地形")
        self.keep_terrain_button.setProperty("sourceAction", True)
        self.keep_terrain_button.clicked.connect(self._discard_pending_terrain)
        recovery_actions.addWidget(self.keep_terrain_button)
        recovery_actions.addStretch()
        self.terrain_recovery.hide()
        self.terrain_mode = QComboBox()
        self.terrain_mode.addItem("等高点+等高线（自动处理）", "combined")
        self.terrain_mode.hide()
        terrain_actions.addStretch()
        terrain.addLayout(terrain_actions)
        self.terrain_import_hint = QLabel()
        self.terrain_import_hint.setTextFormat(Qt.PlainText)
        self.terrain_import_hint.setWordWrap(True)
        self.terrain_import_hint.hide()
        terrain.addWidget(self.terrain_import_hint)
        terrain.addWidget(self.terrain_recovery)
        source.addWidget(terrain_group)
        profile_group = QWidget()
        profile_actions = QHBoxLayout(profile_group)
        profile_actions.setContentsMargins(4, 6, 4, 6)
        profile_actions.addWidget(set_role(QLabel("天然地形纵断面"), "sectionLabel"))
        profile_actions.addStretch()
        self.centerline_source_button = QPushButton("剖纵断面")
        self.centerline_source_button.setProperty("sourceAction", True)
        self.centerline_source_button.setToolTip("沿线路中心轴线剖取天然地形高程。")
        self.centerline_source_button.clicked.connect(lambda: self._guard(self.open_centerline_profile))
        profile_actions.addWidget(self.centerline_source_button, alignment=Qt.AlignLeft)
        terrain.addWidget(profile_group)
        source.addStretch()
        source_plan = QVBoxLayout()
        source_plan.setContentsMargins(6, 4, 0, 0)
        source_outer.addLayout(source_plan, 1)
        self.workflow_stack.addWidget(self.source_page)
        self._build_terrain_plan(source_plan)

        self.section_page = QWidget()
        section_outer = QVBoxLayout(self.section_page)
        section_outer.setContentsMargins(0, 0, 0, 0)
        self._build_section_preparation(section_outer)
        self.section_scroll = QScrollArea()
        self.section_scroll.setWidgetResizable(True)
        self.section_scroll.setFrameShape(QScrollArea.NoFrame)
        self.section_views.addWidget(self.section_scroll)
        self.connection_page = QScrollArea()
        self.connection_page.setWidgetResizable(True)
        self.connection_page.setFrameShape(QScrollArea.NoFrame)
        self.section_views.addWidget(self.connection_page)
        section_content = _SectionWorkspaceContent()
        section_content.setObjectName("earthworkSectionContent")
        self.section_scroll.setWidget(section_content)
        section = QVBoxLayout(section_content)
        section.setContentsMargins(12, 9, 9, 6)
        section.setSpacing(6)
        self.section_header = ObjectWorkspaceHeader()
        self.section_title = self.section_header.title
        self.section_span = self.section_header.meta
        self.same_type_button = self.section_header.add_action("应用到同类…", lambda: self._guard(
            lambda: self._open_channel_batch(self._header_asset)))
        self.toggle_scope_button = self.section_header.add_action("本次不计", lambda: self._guard(
            lambda: self._change_preparation_scope({self._header_asset_key}, not self._header_asset.get("enabled", True))))
        context_actions = self.section_header.actions
        self.connection_settings_button = QPushButton("变更连接断面 / 高程…")
        self.connection_settings_button.hide()
        self.connection_settings_button.clicked.connect(lambda: self._guard(
            lambda: self._show_connection_editor(self.connection_settings_button.property("candidateId"))))
        context_actions.addWidget(self.connection_settings_button)
        self.other_profile_button = QPushButton("编辑设计高程")
        self.other_profile_button.clicked.connect(lambda: self._guard(self._edit_control_elevations))
        context_actions.addWidget(self.other_profile_button)
        self.culvert_cover_button = QPushButton("预览覆土纵断面")
        self.culvert_cover_button.clicked.connect(lambda: self._guard(lambda: self._run_editor_tool(self.generate_cover)))
        context_actions.addWidget(self.culvert_cover_button)
        section.addWidget(self.section_header)
        self.connection_banner = set_role(QFrame(), "connectionBanner")
        banner = QHBoxLayout(self.connection_banner)
        banner.setContentsMargins(10, 5, 8, 5)
        self.connection_summary = QLabel()
        self.connection_summary.setWordWrap(True)
        banner.addWidget(self.connection_summary, 1)
        self.confirm_estimate_button = QPushButton("按当前估算转正")
        self.confirm_estimate_button.clicked.connect(lambda: self._guard(self._confirm_workspace_estimate))
        banner.addWidget(self.confirm_estimate_button)
        self.connection_banner.hide()
        section.addWidget(self.connection_banner)
        self.section_editor_layout = QVBoxLayout()
        self.section_editor_layout.setContentsMargins(0, 0, 0, 0)
        section.addLayout(self.section_editor_layout, 1)
        self.section_empty_label = QLabel("请选择工程对象")
        self.section_empty_label.setAlignment(Qt.AlignCenter)
        self.section_empty_label.setWordWrap(True)
        self.section_editor_layout.addWidget(self.section_empty_label)
        self.workspace_status = QLabel()
        self.workspace_status.setWordWrap(True)
        self.workspace_status.hide()
        section.addWidget(self.workspace_status)
        self._build_section_scope()
        self._build_pipe_construction()
        self._build_preparation_overview()
        self._build_section_object_summary()
        self.gate_page = GateSectionPage(self.section_views)
        self.gate_page.draft_changed.connect(self._workspace_draft_changed)
        self.gate_page.applied.connect(self._apply_gate_section)
        self.gate_page.batch_requested.connect(lambda asset: self._guard(lambda: self._open_channel_batch(source=asset)))
        self.gate_page.exclude_requested.connect(lambda enabled: self._guard(lambda: self._toggle_gate_excluded(not enabled)))
        self.section_views.addWidget(self.gate_page)
        self.workflow_stack.addWidget(self.section_page)
        self.section_views.currentChanged.connect(self._sync_workbench_navigation)

        self.workflow_stack.addWidget(self._build_results_page())
        self.workflow_stack.currentChanged.connect(self._sync_workbench_navigation)
        self.source_page_button.setChecked(True)

    def show_project_and_terrain(self):
        return self._navigate_workflow(0, prepare=False)

    def _show_workflow_hint(self, kind, message):
        self._workflow_hint_kind = kind
        self.workflow_hint.setText(message)
        self.workflow_hint.show()
        self.hint_dismiss.show()

    def _clear_resolved_hint(self, kind):
        if getattr(self, "_workflow_hint_kind", None) == kind:
            self._clear_workflow_hint()

    def _clear_workflow_hint(self):
        self._workflow_hint_kind = None
        self.workflow_hint.clear()
        self.workflow_hint.hide()
        self.hint_dismiss.hide()

    def _navigate_workflow(self, index, *, prepare=True):
        index = max(0, min(2, int(index)))
        if self.workflow_stack.currentIndex() != index:
            self._clear_design_notice()
            self._clear_workflow_hint()
        if not self.runner.isRunning() and not self.feedback.active and not self.feedback.has_warnings:
            self.feedback.hide()
        self.workflow_stack.setCurrentIndex(index)
        if (index == 1 and prepare and self.section_views.currentWidget() is self.section_scroll
                and self._workbench_object is not None and not self.runner.isRunning()):
            self._ensure_section_workspace()
        self._sync_workbench_navigation()
        self._refresh_workflow()
        return True

    def _sync_workbench_navigation(self, *_):
        page = self.workflow_stack.currentIndex()
        self.workbench_rail.setVisible(page == 1)
        view = self.section_views.currentWidget()
        object_open = page == 1 and view in (
            self.section_scroll, self.pipe_page, self.pipe_special_page, self.pipe_profile_page,
            self.route_profile_page, self.section_object_summary, self.gate_page, self.connection_page)
        self.workflow_button_group.setExclusive(False)
        for button in self.workflow_buttons:
            button.setChecked(page == self.workflow_button_group.id(button))
        self.workflow_button_group.setExclusive(True)
        key = self._workbench_object if object_open else None
        if key and view is self.pipe_profile_page and getattr(self, "_pipe_whole_object", True):
            entry = self._pipe_source_entry(*key)
            key = entry[0] if entry else None
        elif page == 1 and view is self.route_profile_page:
            key = self._channel_profile_key
        self._select_preparation_object(key, view=view)
        self.overview_entry_button.setChecked(page == 1 and view is self.preparation_overview)
        if hasattr(self, "structure_filter"):
            self._refresh_workbench_primary_action(self._workbench_readiness(),
                                                   self.runner.isRunning() or getattr(self, "_ui_busy", False))

    def _gate_entry(self, route_id, asset_id):
        return self._gate_objects.get((route_id, asset_id))

    def _show_gate_section(self, owner, asset, *, field=None):
        key = route_identity(owner), str(asset["asset_id"])
        self._navigate_workflow(1, prepare=False)
        self._workbench_object = key
        self.gate_page.bind(key, owner, asset, gate_reference_asset(self._inputs, owner, asset))
        self.section_views.setCurrentWidget(self.gate_page)
        self._sync_workbench_navigation()
        if field in self.gate_page.edits:
            self.gate_page.edits[field].setFocus()

    @records_edit("应用闸室修改")
    def _apply_gate_section(self, key, candidate):
        entry = self._gate_entry(*key)
        if entry is None:
            return
        owner, asset = entry
        owner["assets"][owner["assets"].index(asset)] = candidate
        self.gate_page.accept(key)
        self._refresh_source_diagnostics()
        self._invalidate()
        self._refresh_assets()
        self._rebase_auxiliary_draft()
        self._log(f"{candidate['name']}的闸室结构设置已应用。")

    def _toggle_gate_excluded(self, enabled):
        if not self._workbench_object:
            return
        entry = self._gate_entry(*self._workbench_object)
        if entry is None or not self._require_applied_workspace():
            return
        self._apply_inclusion([entry[1]], enabled)

    def _refresh_gate_context(self):
        entries = {(route_identity(owner), str(asset["asset_id"])): (owner, asset)
                   for owner in self._inputs.get("networks", ()) for asset in owner.get("assets", ())
                   if is_sluice_gate(asset)}
        self._gate_objects = entries
        self.gate_page.retain_drafts(entries)
        if self.section_views.currentWidget() is self.gate_page and self._workbench_object in entries:
            owner, asset = entries[self._workbench_object]
            self.gate_page.bind(self._workbench_object, owner, asset, gate_reference_asset(self._inputs, owner, asset))

    def _workbench_readiness(self):
        snapshot = self._section_preparation()
        path = self.terrain_path.text().strip()
        cache = self._terrain_identity.get("cache_path")
        cache_available = bool(self._terrain_identity.get("cache_sha256")) and _terrain_file_available(cache)
        had_terrain = bool(path or cache or self._pending_terrain_note)
        terrain_ready = not self._terrain_import_failed and (
            _terrain_file_available(path) or cache_available)
        flags = (terrain_ready, had_terrain and not terrain_ready,
                 self._workspace_has_draft(), self._workbench_design_stale and bool(self._source_hash))
        cached = self._readiness_cache
        if cached is None or cached[0] is not snapshot or cached[1] != flags:
            state = workbench_readiness(snapshot, terrain_ready=flags[0], terrain_failed=flags[1],
                                        has_draft=flags[2], design_stale=flags[3])
            self._readiness_cache = snapshot, flags, state
        return self._readiness_cache[2]

    @staticmethod
    def _workbench_action_text(readiness, action=None):
        action = action or ("confirm" if readiness.can_calculate else readiness.action)
        if action == "design" and readiness.design_stale:
            return "更新水面线成果"
        if action == "task" and readiness.priority_task:
            return readiness.priority_task.action_label
        return _ACTION_LABELS[action]

    def _refresh_workbench_primary_action(self, readiness, busy):
        on_source = self.workflow_stack.currentWidget() is self.source_page
        on_results = self.workflow_stack.currentWidget() is self.results_page
        direct = on_source and readiness.can_calculate and readiness.pending_count == 0 and not readiness.has_draft
        self.workbench_calculate.setText("直接确认并算量 →" if direct else "检查断面 →" if on_source else "确认算量范围 →")
        reason = ("查看各建筑物的断面、纵断面和施工参数" if on_source else
                  "核对本次可算、待补和不计的区段")
        self.workbench_calculate.setToolTip("按当前计量范围开始算量" if direct else reason)
        self.workbench_calculate.setEnabled(not busy and (not on_source or readiness.has_design))
        self.workbench_calculate.setVisible(not on_results)
        self.review_before_calculate.setVisible(direct)
        self.review_before_calculate.setEnabled(not busy)
        next_primary = (readiness.has_design and not readiness.design_stale and not readiness.terrain_action
                        if on_source else self.section_views.currentWidget() is self.preparation_overview)
        set_role(self.workbench_calculate, "primary" if next_primary and not readiness.has_draft else "secondary")
        source_complete = readiness.has_design and not readiness.design_stale and not readiness.terrain_action
        complete = (source_complete, readiness.can_calculate and not readiness.has_draft
                    and readiness.pending_count == 0, bool(self._valid))
        for index, button in enumerate(self.workflow_buttons):
            completed = complete[index] and self.workflow_stack.currentIndex() != index
            if button.property("stepComplete") != completed:
                button.setProperty("stepComplete", completed)
                button.setIcon(FluentIcon.ACCEPT.icon() if completed else QIcon())
            button.setAccessibleDescription("当前步骤" if button.isChecked() else "已就绪" if completed else "待核对")
        pending = sum(entry.construction_pending for entry in readiness.rows) + len(readiness.pending_support)
        self.step_pending_badge.setText(f"待补 {pending}")
        self.step_pending_badge.setVisible(bool(pending))
        self.draft_banner.setVisible(readiness.has_draft)
        if readiness.has_draft:
            self.draft_banner.setText(self._workbench_draft_label())

    def _open_workbench_primary_action(self):
        if self.workflow_stack.currentWidget() is self.source_page:
            readiness = self._workbench_readiness()
            if readiness.can_calculate and not readiness.pending_count and not readiness.has_draft:
                self._navigate_workflow(2, prepare=False)
                return self.start_calculation()
            return self._show_preparation_overview()
        if self._navigate_workflow(2, prepare=False):
            self._show_calculation_confirmation()
            return True
        return False

    def _show_workbench_results(self):
        self._results_preparing = False
        return self._navigate_workflow(2)

    def _open_workbench_readiness_action(self, action=None):
        readiness = self._workbench_readiness()
        action = action or ("confirm" if readiness.can_calculate else readiness.action)
        if action in _SOURCE_ACTIONS:
            if not self._navigate_workflow(0):
                return False
            if action == "design":
                self._focus_design_source()
            else:
                target = self.terrain_retry_button if action == "retry_terrain" and self._pending_terrain_path else self.terrain_button
                self.source_scroll.ensureWidgetVisible(target)
                target.setFocus(Qt.OtherFocusReason)
            return True
        if action == "draft":
            self._draft_controls()
            return True
        if action == "task" and readiness.priority_task:
            self._open_section_task(readiness.priority_task)
            return True
        if action == "scope":
            return self._open_section_scope()
        if action == "confirm" and readiness.can_calculate:
            self._require_current_project_source()
            if self._navigate_workflow(2, prepare=False):
                self._show_calculation_confirmation()
                return True
        return False

    def _set_workspace_status(self, text):
        self.workspace_status.setText(text)
        self.workspace_status.setVisible(bool(text))

    def _focus_design_source(self):
        target = self.import_button if self.import_button.isEnabled() else self.load_button
        self.source_scroll.ensureWidgetVisible(target)
        target.setFocus(Qt.OtherFocusReason)

    def _refresh_source_actions(self, readiness):
        self.design_stale_label.setVisible(readiness.design_stale)
        can_read_current_design = self._project_provider is not None
        self.import_button.setEnabled(can_read_current_design)
        primary = None
        if readiness.action == "design" and (not readiness.has_design or readiness.design_stale):
            primary = self.import_button if can_read_current_design else self.load_button
            guidance = ("读取最新的水面线成果，更新线路和设计断面。" if readiness.design_stale else
                        "读取当前工程的水面线成果，或打开已保存的项目文件。" if can_read_current_design else
                        self.load_button.toolTip())
        elif readiness.terrain_action:
            primary = (self.terrain_retry_button
                       if readiness.terrain_action == "retry_terrain" and self._pending_terrain_path
                       else self.terrain_button)
            guidance = "恢复地形后，即可核对计量范围。" if readiness.terrain_action == "retry_terrain" else "导入地形图后，即可核对计量范围。"
        elif readiness.can_calculate:
            guidance = "资料已就绪，可检查施工断面或进入算前确认。"
        else:
            guidance = "在「2 断面与施工」中核对待办和计量范围。"
        self.source_guidance.setText(guidance)
        self.design_badge.setText("待更新" if readiness.design_stale else "已读入" if readiness.has_design else "待读入")
        set_role(self.design_badge, "success" if readiness.has_design and not readiness.design_stale else "warning")
        self._refresh_source_summary(readiness)
        for button in (self.import_button, self.load_button, self.terrain_button, self.terrain_retry_button):
            active = button is primary
            if button.property("sourcePrimary") != active:
                button.setProperty("sourcePrimary", active)
                set_role(button, "primary" if active else "secondary")

    def _refresh_source_summary(self, readiness):
        snapshot = readiness.snapshot
        if getattr(self, "_source_card_snapshot", None) is not snapshot:
            self._source_card_snapshot = snapshot
            self._source_plans = source_routes(self._inputs, snapshot)
            self._source_coverage_routes = coverage_route_key(self._source_plans)
            route_names = list(dict.fromkeys(row.route_name for row in snapshot.rows if row.route_id))
            name = self._source_channel_name or self._inputs.get("project_name") or (
                route_names[0] if len(route_names) == 1 else "")
            self.workbench_project_name.setText(name)
            self.workbench_project_name.setToolTip(name)
            self.workbench_project_name.setVisible(bool(name))
            summary = design_summary(self._source_plans, snapshot.rows)
            self.design_summary.setText(summary)
            self.design_summary.setVisible(bool(summary))
        failed = self._terrain_import_failed
        built = self._tin is not None
        self.terrain_badge.setText("读取失败" if failed else "已建网" if built else
                                   "已保存" if readiness.terrain_ready else "待导入")
        set_role(self.terrain_badge, "danger" if failed else "success" if built else "chip")
        terrain_key = id(self._terrain_identity), id(self._tin)
        if terrain_key != getattr(self, "_terrain_card_key", None):
            self._terrain_card_key = terrain_key
            stats = terrain_statistics(self._terrain_identity, self._tin)
            self.terrain_statistics.setText(stats)
            self.terrain_statistics.setVisible(bool(stats))
        if self.workflow_stack.currentWidget() is not self.source_page or self._shutting_down:
            if self._coverage_request_key is not None and self.coverage_runner.isRunning():
                self._coverage_request_key = None
                self._coverage_pending = None
                self.coverage_runner.invalidate()
            return
        # A verified construction gap can extend beyond a fully covered centreline.
        gap_report = (self._result or {}).get("terrain_unmeasured_ranges") if self._valid else None
        gaps = (gap_report or {}).get("ranges", ())
        self.terrain_gap_button.setVisible(bool(gaps))
        key = id(self._tin), self._source_coverage_routes, len(gaps), failed
        if self._coverage_request_key == key:
            return
        self._coverage_request_key = key
        self._coverage_pending = None
        if self.coverage_runner.isRunning():
            self.coverage_runner.invalidate()
        self.terrain_coverage.setVisible(bool(gaps or (built and self._source_plans)))
        if gaps:
            self.terrain_coverage.setText(f"施工断面地形缺测 {len(gaps)} 段")
            set_role(self.terrain_coverage, "warning")
        elif built and self._source_plans and not failed:
            self.terrain_coverage.setText("正在核对轴线地形覆盖…")
            set_role(self.terrain_coverage, "muted")
            self._coverage_pending = (self._tin, self._source_plans, key)
            self._coverage_busy_changed(self.coverage_runner.isRunning())
        else:
            self.terrain_coverage.hide()

    def _show_terrain_gap(self):
        if self._show_workbench_results():
            for row, (kind, _) in enumerate(self._result_scope_targets):
                if kind == "地形缺测":
                    self._locate_result_issue(row)
                    break

    def _coverage_busy_changed(self, running):
        if running or self._shutting_down or not self._coverage_pending:
            return
        tin, routes, key = self._coverage_pending
        self._coverage_pending = None

        def show(text, role):
            if key == self._coverage_request_key:
                self.terrain_coverage.setText(text)
                set_role(self.terrain_coverage, role)

        def show_coverage(missing):
            if not missing:
                show("轴线中心线已覆盖（施工放坡范围将在算量时核验）", "success")
            else:
                length = "不足 0.001" if missing < .001 else f"{missing:,.3f}".rstrip("0").rstrip(".")
                show(f"轴线地形缺测 {length} m", "warning")

        self.coverage_runner.submit(lambda token: terrain_coverage(tin, routes, token),
            on_success=show_coverage,
            on_error=lambda error: show(f"轴线覆盖待核对 · {error}", "warning"))

    def _refresh_terrain_source_label(self):
        path = self.terrain_path.text().strip()
        pending = self._pending_terrain_path
        lines = []
        if path:
            caption = "当前地形：" if self._tin is not None else "工程地形："
            lines.append(caption + terrain_source_name(path))
        if pending:
            lines.append("待导入：" + terrain_source_name(pending))
        self.terrain_source_label.setText("\n".join(lines) or "尚未导入地形")
        self.terrain_source_label.setToolTip("\n".join(filter(None, (path, pending))))
        self.terrain_button.setText("更换地形图" if path else "导入地形图")
        self.terrain_retry_button.setText("重试地形" if self._pending_terrain_note else "导入所选地形")
        show_recovery = bool(pending) and not self.runner.isRunning()
        self.terrain_recovery.setVisible(show_recovery)
        self.terrain_retry_button.setVisible(show_recovery)
        self.keep_terrain_button.setVisible(bool(pending and path) and not self.runner.isRunning())
        if pending:
            hint = self._pending_terrain_note or "读取完成后采用所选地形。"
        elif self._terrain_map_note:
            hint = self._terrain_map_note
        elif self.map_terrain_runner.isRunning():
            hint = "正在恢复工程中保存的地形。"
        else:
            hint = ""
        self.terrain_import_hint.setText(hint)
        self.terrain_import_hint.setVisible(bool(hint))

    def _retry_pending_terrain(self):
        if self._pending_terrain_path:
            self._guard(lambda: self.load_terrain_path(self._pending_terrain_path))

    def _discard_pending_terrain(self):
        self._pending_terrain_path = ""
        self._pending_terrain_note = ""
        self.feedback.hide()
        self._refresh_workflow()

    def _show_records(self):
        self._navigate_workflow(2, prepare=False)
        self.records_toggle.setChecked(True)
        self.messages.ensureCursorVisible()

    def _workspace_has_draft(self):
        return bool((self._section_workspace is not None and self._section_workspace.has_pending_draft())
            or (self._pending_workspace_state or {}).get("editor", {}).get("pending_draft")
            or (self._connection_draft_state and not getattr(self, "_opening_connections", False))
            or self._section_drafts
            or self.gate_page.first_draft()
            or self.pipe_general.first_unapplied_edit()
            or self._pending_pipe_profile()
            or self.pipe_segments.first_unapplied_edit()
            or self._pending_trenchless_edit())

    def _pending_profile_edit_target(self, profile):
        scope = self._pipe_source_entry(*profile)
        target = self.pipe_profile_editor.draft_location(profile)
        member = self._pipe_source_entry(*target)
        return (target if member and scope and member[0] == scope[0] else profile)

    def _workbench_draft_label(self):
        target = self.pipe_general.first_unapplied_edit()
        if not target and (profile := self._pending_pipe_profile()):
            profile_target = self._pending_profile_edit_target(profile)
            source = self._pipe_source_entry(*profile_target)
            if source:
                _, owner, asset = source
                target = route_identity(owner), asset["asset_id"]
        if not target:
            target = self.pipe_segments.first_unapplied_edit()
        if not target:
            target = self.gate_page.first_draft()
        if not target and (key := self._pending_trenchless_edit()) is not None:
            row = self._trenchless_draft_row(key)
            return f"当前有未应用修改 · {row.name} · {row.span}"
        if not target and self._connection_draft_state and not getattr(self, "_opening_connections", False):
            rows = self._connection_draft_state.get("rows") or {}
            first = next((row for row in self._section_preparation().rows if row.transition_id in rows), None)
            if first is not None:
                return f"当前有未应用修改 · {first.name} · {first.span}"
            return "当前有未应用修改 · 连接段设置"
        if not target:
            editor = self._section_workspace
            if editor is not None and editor.has_pending_draft():
                target = editor.selected_route_id(), editor.selected_asset_id()
            else:
                restored = (self._pending_workspace_state or {}).get("editor", {})
                target = (restored.get("route_id"), restored.get("part_id") or restored.get("group_id"))
                if not target[1]:
                    target = next(iter(self._section_drafts), target)
        for row in self._section_preparation().rows:
            if row.route_id != target[0]:
                continue
            if row.asset_id == target[1]:
                return f"当前有未应用修改 · {row.name} · {row.span}"
            for part in row.parts:
                if part.asset_id == target[1]:
                    return f"当前有未应用修改 · {row.name} · {part.span}"
        return "当前有未应用修改"

    def _require_applied_workspace(self, *, apply_all=False):
        if (getattr(self, "_resolving_draft", False) or getattr(self, "_restoring", False)
                or not self._workspace_has_draft()):
            return True
        decision = "apply" if apply_all else self._draft_leave_decision()
        if decision == "review":
            if self._connection_draft_state and not getattr(self, "_opening_connections", False):
                self.open_transition_connections()
            else:
                self._reveal_draft_workspace()
                self._draft_controls()
            return False
        if decision == "stay":
            self._sync_workbench_navigation()
            return False
        original_step = self.workflow_stack.currentIndex()
        original_view = self._view_state()
        self._resolving_draft = True
        try:
            while self._workspace_has_draft():
                target = self._draft_controls()
                if target is None:
                    return False
                apply, discard, pending = target
                if decision == "apply":
                    apply()
                else:
                    discard()
                if pending():
                    self._focus_invalid_draft()
                    return False
            if original_step != self.workflow_stack.currentIndex():
                self._navigate_workflow(original_step, prepare=False)
            if original_step == 1 and original_view != self._view_state():
                self._restore_workflow_editor(original_view)
            return True
        finally:
            self._resolving_draft = False
            self._refresh_workflow()

    def _draft_leave_decision(self):
        count = len(self._draft_member_keys())
        return confirm_draft_leave(self, self._workbench_draft_label(), count=count)

    def _reveal_draft_workspace(self):
        window = self.window()
        index = getattr(window, "_panel_stack_indexes", {}).get("earthwork")
        if index is not None and window.stack.currentIndex() != index:
            window._switch_to(index)

    def _focus_invalid_draft(self):
        self._reveal_draft_workspace()
        page = self.section_views.currentWidget()
        edits = [edit for edit in page.findChildren(QLineEdit) if edit.isVisibleTo(page) and edit.isEnabled()]
        invalid = next((edit for edit in edits if not edit.hasAcceptableInput()), None)
        if invalid is None:
            invalid = next((edit for edit in edits if edit.property("ewDirty") and
                            (not edit.text().strip() or not _numeric_text(edit.text()))), None)
        if invalid is None:
            invalid = next((edit for edit in edits if edit.property("ewDirty") or edit.isModified()), None)
        if invalid is not None:
            from .theme import set_state
            set_state(invalid, "ewInvalid", True)
            invalid.setFocus()
            invalid.selectAll()
            invalid.textEdited.connect(lambda *_: set_state(invalid, "ewInvalid", False),
                                       Qt.SingleShotConnection)
        self._set_workspace_status("请核对标出的修改后再继续。")

    def _active_apply_button(self):
        if (not hasattr(self, "gate_page") or self.workflow_stack.currentWidget() is not self.section_page
                or self.runner.isRunning()):
            return None
        page = self.section_views.currentWidget()
        if page is self.connection_page and page.widget():
            return page.widget().apply_current_button
        if page is self.section_scroll:
            return self._section_workspace.active_apply_button() if self._section_workspace is not None else None
        if page is self.pipe_page:
            return self.pipe_general.save_button
        if page is self.pipe_special_page:
            return self.pipe_segments.save_button
        if page in (self.pipe_profile_page, self.route_profile_page):
            return self.pipe_profile_editor.apply
        if page is self.gate_page:
            return self.gate_page.apply_button
        if page is self.section_object_summary:
            return self.section_bore_card.save_button
        return None

    def event(self, event):
        if event.type() in (QEvent.ShortcutOverride, QEvent.KeyPress) and (
                (event.modifiers() & ~Qt.KeypadModifier) == Qt.ControlModifier
                and event.key() in (Qt.Key_Return, Qt.Key_Enter)):
            button = self._active_apply_button()
            if button is not None and button.isVisible() and self._workspace_has_draft():
                event.accept()
                if event.type() == QEvent.KeyPress and button.isEnabled() and not event.isAutoRepeat():
                    button.click()
                return True
        return super().event(event)

    def _draft_controls(self):
        if self._connection_draft_state and not getattr(self, "_opening_connections", False):
            editor = self.connection_page.widget()
            if self.section_views.currentWidget() is self.connection_page and editor and editor._has_draft():
                return editor._apply_current, editor._discard, lambda: bool(
                    self.connection_page.widget() is editor and editor._has_draft())
            return (self.open_transition_connections, lambda: setattr(self, "_connection_draft_state", None),
                    lambda: bool(self._connection_draft_state))
        general = self.pipe_general.first_unapplied_edit(include_scope=True)
        if general and self._pipe_entry(*general[0]):
            self._open_pipe_general_draft(*general)
            editor = self.pipe_general
            return editor.save_button.click, editor.cancel_button.click, lambda: editor.first_unapplied_edit(include_scope=True) == general
        profile = self._pending_pipe_profile()
        if profile and self._pipe_source_entry(*profile):
            editor = self.pipe_profile_editor
            self._show_pipe_source(*self._pending_profile_edit_target(profile), exact=editor.draft_is_exact(profile))
            return editor.apply.click, editor.cancel.click, lambda: self._pending_pipe_profile() == profile
        special = self.pipe_segments.first_unapplied_edit()
        if special:
            self._show_pipe_specials(*special)
            editor = self.pipe_segments
            return editor.save, editor.cancel, lambda: editor.first_unapplied_edit() == special
        if (key := self.gate_page.first_draft()) and (entry := self._gate_entry(*key)):
            self._show_gate_section(*entry)
            editor = self.gate_page
            return editor.apply_button.click, editor.discard_button.click, lambda: editor.first_draft() == key
        if (key := self._pending_trenchless_edit()) is not None:
            self._show_section_object_summary(self._trenchless_draft_row(key))
            self.section_bore_card.select_edit(key)
            editor = self.section_bore_card
            return editor.save_button.click, editor.cancel_button.click, lambda: self._pending_trenchless_edit() == key
        self._show_section_detail()
        if self._section_workspace is None:
            self._ensure_section_workspace()
        if self._section_workspace is not None:
            saved_key = None
            if not self._section_workspace.has_pending_draft() and self._section_drafts:
                saved_key = next(iter(self._section_drafts))
                self._open_section_preparation_item(*saved_key)
            self._section_workspace.set_inspection_mode(False)
            self._workbench_object = (self._section_workspace.selected_route_id(), self._section_workspace.selected_asset_id())
            self._sync_workbench_navigation()
            editor = self._section_workspace
            def still_pending():
                return (editor.has_pending_draft() or saved_key in self._section_drafts
                        or bool((self._pending_workspace_state or {}).get("editor", {}).get("pending_draft")))
            def discard():
                if saved_key:
                    self._section_drafts.pop(saved_key, None)
                editor.discard_draft_button.click()
            def apply():
                if editor.scope_panel.export_draft(editor._asset() or {}):
                    if not editor.apply_waterstop_draft():
                        return
                if editor.has_pending_draft():
                    editor.set_inspection_mode(False)
                    editor._update_impact()
                    editor.apply_button.click()
            return apply, discard, still_pending
        return None

    def _select_workspace_asset(self):
        if self._section_workspace is None:
            return False
        identity = self._section_workspace.selected_asset_id()
        route = self._section_workspace.selected_route_id()
        for row, (owner, asset) in enumerate(self._all_assets()):
            if asset.get("asset_id") == identity and route_identity(owner) == route:
                self.table.selectRow(row)
                return True
        return False

    def _run_workspace_action(self, callback, *, select_asset=False):
        if not self._require_applied_workspace():
            return
        if select_asset and not self._select_workspace_asset():
            return
        callback()
        if (self.workflow_stack.currentIndex() == 1 and self.section_views.currentWidget() is self.section_scroll
                and not self.runner.isRunning()):
            self._ensure_section_workspace()

    def _run_editor_tool(self, callback):
        if not self._select_workspace_asset():
            raise ValueError("请先选择要设置的工程对象。")
        callback()
        if (not self.runner.isRunning() and self.workflow_stack.currentIndex() == 1
                and self.section_views.currentWidget() is self.section_scroll):
            self._ensure_section_workspace()

    def _rebase_auxiliary_draft(self):
        """Keep typed edits on the current inputs after changing a source or template."""
        from .workbench_panel import serialize_inputs

        editor = self._section_workspace
        if editor is None or not editor.has_pending_draft():
            return
        current = serialize_inputs(self._inputs)
        if current == self._workspace_inputs:
            return
        self._workspace_source = None
        state = editor.export_workspace_state()
        def edited_spans(inputs):
            return [(asset.get("asset_id"),asset.get("station_start"),asset.get("station_end"))
                    for owner in inputs.get("networks",()) if route_identity(owner)==state["route_id"]
                    for asset in owner.get("assets",()) if asset_root(asset)==state["group_id"]]
        previous = edited_spans(self._workspace_inputs)
        if not previous or previous != edited_spans(current):
            return
        # Only replay values the user actually typed. The other fields should
        # take their values from the newly adopted template or design profile.
        dirty = {}
        for path, value in state["parameter_text"].items():
            baseline = state["parameter_baseline"].get(path)
            try:
                unchanged = float(value)==baseline if value.strip() else baseline is None
            except ValueError:
                unchanged = False
            if not unchanged:
                dirty[path] = value
        state["parameter_text"] = dirty
        state["parameter_baseline"] = {k:v for k,v in state["parameter_baseline"].items() if k in dirty}
        self._pending_workspace_state = {"basis":self._workspace_basis(current),"editor":state}
        self._dispose_section_workspace()
        if self.workflow_stack.currentIndex() == 1 and self.section_views.currentWidget() is self.section_scroll:
            QTimer.singleShot(0, self, lambda: self._ensure_section_workspace()
                              if self._section_workspace is None and not self._shutting_down else None)

    def _edit_control_elevations(self):
        if self._select_workspace_asset():
            self.import_profile()
            self._rebase_auxiliary_draft()
            self._ensure_section_workspace()

    def _workspace_preview_context(self, request, accuracy):
        if request.get("tin") is None and not request.get("path"):
            return None
        from 土石方计算.services.workbench_calculator import query_workbench_section
        def preview(inputs, asset_id, station, side="right", token=None, route_id=None):
            if token is None:
                from types import SimpleNamespace
                token = SimpleNamespace(is_cancelled=False, raise_if_cancelled=lambda: None)
            tin = self._ensure_tin(token, request)
            token.raise_if_cancelled()
            identity = f"{route_id}::{asset_id}" if route_id else asset_id
            return query_workbench_section(tin, inputs, identity, station, side, accuracy)
        return preview

    def _workspace_source_is_current(self):
        return (self._workspace_source is not None and self._workspace_source[0] is self._inputs
                and self._workspace_source[1] == self._input_revision)

    def _ensure_section_workspace(self):
        from .workbench_panel import serialize_inputs
        if self._tin is None and self.terrain_path.text() and not getattr(self, "_terrain_import_failed", False):
            if not self.runner.isRunning():
                request = self._terrain_request()
                def loaded(tin):
                    if self.terrain_path.text() != request["path"]:
                        return
                    self._accept_tin(tin)
                    self._ensure_section_workspace()
                def failed(error):
                    self._terrain_import_failed = True
                    self._log("断面工作区地形读取失败：" + str(error))
                    self._set_workspace_status("地形读取失败，请在「工程与地形」重新导入。")
                    self._ensure_section_workspace()
                self._submit_task(lambda token: self._ensure_tin(token, request),
                    title="准备断面地形", message="正在读取地形，供断面预览和排架逐柱取高。",
                    on_success=loaded, on_error=failed, transient_success=True)
            return self._section_workspace
        editor = self._section_workspace
        # A source change still uses the full persisted snapshot, but navigating
        # between objects of the same project does not copy every route again.
        snapshot = self._workspace_inputs if self._workspace_source_is_current() else serialize_inputs(self._inputs)
        request, accuracy = self._terrain_request(), self._accuracy()
        preview_options = {key: value for key, value in request.items() if key not in {"tin", "terrain_progress"}}
        preview_basis = id(request["tin"]), preview_options, accuracy
        if editor is not None and snapshot == self._workspace_inputs:
            self._workspace_source = self._inputs, self._input_revision
            if preview_basis != self._workspace_preview_basis:
                editor.set_preview_context(self._workspace_preview_context(request, accuracy), request["tin"])
                self._workspace_preview_basis = preview_basis
            self._apply_section_open_request(editor)
            self._refresh_workspace_actions()
            return editor
        if editor is not None and editor.has_pending_draft():
            self._set_workspace_status("设计资料已更新。请先处理当前草稿。")
            return editor
        selected = editor.selected_asset_id() if editor else None
        route = editor.selected_route_id() if editor else None
        if not selected:
            try:
                owner, asset = self.selected_asset()
                selected = asset.get("asset_id")
                route = route_identity(owner)
            except ValueError:
                pass
        self._dispose_section_workspace()
        if not self._all_assets():
            self.section_empty_label.show()
            return None
        from .engineering_drawings_dialog import ConstructionSectionWorkspace
        inspection = self._section_open_request is not None and self._section_open_request[2] is None
        editor = ConstructionSectionWorkspace(self.section_page, inputs=self._inputs,
            preview_callback=self._workspace_preview_context(request, accuracy), terrain=request["tin"],
            prepare_defaults=not inspection)
        # The outer page must shrink to the viewport; the embedded editor owns
        # scrolling in its middle area and keeps range/adoption controls fixed.
        editor.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Ignored)
        self._section_workspace = editor
        editor.materials_widget.edit_history = self.edit_history
        editor.quantity_result = lambda: self._result if self._valid else None
        editor.navigate_with_draft = self._require_applied_workspace
        editor.object_drafts = self._section_drafts
        self._workspace_inputs = snapshot
        self._workspace_source = self._inputs, self._input_revision
        self._workspace_preview_basis = preview_basis
        editor.use_workbench_navigation()
        support_hidden = editor.support_button.isHidden()
        self.section_header.actions.insertWidget(0, editor.support_button)
        editor.support_button.setVisible(not support_hidden)
        self.section_empty_label.hide()
        self.section_editor_layout.addWidget(editor)
        def apply_current_editor(inputs):
            if editor is self._section_workspace:
                self._section_workspace_applied(inputs)

        editor.inputs_applied.connect(apply_current_editor)
        editor.use_focused_pipe_editor = True
        editor.pipe_special_requested.connect(lambda r, a: self._guard(lambda: self._show_pipe_segments(r, a, add=True)))
        editor.draft_changed.connect(self._workspace_draft_changed)
        editor.asset_choice.currentIndexChanged.connect(self._refresh_workspace_actions)
        editor.station_edit.editingFinished.connect(self._refresh_workspace_actions)
        editor.ranges_table.cellClicked.connect(self._refresh_workspace_actions)
        editor.terrain_requested.connect(lambda: self.choose_terrain() if self._navigate_workflow(0) else None)
        editor.request_calculation.connect(lambda: self._navigate_workflow(2))
        editor.discard_draft_button.clicked.connect(self._discard_saved_workspace)
        if hasattr(self, "edit_history"):
            self.edit_history.bind_discard(editor.discard_draft_button)
        restoring_draft = (self._pending_workspace_state or {}).get("editor", {}).get("pending_draft")
        if editor.default_report["changed"] and not restoring_draft:
            self._section_workspace_applied(editor.updated_inputs)
            snapshot = self._workspace_inputs
        if selected:
            editor.select_asset(selected, route_id=route)
        saved_state = self._pending_workspace_state
        restored = not saved_state
        if saved_state:
            saved_editor = saved_state.get("editor") or {}
            if saved_state.get("basis") == self._workspace_basis(snapshot):
                restored = editor.restore_workspace_state(saved_editor)
            if restored or not saved_editor.get("pending_draft"):
                self._pending_workspace_state = None
                restored = True
        editor.show()
        self._set_workspace_status("")
        if not restored:
            self._set_workspace_status("工程资料已更新。原草稿可随工程恢复，或点击「放弃修改」。")
            editor.discard_draft_button.setEnabled(True)
        self._apply_section_open_request(editor)
        self._refresh_workspace_actions()
        return editor

    def _refresh_workspace_actions(self, *_):
        busy = self.runner.isRunning() or getattr(self, "_ui_busy", False)
        self.preparation_transition_button.setEnabled(not busy and bool(self._inputs.get("transition_candidates")))
        asset = owner = None
        if self._section_workspace is not None:
            identity = self._section_workspace.selected_asset_id()
            route = self._section_workspace.selected_route_id()
            owner, asset = next(((network, item) for network, item in self._all_assets()
                                if item.get("asset_id") == identity and route_identity(network) == route), (None, None))
        else:
            try:owner, asset = self.selected_asset()
            except ValueError:pass
        if self.section_views.currentWidget() is self.section_scroll:
            title = span = ""
            row = None
            if asset:
                key = route_identity(owner), asset_root(asset)
                row = next((candidate for candidate in self._section_preparation().rows
                            if (candidate.route_id, candidate.asset_id) == key), None)
                title = row.name if row else building_display_name(asset)
                span = " · ".join(filter(None, (row.route_name, row.flow_section, row.span))) if row else ""
            readiness = self._workbench_readiness()
            entry = next((candidate for candidate in readiness.rows if candidate.row is row), None)
            configuration = ""
            if asset and asset.get("section_type") in AQUEDUCT_TYPES:
                body, lower, configuration = aqueduct_overview(asset, issues=row.issues if row else ())
                span = " · ".join(filter(None, (span, body, lower, waterstop_status(asset))))
            text, role = object_readiness_badge((entry,) if entry else (), design_stale=readiness.design_stale,
                                                configuration=configuration)
            self.section_header.set_status(text, role)
            self.section_title.setText(title)
            self.section_title.setVisible(bool(title))
            self.section_span.setText(span)
            self.section_span.setVisible(bool(span))
            self.connection_settings_button.setProperty("candidateId", row.transition_id if row else "")
            self.connection_settings_button.setVisible(bool(row and row.transition_id))
            self.connection_settings_button.setEnabled(not busy)
            candidate = next((c for c in self._inputs.get("transition_candidates", ())
                              if row and c["candidate_id"] == row.transition_id), None)
            self.connection_banner.setVisible(bool(candidate))
            if candidate:
                from 土石方计算.services.transition_connections import confirmed_connection_category
                adjacent = " → ".join(str(k or "待补") for k in candidate.get("source_types", ()))
                estimate = row.transition_state == "默认估算"
                title = f"连接段（{adjacent}）" if adjacent else "连接段"
                self.connection_summary.setText(f"{title} · {row.transition_state}　" +
                    (f"单列于「连接段估算」，核定本段后计入「{confirmed_connection_category(asset['section_type'])}」。"
                     if estimate else "下方可调整施工参数。"))
                self.confirm_estimate_button.setVisible(estimate)
                self.confirm_estimate_button.setEnabled(not busy)
        from .channel_batch_parameters import supports_batch_parameters
        self._header_asset = asset
        self._header_asset_key = (route_identity(owner), str(asset["asset_id"])) if asset and owner else None
        self.toggle_scope_button.setVisible(bool(self._header_asset_key))
        self.toggle_scope_button.setText("本次不计" if not asset or asset.get("enabled", True) else "纳入计量")
        self.same_type_button.setVisible(bool(asset and supports_batch_parameters(asset)))
        self.same_type_button.setEnabled(not busy)
        self.toggle_scope_button.setEnabled(not busy)
        editable = bool(asset and not self._deferred_asset(asset))
        other_profile = bool(editable and owner is not None and not is_pressure_cover_asset(asset)
                             and asset.get("station_start") is not None and asset.get("station_end") is not None)
        self.other_profile_button.setVisible(other_profile)
        self.other_profile_button.setEnabled(other_profile and not busy)
        culvert_cover = other_profile and asset.get("section_type") in {"circular_culvert", "circular_channel"}
        self.culvert_cover_button.setVisible(culvert_cover)
        self.culvert_cover_button.setEnabled(culvert_cover and not busy)

    def _workspace_draft_changed(self):
        self.data_changed.emit()
        self._refresh_workflow()

    def _discard_saved_workspace(self):
        self._pending_workspace_state = None
        self._ensure_section_workspace()

    @records_edit("应用断面修改")
    def _section_workspace_applied(self, inputs):
        from 土石方计算.services.section_scheme_bindings import validate_section_scheme_bindings
        from .workbench_panel import serialize_inputs
        if self._workspace_inputs != serialize_inputs(self._inputs):
            self._workspace_source = None
            self._set_workspace_status("工程资料已更新。请重新载入断面后核对本次修改。")
            self._log("断面工作区资料已过期，已阻止旧草稿覆盖更新后的工程。")
            QTimer.singleShot(0, self._ensure_section_workspace)
            return
        candidate = copy.deepcopy(inputs)
        validate_section_scheme_bindings(candidate, raise_on_error=True)
        self._inputs = candidate
        self._refresh_source_diagnostics()
        self._workspace_inputs = serialize_inputs(self._inputs)
        self._invalidate()
        self._refresh_assets()
        self._select_workspace_asset()
        self._set_workspace_status("")
        self._log("断面与施工设置已应用；历史成果保留，重新算量采用当前设置。")

    def _dispose_section_workspace(self):
        editor = getattr(self, "_section_workspace", None)
        if editor is not None:
            editor.support_button.setParent(editor)
            editor.dispose_workspace()
            self.section_editor_layout.removeWidget(editor)
            editor.hide()
            editor.deleteLater()
        self._section_workspace = None
        self._workspace_inputs = None
        self._workspace_source = None
        self._workspace_preview_basis = None

    def _set_workflow_busy(self, busy):
        generating_axis = busy and bool(self.pipe_profile_editor._cover_keys)
        self.source_page.setEnabled(not busy)
        self.section_page.setEnabled(not busy or generating_axis)
        self.workbench_rail.setEnabled(not busy or generating_axis)
        for page in (self.pipe_general, self.pipe_segments, self.pipe_profile_editor,
                     self.section_bore_card, self.section_scroll, self.section_scope, self.gate_page,
                     self.preparation_overview):
            page.setEnabled(not busy)
        for widget in (self.calculate_button, self.sampling_controls, self.query_button,
                       self.output_directory, self.output_directory_button, self.auto_delivery,
                       self.drawing_settings_button):
            widget.setEnabled(not busy)
        if not busy and self._section_workspace is not None and not self._shutting_down:
            # Profile import/cover generation may finish after the toolbar callback.
            from .workbench_panel import serialize_inputs
            if self._workspace_inputs != serialize_inputs(self._inputs):
                self._workspace_source = None
                QTimer.singleShot(0, lambda: self._guard(self._ensure_section_workspace)
                    if not self._shutting_down else None)

    @staticmethod
    def _workspace_basis(snapshot):
        return hashlib.sha256(json.dumps(snapshot, sort_keys=True, ensure_ascii=False,
            separators=(",", ":"), default=str).encode("utf8")).hexdigest()

    def _saved_workspace_state(self):
        if self._pending_workspace_state is not None:
            return copy.deepcopy(self._pending_workspace_state)
        if self._section_workspace is None:
            return None
        return {"basis": self._workspace_basis(self._workspace_inputs),
                "editor": self._section_workspace.export_workspace_state()}

    def _restore_section_drafts(self, drafts):
        live = {(route_identity(owner), asset_root(asset)) for owner, asset in self._all_assets()}
        for state in drafts:
            if not isinstance(state, dict) or not state.get("pending_draft"):
                continue
            route, group = state.get("route_id"), state.get("group_id")
            if isinstance(route, str) and isinstance(group, str) and (route, group) in live:
                self._section_drafts[route, state.get("part_id") or group] = copy.deepcopy(state)

    def _restore_workflow_editor(self, state):
        if self.workflow_stack.currentIndex() != 1:
            return
        view = state.get("workbench_view")
        if view == "connection" and self._show_connection_editor(state.get("connection_candidate_id")):
            return
        if view == "scope":
            self._open_section_scope()
            return
        if view == "route_profile":
            group = state.get("route_profile_group")
            if isinstance(group, str) and group in self._channel_profile_groups:
                self._show_channel_profile(group)
            else:
                self.show_project_and_terrain()
            return
        key = state.get("workbench_object") or state.get("pipe_construction_object")
        if view == "overview" or not isinstance(key, (tuple, list)) or len(key) != 2:
            self._show_preparation_overview()
            return
        whole = bool(state.get("pipe_whole_object"))
        if view == "profile" and self._pipe_source_entry(*key):
            self._show_pipe_source(*key, exact=bool(state.get("pipe_exact_profile")), whole=whole)
        elif pipe_entry := self._pipe_entry(*key):
            if view == "pipe_specials" or (view in {None, "section"} and self._restored_pipe_special_draft(
                    state, pipe_entry[0])):
                self._show_pipe_specials(*key, whole=whole)
            elif view == "pipe_section":
                self._show_pipe_segments(*key, whole=whole)
            else:
                self._open_section_preparation_item(*key)
        else:
            self._open_section_preparation_item(*key)

    def _restored_pipe_special_draft(self, state, key):
        members = set(self._pipe_member_ids(key))
        return any((draft.get("route_id"), draft.get("asset_id")) in members
                   for draft in state.get("pipe_special_drafts") or () if isinstance(draft, dict))

    def _view_state(self):
        page = self.section_views.currentWidget()
        return {"workbench_view": self._saved_workbench_view(), "workbench_object": self._workbench_object,
                "connection_candidate_id": page.widget().focus_id if page is self.connection_page and page.widget() else None,
                "route_profile_group": self._channel_profile_key if page is self.route_profile_page else None,
                "pipe_exact_profile": page is self.pipe_profile_page and self._pipe_exact_profile,
                "pipe_whole_object": self._pipe_whole_object}

    def _saved_workbench_view(self):
        if self.workflow_stack.currentWidget() is not self.section_page:
            return None
        if self.section_views.currentWidget() is self.connection_page:
            return "connection"
        if self.section_views.currentWidget() is self.pipe_page:
            return "pipe_section"
        if self.section_views.currentWidget() is self.pipe_profile_page:
            return "profile"
        if self.section_views.currentWidget() is self.route_profile_page:
            return "route_profile"
        if self.section_views.currentWidget() is self.pipe_special_page:
            return "pipe_specials"
        if self.section_views.currentWidget() is self.section_object_summary:
            return "object"
        if self.section_views.currentWidget() is self.gate_page:
            return "gate"
        if self.section_views.currentWidget() is self.preparation_overview:
            return "overview"
        return "scope" if self.section_views.currentWidget() is self.section_scope else "section"
