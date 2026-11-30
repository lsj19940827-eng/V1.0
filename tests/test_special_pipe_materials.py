"""Material-length overlays retain actual soil sections and avoid double count."""
from copy import deepcopy
import json
import math

import pytest

from test_default_section_schemes import source, apply
from test_section_workbench_trenchless_scope import terrain, pipe, network, FIXED
from 土石方计算.services.section_scheme_catalog import load_section_schemes
from 土石方计算.services.special_pipe_materials import (
    KEY, SCHEMA, apply_length_materials, list_special_material_groups,
    set_special_material_mode, summarize_station_material_rows,
    validate_special_pipe_materials, build_special_material_baseline_inputs,
    apply_special_material_quantities,
    invalid_special_material_groups, archive_invalid_material_groups, validate_length_material_rows,
)
from 土石方计算.services.workbench_calculator import calculate_workbench


def road(length=10.):
    return {"scheme_id": "tzk_pipe_d", "length_m": length, "overrides": {
        f"construction.encasement.{side}_thickness": .3 for side in ("side", "bottom", "top")}}


def selected(identifier):
    return next(s for s in load_section_schemes() if s["scheme_id"] == identifier)


def group(value):
    rows = list_special_material_groups(value)
    assert len(rows) == 1
    return rows[0]


def quantity(payload, component):
    return math.fsum(item["quantity"] for item in payload["quantity_items"]
                     if item["component_id"] == component)


def base(value=None):
    return calculate_workbench(terrain(), value or source(), accuracy=FIXED)[1]


def test_length_application_does_not_edit_soil_source_and_new_groups_prefer_length():
    value = source()
    before = deepcopy(value["networks"][0]["assets"])
    g = group(value)
    assert g["mode"] == "length" and not g["configured"] and not g["errors"]
    updated = apply_length_materials(value, g["group_id"], [road()])
    assert KEY not in value
    assert updated["networks"][0]["assets"] == before
    assert group(updated)["group_id"] == g["group_id"]
    assert group(updated)["special_length_m"] == 10.
    assert validate_special_pipe_materials(updated)["valid"]
    assert json.loads(json.dumps(updated[KEY], ensure_ascii=False))["schema"] == SCHEMA


@pytest.mark.parametrize("length", [-1., 0., 50.001, float("nan"), True])
def test_invalid_or_excess_length_is_rejected_atomically(length):
    value = source()
    with pytest.raises(ValueError):
        apply_length_materials(value, group(value)["group_id"], [road(length)])
    assert KEY not in value


def test_paddy_requires_real_replacement_geometry_and_preserves_both_materials():
    value = source()
    row = {"scheme_id": "tzk_pipe_paddy", "length_m": 5., "overrides": {
        "construction.pipe_seat.base_thickness": .25, "construction.pipe_seat.extension": .2}}
    with pytest.raises(ValueError, match="换填|foundation_replacement"):
        apply_length_materials(value, group(value)["group_id"], [row])
    row["overrides"].update({"construction.foundation_replacement_width": 3.,
                             "construction.foundation_replacement.side_slope": .5})
    updated = apply_length_materials(value, group(value)["group_id"], [row])
    original = base(value)
    result = apply_special_material_quantities(updated, original)
    assert quantity(result, "foundation_replacement") == pytest.approx((3.+2.4)/2*.6*5)
    assert result["component__foundation_replacement_volume"] == quantity(result, "foundation_replacement")
    assert quantity(result, "pipe_seat") > 0.
    assert result["component__pipe_seat_volume"] == quantity(result, "pipe_seat")
    assert quantity(result, "bedding") == pytest.approx(quantity(original, "bedding")*.9)
    assert result["backfill_volume"] == original["backfill_volume"]
    assert result["embankment_volume"] == original["embankment_volume"]
    assert result["sections"] == original["sections"]
    assert result["segments"] == original["segments"]
    assert quantity(result, "pipe_wall_1") == quantity(original, "pipe_wall_1")


@pytest.mark.parametrize("length", [0., 10., 50.])
def test_zero_partial_and_full_material_replacement_keep_soil_and_pipe_unchanged(length):
    value = source()
    original = base(value)
    copied = deepcopy(original)
    updated = apply_length_materials(value, group(value)["group_id"], [road(length)] if length else [])
    result = apply_special_material_quantities(updated, original)
    assert original == copied
    assert result["sections"] == original["sections"]
    assert result["segments"] == original["segments"]
    for name in ("excavation_volume", "backfill_volume", "embankment_volume", "total_fill_volume"):
        assert result[name] == original[name]
    assert quantity(result, "bedding") == pytest.approx(quantity(original, "bedding")*(50.-length)/50.)
    assert quantity(result, "pipe_wall_1") == quantity(original, "pipe_wall_1")
    assert quantity(result, "pipe_encasement") >= 0.
    assert result["component__pipe_encasement_volume"] == quantity(result, "pipe_encasement")
    assert result[KEY]["length_mode_active"] is True
    for row in result["special_pipe_material_items"]:
        assert row["station_start"] is None and row["station_end"] is None
    assert result["all_concrete_volume"] == pytest.approx(sum(item["quantity"] for item in
        result["quantity_items"] if item["unit"] == "m3" and item.get("material") == "concrete"))


def test_old_station_configuration_converts_to_length_without_losing_soil_bindings():
    original = apply(source(), 20., 30., selected("tzk_pipe_d"), overrides=road()["overrides"])
    before = deepcopy(original["networks"][0]["assets"])
    g = group(original)
    assert g["mode"] == "station" and g["available_length_m"] == 50.
    assert len(summarize_station_material_rows(original, g["group_id"])) == 1
    updated = set_special_material_mode(original, g["group_id"], "length")
    assert updated["networks"][0]["assets"] == before
    assert group(updated)["special_length_m"] == 10.
    reference_inputs, changed = build_special_material_baseline_inputs(updated)
    assert changed and KEY not in reference_inputs
    assert updated["networks"][0]["assets"] == before
    reference = base(reference_inputs)
    actual_soil = base(original)
    with pytest.raises(ValueError, match="参照"):
        apply_special_material_quantities(updated, actual_soil)
    result = apply_special_material_quantities(updated, actual_soil, reference)
    assert result["sections"] == actual_soil["sections"]
    assert result["segments"] == actual_soil["segments"]
    assert result["excavation_volume"] == actual_soil["excavation_volume"]
    assert result["backfill_volume"] == actual_soil["backfill_volume"]
    assert quantity(result, "bedding") == pytest.approx(quantity(reference, "bedding")*.8)
    # Old special material is replaced, not added for a second time.
    special_added = sum(item["quantity"] for item in result["special_pipe_material_items"]
        if item["component_id"] == "pipe_encasement")
    assert quantity(result, "pipe_encasement") == special_added
    station = set_special_material_mode(updated, g["group_id"], "station")
    returned = apply_special_material_quantities(station, actual_soil)
    assert returned["quantity_items"] == actual_soil["quantity_items"]
    assert not returned[KEY]["length_mode_active"]
    assert station[KEY]["groups"][g["group_id"]]["rows"]


def test_clear_length_rows_recovers_general_materials_but_retains_old_special_soil():
    original = apply(source(), 20., 30., selected("tzk_pipe_d"), overrides=road()["overrides"])
    g = group(original)
    updated = apply_length_materials(original, g["group_id"], [])
    reference_inputs, changed = build_special_material_baseline_inputs(updated)
    assert changed
    soil, reference = base(original), base(reference_inputs)
    result = apply_special_material_quantities(updated, soil, reference)
    assert result["sections"] == soil["sections"]
    assert quantity(result, "pipe_encasement") == 0.
    assert quantity(result, "bedding") == quantity(reference, "bedding")


def test_groups_exclude_nontrench_and_do_not_merge_specs_or_other_objects():
    a, b, c = pipe("a", 0., 10.), pipe("a", 10., 20.), pipe("c", 20., 30.)
    b["section"]["inner_diameter"] = 1.2
    b["section"].update(outer_diameter=1.4)
    c["construction"]["installation_mode"] = "hdd"
    a["design_profile"]["elements"][0]["slope"] = 1.
    value = {"networks": [network([a, b, c], 30.)]}
    groups = list_special_material_groups(value)
    assert len(groups) == 2
    assert sorted(row["available_length_m"] for row in groups) == pytest.approx([10., 10*math.sqrt(2)])
    edited = apply_length_materials(value, groups[0]["group_id"], [road(3.)])
    assert [g["configured"] for g in list_special_material_groups(edited)] == [True, False]


def test_orphan_configuration_and_tampered_snapshot_are_not_silently_dropped():
    value = source()
    updated = apply_length_materials(value, group(value)["group_id"], [road()])
    bad = deepcopy(updated)
    bad["networks"][0]["assets"][0]["section"].update(outer_diameter=1.4, inner_diameter=1.2)
    assert not validate_special_pipe_materials(bad)["valid"]
    with pytest.raises(ValueError, match="规格组|规格"):
        validate_special_pipe_materials(bad, raise_on_error=True)
    bad = deepcopy(updated)
    saved = next(iter(bad[KEY]["groups"].values()))
    saved["rows"][0]["scheme_snapshot"]["title"] = "被篡改"
    assert not validate_special_pipe_materials(bad)["valid"]
    assert validate_special_pipe_materials({**value, KEY: {"schema": "unknown"}})["valid"] is False


def test_material_row_cannot_change_pipe_dimensions_or_use_variant_specific_materials():
    value = source()
    row = road()
    row["overrides"]["section.outer_diameter"] = 2.
    with pytest.raises(ValueError, match="管径|管材"):
        apply_length_materials(value, group(value)["group_id"], [row])
    scheme = deepcopy(selected("tzk_pipe_hillside"))
    scheme["terrain_variants"]["mixed"]["fields"]["construction.pipe_seat.support_angle"] = 90.
    with pytest.raises(ValueError, match="地形|连续"):
        apply_length_materials(value, group(value)["group_id"], [
            {"scheme_id": scheme["scheme_id"], "scheme_snapshot": scheme, "length_m": 2.}])


@pytest.mark.parametrize("diameter", [.7, 1.])
def test_hillside_percentage_uses_common_seat_and_keeps_positioned_earthwork(diameter):
    from 土石方计算.services.pipe_dimensions import mark_imported_pipe_diameter

    value = source()
    if diameter == .7:
        asset = value["networks"][0]["assets"][0]
        asset["section"].update(inner_diameter=diameter, outer_diameter=diameter)
        asset["section"].pop("wall_thickness")
        mark_imported_pipe_diameter(asset, diameter=diameter)
    chosen = group(value)
    updates = apply_length_materials(value, chosen["group_id"], [
        {"scheme_id": "tzk_pipe_a", "object_percent": 5., "percent_basis": "whole_pipe",
         "overrides": {"construction.pipe_seat.base_thickness": .2, "construction.pipe_seat.extension": .15}},
        {"scheme_id": "tzk_pipe_hillside", "object_percent": 10., "percent_basis": "whole_pipe",
         "overrides": {"construction.pipe_seat.base_thickness": .2, "construction.pipe_seat.extension": .15}},
    ])
    current = base(updates)
    original = base(value)
    assert current["sections"] == original["sections"]
    first, hillside = current["special_pipe_materials"]["rows"]
    assert first["length_m"] == 2.5
    assert hillside["scheme_id"] == "tzk_pipe_hillside" and hillside["length_m"] == 5.
    seat, = [item for item in hillside["components"] if item["component_id"] == "pipe_seat"]
    assert seat["quantity"] > 0 and seat["grade"] == "C20F50"


def test_quantity_overlay_is_idempotent_and_new_lengths_do_not_reapply_old_deductions():
    value = source()
    original = base(value)
    identifier = group(value)["group_id"]
    updated = apply_length_materials(value, identifier, [road(10.)])
    before = deepcopy(updated["networks"][0]["assets"])
    first = apply_special_material_quantities(updated, original)
    assert apply_special_material_quantities(updated, first) == first
    changed = apply_length_materials(updated, identifier, [road(20.)])
    reapplied = apply_special_material_quantities(changed, first)
    direct = apply_special_material_quantities(changed, original)
    assert reapplied == direct
    assert quantity(reapplied, "bedding") == pytest.approx(quantity(original, "bedding")*.6)
    assert updated["networks"][0]["assets"] == before


def test_siphon_keeps_its_own_special_construction_family():
    value = source()
    value["networks"][0]["assets"][0].update(kind="siphon", section_type="circular_siphon")
    from 土石方计算.services.special_pipe_materials import special_material_schemes
    choices = special_material_schemes(group(value))
    assert any(s["scheme_id"] == "tzk_siphon_d" for s in choices)
    assert not any(s["scheme_id"].startswith("tzk_pipe_") for s in choices)


def test_station_only_payload_can_later_receive_length_configuration():
    value = source()
    identifier = group(value)["group_id"]
    station = set_special_material_mode(value, identifier, "station")
    original = base(value)
    saved = apply_special_material_quantities(station, original)
    changed = apply_length_materials(station, identifier, [road(10.)])
    result = apply_special_material_quantities(changed, saved)
    assert result == apply_special_material_quantities(changed, original)


def test_length_choices_exclude_discrete_anchor_blocks_and_other_pipe_family():
    from 土石方计算.services.special_pipe_materials import special_material_schemes
    value = source()
    choices = special_material_schemes(group(value))
    assert any(s["scheme_id"] == "tzk_pipe_d" for s in choices)
    assert not any("镇墩" in s["title"] or "anchor" in s["scheme_id"].lower() for s in choices)
    assert not any(s["scheme_id"].startswith("tzk_siphon_") for s in choices)
    with pytest.raises(ValueError, match="地形|连续"):
        apply_length_materials(value, group(value)["group_id"], [{"scheme_id": "tzk_bridge_a", "length_m": 3.}])


def test_group_listing_keeps_visible_missing_parameter_groups_and_isolates_unrelated_errors():
    good, unfinished = pipe("good", 0., 20.), pipe("unfinished", 20., 50.)
    unfinished["section"].pop("outer_diameter")
    unfinished["section"].pop("wall_thickness")
    value = {"networks": [network([good, unfinished])]}
    groups = list_special_material_groups(value)
    assert len(groups) == 2
    complete = next(g for g in groups if g["asset_id"] == "good")
    pending = next(g for g in groups if g["asset_id"] == "unfinished")
    assert not complete["errors"]
    assert pending["errors"]
    updated = apply_length_materials(value, complete["group_id"], [road(3.)])
    assert updated[KEY]["groups"][complete["group_id"]]["mode"] == "length"
    with pytest.raises(ValueError):
        apply_length_materials(value, pending["group_id"], [road(3.)])


def test_changed_specification_can_be_explicitly_archived_and_reapplied_without_losing_soil():
    value = source()
    identifier = group(value)["group_id"]
    configured = apply_length_materials(value, identifier, [road(10.)])
    configured["networks"][0]["assets"][0]["section"].update(inner_diameter=1.2, outer_diameter=1.4)
    before = deepcopy(configured["networks"][0]["assets"])
    original_record = deepcopy(configured[KEY]["groups"][identifier])
    assert not validate_special_pipe_materials(configured)["valid"]
    stale = invalid_special_material_groups(configured, "route", "pipe")
    assert [item["group_id"] for item in stale] == [identifier]
    assert stale[0]["configuration"] == original_record
    recovered = archive_invalid_material_groups(configured, "route", "pipe")
    assert recovered["networks"][0]["assets"] == before
    assert configured[KEY]["groups"][identifier] == original_record
    assert identifier not in recovered[KEY]["groups"]
    archived = recovered[KEY]["archived_groups"][0]
    assert archived["old_group_id"] == identifier and archived["configuration"] == original_record
    assert archived["reason"]
    assert validate_special_pipe_materials(recovered)["valid"]
    renewed = apply_length_materials(recovered, group(recovered)["group_id"], [road(8.)])
    assert validate_special_pipe_materials(renewed)["valid"]
    assert renewed[KEY]["archived_groups"] == recovered[KEY]["archived_groups"]
    assert renewed["networks"][0]["assets"] == before


@pytest.mark.parametrize("mode,rows", [("length", []), ("station", [])])
def test_archiving_stale_empty_or_station_configuration_is_root_scoped(mode, rows):
    a, b = pipe("a", 0., 20.), pipe("b", 20., 50.)
    value = {"networks": [network([a, b])]}
    groups = list_special_material_groups(value)
    first, second = [next(g for g in groups if g["asset_id"] == name) for name in ("a", "b")]
    updated = apply_length_materials(value, first["group_id"], rows)
    updated = set_special_material_mode(updated, first["group_id"], mode)
    updated = apply_length_materials(updated, second["group_id"], [road(4.)])
    other = deepcopy(updated[KEY]["groups"][second["group_id"]])
    updated["networks"][0]["assets"][0]["section"].update(inner_diameter=1.2, outer_diameter=1.4)
    assert not invalid_special_material_groups(updated, "route", "b")
    untouched = archive_invalid_material_groups(updated, "route", "b")
    assert untouched[KEY] == updated[KEY]
    recovered = archive_invalid_material_groups(updated, "route", "a")
    assert recovered[KEY]["groups"][second["group_id"]] == other
    assert first["group_id"] not in recovered[KEY]["groups"]
    assert recovered[KEY]["archived_groups"][0]["configuration"]["mode"] == mode
    assert validate_special_pipe_materials(recovered)["valid"]


def test_lightweight_draft_validation_uses_group_snapshot_without_mutating_it():
    current = group(source())
    original = deepcopy(current)
    values = validate_length_material_rows(current, [road(5.)])
    assert values[0]["length_m"] == 5. and values[0]["scheme_snapshot"]
    assert current == original
    with pytest.raises(ValueError):
        validate_length_material_rows(current, [road(51.)])
