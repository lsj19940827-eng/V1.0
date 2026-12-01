"""Batch edits respect stationed drawing constraints and saved length-row slope overrides."""
from copy import deepcopy
import math

import pytest

from app_渠系计算前端.earthwork.pipe_batch_parameters import PipeBatchParametersDialog
from app_渠系计算前端.earthwork.pipe_special_segments import PipeSpecialSegmentsWidget
from app_渠系计算前端.earthwork.workbench_panel import serialize_inputs
from test_pipe_replacement_workflow import app, dn700
from test_section_workbench_trenchless_scope import FIXED, mixed_inputs, pipe, terrain
from test_special_pipe_materials import group, quantity, road, selected
from 土石方计算.services.construction_rules import effective_construction
from 土石方计算.services.default_section_schemes import ensure_default_section_schemes, restore_default_section_range
from 土石方计算.services.pipe_batch_parameters import (
    apply_pipe_batch_parameters, has_fixed_excavation_slopes, length_material_batch_overrides, pipe_batch_field_values,
)
from 土石方计算.services.pipe_special_segments import save_pipe_segment
from 土石方计算.services.section_geometry import add_foundation_materials, construction_on_ground, section_structure
from 土石方计算.services.section_scheme_bindings import validate_section_scheme_bindings
from 土石方计算.services.special_pipe_materials import KEY, draft_special_material_fields, list_special_material_groups
from 土石方计算.services.workbench_calculator import calculate_workbench


def _special_c(mode, overrides=None):
    source = dn700()
    spec = group(source)
    key = (spec["route_id"], spec["asset_id"])
    scope = {"start": 5., "end": 15.} if mode == "station" else {"quantity": 10.}
    configured = save_pipe_segment(source, spec["group_id"], mode=mode, scheme=selected("tzk_pipe_c"),
                                   overrides=overrides or {}, **scope)
    value, report = ensure_default_section_schemes(configured)
    assert not report["errors"]
    return value, key


def test_batch_rejects_incompatible_stationed_slope_before_commit_and_preserves_inputs():
    value, key = _special_c("station")
    original = serialize_inputs(value)
    with pytest.raises(ValueError, match="K0[+]005～K0[+]015.*请核定石渣换填收坡"):
        apply_pipe_batch_parameters(value, [key], {"excavation_slope_left": 1.0})
    assert serialize_inputs(value) == original
    assert validate_section_scheme_bindings(value)["valid"]

    updated = apply_pipe_batch_parameters(value, [key], {"excavation_slope_left": .8, "excavation_slope_right": .8})
    assert validate_section_scheme_bindings(updated)["valid"]
    assert calculate_workbench(terrain(), updated, accuracy=FIXED)[1]["excavation_volume"] > 0


def test_unselected_positioned_scheme_does_not_block_other_pipe():
    value, key = _special_c("station")
    parts = value["networks"][0]["assets"]
    special = next(part for part in parts if part["station_start"] == 5.)
    special["construction"]["excavation_slope_left"] = 1.0
    assert not validate_section_scheme_bindings(value)["valid"]
    snapshot = deepcopy(special)
    parts.append(pipe("other", 50., 60.))
    updated = apply_pipe_batch_parameters(value, [(key[0], "other")], {"excavation_slope_left": 1.2})
    assert snapshot in updated["networks"][0]["assets"]
    assert updated["networks"][0]["assets"][-1]["construction"]["excavation_slope_left"] == 1.2


@pytest.mark.parametrize("full_range", [False, True])
def test_stationed_paddy_keeps_vertical_slopes_during_batch_edits(app, full_range):
    value = dn700()
    spec = group(value)
    key = spec["route_id"], spec["asset_id"]
    original = value["networks"][0]["assets"][0]
    value = save_pipe_segment(value, spec["group_id"], mode="station", scheme=selected("tzk_pipe_paddy"),
        start=original["station_start"] if full_range else 5., end=original["station_end"] if full_range else 15.,
        overrides={"construction.foundation_replacement.side_slope": .5})
    value, _ = ensure_default_section_schemes(value)
    snapshot = serialize_inputs(value)
    dialog = PipeBatchParametersDialog(value, selected_keys=[key], lock_targets=True)
    slopes = ("excavation_slope_left", "excavation_slope_right")
    for slope in slopes:
        note = dialog.scope_notes[slope].text()
        assert "跨水田" in note and "直挖" in note
        assert dialog.field_checks[slope].isEnabled() == (not full_range)
        if full_range:
            assert "适用 0 / 1" in note
        else:
            assert "适用 1 / 1" in note and "仅部分区间适用" in note
            assert dialog.edits[slope].text() == "0.5"
            dialog.field_checks[slope].setChecked(True)
            dialog.edits[slope].setText(".8")
    if full_range:
        with pytest.raises(ValueError, match="跨水田直挖"):
            apply_pipe_batch_parameters(value, [key], {slopes[0]: .8})
    dialog.field_checks["working_space"].setChecked(True)
    dialog.edits["working_space"].setText(".9")
    dialog.accept()
    updated = dialog.updated_inputs
    assert updated is not None, dialog.message.text()
    assert serialize_inputs(value) == snapshot
    for part in updated["networks"][0]["assets"]:
        construction = part["construction"]
        assert construction["working_space_left"] == construction["working_space_right"] == .9
        if part["section_scheme_id"] == "tzk_pipe_paddy":
            assert [construction[name] for name in slopes] == [0., 0.]
            assert construction["foundation_replacement"]["side_slope"] == .5
            assert all("construction." + name not in part["drawing_user_overrides"] for name in slopes)
        else:
            assert [construction[name] for name in slopes] == [.8, .8]
    assert validate_section_scheme_bindings(updated)["valid"]
    dialog.close()


def test_resaving_previously_sloped_paddy_record_restores_both_vertical_sides(app):
    value = dn700()
    spec = group(value)
    value = save_pipe_segment(value, spec["group_id"], mode="station", start=5., end=15.,
                              scheme=selected("tzk_pipe_paddy"), overrides={"construction.foundation_replacement.side_slope": .5})
    special = value["networks"][0]["assets"][1]
    fields = ("excavation_slope_left", "excavation_slope_right")
    for name in fields:
        special["construction"][name] = .8
        special.setdefault("drawing_user_overrides", {})["construction." + name] = .8

    editor = PipeSpecialSegmentsWidget()
    editor.set_context(value, spec["route_id"], spec["asset_id"])
    editor._edit_record(editor._records[0])
    assert editor.save(), editor.error.text()
    restored = editor._inputs["networks"][0]["assets"][1]
    assert restored["section_scheme_id"] == "tzk_pipe_paddy"
    assert [restored["construction"][name] for name in fields] == [0., 0.]
    editor.close()


def test_incompatible_length_slope_identifies_replacement_parameter_in_dialog(app):
    slopes = ("construction.excavation_slope_left", "construction.excavation_slope_right")
    value, key = _special_c("length", dict.fromkeys(slopes, .6))
    snapshot = serialize_inputs(value)
    dialog = PipeBatchParametersDialog(value, selected_keys=[key], lock_targets=True)
    dialog.field_checks["excavation_slope_left"].setChecked(True)
    dialog.edits["excavation_slope_left"].setText(".8")
    dialog.accept()
    assert "石渣换填收坡" in dialog.message.text() and "construction." not in dialog.message.text()
    assert dialog.updated_inputs is None and serialize_inputs(value) == snapshot
    dialog.close()


@pytest.mark.parametrize("ordinary_controls", [
    {"excavation_layer_mode": "surface_thickness", "overburden_thickness": 1.,
     "overburden_slope_left": .6, "overburden_slope_right": .7, "bedrock_slope_left": .3, "bedrock_slope_right": .4},
    {"excavation_stages_left": [{"height": 1., "slope": .7, "berm_width": 0.}]},
])
def test_paddy_geometry_is_vertical_and_restores_ordinary_slope_controls(ordinary_controls):
    value = dn700()
    ordinary = value["networks"][0]["assets"][0]
    ordinary["construction"].update(ordinary_controls)
    spec, scheme = group(value), selected("tzk_pipe_paddy")
    overrides = {"construction.foundation_replacement.side_slope": .5}
    positioned = save_pipe_segment(value, spec["group_id"], mode="station", start=5., end=15., scheme=scheme,
                                   overrides=overrides)
    before, special, after = positioned["networks"][0]["assets"]
    restored = restore_default_section_range(positioned, route_id=spec["route_id"], asset_id=spec["asset_id"],
                                             station_start=5., station_end=15.)
    lengths = save_pipe_segment(value, spec["group_id"], mode="length", quantity=10., scheme=scheme, overrides=overrides)
    length_group = group(lengths)
    draft, _ = draft_special_material_fields(length_group["general_asset"], scheme, length_group["rows"][0]["overrides"])
    for part in (special, draft):
        construction = effective_construction(part)
        section = add_foundation_materials(section_structure(part, arc_segments=64), construction)
        geometry = construction_on_ground(part, section, [(-10., 3.), (10., 3.)], bottom=-10., top=10.)
        left, right = geometry["floor_path"][0][0], geometry["floor_path"][-1][0]
        assert geometry["daylight"] == pytest.approx([left, right])
    for part in (before, after, restored["networks"][0]["assets"][1], lengths["networks"][0]["assets"][0]):
        assert all(part["construction"].get(key) == control for key, control in ordinary_controls.items())


def test_paddy_length_record_keeps_fixed_slopes_out_of_batch_values_and_updates(app):
    value = dn700()
    spec = group(value)
    owner = spec["route_id"], spec["asset_id"]
    fixed = {"construction.excavation_slope_left": 0., "construction.excavation_slope_right": 0.}
    overrides = {**fixed, "construction.foundation_replacement.side_slope": .5, "construction.working_space_left": .65}
    value = save_pipe_segment(value, spec["group_id"], mode="length", scheme=selected("tzk_pipe_paddy"),
                              quantity=10., overrides=overrides)
    assert length_material_batch_overrides(value, [owner]) == {owner: [{"construction.working_space_left": .65}]}
    assert length_material_batch_overrides(value, [owner], include_fixed_slopes=True) == {
        owner: [{**fixed, "construction.working_space_left": .65}]}
    dialog = PipeBatchParametersDialog(value, selected_keys=[owner], lock_targets=True)
    for side in ("left", "right"):
        field = "excavation_slope_" + side
        assert dialog.edits[field].text() == "0.5"
        dialog.field_checks[field].setChecked(True)
        dialog.edits[field].setText(".8")
    dialog.accept()
    result = dialog.updated_inputs
    assert group(result)["rows"][0]["overrides"] == overrides
    ordinary = result["networks"][0]["assets"][0]["construction"]
    assert ordinary["excavation_slope_left"] == ordinary["excavation_slope_right"] == .8
    dialog.close()


def test_removing_paddy_restores_previously_edited_ordinary_slopes_after_replay():
    from 土石方计算.services.section_scheme_bindings import replay_section_schemes

    value, _ = ensure_default_section_schemes(dn700())
    spec = group(value)
    key = spec["route_id"], spec["asset_id"]
    edited = apply_pipe_batch_parameters(value, [key], {"excavation_slope_left": .8, "excavation_slope_right": .7})
    positioned = save_pipe_segment(edited, group(edited)["group_id"], mode="station", start=5., end=15.,
        scheme=selected("tzk_pipe_paddy"), overrides={"construction.foundation_replacement.side_slope": .5})
    replayed = replay_section_schemes(dn700(), positioned)
    for inputs in (positioned, replayed):
        restored = restore_default_section_range(inputs, route_id=key[0], asset_id=key[1], station_start=5., station_end=15.)
        special = next(part for part in restored["networks"][0]["assets"] if part["station_start"] == 5.)
        for side, slope in (("left", .8), ("right", .7)):
            assert special["construction"]["excavation_slope_" + side] == slope
            assert special["drawing_user_overrides"]["construction.excavation_slope_" + side] == slope


def test_fixed_excavation_identifies_historical_paddy_binding_ids():
    assert has_fixed_excavation_slopes({"section_scheme_id": "tzk_pipe_paddy"})
    assert has_fixed_excavation_slopes({"section_scheme_binding": {
        "scheme_snapshot": {"condition": "paddy"}, "scheme_id": "tzk_pipe_paddy"}})


@pytest.mark.parametrize("slope", [.5, .8])
def test_length_material_slope_overrides_sync_and_change_actual_replacement_quantity(slope):
    paths = ("construction.excavation_slope_left", "construction.excavation_slope_right")
    value, key = _special_c("length", dict.fromkeys(paths, .6))
    before, = group(value)["rows"]
    change = {"excavation_slope_left": slope, "excavation_slope_right": slope}
    updated = apply_pipe_batch_parameters(value, [key], change)
    after, = group(updated)["rows"]
    assert after["record_id"] == before["record_id"]
    assert after["overrides"] == dict.fromkeys(paths, slope)
    assert apply_pipe_batch_parameters(updated, [key], change) is None
    saved, = updated[KEY]["groups"].values()
    saved["rows"][0]["overrides"][paths[0]] = f"{slope:.2f}"
    assert apply_pipe_batch_parameters(updated, [key], change) is None
    payload = calculate_workbench(terrain(), updated, accuracy=FIXED)[1]
    top_width = .7 * math.sin(math.radians(60)) + 2 * .2 + .65 + .85
    assert quantity(payload, "foundation_replacement") == pytest.approx(10. * (top_width - slope * .6) * .6)


def test_length_material_one_checked_side_preserves_opposite_slope_and_manual_replacement():
    value, key = _special_c("length", {"construction.excavation_slope_left": .6,
        "construction.excavation_slope_right": .7, "construction.foundation_replacement.side_slope": .4})
    updated = apply_pipe_batch_parameters(value, [key], {"excavation_slope_left": .8})
    row, = group(updated)["rows"]
    assert row["overrides"] == {"construction.excavation_slope_left": .8,
        "construction.excavation_slope_right": .7, "construction.foundation_replacement.side_slope": .4}


def test_shared_length_row_slope_requires_all_owners_to_change_the_common_record():
    route, parts = mixed_inputs()
    for part in parts:
        part["name"] = "有压管道"
    value, _ = ensure_default_section_schemes({"networks": [route]})
    pool, = [g for g in list_special_material_groups(value, include_pipe_scopes=True) if g.get("source_groups")]
    path = "construction.excavation_slope_left"
    value = save_pipe_segment(value, pool["group_id"], mode="length", scheme=selected("tzk_pipe_d"),
                              quantity=4., overrides={**road()["overrides"], path: .8})
    owners = [scope[:2] for scope in pool["part_scopes"]]
    assert length_material_batch_overrides(value, owners[1:2]) == {owners[1]: [{path: .8}]}
    with pytest.raises(ValueError, match="特殊长度记录由多个管段共用"):
        apply_pipe_batch_parameters(value, owners[:1], {"excavation_slope_left": 0.})
    updated = apply_pipe_batch_parameters(value, owners, {"excavation_slope_left": 0.})
    adopted = next(g for g in list_special_material_groups(updated) if g.get("source_groups"))
    assert adopted["rows"][0]["overrides"][path] == 0.


def test_length_readout_normalizes_numeric_overrides_and_keeps_only_current_trench_fields(monkeypatch):
    from 土石方计算.services import pipe_batch_parameters as batch

    left = "construction.excavation_slope_left"
    right_space = "construction.working_space_right"
    value, owner = _special_c("length", {left: .6, right_space: .9, "construction.foundation_replacement.side_slope": .4})
    config = value[KEY]["groups"]
    key, = config
    config[key]["rows"][0]["overrides"][left] = "0.60"
    config["orphan"] = {**deepcopy(config[key]), "rows": [{"overrides": {left: 9.}}]}
    groups = list_special_material_groups(value)
    monkeypatch.setattr(batch, "list_special_material_groups", lambda *_: pytest.fail("overview groups are cached"))
    assert length_material_batch_overrides(value, [owner], groups=groups) == {owner: [{left: .6, right_space: .9}]}
    assert length_material_batch_overrides(value, [("another-route", owner[1])]) == {}
    ordinary = {"construction": {"excavation_slope_left": "0.60", "working_space_left": ".90", "working_space_right": .9}}
    assert pipe_batch_field_values([ordinary], "excavation_slope_left") == {.6}
    assert pipe_batch_field_values([ordinary], "working_space") == {.9}


def test_inactive_length_settings_or_unrelated_overrides_do_not_trigger_material_group_resolution(monkeypatch):
    from 土石方计算.services import pipe_batch_parameters as batch

    path = "construction.excavation_slope_right"
    value, owner = _special_c("length", {"construction.foundation_replacement.side_slope": .4})
    config = value[KEY]["groups"]
    key, = config
    unused = {"overrides": {path: .9}}
    config["station"] = {**config[key], "mode": "station", "rows": [unused]}
    config[key]["previous_length_rows"] = [unused]
    value[KEY]["archived_groups"] = [{"configuration": {**config[key], "rows": [unused]}}]
    monkeypatch.setattr(batch, "list_special_material_groups", lambda *_: pytest.fail("no active trench overrides"))
    assert length_material_batch_overrides(value, [owner]) == {}
