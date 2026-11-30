"""Real pipe materials are measured independently of a drawing-library binding."""
from copy import deepcopy
import math

import pytest

from test_section_workbench_trenchless_scope import pipe, network, terrain, FIXED
from test_section_scheme_bindings import scheme
from 土石方计算.services.pipe_dimensions import mark_imported_pipe_diameter
from 土石方计算.services.section_scheme_bindings import apply_section_scheme
from 土石方计算.services.workbench_calculator import calculate_workbench


def dn_pipe(*, count=2, material=None, lining=False):
    value = pipe("P", 0., 10.)
    value["section"] = {"inner_diameter": 1., "pipe_count": count, "pipe_spacing": .5}
    mark_imported_pipe_diameter(value)
    if material:
        value["section"].update(wall_thickness=.05, material=material)
        if lining:
            value["section"].update(lining_thickness=.02, lining_material="hdpe")
    return value


def quantities(value, *, bound=False):
    inputs = {"networks": [network([value], 10.)]}
    if bound:
        inputs = apply_section_scheme(inputs, route_id="route", asset_id="P",
            scheme=scheme(fields={}), station_start=0., station_end=10.)
    _, result = calculate_workbench(terrain(), inputs, accuracy=FIXED)
    return result


def test_unbound_double_dn_steel_pipes_have_actual_wall_quantity_exactly_once():
    result = quantities(dn_pipe(material="steel"))
    walls = [item for item in result["quantity_items"] if item["component_id"].startswith("pipe_wall_")]
    assert {item["component_id"] for item in walls} == {"pipe_wall_1", "pipe_wall_2"}
    assert all(item["material"] == "steel" and item["unit"] == "m3" for item in walls)
    assert sum(item["quantity"] for item in walls) == pytest.approx(2.9845130209103026)
    assert len(walls) == 2
    assert result["concrete_volume"] == 0.
    assert result["all_concrete_volume"] == 0.


def test_binding_keeps_actual_pipe_wall_and_lining_quantities():
    value = dn_pipe(material="steel", lining=True)
    before = deepcopy(value)
    unbound, bound = quantities(value), quantities(value, bound=True)
    # An explicit construction binding replaces the automatically selected
    # general sand support. Pipe walls and linings retain their real material
    # and dimensions under either support; support volumes are tested apart.
    material_map = lambda result: {(item["component_id"], item["material"], item["unit"]): item["quantity"]
                                  for item in result["quantity_items"]
                                  if item["component_id"].startswith(("pipe_wall_", "pipe_lining_"))}
    assert material_map(bound) == pytest.approx(material_map(unbound))
    assert value == before


def test_pure_dn_occupations_never_manufacture_wall_or_lining_material_quantity():
    for bound in (False, True):
        result = quantities(dn_pipe(), bound=bound)
        assert not any(item["component_id"].startswith(("pipe_wall_", "pipe_lining_"))
                       for item in result["quantity_items"])
        assert result["concrete_volume"] == 0.


@pytest.mark.parametrize("bound", [False, True])
def test_real_plastic_lining_is_independent_of_steel_wall_and_not_concrete(bound):
    result = quantities(dn_pipe(count=1, material="steel", lining=True), bound=bound)
    rows = {item["component_id"]: item for item in result["quantity_items"]}
    assert rows["pipe_wall_1"]["quantity"] == pytest.approx(math.pi*(.5**2-.45**2)*10.)
    assert rows["pipe_lining_1"]["material"] == "hdpe"
    assert rows["pipe_lining_1"]["quantity"] == pytest.approx(math.pi*(.45**2-.43**2)*10.)
    assert result["all_concrete_volume"] == 0.


def test_concrete_pipe_is_only_in_concrete_total_without_additional_wall_items():
    for bound in (False, True):
        result = quantities(dn_pipe(material="concrete"), bound=bound)
        assert not any(item["component_id"].startswith("pipe_wall_") for item in result["quantity_items"])
        assert result["concrete_volume"] == pytest.approx(2.9845130209103026)
        assert result["all_concrete_volume"] == pytest.approx(result["concrete_volume"])
        assert sum(item["quantity"] for item in result["quantity_items"]
                   if item["material"] == "concrete") == pytest.approx(result["concrete_volume"])


def test_edited_left_encasement_increases_actual_quantity_and_only_affected_history_requires_recalculation():
    from 土石方计算.services.workbench_identity import result_contract_is_current

    value = dn_pipe(count=1, material="steel")
    sides = {"enabled": True, "side_thickness": .2, "left_thickness": .2, "right_thickness": .25,
             "bottom_thickness": .1, "top_thickness": .1, "separate_material": True, "material": "concrete"}
    value["construction"].update(encasement=sides, bedding_thickness=0.)
    before = quantities(value)
    sides["left_thickness"] = .45
    after = quantities(value)

    # 10 m of pipe × 1.2 m encasement height × 0.25 m added only on the left.
    assert after["component__pipe_encasement_volume"] - before["component__pipe_encasement_volume"] == pytest.approx(3.)
    assert after["all_concrete_volume"] - before["all_concrete_volume"] == pytest.approx(3.)
    assert result_contract_is_current(after)
    historical = deepcopy(after)
    historical["inputs"].pop("encasement_side_policy")
    historical["component__pipe_encasement_volume"] = before["component__pipe_encasement_volume"]
    untouched = deepcopy(historical)
    assert not result_contract_is_current(historical)
    assert historical == untouched
    assert "encasement_side_policy" not in before["inputs"] and result_contract_is_current(before)

    # A different, excluded structure on this same route did not contribute any sections.
    unused = deepcopy(value)
    unused.update(asset_id="excluded-pipe", enabled=False)
    before["inputs"]["workbench"]["networks"][0]["assets"].append(unused)
    assert result_contract_is_current(before)


@pytest.mark.parametrize("support", [
    {"pipe_seat": {"enabled": True, "support_angle": 120., "base_thickness": .15,
                   "bottom_width": 1.3, "separate_material": True, "material": "concrete"}},
    {"encasement": {"enabled": True, "side_thickness": .2, "bottom_thickness": .1,
                    "top_thickness": .15, "separate_material": True, "material": "concrete"}},
])
def test_adding_real_steel_wall_never_duplicates_separately_measured_pipe_supports(support):
    empty, actual = dn_pipe(), dn_pipe(material="steel")
    for value in (empty, actual):
        value["construction"].update(deepcopy(support))
        value["construction"]["bedding_thickness"] = 0.
    reference, measured = quantities(empty), quantities(actual)
    concrete_rows = lambda result: {item["component_id"]: item["quantity"] for item in result["quantity_items"]
        if item["material"] == "concrete"}
    assert concrete_rows(measured) == pytest.approx(concrete_rows(reference))
    assert measured["all_concrete_volume"] == pytest.approx(reference["all_concrete_volume"])
    assert sum(item["quantity"] for item in measured["quantity_items"]
        if item["component_id"].startswith("pipe_wall_")) == pytest.approx(2.9845130209103026)
    keys = [(item["asset_id"], item["component_id"], item["material"], item["unit"])
            for item in measured["quantity_items"]]
    assert len(keys) == len(set(keys))
