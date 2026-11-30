"""Reopen the actual drawing-bound delivery in the main workbench and capture UI."""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM","offscreen")
sys.stdout.reconfigure(encoding="utf8")

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont,QFontDatabase
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication,QDialog,QMessageBox,QTableWidget
from matplotlib import font_manager,rcParams

from app_渠系计算前端.project_codec import ProjectCodec
from app_渠系计算前端.earthwork.workbench_panel import SectionWorkbenchPanel


def main():
    directory=ROOT/"outputs/真实断面参与算量_20261016/马鹏_参数化真实构造"
    project_path=directory/"一键成果/算量工程.qxproj"
    screenshots=directory/"界面回读"
    screenshots.mkdir(exist_ok=True)
    app=QApplication.instance() or QApplication([])
    for path in (Path("C:/Windows/Fonts/msyh.ttc"),Path("C:/Windows/Fonts/arial.ttf")):
        if path.exists():QFontDatabase.addApplicationFont(str(path))
    app.setFont(QFont("Microsoft YaHei",9))
    font_manager.fontManager.addfont("C:/Windows/Fonts/msyh.ttc")
    rcParams["font.sans-serif"]=["Microsoft YaHei"]
    rcParams["axes.unicode_minus"]=False
    project=ProjectCodec.read(str(project_path))
    state=project["earthwork_panel"]
    assert not state.get("resource_issues"),state.get("resource_issues")
    warnings=[]
    QMessageBox.warning=lambda *args:warnings.append(str(args[-1]))
    panel=SectionWorkbenchPanel(project_provider=lambda:project)
    captured=[]
    try:
        panel.resize(1660,1060)
        panel.from_project_dict(state)
        assert panel._valid,"实际保存工程在主程序中被判为历史/无效成果"
        assert panel.export_button.isEnabled()
        selection=next(i for i,(_,asset) in enumerate(panel._all_assets()) if asset["section"].get("component_specs"))
        panel.table.selectRow(selection)
        panel.slider.setValue(len(panel._records)//2)
        panel.show();app.processEvents();panel.canvas.draw();app.processEvents()
        assert panel.grab().save(str(screenshots/"01_真实材料横断面.png"))
        _,asset=panel.selected_asset()
        actual_height=asset["section"]["inner_height"]
        active=panel._records[panel.slider.value()]
        assert active["structure_geometry"].get("component_regions")
        assert active["structure_geometry"].get("component_surfaces")
        capture_name=[""]
        def capture(dialog):
            dialog.show();app.processEvents()
            if capture_name[0]=="02_材料构件工程量.png":
                table=dialog.findChild(QTableWidget)
                row=next(i for i in range(table.rowCount()) if any(table.item(i,j) and "M10" in table.item(i,j).text() for j in range(table.columnCount())))
                table.selectRow(row);table.scrollToItem(table.item(row,0));app.processEvents()
            assert dialog.grab().save(str(screenshots/capture_name[0]))
            captured.append({"file":capture_name[0],"window_title":dialog.windowTitle()})
            dialog.reject();return QDialog.Rejected
        QDialog.exec=capture
        for button,name in ((panel.component_button,"02_材料构件工程量.png"),
                            (panel.parameter_button,"03_参数化构造参数.png"),
                            (panel.binding_button,"04_图纸构造绑定.png")):
            capture_name[0]=name
            QTest.mouseClick(button,Qt.LeftButton);app.processEvents()
        assert len(captured)==3 and not warnings,warnings
        audit={"status":"PASS","project_path":str(project_path),"main_program_result_current":panel._valid,
            "export_enabled":panel.export_button.isEnabled(),"resource_issues":state.get("resource_issues",[]),
            "actual_inner_height_m":actual_height,"has_fixed_drawing_height_override":"structural_inner_height" in asset["section"],
            "active_section_id":active["section_id"],"active_station_m":active["station"],
            "material_quantity_item_count":len(panel._result["quantity_items"]),
            "screenshots":["01_真实材料横断面.png",*captured],"warnings":warnings}
        assert not audit["has_fixed_drawing_height_override"]
        (screenshots/"实际工程界面回读验收.json").write_text(json.dumps(audit,ensure_ascii=False,indent=2),encoding="utf8")
        print(json.dumps(audit,ensure_ascii=False),flush=True)
    finally:
        panel.shutdown();panel.close();panel.deleteLater();app.processEvents()


if __name__=="__main__":main()
