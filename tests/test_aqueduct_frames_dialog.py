"""The frame editor previews actual elevations and applies without mutating input."""
from copy import deepcopy
import json
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication, QDialog

from app_渠系计算前端.earthwork.aqueduct_substructure_dialog import AqueductSubstructureDialog
from tests.test_aqueduct_frame_generation import asset, alignment, layout, terrain


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.mark.parametrize("case", ["offset", "strong", "weak", "foundation"])
@pytest.mark.parametrize("component", ["columns", "foundation"])
def test_saved_frame_modes_open_in_parametric_editor_and_preserve_original(app, case, component):
    from tests.test_aqueduct_frame_generation import weathering_layout
    from tests.test_aqueduct_foundation_generation import foundation_layout
    from 土石方计算.services.aqueduct_frames import generate_aqueduct_frames, validate_aqueduct_frame_generation
    config = layout() if case == "offset" else foundation_layout() if case == "foundation" else weathering_layout(case)
    route, ground = alignment(), terrain()
    old = generate_aqueduct_frames(asset(), ground, layout=config, alignment=route)
    original = deepcopy(old)
    expected = sorted({row["station"] for row in old["section"]["aqueduct_frame_layout"]["generated_snapshot"]["columns"]})
    editor = AqueductSubstructureDialog(old, ground, alignment=route, initial_component=component)
    try:
        assert editor.initial_component == component
        assert editor.layout_values()["stations"] == expected
        editor.reject()
        assert old == original
        validate_aqueduct_frame_generation(old, ground, alignment=route)
    finally:
        editor.close()
