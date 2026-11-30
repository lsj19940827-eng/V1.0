"""User-supplied pipe construction table: bands, conditional supports and UI."""
from copy import deepcopy
import json
import math
import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from 土石方计算.services.pipe_construction_defaults import (
    POLICY,
    apply_pipe_construction_defaults,
    pipe_construction_recommendations,
)


def pipe(diameter=1.2, *, kind="pressure_pipe", construction=None):
    return {"asset_id": "table-check", "name": "管道施工默认值核查", "kind": kind,
        "section_type": "circular_siphon", "station_start": 0., "station_end": 20.,
        "workbench_geometry": True,
        "section": {"outer_diameter": diameter, "nominal_diameter_m": diameter,
            "hydraulic_inner_diameter_m": diameter, "inner_diameter": diameter,
            "earthwork_envelope_only": True, "pipe_count": 1, "pipe_spacing": 0.},
        "construction": deepcopy(construction or {}),
        "original_fields": {"source_workbook": "source.xlsx", "D": diameter}}


@pytest.mark.parametrize("diameter,work,seat,sand,encase", [
    (.499999, .5, .1, .1, .35), (.5, .5, .1, .1, .35),
    (.500001, .8, .2, .15, .35), (.999999, .8, .2, .15, .35),
    (1., .8, .2, .15, .35), (1.000001, 1., .3, .2, .35),
    (1.2, 1., .3, .2, .35), (1.3, 1., .3, .2, .35),
    (1.4, 1., .3, .2, .35), (1.400001, 1., .3, .2, .4),
    (3., 1., .3, .2, .4),
])
def test_table_bands_include_the_actual_boundaries(diameter, work, seat, sand, encase):
    data = pipe_construction_recommendations(diameter)
    assert data["status"] == "READY"
    assert data["working_space_m"] == work
    assert data["concrete_seat_thickness_m"] == seat
    assert data["sand_bedding_thickness_m"] == sand
    assert data["encasement_thickness_m"] == encase
    assert data["foundation_replacement_thickness_m"] == .6
    assert data["foundation_replacement_enabled_by_default"] is False
    assert data["support_options_are_alternatives"] is True


@pytest.mark.parametrize("diameter", [3.000001, 4., 10.])
def test_dimensions_above_three_metres_are_not_extrapolated(diameter):
    data = pipe_construction_recommendations(diameter)
    assert data["status"] == "OUT_OF_RANGE"
    assert all(data[key] is None for key in ("working_space_m", "concrete_seat_thickness_m",
        "sand_bedding_thickness_m", "encasement_thickness_m"))
    asset = pipe(diameter)
    result = apply_pipe_construction_defaults(asset)
    assert result["status"] == "OUT_OF_RANGE"
    assert "working_space_left" not in asset["construction"]
    assert "pipe_seat" not in asset["construction"]
    assert "encasement" not in asset["construction"]


@pytest.mark.parametrize("diameter", [None, 0., -1., math.nan, math.inf, True, "bad"])
def test_missing_or_invalid_diameter_does_not_create_sizes(diameter):
    data = pipe_construction_recommendations(diameter)
    assert data["status"] == "MISSING_DIAMETER"
    assert data["working_space_m"] is None


@pytest.mark.parametrize("mode,role,thickness", [
    ("sand_bedding", "bedding", .2), ("concrete_seat", "concrete", .3),
    ("encasement", None, .35),
])
def test_support_modes_are_alternatives_and_B_is_base_thickness(mode, role, thickness):
    asset = pipe()
    result = apply_pipe_construction_defaults(asset, support_mode=mode)
    assert result["support_mode"] == mode
    c = asset["construction"]
    assert c["working_space_left"] == c["working_space_right"] == 1.
    assert c["working_space_reference"] == "pipe_outer"
    if mode == "encasement":
        assert "pipe_seat" not in c and "pipe_support" not in c
        assert c["encasement"]["enabled"] is True
        assert [c["encasement"][k] for k in ("bottom_thickness", "top_thickness", "side_thickness")] == [thickness]*3
    else:
        assert "encasement" not in c and "pipe_encasement" not in c
        assert c["pipe_seat"]["material_role"] == role
        assert c["pipe_seat"]["base_thickness"] == thickness
        assert "extension" not in c["pipe_seat"]
        if mode == "sand_bedding":
            assert c["bedding_thickness"] == c["bedding_extension"] == 0.
    assert "foundation_replacement" not in c
    assert "foundation_replacement_thickness" not in c
    assert c["pipe_default_options"]["foundation_replacement_thickness_m"] == .6


def test_conflicting_preexisting_supports_are_reported_without_mutating_user_inputs():
    asset = pipe(construction={"pipe_seat": {"enabled": True, "material_role": "bedding", "base_thickness": .25},
        "encasement": {"enabled": True, "bottom_thickness": .4}})
    before = deepcopy(asset)
    result = apply_pipe_construction_defaults(asset)
    assert result["status"] == "SUPPORT_CONFLICT" and result["errors"]
    assert asset == before


def test_explicit_zero_false_and_real_dimensions_are_preserved():
    asset = pipe(construction={"working_space_left": 0., "working_space_right": .72,
        "working_space_reference": "occupancy", "bedding_thickness": 0., "bedding_extension": 0.,
        "pipe_seat": {"enabled": False, "material_role": "concrete", "base_thickness": 0., "extension": .18},
        "encasement": {"enabled": False},
        "foundation_replacement": {"enabled": False, "thickness": .42},
        "backfill_partition": {"above_crown_height_m": 0., "max_particle_size_mm": 30.,
            "exclude_frozen_soil": False, "exclude_organic_material": False,
            "fine_soil_at_sensitive_locations": False}})
    original = deepcopy(asset)
    apply_pipe_construction_defaults(asset)
    for key in ("working_space_left", "working_space_right", "working_space_reference", "bedding_thickness", "bedding_extension", "pipe_seat", "encasement", "foundation_replacement"):
        assert asset["construction"][key] == original["construction"][key]
    for key,value in original["construction"]["backfill_partition"].items():
        assert asset["construction"]["backfill_partition"][key] == value
    assert asset["original_fields"] == original["original_fields"]
    assert asset["section"] == original["section"]


@pytest.mark.parametrize("binding", [
    {"drawing_binding": {"drawing_id": "special-source"}},
    {"drawing_bindings": [{"drawing_id": "original"}]},
    {"section_scheme_id": "special_pipe"},
    {"section_scheme_binding": {"scheme_id": "tzk_pipe_b", "scheme_snapshot": {"version": "old"}}},
])
def test_original_drawings_special_schemes_and_old_general_bindings_are_protected(binding):
    asset = {**pipe(), **binding}
    before = deepcopy(asset)
    result = apply_pipe_construction_defaults(asset)
    assert result["status"] == "EXPLICIT_BINDING_PRESERVED"
    assert asset == before


def test_new_general_scheme_can_opt_in_without_overwriting_its_angle():
    asset = pipe(construction={"pipe_seat": {"enabled": True, "material_role": "bedding", "support_angle": 150., "bottom_width_mode": "trench_bottom"}})
    asset["section_scheme_binding"] = {"scheme_id": "tzk_pipe_b", "scheme_snapshot": {"pipe_construction_default_policy": POLICY}}
    result = apply_pipe_construction_defaults(asset)
    assert result["changed"]
    assert asset["construction"]["pipe_seat"]["support_angle"] == 150.
    assert asset["construction"]["pipe_seat"]["base_thickness"] == .2


@pytest.mark.parametrize("kind,stype,extras", [
    ("open_channel", "u_channel", {}), ("open_channel", "rectangular_channel", {}),
    ("tunnel", "circular_tunnel", {}), ("aqueduct", "aqueduct_u", {}),
    ("pressure_pipe", "circular_siphon", {"enabled": False}),
    ("pressure_pipe", "circular_siphon", {"source_type": "顶管"}),
])
def test_nonpipe_disabled_and_trenchless_assets_are_noops(kind, stype, extras):
    asset = pipe(kind=kind); asset["section_type"] = stype; asset.update(extras)
    before = deepcopy(asset)
    report = apply_pipe_construction_defaults(asset)
    assert report["status"] == "NOT_APPLICABLE"
    assert asset == before


@pytest.mark.parametrize("kind", ["pipe", "pressure_pipe", "siphon"])
def test_manual_mechanical_partition_and_material_limits_are_persisted(kind):
    asset = pipe(kind=kind)
    apply_pipe_construction_defaults(asset)
    p = json.loads(json.dumps(asset))["construction"]["backfill_partition"]
    assert p["above_crown_height_m"] == .5
    assert p["max_particle_size_mm"] == 50.
    assert p["exclude_organic_material"] is True and p["exclude_frozen_soil"] is True
    assert p["fine_soil_at_sensitive_locations"] is True
    assert set(p["sensitive_locations"]) == {"管道接口", "防腐绝缘层周围", "电缆周围"}
    assert p["manual_bottom_reference"] == "trench_bottom"
    assert p["manual_top_reference"] == "pipe_outer_crown_plus_height"
    assert p["mechanical_bottom_reference"] == "manual_fill_top"
    assert p["mechanical_top_reference"] == "finished_ground"


def test_defaults_are_idempotent():
    asset = pipe()
    apply_pipe_construction_defaults(asset)
    before = deepcopy(asset)
    report = apply_pipe_construction_defaults(asset)
    assert not report["changed"] and not report["applied_fields"]
    assert asset == before


@pytest.mark.parametrize("diameter", [1.2, 1.3])
def test_fresh_design_defaults_and_general_binding_keep_the_table_dimensions(diameter):
    from 土石方计算.services.construction_defaults import apply_assumed_construction
    from 土石方计算.services.default_section_schemes import ensure_default_section_schemes
    source = pipe(diameter)
    inputs = {"networks": [{"network_id": "route", "route_id": "route", "assets": [source]}]}
    apply_assumed_construction(inputs, cover_depth=2.)
    assert source["construction"]["working_space_left"] == 1.
    assert source["construction"]["working_space_right"] == 1.
    assert source["construction"]["pipe_seat"]["base_thickness"] == .2
    assert source["construction"]["bedding_thickness"] == 0.
    assert source["construction"]["cover_depth"] == 2.
    assert source["section"]["outer_diameter"] == diameter
    assert "wall_thickness" not in source["section"]
    result, report = ensure_default_section_schemes(inputs)
    assert report["changed"] and not report["errors"], report
    selected = result["networks"][0]["assets"][0]
    assert selected["construction"]["working_space_left"] == 1.
    assert selected["construction"]["pipe_seat"]["base_thickness"] == .2
    assert selected["construction"]["bedding_thickness"] == 0.
    assert selected["construction"]["backfill_partition"]["above_crown_height_m"] == .5
    assert selected["section_scheme_binding"]["scheme_snapshot"]["pipe_construction_default_policy"] == POLICY


def test_old_explicit_concrete_support_stays_single_through_fresh_import_defaults():
    from 土石方计算.services.construction_defaults import apply_assumed_construction
    asset = pipe(construction={"pipe_seat": {"enabled": True, "material_role": "concrete", "support_angle": 90., "base_thickness": .37},
        "working_space_left": .6, "working_space_right": .7})
    inputs = {"networks": [{"network_id": "route", "assets": [asset]}]}
    apply_assumed_construction(inputs, cover_depth=2.)
    assert asset["construction"]["pipe_seat"]["base_thickness"] == .37
    assert asset["construction"]["pipe_seat"]["support_angle"] == 90.
    assert not asset["construction"].get("bedding_thickness")
    assert "encasement" not in asset["construction"]
    assert "foundation_replacement" not in asset["construction"]


@pytest.mark.parametrize("kind,stype,special_id", [
    ("siphon", "circular_siphon", "tzk_siphon_d"),
    ("pressure_pipe", "circular_culvert", "tzk_pipe_d"),
])
def test_real_new_import_then_special_encasement_replaces_sand_in_actual_section(kind, stype, special_id):
    import numpy as np
    from 土石方计算.models.terrain import TINModel
    from 土石方计算.services.pipe_dimensions import mark_imported_pipe_diameter
    from 土石方计算.services.construction_defaults import apply_assumed_construction
    from 土石方计算.services.default_section_schemes import ensure_default_section_schemes, restore_default_section_range
    from 土石方计算.services.network_alignment import build_ip_alignment
    from 土石方计算.services.section_scheme_catalog import load_section_schemes
    from 土石方计算.services.section_scheme_bindings import apply_section_scheme
    from 土石方计算.services.workbench_calculator import query_workbench_section
    asset = pipe(kind=kind)
    asset["section_type"] = stype
    asset["section"] = {"inner_diameter": 1.2, "pipe_count": 1, "pipe_spacing": 0.}
    asset["design_profile"] = {"reference": "pipe_axis", "elements": [{"kind": "line", "station_start": 0., "station_end": 20., "z_start": 7., "slope": 0.}]}
    asset["construction"]["burial_mode"] = "actual_axis"
    mark_imported_pipe_diameter(asset, diameter=1.2)
    alignment = build_ip_alignment([{"x": 0., "y": 0.}, {"x": 20., "y": 0.}])
    inputs = {"networks": [{"route_id": "route", "alignment": alignment, "assets": [asset]}]}
    tin = TINModel(np.array([[-20.,-20.,10.],[40.,-20.,10.],[40.,20.,10.],[-20.,20.,10.]]), np.array([[0,1,2],[0,2,3]]))
    apply_assumed_construction(inputs, cover_depth=2.)
    general, report = ensure_default_section_schemes(inputs)
    assert not report["errors"]
    original = query_workbench_section(tin, general, asset["asset_id"], 10.)
    assert original["roles"]["bedding"]["area"] > 0.
    special = next(s for s in load_section_schemes() if s["scheme_id"] == special_id)
    changed = apply_section_scheme(general, route_id="route", asset_id=asset["asset_id"], scheme=special,
        station_start=0., station_end=20.,
        overrides={f"construction.encasement.{side}_thickness": .35 for side in ("side", "bottom", "top")})
    actual = query_workbench_section(tin, changed, asset["asset_id"], 10.)
    assert actual["roles"]["bedding"]["area"] == 0.
    assert any(q.get("material") == "concrete" and q.get("rate", 0.) > 0. for q in actual["quantity_components"])
    restored = restore_default_section_range(changed, route_id="route", asset_id=asset["asset_id"], station_start=0., station_end=20.)
    restored_section = query_workbench_section(tin, restored, asset["asset_id"], 10.)
    assert restored_section["roles"]["bedding"]["area"] == pytest.approx(original["roles"]["bedding"]["area"])


@pytest.fixture
def qt_ui(monkeypatch):
    from PySide6.QtWidgets import QApplication, QMessageBox
    from PySide6.QtGui import QFont, QFontDatabase
    app = QApplication.instance() or QApplication([])
    previous_font = app.font()
    # The offscreen Windows platform does not always enumerate system fonts.
    # Load the installed CJK font so the captured real Qt widgets are readable.
    font_path = Path(os.environ.get("WINDIR", "C:/Windows"))/"Fonts/msyh.ttc"
    if font_path.is_file():
        font_id = QFontDatabase.addApplicationFont(str(font_path))
        families = QFontDatabase.applicationFontFamilies(font_id)
        if families:
            app.setFont(QFont(families[0], 9))
    warnings = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: warnings.append(args[-1]))
    yield app, warnings
    app.setFont(previous_font)
    app.processEvents()


def test_parameter_dialog_shows_edits_saves_and_reopens_pipe_defaults(qt_ui, tmp_path):
    from PySide6.QtWidgets import QDialog, QLabel
    from app_渠系计算前端.earthwork.workbench_parameters import AssetParameterDialog
    app, warnings = qt_ui
    source = pipe(construction={"installation_mode": "buried", "burial_mode": "cover_depth", "cover_depth": 2.,
        "excavation_slope_left": 1., "excavation_slope_right": 1., "excavation_base_mode": "flat",
        "target_mode": "restore_terrain", "pipe_seat": {"enabled": True, "material_role": "bedding",
            "bottom_width_mode": "trench_bottom", "support_angle": 120.}})
    before = deepcopy(source)
    dialog = AssetParameterDialog(source)
    evidence_dir = Path(os.environ.get("QX_PIPE_DEFAULTS_EVIDENCE_DIR", str(tmp_path)))
    evidence_dir.mkdir(parents=True, exist_ok=True)
    try:
        dialog.show()
        construction_index = next(i for i in range(dialog.tabs.count()) if "施工" in dialog.tabs.tabText(i))
        dialog.tabs.setCurrentIndex(construction_index); app.processEvents()
        hint = dialog.findChild(QLabel, "pipeConstructionDefaultsHint")
        assert hint is not None and hint.isVisible()
        assert "表7.2" in hint.text() and "1 m" in hint.text() and "0.2 m" in hint.text()
        assert float(dialog.fields["construction.working_space_left"].text()) == 1.
        assert float(dialog.fields["construction.pipe_seat.base_thickness"].text()) == .2
        h = "construction.backfill_partition.above_crown_height_m"
        m = "construction.backfill_partition.max_particle_size_mm"
        frozen = "construction.backfill_partition.exclude_frozen_soil"
        assert dialog.grab().save(str(evidence_dir/"管道施工参数_默认加载.png"))
        dialog.select_page("回填与完成面"); app.processEvents()
        assert dialog.fields[h].isVisible() and float(dialog.fields[h].text()) == .5
        assert float(dialog.fields[m].text()) == 50.
        assert not dialog.fields[h].isReadOnly() and not dialog.fields[m].isReadOnly()
        assert dialog.fields[frozen].isChecked()
        assert dialog.grab().save(str(evidence_dir/"管道回填参数_默认加载.png"))
        support_index = next(i for i in range(dialog.tabs.count()) if "管座" in dialog.tabs.tabText(i))
        dialog.tabs.setCurrentIndex(support_index); app.processEvents()
        assert dialog.fields["construction.pipe_seat.base_thickness"].isVisible()
        assert dialog.grab().save(str(evidence_dir/"管道支承参数_默认砂垫层.png"))
        dialog.select_page("回填与完成面"); app.processEvents()
        dialog.fields[h].setText("0.65")
        dialog.fields[m].setText("35")
        dialog.fields[frozen].setChecked(False)
        dialog.accept()
        assert dialog.result() == QDialog.Accepted, warnings
        assert not warnings
        saved_path = evidence_dir/"管道施工参数_用户修改读回.json"
        saved_path.write_text(json.dumps(dialog.asset, ensure_ascii=False, indent=2), encoding="utf8")
        reopened = AssetParameterDialog(json.loads(saved_path.read_text(encoding="utf8")))
        try:
            reopened.show(); reopened.select_page("回填与完成面"); app.processEvents()
            assert float(reopened.fields[h].text()) == .65
            assert float(reopened.fields[m].text()) == 35.
            assert not reopened.fields[frozen].isChecked()
            assert float(reopened.fields["construction.pipe_seat.base_thickness"].text()) == .2
            assert reopened.grab().save(str(evidence_dir/"管道施工参数_保存后重开.png"))
        finally:
            reopened.close()
        assert source == before, "Opening/editing the dialog must not mutate its source dictionary."
    finally:
        dialog.close(); app.processEvents()
