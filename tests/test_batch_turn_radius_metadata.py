"""Blank and zero request defaults at the production batch/profile boundary."""
from copy import deepcopy

from openpyxl import load_workbook
import pytest

from app_渠系计算前端.batch.calculation_service import BatchCalculationRequest, BatchCalculationService
from app_渠系计算前端.batch.schema import (INPUT_HEADERS, COL_SECTION_TYPE, COL_Q, COL_N,
    COL_D, COL_TURN_RADIUS, COL_SEQ, COL_SEGMENT, COL_PIPE_MATERIAL)
from 土石方计算.services.batch_water_profile import calculate_batch_water_profile
from test_default_pipe_radius_earthwork import batch_workbook


@pytest.mark.parametrize("section", ["有压管道", "倒虹吸", "明渠-圆形"])
@pytest.mark.parametrize("text,value,explicit", [("", 0., False), ("0", 0., False), ("7.5", 7.5, True)])
def test_batch_keeps_radius_input_meaning(section, text, value, explicit):
    from app_渠系计算前端.batch.schema import COL_SLOPE
    row=[""]*len(INPUT_HEADERS)
    for column,entry in {COL_SEQ:"1", COL_SEGMENT:"1", COL_SECTION_TYPE:section, COL_Q:"0.5",
        COL_N:"0.014", COL_D:"1.2", COL_TURN_RADIUS:text, COL_SLOPE:"1000",
        COL_PIPE_MATERIAL:"预应力钢筒混凝土管_n014"}.items():
        row[column]=entry
    original=deepcopy(row)
    outcome=BatchCalculationService().calculate(BatchCalculationRequest(rows=(tuple(row),)))
    assert not outcome.fail_count, outcome.error_details
    result=outcome.batch_results[0]["result"]
    assert result["turn_radius"]==value
    assert result["turn_radius_text"]==text
    assert result["turn_radius_is_explicit"] is explicit
    assert row==original


def test_inferred_siphon_diameter_rebuilds_geometry_before_final_losses(tmp_path):
    path=batch_workbook(tmp_path/"拟定管径.xlsx")
    workbook=load_workbook(path)
    sheet=workbook.active
    for row in range(3,6):
        sheet.cell(row,COL_SECTION_TYPE+1,"倒虹吸")
        sheet.cell(row,COL_D+1).value=None
    workbook.save(path)
    snapshot=calculate_batch_water_profile(path)
    real=[n for n in snapshot["merged_panel"]["calculated_nodes"] if not n["is_transition"]
          and not n.get("is_auto_inserted_channel")]
    middle=real[1]
    diameter=middle["section_params"]["D"]
    assert diameter>0
    assert middle["turn_radius"]==pytest.approx(3*diameter)
    assert middle["arc_length"]>0
    provenance=snapshot["water_profile_provenance"]
    assert provenance["default_radius_geometry_rebuild_count"]==1
    record,=provenance["pipe_hydraulic_results"]
    assert record["diameter_source"]=="engine_design_from_assumed_velocity"
    assert record["total_length"]==pytest.approx(real[-1]["station_MC"]-real[0]["station_MC"])


def test_named_pressure_pipe_assigns_bend_loss_to_the_actual_ip(tmp_path):
    workbook = batch_workbook(tmp_path / "先直后弯.xlsx",
        coordinates=[(10., 10.), (35., 10.), (60., 10.), (60., 60.)])
    snapshot = calculate_batch_water_profile(workbook)
    rows = snapshot["merged_panel"]["calculated_nodes"]
    nodes = {row["profile_row_id"]: row for row in rows}
    straight = nodes["xlsx-row-4"]["pressure_pipe_window_override"]
    bend = nodes["xlsx-row-5"]["pressure_pipe_window_override"]
    outlet = nodes["xlsx-row-6"]["pressure_pipe_window_override"]
    record, = snapshot["water_profile_provenance"]["pipe_hydraulic_results"]

    assert straight["total_bend_loss"] == outlet["total_bend_loss"] == 0.
    assert bend["total_bend_loss"] == pytest.approx(record["total_bend_loss"])
    assert bend["total_bend_loss"] > 0.
    assert bend["bend_details"]["point_details"]["point_index"] == 2
