"""The workbench exposes calculation choices without changing source design."""
from copy import deepcopy
import json

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

from test_section_workbench_ui import ui,terrain_file,inputs,ready


def test_checkbox_invalidates_result_and_retains_saved_quantities(ui,terrain_file):
    app,create,_,warnings=ui
    panel=ready(ui,terrain_file)
    result=deepcopy(panel._result)
    design=deepcopy(panel._all_assets()[0][1]["design_profile"])
    from test_section_workbench_ui import wait_for
    wait_for(app, lambda: not panel.runner.isRunning())
    panel.table.item(0,0).setCheckState(Qt.Unchecked)
    wait_for(app, lambda: not panel.runner.isRunning())
    assert panel._all_assets()[0][1]["enabled"] is False
    assert panel._all_assets()[0][1]["design_profile"]==design
    assert panel._result==result and not panel._valid
    assert panel.file_delivery_button.isEnabled()
    assert panel.file_delivery_button.text()=="打开上次成果目录"
    assert not panel.calculate_button.isEnabled()
    reopened=create()
    reopened.from_project_dict(json.loads(json.dumps(panel.to_project_dict())))
    assert reopened.table.item(0,0).checkState()==Qt.Unchecked
    assert reopened._result==json.loads(json.dumps(result)) and not reopened._valid
    assert not warnings


def test_batch_exclusion_changes_only_the_visible_structure_kind(ui):
    app,create,_,warnings=ui
    panel=create()
    data=inputs()
    tunnel=deepcopy(data["networks"][0]["assets"][0])
    tunnel.update(asset_id="T",name="隧洞",kind="tunnel",section_type="arch_tunnel")
    tunnel["section"].update(lining_thickness=.3,shotcrete_thickness=.1)
    tunnel["construction"]["excavation_clearance"]=.1
    data["networks"][0]["assets"].append(tunnel)
    panel._inputs=data
    panel._refresh_assets()
    panel.structure_filter.setCurrentIndex(panel.structure_filter.findText("圆拱直墙隧洞（1）"))
    QTest.mouseClick(panel.exclude_visible_button,Qt.LeftButton)
    app.processEvents()
    assert data["networks"][0]["assets"][0].get("enabled",True)
    assert tunnel["enabled"] is False
    assert panel.table.item(1,0).checkState()==Qt.Unchecked
    assert panel.structure_filter.currentText()=="圆拱直墙隧洞（1）"
    QTest.mouseClick(panel.include_visible_button,Qt.LeftButton)
    assert tunnel["enabled"] is True
    assert not warnings


def test_pending_draft_prevents_inclusion_change(ui,monkeypatch):
    app,create,_,_=ui
    panel=create()
    panel._inputs=inputs()
    panel._refresh_assets()
    monkeypatch.setattr(panel,"_require_applied_workspace",lambda:False)
    from test_section_workbench_ui import wait_for
    wait_for(app, lambda: not panel.runner.isRunning())
    panel.table.item(0,0).setCheckState(Qt.Unchecked)
    app.processEvents()
    assert panel._all_assets()[0][1].get("enabled",True)
    assert panel.table.item(0,0).checkState()==Qt.Checked


def test_same_source_refresh_retains_calculation_selection(ui):
    app,create,_,warnings=ui
    snapshot={"merged_panel":{"calculated_nodes":[
        {"profile_row_id":str(x),"structure_type":"明渠-矩形","name":"A", "x":x,"y":0.,
         "station_MC":x,"bottom_elevation":8.,"top_elevation":9.,"structure_height":1.,
         "section_params":{"B":2.}}
        for x in (0.,10.)]}}
    panel=create(project_provider=lambda:snapshot)
    QTest.mouseClick(panel.import_button,Qt.LeftButton)
    from test_section_workbench_ui import wait_for
    wait_for(app, lambda: not panel.runner.isRunning())
    panel.table.item(0,0).setCheckState(Qt.Unchecked)
    QTest.mouseClick(panel.import_button,Qt.LeftButton)
    wait_for(app, lambda: not panel.runner.isRunning())
    assert panel._all_assets()[0][1]["enabled"] is False
    assert panel.table.item(0,0).checkState()==Qt.Unchecked
    assert not warnings
