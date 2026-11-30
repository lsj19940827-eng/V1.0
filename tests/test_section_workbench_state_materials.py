"""Saved-project isolation and heterogeneous pipe material editing."""
import os
import json
os.environ.setdefault("QT_QPA_PLATFORM","offscreen")

from PySide6.QtWidgets import QApplication,QDialog
from app_渠系计算前端.earthwork.workbench_panel import SectionWorkbenchPanel
from app_渠系计算前端.earthwork.workbench_parameters import AssetParameterDialog


def test_loading_empty_project_clears_previous_quantity_and_terrain():
    app=QApplication.instance() or QApplication([])
    panel=SectionWorkbenchPanel()
    try:
        panel._valid=True;panel._result={"excavation_volume":123.};panel._tin=object()
        panel._section_groups={"previous":[{"station":10.}]};panel._records=[{"station":10.}]
        panel.from_project_dict({"kind":"section_workbench","schema_version":"1.0","project_id":"new-project","workbench_inputs":{"networks":[],"pits":[]}})
        assert panel._result is None and panel._tin is None
        assert not panel._records and not panel._section_groups
        assert not panel._valid and not panel.file_delivery_button.isEnabled()
        assert panel._terrain_options["duplicate_point_policy"]=="max"
        assert panel._terrain_options["contour_crossing_policy"]=="release_conflicting_segments"
    finally:panel.shutdown();panel.close();panel.deleteLater();app.processEvents()


def test_pipe_dialog_preserves_each_material_and_source_attributes():
    app=QApplication.instance() or QApplication([])
    asset={"kind":"pressure_pipe","section_type":"circular_siphon","station_start":0.,"station_end":10.,
           "section":{"pipes":[{"inner_diameter":1.,"outer_diameter":1.2,"wall_thickness":.1,"material":"steel","source_id":"P1"},
                                {"inner_diameter":.8,"outer_diameter":1.,"wall_thickness":.1,"material":"concrete","source_id":"P2"}]}}
    dialog=AssetParameterDialog(asset)
    try:
        assert dialog.pipe_table.cellWidget(0,3).currentData()=="steel"
        assert dialog.pipe_table.cellWidget(1,3).currentData()=="concrete"
        dialog.accept()
        assert dialog.result()==QDialog.Accepted
        pipes=dialog.asset["section"]["pipes"]
        assert [p["material"] for p in pipes]==["steel","concrete"]
        assert [p["source_id"] for p in pipes]==["P1","P2"]
    finally:dialog.close();dialog.deleteLater();app.processEvents()


def test_native_file_open_path_accepts_direct_workbench_draft(tmp_path):
    app=QApplication.instance() or QApplication([])
    panel=SectionWorkbenchPanel()
    path=tmp_path/"断面输入.json"
    path.write_text(json.dumps({"networks":[{"alignment":None,"assets":[{"asset_id":"real-source","name":"待补平面轴线", "section_type":"rectangular_channel","station_start":100.,"station_end":110.,"missing_fields":["design_profile"]}]}],"pits":[]}),encoding="utf8")
    try:
        panel.open_input_async(path);assert panel.runner.wait(5000);app.processEvents()
        assert panel.table.rowCount()==1
        assert panel._inputs["networks"][0]["alignment"] is None
        assert panel._inputs["input_files"][0]["path"]==str(path)
        assert not panel._valid
    finally:panel.shutdown();panel.close();panel.deleteLater();app.processEvents()
