"""Full-line construction templates retain explicit finished-ground choices."""
from copy import deepcopy
import json

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QDialog

from app_渠系计算前端.earthwork.workbench_parameters import AssetParameterDialog
from app_渠系计算前端.earthwork.workbench_panel import serialize_inputs
from 土石方计算.adapters.workbench_sources import import_workbench_project
from test_section_workbench_ui import ui, terrain_file, inputs, wait_for


def main_culvert():
    return {"water_profile_panel": {"calculated_nodes": [
        {"structure_type": "暗涵-矩形", "name": "TEST模板暗涵", "profile_row_id": f"source-{index}",
         "x": x, "y": 0., "station_MC": x, "bottom_elevation": 8., "top_elevation": 9.,
         "structure_height": 1., "section_params": {"B": 2.}}
        for index, x in enumerate((0., 10.))]}}


def accept_template(monkeypatch, edit=None):
    def run(dialog):
        assert isinstance(dialog, AssetParameterDialog) and dialog.template
        if edit:
            edit(dialog)
        dialog.accept()
        assert dialog.result() == QDialog.Accepted
        return dialog.result()
    monkeypatch.setattr(AssetParameterDialog, "exec", run)


def fill_culvert(dialog):
    for key in ("base_thickness", "wall_thickness_left", "wall_thickness_right", "roof_thickness"):
        dialog.fields["section." + key].setText("0.2")
    for key, value in {"bedding_thickness": .1, "bedding_extension": .2,
                       "working_space_left": .5, "working_space_right": .5,
                       "excavation_slope_left": 0., "excavation_slope_right": 0.}.items():
        dialog.fields["construction." + key].setText(str(value))


@pytest.mark.parametrize("target_mode", ["union_terrain", "restore_terrain"])
def test_import_main_culvert_full_template_default_completion_produces_actual_small_ready(ui, terrain_file, monkeypatch, target_mode):
    app, create, _, warnings = ui
    snapshot = main_culvert()
    before = deepcopy(snapshot)
    panel = create(project_provider=lambda: snapshot)
    QTest.mouseClick(panel.import_button, Qt.LeftButton)
    assert panel.selected_asset()[1]["construction"]["target_mode"] == "union_terrain"
    panel.load_terrain_path(terrain_file)
    wait_for(app, lambda: not panel.runner.isRunning())
    original_profile = deepcopy(panel.selected_asset()[1]["design_profile"])
    monkeypatch.setattr(panel, "preview_selected", lambda: None)
    def edit_culvert(dialog):
        completion = dialog.combos["construction.target_mode"]
        assert completion.currentData() == "union_terrain"
        fill_culvert(dialog)
        if target_mode == "restore_terrain":
            completion.setCurrentIndex(completion.findData(target_mode))

    accept_template(monkeypatch, edit_culvert)
    panel.edit_parameters(template=True)
    assert panel.selected_asset()[1]["construction"]["target_mode"] == target_mode
    assert panel.selected_asset()[1]["design_profile"] == original_profile
    assert "construction.target_mode" not in panel.selected_asset()[1]["missing_fields"]
    QTest.mouseClick(panel.calculate_button, Qt.LeftButton)
    wait_for(app, lambda: not panel.runner.isRunning())
    assert panel._valid and panel._result["status"] == "READY", panel.messages.toPlainText()
    expected = {"excavation_volume": 87.4, "backfill_volume": 51., "embankment_volume": 0.,
                "concrete_volume": 13.6, "bedding_volume": 2.8}
    if target_mode == "union_terrain":
        # The structural surface omits the soil above the 2.4 m wide roof.
        expected["backfill_volume"] -= (10. - 9.2) * 2.4 * 10.
    for key, value in expected.items():
        assert panel._result[key] == pytest.approx(value, rel=0., abs=1e-8)
    assert snapshot == before and not warnings


def test_full_template_defaults_missing_types_preserves_other_completions_axes_and_net_sizes(ui, monkeypatch):
    panel = ui[1]()
    source = inputs(pipe=True)
    selected = deepcopy(source["networks"][0]["assets"][0])
    selected.update(asset_id="selected-culvert", kind="culvert", section_type="rectangular_culvert")
    selected["section"] = {"inner_width": 2., "inner_height": 1., "base_thickness": .2,
                           "wall_thickness_left": .2, "wall_thickness_right": .2, "roof_thickness": .2}
    selected["construction"].pop("target_mode")
    selected["construction"].pop("burial_mode", None)
    opened = inputs()["networks"][0]["assets"][0]
    opened.update(asset_id="missing-open")
    opened["construction"].pop("target_mode")
    buried = deepcopy(source["networks"][0]["assets"][0])
    buried.update(asset_id="missing-buried")
    buried["construction"].pop("target_mode")
    covered = deepcopy(selected)
    covered.update(asset_id="existing-covered")
    covered["construction"].update(target_mode="cover_depth", final_cover_depth=.75)
    restored = deepcopy(selected)
    restored.update(asset_id="existing-restored")
    restored["construction"].update(target_mode="restore_terrain")
    source["networks"][0]["assets"] = [selected, opened, buried, covered, restored]
    panel._inputs = source
    panel._refresh_assets()
    before = deepcopy(source["networks"][0]["assets"])
    monkeypatch.setattr(panel, "preview_selected", lambda: None)

    def choose_cover(dialog):
        dialog.combos["construction.target_mode"].setCurrentIndex(dialog.combos["construction.target_mode"].findData("cover_depth"))
        dialog.fields["construction.final_cover_depth"].setText("0.4")
    accept_template(monkeypatch, choose_cover)
    panel.edit_parameters(template=True)
    actual = panel._inputs["networks"][0]["assets"]
    assert [(asset["construction"]["target_mode"], asset["construction"].get("final_cover_depth"))
            for asset in actual] == [("cover_depth", .4), ("union_terrain", None), ("restore_terrain", None),
                                    ("cover_depth", .75), ("restore_terrain", None)]
    for asset, old in zip(actual, before):
        assert asset["design_profile"] == old["design_profile"]
        assert asset.get("profile_points") == old.get("profile_points")
        assert asset["original_fields"] == old["original_fields"] if "original_fields" in old else True
        for field in ("inner_width", "inner_height", "inner_diameter", "outer_diameter", "pipes"):
            assert asset["section"].get(field) == old["section"].get(field)


@pytest.mark.parametrize("depth", [None, -1., float("nan")])
def test_selected_full_template_cover_requires_valid_depth_before_any_object_mutation(ui, monkeypatch, depth):
    panel = ui[1]()
    panel._inputs = import_workbench_project(main_culvert())
    panel._refresh_assets()
    before = serialize_inputs(panel._inputs)

    def forged_dialog(dialog):
        fill_culvert(dialog)
        dialog.accept()
        dialog.asset["construction"]["target_mode"] = "cover_depth"
        if depth is None:
            dialog.asset["construction"].pop("final_cover_depth", None)
        else:
            dialog.asset["construction"]["final_cover_depth"] = depth
        return QDialog.Accepted
    monkeypatch.setattr(AssetParameterDialog, "exec", forged_dialog)
    with pytest.raises(ValueError, match="TEST模板暗涵.*完成面覆土厚度"):
        panel.edit_parameters(template=True)
    assert serialize_inputs(panel._inputs) == before


def test_blank_new_project_keeps_combined_default_even_after_previous_mesh_or_points(ui):
    panel = ui[1]()
    for previous in ("mesh", "points"):
        panel._terrain_processing_mode = previous
        panel.from_project_dict({"schema_version": "1.0", "kind": "section_workbench", "project_id": "empty-new",
                                 "workbench_inputs": {"networks": [], "pits": []}, "terrain": {"path": ""},
                                 "terrain_mode": "combined", "last_result": None})
        assert panel._terrain_request()["mode"] == "combined"
        assert panel._tin is None and panel._result is None


@pytest.mark.parametrize("mode", ["points", "mesh"])
def test_declared_existing_terrain_resource_keeps_actual_saved_mode(ui, mode):
    panel = ui[1]()
    data = {"schema_version": "1.0", "kind": "section_workbench", "project_id": "actual-resource",
            "workbench_inputs": {"networks": [], "pits": []},
            "terrain": {"path": "actual-saved-terrain.npz", "terrain_mode": mode, "vertex_count": 4, "face_count": 2},
            "terrain_mode": mode, "last_result": None}
    panel.from_project_dict(json.loads(json.dumps(data)))
    assert panel._terrain_request()["mode"] == mode
