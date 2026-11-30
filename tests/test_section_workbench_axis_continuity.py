"""True one-sided axis admission, retained history, and real Qt preview guards."""
from copy import deepcopy
import json
import math

import numpy as np
import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QLabel

from 土石方计算.services.design_profiles import normalize_design_profile, generate_cover_profile
from 土石方计算.services.finite_pipe_sections import pipe_height
from 土石方计算.services.network_alignment import NetworkAlignment
from 土石方计算.services.pipe_axis_continuity import (
    PipeAxisContinuityError, inspect_pipe_axis_continuity, require_pipe_axis_continuity,
    assess_cover_preview, apply_checked_cover_preview, calculate_checked_workbench,
    require_result_pipe_axis_continuity, cover_preview_series,
)
from test_section_workbench_ui import ui, inputs, terrain_file, ready, wait_for, profile_controls
from test_section_workbench_cover_confirmation import covered
from app_渠系计算前端.earthwork.workbench_parameters import AssetParameterDialog


def pipe_input(reference="common_outer_bottom", *, multi=True, second_grade=1.):
    value = inputs(True); network = value["networks"][0]; a = network["assets"][0]
    a["name"] = "真实圆管"; a["source_identity"] = "pressure:real-001"
    a["section"] = {"pipes": [{"inner_diameter": 1., "wall_thickness": .1, "material": "steel"}], "pipe_spacing": .5}
    if multi: a["section"]["pipes"].append({"inner_diameter": 2., "wall_thickness": .2, "material": "concrete"})
    a["design_profile"] = normalize_design_profile([
        {"station": 100., "elevation": 5.}, {"station": 105., "elevation": 5.},
        {"station": 110., "elevation": 5. + 5 * second_grade}], reference=reference)
    return value, network, a


def bend_at_105(network):
    network["alignment"] = NetworkAlignment([
        {"kind": "line", "station_start": 100., "station_end": 105., "length": 5.,
         "start_xy": [0., 0.], "end_xy": [5., 0.], "tangent_angle": 0.},
        {"kind": "arc", "station_start": 105., "station_end": 110., "length": 5.,
         "center_xy": [5., 10.], "radius": 10., "start_angle": -math.pi / 2, "sweep_angle": .5}], [], start_station=100.)


def test_generated_common_bottom_has_each_pipe_true_axis_jump_and_no_mutation():
    value, n, a = pipe_input(); before = deepcopy(a); plan = n["alignment"].to_dict()
    report = inspect_pipe_axis_continuity(value)
    assert not report["valid"] and len(report["diagnostics"]) == 2
    for index, radius in enumerate((.6, 1.2)):
        issue = report["diagnostics"][index]
        assert issue["code"] == "pipe_axis_transition_undefined"
        assert issue["station"] == 105. and issue["side"] == "left/right"
        assert issue["pipe_number"] == index + 1
        assert issue["left_axis_elevation"] == pytest.approx(5. + radius)
        assert issue["right_axis_elevation"] == pytest.approx(5. + radius * math.sqrt(2))
        assert issue["axis_jump"] == pytest.approx(radius * (math.sqrt(2) - 1))
        assert issue["source_identity"] == "pressure:real-001" and issue["route_id"] == "N"
        assert "K105.000000000" in issue["message"] and "第" in issue["message"]
    assert a == before and n["alignment"].to_dict() == plan
    json.dumps(report, allow_nan=False)
    with pytest.raises(PipeAxisContinuityError) as caught: require_pipe_axis_continuity(value)
    assert caught.value.report == report


def test_imported_actual_first_axis_is_preserved_but_each_derived_pipe_is_checked():
    value, _, a = pipe_input("pipe_axis", multi=False)
    assert require_pipe_axis_continuity(value)["valid"]
    a["section"]["pipes"].append({"inner_diameter": 2., "wall_thickness": .2, "material": "concrete"})
    report = inspect_pipe_axis_continuity(value)
    assert [i["pipe_number"] for i in report["diagnostics"]] == [2]
    assert report["diagnostics"][0]["axis_jump"] == pytest.approx(.6 * (math.sqrt(2) - 1))
    limits = [r for r in report["limits"] if r["station"] == 105.]
    assert [r["pipes"][0]["axis_elevation"] for r in limits] == [5., 5.]


def test_true_plan_curvature_join_uses_current_finite_helix_and_keeps_first_axis():
    value, n, a = pipe_input("pipe_axis")
    a["design_profile"] = normalize_design_profile([(100., 5.), (110., 15.)], reference="pipe_axis")
    a["section"]["pipe_spacing"] = .2
    for pipe, offset in zip(a["section"]["pipes"], (-1., 1.)): pipe["offset"] = offset
    bend_at_105(n)
    report = inspect_pipe_axis_continuity(value)
    assert [i["pipe_number"] for i in report["diagnostics"]] == [2]
    issue = report["diagnostics"][0]
    assert issue["left"]["plan_curvature"] == 0. and issue["right"]["plan_curvature"] == .1
    expected = pipe_height(1.2, 1., .1, 1.) - pipe_height(.6, -1., .1, 1.) - .6 * math.sqrt(2)
    assert issue["axis_jump"] == pytest.approx(expected, abs=1e-12)
    assert issue["left"]["pipes"][0]["axis_elevation"] == issue["right"]["pipes"][0]["axis_elevation"] == 10.


def test_plan_sharp_join_checks_actual_offset_axis_xy_without_rejecting_offset_zero():
    value, n, a = pipe_input("pipe_axis", second_grade=0.)
    n["alignment"] = NetworkAlignment([
        {"kind": "line", "station_start": 100., "station_end": 105., "length": 5., "start_xy": [0., 0.], "end_xy": [5., 0.], "tangent_angle": 0.},
        {"kind": "line", "station_start": 105., "station_end": 110., "length": 5., "start_xy": [5., 0.], "end_xy": [5., 5.], "tangent_angle": math.pi / 2}], [], start_station=100.)
    a["section"]["pipe_spacing"] = .2
    for p, u in zip(a["section"]["pipes"], (-1., 1.)): p["offset"] = u
    report = inspect_pipe_axis_continuity(value)
    assert len(report["diagnostics"]) == 2
    for issue in report["diagnostics"]:
        assert issue["axis_jump"] == 0. and issue["offset_jump"] == 0.
        assert issue["plan_axis_jump"] == pytest.approx(math.sqrt(2))
        assert issue["left_axis_xy"] != issue["right_axis_xy"]
    a["section"]["pipes"] = [a["section"]["pipes"][0]]; a["section"]["pipes"][0]["offset"] = 0.
    assert require_pipe_axis_continuity(value)["valid"]


@pytest.mark.parametrize("reference", ["pipe_axis", "common_outer_bottom", "inner_invert"])
@pytest.mark.parametrize("curvature", [-.1, 0., .1])
@pytest.mark.parametrize("grade", [-.4, 0., .4])
@pytest.mark.parametrize("lining", [0., .05])
def test_fast_limits_equal_public_actual_section_structure_for_all_datums_curvatures_grades_and_lining(reference, curvature, grade, lining):
    from 土石方计算.services.section_geometry import section_structure
    value, n, a = pipe_input(reference)
    a["design_profile"] = normalize_design_profile([(100., 5.), (110., 5. + 10 * grade)], reference=reference)
    for p, u in zip(a["section"]["pipes"], (-2., 2.)):
        p.update(offset=u, lining_thickness=lining, lining_material="concrete")
    if curvature:
        sign = math.copysign(1., curvature)
        n["alignment"] = NetworkAlignment([{"kind": "arc", "station_start": 100., "station_end": 110., "length": 10.,
            "center_xy": [0., sign * 10.], "radius": 10., "start_angle": -sign * math.pi / 2,
            "sweep_angle": sign}], [], start_station=100.)
    report = require_pipe_axis_continuity(value)
    for limit in report["limits"]:
        s = limit["station"]
        exact = section_structure(a, elevation=5. + grade * (s - 100.), slope=grade, station=s,
                                  side=limit["side"], plan_curvature=curvature, arc_segments=256)
        for expected, actual in zip(exact["pipes"], limit["pipes"]):
            for key in ("axis_elevation", "outer_top", "outer_bottom", "offset", "outer_diameter"):
                assert actual[key] == pytest.approx(expected[key], abs=2e-12, rel=1e-13)


@pytest.mark.parametrize("reference", ["common_outer_bottom", "pipe_axis", "inner_invert"])
def test_constant_grade_and_smooth_real_vertical_arc_are_valid(reference):
    value, _, a = pipe_input(reference)
    a["design_profile"] = normalize_design_profile([(100., 5.), (110., 7.)], reference=reference)
    assert require_pipe_axis_continuity(value)["valid"]
    a["design_profile"] = normalize_design_profile({"reference": reference, "elements": [
        {"kind": "arc", "station_start": 100., "station_end": 105., "center_station": 105.,
         "center_elevation": -12., "radius": 20., "branch": 1},
        {"kind": "line", "station_start": 105., "station_end": 110., "z_start": 8., "slope": 0.}]})
    assert require_pipe_axis_continuity(value)["valid"]


def test_equal_absolute_grades_do_not_invent_axis_elevation_jump():
    value, _, a = pipe_input()
    a["design_profile"] = normalize_design_profile([(100., 4.), (105., 5.), (110., 4.)], reference="common_outer_bottom")
    assert require_pipe_axis_continuity(value)["valid"]


def test_unknown_dimensions_missing_profile_and_unsupported_algorithm_keep_distinct_codes():
    value, n, a = pipe_input()
    a["section"] = {}
    assert inspect_pipe_axis_continuity(value)["diagnostics"][0]["code"] == "pipe_axis_validation_input"
    value, n, a = pipe_input(); a.pop("design_profile")
    assert inspect_pipe_axis_continuity(value)["diagnostics"][0]["code"] == "missing_profile"
    value, n, a = pipe_input(); bend_at_105(n)
    a["design_profile"] = normalize_design_profile({"reference": "pipe_axis", "elements": [
        {"kind": "arc", "station_start": 100., "station_end": 110., "center_station": 110.,
         "center_elevation": -12., "radius": 20., "branch": 1}]})
    report = inspect_pipe_axis_continuity(value)
    assert report["diagnostics"][0]["code"] == "unsupported_coupled_pipe_curve"
    assert report["diagnostics"][0]["original_diagnostics"][0]["station"] == 105.


@pytest.mark.parametrize("outside", ["exposed", "elevated", "disabled", "pit", "tunnel"])
def test_unmeasured_objects_do_not_block_valid_current_range(outside):
    value, _, a = pipe_input()
    if outside in {"exposed", "elevated"}: a["construction"]["installation_mode"] = outside
    elif outside == "disabled": a["enabled"] = False
    else: a["section_type"] = "box_foundation" if outside == "pit" else "arch_tunnel"
    value["networks"].extend(inputs()["networks"])
    assert require_pipe_axis_continuity(value)["valid"]
    if outside in {"exposed", "elevated"}:
        assert not inspect_pipe_axis_continuity(value, scope="all")["valid"]


def test_explicit_parameter_split_joint_is_checked_without_linking_other_objects():
    value, n, a = pipe_input(second_grade=0., multi=False)
    a["station_end"] = 105.; a["asset_id"] = "A-100.000-105.000"; a["parent_asset_id"] = "A"
    b = deepcopy(a); b.update(asset_id="A-105.000-110.000", station_start=105., station_end=110.)
    b["design_profile"] = normalize_design_profile([(105., 6.), (110., 6.)], reference="common_outer_bottom")
    n["assets"].append(b)
    report = inspect_pipe_axis_continuity(value)
    assert len(report["diagnostics"]) == 1 and report["diagnostics"][0]["axis_jump"] == 1.
    assert report["diagnostics"][0]["other_asset_id"] == b["asset_id"]
    for item in (a, b): item.pop("source_identity"); item.pop("parent_asset_id")
    assert require_pipe_axis_continuity(value)["valid"]
    a["parent_asset_id"] = b["parent_asset_id"] = "A"
    assert not inspect_pipe_axis_continuity(value)["valid"]


def test_actual_ui_parameter_split_preserves_source_and_detects_two_real_joints(ui, monkeypatch):
    app, create, _, warnings = ui; panel = create(); value, n, a = pipe_input(second_grade=0., multi=False)
    panel._inputs = value; panel._refresh_assets(); original_identity = a["source_identity"]
    def edit(dialog):
        assert isinstance(dialog, AssetParameterDialog)
        dialog.start.setText("102"); dialog.end.setText("108")
        # Change the wall too so this is a real dimensional change, not just
        # a relabelled diameter. The net hydraulic diameter stays untouched.
        dialog.pipe_table.item(0, 1).setText("1.4")
        dialog.pipe_table.item(0, 2).setText("200")
        dialog.accept(); return dialog.result()
    monkeypatch.setattr(AssetParameterDialog, "exec", edit)
    panel.edit_parameters(); wait_for(app, lambda: not panel.runner.isRunning())
    rows = panel._inputs["networks"][0]["assets"]
    assert [(r["station_start"], r["station_end"]) for r in rows] == [(100., 102.), (102., 108.), (108., 110.)]
    assert all(r["source_identity"] == original_identity for r in rows)
    assert panel.selected_asset()[1]["station_start"] == 102.
    report = inspect_pipe_axis_continuity(panel._inputs)
    assert [d["station"] for d in report["diagnostics"]] == [102., 108.]
    assert [d["axis_jump"] for d in report["diagnostics"]] == pytest.approx([.1, -.1])
    assert not warnings


def test_cancellation_is_not_misreported_as_invalid_geometry():
    value, _, _ = pipe_input()
    with pytest.raises(InterruptedError): inspect_pipe_axis_continuity(value, cancelled=lambda: True)


def test_checked_public_calculation_rejects_before_using_terrain_and_valid_passes(ui, terrain_file):
    value, _, _ = pipe_input()
    with pytest.raises(PipeAxisContinuityError): calculate_checked_workbench(None, value)
    app, create, _, _ = ui; p = create(); p.load_terrain_path(terrain_file)
    wait_for(app, lambda: not p.runner.isRunning())
    value, _, a = pipe_input("pipe_axis", multi=False, second_grade=0.)
    result, payload = calculate_checked_workbench(p._tin, value)
    from 土石方计算.services.network_section_calculator import section_result_publishable
    assert payload["status"] == "READY" and section_result_publishable(payload)
    assert payload["validation"]["fixed_spacing_complete"] and not payload["validation"]["convergence_checked"]
    assert payload["inputs"]["workbench"]["networks"][0]["assets"][0]["design_profile"] == a["design_profile"]


@pytest.fixture
def grade_terrain(tmp_path):
    path = tmp_path / "真实坡变.npz"
    points = np.array([[0., -30., 10.], [5., -30., 10.], [10., -30., 10.5],
                       [0., 30., 10.], [5., 30., 10.], [10., 30., 10.5]])
    with path.open("wb") as stream:
        np.savez(stream, points=points, triangles=np.array([[0, 1, 4], [0, 4, 3], [1, 2, 5], [1, 5, 4]]))
    return path


def test_real_generated_preview_keeps_samples_but_refuses_actual_grade_jump(ui, grade_terrain):
    app, create, _, _ = ui; p = create(); p.load_terrain_path(grade_terrain)
    wait_for(app, lambda: not p.runner.isRunning())
    value, n, a = pipe_input(multi=False, second_grade=0.)
    preview = generate_cover_profile(p._tin, n["alignment"], [{"inner_diameter": 1., "outer_diameter": 1.2,
        "wall_thickness": .1, "material": "steel"}], cover_depth=3., sample_step=5.)
    assert preview["valid"]
    before = deepcopy(preview); checked = assess_cover_preview(n, a, preview)
    assert not checked["valid"] and preview == before
    assert checked["samples"] == before["samples"] and checked["design_profile"] == before["design_profile"]
    issue = next(d for d in checked["diagnostics"] if d["code"] == "pipe_axis_transition_undefined" and d["station"] == 105.)
    assert issue["station"] == 105. and abs(issue["axis_jump"]) > .002
    xs, ys = cover_preview_series(checked, 0, "axis_elevation")
    indices = [i for i, x in enumerate(xs) if x == 105.]
    assert [ys[i] for i in indices] == pytest.approx([issue["left_axis_elevation"], issue["right_axis_elevation"]])
    assert math.isnan(xs[indices[0] + 1])
    with pytest.raises(PipeAxisContinuityError): apply_checked_cover_preview(n, a, preview, confirmed=True)


@pytest.mark.parametrize("forge_accept", [False, True])
def test_real_qt_preview_breaks_axes_disables_confirmation_and_cannot_force_accept(ui, grade_terrain, monkeypatch, forge_accept):
    from app_渠系计算前端.earthwork.pipe_preview_chart import PipePreviewChart
    app, create, _, warnings = ui; p = create(); p._inputs = inputs(True)
    a = p._inputs["networks"][0]["assets"][0]
    # Parallel pipes use the exact common-bottom axis. A single centered
    # pipe now uses a continuous engineering axis across this grade change.
    a["section"]["pipes"] *= 2
    a["section"].update(pipe_count=2, pipe_spacing=.5)
    a["construction"].update(burial_mode="cover_depth", cover_depth=3.)
    p._refresh_assets(); p.load_terrain_path(grade_terrain); wait_for(app, lambda: not p.runner.isRunning())
    before = deepcopy(a); viewed = []
    def execute(dialog):
        assert dialog.windowTitle() == "管顶埋深生成预览"
        button = dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.Ok)
        assert not button.isEnabled()
        labels = [w.text() for w in dialog.findChildren(QLabel)]
        assert any("K105." in text and "跳变" in text for text in labels)
        chart = dialog.findChild(PipePreviewChart)
        ground, = chart._ground
        assert (ground[0].x(), ground[0].y(), ground[-1].x(), ground[-1].y()) == pytest.approx((100., 10., 110., 10.5))
        ends_at_jump = [line[-1].y() for line in chart._design if line[-1].x() == 105.]
        starts_at_jump = [line[0].y() for line in chart._design if line[0].x() == 105.]
        assert len(ends_at_jump) == len(starts_at_jump) == 2
        assert all(abs(left - right) > .001 for left, right in zip(ends_at_jump, starts_at_jump, strict=True))
        viewed.append(True)
        return QDialog.Accepted if forge_accept else QDialog.Rejected
    monkeypatch.setattr(QDialog, "exec", execute)
    p.generate_cover(); wait_for(app, lambda: not p.runner.isRunning())
    assert viewed and a["design_profile"] == before["design_profile"] and not a["cover_preview_confirmed"]
    assert not p._valid and not p.file_delivery_button.isEnabled() and not warnings
    if forge_accept: assert "跳变" in p.messages.toPlainText()


def test_loaded_ready_history_and_stale_valid_flag_cannot_export_undefined_axis(ui, terrain_file, tmp_path):
    p = ready(ui, terrain_file); payload = deepcopy(p._result)
    value, _, _ = pipe_input(); payload["inputs"]["workbench"] = value
    reviewed = ui[1](); reviewed.load_result(payload)
    assert reviewed._records and reviewed._result["sections"] == payload["sections"]
    assert not reviewed._valid and not reviewed.file_delivery_button.isEnabled()
    assert "管轴连接校核" in reviewed.messages.toPlainText()
    saved = reviewed.to_project_dict(); saved["result_status"] = "READY"
    reopened = ui[1](); reopened.from_project_dict(saved)
    assert reopened._records and not reopened._valid and not reopened.file_delivery_button.isEnabled()
    reopened._valid = True
    target = tmp_path / "旧成果.json"; target.write_bytes(b"old")
    with pytest.raises(PipeAxisContinuityError): reopened.export_to(target)
    assert target.read_bytes() == b"old" and not reopened._valid
    with pytest.raises(PipeAxisContinuityError): require_result_pipe_axis_continuity(payload)


def test_old_generated_confirmation_bound_to_current_hash_still_requires_continuity(ui, terrain_file, monkeypatch):
    p = covered(ui, terrain_file, monkeypatch); n, a = p.selected_asset()
    a["design_profile"] = pipe_input(multi=False)[2]["design_profile"]
    a["cover_confirmation"]["profile_sha256"] = p._cover_profile_hash(a)
    assert a["cover_preview_confirmed"]
    assert not p._cover_confirmed(a, n, p._cover_request())
    p.auto_delivery.setChecked(False)
    p.start_calculation(); wait_for(ui[0], lambda: not p.runner.isRunning())
    assert p._valid, p.messages.toPlainText()
    owner, adopted = p.selected_asset()
    assert adopted["design_profile"] != a["design_profile"]
    assert p._cover_confirmed(adopted, owner, p._cover_request())
    assert inspect_pipe_axis_continuity(p._inputs)["valid"]


def test_real_qt_actual_first_axis_import_checks_derived_multiple_pipes(ui, monkeypatch):
    app, create, _, warnings = ui; p = create(); value, _, a = pipe_input("pipe_axis")
    p._inputs = value; p._refresh_assets(); before = deepcopy(a)
    def execute(dialog):
        _, _, _, confirm = profile_controls(dialog)
        QTest.mouseClick(confirm, Qt.LeftButton); return dialog.result()
    monkeypatch.setattr(QDialog, "exec", execute)
    p.import_profile()
    assert a == before and warnings and "第2根管" in warnings[-1] and "跳变" in warnings[-1]


def test_exposed_view_shows_two_limits_disconnected_without_blocking_other_calculation(ui, terrain_file):
    app, create, _, _ = ui; p = ready(ui, terrain_file)
    value, n, a = pipe_input("pipe_axis"); a["construction"]["installation_mode"] = "elevated"
    n["network_id"] = "outside"; a["asset_id"] = "outside"
    p._inputs["networks"].append(n); p._refresh_assets(); p.table.selectRow(1)
    p.query_station(); wait_for(app, lambda: not p.runner.isRunning())
    assert p._valid and "只读轴线核对" in p.messages.toPlainText()
    p.view_combo.setCurrentIndex(p.view_combo.findData("profile")); app.processEvents()
    line = next(l for l in p.figure.axes[0].lines if l.get_label() == "管2管轴")
    assert np.isnan(line.get_xdata()).any()
    assert require_pipe_axis_continuity(p._inputs)["valid"]


def test_real_qt_deferred_or_disabled_missing_geometry_objects_do_not_block_channel(ui, terrain_file):
    app, create, _, warnings = ui; p = create(); p._inputs = inputs()
    assets = p._inputs["networks"][0]["assets"]
    for index, (stype, kind, enabled, installation) in enumerate([
        ("box_foundation", "gate", True, None), ("rectangular_pit", "pit", True, None),
        ("circular_siphon", "pressure_pipe", False, "buried"),
        ("arch_tunnel", "tunnel", True, None),
        ("circular_siphon", "pressure_pipe", True, "elevated")]):
        assets.append({"asset_id": f"excluded-{index}", "name": f"延期/只读{index}", "section_type": stype,
                       "kind": kind, "enabled": enabled, "station_start": 100., "station_end": 110.,
                       "section": {}, "construction": {"burial_mode": "cover_depth", "installation_mode": installation}})
    p._inputs["pits"] = [{"asset_id": "independent-pit", "section_type": "rectangular_pit", "kind": "pit", "section": {}, "construction": {}}]
    p._refresh_assets(); p.load_terrain_path(terrain_file); wait_for(app, lambda: not p.runner.isRunning())
    QTest.mouseClick(p.calculate_button, Qt.LeftButton); wait_for(app, lambda: not p.runner.isRunning())
    assert p._valid and p._result["status"] == "READY", p.messages.toPlainText()
    assert {r["asset_id"] for r in p._result["sections"]} == {"A"}
    assert len(p._result["excluded_assets"]) == 6 and not warnings


def test_actual_axis_can_be_saved_as_dimension_pending_draft_but_never_calculated(ui, terrain_file, monkeypatch):
    app, create, _, warnings = ui; p = create(); p._inputs = inputs(True)
    a = p._inputs["networks"][0]["assets"][0]; a["section"] = {"pipes": [{"material": "steel"}]}
    p._refresh_assets()
    def execute(dialog):
        table, _, _, confirm = profile_controls(dialog); table.item(0, 1).setText("7")
        QTest.mouseClick(confirm, Qt.LeftButton); return dialog.result()
    monkeypatch.setattr(QDialog, "exec", execute); p.import_profile()
    assert a["design_profile"]["elements"][0]["z_start"] == 7.
    assert a["construction"]["burial_mode"] == "actual_axis" and not p._valid
    assert "尺寸待补齐" in p.messages.toPlainText() and not warnings
    p.load_terrain_path(terrain_file); wait_for(app, lambda: not p.runner.isRunning())
    p.start_calculation(); wait_for(app, lambda: not p.runner.isRunning())
    assert not p._valid and not p._result and not p.file_delivery_button.isEnabled()
    detail = p.feedback.message_label.text()
    assert any(term in detail for term in ("尺寸", "外径", "壁厚", "管径", "待补")), (detail, p.messages.toPlainText())
