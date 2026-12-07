from test_support.pipe_profile_form import PipeProfileSourcesDialog
from copy import deepcopy
import json

import ezdxf
import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QDialog, QFileDialog

from app_渠系计算前端.earthwork.pipe_profile_sources import (
    DxfProfileMappingDialog, PipeProfileSourcesWidget, profile_source_label,
)
from test_section_workbench_ui import inputs, terrain_file, ui, wait_for
from 土石方计算.services.design_profiles import evaluate_profile


def dxf(path, curves, *, units=6):
    doc=ezdxf.new()
    doc.header["$INSUNITS"]=units
    for layer,points in curves:
        doc.modelspace().add_lwpolyline(points,format="xyb",dxfattribs={"layer":layer})
    doc.saveas(path)
    return str(path)


def test_dxf_declared_millimetres_and_manual_unit_are_reported_at_the_curve(ui, tmp_path):
    from PySide6.QtWidgets import QComboBox

    drawing = dxf(tmp_path / "毫米纵断面.dxf", [("管轴", [(100000, 8000, 0), (110000, 9000, 0)])], units=4)
    dialog = DxfProfileMappingDialog(inputs(pipe=True), ("N", "A"), [drawing])
    try:
        assert "已按图纸标注毫米自动换算为米" in dialog.table.item(0, 0).text()
        assert dialog.table.item(0, 1).text() == "100.000 ～ 110.000"
        dialog.unit_options.click()
        units = next(combo for combo in dialog.findChildren(QComboBox) if combo.findData("mm") >= 0)
        assert units.currentText() == "毫米（mm）"
        units.setCurrentIndex(units.findData("cm"))
        assert "按所选单位厘米读取" in dialog.table.item(0, 0).text()
        assert dialog.table.item(0, 1).text() == "1000.000 ～ 1100.000"
    finally:
        dialog.close()


def test_inline_source_draft_restores_for_its_own_object_and_only_adopts_explicitly(ui):
    data = inputs(pipe=True)
    other = deepcopy(data["networks"][0])
    other.update(network_id="M", name="M")
    data["networks"].append(other)
    original = deepcopy(data["networks"][0]["assets"][0])
    widget = PipeProfileSourcesWidget()
    reopened = PipeProfileSourcesWidget()
    changes = []
    widget.draft_changed.connect(lambda: changes.append(widget.first_unapplied_edit()))
    try:
        widget.set_context(data, selected=("N", "A"))
        assert not changes and widget.object_choice.count() == 1
        widget.source.select("cover")
        widget.depth.setValue(3.5)
        assert widget.first_unapplied_edit() == ("N", "A")
        saved = json.loads(json.dumps(widget.export_drafts()))

        widget.set_context(data, selected=("M", "A"))
        assert widget.source.currentData() != "cover"
        assert widget.first_unapplied_edit() == ("N", "A")
        assert widget.cancel.isHidden()
        reopened.restore_drafts(saved)
        assert reopened.first_unapplied_edit(data) == ("N", "A")
        assert reopened.first_unapplied_edit({}) is None
        reopened.set_context(data)
        assert reopened.first_unapplied_edit() == ("N", "A")
        reopened.set_context(data, selected=("N", "A"))
        assert reopened.source.currentData() == "cover" and reopened.depth.value() == 3.5
        previewed = []
        adopted = []
        reopened.cover_preview_requested.connect(lambda *args: previewed.append(args))
        reopened.inputs_applied.connect(lambda *args: adopted.append(args))
        reopened._preview_cover()
        assert previewed[0][1] == ("N", "A")
        assert previewed[0][2]["construction"]["cover_depth"] == 3.5
        assert not adopted and reopened.first_unapplied_edit() == ("N", "A")
        reopened.apply.click()
        updated, selected = adopted[0]
        assert selected == ("N", "A") and reopened.first_unapplied_edit() is None
        assert updated["networks"][0]["assets"][0]["construction"]["cover_depth"] == 3.5
        assert updated["networks"][1]["assets"][0] == original
        assert data["networks"][0]["assets"][0] == original
    finally:
        widget.deleteLater()
        reopened.deleteLater()


def test_inline_profile_preview_draws_in_workbench_and_clears_on_selection(ui):
    app = ui[0]
    data = inputs(pipe=True)
    data["networks"][0]["assets"][0]["axis_source"] = "water_profile_real_elevation"
    widget = PipeProfileSourcesWidget()
    widget.resize(1100, 650)
    widget.set_context(data, selected=("N", "A"))
    widget.show()
    try:
        assert widget.focusProxy() is widget.source
        wait_for(app, lambda: bool(widget._preview.chart._design))
        assert widget._preview.isVisible() and not widget.findChildren(QDialog)
        assert widget._preview.width() > widget.apply.parentWidget().width()
        asset = data["networks"][0]["assets"][0]
        asset["construction"]["burial_mode"] = "cover_depth"
        widget.set_context(data, selected=("N", "A"))
        app.processEvents()
        controls = widget.apply.parentWidget()
        assert widget._preview.isHidden() and widget.apply.isVisible()
        assert controls.x() < 30 and controls.width() <= 640
        assert widget.apply.geometry().right() == widget.source.geometry().right()
        assert widget.apply.y() - widget.axis_length.geometry().bottom() < 20
        widget.set_context(data, selected=("N", "未知"))
        assert widget._preview.isHidden() and widget.source.isEnabled() is False
        assert widget.first_unapplied_edit() is None
    finally:
        widget.close()
        widget.deleteLater()


def test_inline_profile_retains_the_draft_location_within_a_shared_source_group(ui):
    from app_渠系计算前端.earthwork.pipe_construction_objects import profile_source_groups
    from app_渠系计算前端.earthwork.pipe_profile_mapping import profile_key
    from test_pipe_construction_objects import _three_pressure_runs

    data = _three_pressure_runs()
    scope, = profile_source_groups(data)
    network = data["networks"][1]
    member = profile_key(network, network["assets"][0])
    assert member != scope
    editor = PipeProfileSourcesWidget()
    try:
        editor.set_context(data, selected=member)
        editor.source.select("cover")
        editor.depth.setValue(3.5)
        saved = json.loads(json.dumps(editor.export_drafts()))
        assert editor.first_unapplied_edit(data) == scope and editor.draft_location(scope) == member
        editor.restore_drafts(saved)
        assert editor.first_unapplied_edit(data) == scope and editor.draft_location(scope) == member
        saved[0].pop("member")
        editor.restore_drafts(saved)
        assert editor.draft_location(scope) == scope
    finally:
        editor.deleteLater()


def test_explicit_source_scope_preserves_an_independent_group_draft_and_neighbor_axes(ui):
    from app_渠系计算前端.earthwork.pipe_construction_objects import profile_source_groups

    data = inputs(pipe=True)
    network = data["networks"][0]
    original = network["assets"][0]
    network["assets"] = [dict(deepcopy(original), asset_id=f"A-{start:.3f}-{end:.3f}", parent_asset_id="A",
                              station_start=start, station_end=end)
                         for start, end in ((100., 102.), (102., 108.), (108., 110.))]
    scope, = profile_source_groups(data)
    editor = PipeProfileSourcesWidget()
    received = []
    editor.inputs_applied.connect(lambda *args: received.append(args))
    try:
        editor.set_context(data, selected=scope)
        editor.source.select("cover")
        editor.depth.setValue(3.5)
        editor.set_context(data, selected=scope, exact=True)
        assert editor.source.currentData() != "cover"
        editor.source.select("cover")
        editor.depth.setValue(4.5)
        state = json.loads(json.dumps(editor.export_drafts()))
        assert len(state) == 2 and state[1]["exact"] is True
        editor.restore_drafts(state)
        editor.discard_draft(scope, exact=False)
        assert editor.first_unapplied_edit(data) == scope and editor.draft_is_exact(scope)
        editor.restore_drafts(state)
        editor.apply.click()
        updated, selected = received[0]
        assert selected == scope
        first, *neighbors = updated["networks"][0]["assets"]
        assert first["construction"]["cover_depth"] == 4.5
        assert neighbors == network["assets"][1:]
        assert editor.first_unapplied_edit(data) == scope and not editor.draft_is_exact(scope)
        editor.set_context(updated, selected=scope)
        assert editor.depth.value() == 3.5
    finally:
        editor.deleteLater()


@pytest.mark.parametrize("save_other_view", [False, True], ids=["profile-open", "terrain-open"])
def test_workbench_reopens_inline_profile_and_calculation_returns_to_its_draft(
        ui, tmp_path, monkeypatch, save_other_view, terrain_file):
    from app_渠系计算前端.earthwork.workbench_panel import serialize_inputs
    from app_渠系计算前端.project_codec import ProjectCodec
    from atomic_json import atomic_write_json

    app, create, _, warnings = ui
    panel = create()
    panel._inputs = inputs(pipe=True)
    network = panel._inputs["networks"][0]
    network["assets"][0]["axis_source"] = "water_profile_real_elevation"
    panel._refresh_assets()
    panel.resize(1216, 875)
    panel.show()
    app.processEvents()

    from test_pipe_construction_workflow import open_pipe_profile
    open_pipe_profile(app, panel)
    wait_for(app, lambda: panel.section_views.currentWidget() is panel.pipe_profile_page)
    editor = panel.pipe_profile_editor
    wait_for(app, lambda: editor.isVisible() and bool(editor._preview.chart._design))
    before = serialize_inputs(panel._inputs)
    editor.source.select("cover")
    editor.depth.setValue(3.5)
    assert panel._workspace_has_draft() and serialize_inputs(panel._inputs) == before
    state = panel.to_project_dict()
    if save_other_view:
        # Projects written before the three-step flow could save a draft while viewing terrain.
        state["ui_state"]["workflow_step"] = 0
    path = tmp_path / "inline-profile.qxproj"
    atomic_write_json(path, {"version": "2.0", "earthwork_panel": state})
    reopened = create()
    reopened.from_project_dict(ProjectCodec.read(str(path))["earthwork_panel"])
    reopened.resize(1216, 875)
    reopened.show()
    app.processEvents()

    editor = reopened.pipe_profile_editor
    if save_other_view:
        assert reopened.workflow_stack.currentWidget() is reopened.source_page
        assert not editor.isVisible() and not editor._preview.runner.isRunning()
    else:
        assert reopened.section_views.currentWidget() is reopened.pipe_profile_page
        assert editor.isVisible() and editor.selected_key == ("N", "A")
    started = []
    monkeypatch.setattr(reopened, "_show_calculation_confirmation", lambda: started.append(True))
    monkeypatch.setattr(reopened, "_draft_leave_decision", lambda: "stay")
    reopened.results_page_button.click()
    app.processEvents()

    assert not started and not reopened.runner.isRunning()
    assert reopened.workflow_stack.currentWidget() is reopened.results_page
    assert reopened._workspace_has_draft() and serialize_inputs(reopened._inputs) == before
    reopened.start_calculation()
    assert reopened._workspace_has_draft() and not reopened.runner.isRunning()
    monkeypatch.setattr(reopened, "_draft_leave_decision", lambda: "apply")
    assert reopened._require_applied_workspace()
    reopened.results_page_button.click()
    assert not reopened._workspace_has_draft()
    assert reopened._inputs["networks"][0]["assets"][0]["construction"]["cover_depth"] == 3.5
    assert reopened.workflow_stack.currentWidget() is reopened.results_page
    reopened.section_page_button.click()
    assert reopened.workbench_calculate.text() == "确认算量范围 →"
    reopened.terrain_path.setText(str(terrain_file))
    reopened._refresh_workflow()
    reopened.workbench_calculate.click()
    assert reopened.workflow_stack.currentWidget() is reopened.results_page
    assert started == [True] and not warnings


def test_workbench_keeps_profile_open_after_a_dxf_repair_replaces_the_gap_id(ui):
    from 土石方计算.services.design_profiles import clip_design_profile
    from 土石方计算.services.imported_design_profiles import apply_asset_profile
    from 土石方计算.services.pipe_profile_partitions import partition_piece

    _, create, _, warnings = ui
    panel = create()
    panel._inputs = inputs(pipe=True)
    network = panel._inputs["networks"][0]
    original = network["assets"][0]
    gap = partition_piece(original, 104., 106., "pending")
    old_id = gap["asset_id"]
    network["assets"] = [partition_piece(original, 100., 104., "mapped"), gap,
                         partition_piece(original, 106., 110., "mapped")]
    panel._refresh_assets()
    pipe_item = panel._preparation_items[("N", "A")]
    assert pipe_item.childCount() == 3 and pipe_item.isExpanded()
    assert panel._show_pipe_source("N", old_id, exact=True)
    editor = panel.pipe_profile_editor
    assert editor.selected_key == ("N", old_id)

    updated = deepcopy(panel._inputs)
    reviewed_network = updated["networks"][0]
    repair = partition_piece(gap, 104., 105., "mapped")
    apply_asset_profile(repair, clip_design_profile(original["design_profile"], 104., 105.),
                        {"kind": "quantity_dxf"})
    reviewed_network["assets"][1:2] = [repair, partition_piece(gap, 105., 106., "pending")]
    editor._accept_inputs(updated)

    assert panel._pipe_source_entry("N", old_id) is None
    assert panel.section_views.currentWidget() is panel.pipe_profile_page
    assert panel._pipe_profile_member == ("N", repair["asset_id"])
    assert panel.selected_asset()[1]["asset_id"] == repair["asset_id"]
    assert not warnings


def test_pressure_multiline_route_with_open_tunnel_and_adjacent_parts(ui,tmp_path):
    data=inputs(pipe=True)
    network=data["networks"][0]
    first=network["assets"][0]
    first.update(station_end=104.,axis_source="water_profile_real_elevation")
    original=deepcopy(first["design_profile"])
    tunnel=dict(asset_id="T",name="无压隧洞",kind="tunnel",station_start=104.,station_end=106.,
                design_profile=deepcopy(original))
    second=deepcopy(first)
    second.update(asset_id="B",name="下游管道",station_start=106.,station_end=110.)
    network["assets"] += [tunnel,second]
    path=dxf(tmp_path/"输水线.dxf",[("管轴",[(100,8,0),(102,8,0)]),
              ("管轴",[(102,8,0),(104,8,0)]),
              ("隧洞",[(104,12,0),(106,12,0)]),
              ("管轴",[(106,4,0),(110,4,0)])],units=6)
    dialog=DxfProfileMappingDialog(data,("N","A"),[path])
    try:
        assert dialog.table.horizontalHeaderItem(0).text() == "文件 / 图层"
        assert dialog.table.item(0,0).text() == "输水线.dxf\n管轴"
        assert dialog.table.item(0,0).toolTip() == "输水线.dxf\n图层 管轴"
        assert dialog.table.columnCount() == 4
        assert all(unit == "m" and reference == "pipe_axis" for _, unit, _, reference in dialog._assignments())
        assert [c[0].currentData() for c in dialog.controls]==[("N","A"),("N","A"),None,("N","B")]
        assert "无压隧洞" in dialog.tunnels.text()
        assert dialog.table.item(2,1).text()=="104.000 ～ 106.000"
        assert dialog.apply.isEnabled(),dialog.status.text()
        dialog.apply.click()
        assert dialog.result()==QDialog.Accepted,dialog.status.text()
        a,t,b=dialog.updated_inputs["networks"][0]["assets"]
        assert a["water_profile_design_profile"]==original
        assert a["design_profile"]["station_end"]==104 and b["design_profile"]["station_start"]==106
        assert len(a["profile_source_file"]["curves"])==2
        assert a["profile_source_file"]["coordinate_units"] == "m"
        assert a["profile_source_file"]["declared_dxf_units"] == 6
        assert a["design_profile"]["reference"] == "pipe_axis"
        assert t==tunnel and evaluate_profile(b,107)[0]==4
        assert first["design_profile"]==original
    finally:dialog.close()


def test_siphons_select_many_files_by_name_and_review_before_committing(ui,tmp_path,monkeypatch):
    data=inputs(pipe=True)
    a=data["networks"][0]["assets"][0]
    a.update(kind="siphon",name="东沟倒虹吸")
    b=deepcopy(a)
    b.update(asset_id="B",name="西沟倒虹吸")
    data["networks"][0]["assets"].append(b)
    paths=[dxf(tmp_path/("纵断面_"+name+".dxf"),[("轴线",[(0,z,0),(12,z,0)])], units=6)
           for name,z in ((b["name"],6.),(a["name"],7.))]
    monkeypatch.setattr(QFileDialog,"getOpenFileNames",lambda *_:(paths,"DXF (*.dxf)"))
    def review(dialog):
        assert isinstance(dialog,DxfProfileMappingDialog)
        assert [c[0].currentData() for c in dialog.controls]==[("N","B"),("N","A")]
        assert dialog.drawing_layout is not None
        assert dialog.table.columnCount() == 4
        assert all(unit == "m" and reference == "pipe_axis" for _, unit, _, reference in dialog._assignments())
        dialog.apply.click()
        return dialog.result()
    monkeypatch.setattr(DxfProfileMappingDialog,"exec",review)
    sources=PipeProfileSourcesDialog(data,selected=("N","A"),initial_action="dxf")
    try:
        sources.files.click()
        assert sources.result()==QDialog.Accepted
        east,west=sources.updated_inputs["networks"][0]["assets"]
        assert evaluate_profile(east,102)[0]==7 and evaluate_profile(west,102)[0]==6
        assert east["pipe_profile_choice"]=="quantity_dxf" and west["siphon_axis_input"]["source"]["filename"].endswith("西沟倒虹吸.dxf")
        assert all(pipe["design_profile"]["reference"] == "pipe_axis" for pipe in (east, west))
        assert west["siphon_axis_input"]["source"]["declared_dxf_units"] == 6
        assert not a.get("siphon_axis_input")
    finally:sources.close()


def test_missing_span_and_same_station_alternatives_require_explicit_assignment(ui,tmp_path):
    data=inputs(pipe=True)
    path=dxf(tmp_path/"双线.dxf",[("管轴",[(100,8,0),(104,8,0)]),
             ("地面",[(100,14,0),(104,14,0)]),("管轴",[(106,8,0),(110,8,0)])])
    dialog=DxfProfileMappingDialog(data,("N","A"),[path])
    try:
        assert dialog.controls[0][0].currentData() is None and dialog.controls[1][0].currentData() is None
        combo=dialog.controls[0][0]
        combo.setCurrentIndex(combo.findData(("N","A")))
        assert not dialog.apply.isEnabled() and "缺口待补　K0+104.000 ～ K0+106.000" in dialog.status.text()
        assert dialog.updated_inputs is None
        dialog.keep_covered.setChecked(True)
        dialog.apply.click()
        assert dialog.result()==QDialog.Accepted,dialog.status.text()
        parts=dialog.updated_inputs["networks"][0]["assets"]
        assert [(p["station_start"],p["station_end"]) for p in parts]==[(100,104),(104,106),(106,110)]
        assert all(p["section_scheme_root_asset_id"]=="A" for p in parts)
        assert parts[0]["section"]==data["networks"][0]["assets"][0]["section"]
        assert parts[1]["pipe_profile_choice"]=="pending_gap" and parts[1]["enabled"] is False
        assert "design_profile" not in parts[1] and parts[1]["pipe_profile_partition"]["source_curves"]
        assert all(p["pipe_profile_choice"]=="quantity_dxf" for p in (parts[0],parts[2]))
        from 土石方计算.services.batch_cover_profiles import needs_cover_generation, prepare_batch_cover_profiles
        from 土石方计算.services.workbench_calculator import calculate_workbench, query_workbench_section
        from 土石方计算.models.terrain import TINModel
        import numpy as np
        tin=TINModel(points=np.array([[-30.,-30.,15.],[30.,-30.,15.],[30.,30.,15.],[-30.,30.,15.]]),
                     triangles=np.array([[0,1,2],[0,2,3]]))
        parts[1]["enabled"]=True  # The inclusion checkbox alone must not supply design elevations.
        assert not needs_cover_generation(parts[1],dialog.updated_inputs["networks"][0],{})
        prepared,report=prepare_batch_cover_profiles(tin,dialog.updated_inputs,asset_ids=[parts[1]["asset_id"]])
        assert not report["completed"] and "待补" in report["skipped"][0]["reason"]
        assert "design_profile" not in prepared["networks"][0]["assets"][1]
        section=query_workbench_section(tin,prepared,"N::A",105)
        assert section["skipped"] and section["skip_code"]=="pipe_profile_gap"
        _,payload=calculate_workbench(tin,dialog.updated_inputs,accuracy={"profile_step":1.})
        assert any(r.get("code")=="pipe_profile_gap" and (r["station_start"],r["station_end"])==(104,106)
                   for r in payload["excluded_assets"])
        repair=dxf(tmp_path/"补中间管段.dxf",[("轴线",[(104,8,0),(106,8,0)])])
        gap_key=("N",parts[1]["asset_id"])
        cover=PipeProfileSourcesDialog(dialog.updated_inputs,selected=gap_key,initial_action="cover")
        cover.apply.click()
        explicit_cover=cover.updated_inputs["networks"][0]["assets"][1]
        assert explicit_cover["pipe_profile_choice"]=="cover_depth" and explicit_cover["enabled"]
        complete=DxfProfileMappingDialog(dialog.updated_inputs,gap_key,[repair])
        assert complete.apply.isEnabled(),complete.status.text()
        complete.apply.click()
        recovered=complete.updated_inputs["networks"][0]["assets"][1]
        assert recovered["enabled"] and recovered["pipe_profile_choice"]=="quantity_dxf"
        assert recovered["pipe_profile_partition"]["coverage"]=="mapped"
    finally:dialog.close()


def test_preview_cover_keeps_source_and_explicit_adoption_can_return_to_water(ui):
    data=inputs(pipe=True)
    asset=data["networks"][0]["assets"][0]
    asset["axis_source"]="water_profile_real_elevation"
    original=deepcopy(asset)
    same=PipeProfileSourcesDialog(data)
    same.apply.click()
    assert same.result()==QDialog.Accepted and same.updated_inputs is None
    dialog=PipeProfileSourcesDialog(data,initial_action="cover")
    dialog.depth.setValue(3.5)
    dialog._preview_cover()
    assert dialog.cover_preview_key==("N","A") and dialog.updated_inputs is None
    assert dialog.cover_preview_asset["construction"]["cover_depth"]==3.5 and asset==original
    adopted=PipeProfileSourcesDialog(data,initial_action="cover")
    adopted.depth.setValue(3.5)
    adopted.apply.click()
    candidate=adopted.updated_inputs["networks"][0]["assets"][0]
    assert profile_source_label(candidate)=="管顶覆土 3.5 m"
    same=PipeProfileSourcesDialog(adopted.updated_inputs,initial_action="cover")
    same.apply.click()
    assert same.result()==QDialog.Accepted and same.updated_inputs is None
    restore=PipeProfileSourcesDialog(adopted.updated_inputs)
    restore.source.select("water")
    restore.apply.click()
    result=restore.updated_inputs["networks"][0]["assets"][0]
    assert result["design_profile"]==original["design_profile"] and profile_source_label(result)=="已沿用水面线纵断面"
    assert asset==original


def test_structure_form_only_displays_the_active_profile_and_conditional_finished_fill(ui):
    from PySide6.QtWidgets import QLabel
    from app_渠系计算前端.earthwork.workbench_parameters import AssetParameterDialog
    data=inputs(pipe=True)
    asset=data["networks"][0]["assets"][0]
    asset.update(pipe_profile_choice="quantity_dxf",profile_source_file={"filename":"东段管轴.dxf"})
    asset["construction"].update(burial_mode="actual_axis",cover_depth=3.7,target_mode="restore_terrain")
    original=deepcopy(asset["design_profile"])
    editor=AssetParameterDialog(asset)
    try:
        assert editor.findChild(QLabel,"constructionProfileSource").text()=="东段管轴.dxf"
        assert "construction.cover_depth" not in editor.fields and "construction.burial_mode" not in editor.combos
        final=editor.fields["construction.final_cover_depth"]
        assert final.isHidden()
        target=editor.combos["construction.target_mode"]
        target.setCurrentIndex(target.findData("cover_depth"))
        assert not final.isHidden()
        final.setText("0.8")
        editor.accept()
        assert editor.result()==QDialog.Accepted
        assert editor.asset["construction"]["cover_depth"]==3.7
        assert editor.asset["construction"]["final_cover_depth"]==.8
        assert editor.asset["design_profile"]==original
    finally:
        editor.close()


def test_legacy_segment_depths_survive_reopening_and_batch_construction(ui):
    from app_渠系计算前端.earthwork.workbench_panel import copied_construction
    data=inputs(pipe=True)
    asset=data["networks"][0]["assets"][0]
    segments=[{"station_start":100.,"station_end":104.,"cover_depth":1.8},
              {"station_start":104.,"station_end":110.,"cover_depth":3.2}]
    asset["construction"].update(burial_mode="cover_depth",cover_depth=2.5,cover_segments=segments)
    asset["parameter_sources"]={"construction.cover_depth":"用户覆盖：施工参数编辑"}
    dialog=PipeProfileSourcesDialog(data)
    assert dialog.source.currentData()=="cover" and dialog.depth.isHidden()
    assert "1.8 m" in dialog.status.text() and "3.2 m" in dialog.status.text()
    dialog.apply.click()
    assert dialog.result()==QDialog.Accepted and dialog.updated_inputs is None
    changed=PipeProfileSourcesDialog(data)
    changed.uniform_cover.setChecked(True)
    changed.depth.setValue(2.25)
    changed.apply.click()
    new=changed.updated_inputs["networks"][0]["assets"][0]
    assert new["construction"]["cover_depth"]==2.25 and "cover_segments" not in new["construction"]
    assert asset["construction"]["cover_segments"]==segments
    copied=copied_construction(new,asset,"type")
    assert not {"burial_mode","cover_depth","cover_segments","axis_confirmed"}.intersection(copied)


def test_source_without_a_saved_depth_offers_the_calculation_default(ui):
    from 土石方计算.services.batch_cover_profiles import DEFAULT_WORKBENCH_COVER_M
    data=inputs(pipe=True)
    data["networks"][0]["assets"][0]["construction"].pop("cover_depth",None)
    dialog=PipeProfileSourcesDialog(data,initial_action="cover")
    assert dialog.depth.value()==DEFAULT_WORKBENCH_COVER_M
    dialog.apply.click()
    assert dialog.updated_inputs["networks"][0]["assets"][0]["construction"]["cover_depth"]==DEFAULT_WORKBENCH_COVER_M


def test_inherited_partial_axis_is_reviewed_without_reimporting_cad(ui):
    from 土石方计算.services.batch_cover_profiles import needs_cover_generation
    from 土石方计算.services.design_profiles import clip_design_profile
    data=inputs(pipe=True)
    asset=data["networks"][0]["assets"][0]
    profile=asset.pop("design_profile")
    asset["water_profile_parts"]=[clip_design_profile(profile,100,104),clip_design_profile(profile,106,110)]
    assert not needs_cover_generation(asset,data["networks"][0],{})
    dialog=PipeProfileSourcesDialog(data)
    assert dialog.source.currentData()=="water_parts" and "缺口待补　K0+104.000 ～ K0+106.000" in dialog.status.text()
    assert not dialog.apply.isEnabled()
    dialog.confirm_water_parts.setChecked(True)
    dialog.apply.click()
    assert dialog.result()==QDialog.Accepted and dialog.selected_key!=("N","A")
    first,gap,second=dialog.updated_inputs["networks"][0]["assets"]
    assert profile_source_label(first)==profile_source_label(second)=="已沿用水面线纵断面"
    assert gap["pipe_profile_choice"]=="pending_gap" and not gap["enabled"]


def test_siphon_retained_axis_can_align_or_defer_from_source_page(ui,monkeypatch):
    from app_渠系计算前端.earthwork.siphon_profiles_dialog import SiphonProfilesDialog
    from 土石方计算.services.design_profiles import normalize_design_profile
    from 土石方计算.services.siphon_axis_choices import configure_siphon_axis
    data=inputs(pipe=True)
    asset=data["networks"][0]["assets"][0]
    asset.update(kind="siphon",name="跨沟倒虹吸")
    raw=normalize_design_profile([(0,7),(8,8)],reference="pipe_axis")
    configure_siphon_axis(asset,mode="exact",profile=raw,source={"kind":"water_profile"})
    assert profile_source_label(asset)=="纵断面桩号待核对"
    actions=iter(["align_end","pending"])
    def choose(dialog):
        dialog.mode.setCurrentIndex(dialog.mode.findData(next(actions)))
        dialog.apply_button.click()
        return dialog.result()
    monkeypatch.setattr(SiphonProfilesDialog,"exec",choose)
    dialog=PipeProfileSourcesDialog(data)
    dialog.siphon_alignment.click()
    aligned=dialog.updated_inputs["networks"][0]["assets"][0]
    assert aligned["siphon_axis_choice"]["status"]=="aligned" and evaluate_profile(aligned,110)[0]==8
    assert aligned["water_profile_design_profile"]==aligned["design_profile"]
    defer=PipeProfileSourcesDialog(dialog.updated_inputs)
    defer.siphon_alignment.click()
    result=defer.updated_inputs["networks"][0]["assets"][0]
    assert result["siphon_axis_choice"]["status"]=="pending" and result["siphon_axis_input"]["profile"]==raw


def test_whole_route_review_names_and_updates_covered_trenchless_profiles(ui,tmp_path):
    from test_quantity_workflow_profiles import split_route_fixture
    from 土石方计算.services.trenchless_edits import replay_trenchless_section_overrides
    data=split_route_fixture()
    path=dxf(tmp_path/"整线管轴.dxf",[("设计线",[(0,80,0),(100,85,0)])])
    dialog=DxfProfileMappingDialog(data,("route-0","pipe-0"),[path])
    assert dialog.table.cellWidget(0,2) is None
    assert "K1+000.000 ～ K1+100.000" in dialog.table.item(0,2).text()
    assert dialog.apply.isEnabled(),dialog.status.text()
    assert "定向钻" in dialog.status.text()
    dialog.apply.click()
    updated=dialog.updated_inputs
    assert all("trenchless_route_profile" in row for row in updated["excluded"][:2])
    assert updated["excluded"][0]["original_asset_snapshot"]["D"]==.7
    reimported = deepcopy(data)
    for bore in reimported["excluded"][:2]:
        bore["original_asset_snapshot"]["D"] = .8
    restored = replay_trenchless_section_overrides(reimported, updated, same_project=True)
    for i, adopted in enumerate(updated["excluded"][:2]):
        assert adopted["original_asset_snapshot"] == data["excluded"][i]["original_asset_snapshot"]
        assert restored["excluded"][i]["trenchless_route_profile"] == adopted["trenchless_route_profile"]
        assert restored["excluded"][i]["profile_source_file"] == adopted["profile_source_file"]
        assert restored["excluded"][i]["original_asset_snapshot"]["D"] == .8
    assert restored["input_files"] == updated["input_files"]
    assert updated["excluded"][2]==data["excluded"][2]
    assert updated["networks"][-1]==data["networks"][-1]


def test_drawn_spacing_can_place_second_pipe_inside_true_tunnel_station_range(ui, tmp_path):
    data = inputs(pipe=True)
    assets = data["networks"][0]["assets"]
    first = assets[0]
    first.update(station_start=0., station_end=10.)
    tunnel = dict(asset_id="T", kind="tunnel", name="无压隧洞", station_start=10., station_end=100.)
    assets.extend([deepcopy(tunnel), dict(deepcopy(first), asset_id="B", station_start=100., station_end=110.)])
    path = dxf(tmp_path / "隧洞左右管轴.dxf", [
        ("管轴", [(0, 8, 0), (10, 8, 0)]),
        ("管轴", [(25, 11, 0), (35, 12, 0)]),
    ])
    dialog = DxfProfileMappingDialog(data, ("N", "A"), [path])
    try:
        assert [(target.currentData(), start.value()) for target, start in dialog.controls] == [
            (("N", "A"), 0.), (("N", "B"), 100.),
        ]
        dialog.apply.click()
        assert dialog.result() == QDialog.Accepted, dialog.status.text()
        _, retained_tunnel, downstream = dialog.updated_inputs["networks"][0]["assets"]
        assert retained_tunnel == tunnel
        assert evaluate_profile(downstream, 100.)[0] == 11.
    finally:
        dialog.close()


def test_translated_drawing_with_an_explicit_tunnel_panel_uses_only_pipe_axes(ui, tmp_path):
    data = inputs(pipe=True)
    network = data["networks"][0]
    first = network["assets"][0]
    first.update(station_start=0., station_end=10.)
    tunnel = dict(asset_id="T", kind="tunnel", name="无压隧洞", station_start=10., station_end=30.)
    network["assets"].extend([deepcopy(tunnel), dict(deepcopy(first), asset_id="B", station_start=30., station_end=38.)])
    path = dxf(tmp_path / "管隧分幅纵断面.dxf", [
        ("管轴", [(280, 9, 0), (288, 9, 0)]),
        ("无压隧洞", [(200, 18, 0), (220, 18, 0)]),
        ("管轴", [(120, 6, 0), (130, 6, 0)]),
    ])
    dialog = DxfProfileMappingDialog(data, ("N", "A"), [path])
    try:
        assert [row[0].currentData() for row in dialog.controls] == [("N", "A"), None, ("N", "B")]
        assert dialog.apply.isEnabled(), dialog.status.text()
        dialog.apply.click()
        first, middle, last = dialog.updated_inputs["networks"][0]["assets"]
        assert middle == tunnel
        assert (evaluate_profile(first, 5.)[0], evaluate_profile(last, 35.)[0]) == (6., 9.)
    finally:
        dialog.close()
