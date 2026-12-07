from copy import deepcopy
import json

import pytest
from PySide6.QtCore import Qt

from app_渠系计算前端.earthwork.pipe_batch_parameters import PipeBatchParametersDialog
from app_渠系计算前端.earthwork.pipe_special_segments import PipeSpecialSegmentsWidget
from test_pipe_construction_objects import _three_pressure_runs
from test_section_workbench_trenchless_scope import FIXED, network, pipe, terrain
from test_section_workbench_ui import ui
from test_special_pipe_materials import group, road, selected
from test_special_pipe_materials_ui import app, source
from 土石方计算.services.pipe_batch_parameters import apply_pipe_batch_parameters
from 土石方计算.services.pipe_special_segments import save_pipe_segment, segment_records
from 土石方计算.services.special_pipe_materials import apply_length_materials, list_special_material_groups


def test_overview_keeps_checks_on_refresh_and_clears_them_on_project_switch(ui):
    qt, create, _, _ = ui
    panel = create()
    panel._inputs = _three_pressure_runs()
    panel._refresh_assets()
    panel.show()
    assert panel._show_preparation_overview()
    overview = panel.pipe_overview
    qt.processEvents()
    overview.table.item(0, 0).setCheckState(Qt.Checked)
    overview.table.item(1, 0).setCheckState(Qt.Checked)
    checked = overview.checked_keys()
    assert len(checked) == 2

    saved = panel.to_project_dict()
    panel.from_project_dict(saved)
    assert panel._show_preparation_overview()
    qt.processEvents()
    assert overview.checked_keys() == checked
    overview.table.setRowHidden(0, True)

    another = deepcopy(saved)
    another["project_id"] = "another-project"
    panel.from_project_dict(another)
    assert panel._show_preparation_overview()
    qt.processEvents()
    assert overview.table.rowCount() == 3
    assert overview.checked_keys(visible_only=False) == ()
    assert overview.selection_count.text() == "已选 0 段"
    assert not overview.batch.isEnabled()


def test_reading_live_water_results_keeps_checks_only_for_same_project(ui):
    app, create, _, _ = ui
    water = {"project_settings": {"project_name": "工程A"}, "calculated_nodes": [
        {"name": name, "structure_type": "有压管道", "profile_row_id": f"{name}-{x}",
         "station_MC": x, "x": x, "y": 0., "section_params": {"D": .7}}
        for name, start, end in (("上游", 0., 10.), ("下游", 10., 20.)) for x in (start, end)
    ]}
    panel = create(project_provider=lambda: {"water_profile_panel": water})
    assert panel.import_current_project()
    panel.show()
    assert panel._show_preparation_overview()
    app.processEvents()
    overview = panel.pipe_overview
    overview.set_all_checked(True)
    checked = overview.checked_keys()
    assert len(checked) == 2

    assert panel.import_current_project()
    assert panel._show_preparation_overview()
    assert overview.checked_keys() == checked
    overview.table.setRowHidden(0, True)
    panel.show_project_and_terrain()
    water["project_settings"]["project_name"] = "工程B"
    assert panel.import_current_project()
    assert panel._show_preparation_overview()
    app.processEvents()
    assert overview.table.rowCount() == 2
    assert overview.checked_keys(visible_only=False) == ()
    assert overview.selection_count.text() == "已选 0 段" and not overview.batch.isEnabled()
    overview.set_all_checked(True, visible_only=False)
    assert overview.checked_keys(visible_only=False) == checked


@pytest.mark.parametrize("file_type", ["network", "networks", "saved_result"])
def test_opening_compatibility_file_resets_checks_with_matching_pipe_ids(ui, tmp_path, file_type):
    from 土石方计算.services.workbench_calculator import calculate_workbench

    app, create, _, _ = ui
    panel = create()
    route = network([pipe("upstream", 0., 10.), pipe("downstream", 10., 20.)], length=20.)
    route["schema_version"] = "1.0"
    panel._inputs = {"networks": [route]}
    panel._refresh_assets()
    panel.show()
    assert panel._show_preparation_overview()
    app.processEvents()
    overview = panel.pipe_overview
    overview.set_all_checked(True)
    checked = overview.checked_keys()
    assert len(checked) == 2
    overview.table.setRowHidden(0, True)
    panel.show_project_and_terrain()

    saved = panel.to_project_dict()["workbench_inputs"]
    if file_type == "saved_result":
        _, raw = calculate_workbench(terrain(), panel._inputs, accuracy=FIXED)
    else:
        raw = saved["networks"][0] if file_type == "network" else saved
    path = tmp_path / f"{file_type}.json"
    path.write_text(json.dumps(raw), encoding="utf-8")
    panel.load_input(path)
    assert panel._show_preparation_overview()
    app.processEvents()
    assert overview.table.rowCount() == 2
    assert overview.checked_keys(visible_only=False) == ()
    assert overview.selection_count.text() == "已选 0 段" and not overview.batch.isEnabled()
    overview.set_all_checked(True, visible_only=False)
    assert overview.checked_keys(visible_only=False) == checked


def test_sand_fields_show_distinct_applicable_roots_and_partial_intervals(app):
    ordinary = pipe("upstream", 0., 10.)
    encased = pipe("encased", 10., 20.)
    ordinary["parent_asset_id"] = encased["parent_asset_id"] = "mixed"
    encased["construction"]["encasement"] = {"enabled": True}
    fixed = pipe("fixed", 20., 30.)
    fixed["construction"]["pipe_seat"] = {
        "enabled": True, "material_role": "bedding", "height": .3, "base_thickness": .1,
        "bottom_width": 1.5, "bottom_width_mode": "explicit",
    }
    dialog = PipeBatchParametersDialog(
        {"networks": [network([ordinary, encased, fixed])]},
        selected_keys=[("route", "mixed"), ("route", "fixed")], lock_targets=True,
    )
    assert dialog.scope_notes["bedding_thickness"].text() == "适用 2 / 2 个管段，其中 1 个管段仅部分区间适用"
    assert dialog.scope_notes["bedding_angle"].text() == "适用 1 / 2 个管段，其中 1 个管段仅部分区间适用"
    assert not dialog.scope_notes["bedding_angle"].isHidden()
    assert dialog.field_checks["bedding_thickness"].isEnabled() and dialog.field_checks["bedding_angle"].isEnabled()
    dialog.field_checks["bedding_thickness"].setChecked(True)
    dialog.edits["bedding_thickness"].setText("0.23")
    dialog.accept()
    upstream, encased, fixed = dialog.updated_inputs["networks"][0]["assets"]
    assert upstream["construction"]["pipe_seat"]["base_thickness"] == .23
    assert fixed["construction"]["pipe_seat"]["base_thickness"] == .23
    assert "pipe_seat" not in encased["construction"]


def test_staged_and_layered_slope_selections_disable_only_affected_sides(app):
    staged, layered = pipe("staged", 0., 10.), pipe("layered", 10., 20.)
    staged["construction"]["excavation_stages_left"] = [{"height": None, "slope": .7}]
    layered["construction"].update(excavation_layer_mode="surface_thickness", overburden_thickness=1.,
                                   overburden_slope_left=.6, overburden_slope_right=.7,
                                   bedrock_slope_left=.3, bedrock_slope_right=.4)
    dialog = PipeBatchParametersDialog({"networks": [network([staged, layered])]},
                                      selected_keys=[("route", "staged")])
    left, right = "excavation_slope_left", "excavation_slope_right"
    assert not dialog.field_checks[left].isEnabled() and "分级放坡 0.7" in dialog.scope_notes[left].text()
    assert dialog.field_checks[right].isEnabled()
    dialog.field_checks[right].setChecked(True)
    dialog.targets.item(1).setCheckState(Qt.Checked)
    assert not dialog.field_checks[right].isChecked()
    for field in (left, right):
        assert not dialog.field_checks[field].isEnabled()
        assert "分层放坡" in dialog.scope_notes[field].text()
    assert "分级放坡" in dialog.scope_notes[left].text()
    assert "所选管段包含分层放坡" in dialog.scope_notes[right].text()
    dialog.targets.item(1).setCheckState(Qt.Unchecked)
    assert dialog.field_checks[right].isEnabled() and dialog.scope_notes[right].isHidden()
    assert not dialog.field_checks[left].isEnabled()


@pytest.mark.parametrize("mode,scope,field", [
    ("length", {"quantity": 8.}, "length"),
    ("station", {"start": 2., "end": 12.}, "end"),
])
def test_rebound_special_record_draft_saves_user_edits_with_current_parameters(app, mode, scope, field):
    value = source()
    spec = group(value)
    key = spec["route_id"], spec["asset_id"]
    width = "construction.working_space_left"
    slope = "construction.excavation_slope_left"
    encasement = "construction.encasement.side_thickness"
    value = save_pipe_segment(value, spec["group_id"], mode=mode, scheme=selected("tzk_pipe_d"),
                              overrides={**road()["overrides"], width: .7, slope: .4}, **scope)
    editor = PipeSpecialSegmentsWidget()
    editor.set_context(value, *key)
    editor._edit_record(editor._records[0])
    editor.edits[field].setText("9.35")
    if mode == "station":
        editor._inline_editor.fields[width].setText(".91")
        assert editor.finish_inline_edit()
    editor._inline_editor.fields[encasement].setText("-")
    updated = apply_pipe_batch_parameters(value, [key], {"working_space": .84, "excavation_slope_left": .75})
    current_group, = (g for g in list_special_material_groups(updated) if segment_records(g))
    assert editor._draft()["editing_group"] != current_group["group_id"]

    editor.set_context(updated, *key)
    assert editor.first_unapplied_edit() == key
    assert editor.edits[field].text() == "9.35"
    assert editor._inline_editor.fields[encasement].text() == "-"
    editor._inline_editor.fields[encasement].setText(".36")
    assert editor.save(), editor.error.text()
    record, = [r for g in list_special_material_groups(editor._inputs) for r in segment_records(g)]
    assert record[field] == pytest.approx(9.35)
    assert record["overrides"][encasement] == .36
    assert record["overrides"][slope] == .75
    assert record["overrides"][width] == (.91 if mode == "station" else .84)
    assert record["overrides"]["construction.working_space_right"] == .84
    assert editor.first_unapplied_edit() is None


def test_dirty_special_record_with_ambiguous_new_group_keeps_its_draft(app):
    first, second = pipe("upstream", 0., 20.), pipe("downstream", 20., 50.)
    for part in (first, second):
        part["parent_asset_id"] = "pipe"
    inputs = {"networks": [network([first, second])]}
    row = {**road(4.), "record_id": "crossing"}
    saved = apply_length_materials(inputs, group(inputs)["group_id"], [row])
    editor = PipeSpecialSegmentsWidget()
    editor.set_context(saved, "route", "pipe")
    editor._edit_record(editor._records[0])
    editor.edits["length"].setText("7.5")
    draft = editor.export_drafts()

    updated = deepcopy(inputs)
    upstream, downstream = updated["networks"][0]["assets"]
    upstream["construction"]["working_space_left"] = .8
    downstream["construction"]["working_space_left"] = .9
    for spec in list_special_material_groups(updated):
        updated = apply_length_materials(updated, spec["group_id"], [row])
    editor.set_context(updated, "route", "pipe")
    assert len(editor._records) == 2
    assert editor.pages.currentIndex() == 0 and editor.export_drafts() == draft
    assert not editor.save()
    assert all(record["length"] == 4 for record in editor._records)


def test_pipe_overview_initial_layout_has_no_overlap_or_clipped_headers(ui):
    app, create, _, _ = ui
    panel = create()
    panel._inputs = _three_pressure_runs()
    panel._refresh_assets()
    panel.resize(1180, 660)
    panel.show()
    # Enter preparation overview directly without switching tabs back and forth.
    assert panel._show_preparation_overview()
    for _ in range(3):
        app.processEvents()
    overview = panel.pipe_overview
    assert panel.preparation_tabs.currentWidget() is overview
    assert overview.table.rowCount() == 3
    header = overview.table.horizontalHeader()
    status_column = header.logicalIndex(0)
    assert overview.table.horizontalHeaderItem(status_column).text() == "状态"
    status_cell = overview.table.item(0, status_column)
    assert "待补地形" in status_cell.text()
    assert overview.table.viewport().rect().contains(overview.table.visualItemRect(status_cell))
    assert overview.batch_bar.isVisible()
    assert overview.select_all.isVisible()
    assert overview.select_all.x() == header.sectionViewportPosition(header.logicalIndex(1))
    assert not overview.table.geometry().intersects(overview.batch_bar.geometry())
    assert overview.table.geometry().bottom() < overview.batch_bar.geometry().top()
    assert overview.table.viewport().height() >= overview.table.verticalHeader().defaultSectionSize() * 3

    # Toggling detailed columns should keep headers untruncated and layout non-overlapping.
    overview.details_toggle.setChecked(True)
    for _ in range(3):
        app.processEvents()
    assert overview.table.horizontalScrollBar().maximum() > 0
    assert overview.table.viewport().rect().contains(overview.table.visualItemRect(status_cell))
    for col in range(overview.table.columnCount()):
        assert not overview.table.isColumnHidden(col)
        assert overview.table.columnWidth(col) >= header.sectionSizeHint(col)
    assert not overview.table.geometry().intersects(overview.batch_bar.geometry())

    # Status filter changes must not collapse or overlap the overview layout.
    panel.preparation_status.buttons["pending"].click()
    for _ in range(2):
        app.processEvents()
    assert not overview.table.geometry().intersects(overview.batch_bar.geometry())
    panel.preparation_status.buttons["pending"].click()
    for _ in range(2):
        app.processEvents()
    assert not overview.table.geometry().intersects(overview.batch_bar.geometry())
