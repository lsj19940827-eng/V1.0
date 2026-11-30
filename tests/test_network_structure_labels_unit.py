"""Keep hydraulic flow classification separate from earthwork installation."""
import pytest

from 土石方计算.io.network_exporter import structure_label


@pytest.mark.parametrize("test, expected", [
    (True, "圆形管渠（明流，测试埋设）"),
    (False, "完整圆断面明流管渠"),
])
def test_complete_circular_flow_channel_label_explains_installation(test, expected):
    asset = {"asset_id": "c", "kind": "open_channel", "section_type": "circular_channel",
             "source_type": "明渠-圆形"}
    payload = {"test_only": test, "inputs": {"network": {"assets": [asset]}}}
    assert structure_label(payload, {"asset_id": "c", "section_type": "circular_channel"}) == expected


@pytest.mark.parametrize("kind, section, source, expected", [
    ("pressure_pipe", "circular_siphon", "有压管道", "有压管道"),
    ("siphon", "circular_siphon", "倒虹吸", "倒虹吸"),
    ("tunnel", "arch_tunnel", "隧洞-圆拱直墙型", "圆拱直墙隧洞"),
    ("culvert", "circular_culvert", "明渠-圆形", "圆管涵（明渠-圆形）"),
])
def test_original_structure_identity_survives_shared_geometry_type(kind, section, source, expected):
    asset = {"asset_id": "a", "kind": kind, "section_type": section, "source_type": source}
    payload = {"test_only": True, "inputs": {"network": {"assets": [asset]}}}
    assert structure_label(payload, {"asset_id": "a", "section_type": section}) == expected


def test_asset_TEST_flag_is_preserved_when_rendering_a_saved_row():
    asset = {"asset_id": "c", "section_type": "circular_channel", "is_test": True}
    payload = {"inputs": {"network": {"assets": [asset]}}}
    assert structure_label(payload, {"asset_id": "c"}) == "圆形管渠（明流，测试埋设）"
