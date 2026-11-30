"""Measured-only coverage is a source diagnostic, independent of quantities."""

import numpy as np
import pytest

from 土石方计算.models.terrain import TINModel
from 土石方计算.services.survey_support import review_survey_support


def test_sparse_measurement_gap_is_visible_in_a_combined_terrain_result():
    tin = TINModel()
    tin.import_report = {"terrain_mode": "combined", "used_contour_count": 2, "accepted_point_count": 24}
    tin.used_measured_points = np.array(
        [(x, y, 1.) for x in (0, 1, 2, 18, 19, 20) for y in (-1, 0, 1, 2)], dtype=float)
    sections = [{"route_id": "route", "asset_id": "a", "station": s, "center_xy": [s, 0.]}
                for s in (1., 6., 10., 14., 19.)]
    review = review_survey_support(tin, sections + [sections[1]])
    assert review["checked_section_count"] == 5
    assert review["outside_measured_support_count"] == 3
    assert review["ranges"] == [{"route_id": "route", "asset_id": "a", "first_station": 6.,
                                 "last_station": 14., "section_count": 3}]


def test_legacy_mesh_without_independent_sources_has_no_inferred_coverage():
    tin = TINModel()
    tin.import_report = {"terrain_mode": "combined", "used_contour_count": 2, "accepted_point_count": 24}
    sections = [{"asset_id": "a", "station": 1., "center_xy": [1., 0.]}]
    assert review_survey_support(tin, sections)["status"] == "source_unavailable"
    tin.import_report["terrain_mode"] = "points"
    assert review_survey_support(tin, sections) is None
    tin.import_report["terrain_mode"] = "combined"
    with pytest.raises(InterruptedError):
        review_survey_support(tin, sections, cancelled=lambda: True)
