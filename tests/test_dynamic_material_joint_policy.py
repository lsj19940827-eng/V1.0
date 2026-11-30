"""Adjacent element exceptions apply only to concrete and bedding."""
from types import SimpleNamespace

import numpy as np
import pytest
from shapely.geometry import Polygon, box

from 土石方计算.services import network_section_calculator as calculator


class AdjacentCatalog:
    origin_xy=np.zeros(2)
    parts=[{"part_id":0,"asset_index":0,"asset_id":"A","primitive_id":0,
            "station_start":0.,"station_end":10.},
           {"part_id":1,"asset_index":0,"asset_id":"A","primitive_id":1,
            "station_start":10.,"station_end":20.}]

    def query(self, _line):
        return [0,1]

    def normal_events(self, _center, _normal, left, right, *_args):
        return [left,right]

    def preimages(self, _point, _candidates):
        # Distinct stations immediately beside a physical element junction.
        return [{"part_id":1,"station":10.25,"offset":.5}]


def adjacent_materials(monkeypatch, own_role, foreign_role):
    material_roles=("concrete","bedding","component__mortar")
    asset={"asset_id":"A","section":{"component_specs":[
        {"component_id":"mortar","material":"mortar","grade":"M10"}]}}
    evaluator=SimpleNamespace(catalog=AdjacentCatalog(),assets=[asset],
        material_roles=material_roles,material_joint_policy="section_union",
        profile_knots={},joint_approximations={})
    foreign={key:Polygon() for key in (*calculator.RAW_ROLES,*material_roles)}
    foreign[foreign_role]=box(0.,0.,1.,1.)
    monkeypatch.setattr(calculator,"_interpolated_roles",lambda *_args:foreign)
    gross={key:Polygon() for key in (*calculator.ROLES,*material_roles)}
    gross[own_role]=box(0.,0.,1.,1.)
    value={"part":evaluator.catalog.parts[0],"station":9.75,"side":"right",
        "gross":gross,"domain":box(0.,-1.,1.,2.),"tangent":np.array([1.,0.]),
        "center":np.zeros(2),"curvature":0.}
    return evaluator,value


@pytest.mark.parametrize("own_role,foreign_role",[
    ("concrete","component__mortar"),("component__mortar","concrete")])
def test_adjacent_concrete_and_mortar_conflict_is_rejected(monkeypatch, own_role, foreign_role):
    evaluator,value=adjacent_materials(monkeypatch,own_role,foreign_role)
    with pytest.raises(calculator.NetworkSectionCalculationError) as error:
        calculator._net_section(evaluator,value,{},lateral_step=1.)
    assert error.value.code=="material_conflict"
    assert not evaluator.joint_approximations


@pytest.mark.parametrize("own_role,foreign_role",[("concrete","bedding"),("bedding","concrete")])
def test_adjacent_concrete_and_bedding_keep_existing_priority(monkeypatch, own_role, foreign_role):
    evaluator,value=adjacent_materials(monkeypatch,own_role,foreign_role)
    net,diagnostic=calculator._net_section(evaluator,value,{},lateral_step=1.)
    assert net["concrete"].area==pytest.approx(1. if own_role=="concrete" else 0.)
    assert net["bedding"].area==0.
    assert diagnostic["joint_material_approximations"]
    assert all(row["policy"]=="concrete_priority_bedding_trim"
               for row in diagnostic["joint_material_approximations"])
