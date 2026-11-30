# -*- coding: utf-8 -*-
"""公开入口、输入失效和方法说明的工程量回归。"""

import numpy as np
import pytest
from openpyxl import Workbook

from 土石方计算 import EarthworkProject
from 土石方计算.io.excel_exporter import EarthworkExcelExporter
from 土石方计算.models.alignment import Alignment
from 土石方计算.models.section import (
    BackfillConfig, BackfillMode, CrossSectionData, DesignProfile,
    DesignSection, SectionAreaResult, SegmentVolume, VolumeResult,
)
from 土石方计算.models.terrain import TINModel
from 土石方计算.models.terrain import ConstraintEdge, TerrainPoint


def _section(station, area=2.0, fill=1.0):
    return CrossSectionData(
        station=station, ground_points=[], design_points=[],
        excavation_boundary=[],
        area_result=SectionAreaResult(
            station=station, excavation_total=area, fill_area=fill,
        ),
    )


def _project():
    project = EarthworkProject()
    project.set_alignment(Alignment.from_polyline_points([(0, 0), (1, 0)]))
    project._cross_sections = [_section(0), _section(1)]
    return project


def _tin(heights):
    return TINModel(
        points=np.array([[0, 0, heights[0]], [1, 0, heights[1]],
                         [0, 1, heights[2]]], dtype=float),
        triangles=np.array([[0, 1, 2]], dtype=int),
    )


def test_public_tin_request_requires_design_geometry_and_clears_old_result():
    project = _project()
    project.compute_volumes()
    with pytest.raises(ValueError, match="design_tin"):
        project.compute_volumes(compute_tin_volume=True)
    assert project._volume_result is None


def test_public_tin_request_reaches_surface_difference_calculation():
    project = _project()
    project._tin = _tin([1, -1, 0])
    result = project.compute_volumes(
        compute_tin_volume=True, design_tin=_tin([0, 0, 0])
    )
    assert result.tin_volume_excavation == pytest.approx(1 / 12)
    assert result.tin_volume_fill == pytest.approx(1 / 12)


def test_public_actual_mid_section_is_independent():
    project = _project()
    result = project.compute_volumes(mid_sections=[_section(0.5, 8, 4)])
    assert result.prismatoid_source == "actual_mid_sections"
    assert result.prismatoid_independent
    assert result.total_excavation_avg == pytest.approx(2)
    assert result.total_excavation_prismatoid == pytest.approx(6)
    assert result.total_fill_prismatoid == pytest.approx(3)


@pytest.mark.parametrize("setter,value", [
    ("set_design_section", DesignSection(bottom_width=3, depth=2)),
    ("set_design_profile", DesignProfile(station_elevation_table={0: 0, 1: -1})),
    ("set_backfill_config", BackfillConfig()),
    ("set_alignment", Alignment.from_polyline_points([(0, 0), (2, 0)])),
])
def test_input_changes_invalidate_old_quantity(setter, value):
    project = _project()
    project.compute_volumes()
    getattr(project, setter)(value)
    assert project._volume_result is None
    assert project._cross_sections == []


def test_default_backfill_has_no_invented_thickness():
    config = BackfillConfig()
    assert config.mode is BackfillMode.TO_DESIGN_SURFACE
    assert config.thickness == 0
    assert not config.include_slope_backfill


def test_multiple_dxf_sources_keep_their_own_constraint_indices(monkeypatch):
    class Reader:
        def __init__(self, path):
            self.path = path

        def read_contours(self, **kwargs):
            return [TerrainPoint(0, 0, 1), TerrainPoint(1, 0, 1)], [
                ConstraintEdge(0, 1)
            ]

        def read_elevation_points(self, **kwargs):
            return [TerrainPoint(0, 1, 1)]

    monkeypatch.setattr("土石方计算.DXFTerrainReader", Reader)
    project = EarthworkProject()
    project.load_terrain_from_dxf("first.dxf", elevation_point_layer="高程")
    project.load_terrain_from_dxf("second.dxf")
    assert [(edge.i, edge.j) for edge in project._constraint_edges] == [
        (0, 1), (3, 4)
    ]


def test_export_uses_actual_prism_fill_and_preserves_tin_zero():
    result = VolumeResult(
        segments=[SegmentVolume(0, 10, 10, excavation_avg=20,
                                excavation_prismatoid=30,
                                fill_avg=10, fill_prismatoid=15)],
        tin_volume_excavation=20, tin_volume_fill=0,
        prismatoid_source="actual_mid_sections", prismatoid_independent=True,
    )
    workbook = Workbook()
    exporter = EarthworkExcelExporter()
    exporter._write_comparison_sheet(workbook, result)
    exporter._write_summary_sheet(workbook, result, [], "验证工程")
    sheet = workbook["方法对比"]
    assert sheet.cell(4, 3).value == 15
    assert sheet.cell(5, 3).value == 0
    assert sheet.cell(4, 5).value == "使用实际中点断面"
    summary = list(workbook["工程量汇总"].values)
    assert any(row[0] == "回填总量（棱台公式）" and row[1] == 15
               for row in summary)


def test_export_does_not_claim_endpoint_average_is_independent():
    result = VolumeResult(
        segments=[SegmentVolume(0, 10, 10, excavation_avg=20,
                                excavation_prismatoid=20)]
    )
    workbook = Workbook()
    EarthworkExcelExporter()._write_comparison_sheet(workbook, result)
    sheet = workbook["方法对比"]
    assert sheet.cell(4, 4).value == "非独立复核"
    assert sheet.cell(4, 5).value == "中点取端面积均值"
