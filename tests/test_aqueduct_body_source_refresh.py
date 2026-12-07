from copy import deepcopy

import pytest

from test_section_workbench_ui import ui
from 土石方计算.services.aqueduct_body_hydraulics import (
    aqueduct_hydraulic_inputs, calculate_aqueduct_hydraulics, effective_tie_rod_height, refresh_aqueduct_body_hydraulics,
)


def configuration(asset, mode):
    values = aqueduct_hydraulic_inputs(asset)
    values["tie_rod_height"] = .2
    result = calculate_aqueduct_hydraulics(values, fixed_radius=mode == "fixed")
    return {"template_id": "SZ3", "hydraulic_mode": mode, "hydraulics": values,
            "hydraulic_result": result, "spans": [12.],
            "overrides": {"R": result["R"], "Straight": result["f"]+.5, "Wall": .14,
                          "TieN": 3, "TieH": .2, "TieMode": 0}}


@pytest.mark.parametrize("mode,count,positions,expected", [
    (0, "0.000", "", 0.), (0, 5, "", .12), (1, 0, "", .12),
    (2, 0, "， ；\n ;", 0.), (2, 0, [.27, 1.35], .12), (2, 0, "0.27，1.35\n2.43", .12),
    (3, 0, "", .12), (4, 0, "", 0.), (4, 1, "", .12), (5, 0, "", 0.), (5, 1, "", .12),
])
def test_tie_height_matches_the_adopted_layout_mode(mode, count, positions, expected):
    fields = {"TieMode": mode, "TieN": count, "TiePositions": positions, "TieH": ".12"}
    assert effective_tie_rod_height(fields) == expected


def test_numeric_source_radius_and_manual_dimensions_after_reimport():
    previous = {"aqueduct_source_inputs": {"Q": "2", "n": ".014", "slope_inv": "2000"},
                "section": {"inner_radius": "1.5", "inner_height": "2.5"}}
    source = aqueduct_hydraulic_inputs(previous)
    assert isinstance(source["manual_R"], float)
    assert source["Q"] == 2. and source["manual_R"] == 1.5
    config = configuration(previous, "manual")
    config["hydraulic_result"] = None
    previous["section"]["aqueduct_body"] = config
    current = {"aqueduct_source_inputs": {"Q": "3", "n": ".014", "slope_inv": "2000"},
               "section": {"inner_radius": "1.75", "inner_height": "2.9"}}
    new = refresh_aqueduct_body_hydraulics(previous, current)
    assert new["overrides"] == config["overrides"]
    assert "内半径 1.75 m" in new["hydraulic_refresh_note"] and "槽高 2.9 m" in new["hydraulic_refresh_note"]
    assert new["hydraulics"]["Q"] == 3.


def test_fixed_radius_reimport_preserves_manual_hydraulics_and_recovers_after_failure():
    old = {"aqueduct_source_inputs": {"Q": 1.1, "n": .014, "slope_inv": 2000.}, "section": {"inner_radius": 1.}}
    config = configuration(old, "fixed")
    config["hydraulics"]["slope_inv"] = 2150.
    high_straight = config["overrides"]["Straight"]
    old["section"]["aqueduct_body"] = config
    small = {"aqueduct_source_inputs": {"Q": 3., "n": .014, "slope_inv": 3000., "tie_rod_height": .5},
             "section": {"inner_radius": .2}}
    failed = refresh_aqueduct_body_hydraulics(old, small)
    assert failed["hydraulic_refresh_error"] and failed["hydraulic_result"] is None
    assert failed["hydraulics"]["slope_inv"] == 2150.
    assert failed["hydraulics"]["tie_rod_height"] == .2
    assert failed["overrides"] == config["overrides"]
    small["section"]["aqueduct_body"] = failed
    corrected = deepcopy(small)
    corrected["section"]["inner_radius"] = 1.6
    ready = refresh_aqueduct_body_hydraulics(small, corrected)
    assert "hydraulic_refresh_error" not in ready
    assert ready["hydraulic_result"]["R"] == pytest.approx(1.6)
    assert ready["overrides"]["Straight"] == max(high_straight, ready["hydraulic_result"]["f"])


def test_rounded_radius_and_drawn_straight_height_survive_new_source_and_failed_recheck():
    from 土石方计算.services.aqueduct_body_takeoff import preview_body_range

    old = {"section_type": "aqueduct_u", "station_start": 0., "station_end": 15.,
           "section": {"inner_radius": 1.2}, "aqueduct_source_inputs": {"Q": 4.2, "n": .014, "slope_inv": 1200.}}
    old["section"]["aqueduct_body"] = {
        "template_id": "SZ1", "station_start": 0., "station_end": 15., "spans": [15.],
        "overrides": {"R": 1.2, "Straight": .50}, "hydraulic_mode": "fixed",
        "hydraulics": aqueduct_hydraulic_inputs(old), "hydraulic_user_input_fields": ["manual_R"],
    }
    modified = deepcopy(old)
    modified["section"]["inner_radius"] = 1.1
    modified["aqueduct_source_inputs"]["Q"] = 4.5
    updated = refresh_aqueduct_body_hydraulics(old, modified)
    assert updated["hydraulic_result"]["R"] == 1.2
    assert updated["overrides"] == old["section"]["aqueduct_body"]["overrides"]
    modified["section"]["aqueduct_body"] = updated
    flooded = deepcopy(modified)
    flooded["aqueduct_source_inputs"]["Q"] = 100.
    flooded["section"]["aqueduct_body"] = refresh_aqueduct_body_hydraulics(modified, flooded)
    assert flooded["section"]["aqueduct_body"]["hydraulic_refresh_error"]
    assert preview_body_range(flooded)["total_m3"] == preview_body_range(old)["total_m3"]


def test_explicitly_cleared_flow_stays_manual_after_reimport():
    old = {"aqueduct_source_inputs": {"Q": 4.2, "n": .014, "slope_inv": 1200.},
           "section": {"aqueduct_body": {"template_id": "SZ1", "hydraulic_mode": "manual",
                       "hydraulics": {"n": .014, "slope_inv": 1200.},
                       "hydraulic_user_input_fields": ["Q"], "overrides": {"R": 1.2, "Straight": .7}}}}
    current = deepcopy(old)
    current["aqueduct_source_inputs"]["Q"] = 4.5
    refreshed = refresh_aqueduct_body_hydraulics(old, current)
    assert "Q" not in refreshed["hydraulics"]
    assert refreshed["hydraulic_refresh_note"] and refreshed["overrides"] == old["section"]["aqueduct_body"]["overrides"]


def test_auto_layout_resumes_after_a_water_profile_with_no_flow():
    old = {"aqueduct_source_inputs": {"Q": 1.1, "n": .014, "slope_inv": 1000.}, "section": {}}
    old["section"]["aqueduct_body"] = configuration(old, "auto")
    missing = deepcopy(old)
    del missing["aqueduct_source_inputs"]["Q"]
    config = refresh_aqueduct_body_hydraulics(old, missing)
    assert config["hydraulic_result"] is None and "hydraulic_refresh_error" not in config
    assert config["overrides"] == old["section"]["aqueduct_body"]["overrides"]
    missing["section"]["aqueduct_body"] = config
    restored = refresh_aqueduct_body_hydraulics(missing, old)
    assert restored["hydraulic_mode"] == "auto" and restored["hydraulic_result"]["h_design"] > 0
    assert "hydraulic_refresh_note" not in restored


def test_branch_workbench_reopen_and_reimport_same_named_aqueducts_by_flow_section(ui, tmp_path):
    import json
    from app_渠系计算前端.project_codec import ProjectCodec
    from 土石方计算.services.aqueduct_body_presets import adopted_preset_metadata, make_preset

    _, create, _, _ = ui
    nodes = [{"name": "同名渡槽", "structure_type": "渡槽-U形", "profile_row_id": f"water-{idx}",
              "x": x, "y": 0., "station_MC": x, "bottom_elevation": 20.-x/2000, "top_elevation": 22.-x/2000,
              "flow_section": str(segment), "flow": q, "roughness": .014, "slope_i": 1/2000,
              "structure_height": 2., "section_params": {"R_circle": 1.3, "use_increase": False}}
             for idx, (x, segment, q) in enumerate(((0., 1, 2.), (12., 1, 2.), (20., 2, 3.), (32., 2, 3.)))]
    source = {"water_profile_panel": {"water_result_current": True,
              "project_settings": {"渠道名称": "同名核对", "渠道级别": "支渠"}, "calculated_nodes": nodes}}
    panel = create(project_provider=lambda: source)
    assert panel.import_current_project()
    def bodies(workbench):
        return {a["flow_section"]: a for owner in workbench._inputs["networks"] for a in owner["assets"]
                if a.get("section_type") == "aqueduct_u"}
    first = bodies(panel)["1"]
    config = configuration(first, "auto")
    preset = make_preset("本工程标准槽壁", "SZ3", {"Wall": .14}, 12.)
    panel._inputs["aqueduct_body_presets"] = [preset]
    config.update(adopted_preset_metadata(preset))
    first["section"]["aqueduct_body"] = config
    project = tmp_path / "同名渡槽.qxproj"
    project.write_text(json.dumps({"version": "2.0", "earthwork_panel": panel.to_project_dict()}), encoding="utf8")
    restored = create(project_provider=lambda: source)
    restored.from_project_dict(ProjectCodec.read(project)["earthwork_panel"])
    assert restored._inputs["aqueduct_body_presets"] == [preset]
    assert bodies(restored)["1"]["section"]["aqueduct_body"] == config
    for node in nodes[:2]:
        node.update(flow=3.75, slope_i=1/2500)
    assert restored.import_current_project()
    assets = bodies(restored)
    reloaded = assets["1"]["section"]["aqueduct_body"]
    assert restored._inputs["aqueduct_body_presets"] == [preset]
    assert reloaded["preset_name"] == preset["name"] and reloaded["template_id"] == "SZ3"
    assert reloaded["hydraulics"]["Q"] == 3.75
    assert reloaded["hydraulics"]["slope_inv"] == 2500.
    expected = calculate_aqueduct_hydraulics(reloaded["hydraulics"])
    assert reloaded["overrides"]["R"] == pytest.approx(expected["R"])
    assert reloaded["overrides"]["Straight"] == pytest.approx(max(expected["f"], config["overrides"]["Straight"]))
    assert reloaded["overrides"]["Wall"] == .14
    assert "aqueduct_body" not in assets["2"]["section"]
    for node in nodes[:2]:
        node["flow_section"] = "3"
    assert restored.import_current_project()
    assert "aqueduct_body" not in bodies(restored)["3"]["section"]
    assert restored._inputs.get("unmatched_aqueduct_body_layouts")
