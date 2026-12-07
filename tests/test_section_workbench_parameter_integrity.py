"""Parameter edits keep source identity and update actual construction objects."""
from copy import deepcopy
import json
import math

import numpy as np
import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QDialog,QPushButton,QTableWidgetItem

from app_渠系计算前端.earthwork.workbench_parameters import AssetParameterDialog
from app_渠系计算前端.earthwork.workbench_panel import serialize_inputs
from 土石方计算.io.independent_terrain import load_terrain
from 土石方计算.models.terrain import TINModel
from 土石方计算.services.pit_sections import legacy_gate_as_pit,pit_config,pit_route
from 土石方计算.services.contracts import ConstructionInputError
from 土石方计算.services.workbench_calculator import calculate_workbench
from test_section_workbench_ui import ui,terrain_file,inputs,wait_for


def test_frozen_workbench_inputs_keep_normalization_and_isolate_analytic_alignment():
    source = inputs()
    owner, = source["networks"]
    asset, = owner["assets"]
    asset["section_type"] = "u_channel"
    before = owner["alignment"].to_dict()

    snapshot = serialize_inputs(source)
    stored_owner, = snapshot["networks"]
    stored_asset, = stored_owner["assets"]
    assert stored_asset["construction"]["bedding_thickness"] == 0.
    assert stored_owner["alignment"] == before
    stored_owner["alignment"]["elements"][0]["start_xy"][0] = 99.
    stored_asset["section"]["inner_height"] = 99.

    assert owner["alignment"].to_dict() == before
    assert asset["construction"]["bedding_thickness"] == .1
    assert asset["section"]["inner_height"] == 1.


def test_switching_workbench_objects_draws_the_new_parameter_section_immediately(ui):
    app, create, _, _ = ui
    panel = create()
    panel._inputs = inputs()
    owner, = panel._inputs["networks"]
    first, = owner["assets"]
    subsequent = deepcopy(first)
    subsequent.update(asset_id="B", name="渠道B", station_start=105.)
    first["station_end"] = 105.
    owner["assets"].append(subsequent)
    panel._refresh_assets()
    panel.resize(1200, 800)
    panel.show()
    app.processEvents()

    panel.section_page_button.click()
    tree = panel.preparation_tree
    for identifier in ("A", "B"):
        item = panel._preparation_items[("N", identifier)]
        QTest.mouseClick(tree.viewport(), Qt.LeftButton, pos=tree.visualItemRect(item).center())
        app.processEvents()
        editor = panel._section_workspace
        assert editor.selected_asset_id() == identifier
        assert editor.model_view.isVisible()
        assert editor.model_view._last_parameters[0]["asset_id"] == identifier
        assert not editor.model_view.geometry_model.structure["outer"].is_empty


def attach(ui,pipe=False):
    app,create,_,warnings=ui;panel=create();panel._inputs=inputs(pipe=pipe);panel._refresh_assets()
    return app,panel,warnings


def no_preview(monkeypatch,panel):
    monkeypatch.setattr(panel,"preview_selected",lambda:None)


def edit_with(monkeypatch,callback):
    def run(dialog):
        if isinstance(dialog,AssetParameterDialog):callback(dialog);dialog.accept();return dialog.result()
        return QDialog.Accepted
    monkeypatch.setattr(QDialog,"exec",run)
    monkeypatch.setattr(AssetParameterDialog,"exec",run)


def mixed_pipes():
    return [{"inner_diameter":1.,"outer_diameter":1.2,"wall_thickness":.1,"material":"steel",
             "source_id":"P1","material_source":"pressure_manager","source_identity":{"handle":"AX-P1"},
             "original_record":{"material":"steel","inside_D":1.}},
            {"inner_diameter":.8,"outer_diameter":1.,"wall_thickness":.1,"material":"concrete",
             "source_id":"P2","material_source":"siphon_manager","source_identity":{"handle":"AX-P2"},
             "original_record":{"material":"concrete","inside_D":.8}}]


def test_nonzero_concrete_lining_is_visible_preserved_and_included_in_derived_outer_diameter(ui):
    app,_,_,warnings=ui;asset=inputs(pipe=True)["networks"][0]["assets"][0]
    pipe=mixed_pipes()[0];pipe.pop("outer_diameter")
    asset["section"].update(pipes=[pipe],pipe_count=1,pipe_spacing=[])
    dialog=AssetParameterDialog(asset)
    try:
        dialog.pipe_table.setItem(0,4,QTableWidgetItem("0.02"))
        box=dialog.pipe_table.cellWidget(0,5);box.setCurrentIndex(box.findData("concrete"))
        dialog.accept();assert dialog.result()==QDialog.Accepted,warnings
        actual=dialog.asset["section"]["pipes"][0]
        assert actual["outer_diameter"]==pytest.approx(1.24)
        assert actual["lining_thickness"]==.02 and actual["lining_material"]=="concrete"
        assert actual["material"]=="steel" and actual["source_identity"]==pipe["source_identity"]
        reopened=AssetParameterDialog(dialog.asset)
        try:
            assert reopened.pipe_table.item(0,4).text()=="0.02"
            assert reopened.pipe_table.cellWidget(0,5).currentData()=="concrete"
        finally:reopened.close();reopened.deleteLater()
    finally:dialog.close();dialog.deleteLater();app.processEvents()


@pytest.mark.parametrize("thickness,material",[("0.02",None),("-0.1","concrete"),("nan","concrete")])
def test_lining_rejects_missing_material_negative_or_nonfinite_thickness(ui,thickness,material):
    app,_,_,warnings=ui;asset=inputs(pipe=True)["networks"][0]["assets"][0]
    asset["section"].update(pipes=[mixed_pipes()[0]],pipe_count=1,pipe_spacing=[])
    dialog=AssetParameterDialog(asset)
    try:
        dialog.pipe_table.setItem(0,4,QTableWidgetItem(thickness))
        box=dialog.pipe_table.cellWidget(0,5);box.setCurrentIndex(box.findData(material))
        dialog.accept();assert dialog.result()!=QDialog.Accepted and warnings
    finally:dialog.close();dialog.deleteLater();app.processEvents()


def test_heterogeneous_pipes_roundtrip_main_parameters_and_project_keeps_each_material_source(ui,monkeypatch):
    app,panel,warnings=attach(ui,pipe=True);no_preview(monkeypatch,panel)
    asset=panel._all_assets()[0][1];pipes=mixed_pipes()
    asset["section"].update(pipes=deepcopy(pipes),pipe_count=2,pipe_spacing=.4,material="steel")
    asset["original_fields"]={"pipe_records":deepcopy(pipes),"source_project":"actual-design"}
    original=deepcopy(asset["original_fields"])
    def edit(dialog):
        assert [dialog.pipe_table.cellWidget(i,3).currentData() for i in range(2)]==["steel","concrete"]
        dialog.fields["construction.bedding_thickness"].setText("0.25")
    edit_with(monkeypatch,edit)
    panel._guard(panel.edit_parameters);app.processEvents()
    actual=panel.selected_asset()[1]
    assert actual["section"]["pipes"]==pipes
    assert actual["original_fields"]==original
    saved=json.loads(json.dumps(panel.to_project_dict()))
    reopened=ui[1]();reopened.from_project_dict(saved)
    assert reopened._all_assets()[0][1]["section"]["pipes"]==pipes
    assert reopened._all_assets()[0][1]["original_fields"]==original
    assert not warnings


def test_heterogeneous_three_pipe_spacing_list_is_editable_without_losing_original_gaps(ui):
    app,create,_,warnings=ui;asset=inputs(pipe=True)["networks"][0]["assets"][0]
    asset["section"].update(pipes=mixed_pipes()+[{"inner_diameter":.9,"outer_diameter":1.1,"wall_thickness":.1,"material":"other","source_id":"P3"}],pipe_count=3,pipe_spacing=[.3,.7])
    dialog=AssetParameterDialog(asset)
    try:
        dialog.accept();app.processEvents()
        assert dialog.result()==QDialog.Accepted,warnings
        assert dialog.asset["section"]["pipe_spacing"]==[.3,.7]
        assert [p["material"] for p in dialog.asset["section"]["pipes"]]==["steel","concrete","other"]
    finally:dialog.close();dialog.deleteLater();app.processEvents()


@pytest.mark.parametrize("count,spacing",[(1,[]),(2,[.3])])
def test_existing_single_or_empty_gap_lists_keep_their_original_representation(ui,count,spacing):
    app,_,_,warnings=ui;asset=inputs(pipe=True)["networks"][0]["assets"][0]
    asset["section"].update(pipes=mixed_pipes()[:count],pipe_count=count,pipe_spacing=spacing)
    dialog=AssetParameterDialog(asset)
    try:
        dialog.accept();assert dialog.result()==QDialog.Accepted,warnings
        assert dialog.asset["section"]["pipe_spacing"]==spacing
    finally:dialog.close();dialog.deleteLater();app.processEvents()


def test_single_gap_value_explicitly_links_all_adjacent_pipes(ui):
    from 土石方计算.services.section_geometry import pipe_specs
    app,_,_,warnings=ui;asset=inputs(pipe=True)["networks"][0]["assets"][0]
    asset["section"].update(pipes=mixed_pipes()+[{"inner_diameter":.9,"outer_diameter":1.1,"wall_thickness":.1,"material":"other"}],pipe_count=3,pipe_spacing=[.3,.7])
    dialog=AssetParameterDialog(asset)
    try:
        dialog.fields["section.pipe_spacing"].setText("0.4");dialog.accept()
        assert dialog.result()==QDialog.Accepted,warnings
        assert dialog.asset["section"]["pipe_spacing"]==.4
        pipes=pipe_specs(dialog.asset["section"],require_material=True)
        assert pipes[1]["offset"]-pipes[0]["offset"]==pytest.approx((1.2+1.)/2+.4)
        assert pipes[2]["offset"]-pipes[1]["offset"]==pytest.approx((1.+1.1)/2+.4)
    finally:dialog.close();dialog.deleteLater();app.processEvents()


@pytest.mark.parametrize("text",[".3,.7,.9",".3,",".3,-.2","nan"])
def test_gap_list_rejects_wrong_count_empty_negative_or_nonfinite_values(ui,text):
    app,_,_,warnings=ui;asset=inputs(pipe=True)["networks"][0]["assets"][0]
    asset["section"].update(pipes=mixed_pipes()+[{"inner_diameter":.9,"outer_diameter":1.1,"wall_thickness":.1,"material":"other"}],pipe_count=3,pipe_spacing=[.3,.7])
    dialog=AssetParameterDialog(asset)
    try:
        dialog.fields["section.pipe_spacing"].setText(text);dialog.accept()
        assert dialog.result()!=QDialog.Accepted and warnings
    finally:dialog.close();dialog.deleteLater();app.processEvents()


def test_blank_multi_pipe_gap_remains_explicit_draft_and_formal_backend_refuses_it(ui,monkeypatch):
    app,panel,warnings=attach(ui,pipe=True);no_preview(monkeypatch,panel)
    asset=panel._all_assets()[0][1];asset["section"].update(pipes=mixed_pipes(),pipe_count=2,pipe_spacing=.3)
    edit_with(monkeypatch,lambda dialog:dialog.fields["section.pipe_spacing"].clear())
    panel._guard(panel.edit_parameters);app.processEvents()
    actual=panel.selected_asset()[1]
    assert "section.pipe_spacing" in actual["missing_fields"]
    assert actual["section"].get("pipe_spacing") is None and not warnings
    tin=TINModel(points=np.array([[-30.,-30.,10.],[30.,-30.,10.],[30.,30.,10.],[-30.,30.,10.]]),triangles=np.array([[0,1,2],[0,2,3]]))
    with pytest.raises(ConstructionInputError,match="净距|pipe_spacing"):
        calculate_workbench(tin,panel._inputs)


def pit_asset():
    return {"asset_id":"PIT-A","name":"基础A","kind":"pit","section_type":"rectangular_pit",
            "placement":{"center_xy":[0.,0.],"direction":[1.,0.],"angle_degrees":0.},
            "section":{"bottom_length":8.,"bottom_width":6.,"floor_elevation":8.,"foundation_length":4.,"foundation_width":2.,"foundation_height":1.},
            "construction":{"target_mode":"restore_terrain","bedding_thickness":.2,"bedding_extension":.1,
                            **{f"working_space_{side}":.5 for side in ("left","right","front","back")},
                            **{f"excavation_slope_{side}":1. for side in ("left","right","front","back")}}}


def test_editing_pit_angle_changes_actual_slice_route_not_just_display_field(ui):
    app,_,_,warnings=ui;asset=pit_asset();dialog=AssetParameterDialog(asset)
    tin=TINModel(points=np.array([[-30.,-30.,10.],[30.,-30.,10.],[30.,30.,10.],[-30.,30.,10.]]),triangles=np.array([[0,1,2],[0,2,3]]))
    before=pit_route(asset,tin)[0]
    try:
        dialog.fields["placement.angle_degrees"].setText("90");dialog.accept()
        assert dialog.result()==QDialog.Accepted
        assert dialog.asset["placement"]["direction"]==pytest.approx([0.,1.],abs=1e-12)
        after=pit_route(dialog.asset,tin)[0]
        old=np.array(before["end_xy"])-before["start_xy"];new=np.array(after["end_xy"])-after["start_xy"]
        assert old[0]>0 and old[1]==pytest.approx(0.)
        assert new[0]==pytest.approx(0.,abs=1e-12) and new[1]>0
        assert not warnings
    finally:dialog.close();dialog.deleteLater();app.processEvents()


def legacy_gate(panel):
    asset=panel._all_assets()[0][1]
    asset.update(name="旧闸基",kind="foundation",section_type="box_foundation",
                 section={"width":2.,"height":1.},construction={"bedding_thickness":.2,"bedding_extension":.1},
                 missing_fields=["section.bottom_length","section.bottom_width","section.foundation_length","section.foundation_width","section.foundation_height"])
    asset["original_fields"]={"saved_legacy_id":"GATE-2024","records":[{"actual_station":105.,"type":"box_foundation"}]}
    panel._refresh_assets();history={"excavation_volume":123.4,"backfill_volume":67.8,"method":"legacy_saved_exact_sections"}
    panel._result=deepcopy(history);panel._valid=True
    return asset,history


def fill_pit(dialog):
    for key,value in (("bottom_length",8.),("bottom_width",6.),("foundation_length",4.),("foundation_width",2.),("foundation_height",1.)):
        dialog.fields["section."+key].setText(str(value))
    for side in ("left","right","front","back"):
        dialog.fields["construction.working_space_"+side].setText("0.5")
        dialog.fields["construction.excavation_slope_"+side].setText("1")


def test_first_version_deferred_gate_keeps_raw_fields_history_and_has_no_pit_entry(ui,monkeypatch):
    app,panel,warnings=attach(ui);no_preview(monkeypatch,panel);asset,history=legacy_gate(panel)
    before=deepcopy(asset);alignment=panel._inputs["networks"][0]["alignment"]
    monkeypatch.setattr(AssetParameterDialog,"exec",lambda _dialog:pytest.fail("deferred pit opened complex parameters"))
    panel._guard(panel.edit_parameters);app.processEvents()
    assert panel._inputs["networks"][0]["assets"]==[before] and not panel._inputs["pits"]
    assert panel._result==history and panel._valid
    assert panel.table.item(0,3).text()=="当前暂不计入（可单独核算）"
    assert not any("新增基坑" in button.text() or "添加基坑" in button.text() for button in panel.findChildren(QPushButton))
    tin=TINModel(points=np.array([[-30.,-30.,10.],[30.,-30.,10.],[30.,30.,10.],[-30.,30.,10.]]),triangles=np.array([[0,1,2],[0,2,3]]))
    with pytest.raises(ConstructionInputError):calculate_workbench(tin,panel._inputs)
    assert panel._result==history and warnings and "单独核算" in str(warnings[-1])


def test_complete_archived_gate_is_also_deferred_without_migrating_or_changing_historical_quantities(ui,monkeypatch):
    app,panel,warnings=attach(ui);asset,history=legacy_gate(panel);before=deepcopy(asset)
    monkeypatch.setattr(AssetParameterDialog,"exec",lambda _dialog:pytest.fail("archived gate was unexpectedly migrated"))
    panel._guard(panel.edit_parameters);app.processEvents()
    assert panel._inputs["networks"][0]["assets"]==[before] and not panel._inputs["pits"]
    assert panel._result==history and panel._valid and warnings


def test_split_parameter_apply_selects_edited_middle_and_real_cover_preview_does_not_change_neighbors(
        ui, terrain_file, tmp_path, monkeypatch):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from 土石方计算.services.design_profiles import evaluate_profile
    from 土石方计算.services import section_scheme_catalog
    from test_section_scheme_board import _scheme
    import app_渠系计算前端.earthwork.engineering_drawings_dialog as drawings_module

    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "cache"))
    app,panel,warnings=attach(ui,pipe=True);asset=panel._all_assets()[0][1]
    asset["section_type"] = "circular_culvert"
    before = deepcopy(asset)
    panel.load_terrain_path(terrain_file);wait_for(app,lambda:not panel.runner.isRunning())
    def edit(dialog):
        dialog.start.setText("102");dialog.end.setText("108")
        assert "construction.burial_mode" not in dialog.combos
        assert "construction.cover_depth" not in dialog.fields
    edit_with(monkeypatch,edit)
    panel._guard(panel.edit_parameters)
    wait_for(app,lambda:not panel.runner.isRunning())
    rows=panel._inputs["networks"][0]["assets"]
    assert [(a["station_start"],a["station_end"]) for a in rows]==[(100.,102.),(102.,108.),(108.,110.)]
    assert panel.selected_asset()[1] is rows[1]
    assert not rows[1].get("cover_preview_confirmed")
    assert rows[1]["design_profile"]==before["design_profile"]

    # The selected middle range keeps its own source and cover depth.
    scheme = _scheme()
    monkeypatch.setattr(section_scheme_catalog,"load_section_schemes",lambda path:[deepcopy(scheme)])
    monkeypatch.setattr(drawings_module,"list_drawings",lambda path:[{"drawing_id":"fixture","title":"测试原图"}])
    panel.resize(1440,1050);panel.show()
    owner,_=panel.selected_asset()

    def open_detailed_section(asset_id):
        panel._section_open_request = (owner["network_id"], asset_id, None, None)
        panel._show_section_detail()
        panel._ensure_section_workspace()

    open_detailed_section(rows[1]["asset_id"])
    app.processEvents()
    board=panel._section_workspace
    assert board is not None
    board._select_range(1)
    assert board._current_part()["asset_id"]==rows[1]["asset_id"]
    assert not board.has_pending_draft()
    assert not panel.other_profile_button.isVisible() and not panel.culvert_cover_button.isVisible()
    assert not {"专项施工设置", "编辑控制高程表", "倒虹吸纵断面", "批量设置施工参数"}.intersection(
        button.text() for button in panel.section_scroll.findChildren(QPushButton) if button.isVisible()
    )

    middle_key = (owner["network_id"], rows[1]["asset_id"])
    assert panel._show_pipe_source(*middle_key)
    source = panel.pipe_profile_editor
    assert source.isVisible() and source.selected_key == middle_key
    source.source.setCurrentIndex(source.source.findData("cover"))
    source.depth.setValue(3.)
    QTest.mouseClick(source.preview_cover, Qt.LeftButton)
    wait_for(app,lambda:not panel.runner.isRunning())
    rows=panel._inputs["networks"][0]["assets"]
    assert panel.selected_asset()[1] is rows[1]
    assert rows[1].get("cover_preview_confirmed"), (warnings, panel.messages.toPlainText())
    assert rows[1]["design_profile"]["reference"]=="pipe_axis"
    assert (rows[1]["design_profile"]["station_start"],rows[1]["design_profile"]["station_end"])==(102.,108.)
    assert rows[1]["original_design_profile"]==before["design_profile"]
    assert rows[1]["axis_source"]=="terrain_and_user_cover_depth"
    radius=rows[1]["section"]["pipes"][0]["outer_diameter"]/2
    assert radius==pytest.approx(.6)
    # The existing engineering route keeps 10 mm construction clearance.
    expected_axis=10.-3.-radius-.01
    for station in (102.,105.,108.):
        elevation,slope=evaluate_profile(rows[1],station)
        assert elevation==pytest.approx(expected_axis) and slope==pytest.approx(0.)
    for sample in rows[1]["axis_cover_samples"]:
        pipe=sample["pipes"][0]
        assert pipe["ground_elevation"]==pytest.approx(10.)
        assert pipe["axis_elevation"]==pytest.approx(expected_axis)
        assert pipe["actual_cover"]==pytest.approx(3.01)
    for neighbor in (rows[0],rows[2]):
        assert neighbor["design_profile"]==before["design_profile"]
        assert neighbor["construction"]["burial_mode"]=="actual_axis" and not neighbor.get("cover_preview_confirmed")

    # Completion must refresh the editor's accepted baseline as well as the
    # main inputs, or its next application would restore the old 8 m axis.
    accepted_profile=deepcopy(rows[1]["design_profile"])
    neighbors=deepcopy([rows[0],rows[2]])
    middle_id=rows[1]["asset_id"]
    open_detailed_section(middle_id)
    wait_for(app,lambda:panel._section_workspace is not board
        and panel._section_workspace._current_part()["design_profile"]==accepted_profile)
    refreshed=panel._section_workspace
    assert refreshed.selected_asset_id()==middle_id and not refreshed.has_pending_draft()
    assert refreshed._ranges()==[(102.,108.)]
    field=refreshed._parameter_edits["construction.bedding_thickness"]
    field.setText("0.2");refreshed._parameter_changed("construction.bedding_thickness")
    assert refreshed.apply_button.isEnabled(),refreshed.impact.text()
    QTest.mouseClick(refreshed.apply_button,Qt.LeftButton);app.processEvents()
    updated=panel._inputs["networks"][0]["assets"]
    assert [updated[0], updated[2]] == neighbors
    assert updated[1]["asset_id"] == middle_id
    assert updated[1]["design_profile"]==accepted_profile
    assert updated[1]["construction"]["bedding_thickness"]==.2
    assert refreshed._current_part()["design_profile"]==accepted_profile
    assert not warnings


@pytest.mark.parametrize("start,end",[("nan","nan"),("100","inf")])
def test_nonfinite_override_range_cannot_create_invalid_source_station_segments(ui,start,end):
    app,_,_,warnings=ui;asset=inputs()["networks"][0]["assets"][0];dialog=AssetParameterDialog(asset)
    try:
        dialog.start.setText(start);dialog.end.setText(end);dialog.accept()
        assert dialog.result()!=QDialog.Accepted and warnings
    finally:dialog.close();dialog.deleteLater();app.processEvents()


def test_cover_preview_never_manufactures_zero_gap_offsets_for_missing_multi_pipe_layout(ui,terrain_file,tmp_path,monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "cache"))
    app,panel,warnings=attach(ui,pipe=True);asset=panel._all_assets()[0][1]
    asset["section"].update(pipes=mixed_pipes(),pipe_count=2);asset["section"].pop("pipe_spacing",None)
    asset["construction"].update(burial_mode="cover_depth",cover_depth=3.)
    asset["missing_fields"]=["section.pipe_spacing"];panel._refresh_assets()
    panel.load_terrain_path(terrain_file);wait_for(app,lambda:not panel.runner.isRunning())
    monkeypatch.setattr(QDialog,"exec",lambda dialog:QDialog.Accepted)
    panel._guard(panel.generate_cover);wait_for(app,lambda:not panel.runner.isRunning())
    assert not asset.get("cover_preview_confirmed"),"missing spacing generated invented zero-gap pipe axes"
    assert all(pipe.get("offset") is None for pipe in asset["section"]["pipes"])
    assert "section.pipe_spacing" in asset["missing_fields"]
    assert warnings or "净距" in panel.messages.toPlainText()


def missing_base(panel):
    asset=panel._all_assets()[0][1];asset["section"].pop("base_thickness",None)
    asset["missing_fields"]=["section.base_thickness"];asset.pop("source_missing_fields",None)
    asset["original_fields"]={"actual_source":{"handle":"SECTION-A","base_thickness":None}}
    network=panel._inputs["networks"][0];network["missing_fields"]=["section.base_thickness"]
    panel._inputs["diagnostics"]=[{"asset_id":asset["asset_id"],"field":"section.base_thickness","code":"missing_construction",
                                   "severity":"error","message":"原设计未提供底板厚度","source_identity":{"handle":"SECTION-A"}}]
    panel._refresh_assets();return asset


def test_filled_missing_fields_and_diagnostics_become_resolved_but_original_sources_remain(ui,monkeypatch):
    app,panel,warnings=attach(ui);no_preview(monkeypatch,panel);asset=missing_base(panel);source=deepcopy(asset["original_fields"])
    edit_with(monkeypatch,lambda dialog:dialog.fields["section.base_thickness"].setText("0.35"))
    panel._guard(panel.edit_parameters);app.processEvents()
    actual=panel._all_assets()[0][1];issue=panel._inputs["diagnostics"][0]
    assert not actual["missing_fields"]
    assert actual["source_missing_fields"]==["section.base_thickness"] and actual["original_fields"]==source
    assert issue["resolved"] and issue["severity"]=="info" and issue["original_message"]=="原设计未提供底板厚度"
    assert issue["message"].startswith("已补齐") and issue["source_identity"]=={"handle":"SECTION-A"}
    assert not panel._inputs["networks"][0]["missing_fields"],"network still advertises resolved source missing fields"
    assert not warnings


def test_partial_split_diagnostics_resolve_only_after_all_descendants_have_parameters(ui,monkeypatch):
    app,panel,warnings=attach(ui);no_preview(monkeypatch,panel);missing_base(panel)
    def middle(dialog):dialog.start.setText("102");dialog.end.setText("108");dialog.fields["section.base_thickness"].setText("0.35")
    edit_with(monkeypatch,middle);panel._guard(panel.edit_parameters);app.processEvents()
    rows=panel._inputs["networks"][0]["assets"];issue=panel._inputs["diagnostics"][0]
    assert not rows[1]["missing_fields"] and rows[0]["missing_fields"] and rows[2]["missing_fields"]
    assert not issue.get("resolved") and issue["severity"]=="error"
    edit_with(monkeypatch,lambda dialog:dialog.fields["section.base_thickness"].setText("0.35"))
    for row in (0,2):panel.table.selectRow(row);panel._guard(panel.edit_parameters);app.processEvents()
    assert all(not a["missing_fields"] for a in rows)
    assert issue["resolved"] and issue["source_identity"]=={"handle":"SECTION-A"}
    assert not warnings


def test_removing_previously_supplied_value_reopens_original_source_diagnostic(ui,monkeypatch):
    app,panel,warnings=attach(ui);no_preview(monkeypatch,panel);missing_base(panel)
    edit_with(monkeypatch,lambda dialog:dialog.fields["section.base_thickness"].setText("0.35"))
    panel._guard(panel.edit_parameters);app.processEvents()
    edit_with(monkeypatch,lambda dialog:dialog.fields["section.base_thickness"].clear())
    panel._guard(panel.edit_parameters);app.processEvents()
    actual=panel._all_assets()[0][1];issue=panel._inputs["diagnostics"][0]
    assert actual["missing_fields"]==["section.base_thickness"]
    assert not issue["resolved"] and issue["severity"]=="error" and issue["message"]==issue["original_message"]
    assert actual["original_fields"]["actual_source"]["base_thickness"] is None and not warnings


def test_refresh_accepts_source_resolutions_created_outside_the_editor(ui):
    _,panel,_=attach(ui)
    missing_base(panel)
    issue=panel._inputs["diagnostics"][0]
    issue["resolved"]=True
    unscoped={key:value for key,value in issue.items() if key!="field"}
    panel._inputs["diagnostics"].append(unscoped)
    panel._refresh_source_diagnostics()
    assert not issue["resolved"] and issue["message"]=="原设计未提供底板厚度"
    assert unscoped["resolved"]

def test_accepted_cover_preview_resolves_original_missing_axis_diagnostic(ui,terrain_file,tmp_path,monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "cache"))
    app,panel,warnings=attach(ui,pipe=True);asset=panel._all_assets()[0][1]
    asset.pop("design_profile");asset.pop("source_missing_fields",None);asset["missing_fields"]=["design_profile"]
    asset["construction"].update(burial_mode="cover_depth",cover_depth=3.)
    panel._inputs["networks"][0]["missing_fields"]=["design_profile"]
    panel._inputs["diagnostics"]=[{"asset_id":asset["asset_id"],"field":"design_profile","severity":"error",
                                   "message":"源设计缺少实际管轴","code":"missing_design_profile","source_identity":{"route":"PIPE-A"}}]
    panel._refresh_assets();panel.load_terrain_path(terrain_file);wait_for(app,lambda:not panel.runner.isRunning())
    monkeypatch.setattr(QDialog,"exec",lambda dialog:QDialog.Accepted)
    panel.generate_cover();wait_for(app,lambda:not panel.runner.isRunning())
    assert asset["cover_preview_confirmed"] and "design_profile" not in asset["missing_fields"], (warnings, panel.messages.toPlainText())
    issue=panel._inputs["diagnostics"][0]
    assert issue.get("resolved") and issue["severity"]=="info","accepted generated actual axis left missing-axis diagnostic unresolved"
    assert issue["source_identity"]=={"route":"PIPE-A"}
    assert not warnings
