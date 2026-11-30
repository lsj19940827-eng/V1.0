"""Saved section records and drawings are independent of solid-model backends."""
import copy
import csv
import hashlib
import json
import sys
from types import SimpleNamespace

import numpy as np
import pytest
from shapely.geometry import box, mapping

from 土石方计算.io.section_exporter import METHOD, export_section_result


def payload_fixture():
    from 土石方计算.services.network_alignment import build_ip_alignment
    quantities=dict(excavation_volume=200.,backfill_volume=50.,embankment_volume=10.,total_fill_volume=60.)
    alignment=build_ip_alignment([{'x':436000.,'y':3042000.},{'x':436010.,'y':3042000.}])
    asset={'asset_id':'test-1','name':'测试渠','kind':'open_channel','section_type':'rectangular_channel',
           'source_type':'TEST','station_start':0.,'station_end':10.,'length':10.,**quantities}
    sections=[]
    for index,station in enumerate((0.,5.,10.)):
        roles={name:{'geometry':mapping(geometry),'area':geometry.area,'first_moment_u':geometry.area*geometry.centroid.x,
                     'weighted_area':geometry.area} for name,geometry in {
            'excavation':box(-2,2300,2,2305),'backfill':box(1,2300,2,2305),'embankment':box(-3,2305,-2,2306)}.items()}
        sections.append({'section_id':f's{index}','asset_id':'test-1','station':station,'primitive_id':0,'side':'interior',
            'center_xy':[436000.+station,3042000.],'tangent':[1.,0.],'curvature_right':0.,'design_elevation':2301.,
            'ground_points':[[-4.,2305.],[0.,2305.],[4.,2305.]],'roles':roles,
            'construction_geometry':{'permanent':mapping(box(-1,2301,1,2303))}})
    segments=[{'asset_id':'test-1','station_start':0.,'station_end':10.,'mid_station':5.,'length':10.,
               'start_section_id':'s0','mid_section_id':'s1','end_section_id':'s2','successive_error3':[0.,0.,0.],**quantities}]
    return {'method':METHOD,'integration_method':METHOD,'status':'READY','converged':True,'test_only':True,
            'input_hash':'fixed-section-input','terrain':{},'inputs':{'network':{'assets':[asset],'alignment':alignment.to_dict()}},
            'rows':[asset],'assets':[asset],'sections':sections,'segments':segments,
            'convergence_history':[{'converged':True}],'validation':{'converged':True},**quantities}


def test_three_CSV_tables_and_full_JSON_are_saved_without_manifold(tmp_path,monkeypatch):
    from 土石方计算.io.network_exporter import export_network_result
    monkeypatch.setitem(sys.modules,'manifold3d',None)
    payload=payload_fixture();before=copy.deepcopy(payload)
    for filename,table,count in [('全线分项工程量_TEST.csv','assets',1),('逐断面面积_TEST.csv','sections',3),('分段积分_TEST.csv','segments',1)]:
        target=tmp_path/filename;export_network_result(payload,target)
        audit=json.loads(target.with_suffix('.csv.audit.json').read_text(encoding='utf8'))
        assert audit['table']==table and audit['record_count']==count and audit['saved_record_count_exact']
        with target.open(encoding='utf-8-sig',newline='') as stream:rows=list(csv.reader(stream))
        assert len(rows)==count+7 and rows[3]==['输入摘要',payload['input_hash']]
    target=tmp_path/'full.json';export_network_result(payload,target)
    assert json.loads(target.read_text(encoding='utf8'))==json.loads(json.dumps(payload))
    assert payload==before


def test_DXF_contains_actual_section_groups_and_reopens_without_overlap(tmp_path,monkeypatch):
    monkeypatch.setitem(sys.modules,'manifold3d',None)
    payload=payload_fixture();target=tmp_path/'施工断面_TEST.dxf'
    export_section_result(payload,target)
    audit=json.loads(target.with_suffix('.dxf.audit.json').read_text(encoding='utf8'))
    assert audit['saved_no_overlap'] and audit['audit_errors']==0
    assert audit['display_section_count']==3 and audit['complete_section_count']==3
    assert audit['sha256']==hashlib.sha256(target.read_bytes()).hexdigest()


def test_3DM_retains_original_TIN_and_exact_section_curves_without_closed_solids(tmp_path):
    from tools.terrain_mesh_reader.writer import append_meshes
    source=tmp_path/'terrain.3dm'
    vertices=np.array([[435990.123456789,3041990.123456789,2305.],[436020.,3041990.123456789,2305.],
                       [436020.,3042010.,2305.],[435990.123456789,3042010.,2305.]],dtype=np.float64)
    append_meshes(None,source,[{'vertices':vertices,'faces':np.array([[0,1,2],[0,2,3]],dtype=np.int64),
                               'name':'original terrain','require_closed':False}])
    payload=payload_fixture();payload['terrain']={'path':str(source),'source_sha256':hashlib.sha256(source.read_bytes()).hexdigest()}
    target=tmp_path/'display.3dm';export_section_result(payload,target)
    audit=json.loads(target.with_suffix('.3dm.audit.json').read_text(encoding='utf8'))
    assert audit['full_original_terrain_exact'] and audit['saved_curve_xyz_exact']
    assert audit['quantity_requires_closed_solids'] is False and audit['added_curve_count']>3


def test_drawing_failure_preserves_previously_saved_quantities_and_target(tmp_path,monkeypatch):
    from 土石方计算.io import section_exporter
    payload=payload_fixture();quantity=tmp_path/'result.json';export_section_result(payload,quantity)
    before=quantity.read_bytes();target=tmp_path/'old.3dm';target.write_bytes(b'previous display')
    def fail(*args):raise ValueError('display writer unavailable')
    monkeypatch.setattr(section_exporter,'_model',fail)
    with pytest.raises(ValueError,match='display writer unavailable'):export_section_result(payload,target)
    assert quantity.read_bytes()==before and payload['converged'] and target.read_bytes()==b'previous display'


def test_default_service_dispatches_to_section_method_with_complete_record_snapshot(monkeypatch):
    from 土石方计算.services.network_project import calculate_network_request
    from 土石方计算.services import network_section_calculator
    from 土石方计算.services.network_alignment import NetworkAlignment
    from 土石方计算.models.terrain import TINModel
    payload=payload_fixture();network=copy.deepcopy(payload['inputs']['network']);network['test_only']=True
    network['alignment']=NetworkAlignment.from_dict(network['alignment'])
    calls=[]
    def calculate(tin,restored,**kwargs):
        calls.append(kwargs)
        return SimpleNamespace(to_dict=lambda:copy.deepcopy(payload), validation=payload['validation'])
    monkeypatch.setattr(network_section_calculator,'calculate_network_sections',calculate)
    monkeypatch.setitem(sys.modules,'manifold3d',None)
    tin=TINModel(np.array([[435990.,3041990.,2305.],[436020.,3041990.,2305.],[436020.,3042010.,2305.],[435990.,3042010.,2305.]]),np.array([[0,1,2],[0,2,3]]))
    tin.import_report={'units':'m'}
    _,result=calculate_network_request(tin,network,accuracy={'profile_step':5.})
    assert calls[0]['keep_sections'] is True and 'keep_solids' not in calls[0]
    assert result['inputs']['calculation_method']=='sections' and result['method']==METHOD


def test_UI_export_error_retains_completed_section_quantities(monkeypatch):
    monkeypatch.setenv('QT_QPA_PLATFORM','offscreen')
    from PySide6.QtWidgets import QApplication
    from app_渠系计算前端.earthwork.network_panel import NetworkEarthworkPanel
    app=QApplication.instance() or QApplication([])
    panel=NetworkEarthworkPanel();payload=payload_fixture()
    panel._calculated((None,payload));summary=panel.summary.text()
    panel._export_failed(ValueError('display unavailable'))
    assert panel._result is payload and panel.summary.text()==summary and panel.export_button.isEnabled()
    panel.shutdown();panel.deleteLater();app.processEvents()
