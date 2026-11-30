"""Round culverts restore excavated soil to the actual original ground."""
from copy import deepcopy

import pytest
from shapely.geometry import Point, shape, box, mapping
from PySide6.QtWidgets import QDialog

from 土石方计算.adapters.source_adapters import adapt_profile_nodes
from 土石方计算.adapters.workbench_sources import import_workbench_project
from 土石方计算.services.construction_defaults import apply_assumed_construction
from 土石方计算.services.construction_rules import (
    CIRCULAR_CULVERT_RESTORE_RULE, effective_construction, normalize_construction_inputs,
)
from 土石方计算.services.workbench_calculator import calculate_workbench, query_workbench_section
from 土石方计算.services.support_validation import inspect_section_support
from app_渠系计算前端.earthwork.project_state import normalize_earthwork_payload
from app_渠系计算前端.earthwork.workbench_parameters import AssetParameterDialog
from test_section_workbench_geometry import asset, terrain, network, ACCURACY
from test_section_workbench_ui import ui


def round_culvert():
    value = asset("circular_culvert", 6.)
    value.update(kind="culvert", source_type="明渠-圆形", workbench_geometry=True)
    value["section"] = {"inner_diameter": 2., "wall_thickness": .2, "material": "concrete"}
    value["construction"].update(target_mode="union_terrain")
    return value


def test_legacy_open_trench_is_filled_over_roof_to_original_ground_and_keeps_pipe_void():
    source = network(round_culvert())
    before = deepcopy(source["assets"])
    _, payload = calculate_workbench(terrain(), source, accuracy=ACCURACY)
    section = query_workbench_section(terrain(), source, "a", 5., accuracy=ACCURACY)
    target = shape(section["construction_geometry"]["target"])
    assert target.covers(Point(0., 9.99)), "soil above the pipe roof must be reinstated"
    structure = shape(section["structure_geometry"]["outer"])
    measured = shape(section["construction_geometry"]["measured"])
    # Independent vertical trench prism: excavation minus full pipe occupancy
    # (including its clear bore) and separately measured bedding is soil fill.
    assert payload["backfill_volume"] == pytest.approx(
        payload["excavation_volume"] - 10. * (structure.area + measured.area), abs=1e-7)
    assert payload["embankment_volume"] == 0.
    assert payload["total_fill_volume"] == pytest.approx(payload["backfill_volume"])
    explicit = deepcopy(source)
    explicit["assets"][0]["construction"]["target_mode"] = "restore_terrain"
    _, reference = calculate_workbench(terrain(), explicit, accuracy=ACCURACY)
    for key in ("excavation_volume", "backfill_volume", "total_fill_volume", "concrete_volume", "bedding_volume"):
        assert payload[key] == pytest.approx(reference[key], abs=1e-8)
    assert source["assets"] == before


@pytest.fixture
def culvert_over_hollow():
    value = round_culvert()
    value["profile_points"] = [{"station": 0., "elevation": 12.}, {"station": 10., "elevation": 12.}]
    value["design_profile"] = {"reference": "inner_invert", "elements": [{"kind": "line",
        "station_start": 0., "station_end": 10., "z_start": 12., "slope": 0.}]}
    value["construction"].update(bank_top_width_left=.5, bank_top_width_right=.5,
                                 bank_slope_left=1.5, bank_slope_right=1.5)
    return value


def test_culvert_section_before_scope_shows_hypothetical_support_embankment(culvert_over_hollow):
    value = culvert_over_hollow
    before = deepcopy(value)
    source = network(value)
    record = query_workbench_section(terrain(), source, "a", 5., accuracy=ACCURACY)
    target = shape(record["construction_geometry"]["target"])
    assert target.covers(box(-1.4, 10., 1.4, 11.7))
    assert record["roles"]["excavation"]["area"] == record["roles"]["backfill"]["area"] == 0.
    outer = shape(record["structure_geometry"]["outer"])
    bedding = shape(record["construction_geometry"]["measured"])
    # Independent above-ground trapezoid: height 4.2, crest width 3.4,
    # both fill slopes 1:1.5; deduct full pipe envelope and bedding.
    expected_area = 4.2 * (3.4 + 1.5 * 4.2) - outer.area - bedding.area
    assert record["roles"]["embankment"]["area"] == pytest.approx(expected_area, abs=1e-8)
    assert expected_area * 10. == pytest.approx(359.36560758656816, abs=1e-7)
    assert record["support_validation"]["passed"]
    assert record["support_validation"]["supported_by_counted_embankment_contacts"] > 0
    assert record["support_validation"]["minimum_ground_above_support_m"] == pytest.approx(-1.7)
    assert value == before
    # A disconnected pad touching the footing does not restore the missing
    # vertical soil column and must still fail the full support check.
    forged = deepcopy(record)
    forged["construction_geometry"]["target"] = mapping(box(-2., 11.6, 2., 14.2))
    effective = deepcopy(value)
    effective["construction"]["target_mode"] = "restore_terrain"
    assert not inspect_section_support(effective, forged)["passed"]
    # Even a narrow interior void between all contact samples is rejected.
    forged["construction_geometry"]["target"] = mapping(target.difference(box(.25, 10.3, .3, 11.5)))
    assert not inspect_section_support(effective, forged)["passed"]


def test_workbench_excludes_full_culvert_above_original_ground_as_suspended(culvert_over_hollow):
    before = deepcopy(culvert_over_hollow)
    _, payload = calculate_workbench(terrain(), network(culvert_over_hollow), accuracy=ACCURACY)
    assert payload["status"] == "READY" and payload["validation"]["automatic_unsupported_only"]
    report = payload["automatic_unsupported_pipe_ranges"]
    assert report["range_count"] == 1 and report["total_length_m"] == pytest.approx(10.)
    row, = report["ranges"]
    assert row["source_asset_id"] == "a"
    assert (row["station_start"], row["station_end"], row["length_m"]) == pytest.approx((0., 10., 10.))
    assert payload["sections"] == []
    for key in ("excavation_volume", "backfill_volume", "embankment_volume", "total_fill_volume",
                "concrete_volume", "bedding_volume"):
        assert payload[key] == 0.
    assert culvert_over_hollow == before


def test_buried_culvert_with_fill_parameters_restores_ground_without_roof_level_open_cut():
    value = round_culvert()
    value["construction"].update(bank_top_width_left=.5, bank_top_width_right=.5,
                                 bank_slope_left=1.5, bank_slope_right=1.5)
    _, payload = calculate_workbench(terrain(), network(value), accuracy=ACCURACY)
    record = query_workbench_section(terrain(), network(value), "a", 5., accuracy=ACCURACY)
    assert shape(record["construction_geometry"]["target"]).covers(Point(0., 9.99))
    assert shape(record["construction_geometry"]["removal"]).is_empty
    assert payload["embankment_volume"] == 0.
    assert payload["backfill_volume"] > 0.


def test_saved_old_alias_migrates_once_invalidates_prepared_sections_and_retains_design_sources():
    value = round_culvert()
    value.update(section_type="circular_channel", kind="open_channel",
                 original_fields={"structure_type": "明渠-圆形", "raw": "原始水面线"},
                 geometry_sections=[{"old_open_trench": True}],
                 missing_fields=["construction.target_mode", "section.wall_thickness"])
    frozen = deepcopy(value)
    reopened = normalize_earthwork_payload({"schema_version": "1.0", "assets": [value],
        "valid_result": True, "last_result": {"status": "READY"}})
    migrated = reopened["assets"][0]
    assert (migrated["kind"], migrated["section_type"], migrated["construction"]["target_mode"]) == (
        "culvert", "circular_culvert", "restore_terrain")
    assert migrated["section"] == frozen["section"]
    assert migrated["profile_points"] == frozen["profile_points"]
    assert migrated["original_fields"] == frozen["original_fields"]
    assert migrated["geometry_sections"] == []
    assert migrated["missing_fields"] == ["section.wall_thickness"]
    assert not reopened["valid_result"] and "圆管涵" in reopened["stale_result_reason"]
    assert reopened["construction_rule_migrations"][0]["code"] == CIRCULAR_CULVERT_RESTORE_RULE
    assert normalize_construction_inputs(reopened) == []


@pytest.mark.parametrize("mode", ["cover_depth", "finished_profile"])
def test_explicit_cover_or_design_finished_ground_remains_user_editable(mode):
    value = round_culvert()
    value["construction"].update(target_mode=mode, final_cover_depth=1.5,
                                 target_profile=[[-5., 11.], [5., 11.]])
    before = deepcopy(value)
    assert normalize_construction_inputs(value) == []
    assert effective_construction(value) == before["construction"]
    assert value == before


@pytest.mark.parametrize("kind, stype", [("siphon", "circular_siphon"), ("pipe", "circular_culvert"),
    ("pressure_pipe", "circular_culvert"), ("tunnel", "circular_tunnel")])
def test_circular_pressure_pipe_siphon_and_tunnel_choices_are_not_culvert_migrations(kind, stype):
    value = round_culvert()
    value.update(kind=kind, section_type=stype, source_type="隧洞-圆形" if kind == "tunnel" else "有压管道")
    before = deepcopy(value)
    assert normalize_construction_inputs(value) == []
    assert value == before and effective_construction(value)["target_mode"] == "union_terrain"


def hydraulic_nodes(form):
    return [{"structure_type": form, "name": form, "profile_row_id": str(i), "x": x, "y": 0.,
             "station_MC": x, "bottom_elevation": 6., "structure_height": 2.,
             "section_params": {"D": 2.}} for i, x in enumerate((0., 10.))]


@pytest.mark.parametrize("form, kind, stype", [("明渠-圆形", "culvert", "circular_culvert"),
    ("暗涵-圆形", "culvert", "circular_culvert"), ("隧洞-圆形", "tunnel", "circular_tunnel")])
def test_hydraulic_circular_alias_means_culvert_in_both_import_routes_without_hiding_tunnels(form, kind, stype):
    nodes = hydraulic_nodes(form)
    for imported in (adapt_profile_nodes(nodes), import_workbench_project({"water_profile_panel": {"calculated_nodes": nodes}})):
        values = imported.get("assets") or imported["networks"][0]["assets"]
        assert (values[0]["kind"], values[0]["section_type"]) == (kind, stype)
        assert values[0]["source_type"] == form
    value = adapt_profile_nodes(hydraulic_nodes("明渠-圆形"))["assets"][0]
    value["construction"] = {}
    apply_assumed_construction({"networks": [{"assets": [value]}]})
    assert value["construction"]["target_mode"] == "restore_terrain"


@pytest.mark.parametrize("mode", ["union_terrain", "cover_depth", "finished_profile"])
def test_native_construction_window_shows_restore_for_old_culvert_and_preserves_explicit_completion(ui, mode):
    value = round_culvert()
    value["construction"].update(target_mode=mode, final_cover_depth=1.5,
                                 target_profile=[[-5., 11.], [5., 11.]])
    dialog = AssetParameterDialog(value)
    try:
        expected = "restore_terrain" if mode == "union_terrain" else mode
        assert dialog.combos["construction.target_mode"].currentData() == expected
        assert dialog.combos["construction.target_mode"].findData("cover_depth") >= 0
        assert dialog.combos["construction.target_mode"].findData("union_terrain") < 0
        dialog.accept()
        assert dialog.result() == QDialog.Accepted
        assert dialog.asset["construction"]["target_mode"] == expected
        assert value["construction"]["target_mode"] == mode
    finally:
        dialog.close()
