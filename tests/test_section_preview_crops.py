"""Single-section preview boundaries must not admit neighbouring drawings."""
from copy import deepcopy

import pytest

from tools.build_section_scheme_catalog import (
    CROPS, compile_catalog, validate_crop_windows, validate_preview_annotations,
)
from 土石方计算.services.section_scheme_catalog import load_section_scheme_catalog


def test_all_section_windows_are_disjoint_and_saved_catalog_matches_generator():
    validate_crop_windows()
    catalog, _ = compile_catalog()
    assert catalog == load_section_scheme_catalog()


def test_original_limestone_overlap_is_rejected():
    crops = deepcopy(CROPS)
    drawing, layout, _, title = crops["left_limestone_cut"]
    crops["left_limestone_cut"] = drawing, layout, [2470, 1845, 2910, 2010], title
    with pytest.raises(ValueError, match="Overlapping section previews: left_limestone_cut / left_clay_cut"):
        validate_crop_windows(crops)


def test_neighbouring_title_and_truncated_dimension_are_rejected():
    with pytest.raises(ValueError, match="tzk_box_road / 126B9"):
        validate_preview_annotations("tzk_box_road", [140, 1560, 520, 1810],
                                     [("126B9", [279, 1552, 340, 1561])])
    with pytest.raises(ValueError, match="tzk_box_paddy / 1F9F8"):
        validate_preview_annotations("tzk_box_paddy", [1850, 1265, 2220, 1440],
                                     [("1F9F8", [1953, 1257, 2012, 1298])])


def test_corrected_windows_keep_own_annotation_and_exclude_neighbour():
    validate_preview_annotations("tzk_box_road", CROPS["tzk_box_road"][2],
                                 [("126B9", [279, 1552, 340, 1561])])
    validate_preview_annotations("tzk_box_paddy", CROPS["tzk_box_paddy"][2],
                                 [("1F9F8", [1953, 1257, 2012, 1298])])
    # Full own groundline ends at 2787; the neighbouring drain starts at 2817.
    assert 2787 < CROPS["left_limestone_cut"][2][2] <= 2817
