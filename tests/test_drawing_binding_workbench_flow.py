"""Real workbench buttons retain parameterized design and engineering edits."""
from copy import deepcopy
import json
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox, QPushButton

from app_渠系计算前端.earthwork.workbench_panel import SectionWorkbenchPanel
from app_渠系计算前端.earthwork.workbench_parameters import AssetParameterDialog
from app_渠系计算前端.earthwork.project_resources import prepare_project_resources
from app_渠系计算前端.project_codec import ProjectCodec
from test_section_workbench_ui import wait_for
from 土石方计算.models.terrain import TINModel
from 土石方计算.services.workbench_calculator import calculate_workbench


def test_import_edit_recalculate_waterline_reopen_keeps_actual_height_and_user_thickness(tmp_path, monkeypatch):
    app=QApplication.instance() or QApplication([])
    snapshot={"version":"2.0","water_profile_panel":{"water_result_current":True,
        "project_settings":{"channel_name":"马鹏","channel_level":"支渠"},
        "calculated_nodes":[{"profile_row_id":f"real-row-{i}","structure_type":"明渠-U形","name":"明渠",
            "x":x,"y":0.,"station_MC":x,"structure_height":1.151,"bottom_elevation":8.,"top_elevation":9.151,
            "section_params":{"R_circle":.5,"H_total":1.151,"theta_deg":152.,"m":.249328}}
            for i,x in enumerate((0.,20.))]}}
    warnings=[]
    monkeypatch.setattr(QMessageBox,"warning",lambda *a:warnings.append(a[-1]))
    panel=SectionWorkbenchPanel(project_provider=lambda:snapshot)
    panel.resize(1280, 820)
    panel.show()
    monkeypatch.setattr(panel,"preview_selected",lambda:None)
    try:
        QTest.mouseClick(panel.import_button, Qt.LeftButton)
        wait_for(app, lambda: not panel.runner.isRunning())
        # Matching is a recommendation until the engineer chooses a scheme.
        assert not panel._inputs.get("drawing_bindings")
        from 土石方计算.services.drawing_bindings import binding_candidates,apply_drawing_bindings
        requests=[row for row in binding_candidates(panel._inputs) if row.get("auto_applicable") and row.get("status")=="ready"]
        report=apply_drawing_bindings(panel._inputs,requests)
        assert report["applied_count"]
        asset=panel._all_assets()[0][1]
        assert asset["section"]["inner_height"]==1.151
        assert asset["section"]["base_thickness"]==.08
        assert panel._inputs["drawing_bindings"]
        def edit(dialog):
            assert not dialog.edit_scope
            dialog.fields["section.base_thickness"].setText("0.11")
            dialog.accept();return dialog.result()
        monkeypatch.setattr(AssetParameterDialog,"exec",edit)
        panel.section_page_button.click()
        tree = panel.preparation_tree
        building = next(item for (_, asset_id), item in panel._preparation_items.items()
                        if asset_id == asset["asset_id"])
        tree.scrollToItem(building)
        QTest.mouseClick(tree.viewport(), Qt.LeftButton, pos=tree.visualItemRect(building).center())
        app.processEvents()
        board = panel._section_workspace
        assert not any(button.text() == "批量设置施工参数" and button.isVisible()
                       for button in panel.section_scroll.findChildren(QPushButton))
        assert board.advanced_parameters_button.isVisible() and board.advanced_parameters_button.isEnabled()
        board.advanced_parameters_button.click()
        assert panel._all_assets()[0][1]["section"]["base_thickness"] == .08
        assert board.apply_button.isEnabled()
        board.apply_button.click()
        app.processEvents()
        assert panel._all_assets()[0][1]["section"]["base_thickness"]==.11
        for node in snapshot["water_profile_panel"]["calculated_nodes"]:
            node.update(structure_height=1.67,top_elevation=9.67)
            node["section_params"]["H_total"]=1.67
        panel.source_page_button.click()
        QTest.mouseClick(panel.import_button, Qt.LeftButton)
        wait_for(app, lambda: not panel.runner.isRunning())
        actual=panel._all_assets()[0][1]
        assert actual["section"]["inner_height"]==1.67
        assert "structural_inner_height" not in actual["section"]
        assert actual["section"]["base_thickness"]==.11
        assert actual["parameter_sources"]["section.base_thickness"].startswith("用户")
        assert not warnings,warnings
        saved=deepcopy(snapshot);saved["earthwork_panel"]=panel.to_project_dict()
        target=tmp_path/"参数化绑定.qxproj"
        saved=prepare_project_resources(saved,target)
        target.write_text(json.dumps(saved,ensure_ascii=False),encoding="utf8")
        reopened=ProjectCodec.read(str(target))["earthwork_panel"]["workbench_inputs"]
        assert reopened["drawing_bindings"] and not reopened.get("drawing_binding_issues")
        source=deepcopy(reopened)
        tin=TINModel(np.array([[-100.,-100.,12.],[100.,-100.,12.],[100.,100.,12.],[-100.,100.,12.]]),np.array([[0,1,2],[0,2,3]]))
        _,payload=calculate_workbench(tin,source,accuracy={"profile_step":10.,"max_refinements":1})
        assert payload["section_scheme_binding_validation"]["valid"]
        assert payload["concrete_volume"]>0
        assert payload["quantity_items"]
        assert all(s["structure_geometry"]["net_void"] for s in payload["sections"])
    finally:
        panel.shutdown();panel.close();panel.deleteLater();app.processEvents()
