"""Current drafts and history must remain separate when reopening the workbench."""
import json

import pytest

from app_渠系计算前端.earthwork.workbench_panel import serialize_inputs
from test_section_workbench_ui import ui, terrain_file, inputs, wait_for


def calculated(ui, terrain_file):
    app, create, _, _ = ui
    panel = create()
    panel.auto_delivery.setChecked(False)
    panel._inputs = inputs()
    panel._refresh_assets()
    panel.load_terrain_path(terrain_file)
    wait_for(app, lambda: not panel.runner.isRunning())
    panel.start_calculation()
    wait_for(app, lambda: not panel.runner.isRunning())
    assert panel._valid, panel.messages.toPlainText()
    return panel


def test_saved_resolution_history_does_not_overwrite_new_construction_draft(ui, terrain_file, tmp_path):
    panel = calculated(ui, terrain_file)
    panel._result["automatic_construction_resolutions"] = [{"message": "已记录局部支护直槽施工假定"}]
    original = json.loads(json.dumps(panel._result))
    panel._inputs["networks"][0]["assets"][0]["construction"]["working_space_left"] = 1.25
    panel._invalidate()
    expected = serialize_inputs(panel._inputs)
    path = tmp_path / "edited-construction.json"
    path.write_text(json.dumps(panel.to_project_dict(), ensure_ascii=False), encoding="utf8")
    reopened = ui[1]()
    reopened.load_input(path)
    assert serialize_inputs(reopened._inputs) == expected
    assert reopened._result == original
    assert not reopened._valid and not reopened.file_delivery_button.isEnabled()


@pytest.mark.parametrize("field", ["construction", "section", "design_profile", "alignment"])
def test_ready_label_cannot_revalidate_result_with_different_saved_inputs(ui, terrain_file, field):
    panel = calculated(ui, terrain_file)
    saved = panel.to_project_dict()
    route = saved["workbench_inputs"]["networks"][0]
    asset = route["assets"][0]
    if field == "construction":
        asset[field]["working_space_left"] = 1.25
    elif field == "section":
        asset[field]["inner_width"] = 3.0
    elif field == "design_profile":
        asset[field]["elements"][0]["z_start"] = 9.0
    else:
        route[field]["elements"][0]["start_xy"][1] = 1.0
    reopened = ui[1]()
    reopened.from_project_dict(saved)
    assert not reopened._valid and not reopened.file_delivery_button.isEnabled()
    assert reopened._result == saved["last_result"]


@pytest.mark.parametrize("payload", [{}, {"schema_version": "1.0", "assets": []}])
def test_empty_or_legacy_project_cannot_reuse_previous_construction_or_terrain(ui, terrain_file, payload):
    panel = calculated(ui, terrain_file)
    original_id = panel.project_id
    panel._source_hash = "previous-source"
    panel.last_delivery_path = str(terrain_file.parent)
    panel.from_project_dict(payload)
    assert not panel._all_assets() and panel.table.rowCount() == 0
    assert not panel.terrain_path.text() and not panel._terrain_identity
    assert panel._source_hash is None and panel.project_id != original_id
    assert not panel.last_delivery_path and not panel.open_delivery_button.isEnabled()
    assert not panel.file_delivery_button.isEnabled()
    assert panel._result is None and not panel._valid


def test_direct_service_result_reopens_valid_despite_ui_derived_missing_lists(ui, terrain_file, tmp_path):
    from test_earthwork_policy_regressions import overlapping_inputs
    from 土石方计算.io.independent_terrain import load_terrain
    from 土石方计算.services.workbench_calculator import calculate_workbench
    from 土石方计算.services.workbench_delivery import delivery_project_path, save_workbench_delivery
    from app_渠系计算前端.project_codec import ProjectCodec

    _, result = calculate_workbench(load_terrain(terrain_file), overlapping_inputs(), accuracy={"profile_step": 5.})
    assert "missing_fields" not in result["inputs"]["workbench"]["networks"][0]["assets"][0]
    delivery = tmp_path / "service-delivery"
    save_workbench_delivery(result, delivery)
    reopened = ui[1]()
    reopened.from_project_dict(ProjectCodec.read(delivery_project_path(delivery))["earthwork_panel"])
    assert reopened._valid and reopened.file_delivery_button.isEnabled(), reopened.summary.text()
    assert reopened.file_delivery_button.text() == "打开成果目录"
    second = ui[1]()
    second.from_project_dict(reopened.to_project_dict())
    assert second._valid and second.file_delivery_button.isEnabled()
    assert second.file_delivery_button.text() == "打开成果目录"
