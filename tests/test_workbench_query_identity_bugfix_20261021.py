"""Single-station views keep formal identities while isolating unrelated drafts."""
from copy import deepcopy
import json

import pytest

from test_fixed_spacing_sections import source, terrain
from 土石方计算.services.network_project import serialize_network
from 土石方计算.services.workbench_calculator import calculate_workbench, query_workbench_section


def routes(second_identity=None):
    first, second = source(10.), source(10.)
    first["route_id"] = "first"
    second.update({"route_id": "second"} if second_identity is None else second_identity)
    second["assets"][0]["section"]["inner_width"] = 4.
    return {"networks": [first, second]}


def frozen(value):
    return json.dumps({**value, "networks": [serialize_network(n) for n in value["networks"]]},
                      ensure_ascii=False, sort_keys=True)


@pytest.mark.parametrize("identity,expected_route", [
    ({"route_id": "second", "network_id": "ignored-network", "name": "ignored-name"}, "second"),
    ({"network_id": "network-second", "name": "ignored-name"}, "network-second"),
    ({"name": "named-second"}, "named-second"),
    ({}, "route-2"),
])
def test_qualified_query_isolates_other_drafts_and_preserves_original_route_identity(identity, expected_route):
    value = routes(identity)
    value["networks"][0]["assets"][0]["profile_points"] = []
    before = frozen(value)
    queried = query_workbench_section(terrain(), value, expected_route+"::a", 5.)
    assert queried["route_id"] == expected_route
    assert queried["asset_id"] == expected_route+"::a"
    assert queried["roles"]["excavation"]["area"] == pytest.approx(13.34)
    assert frozen(value) == before


def test_unqualified_duplicate_identity_is_rejected_even_when_other_route_is_incomplete():
    value = routes()
    value["networks"][0]["assets"][0]["profile_points"] = []
    with pytest.raises(ValueError, match="身份不存在或存在歧义"):
        query_workbench_section(terrain(), value, "a", 5.)


def test_view_is_independent_but_formal_calculation_still_requires_every_objects_inputs():
    value = routes()
    del value["networks"][0]["assets"][0]["construction"]["working_space_left"]
    assert query_workbench_section(terrain(), value, "second::a", 5.)["view_only"] is True
    with pytest.raises(ValueError, match="working_space_left"):
        calculate_workbench(terrain(), value)


def test_query_identity_and_area_match_saved_formal_section(tmp_path):
    value = routes()
    _, payload = calculate_workbench(terrain(), value, accuracy={"profile_step": 5.})
    path = tmp_path / "formal_sections.json"
    path.write_text(json.dumps(payload, ensure_ascii=False, allow_nan=False), encoding="utf-8")
    saved = json.loads(path.read_text(encoding="utf-8"))
    formal = next(s for s in saved["sections"] if s["asset_id"] == "second::a" and s["station"] == 5.)
    queried = query_workbench_section(terrain(), value, "second::a", 5.)
    for key in ("route_id", "asset_id", "station", "side", "center_xy", "tangent", "design_elevation"):
        assert queried[key] == formal[key]
    for role in ("excavation", "backfill", "embankment", "concrete", "bedding"):
        assert queried["roles"][role]["area"] == pytest.approx(formal["roles"][role]["area"])


@pytest.mark.parametrize("side,part", [("left", "left"), ("right", "right")])
def test_qualified_root_selects_the_actual_part_at_a_shared_boundary(side, part):
    value = routes()
    for network in value["networks"]:
        original = network["assets"][0]
        left, right = deepcopy(original), deepcopy(original)
        left.update(asset_id="left", section_scheme_root_asset_id="root", station_end=5.)
        right.update(asset_id="right", section_scheme_root_asset_id="root", station_start=5.)
        right["section"]["inner_width"] += 1.
        network["assets"] = [left, right]
    value["networks"][0]["assets"][0]["profile_points"] = []
    queried = query_workbench_section(terrain(), value, "second::root", 5., side=side)
    assert queried["asset_id"] == "second::"+part
    assert queried["route_id"] == "second" and queried["side"] == side
    expected = 13.34 if side == "left" else 15.64
    assert queried["roles"]["excavation"]["area"] == pytest.approx(expected)


def test_excluded_duplicate_does_not_rename_the_remaining_formal_object():
    value = routes()
    value["networks"][0]["assets"][0]["enabled"] = False
    queried = query_workbench_section(terrain(), value, "second::a", 5.)
    assert queried["asset_id"] == "a"
    assert queried["route_id"] == "second"


@pytest.mark.parametrize("name,expected_route", [(None, "route-2"), ("named-second", "named-second")])
def test_anonymous_source_binding_survives_preserved_formal_route_name(name, expected_route):
    from test_default_section_schemes import source as pipe_source
    from 土石方计算.services.default_section_schemes import ensure_default_section_schemes
    from 土石方计算.services.section_scheme_bindings import validate_section_scheme_bindings
    first = pipe_source()["networks"][0]
    first.update(route_id="first", network_id="first")
    second = pipe_source()["networks"][0]
    second.pop("route_id", None)
    second.pop("network_id", None)
    if name is not None:
        second["name"] = name
    value, report = ensure_default_section_schemes({"networks": [first, second]})
    assert report["applied_count"] == 2 and not report["errors"]
    assert value["networks"][1]["assets"][0]["section_scheme_binding"]["route_id"] == ""
    assert validate_section_scheme_bindings(value)["valid"]
    before = frozen(value)
    _, payload = calculate_workbench(terrain(), value, accuracy={"profile_step": 20.})
    queried = query_workbench_section(terrain(), value, expected_route+"::pipe", 20.)
    formal = next(s for s in payload["sections"]
                  if s["asset_id"] == expected_route+"::pipe" and s["station"] == 20.)
    assert queried["route_id"] == expected_route
    assert queried["asset_id"] == formal["asset_id"]
    for role in ("excavation", "backfill", "bedding", "concrete"):
        assert queried["roles"][role]["area"] == pytest.approx(formal["roles"][role]["area"])
    assert frozen(value) == before
