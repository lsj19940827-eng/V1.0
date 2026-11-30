from copy import deepcopy

import numpy as np
import pytest

from 土石方计算.io.concise_quantities import quantity_records
from 土石方计算.io.section_exporter import export_section_result
from 土石方计算.models.terrain import TINModel
from 土石方计算.services.network_alignment import NetworkAlignment
from 土石方计算.services.network_section_calculator import section_result_publishable
from 土石方计算.services.sluice_gate import (
    GATE_QUANTITY_METHOD, gate_missing_fields, gate_quantity_items, gate_reference_asset, resolve_gate_section,
)
from 土石方计算.services.workbench_calculator import calculate_workbench
from 土石方计算.services.workbench_identity import result_contract_is_current


def channel(asset_id, flow_section, start, end, *, thickness=.2):
    return {"asset_id": asset_id, "name": "明渠", "kind": "open_channel", "section_type": "rectangular_channel",
            "flow_section": flow_section, "station_start": start, "station_end": end,
            "section": {"inner_width": 2., "inner_height": 1.5, "base_thickness": thickness,
                        "wall_thickness_left": .25, "wall_thickness_right": .3},
            "profile_points": [{"station": start, "elevation": 0.}, {"station": end, "elevation": 0.}],
            "construction": {"working_space_left": .5, "working_space_right": .5, "bedding_thickness": 0.,
                             "bedding_extension": 0., "excavation_slope_left": 0., "excavation_slope_right": 0.,
                             "target_mode": "restore_terrain"}}


def gate():
    return {"asset_id": "gate", "name": "节制闸", "kind": "gate", "section_type": "sluice_gate",
            "flow_section": "2", "gate_station": 10., "construction": {"gate_length": 4.}, "section": {}}


def test_gate_references_current_part_of_same_flow_section_and_respects_manual_values():
    sluice = gate()
    sluice["gate_reference_asset_id"] = "reference"
    first = channel("reference-first", "2", 0., 7.)
    second = channel("reference-second", "2", 7., 10., thickness=.32)
    for asset in (first, second):
        asset["section_scheme_root_asset_id"] = "reference"
    adjacent = channel("different-flow", "3", 10., 20., thickness=.7)
    current = {"network_id": "route", "source_identity": "line", "assets": [sluice, adjacent]}
    same_line = {"network_id": "route-2", "source_identity": "line", "assets": [first, second]}
    inputs = {"networks": [current, same_line]}
    assert gate_reference_asset(inputs, current, sluice) is second
    assert gate_reference_asset({"networks": [current]}, current, sluice) is None
    assert resolve_gate_section(sluice, second)["base_thickness"] == pytest.approx(.48)

    sluice["section"].update(inner_width=3., wall_thickness_left=.2)
    sluice["construction"]["gate_lining_multiplier"] = 2.
    original = deepcopy(sluice)
    items = gate_quantity_items(sluice, second)
    assert [item["quantity"] for item in items] == pytest.approx([4 * 3.8 * .64, 4 * 1.5 * .2, 4 * 1.5 * .6])
    assert {(item["station_start"], item["station_end"]) for item in items} == {(8., 12.)}
    assert sluice == original


def test_gate_lining_uses_water_profile_values_before_workbench_section_thickness():
    sluice = gate()
    sluice["water_profile_lining"] = dict(base_thickness=.31, wall_thickness_left=.31, wall_thickness_right=.31)
    reference = channel("reference", "2", 0., 10., thickness=.15)
    reference["water_profile_lining"] = dict(base_thickness=.28, wall_thickness_left=.34, wall_thickness_right=.35)
    result = resolve_gate_section(sluice, reference)
    assert [result[field] for field in ("base_thickness", "wall_thickness_left", "wall_thickness_right")] == pytest.approx(
        [.42, .51, .525])
    assert resolve_gate_section(sluice)["base_thickness"] == pytest.approx(.465)

    sluice["section"]["wall_thickness_left"] = .33
    sluice["construction"]["gate_lining_multiplier"] = 2.
    items = gate_quantity_items(sluice, reference)
    assert [items[0]["input_snapshot"][field] for field in
            ("base_thickness", "wall_thickness_left", "wall_thickness_right")] == pytest.approx([.56, .33, .70])


def test_legacy_gate_fallback_and_workbench_assumptions_do_not_prefill_thickness():
    sluice = gate()
    sluice["construction"]["gate_lining_basis"] = "standard_open_channel"
    reference = channel("reference", "2", 0., 10., thickness=.15)
    thickness_fields = ("base_thickness", "wall_thickness_left", "wall_thickness_right")
    reference["parameter_sources"] = {f"section.{field}": "施工参数假定：明渠衬砌暂取0.15m"
                                      for field in thickness_fields}
    assert gate_missing_fields(sluice, reference) == [f"section.{field}" for field in thickness_fields]
    assert gate_quantity_items(sluice, reference) == []


def test_gate_and_channel_export_once_with_independent_channel_sections():
    route = NetworkAlignment([{"kind": "line", "station_start": 0., "station_end": 20., "length": 20.,
                              "start_xy": [0., 0.], "end_xy": [20., 0.], "tangent_angle": 0.}], [])
    ground = TINModel(np.array([[-1., -10., 3.], [21., -10., 3.], [21., 10., 3.], [-1., 10., 3.]]),
                      np.array([[0, 1, 2], [0, 2, 3]]))
    canal = channel("canal", "2", 0., 20.)
    network = {"network_id": "route", "alignment": route, "assets": [canal]}
    _, baseline = calculate_workbench(ground, {"networks": [network]})
    network["assets"].append(gate())
    result, payload = calculate_workbench(ground, {"networks": [network]})
    items = [item for item in payload["quantity_items"] if item.get("method") == GATE_QUANTITY_METHOD]
    assert len(items) == 3
    assert payload["sections"] == baseline["sections"]
    assert payload["excavation_volume"] == baseline["excavation_volume"]
    assert payload["all_concrete_volume"] == pytest.approx(baseline["all_concrete_volume"] + sum(i["quantity"] for i in items))
    assert result.quantity_items == payload["quantity_items"]
    assert section_result_publishable(payload) and result_contract_is_current(payload)
    gate_rows = [row for row in quantity_records(payload) if row[1] == "闸"]
    assert [row[2] for row in gate_rows] == ["闸底板混凝土", "闸左边墙混凝土", "闸右边墙混凝土"]


def test_gate_only_uses_manual_dimensions_without_terrain_and_preserves_saved_amounts(tmp_path, monkeypatch):
    sluice = gate()
    sluice["section"].update(inner_width=2., inner_height=1., base_thickness=.3,
                            wall_thickness_left=.4, wall_thickness_right=.5)
    _, payload = calculate_workbench(None, {"networks": [{"network_id": "route", "assets": [sluice]}]})
    assert payload["validation"]["sluice_gate_only"]
    assert payload["all_concrete_volume"] == pytest.approx(4 * (2.9 * .3 + .4 + .5))
    assert section_result_publishable(payload) and result_contract_is_current(payload)

    from openpyxl import load_workbook
    from app_渠系计算前端.project_codec import ProjectCodec
    from 土石方计算.services.workbench_delivery import delivery_project_path, save_workbench_delivery

    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "cache"))
    delivery = tmp_path / "成果"
    save_workbench_delivery(payload, delivery)
    assert {file.name for file in delivery.iterdir()} == {"工程量.xlsx"}
    reopened = ProjectCodec.read(delivery_project_path(delivery))["earthwork_panel"]
    assert reopened["result_status"] == "READY"
    assert reopened["last_result"]["quantity_items"] == payload["quantity_items"]
    workbook_path = delivery / "工程量.xlsx"
    with workbook_path.open("rb") as stream:
        book = load_workbook(stream, read_only=True)
        records = list(book["分建筑物工程量"].values)[1:]
        book.close()
    assert [record[2] for record in records] == ["闸底板混凝土", "闸左边墙混凝土", "闸右边墙混凝土"]
    assert [record[-1] for record in records] == pytest.approx([3.48, 1.6, 2.])
    csv_path = tmp_path / "工程量.csv"
    export_section_result(payload, csv_path)
    assert "闸左边墙混凝土" in csv_path.read_text(encoding="utf-8-sig")

    payload["quantity_items"][0]["quantity"] += 1.
    assert not result_contract_is_current(payload)
