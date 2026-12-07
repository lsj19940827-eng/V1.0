from copy import deepcopy
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
import numpy as np
from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QApplication, QDialog

from app_渠系计算前端.earthwork.aqueduct_body_dialog import AqueductBodyDialog
from app_渠系计算前端.earthwork.aqueduct_substructure_dialog import AqueductSubstructureDialog
from tests.workspace_history_host import undo_project, workspace_with_history
from tests.test_aqueduct_foundation_pit_quantities import flat_ground
from tests.test_aqueduct_frame_generation import asset, weathering_layout
from tests.test_aqueduct_parametric_workbench import measured_route
from 土石方计算.services.aqueduct_body_supports import (
    body_frame_stations, body_joint_stations, body_support_depths, spans_from_frame_stations,
    unmatched_support_stations,
)
from 土石方计算.models.terrain import TINModel
from 土石方计算.services.aqueduct_frames import frame_sources_changed, validate_aqueduct_frame_generation
from 土石方计算.services.workbench_calculator import calculate_workbench, prepare_workbench_inputs


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def bridge():
    part = asset()
    part.update(section_type="aqueduct_u", station_end=153.)
    part["profile_points"][-1]["station"] = 153.
    part["section"]["aqueduct_body"] = {
        "template_id": "SZ1", "station_start": 100., "station_end": 153., "spans": [15., 15., 15., 8.],
        "overrides": {"TieMode": 3, "TiePitch": 1.44},
    }
    return part


def with_columns(part, stations):
    part["section"]["aqueduct_frame_layout"] = {"generated_snapshot": {"columns": [
        {"station": station, "column_id": side} for station in stations for side in ("left", "right")]}}
    return part


def test_station_comparison_respects_slices_offsets_and_millimetre_tolerance(app, monkeypatch):
    monkeypatch.setattr("app_渠系计算前端.earthwork.aqueduct_widgets.confirm_aqueduct_change", lambda *_: True)
    part = with_columns(bridge(), [100., 115., 128., 144., 153.])
    part.update(station_offset=2000., station_start=2116., station_end=2148.)
    assert body_joint_stations(part) == [2130., 2145.]
    assert body_frame_stations(part) == [128., 144.]
    assert unmatched_support_stations(part) == ([2130., 2145.], [2128., 2144.])
    assert spans_from_frame_stations(part, 100., 153.) == [15., 13., 16., 9.]
    body_editor = AqueductBodyDialog(part)
    body_editor.sync_button.click()
    assert body_editor._config["spans"] == [15., 13., 16., 9.]
    assert body_editor.table.item(0, 0).toolTip() == "K2+116.000 ～ K2+128.000"
    assert body_editor.view._span["span_start"] == 2115. and body_editor.view._span["span_end"] == 2128.
    body_editor.close()
    frame_editor = AqueductSubstructureDialog(part, flat_ground(), station_prefix="渠")
    frame_editor.include_ends.setChecked(False)
    frame_editor.read_body_stations()
    assert frame_editor.stations_edit.toPlainText().splitlines() == ["渠2+130.000", "渠2+145.000"]
    frame_editor.close()
    with_columns(part, [116., 129.999, 145.001, 148.])
    assert unmatched_support_stations(part) == ([], [])
    part.update(station_start=2130., station_end=2145.)
    assert body_joint_stations(part) == []


def test_single_span_and_independent_end_depths_keep_manual_frame_settings(app):
    part = bridge()
    cfg = part["section"]["aqueduct_body"]
    cfg.update(spans=[53.], overrides={"EndLink": 0, "EndOn_2": 0, "BottomOn": 0})
    depths = body_support_depths(part)
    assert [value for _, value in depths] == pytest.approx([.70, .15])
    assert [name for name, _ in depths] == ["起端端肋底至净渠底", "末端槽底厚"]
    cfg["overrides"]["BottomOn"] = 1
    assert body_support_depths(part)[1][1] == .3
    dialog = AqueductSubstructureDialog(part, flat_ground())
    try:
        dialog.rib_edit.setText("0.94")
        dialog.include_ends.setChecked(False)
        dialog.read_body_stations()
        assert not dialog.stations_edit.toPlainText()
        assert not dialog.ok.isEnabled()
        assert dialog.rib_edit.text() == "0.94"
        assert "没有中间支承" in dialog.status_label.text()
    finally:
        dialog.close()
    ordinary = AqueductSubstructureDialog(asset(), flat_ground())
    assert not ordinary.body_stations_button.isEnabled()
    ordinary.close()


def test_internal_joints_generate_columns_and_footings_with_explicit_design(app):
    part = bridge()
    settings = weathering_layout()
    settings.update(mode="interval", station_start=108., station_end=145., spacing=12.,
                    invert_to_column_top_m=.96, foundation={
                        "enabled": True, "length_m": 2., "width_m": 2., "grade": "C25", "material": "concrete",
                        "pit_construction": {**{f"working_space_{side}": .2 for side in ("left", "right", "front", "back")},
                                             **{f"excavation_slope_{side}": slope for side, slope in
                                                (("left", .5), ("right", .5), ("front", 0.), ("back", 0.))},
                                             "bedding_thickness": 0., "bedding_extension": 0.}})
    part["section"]["aqueduct_frame_layout"] = settings
    original = deepcopy(part)
    terrain = TINModel(np.array([[-10., -20., 6.], [65., -20., 6.], [65., 20., 6.], [-10., 20., 6.]]),
                       np.array([[0, 1, 2], [0, 2, 3]]))
    route = measured_route(100., 153.)
    from 土石方计算.services.aqueduct_frames import generate_aqueduct_frames
    settings = {**settings, "mode": "explicit", "stations": body_joint_stations(part)}
    validated = generate_aqueduct_frames(part, terrain, layout=settings, alignment=route)
    validate_aqueduct_frame_generation(validated, terrain, alignment=route)
    snapshot = validated["section"]["aqueduct_frame_layout"]["generated_snapshot"]
    for key in ["columns", "foundations"]:
        assert [row["station"] for row in snapshot[key]] == [115., 115., 130., 130., 145., 145.]
    assert sum(row["foundation_volume_m3"] for row in snapshot["foundations"]) == pytest.approx(19.2)
    assert unmatched_support_stations(validated) == ([], [])
    inputs = {"networks": [{"network_id": "TEST", "alignment": route, "assets": [validated]}]}
    _, payload = calculate_workbench(terrain, inputs,
                                     accuracy={"profile_step": 20., "arc_segments": 32})
    pits = [row for row in payload["rows"] if row.get("generated_aqueduct_foundation")]
    assert len(pits) == len({row["parent_component_id"] for row in pits}) == 6
    # Depth 1.6 m, width grows from 2.4 to 4 m, length 2.4 m. Each pit contains 0.8 m of pier.
    cut = 1.6 * (2.4 + 4.) / 2 * 2.4
    for pit in pits:
        assert pit["excavation_volume"] == pytest.approx(cut)
        assert pit["concrete_volume"] == pytest.approx(3.2)
        assert pit["backfill_volume"] == pytest.approx(cut - 3.2 - .8*.4*.5)
    assert [(r["span_start"], r["span_end"]) for r in payload["aqueduct_body_spans"]] == [
        (100., 115.), (115., 130.), (130., 145.), (145., 153.)]
    # Editing the actual normalized working copy must preserve original route XY, profile levels and IDs.
    _, network, _ = prepare_workbench_inputs(terrain, inputs)
    shifted = network["assets"][0]
    assert shifted["station_offset"] == -100.
    normalized = AqueductSubstructureDialog(shifted, terrain, alignment=route)
    try:
        normalized.include_ends.setChecked(False)
        normalized.read_body_stations()
        assert normalized.stations_edit.toPlainText().splitlines() == ["K0+015.000", "K0+030.000", "K0+045.000"]
        assert normalized.layout_values()["stations"] == [115., 130., 145.]
        assert validated["section"]["aqueduct_frame_layout"]["generated_snapshot"] == snapshot
        assert part == original
    finally:
        normalized.close()


@pytest.mark.parametrize("configured", [True, False])
def test_empty_frame_configuration_is_counted_in_both_summaries(app, configured):
    part = bridge()
    if configured:
        with_columns(part, [])
    assert unmatched_support_stations(part) == (([115., 130., 145.] if configured else []), [])
    board = workspace_with_history(inputs={"networks": [{"network_id": "n", "assets": [part],
                                      "alignment": measured_route(100., 153.).to_dict()}]})
    board.use_workbench_navigation()
    board.show()
    try:
        app.processEvents()
        body_notice = board.parameter_scroll.widget().findChild(type(board.frame_alignment), "bodyFrameAlignment")
        assert body_notice.isVisible() == configured
        board.aqueduct_component_choice.setCurrentIndex(board.aqueduct_component_choice.findData("columns"))
        assert board.frame_alignment.isVisible() == configured
        if configured:
            for notice in (body_notice, board.frame_alignment):
                assert "槽身跨界（3 处）与当前排架柱位（0 排）未对齐" in notice.summary.text()
    finally:
        board.dispose_workspace()
        board.runner.wait(3000)
        board.close()
        board.deleteLater()
        app.sendPostedEvents(None, QEvent.DeferredDelete)


def test_both_workbench_summaries_open_an_uncommitted_sync_draft(app, monkeypatch):
    monkeypatch.setattr("app_渠系计算前端.earthwork.aqueduct_widgets.confirm_aqueduct_change", lambda *_: True)
    part = with_columns(bridge(), [114., 130., 145.])
    route = measured_route(100., 153.)
    board = workspace_with_history(inputs={"networks": [{"network_id": "n", "assets": [part],
                                                           "alignment": route.to_dict()}]},
                                     terrain=flat_ground())
    board.use_workbench_navigation()
    board.show()
    try:
        app.processEvents()
        contents = board.parameter_scroll.widget()
        body_notice = contents.findChild(type(board.frame_alignment), "bodyFrameAlignment")
        assert body_notice.isVisible() and "115" in body_notice.summary.text() and "114" in body_notice.summary.text()
        assert "槽身跨界（3 处）与当前排架柱位（3 排）未对齐" in body_notice.summary.text()
        def frame_draft(dialog):
            assert {115., 130., 145.}.issubset(dialog.layout_values()["stations"])
            return QDialog.Rejected
        monkeypatch.setattr(AqueductSubstructureDialog, "exec", frame_draft)
        body_notice.synchronize.emit("columns")
        assert board.frame_alignment.isVisible()
        def body_draft(dialog):
            assert dialog._config["spans"] == [14., 16., 15., 8.]
            return QDialog.Rejected
        monkeypatch.setattr(AqueductBodyDialog, "exec", body_draft)
        board.frame_alignment.synchronize.emit("body")
        assert board._aqueduct_component_kind() == "body"
        assert board._current_part()["section"]["aqueduct_body"] == part["section"]["aqueduct_body"]
        assert not board.project_host.edit_history.undo
    finally:
        board.dispose_workspace()
        board.runner.wait(3000)
        board.close()
        board.deleteLater()
        app.sendPostedEvents(None, QEvent.DeferredDelete)
