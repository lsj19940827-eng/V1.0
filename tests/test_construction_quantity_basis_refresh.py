"""Quantity captions describe current controls without rewriting parameter history."""
from copy import deepcopy
import json

import pytest

from 土石方计算.services.construction_defaults import refresh_quantity_basis
from 土石方计算.services.workbench_calculator import calculate_workbench
from test_fixed_spacing_sections import terrain
from test_section_workbench_ui import inputs as geometry_inputs


def pipe(identifier, depth, *, kind="pipe", mode="cover_depth", installation="buried", enabled=True):
    return {"asset_id": identifier, "name": identifier, "kind": kind, "source_type": "有压管道",
        "section_type": "circular_culvert", "enabled": enabled,
        "construction": {"cover_depth": depth, "burial_mode": mode, "installation_mode": installation}}


def inputs(*assets):
    return {"networks": [{"assets": list(assets)}],
        "quantity_basis": {"design_elevation_source": "explicit_source", "construction_parameters": "user_confirmed",
            "label": "水面线设计高程＋施工参数假定（管顶覆土2.5m）", "other_basis": {"keep": True}},
        "construction_assumptions": [{"field": "construction.cover_depth", "value": 2.5,
                                     "reason": "导入时假定，保留历史"}]}


def test_uniform_current_cover_refresh_preserves_parameters_history_and_other_basis_fields():
    value = inputs(pipe("A", 2.))
    before = deepcopy(value)
    returned = refresh_quantity_basis(value)
    assert returned["pipe_cover_depth_m"] == 2.
    assert returned["label"].endswith("（覆土控制区段管顶覆土2m）")
    assert "2.5" not in returned["label"]
    assert returned["other_basis"] == {"keep": True}
    assert returned["construction_parameters"] == "user_confirmed"
    assert returned["design_elevation_source"] == "explicit_source"
    assert value["construction_assumptions"] == before["construction_assumptions"]
    assert value["networks"] == before["networks"]
    returned["other_basis"]["keep"] = False
    assert value["quantity_basis"]["other_basis"]["keep"] is True


def test_mixed_current_cover_and_later_exclusion_remove_stale_depth_metadata():
    value = inputs(pipe("A", 2.), pipe("B", 3., kind="siphon"))
    refresh_quantity_basis(value)
    assert value["quantity_basis"]["pipe_cover_depth_m"] is None
    assert value["quantity_basis"]["pipe_cover_depths_m"] == [2., 3.]
    assert value["quantity_basis"]["label"].endswith("（覆土控制区段管顶覆土按各对象参数）")
    value["networks"][0]["assets"][-1]["enabled"] = False
    refresh_quantity_basis(value)
    assert value["quantity_basis"]["pipe_cover_depth_m"] == 2.
    assert "pipe_cover_depths_m" not in value["quantity_basis"]
    assert value["quantity_basis"]["label"].count("覆土控制区段") == 1


def test_retained_depths_on_actual_axes_exposed_disabled_jacking_or_culverts_are_not_controls():
    value = inputs(pipe("active", 2.), pipe("actual", 2.5, mode="actual_axis"),
        pipe("exposed", 4., installation="exposed"), pipe("disabled", 8., enabled=False))
    jacking = pipe("jacking", 6.)
    jacking["source_type"] = "顶管"
    value["networks"][0]["assets"].append(jacking)
    culvert = pipe("culvert", 2.5, kind="culvert")
    culvert["source_type"] = "明渠-圆形"
    value["networks"][0]["assets"].append(culvert)
    refresh_quantity_basis(value)
    assert value["quantity_basis"]["pipe_cover_depth_m"] == 2.
    value["networks"][0]["assets"][0]["enabled"] = False
    refresh_quantity_basis(value)
    assert value["quantity_basis"]["pipe_cover_depth_m"] is None
    assert "覆土" not in value["quantity_basis"]["label"]


def test_segment_cover_controls_and_missing_depths_are_read_without_filling_defaults():
    asset = pipe("segmented", 2.5)
    asset["construction"]["cover_segments"] = [{"cover_depth": 2.}, {"cover_depth": 3.}]
    value = inputs(asset, pipe("missing", None), pipe("invalid", "invalid"))
    before = deepcopy(value["networks"])
    refresh_quantity_basis(value)
    assert value["quantity_basis"]["pipe_cover_depths_m"] == [2., 3.]
    assert value["networks"] == before


@pytest.mark.parametrize("existing_basis", [False, True])
def test_formal_calculation_refreshes_only_its_copy_before_input_hash_and_output(existing_basis):
    value = geometry_inputs(pipe=True)
    asset = value["networks"][0]["assets"][0]
    asset["construction"].update(burial_mode="cover_depth", cover_depth=2.)
    for element in asset["design_profile"]["elements"]:
        element["z_start"] = 7.
    if existing_basis:
        value["quantity_basis"] = inputs()["quantity_basis"]
        value["construction_assumptions"] = inputs()["construction_assumptions"]
    before = deepcopy(value)
    source_snapshot = json.dumps(value, ensure_ascii=False, sort_keys=True,
                                 default=lambda item: item.to_dict())
    _, payload = calculate_workbench(terrain(), value, accuracy={"profile_step": 10.})
    assert payload["status"] == "READY"
    assert json.dumps(value, ensure_ascii=False, sort_keys=True,
                      default=lambda item: item.to_dict()) == source_snapshot
    if existing_basis:
        basis = payload["quantity_basis"]
        assert basis["pipe_cover_depth_m"] == 2.
        assert basis == payload["inputs"]["quantity_basis"] == payload["inputs"]["workbench"]["quantity_basis"]
        assert "覆土控制区段管顶覆土2m" in basis["label"]
        assert payload["inputs"]["workbench"]["construction_assumptions"] == before["construction_assumptions"]
    else:
        for basis in (payload.get("quantity_basis") or {},
                      payload["inputs"]["workbench"].get("quantity_basis") or {}):
            assert "pipe_cover_depth_m" not in basis and "label" not in basis
