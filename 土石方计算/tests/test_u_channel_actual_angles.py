"""Actual source U-channel geometry, independently integrated from its arc/walls."""
import math
from pathlib import Path
import pytest
from shapely.geometry import Polygon
from 土石方计算.services.construction_templates import _section_outer
from 土石方计算.adapters.source_adapters import load_batch_sample, adapt_profile_nodes


def test_mapeng_u_shape_matches_actual_arc_and_side_wall_normal_thickness():
    radius,wall,height,theta,alpha=.5,.2,1.5,152.,14.
    rings,metadata=_section_outer('u_channel',{'inner_radius':radius,'wall_thickness':wall,
        'inner_height':height,'u_arc_angle_degrees':theta,'u_side_angle_degrees':alpha},1024)
    ring=rings[0];p=Polygon(ring);a=math.radians(alpha);t=math.radians(theta)/2
    outer=radius+wall
    x0,z0=outer*math.sin(t),radius-outer*math.cos(t)
    top=x0+math.tan(a)*(height-z0)
    assert p.is_valid and p.bounds==pytest.approx((-top,-wall,top,height),abs=1e-12)
    # Full filled outer segment below its chord plus the trapezoid above it.
    segment=.5*outer**2*(2*t-math.sin(2*t))
    expected=segment+(x0+top)*(height-z0)
    assert p.area==pytest.approx(expected,abs=2e-6)
    assert metadata['u_arc_angle_degrees']==152
    # Offset right wall is exactly wall away, measured on its outward normal.
    inner_join=(radius*math.sin(t),radius*(1-math.cos(t)))
    distance=(top-inner_join[0])*math.cos(a)-(height-inner_join[1])*math.sin(a)
    assert distance==pytest.approx(wall,abs=1e-12)


def test_legacy_semicircle_and_vertical_walls_remain_compatible():
    ring,_=_section_outer('u_channel',{'inner_radius':.5,'wall_thickness':.2,'inner_height':1.5},1024)
    p=Polygon(ring[0]);assert p.bounds==pytest.approx((-.7,-.2,.7,1.5))
    assert p.area==pytest.approx(math.pi*.7**2/2+1.4,abs=2e-6)


@pytest.mark.parametrize('theta,alpha',[(90,0),(120,20),(160,15),(180,30),(270,0),(350,10)])
def test_nontangent_arc_wall_connections_have_valid_normal_offsets(theta,alpha):
    rings,_=_section_outer('u_channel',{'inner_radius':.5,'wall_thickness':.2,'inner_height':1.5,
        'u_arc_angle_degrees':theta,'u_side_angle_degrees':alpha},256)
    p=Polygon(rings[0]);assert p.is_valid and p.area>0 and p.bounds[1]==pytest.approx(-.2)


def test_over_semicircular_arc_is_clipped_at_actual_crest():
    r,_=_section_outer('u_channel',{'inner_radius':.5,'wall_thickness':.2,'inner_height':1.,
        'u_arc_angle_degrees':350,'u_side_angle_degrees':0},256)
    p=Polygon(r[0]);assert p.is_valid and p.bounds[3]==pytest.approx(1.)


def test_real_source_angles_are_preserved_in_all_84_u_rows():
    source=Path(__file__).resolve().parents[2]/'联动rhino8的测试文件/马鹏支渠批量计算表.xlsx'
    result=load_batch_sample(source)
    rows=[r for a in result['assets'] if a['section_type']=='u_channel' for r in a['original_fields']['records']]
    assert len(rows)==84
    assert all(r['section']['u_arc_angle_degrees']==152 and r['section']['u_side_angle_degrees']==14 for r in rows)


def test_frozen_profile_nodes_keep_u_angles():
    rows=[{'structure_type':'明渠-U形','x':x,'y':0,'section_params':{'R':.5,'theta_deg':152,'alpha_deg':14}} for x in (0,10)]
    a=adapt_profile_nodes(rows)['assets'][0]
    assert a['section']['u_arc_angle_degrees']==152 and a['section']['u_side_angle_degrees']==14


def test_u_connection_node_uses_recorded_radius_and_side_slope():
    rows=[{'structure_type':'明渠-U形','x':x,'y':0,'section_params':{'R_circle':.5,'theta_deg':152,'m':math.tan(math.radians(14))}} for x in (0,10)]
    s=adapt_profile_nodes(rows)['assets'][0]['section']
    assert s['inner_radius']==.5 and s['u_side_angle_degrees']==pytest.approx(14)


def test_arch_profile_keeps_arch_angle_and_recovers_explicit_total_height():
    rows=[{'structure_type':'暗涵-圆拱直墙型','x':x,'y':0,'structure_height':1.9,
           'section_params':{'B':1.8,'theta_deg':180}} for x in (0,10)]
    s=adapt_profile_nodes(rows)['assets'][0]['section']
    assert s['arch_angle_degrees']==180 and s['wall_height']==pytest.approx(1)
