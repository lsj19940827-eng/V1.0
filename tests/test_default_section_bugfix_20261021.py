"""General defaults respect explicit trench shapes and actual pipe dimensions."""
from copy import deepcopy

import pytest

from test_default_section_schemes import source, assets
from test_section_workbench_geometry import asset, network, terrain, ACCURACY
from 土石方计算.services.default_section_schemes import ensure_default_section_schemes
from 土石方计算.services.section_scheme_bindings import validate_section_scheme_bindings
from 土石方计算.services.workbench_calculator import calculate_workbench, prepare_workbench_inputs


def test_unequal_pipe_dimensions_satisfy_general_scheme_without_fake_common_diameter():
    value = source()
    pipes = [{"inner_diameter": 1., "wall_thickness": .1, "material": "concrete"},
             {"inner_diameter": 2., "wall_thickness": .2, "material": "concrete"}]
    assets(value)[0]["section"] = {"pipes": pipes, "pipe_spacing": .5}
    original = deepcopy(value)
    updated, report = ensure_default_section_schemes(value)
    assert report["applied_count"] == 1 and not report["errors"]
    assert assets(value) == assets(original)
    assert value["networks"][0]["alignment"].to_dict() == original["networks"][0]["alignment"].to_dict()
    current = assets(updated)[0]
    assert current["section"]["pipes"] == pipes
    assert "outer_diameter" not in current["section"]
    assert validate_section_scheme_bindings(updated)["valid"]


def test_incomplete_second_pipe_is_not_hidden_by_first_pipe_dimensions():
    value = source()
    assets(value)[0]["section"] = {"pipes": [
        {"inner_diameter": 1., "wall_thickness": .1}, {"wall_thickness": .2}], "pipe_spacing": .5}
    updated, report = ensure_default_section_schemes(value)
    assert not report["changed"]
    assert report["errors"] and "第2根管缺内径或外径" in report["errors"][0]
    assert not assets(updated)[0].get("section_scheme_binding")


def test_explicit_offset_bottom_is_not_replaced_by_automatic_full_width_sand_bed():
    current = asset("circular_siphon")
    current["section"] = {"inner_diameter": 1., "wall_thickness": .1, "material": "steel"}
    current["construction"].update(bedding_thickness=0, bedding_extension=0,
        working_space_left=0, working_space_right=0)
    _, flat = calculate_workbench(terrain(), network(current), accuracy=ACCURACY)
    current["construction"].update(excavation_base_mode="offset", excavation_clearance=0)
    original = deepcopy(current)
    _, offset = calculate_workbench(terrain(), network(current), accuracy=ACCURACY)
    assert current == original
    assert 0 < offset["excavation_volume"] < flat["excavation_volume"]
    assert offset["bedding_volume"] == 0
    prepared = offset["inputs"]["workbench"]["networks"][0]["assets"][0]
    assert prepared["construction"]["excavation_base_mode"] == "offset"
    assert "section_scheme_binding" not in prepared


def test_pressure_pipe_missing_second_material_reports_actual_missing_input():
    current = asset("circular_culvert")
    current["kind"] = "pipe"
    current["section"] = {"pipes": [
        {"inner_diameter": 1., "wall_thickness": .1, "material": "steel"},
        {"inner_diameter": .5, "wall_thickness": .1}], "pipe_spacing": .5}
    with pytest.raises(ValueError, match="第2根.*缺少管材"):
        prepare_workbench_inputs(terrain(), network(current))


def test_existing_bound_general_seat_is_preserved_when_offset_bottom_is_recorded():
    bound, report = ensure_default_section_schemes(source())
    assert report["changed"]
    assets(bound)[0]["construction"]["excavation_base_mode"] = "offset"
    original = deepcopy(assets(bound))
    updated, report = ensure_default_section_schemes(bound)
    assert not report["changed"] and not report["errors"]
    assert assets(updated) == original
    assert assets(updated)[0]["construction"]["pipe_seat"]["enabled"] is True
