"""Actual task-page navigation, preserved edits and terrain-based pipe lengths."""
from test_support.pipe_profile_form import PipeProfileSourcesDialog
from copy import deepcopy

import pytest
from PySide6.QtCore import QRect, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QLineEdit, QPushButton

from app_渠系计算前端.earthwork.workbench_parameters import AssetParameterDialog
from app_渠系计算前端.styles import GLOBAL_STYLE
from test_section_workbench_simplified_ui import section_workspace
from test_section_workbench_ui import inputs, terrain_file, ui, wait_for


def select_object(app, panel, asset_id="A"):
    panel.show()
    if panel.workflow_stack.currentWidget() is not panel.section_page:
        panel.section_page_button.click()
    tree = panel.preparation_tree
    item = panel._preparation_items[("N", asset_id)]
    tree.scrollToItem(item)
    app.processEvents()
    QTest.mouseClick(tree.viewport(), Qt.LeftButton, pos=tree.visualItemRect(item).center())
    app.processEvents()
    return item


def open_pipe_profile(app, panel, key=("N", "A")):
    panel.show()
    if panel.workflow_stack.currentWidget() is not panel.section_page:
        panel.section_page_button.click()
    tree = panel.preparation_tree
    scope = panel._pipe_source_entry(*key)[0]
    item = panel._preparation_pipe_profile_items[scope]
    tree.scrollToItem(item)
    app.processEvents()
    QTest.mouseClick(tree.viewport(), Qt.LeftButton, pos=tree.visualItemRect(item).center())
    app.processEvents()
    QTest.mouseClick(panel.pipe_tabs, Qt.LeftButton, pos=panel.pipe_tabs.tabRect(0).center())
    app.processEvents()
    assert panel.section_views.currentWidget() is panel.pipe_profile_page
    assert tree.currentItem() is item
    assert panel.pipe_profile_editor.isVisible()
    assert not panel.pipe_general.isVisible() and not panel.pipe_segments.isVisible()
    return item


def open_pipe_object(app, panel):
    select_object(app, panel)
    assert panel.section_views.currentWidget() is panel.pipe_page
    assert panel.pipe_general.isVisible()
    assert not panel.pipe_segments.isVisible() and not panel.pipe_profile_editor.isVisible()


def open_pipe_specials(app, panel, key=("N", "A")):
    panel.show()
    if panel.workflow_stack.currentWidget() is not panel.section_page:
        panel.section_page_button.click()
    tree = panel.preparation_tree
    scope = panel._pipe_entry(*key)[0]
    item = panel._preparation_pipe_special_items[scope]
    tree.scrollToItem(item)
    app.processEvents()
    QTest.mouseClick(tree.viewport(), Qt.LeftButton, pos=tree.visualItemRect(item).center())
    app.processEvents()
    QTest.mouseClick(panel.pipe_tabs, Qt.LeftButton, pos=panel.pipe_tabs.tabRect(2).center())
    app.processEvents()
    assert tree.currentItem() is item
    assert panel.section_views.currentWidget() is panel.pipe_special_page
    return panel.pipe_segments


def test_pipeline_overview_selects_only_checked_root_segments_of_a_shared_pipe(ui, monkeypatch):
    from PySide6.QtWidgets import QTabWidget
    from app_渠系计算前端.earthwork.pipe_batch_parameters import PipeBatchParametersDialog
    from test_pipe_construction_objects import _three_pressure_runs

    app, create, _, _ = ui
    panel = create()
    panel._inputs = _three_pressure_runs()
    panel._refresh_assets()
    panel.show()
    assert panel._show_preparation_overview()
    overview = panel.pipe_overview
    assert panel.preparation_overview.findChild(QTabWidget).currentWidget() is overview
    assert panel.channel_batch_button.isHidden()
    app.processEvents()
    table = overview.table
    assert table.rowCount() == 3 and table.columnCount() == 15 and not overview.batch.isEnabled()
    targets = [tuple(table.item(row, 1).data(Qt.UserRole)) for row in range(3)]
    assert len(set(targets)) == 3
    overview.select_all.click()
    assert set(overview.checked_keys()) == set(targets) and overview.selection_count.text() == "已选 3 段"
    overview.select_all.click()
    assert not overview.checked_keys() and not overview.batch.isEnabled()
    for i in (0, 2):
        table.item(i, 0).setCheckState(Qt.Checked)
    chosen = []

    def inspect_batch(dialog):
        assert dialog._lock_targets
        assert dialog.targets.isHidden()
        assert all(button.isHidden() for button in dialog._selection_buttons)
        assert dialog.targets_label.text() == "将应用到已选 2 个管段"
        chosen.extend(dialog._keys())
        for name, value in (("nominal_mm", "800"), ("wall_mm", "10"),
                            ("bedding_thickness", "0.22"), ("bedding_angle", "150"),
                            ("excavation_slope_left", "0.75"), ("excavation_slope_right", "1.25")):
            dialog.field_checks[name].setChecked(True)
            dialog.edits[name].setText(value)
        dialog.accept()
        return dialog.result()

    monkeypatch.setattr(PipeBatchParametersDialog, "exec", inspect_batch)
    overview.batch.click()
    assert chosen == [targets[0], targets[2]]
    from 土石方计算.services.pipe_dimensions import construction_pipe_dimension_values
    rows = [construction_pipe_dimension_values(network["assets"][0])[0] for network in panel._inputs["networks"]]
    assert [row["nominal_diameter_m"] for row in rows] == [.8, .7, .8]
    for index in (0, 2):
        assert rows[index]["construction_wall_thickness_m"] == .01
        assert rows[index]["outer_diameter"] == pytest.approx(.82)
        assert table.item(index, 8).text() == "0.22"
        assert table.item(index, 9).text() == "0.75 / 1.25"
    assert table.item(1, 8).text() == "0.15"
    assert table.item(1, 9).text() == "— / —"
    status_column = table.columnCount() - 1
    assert "待补地形" in table.item(1, status_column).text()
    table.cellDoubleClicked.emit(1, 1)
    assert panel.section_views.currentWidget() is panel.pipe_page
    assert panel.pipe_general._members == (targets[1],)
    panel.pipe_general.edits["construction.working_space_left"].setText(".88")
    panel._refresh_section_preparation()
    overview._populate()
    assert ["有未应用修改" in table.item(row, status_column).text() for row in range(3)] == [False, True, False]


def test_single_pipe_hides_overview_batch_controls_and_workspace_header_has_no_duplicate_batch_button(ui):
    app, create, _, warnings = ui
    panel = create()
    panel._inputs = inputs(pipe=True)
    panel._refresh_assets()
    panel.show()
    assert panel._show_preparation_overview()
    overview = panel.pipe_overview
    panel.preparation_tabs.setCurrentWidget(overview)
    app.processEvents()
    assert overview.table.rowCount() == 1
    assert overview.batch_bar.isHidden()
    assert overview.select_all.isHidden()
    assert overview.table.horizontalHeaderItem(0).text() == "线路"
    assert not (overview.table.item(0, 0).flags() & Qt.ItemIsUserCheckable)
    assert overview.table.item(0, 0).data(Qt.CheckStateRole) is None
    assert overview.checked_keys() == ()

    open_pipe_object(app, panel)
    assert not hasattr(panel, "pipe_batch_button")
    assert not any(button.text() == "批量设参" for button in panel.pipe_header.findChildren(QPushButton))
    assert not warnings


def test_special_section_popup_keeps_highlighted_text_visible(ui):
    app, create, _, _ = ui
    original_stylesheet = app.styleSheet()
    app.setStyleSheet("")
    original_style = app.style().objectName()
    app.setStyle("Fusion")
    app.setStyleSheet(GLOBAL_STYLE)
    try:
        panel = create()
        panel._inputs = inputs(pipe=True)
        panel._refresh_assets()
        editor = open_pipe_specials(app, panel)
        editor.add_button.click()
        combo = editor.schemes
        assert combo.count() >= 3
        combo.setCurrentIndex(1)
        combo.showPopup()
        app.processEvents()

        view = combo.view()

        def check_highlight(row):
            index = view.model().index(row, 0)
            assert view.selectionModel().isSelected(index)
            rect = view.visualRect(index).intersected(view.viewport().rect())
            text_rect = QRect(rect.left() + 4, rect.top() + 4, 120, rect.height() - 8)
            pixels = view.viewport().grab(text_rect).toImage()
            assert pixels.pixelColor(1, pixels.height() // 2).name() == "#225ea8"
            assert any(pixels.pixelColor(x, y).lightness() > 220
                       for y in range(pixels.height()) for x in range(pixels.width()))

        check_highlight(1)
        QTest.keyClick(view, Qt.Key_Down)
        app.processEvents()
        check_highlight(2)
        QTest.keyClick(view, Qt.Key_Return)
        assert combo.currentIndex() == 2

        combo.showPopup()
        app.processEvents()
        first_row = view.visualRect(view.model().index(0, 0)).center()
        QTest.mouseMove(view.viewport(), first_row)
        app.processEvents()
        check_highlight(0)
        QTest.mouseClick(view.viewport(), Qt.LeftButton, pos=first_row)
        assert combo.currentIndex() == 0
    finally:
        app.setStyle(original_style)
        app.setStyleSheet(original_stylesheet)


def test_pipe_standard_sections_open_without_requesting_terrain_or_a_station_cut(ui, monkeypatch):
    app, create, _, warnings = ui
    panel = create()
    panel._inputs = inputs(pipe=True)
    panel._refresh_assets()

    def unexpected(*args, **kwargs):
        pytest.fail("Standard section comparison must not query terrain")

    monkeypatch.setattr(panel, "_ensure_tin", unexpected)
    monkeypatch.setattr(panel, "_workspace_preview_context", unexpected)
    monkeypatch.setattr(panel, "_prepare_object_cover", unexpected)
    monkeypatch.setattr(panel, "preview_selected", unexpected)
    open_pipe_object(app, panel)
    assert panel.pipe_general.isVisible() and panel._section_workspace is None
    assert panel.pipe_general.findChild(type(panel.pipe_general.comparison), "pipeSectionComparison").isVisible()
    assert not warnings


def test_general_and_special_tabs_preserve_local_edits_until_explicit_apply(ui, monkeypatch):
    from 土石方计算.services.default_section_schemes import ensure_default_section_schemes

    app, create, _, warnings = ui
    panel = create()
    project = inputs(pipe=True)
    project["networks"][0]["assets"][0].update(kind="pipe", section_type="circular_culvert")
    panel._inputs, _ = ensure_default_section_schemes(project)
    panel._refresh_assets()
    panel.resize(1250, 850)
    open_pipe_object(app, panel)
    general = panel.pipe_general
    path = "construction.working_space_left"
    general.edits[path].setText("x")
    specific_error = general.error.text()
    assert specific_error and not general.save_button.isEnabled()
    monkeypatch.setattr(panel, "_draft_leave_decision", lambda: "stay")
    panel.pipe_tabs.setCurrentIndex(2)
    assert panel.section_views.currentWidget() is panel.pipe_page
    assert general.isVisible() and general.error.isVisible() and general.error.text() == specific_error
    assert general.edits[path].text() == "x"
    general.edits[path].setText(".61")
    general.save_button.click()
    assert panel._all_assets()[0][1]["construction"]["working_space_left"] == .61

    special = open_pipe_specials(app, panel)
    assert special.pages.currentIndex() == 0 and not general.isVisible()
    special.add_button.click()
    special.schemes.setCurrentIndex(special.schemes.findData("tzk_pipe_a"))
    app.processEvents()
    assert "B型" in special.general_context.text()
    panel.resize(950, 850)
    app.processEvents()
    assert not general.isVisible() and special._inline_editor.fields[path].isVisible()
    for label in ("应用修改", "放弃修改"):
        assert len([b for b in special.findChildren(QPushButton) if b.isVisible() and b.text() == label]) == 1
    special._inline_editor.fields[path].setText(".78")
    special.edits["start"].setText("102")
    special.edits["end"].setText("105")

    panel.pipe_tabs.setCurrentIndex(1)
    assert panel.section_views.currentWidget() is panel.pipe_special_page
    assert special.edits["start"].text() == "102"
    assert float(special._inline_editor.fields[path].text()) == .78
    assert special.save()
    panel.pipe_tabs.setCurrentIndex(1)
    assert [asset["construction"]["working_space_left"] for _, asset in panel._all_assets()] == [.61, .78, .61]
    assert general.isVisible()
    open_pipe_object(app, panel)
    assert general.comparison.isVisible() and not special.isVisible()
    assert not warnings


def test_standard_pipe_drawing_fills_the_view_and_opens_a_zoomable_window(ui):
    from app_渠系计算前端.earthwork.pipe_section_comparison import PipeSectionComparison
    from 土石方计算.services.section_scheme_catalog import load_section_schemes

    app, _, _, _ = ui
    schemes = {scheme["scheme_id"]: scheme for scheme in load_section_schemes()}
    comparison = PipeSectionComparison()
    try:
        comparison.resize(720, 310)
        comparison.show()
        comparison.set_source(schemes["tzk_pipe_b"])
        assert comparison.model.isVisible() and not comparison.source.isVisible()
        comparison.tabs.setCurrentIndex(2)
        app.processEvents()
        source = comparison.source
        assert source.isVisible() and not comparison.model.isVisible()
        assert source.width() == comparison.width()
        assert source.accessibleName() == "标准横断面图对照"
        assert source.source_path.endswith("tzk_pipe_b.svg")
        assert source._fit_bounds().width() < source.scene().itemsBoundingRect().width()

        QTest.mouseDClick(source.viewport(), Qt.LeftButton, pos=source.viewport().rect().center())
        app.processEvents()
        dialog = comparison.findChild(QDialog, "enlargedPipeStandardDrawing")
        assert dialog is not None and dialog.isVisible()
        assert dialog.windowTitle() == source.accessibleName()
        enlarged = dialog.findChild(type(source), "enlargedPipeStandardDrawingView")
        assert enlarged.source_path == source.source_path
        fitted = enlarged.transform().m11()
        zoom_button = next(button for button in dialog.findChildren(QPushButton)
                           if button.accessibleName() == "放大")
        zoom_button.click()
        assert enlarged.transform().m11() > fitted
        full_button = next(button for button in dialog.findChildren(QPushButton)
                           if button.text() == "显示全图")
        full_button.click()
        assert enlarged._fit_bounds() == enlarged.sceneRect()
        dialog.close()

        comparison.set_source(schemes["tzk_pipe_hillside"])
        assert comparison.terrain_case.isVisible()
        assert source.source_path.endswith("tzk_pipe_f.svg")
        QTest.mouseClick(source.next_case, Qt.LeftButton)
        assert source.source_path.endswith("tzk_pipe_g.svg")
        assert comparison.model._pipe_terrain_case == "mixed"
        comparison.enlarge_button.click()
        app.processEvents()
        dialog = comparison.findChild(QDialog, "enlargedPipeStandardDrawing")
        enlarged = dialog.findChild(type(source), "enlargedPipeStandardDrawingView")
        assert enlarged.source_path.endswith("tzk_pipe_g.svg")
        QTest.mouseClick(enlarged.previous_case, Qt.LeftButton)
        assert enlarged.source_path.endswith("tzk_pipe_f.svg")
        assert source.source_path.endswith("tzk_pipe_f.svg")
        dialog.close()
        comparison.tabs.setCurrentIndex(0)
        assert comparison.model_terrain_case.isVisible()
        comparison.model_terrain_case.setCurrentIndex(comparison.model_terrain_case.findData("mixed"))
        assert comparison.model._pipe_terrain_case == "mixed"
    finally:
        comparison.close()
        comparison.deleteLater()
        app.processEvents()


def test_general_pipe_model_enlargement_edits_and_saves_in_the_same_window(ui, monkeypatch):
    from app_渠系计算前端.earthwork.parameter_section_view import ParameterSectionView

    app, create, _, warnings = ui
    panel = create()
    panel._inputs = inputs(pipe=True)
    panel._refresh_assets()
    open_pipe_object(app, panel)
    board = panel.pipe_general
    path = "construction.working_space_left"
    board.edits[path].setText("0.91")
    embedded = board.comparison.model

    def open_editor():
        QTest.mouseDClick(embedded.viewport(), Qt.LeftButton, pos=embedded.viewport().rect().center())
        app.processEvents()
        dialog = panel.findChild(QDialog, "enlargedGeneralPipeSection")
        assert dialog is not None and dialog.isVisible()
        field = next(edit for edit in dialog.findChildren(QLineEdit) if edit.property("parameter_path") == path)
        return dialog, field, dialog.findChild(ParameterSectionView)

    dialog, field, model = open_editor()
    assert field.text() == "0.91"
    floor = tuple(model.geometry_model.floor)
    model.parameterRequested.emit(path)
    assert field.hasFocus()
    field.setText("0.97")
    assert tuple(model.geometry_model.floor) != floor
    from qfluentwidgets import MessageBox
    monkeypatch.setattr(MessageBox, "exec", lambda box: QDialog.Accepted)
    assert not dialog.isModal()
    dialog.reject()
    app.processEvents()
    assert board.edits[path].text() == "0.91"

    dialog, field, model = open_editor()
    field.setText("0.97")
    dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.Save).click()
    app.processEvents()
    assert panel._all_assets()[0][1]["construction"]["working_space_left"] == pytest.approx(.97)
    assert board.edits[path].text() == "0.97" and board.first_unapplied_edit() is None
    assert not warnings


def test_design_profile_entry_targets_second_pipe_when_building_names_repeat(ui, monkeypatch):
    from 土石方计算.services.design_profiles import normalize_design_profile

    app, create, _, warnings = ui
    panel = create()
    panel._inputs = inputs(pipe=True)
    owner = panel._inputs["networks"][0]
    first = owner["assets"][0]
    second = dict(deepcopy(first), asset_id="B", station_start=120., station_end=130.)
    second["design_profile"] = normalize_design_profile(
        [{"station": 120., "elevation": 8.}, {"station": 130., "elevation": 8.}], reference="pipe_axis")
    first["name"] = second["name"] = "-"
    owner["assets"].append(second)
    panel._refresh_assets()

    def unexpected_dialog(*_args):
        pytest.fail("设计纵断面应在工作台内打开")

    monkeypatch.setattr(PipeProfileSourcesDialog, "exec", unexpected_dialog)
    item = select_object(app, panel, "B")
    first_item = panel._preparation_items[("N", "A")]
    assert first_item.text(0) == item.text(0)
    assert first_item.text(2) != item.text(2)
    assert panel.section_views.currentWidget() is panel.pipe_page
    assert not panel.pipe_profile_editor.isVisible()
    assert len(panel._preparation_pipe_profile_items) == 2
    open_pipe_profile(app, panel, ("N", "B"))
    assert panel.pipe_profile_editor.selected_key == ("N", "B")
    assert panel.pipe_profile_editor._object_display.label.text() == "K0+120.000 ～ K0+130.000"
    panel._refresh_assets()
    assert panel.pipe_profile_editor.selected_key == ("N", "B")
    assert panel.preparation_tree.currentItem() is panel._preparation_pipe_profile_items[("N", "B")]
    assert not warnings


def test_siphon_profile_task_opens_design_profile_for_the_pending_asset(ui):
    app, create, _, warnings = ui
    panel = create()
    panel._inputs = inputs(pipe=True)
    asset = panel._all_assets()[0][1]
    asset["kind"] = "siphon"
    asset.pop("design_profile")
    asset["siphon_axis_choice"] = {"status": "mismatch", "message": "倒虹吸实际轴线待补"}
    panel._refresh_assets()
    panel.show()
    app.processEvents()

    panel.section_page_button.click()
    task = panel.preparation_tasks.topLevelItem(0)
    assert task.data(0, Qt.UserRole).action == "profile"
    QTest.mouseClick(panel.preparation_tasks.viewport(), Qt.LeftButton,
                     pos=panel.preparation_tasks.visualItemRect(task).center())
    app.processEvents()
    assert panel.section_views.currentWidget() is panel.pipe_profile_page
    assert panel.pipe_profile_editor.isVisible() and not panel.pipe_general.isVisible()
    assert panel.pipe_profile_editor.selected_key == ("N", "A")
    assert panel.pipe_profile_editor.siphon_alignment.isVisible()
    assert not warnings


def test_source_action_prompts_for_special_segment_draft_and_restores_after_reopen(ui, monkeypatch):
    app, create, _, warnings = ui
    panel = create()
    panel._inputs = inputs(pipe=True)
    panel._refresh_assets()
    editor = open_pipe_specials(app, panel)
    editor.add_button.click()
    editor.modes["ratio"].click()
    editor.edits["ratio"].setText("15")
    assert panel.pipe_tabs.tabText(0) == "纵断面来源"
    decisions = []
    monkeypatch.setattr(panel, "_draft_leave_decision", lambda: decisions.append(True) or "stay")
    panel.pipe_tabs.setCurrentIndex(0)
    assert panel.section_views.currentWidget() is panel.pipe_special_page
    assert panel._workspace_has_draft() and decisions == [True]
    panel.start_calculation()
    assert not panel.runner.isRunning() and decisions == [True, True]
    reopened = create()
    reopened.from_project_dict(panel.to_project_dict())
    assert reopened.section_views.currentWidget() is reopened.pipe_special_page
    restored = open_pipe_specials(app, reopened)
    assert restored.edits["ratio"].text() == "15" and not warnings
    legacy = panel.to_project_dict()
    legacy["ui_state"]["workbench_view"] = "section"
    legacy_reopened = create()
    legacy_reopened.from_project_dict(legacy)
    assert legacy_reopened.section_views.currentWidget() is legacy_reopened.pipe_special_page
    assert legacy_reopened.pipe_segments.edits["ratio"].text() == "15"
    open_pipe_specials(app, panel)
    editor.cancel_button.click()
    panel.pipe_tabs.setCurrentIndex(0)
    assert not panel._workspace_has_draft() and decisions == [True, True]


def test_unapplied_special_parameter_raw_text_restores_and_can_be_discarded_via_source(ui, monkeypatch):
    import json
    app, create, _, warnings = ui
    panel = create()
    panel._inputs = inputs(pipe=True)
    panel._refresh_assets()
    editor = open_pipe_specials(app, panel)
    editor.add_button.click()
    path = "construction.working_space_left"
    editor._inline_editor.fields[path].setText("-")
    assert panel._workspace_has_draft() and panel._workbench_readiness().has_draft
    saved = json.loads(json.dumps(panel.to_project_dict()))
    reopened = create()
    reopened.from_project_dict(saved)
    restored = reopened.pipe_segments
    assert restored._inline_editor.fields[path].text() == "-"
    assert restored._inline_editor.has_changes()
    assert reopened._inputs["networks"][0]["assets"][0]["construction"]["working_space_left"] == .2
    seen = []
    monkeypatch.setattr(reopened, "_draft_leave_decision", lambda: seen.append(True) or "review")
    reopened.pipe_tabs.setCurrentIndex(0)
    assert reopened._workspace_has_draft()
    assert seen == [True] and reopened.section_views.currentWidget() is reopened.pipe_special_page
    assert restored._inline_editor.fields[path].text() == "-"
    restored.cancel_button.click()
    assert not reopened._workspace_has_draft() and not warnings


@pytest.mark.parametrize("reopen", (False, True))
def test_adopting_cover_in_route_profile_prepares_real_length_and_preview_cancel_keeps_axis(
        ui, terrain_file, tmp_path, monkeypatch, reopen):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "cache"))
    app, create, _, warnings = ui
    panel = create()
    panel._inputs = inputs(pipe=True)
    original = panel._all_assets()[0][1]
    original["water_profile_design_profile"] = deepcopy(original["design_profile"])
    original["axis_source"] = "water_profile_real_elevation"
    panel._refresh_assets()
    panel.show()
    panel.load_terrain_path(terrain_file)
    wait_for(app, lambda: not panel.runner.isRunning())
    open_pipe_profile(app, panel)
    profile = panel.pipe_profile_editor
    chart = profile._preview.chart
    wait_for(app, lambda: bool(chart._design))
    assert "已沿用水面线纵断面" in profile.current_source.text()
    assert chart._design[0][0].y() == 8.
    baseline = deepcopy(original["design_profile"])
    saved_state = panel.to_project_dict()
    attempts = []

    def cancel_preview(dialog):
        attempts.append(dialog.windowTitle())
        return QDialog.Rejected

    monkeypatch.setattr(QDialog, "exec", cancel_preview)
    profile.source.setCurrentIndex(profile.source.findData("cover"))
    assert profile.selected_key == ("N", "A")
    profile.depth.setValue(2)
    monkeypatch.setattr(panel, "_draft_leave_decision", lambda: "stay")
    panel.pipe_tabs.setCurrentIndex(1)
    assert panel.section_views.currentWidget() is panel.pipe_profile_page
    assert profile.source.currentData() == "cover" and profile.depth.value() == 2
    profile.preview_cover.click()
    wait_for(app,lambda:not panel.runner.isRunning())
    assert panel._all_assets()[0][1]["design_profile"] == baseline
    assert "已沿用水面线纵断面" in profile.current_source.text()
    assert profile.source.currentData() == "cover" and profile.apply.isEnabled()
    import threading
    from 土石方计算.services import batch_cover_profiles
    release = threading.Event()
    ui[2].append(release)
    prepare = batch_cover_profiles.prepare_batch_cover_profiles
    def delayed(*args, **kwargs):
        assert release.wait(10)
        return prepare(*args, **kwargs)
    monkeypatch.setattr(batch_cover_profiles, "prepare_batch_cover_profiles", delayed)
    profile.apply.click()
    pending_part = panel._all_assets()[0][1]
    in_flight = deepcopy(pending_part)
    assert profile.cover_progress.isVisible() and panel.pipe_tabs.isEnabled()
    panel.pipe_tabs.setCurrentIndex(2)
    assert panel.section_views.currentWidget() is panel.pipe_special_page
    assert "正在生成覆土管轴" in panel.pipe_segments.general.text()
    if reopen:
        panel.from_project_dict(saved_state)
        release.set()
        wait_for(app, lambda: not panel.runner.isRunning())
        assert panel._all_assets()[0][1]["design_profile"] == baseline
        assert not panel.pipe_profile_editor._cover_keys and not panel.pipe_segments._generating
        assert not warnings
        return
    release.set()
    wait_for(app,lambda:not panel.runner.isRunning())
    current = panel._all_assets()[0][1]
    assert pending_part == in_flight and current is not pending_part
    assert current["pipe_profile_choice"]=="cover_depth"
    assert "10 m" in panel.pipe_segments.general.text() and panel.pipe_scope.currentIndex() == 1
    panel.pipe_tabs.setCurrentIndex(0)
    assert profile.axis_length.text() == "管轴全长 10.000 m"
    assert current.get("design_profile"),panel.messages.toPlainText()
    assert current["design_profile"]!=baseline and current["cover_confirmation"]
    assert current["water_profile_design_profile"]==baseline
    wait_for(app, lambda: chart._design_styles == [("cover", "覆土管轴")] and not profile._preview.runner.isRunning())
    assert chart._design[0][0].y() == pytest.approx(7.39)
    editor = open_pipe_specials(app, panel)
    editor.add_button.click()
    editor.modes["ratio"].click()
    editor.edits["ratio"].setText("20")
    assert "折算 2 m" in editor.summary.text()
    assert attempts == ["管顶埋深生成预览"] and not warnings


def test_applying_adopted_cover_depth_generates_a_missing_current_axis(ui, terrain_file):
    app, create, _, warnings = ui
    panel = create()
    panel._inputs = inputs(pipe=True)
    old = panel._inputs["networks"][0]["assets"][0]
    old.update(pipe_profile_choice="cover_depth", axis_source="user_input_real_elevation")
    old["construction"].update(burial_mode="cover_depth", cover_depth=2.5)
    panel._refresh_assets()
    open_pipe_profile(app, panel)
    editor = panel.pipe_profile_editor
    editor.apply.click()
    assert "导入地形图" in editor.status.text() and editor.import_terrain.isVisible() and editor._preview.isHidden()
    assert not panel.runner.isRunning()
    panel.load_terrain_path(terrain_file)
    wait_for(app, lambda: not panel.runner.isRunning())
    editor.apply.click()
    chart = editor._preview.chart
    wait_for(app, lambda: chart._design_styles == [("cover", "覆土管轴")] and not editor._preview.runner.isRunning())
    assert chart._design[0][0].y() == pytest.approx(6.89)
    adopted = panel._inputs["networks"][0]["assets"][0]
    assert adopted["axis_source"] == "terrain_and_user_cover_depth" and adopted["cover_confirmation"]
    assert not warnings


def test_section_parameter_editor_combines_changes_in_selected_range(section_workspace, ui, monkeypatch):
    app = ui[0]
    panel, board = section_workspace
    board.start_edit.setText("102")
    board.end_edit.setText("108")
    field = board._parameter_edits["construction.bedding_thickness"]
    field.selectAll()
    QTest.keyClicks(field, "0.43")
    assert board.has_pending_draft()

    def set_working_space(dialog):
        assert not dialog.edit_scope
        dialog.fields["construction.working_space_left"].setText("0.72")
        dialog.accept()
        return dialog.result()

    monkeypatch.setattr(AssetParameterDialog, "exec", set_working_space)
    assert panel.other_profile_button.isVisible() and panel.other_profile_button.isEnabled()
    assert board.advanced_parameters_button.isVisible() and board.advanced_parameters_button.isEnabled()
    board.advanced_parameters_button.click()
    app.processEvents()
    assert board.has_pending_draft()
    assert board.start_edit.text() == "102" and board.end_edit.text() == "108"
    assert board._parameter_edits["construction.bedding_thickness"].text() == "0.43"
    original = panel._all_assets()[0][1]
    assert original["construction"]["working_space_left"] == pytest.approx(.2)
    board.apply_button.click()
    before, edited, after = [asset for _, asset in panel._all_assets()]
    assert (edited["station_start"], edited["station_end"]) == (102., 108.)
    assert edited["construction"]["bedding_thickness"] == pytest.approx(.43)
    assert edited["construction"]["working_space_left"] == pytest.approx(.72)
    for asset in (before, after):
        assert asset["construction"]["working_space_left"] == pytest.approx(.2)


def test_switching_objects_reuses_pipe_preparation_and_keeps_drafts(ui, monkeypatch):
    from app_渠系计算前端.earthwork import pipe_special_segments

    app, create, _, warnings = ui
    panel = create()
    data = inputs(pipe=True)
    channel = inputs()["networks"][0]
    channel["network_id"] = "channel"
    other_pipe = deepcopy(data["networks"][0])
    other_pipe["network_id"] = "other_pipe"
    data["networks"].extend((channel, other_pipe))
    panel._inputs = data
    panel._refresh_assets()
    initial = pipe_special_segments.list_special_material_groups
    prepared = []

    def count_preparations(current, **kwargs):
        prepared.append(current)
        return initial(current, **kwargs)

    monkeypatch.setattr(pipe_special_segments, "list_special_material_groups", count_preparations)
    open_pipe_object(app, panel)
    assert not prepared
    board = open_pipe_specials(app, panel)
    board.open_add()
    board.edits["start"].setText("102")
    decisions = []
    monkeypatch.setattr(panel, "_draft_leave_decision", lambda: decisions.append(True) or "stay")
    panel._open_section_preparation_item("channel", "A")
    assert panel.section_views.currentWidget() is panel.section_scroll and panel._workspace_has_draft()
    select_object(app, panel)
    open_pipe_specials(app, panel)
    assert board.edits["start"].text() == "102" and not decisions
    board.cancel_button.click()
    assert board.first_unapplied_edit() is None and len(prepared) == 1
    assert panel._show_pipe_specials("other_pipe", "A")
    assert len(prepared) == 1
    panel._refresh_assets()
    assert len(prepared) == 2
    assert not warnings


def test_one_profile_and_special_entry_cover_pipe_runs_separated_by_trenchless_sections(ui):
    from test_pipe_construction_objects import _three_pressure_runs
    from 土石方计算.services.design_profiles import normalize_design_profile

    app, create, _, warnings = ui
    panel = create()
    project = _three_pressure_runs()

    def design_axis(part):
        return normalize_design_profile([
            {"station": part["station_start"], "elevation": 8.},
            {"station": part["station_end"], "elevation": 9.},
        ], reference="pipe_axis")

    for network in project["networks"]:
        for asset in network["assets"]:
            asset["construction"]["burial_mode"] = "actual_axis"
            asset["design_profile"] = design_axis(asset)
            asset["profile_source_file"] = {"path": "profile.dxf", "layer": "axis", "station_offset_m": 12.5}
    for crossing in project["excluded"]:
        crossing["trenchless_route_profile"] = design_axis(crossing)
    panel._inputs = project
    panel._refresh_assets()
    panel.show()
    panel.section_page_button.click()
    app.processEvents()
    scopes, = panel._preparation_pipe_special_items
    profile_scope, = panel._preparation_pipe_profile_items
    special_item = panel._preparation_pipe_special_items[scopes]
    route = special_item.parent()
    assert route.child(0).text(0) == "设计纵断面"
    assert panel._preparation_pipe_profile_items[profile_scope] is special_item
    assert special_item.parent() is route and special_item.childCount() >= 3
    assert "真实纵断面" in special_item.toolTip(0)
    assert special_item.isExpanded()
    assert all(panel.preparation_tree.visualItemRect(special_item.child(i)).isValid()
               for i in range(special_item.childCount()))
    panel._refresh_assets()
    assert panel._preparation_pipe_special_items[scopes].isExpanded()
    members = panel._pipe_member_ids(scopes)
    assert len(members) == 3
    for member in members:
        panel._open_section_preparation_item(*member)
        app.processEvents()
        assert panel.pipe_general.isVisible() and panel.pipe_general._members == (member,)
        assert not panel.pipe_segments.isVisible() and not panel.pipe_profile_editor.isVisible()
        assert panel.preparation_tree.currentItem() is panel._preparation_items[member]
        for hint in (panel.preparation_tree.currentItem().toolTip(0), panel.pipe_span.toolTip()):
            assert "起桩偏移 12.5 m" in hint and "图层 axis" in hint

    panel._preparation_pipe_special_items[scopes].setExpanded(False)
    panel._refresh_assets()
    assert not panel._preparation_pipe_special_items[scopes].isExpanded()

    board = open_pipe_specials(app, panel, scopes)
    assert "K0+000.000 ～ K0+050.000" in panel.pipe_special_span.text()
    assert board._member_identities == members
    assert board.table.rowCount() == 0
    assert not panel.pipe_general.isVisible() and not panel.pipe_profile_editor.isVisible()

    open_pipe_profile(app, panel, members[1])
    profile = panel.pipe_profile_editor
    assert profile.selected_key == profile_scope
    assert profile._object_display.label.text() == "K0+000.000 ～ K0+050.000"
    wait_for(app, lambda: bool(profile._preview.chart._design))
    assert sorted((stations[0], stations[-1]) for stations, _ in profile._preview._profiles) == [
        (0., 10.), (10., 20.), (20., 30.), (30., 40.), (40., 50.),
    ]
    assert panel._show_pipe_source(*members[2])
    assert profile.selected_key == profile_scope

    legacy = panel.to_project_dict()
    legacy["ui_state"].update(workbench_view="profile", workbench_object=members[1], pipe_exact_profile=False)
    reopened = create()
    reopened.from_project_dict(legacy)
    assert reopened.section_views.currentWidget() is reopened.pipe_profile_page
    assert reopened.pipe_profile_editor.selected_key == profile_scope
    assert not warnings


def test_switching_between_overlapping_scopes_applies_or_discards_the_selected_scope(ui, monkeypatch):
    from test_pipe_construction_objects import _three_pressure_runs

    app, create, _, warnings = ui
    panel = create()
    project = _three_pressure_runs()
    project["networks"].extend(inputs(pipe=True)["networks"])
    panel._inputs = project
    panel._refresh_assets()
    scopes = next(key for key in panel._pipe_construction_groups if len(panel._pipe_member_ids(key)) == 3)
    members = panel._pipe_member_ids(scopes)
    first, middle, _ = members
    assert panel._open_pipe_general_draft(first, members)
    general = panel.pipe_general
    path = "construction.working_space_left"
    general.edits[path].setText(".73")
    decisions = []
    monkeypatch.setattr(panel, "_draft_leave_decision", lambda: decisions.append(True) or "apply")
    open_pipe_object(app, panel)
    assert general.export_drafts() and not decisions
    assert all(panel._pipe_entry(*key)[2]["construction"].get("working_space_left") != .73 for key in members)
    assert panel._require_applied_workspace() and decisions == [True]
    assert all(panel._pipe_entry(*key)[2]["construction"]["working_space_left"] == .73 for key in members)
    assert not general.export_drafts()

    panel._open_section_preparation_item(*middle)
    general.edits[path].setText(".41")
    assert panel._show_pipe_specials(*scopes)
    assert panel.section_views.currentWidget() is panel.pipe_special_page and general.export_drafts()
    panel._open_section_preparation_item(*middle)
    assert general._members == (middle,) and general.edits[path].text() == ".41"
    general.cancel_button.click()
    assert not general.export_drafts()
    assert panel._pipe_entry(*middle)[2]["construction"]["working_space_left"] == .73
    assert decisions == [True] and not warnings


def test_workbench_keyboard_restores_deleted_special_station_draft_row(ui):
    app, create, _, _ = ui
    panel = create()
    panel._inputs = inputs(pipe=True)
    panel._refresh_assets()
    board = open_pipe_specials(app, panel)
    board.open_add()
    board.modes["station"].click()
    board.station_edits[0]["start"].setText("101")
    board.station_edits[0]["end"].setText("102")
    board._add_station_row()
    board.station_edits[1]["start"].setText("104")
    board.station_edits[1]["end"].setText("105")
    board._remove_station_row(0)
    assert [edits["start"].text() for edits in board.station_edits] == ["104"]
    edit = board.station_edits[0]["start"]
    edit.setFocus()
    edit.end(False)
    QTest.keyClicks(edit, ".5")
    QTest.keyClick(edit, Qt.Key_Z, Qt.ControlModifier)
    assert edit.text() == "104" and len(board.station_edits) == 1
    QTest.keyClick(edit, Qt.Key_Y, Qt.ControlModifier)
    assert edit.text() == "104.5" and len(board.station_edits) == 1
    QTest.keyClick(edit, Qt.Key_Z, Qt.ControlModifier)
    panel.setFocus()
    QTest.keyClick(panel, Qt.Key_Z, Qt.ControlModifier)
    assert [edits["start"].text() for edits in board.station_edits] == ["101", "104"]
    QTest.keyClick(panel, Qt.Key_Y, Qt.ControlModifier)
    assert [edits["start"].text() for edits in board.station_edits] == ["104"]


def test_pipe_section_locates_measured_station_in_current_scope(ui, terrain_file, monkeypatch):
    app, create, _, warnings = ui
    monkeypatch.delenv("LOCALAPPDATA", raising=False)
    panel = create()
    panel._inputs = inputs(pipe=True)
    panel._inputs["networks"][0]["assets"][0]["construction"]["topsoil_stripping_thickness_m"] = .1
    panel._refresh_assets()
    panel.load_terrain_path(terrain_file)
    wait_for(app, lambda: not panel.runner.isRunning())
    assert panel._tin is not None, panel.messages.toPlainText()
    open_pipe_object(app, panel)
    comparison = panel.pipe_general.comparison
    assert comparison.station_tools.isHidden()
    comparison.tabs.setCurrentIndex(1)
    wait_for(app, lambda: not panel.runner.isRunning())
    assert comparison.station_tools.isVisible() and comparison.measured.isVisible()
    assert comparison.measured.section_record, [item.toPlainText() for item in comparison.measured.scene().items()
                                               if hasattr(item, "toPlainText")]
    assert comparison.measured.section_record["station"] == pytest.approx(105)
    assert any(item.text() == "机械夯填厚度（管顶正上方） 0.800 m"
               for item in comparison.measured.scene().items() if hasattr(item, "text"))
    comparison.station.setText("K0+108.000")
    comparison.station.returnPressed.emit()
    wait_for(app, lambda: not panel.runner.isRunning())
    assert comparison.measured.section_record["station"] == pytest.approx(108)
    comparison.tabs.setCurrentIndex(2)
    assert comparison.station_tools.isHidden() and comparison.source.isVisible()
    assert not warnings
