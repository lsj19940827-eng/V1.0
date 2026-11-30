"""Source-library edits refresh inherited tunnel quantities through the import button."""
from copy import deepcopy

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

from test_section_workbench_ui import ui
from test_tunnel_water_profile_inheritance import source
from 推求水面线.shared.section_lining import ROCK_LINING_DEFAULT, TUNNEL_LINING_OVERRIDES_VERSION
from 土石方计算.services.tunnel_source_parameters import apply_tunnel_lining_option
from 土石方计算.services.workbench_identity import source_project_hash
from 土石方计算.services.workbench_identity import result_contract_is_current,COMPUTATION_CONTRACT
from 土石方计算.services.tunnel_source_parameters import TUNNEL_LINING_GEOMETRY_POLICY
from 土石方计算.adapters.workbench_sources import import_workbench_project
from app_渠系计算前端.earthwork.workbench_parameters import AssetParameterDialog
from PySide6.QtWidgets import QDialog
from 土石方计算.services.design_profiles import evaluate_profile


def test_changed_source_library_invalidates_the_tunnel_source_identity():
    first=source()
    later=deepcopy(first)
    later["merged_panel"]["extra_caches"]["custom_rock_lining"]["III类"]["t"] = .48
    assert source_project_hash(first)!=source_project_hash(later)
    first["merged_panel"]["calculated_nodes"][0]["structure_type"]="明渠-矩形"
    first["merged_panel"]["calculated_nodes"][1]["structure_type"]="明渠-矩形"
    later["merged_panel"]["calculated_nodes"]=deepcopy(first["merged_panel"]["calculated_nodes"])
    assert source_project_hash(first)==source_project_hash(later)


def test_flow_based_tunnel_lining_prefills_through_the_current_project(ui):
    app, create, _, warnings = ui
    snapshot = source()
    water = snapshot["merged_panel"]
    water["project_settings"] = {"渠道级别": "干渠", "设计流量列表": [5.0]}
    caches = water["extra_caches"]
    caches["custom_rock_lining"] = deepcopy(ROCK_LINING_DEFAULT)
    caches["custom_struct_thickness"] = {"rock_lining": deepcopy(ROCK_LINING_DEFAULT)}
    for node in water["calculated_nodes"]:
        node.update(flow=5.0, flow_section="1")

    panel = create(project_provider=lambda: snapshot)
    QTest.mouseClick(panel.import_button, Qt.LeftButton)
    asset = panel._all_assets()[0][1]
    assert asset["section"].get("lining_thickness") is None
    assert {rock: values["t"] for rock, values in asset["source_tunnel_lining_options"].items()} == {
        "III类": .40, "IV类": .45, "V类": .45,
    }
    dialog = AssetParameterDialog(asset)
    try:
        dialog.tunnel_lining_choice.setCurrentIndex(dialog.tunnel_lining_choice.findData("V类"))
        field = dialog.fields["section.lining_thickness"]
        assert float(field.text()) == .45
        field.setText("0.48")
        dialog.accept()
        assert dialog.result() == QDialog.Accepted
        assert dialog.asset["section"]["lining_thickness"] == .48
    finally:
        dialog.close()

    water["project_settings"]["设计流量列表"] = [4.99]
    for node in water["calculated_nodes"]:
        node["flow"] = 4.99
    QTest.mouseClick(panel.import_button, Qt.LeftButton)
    app.processEvents()
    asset = panel._all_assets()[0][1]
    assert asset["section"]["lining_thickness"] == .40
    assert not asset["section"].get("rock_class")
    assert not warnings


def test_source_identity_uses_effective_lining_overrides():
    snapshot = source()
    water = snapshot["merged_panel"]
    water["project_settings"] = {"渠道级别": "分干渠", "设计流量": 6.0}
    caches = water["extra_caches"]
    caches["custom_rock_lining"] = deepcopy(ROCK_LINING_DEFAULT)
    caches["custom_struct_thickness"] = {"rock_lining": deepcopy(ROCK_LINING_DEFAULT)}
    original = source_project_hash(snapshot)
    caches["tunnel_lining_overrides_version"] = TUNNEL_LINING_OVERRIDES_VERSION
    assert source_project_hash(snapshot) != original
    caches["custom_rock_lining"] = {}
    caches["custom_struct_thickness"]["rock_lining"] = {}
    assert source_project_hash(snapshot) == original


def test_import_button_gives_explicit_new_source_dimensions_priority(ui):
    app,create,_,warnings=ui
    snapshot=source(explicit=True)
    panel=create(project_provider=lambda:snapshot)
    QTest.mouseClick(panel.import_button,Qt.LeftButton)
    old=panel._all_assets()[0][1]
    old["section"].update(lining_thickness=.9,base_thickness=.8)
    old["construction"]["excavation_clearance"] = .2
    for node in snapshot["merged_panel"]["calculated_nodes"]:
        node["section_params"].update(t=.42,t0=.66)
    QTest.mouseClick(panel.import_button,Qt.LeftButton)
    app.processEvents()
    current=panel._all_assets()[0][1]
    assert current["section"]["lining_thickness"]==.42
    assert current["section"]["base_thickness"]==.66
    assert current["construction"]["excavation_clearance"]==0.
    assert not warnings


def test_import_button_refreshes_previously_selected_rock_class(ui):
    app,create,_,warnings=ui
    snapshot=source()
    panel=create(project_provider=lambda:snapshot)
    QTest.mouseClick(panel.import_button,Qt.LeftButton)
    apply_tunnel_lining_option(panel._all_assets()[0][1],"III类")
    snapshot["merged_panel"]["extra_caches"]["custom_rock_lining"]["III类"]={"t0":.64,"t":.44}
    QTest.mouseClick(panel.import_button,Qt.LeftButton)
    app.processEvents()
    current=panel._all_assets()[0][1]
    assert current["section"]["rock_class"]=="III类"
    assert current["section"]["base_thickness"]==.64
    assert current["section"]["lining_thickness"]==.44
    assert current["tunnel_lining_selection_mode"]=="source_library"
    assert not current["source_tunnel_lining_selection_required"]
    assert not warnings


def test_old_tunnel_result_with_previously_ignored_base_requires_recalculation():
    payload={"calculation_contract":COMPUTATION_CONTRACT,"input_hash":"preserved",
        "inputs":{"calculation_contract":COMPUTATION_CONTRACT,
            "accuracy":{"overlap_policy":"independent_sections"},
            "workbench":{"networks":[{"assets":[{"asset_id":"T","kind":"tunnel",
                "section_type":"arch_tunnel","section":{"base_thickness":.5,"lining_thickness":.3}}]}]}}}
    before=deepcopy(payload)
    assert not result_contract_is_current(payload)
    assert payload==before
    payload["tunnel_lining_geometry_policy"]=TUNNEL_LINING_GEOMETRY_POLICY
    payload["inputs"]["tunnel_lining_geometry_policy"]=TUNNEL_LINING_GEOMETRY_POLICY
    assert result_contract_is_current(payload)
    payload["inputs"]["workbench"]["networks"][0]["assets"][0]["enabled"]=False
    payload.pop("tunnel_lining_geometry_policy")
    payload["inputs"].pop("tunnel_lining_geometry_policy")
    assert result_contract_is_current(payload)


def test_same_type_batch_applies_the_selected_lining_scheme_to_every_tunnel(ui,monkeypatch):
    app,create,_,warnings=ui
    panel=create()
    panel._inputs=import_workbench_project(source())
    first=panel._inputs["networks"][0]["assets"][0]
    second=deepcopy(first)
    second.update(asset_id="second",source_identity="second",name="第二洞段")
    panel._inputs["networks"][0]["assets"].append(second)
    panel._refresh_assets()
    monkeypatch.setattr(panel,"preview_selected",lambda:None)
    def fill(dialog):
        dialog.tunnel_lining_choice.setCurrentIndex(dialog.tunnel_lining_choice.findData("III类"))
        dialog.fields["section.shotcrete_thickness"].setText("0")
        dialog.fields["construction.excavation_clearance"].setText("0")
        dialog.scope.setCurrentIndex(dialog.scope.findData("type"))
        dialog.accept()
        return dialog.result()
    monkeypatch.setattr(AssetParameterDialog,"exec",fill)
    assert panel._guard(panel.edit_parameters),warnings
    for _,asset in panel._all_assets():
        assert asset["section"]["base_thickness"]==.5
        assert asset["section"]["lining_thickness"]==.3
        assert asset["section"]["rock_class"]=="III类"
        assert asset["tunnel_lining_selection_mode"]=="source_library"
        assert not asset["source_tunnel_lining_selection_required"]
        assert "section.rock_class" not in asset.get("missing_fields",[])
    assert not warnings


@pytest.mark.parametrize("scope", ["type", "all"])
def test_batch_lining_choice_uses_recipient_flow_and_source_provenance(ui, monkeypatch, scope):
    _, create, _, warnings = ui
    panel = create()

    def imported(level, flow):
        project = source()
        water = project["merged_panel"]
        water["extra_caches"] = {}
        water["project_settings"] = {"渠道级别": level}
        for node in water["calculated_nodes"]:
            node["flow"] = flow
        return import_workbench_project(project)

    panel._inputs = imported("干渠", 8)
    assets = panel._inputs["networks"][0]["assets"]
    high = assets[0]
    low = imported("干渠", 4)["networks"][0]["assets"][0]
    low.update(asset_id="low", source_identity="low")
    low["drawing_user_overrides"] = {"section.lining_thickness": .38}
    other = imported("支渠", 8)["networks"][0]["assets"][0]
    other.update(asset_id="other", source_identity="other")
    other["section"].update(base_thickness=.35, lining_thickness=.34)
    assets.extend([low, other])
    panel._refresh_assets()
    monkeypatch.setattr(panel, "preview_selected", lambda: None)

    def choose(dialog):
        dialog.tunnel_lining_choice.setCurrentIndex(dialog.tunnel_lining_choice.findData("IV类"))
        dialog.fields["section.shotcrete_thickness"].setText("0")
        dialog.fields["construction.excavation_clearance"].setText("0")
        dialog.scope.setCurrentIndex(dialog.scope.findData(scope))
        dialog.accept()
        return dialog.result()

    monkeypatch.setattr(AssetParameterDialog, "exec", choose)
    assert panel._guard(panel.edit_parameters), warnings
    assert high["section"]["lining_thickness"] == .45
    assert low["section"]["lining_thickness"] == .40
    assert "section.lining_thickness" not in low["drawing_user_overrides"]
    assert other["section"]["lining_thickness"] == .34
    assert not warnings


def _local_tunnel_choice(panel,monkeypatch,mode):
    monkeypatch.setattr(panel,"preview_selected",lambda:None)
    def fill(dialog):
        dialog.start.setText("2");dialog.end.setText("8")
        dialog.tunnel_lining_choice.setCurrentIndex(dialog.tunnel_lining_choice.findData(mode))
        if mode=="manual":
            dialog.fields["section.base_thickness"].setText("0.62")
            dialog.fields["section.lining_thickness"].setText("0.36")
        dialog.fields["section.shotcrete_thickness"].setText("0")
        dialog.fields["construction.excavation_clearance"].setText("0")
        dialog.accept()
        return dialog.result()
    monkeypatch.setattr(AssetParameterDialog,"exec",fill)
    panel.edit_parameters()
    return [asset for _,asset in panel._all_assets()]


def test_local_source_library_choice_reimports_current_library_on_fresh_geometry(ui,monkeypatch):
    app,create,_,warnings=ui
    snapshot=source()
    panel=create(project_provider=lambda:snapshot)
    QTest.mouseClick(panel.import_button,Qt.LeftButton)
    before=_local_tunnel_choice(panel,monkeypatch,"III类")
    assert [(a["station_start"],a["station_end"]) for a in before]==[(0.,2.),(2.,8.),(8.,10.)]
    snapshot["merged_panel"]["extra_caches"]["custom_rock_lining"]["III类"]={"t0":.64,"t":.44}
    for node in snapshot["merged_panel"]["calculated_nodes"]:
        node["bottom_elevation"]+=1.
        node["section_params"].update(B=4.4,H_total=3.2,H_straight=1.)
        node.update(structure_height=3.2,top_elevation=9.2)
    QTest.mouseClick(panel.import_button,Qt.LeftButton);app.processEvents()
    assets=[asset for _,asset in panel._all_assets()]
    assert [(a["station_start"],a["station_end"]) for a in assets]==[(0.,2.),(2.,8.),(8.,10.)]
    middle=assets[1]
    assert middle["section"]["base_thickness"]==.64
    assert middle["section"]["lining_thickness"]==.44
    assert middle["section"]["rock_class"]=="III类"
    assert middle["tunnel_lining_selection_mode"]=="source_library"
    assert not middle["source_tunnel_lining_selection_required"]
    assert middle["section"]["shotcrete_thickness"]==0.
    assert middle["construction"]["excavation_clearance"]==0.
    assert not panel._remaining_missing(middle)
    assert all(a["section"]["inner_width"]==4.4 and a["section"]["inner_height"]==3.2 for a in assets)
    assert evaluate_profile(middle,4.)[0]==6.
    assert all(not a.get("source_tunnel_lining_selection_required") for a in (assets[0],assets[2]))
    assert all(a["section"]["lining_thickness"] == .3 for a in (assets[0],assets[2]))
    dialog=AssetParameterDialog(middle)
    try:
        assert dialog.tunnel_lining_choice.currentData()=="III类"
        dialog.accept()
        assert dialog.result()==QDialog.Accepted
    finally:dialog.close()
    from 土石方计算.models.terrain import TINModel
    from 土石方计算.services.pipe_axis_continuity import calculate_checked_workbench
    import numpy as np
    assets[0]["enabled"]=assets[2]["enabled"]=False
    terrain=TINModel(np.array([[-20.,-20.,20.],[30.,-20.,20.],[30.,20.,20.],[-20.,20.,20.]]),np.array([[0,1,2],[0,2,3]]))
    _,payload=calculate_checked_workbench(terrain,panel._inputs,accuracy={"sampling_mode":"fixed","profile_step":5.})
    assert payload["status"]=="READY" and payload["concrete_volume"]>0.
    assert payload["assets"][0]["station_start"]==2.
    assert payload["assets"][0]["station_end"]==8.
    assert not warnings


def test_removed_local_source_class_is_visible_pending_after_reimport(ui,monkeypatch):
    app,create,_,warnings=ui
    snapshot=source()
    panel=create(project_provider=lambda:snapshot)
    QTest.mouseClick(panel.import_button,Qt.LeftButton)
    _local_tunnel_choice(panel,monkeypatch,"III类")
    snapshot["merged_panel"]["extra_caches"]["custom_rock_lining"].pop("III类")
    QTest.mouseClick(panel.import_button,Qt.LeftButton);app.processEvents()
    assets=[asset for _,asset in panel._all_assets()]
    middle=assets[1]
    assert (middle["station_start"],middle["station_end"])==(2.,8.)
    assert middle["source_tunnel_lining_selection_required"]
    assert middle["tunnel_lining_selection_mode"]=="pending"
    assert middle["section"].get("base_thickness") is None
    assert middle["section"].get("lining_thickness") is None
    assert "当前水面线已无III类衬砌方案" in panel.messages.toPlainText()
    assert not warnings


def test_local_manual_thickness_survives_reimport_then_explicit_source_takes_priority(ui,monkeypatch):
    app,create,_,warnings=ui
    snapshot=source()
    panel=create(project_provider=lambda:snapshot)
    QTest.mouseClick(panel.import_button,Qt.LeftButton)
    _local_tunnel_choice(panel,monkeypatch,"manual")
    QTest.mouseClick(panel.import_button,Qt.LeftButton);app.processEvents()
    middle=panel._all_assets()[1][1]
    assert (middle["station_start"],middle["station_end"])==(2.,8.)
    assert middle["section"]["base_thickness"]==.62
    assert middle["section"]["lining_thickness"]==.36
    assert middle["tunnel_lining_selection_mode"]=="manual"
    assert not middle["source_tunnel_lining_selection_required"]
    for node in snapshot["merged_panel"]["calculated_nodes"]:
        node["section_params"].update(t0=.7,t=.45,excavation_clearance=.12)
    QTest.mouseClick(panel.import_button,Qt.LeftButton);app.processEvents()
    middle=panel._all_assets()[1][1]
    assert middle["section"]["base_thickness"]==.7
    assert middle["section"]["lining_thickness"]==.45
    assert middle["construction"]["excavation_clearance"]==.12
    assert not warnings
