"""Whole-route completeness, source protection and saved calculation geometry."""
import copy
import csv
import json
import os
import time
import threading

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from 土石方计算.services.network_alignment import build_ip_alignment
from 土石方计算.services.network_project import load_network, validate_network_extent, calculate_network_request
from 土石方计算.io.independent_terrain import load_terrain
from 土石方计算.io.network_exporter import export_network_result


@pytest.fixture
def full_input(tmp_path):
    terrain = tmp_path / "原地形.json"
    terrain.write_text(json.dumps({
        "points": [[-20, -20, 10], [30, -20, 10], [30, 20, 10], [-20, 20, 10]],
        "triangles": [[0, 1, 2], [0, 2, 3]],
        "units": "m",
    }), encoding="utf-8")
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


@pytest.mark.parametrize('suffix',['.json','.csv','.dxf'])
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
    if suffix=='.dxf':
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
