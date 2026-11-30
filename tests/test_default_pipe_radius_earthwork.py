"""Blank pipe radii travel through the real batch, profile and earthwork APIs."""
from copy import deepcopy
import hashlib
import json
import math

import ezdxf
import numpy as np
from openpyxl import Workbook
import pytest

from app_渠系计算前端.batch.schema import (
    INPUT_HEADERS, COL_SEQ, COL_SEGMENT, COL_BUILDING_NAME, COL_SECTION_TYPE,
    COL_X, COL_Y, COL_Q, COL_N, COL_D, COL_TURN_RADIUS, COL_PIPE_MATERIAL,
)
from 土石方计算.models.terrain import TINModel
from 土石方计算.services.batch_water_profile import calculate_batch_water_profile
from 土石方计算.services.quantity_workflow import prepare_quantity_inputs
from 土石方计算.services.batch_cover_profiles import prepare_batch_cover_profiles
from 土石方计算.services.pipe_axis_continuity import calculate_checked_workbench
from 土石方计算.io.section_exporter import export_section_result


def batch_workbook(path, *, diameter=1.2, middle_radius=None, coordinates=None):
    """Create the supported input schema, without implementing a radius default."""
    wb=Workbook();sheet=wb.active
    sheet.append(['渠道名称','默认管线','渠道级别','支管','起始水位',100.,'起始桩号',0.])
    sheet.append(INPUT_HEADERS)
    for index,(x,y) in enumerate(coordinates or [(10.,10.),(60.,10.),(60.,60.)],1):
        row=['']*len(INPUT_HEADERS)
        for column,value in {
            COL_SEQ:index,COL_SEGMENT:1,COL_BUILDING_NAME:'默认管线',COL_SECTION_TYPE:'有压管道',
            COL_X:x,COL_Y:y,COL_Q:.5,COL_N:.014,COL_D:diameter,
            COL_TURN_RADIUS:middle_radius if index==2 else None,
            COL_PIPE_MATERIAL:'预应力钢筒混凝土管_n014',
        }.items():row[column]=value
        sheet.append(row)
    wb.save(path)
    return path


def terrain():
    return TINModel(np.array([[-50.,-50.,100.],[150.,-50.,100.],
                              [150.,150.,100.],[-50.,150.,100.]]),
                    np.array([[0,1,2],[0,2,3]]))


def profile_and_inputs(path):
    before=hashlib.sha256(path.read_bytes()).hexdigest()
    project=calculate_batch_water_profile(path)
    assert hashlib.sha256(path.read_bytes()).hexdigest()==before
    inputs=prepare_quantity_inputs(project,options={'cover_depth_m':2.})
    return project,inputs


@pytest.mark.parametrize('radius,expected_radius',[(None,3.6),('0',3.6),('7.5',7.5)])
def test_batch_radius_choice_reaches_analytic_alignment_and_exported_opening(tmp_path,radius,expected_radius):
    path=batch_workbook(tmp_path/'批量管道.xlsx',middle_radius=radius)
    project,inputs=profile_and_inputs(path)
    middle=next(node for node in project['merged_panel']['calculated_nodes']
                if node.get('profile_row_id')=='xlsx-row-4')
    assert middle['turn_radius']==pytest.approx(expected_radius)
    assert bool(middle.get('turn_radius_is_explicit'))==(radius is not None and float(radius)>0)
    network,=inputs['networks']
    alignment=network['alignment']
    arcs=[element for element in alignment.elements if element['kind']=='arc']
    assert len(arcs)==(1 if expected_radius else 0)
    if arcs:
        arc,=arcs
        assert arc['radius']==pytest.approx(expected_radius)
        assert arc['length']==pytest.approx(math.pi*expected_radius/2)
    expected_length=100.-2*expected_radius+math.pi*expected_radius/2
    assert alignment.total_length==pytest.approx(expected_length)
    assert alignment.end_station==pytest.approx(project['merged_panel']['calculated_nodes'][-1]['station_MC'])
    snapshot=deepcopy(project)
    ground=terrain()
    prepared,cover=prepare_batch_cover_profiles(ground,inputs,cover_depth=2.,sample_step=20.)
    assert cover['valid']
    _,result=calculate_checked_workbench(ground,prepared,accuracy={
        'sampling_mode':'fixed','profile_step':20.,'overlap_policy':'independent_sections','max_refinements':0})
    assert project==snapshot
    assert result['validation']['overlap_policy']=='independent_sections'
    added={section['section_id'] for section in result['sections'] if section.get('curve_added')}
    assert bool(added)==bool(expected_radius)
    assert result['validation']['curve_sampling']['arc_count']==len(arcs)
    target=tmp_path/'挖填平面外包络.dxf'
    export_section_result(result,target,drawing_options={'envelopes_only':True})
    audit=json.loads(target.with_suffix('.dxf.audit.json').read_text(encoding='utf8'))
    contours=audit['plan']['opening_boundaries']['contours']
    contributors={sid for record in contours for sid in record['source_section_ids']}
    assert added<=contributors
    drawing=ezdxf.readfile(target)
    assert not drawing.audit().errors
    assert all(entity.closed for entity in drawing.modelspace().query('LWPOLYLINE'))
    assert audit['world_coordinates_unchanged']


@pytest.mark.parametrize('diameter',[.7,1.6])
def test_diameter_controls_blank_radius_without_a_global_absolute_radius(tmp_path,diameter):
    project,inputs=profile_and_inputs(batch_workbook(tmp_path/'管径.xlsx',diameter=diameter))
    middle=next(node for node in project['merged_panel']['calculated_nodes']
                if node.get('profile_row_id')=='xlsx-row-4')
    assert middle['turn_radius']==pytest.approx(3*diameter)
    arcs=[element for network in inputs['networks'] for element in network['alignment'].elements if element['kind']=='arc']
    assert len(arcs)==1 and arcs[0]['radius']==pytest.approx(3*diameter)
