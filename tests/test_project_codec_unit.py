"""工程格式和会话的纯数据行为契约。"""

import copy
import json

import pytest

from app_渠系计算前端.project_codec import ProjectCodec, ProjectFormatError
from app_渠系计算前端.project_session import ProjectSession


def test_legacy_batch_migrates_without_changing_source():
    source = {'batch_panel': {'channel_name': '旧工程', 'start_station': '12.345', 'flow_segments': '1.2'}}
    before = copy.deepcopy(source)
    result = ProjectCodec.normalize(source)
    assert source == before
    assert result['merged_panel']['ui_settings'] == {
        'channel_name': '旧工程', 'start_station_text': '12.345', 'design_flows_text': '1.2',
    }
    assert result['water_profile_panel'] == result['merged_panel']
    assert result['siphon_manager_data']['siphons'] == {}
    assert result['report_meta']['project_name'] == ''
    assert ProjectCodec.normalize(result) == result


@pytest.mark.parametrize('payload, message', [
    ({'version': '99.0'}, '高于当前支持'),
    ({'version': '损坏'}, '版本格式无效'),
    ({'earthwork_panel': []}, '工程量计算数据格式有误'),
    ({'earthwork_panel': {'schema_version': '1.0', 'settings': {'profile_step': float('nan')}}},
     '计算设置／断面间距'),
    ({'pressure_pipe_manager_data': []}, '有压管道管理数据格式有误'),
    ({'siphon_manager_data': {'siphons': {'错误': 1}}}, '倒虹吸管理（倒虹吸列表）数据格式有误'),
    ({'report_meta': []}, '报告信息格式有误'),
    ({'report_meta': {'extra_references': [42]}}, '文本列表'),
    ({'report_meta': {'project_name': 123}}, '工程名称必须是文本'),
    ({'report_meta': {'future_field': '新版本内容'}}, '未支持字段'),
    ({'water_profile_panel': {'ui_settings': []}}, '水面线界面设置数据格式有误'),
    ({'water_profile_panel': {'version': '2.0'}}, '高于当前支持'),
    ({'water_profile_panel': {'nodes': [None]}}, '水面线节点数据必须是由对象组成的列表'),
    ({'water_profile_panel': {'table_state': []}}, '水面线表格状态无效'),
    ({'water_profile_panel': {'table_state': {'version': 2}}}, '水面线表格状态无效'),
    ({'water_profile_panel': {'table_state': {'rows': [{'cell_data': {'坏键': 1}}]}}}, '水面线表格状态无效'),
])
def test_invalid_or_future_data_rejected_before_runtime(payload, message):
    with pytest.raises(ProjectFormatError, match=message) as exc_info:
        ProjectCodec.normalize(payload)
    error_text = str(exc_info.value)
    for internal_key in (
        'earthwork_panel',
        'pressure_pipe_manager_data',
        'siphon_manager_data',
        'siphons',
        'pipes',
        'report_meta',
        'project_name',
        'ui_settings',
        'nodes',
        'table_state',
    ):
        assert internal_key not in error_text


def test_sidecar_import_only_for_missing_embedded_data(tmp_path):
    path = tmp_path / '工程.qxproj'
    sidecar = tmp_path / '工程.ppipe.json'
    sidecar.write_text(json.dumps({'pipes': {'旧旁文件': {}}}), encoding='utf-8')
    path.write_text('{}', encoding='utf-8')
    assert '旧旁文件' in ProjectCodec.read(str(path))['pressure_pipe_manager_data']['pipes']
    # 显式空对象也表示当前工程选择，不能被旁文件反向覆盖。
    path.write_text(json.dumps({'pressure_pipe_manager_data': {}}), encoding='utf-8')
    assert ProjectCodec.read(str(path))['pressure_pipe_manager_data']['pipes'] == {}


def test_malformed_legacy_sidecar_is_not_silently_discarded(tmp_path):
    path = tmp_path / '工程.qxproj'
    path.write_text('{}', encoding='utf-8')
    (tmp_path / '工程.siphon.json').write_text('{错误', encoding='utf-8')
    with pytest.raises(json.JSONDecodeError):
        ProjectCodec.read(str(path))


def test_session_snapshot_is_detached_and_old_revision_cannot_clear_new_changes():
    session = ProjectSession()
    payload = {'inputs': [1]}
    snapshot = session.capture(payload)
    payload['inputs'].append(2)
    assert snapshot.data == {'inputs': [1]}
    session.changed()
    assert not session.confirm_saved(snapshot)
    current = session.capture(payload)
    assert session.confirm_saved(current)
    session.commit({'inputs': [3]}, '新工程.qxproj')
    assert not session.confirm_saved(current)


def test_unknown_same_version_top_level_fields_survive_normalization():
    data = ProjectCodec.normalize({'version': '2.0', 'extension_notes': {'source': '原样保留'}})
    assert data['extension_notes'] == {'source': '原样保留'}


@pytest.mark.parametrize('protected', [None, 'construction', 'history', 'source', 'draft', 'binding'])
def test_restore_removes_only_untouched_duplicate_pressure_profile_draft(protected):
    from 土石方计算.adapters.workbench_sources import import_workbench_project
    from 土石方计算.services.construction_defaults import apply_assumed_construction
    from 土石方计算.services.workbench_identity import source_project_hash

    route_key = 'flow1-route1'
    route = {'display_name': '流量段1 整线1', 'start_row_index': -1, 'end_row_index': 1,
             'start_mc': 0., 'end_mc': 10., 'segment_identities': ['1::-::rows1-2']}
    manager = {'routes': {route_key: route}}
    water = {'project_settings': {'渠道名称': '试验', '渠道级别': '分支管'}, 'calculated_nodes': [
        {'flow_section': '1', 'name': '-', 'structure_type': '有压管道', 'in_out': boundary,
         'station_MC': station, 'x': station, 'y': 0., 'section_params': {'D': .7}}
        for station, boundary in ((0., '进'), (10., '出'))
    ]}
    project = {'merged_panel': water, 'pressure_pipe_manager_data': manager}
    saved = import_workbench_project({'pressure_pipe_manager_data': manager})
    apply_assumed_construction(saved)
    duplicate, = saved['networks']
    source_input = import_workbench_project({'merged_panel': water})
    source_network, = source_input['networks']
    source_network['alignment'] = source_network['alignment'].to_dict()
    source_network['assets'][0]['construction']['working_space_left'] = .85
    saved['networks'].insert(0, source_network)
    asset_id = duplicate['assets'][0]['asset_id']
    draft = {'editor': {'part_id': asset_id, 'pending_draft': protected == 'draft'}}
    earthwork = {
        'kind': 'section_workbench', 'schema_version': '1.0', 'project_id': 'pipe-draft',
        'workbench_inputs': saved, 'source_project_hash': source_project_hash(project),
        'ui_state': {'section_workspace': draft}, 'last_result': None,
    }
    project['earthwork_panel'] = earthwork
    if protected == 'construction':
        duplicate['assets'][0]['construction']['working_space_left'] = 1.1
    elif protected == 'history':
        earthwork['last_result'] = {'excavation_volume': 123.}
    elif protected == 'source':
        earthwork['source_project_hash'] = 'another-design'
    elif protected == 'binding':
        saved['section_scheme_bindings'] = {asset_id: {'user_design': True}}

    restored = ProjectCodec.normalize(project)['earthwork_panel']
    assert saved['networks'] == [source_network, duplicate]
    assert restored['last_result'] == earthwork['last_result']
    if protected:
        assert restored['workbench_inputs'] == saved
        assert restored['ui_state']['section_workspace'] == draft
    else:
        assert restored['workbench_inputs']['networks'] == [source_network]
        assert not any(row.get('asset_id') == asset_id or route_key in row.get('message', '')
                       for row in restored['workbench_inputs']['diagnostics'])
        assert not restored['workbench_inputs']['construction_assumptions']
        assert restored['ui_state']['section_workspace'] is None


@pytest.mark.parametrize('manifest_id', ['line-a', 'another-line'])
def test_saved_package_rebinds_to_moved_directory_only_for_matching_result(tmp_path, manifest_id):
    old = tmp_path / '原位置' / '双桥分支管'
    moved = tmp_path / '新位置' / '双桥分支管'
    moved.mkdir(parents=True)
    project = moved / '算量工程.qxproj'
    snapshot = {
        'schema_version': '1.0', 'kind': 'section_workbench', 'project_id': 'line-a',
        'workbench_inputs': {}, 'last_result': {'input_hash': 'same-quantity'},
        'last_delivery_path': str(old), 'output_directory': str(old.parent),
    }
    project.write_text(json.dumps({'earthwork_panel': snapshot}), encoding='utf8')
    (moved / '成果清单.json').write_text(json.dumps({
        'status': 'READY', 'project_id': manifest_id, 'input_hash': 'same-quantity',
    }), encoding='utf8')

    reopened = ProjectCodec.read(str(project))['earthwork_panel']
    expected = moved if manifest_id == 'line-a' else old
    assert reopened['last_delivery_path'] == str(expected)
    assert reopened['output_directory'] == str(expected.parent)
