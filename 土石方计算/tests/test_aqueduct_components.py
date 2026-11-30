"""Supplemental quantities must stay explicit and never duplicate entities."""
from copy import deepcopy

import pytest

from 土石方计算.services.aqueduct_components import (
    aqueduct_missing_items, aqueduct_quantity_items,
    QUANTITY_SCOPE_CATEGORIES, quantity_rule_items, quantity_rule_missing_items,
    quantity_scope_coverage, quantity_scope_issues,
)
from 土石方计算.services.component_quantities import aggregate_components
from 土石方计算.services.contracts import ConstructionInputError


def asset(*rules):
    return {"asset_id": "a1", "name": "实际渡槽", "station_start": 100., "station_end": 200.,
            "section": {"quantity_rules": list(rules)}}


def rule(cid="r1", **values):
    return {"id": cid, "name": "用户构件", "material": "concrete", "grade": "C30",
            "unit": "m3", **values}


def test_explicit_units_formulas_and_existing_aggregation_contract():
    current = asset(
        rule("tie", length_m=2, width_m=.2, height_m=.2, count=3),
        rule("beam", cross_section_area_m2=.5, length_m=2, count=2),
        rule("membrane", unit="m2", length_m=4, width_m=3, count=2),
        rule("waterstop", unit="m", length_m=4.2, count=9),
        rule("steel", unit="kg", mass_per_unit_kg=8.5, count=4),
        rule("bearing", unit="count", count=4),
    )
    rows = aqueduct_quantity_items(current)
    assert [x["quantity"] for x in rows] == pytest.approx([.24, 2., 24., 37.8, 34., 4.])
    assert all(x["station_start"] == 100 and x["station_end"] == 200 for x in rows)
    assert all(x["geometry_included"] is False for x in rows)
    totals = aggregate_components([{"quantity_items": rows}], [current])
    assert len(totals) == 6
    assert totals[0]["method"] == "explicit_user_quantity_rule"
    assert quantity_rule_missing_items(current) == []


def test_explicit_total_is_not_multiplied_again_and_per_unit_is():
    rows = quantity_rule_items(asset(rule("total", quantity=12, count=7),
                                     rule("per", quantity_per_unit=12, count=7)))
    assert [x["quantity"] for x in rows] == [12, 84]


def test_scope_and_user_snapshot_are_preserved_without_hydraulic_inference():
    spec = rule(unit="m", length_m=5, count=2, station=150,
                source_ids=["TZK_TUNNEL"], source_handles=["F567"])
    current = asset(spec)
    current["section"].update(inner_width=1000, inner_height=1000)
    rows = quantity_rule_items(current)
    assert rows[0]["station_start"] == rows[0]["station_end"] == 150
    assert rows[0]["quantity"] == 10
    assert rows[0]["source_handles"] == ["F567"]
    spec["length_m"] = 50
    assert rows[0]["input_snapshot"]["length_m"] == 5


@pytest.mark.parametrize("changes,match", [
    ({"length_m": None, "width_m": 2, "height_m": 2}, "length_m"),
    ({"quantity": float("nan")}, "有限"),
    ({"quantity": True}, "有效"),
    ({"quantity": -1}, "非负"),
    ({"quantity": 3, "count": 1.5}, "整数"),
    ({"quantity": 2, "quantity_per_unit": 2}, "同时"),
    ({"quantity": 2, "station_start": 90, "station_end": 120}, "超出"),
    ({"quantity": 2, "station_start": 120}, "同时"),
    ({"quantity": 2, "station": 150, "station_start": 140, "station_end": 160}, "同时"),
    ({"unit": "count"}, "明确 count"),
    ({"quantity": 2, "status": "pending"}, "待补充"),
])
def test_incomplete_or_ambiguous_rules_never_become_formal_zero(changes, match):
    current = asset(rule(**changes))
    assert aqueduct_missing_items(current)
    with pytest.raises(ConstructionInputError, match=match):
        quantity_rule_items(current)


def test_entity_component_and_main_body_cannot_be_added_a_second_time():
    current = asset(rule("support", quantity=2))
    current["section"]["discrete_components"] = [{"component_id": "support"}]
    with pytest.raises(ConstructionInputError, match="重复计量"):
        quantity_rule_items(current)
    for cid in ("concrete", "bedding", "aqueduct_body"):
        with pytest.raises(ConstructionInputError, match="重复计量"):
            quantity_rule_items(asset(rule(cid, quantity=2)))
    with pytest.raises(ConstructionInputError, match="重复计量"):
        quantity_rule_items(asset(rule(quantity=2, entity_component_id="support")))


def test_duplicate_rules_disabled_rules_and_empty_scope_remain_reviewable():
    duplicated = asset(rule(quantity=2), rule(quantity=3))
    with pytest.raises(ConstructionInputError, match="编号重复"):
        quantity_rule_items(duplicated)
    disabled = asset(rule(quantity=2, enabled=False))
    assert quantity_rule_items(disabled) == []
    assert "未纳入" in aqueduct_missing_items(disabled)[0]
    assert quantity_rule_items(asset()) == []
    invalid = deepcopy(asset())
    invalid["section"]["quantity_rules"] = {}
    assert quantity_rule_missing_items(invalid)


def scope_asset(kind="aqueduct", **section):
    current = asset()
    current.update(kind=kind, section_type="aqueduct_rectangular" if kind == "aqueduct" else "arch_tunnel")
    current["section"].update(section)
    return current


def test_one_declared_component_cannot_claim_full_aqueduct_scope():
    current = scope_asset(discrete_components=[{"component_id": "tie", "scope_category": "tie_rod"}])
    no_result = quantity_scope_coverage(current, [])
    assert set(no_result["missing"]) == set(QUANTITY_SCOPE_CATEGORIES["aqueduct"])
    rows = [{"asset_id": "a1", "component_id": "tie", "quantity": 2., "unit": "m3"}]
    calculated = quantity_scope_coverage(current, rows)
    assert calculated["included"] == ["tie_rod"]
    assert set(calculated["missing"]) == {"support", "pier", "foundation", "joint_waterstop"}


def test_scope_only_explicit_nonapplicability_can_resolve_zero_or_absent_categories():
    keys = list(QUANTITY_SCOPE_CATEGORIES["tunnel"])
    current = scope_asset("tunnel", quantity_rules=[rule("drain", unit="count", count=2,
                                                           scope_category="drainage")],
                          quantity_scope_not_applicable=[key for key in keys if key != "drainage"])
    rows = quantity_rule_items(current)
    assert quantity_scope_issues(current, rows) == []
    rows[0]["quantity"] = 0
    assert quantity_scope_coverage(current, rows)["missing"] == ["drainage"]
    current["section"]["quantity_scope_not_applicable"].append("unknown")
    assert any(x["code"] == "quantity_scope_invalid_exclusion" for x in quantity_scope_issues(current, rows))


def test_actual_item_and_excluded_category_conflict_stays_visible():
    current = scope_asset(quantity_scope_not_applicable=list(QUANTITY_SCOPE_CATEGORIES["aqueduct"]))
    rows = [{"asset_id": "a1", "component_id": "tie", "scope_category": "tie_rod", "quantity": 1}]
    assert any(x["code"] == "quantity_scope_exclusion_conflict" for x in quantity_scope_issues(current, rows))


def test_source_parameters_must_be_resolved_even_when_quantities_exist():
    current = scope_asset(discrete_components=[{"component_id": "tie", "name": "拉杆", "scope_category": "tie_rod",
                                               "source_fields": {"approved_spacing": None}}],
                          quantity_scope_not_applicable=["support", "pier", "foundation", "joint_waterstop"])
    current["source_fields"] = {"source_design": {"status": "pending"}}
    rows = [{"asset_id": "a1", "component_id": "tie", "quantity": 1}]
    audit = quantity_scope_coverage(current, rows)
    assert audit["missing"] == ["tie_rod"]
    assert sum(x["code"] == "quantity_scope_unresolved_source" for x in audit["issues"]) == 2
    current["section"]["discrete_components"][0]["source_fields"]["approved_spacing"] = 0
    current["source_fields"]["source_design"] = {"status": "confirmed"}
    assert quantity_scope_issues(current, rows) == []


def test_generated_pit_keeps_parent_component_and_parent_asset_for_scope():
    current = scope_asset(discrete_components=[{"component_id": "footing", "scope_category": "foundation"}],
                          quantity_scope_not_applicable=["tie_rod", "support", "pier", "joint_waterstop"])
    rows = [{"asset_id": "a1__pit", "parent_asset_id": "a1", "component_id": "concrete",
             "parent_component_id": "footing", "quantity": 8.}]
    assert quantity_scope_issues(current, rows) == []
    rows[0]["parent_asset_id"] = "other_route_asset"
    assert quantity_scope_coverage(current, rows)["missing"] == ["foundation"]


def test_resolved_source_missing_history_does_not_override_current_values():
    current = scope_asset(quantity_scope_not_applicable=list(QUANTITY_SCOPE_CATEGORIES["aqueduct"]),
                          base_thickness=.3, shotcrete_thickness=0.)
    current["source_missing_fields"] = ["section.base_thickness", "section.shotcrete_thickness"]
    assert quantity_scope_issues(current, []) == []
    current["section"]["base_thickness"] = None
    issues = quantity_scope_issues(current, [])
    assert len(issues) == 1
    assert issues[0]["field"] == "section.base_thickness"
