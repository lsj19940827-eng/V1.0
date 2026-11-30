"""User-entered support lengths retain dimensions, units and missing scope."""
from copy import deepcopy
import json

import numpy as np
import pytest

from 土石方计算.models.terrain import TINModel
from 土石方计算.services.contracts import ConstructionInputError
from 土石方计算.services.network_alignment import build_ip_alignment
from 土石方计算.services.slope_support_quantities import (
    calculate_slope_support_quantities, default_slope_support_parameters,
)
from 土石方计算.services.workbench_calculator import calculate_workbench


def row(support_type="A", **changes):
    return {"id": "support-1", "type": support_type, "name": "左岸支护",
            "length_m": 10., "side_count": 1, "parameters": {"slope_width_m": 5.}, **changes}


def items(report):
    return {item["support_component_id"]: item for item in report["quantity_items"]}


def test_a_surface_and_drain_use_actual_cross_slope_dimensions_without_geometry():
    source = {"slope_support_rows": [row(parameters={"height_m": 3., "slope_ratio": 4 / 3})]}
    before = deepcopy(source)
    report = calculate_slope_support_quantities(source)
    assert items(report)["vegetation"]["quantity"] == pytest.approx(50.)
    assert items(report)["drain_concrete"]["quantity"] == pytest.approx(3.8)
    assert report["scope_complete"] and not report["scope_issues"]
    assert all(not item["geometry_included"] for item in report["quantity_items"])
    assert all(len(item["source_sha256"]) == 64 and item["source_handles"] for item in report["quantity_items"])
    assert "sqrt" in items(report)["vegetation"]["formula"]
    assert source == before
    json.dumps(report, ensure_ascii=False, allow_nan=False)


def test_c_and_d_shotcrete_grades_and_multiple_sides_are_counted_once():
    report = calculate_slope_support_quantities({"slope_support_rows": [row("D", length_m=12., side_count=2)]})
    by_id = items(report)
    assert by_id["shotcrete"]["quantity"] == pytest.approx(18.)
    assert by_id["shotcrete"]["grade"] == "C25W8F100"
    assert by_id["mesh"]["quantity"] == pytest.approx(120.)
    assert by_id["mesh"]["unit"] == "m2"
    assert by_id["drain_concrete"]["quantity"] == pytest.approx(9.12)
    assert report["rows"][0]["total_length_m"] == 24.
    assert set(report["rows"][0]["missing_components"]) == {
        "anchors_3m", "anchors_6m", "pvc_drainage", "anchor_grouting", "mesh_lap_loss"}
    c = calculate_slope_support_quantities({"slope_support_rows": [row("C")]})
    assert items(c)["shotcrete"]["quantity"] == pytest.approx(5.)
    assert "mesh" not in items(c)


def test_template_is_reused_and_row_coefficients_replace_automatic_rates():
    template = {"id": "reusable-c", "type": "C", "name": "同构支护",
                "parameters": {"slope_width_m": 8.},
                "per_m_items": [{"component_id": "anchors_3m", "quantity_per_m": 4., "unit": "m"},
                                {"component_id": "pvc_drainage", "quantity_per_m": 2., "unit": "m"},
                                {"component_id": "anchor_grouting", "quantity_per_m": .03, "unit": "m3"}]}
    first = row("C", template_id="reusable-c", parameters={},
                per_m_items=[{"component_id": "shotcrete", "quantity_per_m": 1.1, "unit": "m3"}])
    second = row("C", id="support-2", template_id="reusable-c", length_m=20., parameters={})
    source = {"slope_support_templates": [template], "slope_support_rows": [first, second]}
    original = deepcopy(source)
    report = calculate_slope_support_quantities(source)
    first_items = [item for item in report["quantity_items"] if item["support_row_id"] == "support-1"]
    second_items = [item for item in report["quantity_items"] if item["support_row_id"] == "support-2"]
    assert next(item["quantity"] for item in first_items if item["support_component_id"] == "shotcrete") == 11.
    assert next(item["quantity"] for item in second_items if item["support_component_id"] == "shotcrete") == 16.
    assert sum(item["quantity"] for item in report["quantity_items"] if item["support_component_id"] == "anchors_3m") == 120.
    assert len([item for item in first_items if item["support_component_id"] == "shotcrete"]) == 1
    assert first_items[0]["input_snapshot"]["template"] == template
    assert report["scope_complete"] and source == original


def test_missing_dimensions_do_not_become_zero_or_full_scope():
    report = calculate_slope_support_quantities({"slope_support_rows": [row(parameters={})]})
    assert "vegetation" not in items(report)
    assert items(report)["drain_concrete"]["quantity"] > 0
    assert not report["scope_complete"]
    assert report["rows"][0]["missing_components"] == ["vegetation"]
    assert "未计" in report["scope_issues"][0]["message"]
    b = calculate_slope_support_quantities({"slope_support_rows": [row("B")]})
    assert not b["quantity_items"]
    assert "frame_beam" in b["rows"][0]["missing_components"]
    assert "drain_concrete" in b["rows"][0]["missing_components"]
    assert "drain_inner_width_m" not in default_slope_support_parameters("B")


def test_blank_and_zero_explicit_rates_do_not_clear_missing_scope_or_restore_defaults():
    value = row(per_m_items=[{"component_id": "vegetation", "quantity_per_m": 0, "unit": "m2"}])
    report = calculate_slope_support_quantities({"slope_support_rows": [value]})
    assert "vegetation" not in items(report)
    assert report["rows"][0]["missing_components"] == ["vegetation"]
    value["per_m_items"][0]["quantity_per_m"] = None
    assert not calculate_slope_support_quantities({"slope_support_rows": [value]})["scope_complete"]


def test_explicit_drain_exclusion_does_not_invent_a_zero_item():
    value = row(parameters={"slope_width_m": 5., "drain_enabled": False})
    report = calculate_slope_support_quantities({"slope_support_rows": [value]})
    assert set(items(report)) == {"vegetation"} and report["scope_complete"]
    value["per_m_items"] = [{"component_id": "drain_concrete", "quantity_per_m": .3}]
    with pytest.raises(ConstructionInputError, match="已关闭排水沟"):
        calculate_slope_support_quantities({"slope_support_rows": [value]})


def test_incomplete_user_declared_extra_component_remains_missing():
    value = row(per_m_items=[{"component_id": "special_facing", "name": "特殊护面",
                             "material": "stone", "quantity_per_m": None, "unit": "m3"}])
    report = calculate_slope_support_quantities({"slope_support_rows": [value]})
    assert report["rows"][0]["missing_components"] == ["special_facing"]
    assert not report["scope_complete"]


@pytest.mark.parametrize("changes", [
    {"length_m": float("nan")}, {"length_m": float("inf")}, {"length_m": 0},
    {"side_count": 0}, {"side_count": 1.5}, {"side_count": True},
    {"parameters": {"slope_width_m": float("nan")}},
    {"parameters": {"height_m": 3., "slope_ratio": -1.}},
    {"parameters": {"drain_thickness_m": float("inf")}},
    {"per_m_items": [{"component_id": "vegetation", "quantity_per_m": float("nan")}]},
    {"per_m_items": [{"component_id": "shotcrete", "quantity_per_m": 2., "unit": "m2"}]},
])
def test_invalid_numbers_and_incompatible_units_stop_calculation(changes):
    with pytest.raises(ConstructionInputError):
        calculate_slope_support_quantities({"slope_support_rows": [row(**changes)]})


def test_repeated_rows_missing_templates_and_template_type_mismatches_are_rejected():
    with pytest.raises(ConstructionInputError, match="行编号重复"):
        calculate_slope_support_quantities({"slope_support_rows": [row(), row()]})
    with pytest.raises(ConstructionInputError, match="模板不存在"):
        calculate_slope_support_quantities({"slope_support_rows": [row(template_id="absent")]})
    with pytest.raises(ConstructionInputError, match="类型与引用模板不一致"):
        calculate_slope_support_quantities({"slope_support_templates": [{"id": "one", "type": "B"}],
                                           "slope_support_rows": [row(template_id="one")]})


def workbench_source():
    return {"networks": [{"network_id": "support-test", "name": "断面参照",
        "alignment": build_ip_alignment([{"x": 0., "y": 0.}, {"x": 10., "y": 0.}]),
        "assets": [{"asset_id": "box", "name": "主体暗涵", "kind": "culvert",
            "section_type": "rectangular_culvert", "station_start": 0., "station_end": 10.,
            "section": {"inner_width": 2., "inner_height": 2., "wall_thickness_left": .3,
                "wall_thickness_right": .3, "base_thickness": .3, "roof_thickness": .3},
            "profile_points": [{"station": 0., "elevation": 8.}, {"station": 10., "elevation": 8.}],
            "construction": {"target_mode": "restore_terrain", "working_space_left": .5,
                "working_space_right": .5, "bedding_thickness": .1, "bedding_extension": .2,
                "excavation_slope_left": 0., "excavation_slope_right": 0.}}]}]}


def test_workbench_adds_support_concrete_and_scope_without_changing_main_section():
    ground = TINModel(np.array([[-20., -20., 12.], [20., -20., 12.], [20., 20., 12.], [-20., 20., 12.]]),
                      np.array([[0, 1, 2], [0, 2, 3]]))
    source = workbench_source()
    _, baseline = calculate_workbench(ground, source, accuracy={"profile_step": 5.})
    source["slope_support_rows"] = [row("C")]
    _, payload = calculate_workbench(ground, source, accuracy={"profile_step": 5.})
    for key in ("excavation_volume", "backfill_volume", "embankment_volume", "concrete_volume"):
        assert payload[key] == baseline[key]
    assert payload["all_concrete_volume"] - baseline["all_concrete_volume"] == pytest.approx(8.8)
    assert payload["slope_support"]["rows"][0]["included_components"] == ["shotcrete", "drain_concrete"]
    assert not payload["quantity_scope_complete"]
    assert payload["inputs"]["workbench"]["slope_support_rows"] == source["slope_support_rows"]
    assert payload["input_hash"] != baseline["input_hash"]
    assert len(payload["assets"]) == len(baseline["assets"]) == 1
    assert all(not item["geometry_included"] for item in payload["quantity_items"] if item.get("support_row_id"))
