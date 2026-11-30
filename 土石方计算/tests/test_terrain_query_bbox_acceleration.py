"""完整旧剖线的查询加速：全幅节点、命中顺序和远端坏TIN门槛不变。"""
import math
import numpy as np
import pytest
from shapely.geometry import LineString

from 土石方计算.core.terrain_sections import TerrainSectionIndex
from 土石方计算.models.terrain import TINModel


class LegacyQuery(TerrainSectionIndex):
    def _query_indices(self,line):
        return self._tree.query(line,predicate='intersects')


def grid(shift=0.):
    x=np.linspace(-50.,50.,31)
    points=np.array([[a+shift,b+shift,100.+a*.2+b*.3] for b in x for a in x])
    faces=[]
    for j in range(30):
        for i in range(30):
            a=j*31+i
            faces.extend([[a,a+1,a+32],[a,a+32,a+31]])
    return TINModel(points,np.asarray(faces))


@pytest.mark.parametrize('shift',[0.,35000000.])
@pytest.mark.parametrize('angle',[.01,.3,math.pi/4,1.2,2.4])
def test_full_indices_order_and_all_profile_nodes_are_exact(shift,angle):
    tin=grid(shift)
    index=TerrainSectionIndex(tin)
    legacy=LegacyQuery(tin)
    direction=np.array([math.cos(angle),math.sin(angle)])
    origin=np.array([shift,shift])
    line=LineString(origin-index._origin+np.array([-60.,60.])[:,None]*direction)
    expected=index._tree.query(line,predicate='intersects')
    assert np.array_equal(index._query_indices(line),expected)
    actual=index.section_line(origin,direction,-60.,60.)
    before=legacy.section_line(origin,direction,-60.,60.)
    assert np.array_equal(np.asarray(actual),np.asarray(before),equal_nan=True)


def long_strip(*,height_jump=False,overlap=False,hole=False):
    points,faces=[],[]
    for left in range(-600,600,5):
        if hole and left==0:
            continue
        z=20. if height_jump and left>=300 else 10.
        start=len(points)
        points.extend([[left,-10,z],[left,10,z],[left+5,-10,z],[left+5,10,z]])
        faces.extend([[start,start+2,start+3],[start,start+3,start+1]])
    if overlap:
        faces.append(faces[360].copy())
    return TINModel(np.asarray(points,float),np.asarray(faces))


@pytest.mark.parametrize('condition,match',[
    ('height_jump','矛盾的 TIN 高程'),('overlap','覆盖重叠')])
def test_bad_terrain_far_outside_construction_is_still_rejected(condition,match):
    tin=long_strip(**{condition:True})
    direction=(1.,0.)
    for cls in [LegacyQuery,TerrainSectionIndex]:
        index=cls(tin)
        assert len(index._tree.query(LineString([(0.,10.),(1200.,10.)])))>256
        with pytest.raises(ValueError,match=match):
            index.section_line((0.,0.),direction,-600.,600.)


def test_complete_legacy_hole_and_far_nodes_are_preserved():
    tin=long_strip(hole=True)
    before=LegacyQuery(tin).section_line((0.,0.),(1.,0.),-600.,600.)
    after=TerrainSectionIndex(tin).section_line((0.,0.),(1.,0.),-600.,600.)
    assert np.array_equal(np.asarray(before),np.asarray(after),equal_nan=True)
    assert any(0.<x<5. and math.isnan(z) for x,z in after)
    assert (-600.,10.) in after and (600.,10.) in after
