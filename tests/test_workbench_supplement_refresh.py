"""Refresh real waterline imports without losing independent construction data."""
from copy import deepcopy

import pytest

from test_section_workbench_ui import ui
from tests.test_aqueduct_frame_generation import layout, terrain
from 土石方计算.services.aqueduct_frames import generate_aqueduct_frames, validate_aqueduct_frame_generation
from 土石方计算.services.contracts import ConstructionInputError
from 土石方计算.services.asset_field_paths import _slice
from 土石方计算.services.pipe_dimensions import normalize_pipe_dimensions
from 土石方计算.services.workbench_calculator import calculate_workbench


def snapshot(kind="渡槽-矩形", *, project="同一工程", identity="same", diameter=1.):
    return {"version": "2.0", "water_profile_panel": {"water_result_current": True,
        "project_settings": {"project_name": project},
        "calculated_nodes": [{"profile_row_id": f"{identity}-{index}", "structure_type": kind,
            "name": "真实构造", "x": x, "y": 0., "station_MC": 100.+x,
            "structure_height": 2., "bottom_elevation": 10.+x*.01, "top_elevation": 12.+x*.01,
            "section_params": {"B": 2., "D": diameter}}
            for index, x in enumerate((0., 40.))]}}


def first_asset(panel):
    return panel._inputs["networks"][0]["assets"][0]


def add_support(panel):
    panel._inputs["slope_support_templates"] = [{"id": "turf", "type": "A", "name": "草皮构造",
        "parameters": {"slope_width_m": 5.}}]
    panel._inputs["slope_support_rows"] = [{"id": "support-1", "type": "A", "template_id": "turf",
        "name": "录入的左岸支护", "length_m": 25., "side_count": 1}]


def test_same_source_refresh_keeps_support_template_lengths_and_invalidates_old_result(ui):
    _app, create, _, warnings = ui
    source = snapshot()
    panel = create(project_provider=lambda: source)
    panel.import_current_project()
    add_support(panel)
    original = deepcopy(panel._inputs)
    panel._valid = True
    for node in source["water_profile_panel"]["calculated_nodes"]:
        node["bottom_elevation"] += 1.; node["top_elevation"] += 1.
    panel.import_current_project()
    for key in ("slope_support_rows", "slope_support_templates"):
        assert panel._inputs[key] == original[key]
        assert panel._inputs[key] is not original[key]
    assert not panel._valid and not panel.file_delivery_button.isEnabled()
    assert first_asset(panel)["design_profile"]["elements"][0]["z_start"] == 11.
    assert not warnings


@pytest.mark.parametrize("change", ["project", "identity"])
def test_different_project_or_source_cannot_inherit_other_support_quantities(ui, change):
    _app, create, _, _warnings = ui
    source = snapshot()
    panel = create(project_provider=lambda: source)
    panel.import_current_project(); add_support(panel)
    if change == "project":
        source["water_profile_panel"]["project_settings"]["project_name"] = "另一个工程"
    else:
        for index, node in enumerate(source["water_profile_panel"]["calculated_nodes"]):
            node["profile_row_id"] = f"new-project-{index}"
    panel.import_current_project()
    assert not panel._inputs.get("slope_support_rows")
    assert not panel._inputs.get("slope_support_templates")
    assert "未将原支护清单" in panel.messages.toPlainText()


def test_legacy_chinese_named_project_replays_support_when_a_new_structure_appears(ui):
    _, create, _, warnings = ui
    source = snapshot()
    water = source["water_profile_panel"]
    water["project_settings"] = {"渠道名称": "茶亭", "渠道级别": "支渠"}
    panel = create(project_provider=lambda: source)
    assert panel.import_current_project()
    add_support(panel)
    previous_rows = deepcopy(panel._inputs["slope_support_rows"])
    saved = panel.to_project_dict()
    saved["workbench_inputs"].pop("project_name", None)
    restored = create(project_provider=lambda: source)
    restored.from_project_dict(saved)
    template = water["calculated_nodes"][-1]
    for index, x in enumerate((70., 90.)):
        water["calculated_nodes"].append({**template, "profile_row_id": f"added-{index}", "x": x,
            "station_MC": 100.+x, "name": "追加明渠", "structure_type": "明渠-矩形"})
    assert restored.import_current_project()
    assert restored._inputs["project_name"] == "茶亭支渠"
    assert restored._inputs["slope_support_rows"] == previous_rows
    assert not warnings


@pytest.mark.parametrize("foundation_mode", ["offset", "weathering"])
def test_frame_layout_and_old_height_survive_refresh_then_changed_profile_requires_regeneration(ui, foundation_mode):
    _app, create, _, warnings = ui
    source = snapshot()
    panel = create(project_provider=lambda: source)
    panel.import_current_project()
    network = panel._inputs["networks"][0]
    settings = layout()
    if foundation_mode == "weathering":
        settings.pop("foundation_top_offset_m")
        settings.update(foundation_mode="weathering", weathering_foundation={
            "bearing_layer": "strong", "strong_top_depth_m": 0., "strong_bottom_depth_m": 3.,
            "weak_bottom_depth_m": 8., "embedment_m": 0., "foundation_thickness_m": .2})
    generated = generate_aqueduct_frames(first_asset(panel), terrain(), layout=settings, alignment=network["alignment"])
    network["assets"][0] = generated
    stored = deepcopy(generated["section"]["aqueduct_frame_layout"])
    panel.import_current_project()
    current = first_asset(panel)
    assert current["section"]["aqueduct_frame_layout"] == stored
    validate_aqueduct_frame_generation(current, terrain(), alignment=panel._inputs["networks"][0]["alignment"])
    for node in source["water_profile_panel"]["calculated_nodes"]:
        node["bottom_elevation"] += 1.; node["top_elevation"] += 1.
    panel.import_current_project()
    current = first_asset(panel)
    assert current["section"]["aqueduct_frame_layout"] == stored
    assert len(current["section"]["discrete_components"]) == 4
    assert current["aqueduct_frame_refresh_status"] == "retained_pending_source_validation"
    with pytest.raises(ConstructionInputError, match="重新生成"):
        calculate_workbench(terrain(), panel._inputs, accuracy={"profile_step": 10.})
    network = panel._inputs["networks"][0]
    network["assets"][0] = generate_aqueduct_frames(current, terrain(), alignment=network["alignment"])
    _, payload = calculate_workbench(terrain(), panel._inputs, accuracy={"profile_step": 10.})
    assert len([r for r in payload["quantity_items"] if r["component_id"].startswith("aqueduct_frame_")]) == 4
    assert not warnings


def test_frames_on_sliced_parts_are_restored_on_new_hydraulic_profile(ui):
    _app, create, _, _warnings = ui
    source = snapshot()
    panel = create(project_provider=lambda: source)
    panel.import_current_project()
    network = panel._inputs["networks"][0]
    part = _slice(network, network["assets"][0], 100., 120.)
    settings = layout(); settings["stations"] = [110.]
    generated = generate_aqueduct_frames(part, terrain(), layout=settings, alignment=network["alignment"])
    network["assets"][network["assets"].index(part)] = generated
    old_id = generated["asset_id"]
    panel.import_current_project()
    network = panel._inputs["networks"][0]
    assert len(network["assets"]) == 2
    adopted = next(a for a in network["assets"] if a["asset_id"] == old_id)
    assert len(adopted["section"]["discrete_components"]) == 2
    assert adopted["station_start"] == 100 and adopted["station_end"] == 120
    validate_aqueduct_frame_generation(adopted, terrain(), alignment=network["alignment"])


@pytest.mark.parametrize("actual", [False, True])
def test_refresh_updates_automatic_dn_but_preserves_actual_outside_and_wall(ui, actual):
    _app, create, _, _warnings = ui
    source = snapshot("明渠-圆形")
    panel = create(project_provider=lambda: source)
    panel.import_current_project()
    prior = first_asset(panel)
    if actual:
        prior["section"].update(outer_diameter=1.6, wall_thickness=.1, material="steel")
        prior.setdefault("parameter_sources", {}).update({"section.outer_diameter": "用户输入实际外径",
            "section.wall_thickness": "用户输入实际壁厚", "section.material": "用户选择钢管"})
        normalize_pipe_dimensions(prior)
    for node in source["water_profile_panel"]["calculated_nodes"]:
        node["section_params"]["D"] = 1.2
    panel.import_current_project()
    section = first_asset(panel)["section"]
    assert section["nominal_diameter_m"] == section["hydraulic_inner_diameter_m"] == 1.2
    if actual:
        assert section["outer_diameter"] == 1.6 and section["wall_thickness"] == .1
        assert section["construction_inner_diameter_m"] == pytest.approx(1.4)
        assert section["material"] == "steel" and not section.get("earthwork_envelope_only")
    else:
        assert section["outer_diameter"] == 1.2 and section["earthwork_envelope_only"]
        assert "wall_thickness" not in section and "material" not in section


def test_refresh_preserves_each_actual_pipe_and_updates_other_dn_occupations(ui):
    _app, create, _, _warnings = ui
    source = snapshot("明渠-圆形")
    for node in source["water_profile_panel"]["calculated_nodes"]:
        node["section"] = {"pipe_count": 2, "pipe_spacing": .5,
                           "pipes": [{"inner_diameter": 1.}, {"inner_diameter": 1.2}]}
    panel = create(project_provider=lambda: source)
    panel.import_current_project()
    prior = first_asset(panel)
    prior["section"]["pipes"][0].update(outer_diameter=1.5, wall_thickness=.1, material="steel")
    prior.setdefault("parameter_sources", {}).update({"section.pipes[1].outer_diameter": "用户输入实际外径",
        "section.pipes[1].wall_thickness": "用户输入实际壁厚"})
    normalize_pipe_dimensions(prior)
    for node in source["water_profile_panel"]["calculated_nodes"]:
        node["section_params"]["D"] = 1.1
        node["section"]["pipes"][0]["inner_diameter"] = 1.1
        node["section"]["pipes"][1]["inner_diameter"] = 1.4
    panel.import_current_project()
    pipes = first_asset(panel)["section"]["pipes"]
    assert pipes[0]["outer_diameter"] == 1.5 and pipes[0]["wall_thickness"] == .1
    assert pipes[0]["construction_inner_diameter_m"] == pytest.approx(1.3)
    assert pipes[1]["outer_diameter"] == pipes[1]["nominal_diameter_m"] == 1.4
    assert pipes[1]["earthwork_envelope_only"] and "wall_thickness" not in pipes[1]


def test_refresh_keeps_adopted_construction_sizes_and_updates_hydraulic_d(ui):
    from 土石方计算.services.pipe_general_section import apply_general_section, general_section_groups
    from 土石方计算.services.section_scheme_bindings import _root, _route, validate_section_scheme_bindings

    _app, create, _, _warnings = ui
    source = snapshot("明渠-圆形")
    panel = create(project_provider=lambda: source)
    panel.import_current_project()
    route = panel._inputs["networks"][0]
    value = first_asset(panel)
    group, = general_section_groups(panel._inputs, [(_route(route), _root(value))])
    panel._apply_pipe_changes(apply_general_section(panel._inputs, group["spans"], {
        "section.nominal_diameter_m": 1.1, "section.construction_wall_thickness_m": .08,
    }))
    for node in source["water_profile_panel"]["calculated_nodes"]:
        node["section_params"]["D"] = 1.2
    panel.import_current_project()
    section = first_asset(panel)["section"]
    assert section["hydraulic_inner_diameter_m"] == section["inner_diameter"] == 1.2
    assert section["nominal_diameter_m"] == 1.1
    assert section["construction_wall_thickness_m"] == .08
    assert section["outer_diameter"] == pytest.approx(1.26)
    assert validate_section_scheme_bindings(panel._inputs)["valid"]
