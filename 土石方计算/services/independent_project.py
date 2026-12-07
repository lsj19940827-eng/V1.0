"""Serializable input boundary for the independent quantity workbench."""
from __future__ import annotations
import copy
import hashlib
import json


def input_hash(inputs, terrain_hash):
    # Portable longitudinal profile resources keep their byte identity after relocation.
    workbench = inputs.get("workbench") if isinstance(inputs, dict) else None
    if workbench and any(
        ((asset.get("siphon_axis_input") or {}).get("source") or {}).get("kind") in {"quantity_dxf", "quantity_input"}
        for network in workbench.get("networks", []) for asset in network.get("assets", [])
    ):
        inputs = copy.deepcopy(inputs)
        for network in inputs["workbench"].get("networks", []):
            for asset in network.get("assets", []):
                source = (asset.get("siphon_axis_input") or {}).get("source") or {}
                if source.get("kind") in {"quantity_dxf", "quantity_input"} and source.get("sha256"):
                    source.pop("path", None)
    text = json.dumps({"inputs": inputs, "terrain": terrain_hash}, ensure_ascii=False,
                      sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def terrain_identity(report):
    """File identity plus the actual selected mesh within that file."""
    return {"source_sha256": report.get("source_sha256"),
            "mesh_index": report.get("mesh_index"), "units": report.get("units", "m")}
