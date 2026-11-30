"""Saved-file regressions for publication failure and actual large sections."""
from pathlib import Path
from types import SimpleNamespace
import hashlib
import json
import numpy as np
import pytest
import manifold3d as manifold
from 土石方计算.io.network_exporter import export_network_result
from 土石方计算.services.network_alignment import build_ip_alignment


def model_fixture(tmp_path):
    source = tmp_path/'network.json';source.write_text('{"frozen":true}',encoding='utf8')
    solids = {role: manifold.Manifold.cube(size) for role,size in {
        'excavation':(2,3,4),'backfill':(1,2,3),'embankment':(1,1,2),'occupancy':(1,1,1)}.items()}
    payload = {'status':'READY','converged':True,'test_only':True,'input_hash':'frozen-export-control',
               'integration_method':'actual_closed_mesh_control','terrain':{},
               'network_file':{'path':str(source),'sha256':hashlib.sha256(source.read_bytes()).hexdigest()},
               'excavation_volume':24.,'backfill_volume':6.,'embankment_volume':2.,'total_fill_volume':8.}
    calculation = SimpleNamespace(origin=np.array([624500.0000123456,3481500.00004321,410.123456789]),solids=solids)
    return payload,calculation,source


def test_model_changed_network_after_native_write_preserves_existing_output(tmp_path,monkeypatch):
    from tools.terrain_mesh_reader import writer
    payload,calculation,source=model_fixture(tmp_path)
    target=tmp_path/'previous.3dm';target.write_bytes(b'previous model')
    audit=target.with_suffix('.3dm.audit.json');audit.write_bytes(b'previous audit')
    real=writer.append_meshes
    def changed_after_write(attached,path,specs,**kwargs):
        assert Path(path)!=target
        result=real(attached,path,specs,**kwargs)
        source.write_text('{"frozen":false}',encoding='utf8')
        return result
    monkeypatch.setattr(writer,'append_meshes',changed_after_write)
    with pytest.raises(ValueError,match='源文件已变化'):
        export_network_result(payload,target,calculation)
    assert target.read_bytes()==b'previous model' and audit.read_bytes()==b'previous audit'
    assert not list(tmp_path.glob('.network-model-*'))


def test_model_audit_publication_failure_rolls_back_old_model(tmp_path,monkeypatch):
    payload,calculation,_=model_fixture(tmp_path)
    target=tmp_path/'previous.3dm';target.write_bytes(b'previous model')
    audit=target.with_suffix('.3dm.audit.json');audit.write_bytes(b'previous audit')
    real_replace=Path.replace
    def deny_audit(path,destination):
        if path.name=='model.audit.json':raise PermissionError('audit publication denied')
        return real_replace(path,destination)
    monkeypatch.setattr(Path,'replace',deny_audit)
    with pytest.raises(PermissionError,match='publication denied'):
        export_network_result(payload,target,calculation)
    assert target.read_bytes()==b'previous model' and audit.read_bytes()==b'previous audit'
    assert not list(tmp_path.glob('.network-model-*'))


def test_successful_model_audit_binds_final_path_and_exact_file(tmp_path):
    payload,calculation,_=model_fixture(tmp_path)
    target=tmp_path/'saved.3dm'
    export_network_result(payload,target,calculation)
    audit=json.loads(target.with_suffix('.3dm.audit.json').read_text(encoding='utf8'))
    assert audit['path']==str(target.resolve())
    assert audit['sha256']==hashlib.sha256(target.read_bytes()).hexdigest()
    assert len(audit['closed_mesh_readbacks'])==4
    assert all(row['closed'] and row['all_xyz_and_faces_equal'] for row in audit['closed_mesh_readbacks'])


def section_fixture(tmp_path):
    payload,_,source=model_fixture(tmp_path)
    alignment=build_ip_alignment([{'x':0,'y':0},{'x':100,'y':0}])
    payload['inputs']={'network':{'alignment':alignment.to_dict()}}
    payload['rows']=[{'asset_id':('长标题'*120 if i==0 else f'structure-{i}'),
                      'station_start':i*20.,'station_end':(i+1)*20.} for i in range(5)]
    solids={'excavation':manifold.Manifold.cube((100,900,350)).translate((0,-450,0)),
            'backfill':manifold.Manifold.cube((100,400,150)).translate((0,-200,0)),
            'occupancy':manifold.Manifold.cube((100,2,2)).translate((0,-1,0))}
    return payload,SimpleNamespace(origin=np.zeros(3),solids=solids),source


def test_actual_900_by_350_sections_and_long_titles_save_in_four_columns_without_overlap(tmp_path):
    import ezdxf
    from ezdxf import bbox
    payload,calculation,_=section_fixture(tmp_path)
    target=tmp_path/'large-sections.dxf'
    export_network_result(payload,target,calculation)
    audit=json.loads(target.with_suffix('.dxf.audit.json').read_text(encoding='utf8'))
    assert audit['layout']['saved_no_overlap'] and audit['layout']['columns']==4
    assert [row['layout_column'] for row in audit['sections']]==[0,1,2,3,0]
    assert [row['layout_row'] for row in audit['sections']]==[0,0,0,0,1]
    saved=ezdxf.readfile(target);groups={}
    for entity in saved.modelspace():
        groups.setdefault(entity.get_xdata('QX_NETWORK_SECTION')[0].value,[]).append(entity)
    bounds=[bbox.extents(entities) for entities in groups.values()]
    for first,a in enumerate(bounds):
        for b in bounds[first+1:]:
            assert (a.extmax.x<=b.extmin.x or b.extmax.x<=a.extmin.x
                    or a.extmax.y<=b.extmin.y or b.extmax.y<=a.extmin.y)
    for record in audit['sections']:
        left,bottom,right,top=record['source_section_bounds']
        assert right-left==pytest.approx(900) and top-bottom==pytest.approx(350)
    assert audit['sha256']==hashlib.sha256(target.read_bytes()).hexdigest()


def test_changed_network_after_dxf_save_preserves_existing_target(tmp_path,monkeypatch):
    import ezdxf
    payload,calculation,source=section_fixture(tmp_path)
    target=tmp_path/'previous.dxf';target.write_bytes(b'previous drawing')
    audit=target.with_suffix('.dxf.audit.json');audit.write_bytes(b'previous audit')
    real=ezdxf.document.Drawing.saveas
    def changed_after_save(document,path,*args,**kwargs):
        value=real(document,path,*args,**kwargs)
        source.write_text('{"frozen":false}',encoding='utf8')
        return value
    monkeypatch.setattr(ezdxf.document.Drawing,'saveas',changed_after_save)
    with pytest.raises(ValueError,match='源文件已变化'):
        export_network_result(payload,target,calculation)
    assert target.read_bytes()==b'previous drawing' and audit.read_bytes()==b'previous audit'
    assert not list(tmp_path.glob('.network-sections-*'))
