"""断面法手算、真实曲率与上下分层扣重参照；不使用实体后端。"""
from copy import deepcopy
import builtins
import math

import numpy as np
import pytest
from shapely.geometry import box

from 土石方计算.models.terrain import TINModel
from 土石方计算.services.network_alignment import NetworkAlignment, build_ip_alignment
from 土石方计算.services.network_section_calculator import (
    calculate_network_sections, polygon_metrics, NetworkSectionCalculationError)


def terrain(z=10):
    return TINModel(np.array([[-100,-100,z],[100,-100,z],[100,100,z],[-100,100,z]],float),
                    np.array([[0,1,2],[0,2,3]]))


def asset(identifier='a',start=0,end=10,z=8,kind='rectangular_culvert'):
    return {'asset_id':identifier,'name':identifier,'station_start':start,'station_end':end,'section_type':kind,
        'section':{'inner_width':2.,'inner_height':1.,'wall_thickness':.2,'base_thickness':.2,
                   'roof_thickness':.2,'wall_height':.8,'arch_angle_degrees':180,
                   'foundation_width':3.,'foundation_height':1.},
        'construction':{'target_mode':'restore_terrain','working_space_left':.5,'working_space_right':.5,
            'bedding_thickness':.1,'bedding_extension':.2,'excavation_slope_left':0.,'excavation_slope_right':0.,
            'excavation_clearance':.3},
        'profile_points':[{'station':start,'elevation':z},{'station':end,'elevation':z}]}


def line():
    return build_ip_alignment([{'x':0,'y':0},{'x':10,'y':0}])


def arc(radius=10,sweep=math.pi/2):
    length=radius*abs(sweep)
    return NetworkAlignment([{'kind':'arc','station_start':0.,'station_end':length,'length':length,
        'center_xy':[0.,0.],'radius':radius,'start_angle':0.,'sweep_angle':sweep}],[])


def calculate(assets,alignment=None,**kw):
    return calculate_network_sections(terrain(),{'alignment':alignment or line(),'assets':assets},
        profile_step=5,relative_tolerance=.001,absolute_tolerance=.01,max_refinements=2,**kw)


def test_no_three_dimensional_backend_and_hand_culvert(monkeypatch):
    original=builtins.__import__
    def forbid(name,*args,**kwargs):
        if name.startswith('manifold3d'):
            raise AssertionError('断面法不得导入实体后端')
        return original(name,*args,**kwargs)
    monkeypatch.setattr(builtins,'__import__',forbid)
    r=calculate([asset()])
    assert r.quantities['excavation_volume']==pytest.approx(87.4)
    assert r.quantities['backfill_volume']==pytest.approx(51.)
    assert r.converged
    assert all(s['mid_station']==s['station_start']+(s['station_end']-s['station_start'])/2 for s in r.segments)


def test_section_moment_and_cross_center_absolute_jacobian():
    q=polygon_metrics(box(-15,0,15,2),.1)
    assert q['area']==60
    assert q['first_moment_u']==0
    assert q['weighted_area']==pytest.approx(65.)
    assert polygon_metrics(box(0,0,3,2),.1)['weighted_area']==pytest.approx(6.9)
    assert polygon_metrics(box(-3,0,0,2),-.1)['weighted_area']==pytest.approx(6.9)


@pytest.mark.parametrize('width',[3.,30.])
def test_true_quarter_circle_and_cross_center_hand_integral(width):
    al=arc(); a=asset(end=al.end_station,kind='box_foundation')
    a['section']['foundation_width']=width
    a['construction'].update(working_space_left=0,working_space_right=0,bedding_thickness=0,bedding_extension=0)
    r=calculate([a],al)
    area=polygon_metrics(box(-width/2,8,width/2,10),.1)['weighted_area']
    assert r.quantities['excavation_volume']==pytest.approx(area*al.total_length,rel=1e-10)


def test_identical_assets_are_deducted_in_Z_intervals():
    r=calculate([asset('a'),asset('b')])
    assert r.quantities['excavation_volume']==pytest.approx(87.4)
    assert r.assets[1]['excavation_volume']==pytest.approx(0,abs=1e-9)
    assert r.assets[1]['backfill_volume']==pytest.approx(0,abs=1e-9)
    assert r.convergence_history[-1]['overlap_correction_volumes']['excavation_volume']==pytest.approx(87.4)


def test_vertical_stacked_tunnels_same_XY_are_both_retained():
    a=asset('a',z=7,kind='arch_tunnel'); b=asset('b',z=3,kind='arch_tunnel')
    one=calculate([a]); two=calculate([a,b])
    assert two.quantities['excavation_volume']==pytest.approx(2*one.quantities['excavation_volume'])
    assert two.quantities['backfill_volume']==pytest.approx(2*one.quantities['backfill_volume'])


def test_above_ground_open_channel_has_new_embankment():
    a=asset(z=10.5,kind='rectangular_channel')
    a['construction'].update(target_mode='union_terrain',bank_top_width_left=.5,bank_top_width_right=.5,
                            bank_slope_left=1.,bank_slope_right=1.)
    r=calculate([a])
    assert r.quantities['excavation_volume']==0
    assert r.quantities['embankment_volume']>0
    assert r.quantities['total_fill_volume']==r.quantities['embankment_volume']


def test_design_profile_break_is_an_explicit_cell_boundary():
    a=asset();a['profile_points'].insert(1,{'station':3.17,'elevation':7.5})
    r=calculate([a])
    assert any(s['station_start']==3.17 for s in r.segments)
    assert not any(s['station_start']<3.17<s['station_end'] for s in r.segments)
    assert any(s['station']==3.17 for s in r.sections)


def test_actual_terrain_hole_is_rejected():
    t=TINModel(np.array([[-100,-100,10],[100,-100,10],[100,-3,10],[-100,-3,10],
                        [-100,3,10],[100,3,10],[100,100,10],[-100,100,10]],float),
               np.array([[0,1,2],[0,2,3],[4,5,6],[4,6,7]]))
    with pytest.raises(NetworkSectionCalculationError,match='缺测'):
        calculate_network_sections(t,{'alignment':line(),'assets':[asset()]})


def test_tunnel_never_becomes_open_cut_to_ground():
    a=asset(kind='arch_tunnel',z=4)
    r=calculate([a])
    assert max(y for s in r.sections for p in s['construction_geometry']['excavation']['coordinates'] for x,y in p)<7
    a['profile_points']=[{'station':0,'elevation':10},{'station':10,'elevation':10}]
    with pytest.raises(NetworkSectionCalculationError,match='暗挖隧洞出露'):
        calculate([a])


def test_each_asset_and_global_three_components_are_compared():
    r=calculate([asset('a'),asset('b')])
    checks=r.convergence_history[-1]['checks']
    assert len(checks)==9
    assert {c['asset_id'] for c in checks}=={'a','b','GLOBAL'}
    d=r.to_dict()
    assert not d['validation']['three_dimensional_quantity_backend']
    assert d['sections'] and d['segments']
