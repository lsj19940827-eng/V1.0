"""Whole-route completeness, source protection and saved calculation geometry."""
import copy
import csv
import json
import os
from pathlib import Path
import time
import threading

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
import rhino3dm as r

from 土石方计算.services.network_alignment import build_ip_alignment
from 土石方计算.services.network_project import load_network, validate_network_extent, calculate_network_request
from 土石方计算.io.independent_terrain import load_terrain
from 土石方计算.io.network_exporter import export_network_result


@pytest.fixture
def full_input(tmp_path):
    mesh=r.Mesh(); mesh.Vertices.UseDoublePrecisionVertices=True
    for p in [(-20,-20,10),(30,-20,10),(30,20,10),(-20,20,10)]: mesh.Vertices.Add(*p)
    mesh.Faces.AddFace(0,1,2);mesh.Faces.AddFace(0,2,3)
    model=r.File3dm();model.Settings.ModelUnitSystem=r.UnitSystem.Meters;model.Objects.AddMesh(mesh,r.ObjectAttributes())
    terrain=tmp_path/'原地形.3dm';assert model.Write(str(terrain),8)
    network={'schema_version':'1.0','test_only':True,'name':'完整测试沟槽',
        'alignment':build_ip_alignment([{'x':0,'y':0},{'x':10,'y':0}]).to_dict(),
        'assets':[{'asset_id':'a','name':'暗涵','enabled':True,'station_start':0,'station_end':10,'section_type':'rectangular_culvert',
            'section':{'inner_width':2.,'inner_height':1.,'wall_thickness':.2,'base_thickness':.2,'roof_thickness':.2},
            'construction':{'target_mode':'restore_terrain','working_space_left':.5,'working_space_right':.5,
                'bedding_thickness':.1,'bedding_extension':.2,'excavation_slope_left':0.,'excavation_slope_right':0.},
            'profile_points':[{'station':0,'elevation':8},{'station':10,'elevation':8}]}]}
    path=tmp_path/'全线输入.json';path.write_text(json.dumps(network),encoding='utf8')
    return terrain,path


def test_full_network_rejects_gaps_and_disabled_assets(full_input):
    _,path=full_input; network,_=load_network(path)
    validate_network_extent(network)
    bad=copy.deepcopy(network);bad['assets'][0]['station_start']=1
    with pytest.raises(ValueError,match='未分配'):validate_network_extent(bad)
    bad=copy.deepcopy(network);bad['assets'][0]['enabled']=False
    with pytest.raises(ValueError,match='未启用'):validate_network_extent(bad)


@pytest.mark.parametrize('suffix',['.json','.csv','.3dm','.dxf'])
def test_saved_full_network_matches_hand_quantities_and_preserves_source(full_input,tmp_path,suffix):
    terrain,path=full_input;before=terrain.read_bytes();network,identity=load_network(path)
    result,payload=calculate_network_request(load_terrain(terrain),network,accuracy={'profile_step':5.,'max_refinements':2})
    payload['network_file']=identity
    assert payload['excavation_volume']==pytest.approx(87.4,abs=1e-7)
    assert payload['backfill_volume']==pytest.approx(51.,abs=1e-7)
    assert payload['total_fill_volume']==pytest.approx(51.,abs=1e-7)
    target=tmp_path/('全线成果_TEST'+suffix)
    export_network_result(payload,target,result)
    assert terrain.read_bytes()==before
    if suffix=='.3dm':
        audit=json.loads(target.with_suffix('.3dm.audit.json').read_text(encoding='utf8'))
        assert audit['full_original_terrain_exact']
        assert audit['saved_curve_xyz_exact']
        assert audit['quantity_requires_closed_solids'] is False
        assert audit['added_curve_count'] > 0
        reopened=r.File3dm.Read(str(target))
        assert any(obj.Attributes.GetUserString('qx_section_role')=='backfill' for obj in reopened.Objects)
    elif suffix=='.dxf':
        import ezdxf
        drawing=ezdxf.readfile(target);assert not drawing.audit().errors
        assert len(drawing.modelspace().query('LWPOLYLINE[layer=="周边回填"]'))>0
        assert len(drawing.modelspace().query('HATCH[layer=="周边回填"]'))>0
    elif suffix=='.csv':
        with target.open(encoding='utf-8-sig',newline='') as stream:rows=list(csv.reader(stream))
        assert float(rows[1][1])==pytest.approx(87.4)
    else:
        saved=json.loads(target.read_text(encoding='utf8'));assert saved['inputs']['network']['test_only']
    with pytest.raises(ValueError,match='覆盖'):export_network_result(payload,terrain,result)
    with pytest.raises(ValueError,match='覆盖'):export_network_result(payload,path,result)


def test_actual_network_workbench_button_and_history_recalculation(full_input,tmp_path):
    from PySide6.QtWidgets import QApplication
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from app_渠系计算前端.earthwork.network_panel import NetworkEarthworkPanel
    terrain,path=full_input;app=QApplication.instance() or QApplication([]);panel=NetworkEarthworkPanel()
    try:
        panel.load_input(path);panel.terrain_path.setText(str(terrain))
        QTest.mouseClick(panel.calculate_button,Qt.LeftButton)
        deadline=time.monotonic()+15
        while panel.runner.isRunning() and time.monotonic()<deadline:
            app.processEvents();time.sleep(.005)
        app.processEvents()
        assert not panel.runner.isRunning(),panel.messages.toPlainText()
        assert panel._result['excavation_volume']==pytest.approx(87.4,abs=1e-7)
        assert panel.table.rowCount()==1 and panel.export_button.isEnabled()
        state=panel.to_project_dict();panel.from_project_dict(state)
        assert panel._result is None and not panel.export_button.isEnabled()
        assert panel.network_path.text()==str(path)
    finally:
        panel.shutdown();assert panel.runner.wait(10000);panel.close();panel.deleteLater();app.processEvents()


@pytest.mark.parametrize("entry", ["calculate", "read_input"])
def test_network_input_loading_runs_in_background_with_immediate_cancel_feedback(monkeypatch, entry):
    from PySide6.QtWidgets import QApplication
    from PySide6.QtCore import QThread, Qt
    from PySide6.QtTest import QTest
    from app_渠系计算前端.earthwork.network_panel import NetworkEarthworkPanel
    import 土石方计算.services.network_project as project
    app = QApplication.instance() or QApplication([])
    panel = NetworkEarthworkPanel()
    entered, release = threading.Event(), threading.Event()
    threads = []
    def held_read(path):
        threads.append(QThread.currentThread())
        entered.set()
        assert release.wait(10)
        return None, None
    monkeypatch.setattr(project, "load_network", held_read)
    def wait_for(condition):
        deadline = time.monotonic() + 5
        while not condition() and time.monotonic() < deadline:
            app.processEvents()
            time.sleep(.005)
        app.processEvents()
        assert condition()
    try:
        panel.progress.setValue(100)
        if entry == "calculate":
            panel.start_calculation()
        else:
            panel.load_input("全线输入.json", background=True)
        assert panel.feedback.active and panel.progress.maximum() == 0
        assert "正在" in panel.feedback.message_label.text()
        assert not panel.calculate_button.isEnabled()
        wait_for(entered.is_set)
        assert threads and threads[0] != panel.thread()
        QTest.mouseClick(panel.cancel_button, Qt.LeftButton)
        assert "正在取消" in panel.feedback.state_label.text()
        assert not panel.cancel_button.isEnabled()
        release.set()
        wait_for(lambda: not panel.runner.isRunning())
        assert not panel.feedback.active
        assert "已取消" in panel.feedback.state_label.text()
        assert panel._result is None and panel.calculate_button.isEnabled()
        assert panel.progress.value() == 0
        finished_message = panel.feedback.message_label.text()
        panel._task_progress(panel.feedback.generation, "sections", .8, "迟到的进度")
        assert panel.feedback.message_label.text() == finished_message
    finally:
        release.set()
        panel.shutdown(); assert panel.runner.wait(5000)
        panel.close(); panel.deleteLater(); app.processEvents()
