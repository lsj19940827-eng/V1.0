# -*- coding: utf-8 -*-
"""单位合同保护：错误单位不能被当作米计算，也不能改写输入。"""

from copy import deepcopy
import json
from pathlib import Path

import pytest

from 土石方计算.services.contracts import validate_snapshot


@pytest.fixture
def snapshot():
    path = Path(__file__).resolve().parents[2] / "integrations/rhino8/testcases/rectangular_culvert.json"
    return json.loads(path.read_text(encoding="utf-8"))


def test_explicit_metres_remain_valid_without_changing_input(snapshot):
    before = deepcopy(snapshot)
    assert validate_snapshot(snapshot) == {"valid": True, "issues": []}
    assert snapshot == before


@pytest.mark.parametrize("coordinate_reference", [None, "m", [], 1, True])
def test_coordinate_reference_must_be_an_object(snapshot, coordinate_reference):
    snapshot["coordinate_reference"] = coordinate_reference
    before = deepcopy(snapshot)
    validation = validate_snapshot(snapshot)
    assert not validation["valid"]
    assert any(item["path"] == "coordinate_reference" and "UNSUPPORTED_UNITS" in item["message"]
               for item in validation["issues"])
    assert snapshot == before


@pytest.mark.parametrize("units", ["mm", "cm", "ft", "M", "m ", "", None, 1, 1.0, True, [], {}])
def test_only_explicit_metre_string_is_accepted(snapshot, units):
    snapshot["coordinate_reference"]["units"] = units
    before = deepcopy(snapshot)
    validation = validate_snapshot(snapshot)
    assert not validation["valid"]
    assert any(item["path"] == "coordinate_reference.units" and "UNSUPPORTED_UNITS" in item["message"]
               for item in validation["issues"])
    assert snapshot == before


@pytest.mark.parametrize("missing", ["coordinate_reference", "units"])
def test_missing_units_are_not_assumed_to_be_metres(snapshot, missing):
    if missing == "coordinate_reference":
        snapshot.pop(missing)
    else:
        snapshot["coordinate_reference"].pop(missing)
    before = deepcopy(snapshot)
    validation = validate_snapshot(snapshot)
    assert not validation["valid"]
    assert any("UNSUPPORTED_UNITS" in item["message"] for item in validation["issues"])
    assert snapshot == before
