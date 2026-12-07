"""Post the individual supports once, after the independent pits have been integrated."""
from collections import defaultdict
from copy import deepcopy
import math

from .aqueduct_substructure_generation import CONTRACT


TAKEOFF_POLICY = "aqueduct_substructure_2.1_cap_occupancy"
_FRAME_PARTS = {"cap": "盖梁及挡块", "columns": "排架柱", "beams_y": "横槽向联系横梁", "beams_x": "顺槽向联系横梁"}
FOUNDATIONS = {"stepped_spread": "台阶板基", "end_abutment": "端部基础",
               "pile_cap": "群桩承台", "pile_tie_beam": "桩顶横系梁"}


def pier_quantity_items(asset, pier, pit_measured):
    frame, foundation = pier["preset"]["frame"], pier["preset"]["foundation"]
    kind = foundation["foundation_kind"]
    grade = foundation.get("concrete_grade") or ""
    parts = [(key, name, "pier", "m3", "concrete", frame.get("concrete_grade", "")) for key, name in _FRAME_PARTS.items()]
    if not pit_measured:
        parts.extend([("footing", FOUNDATIONS[kind], "foundation", "m3", "concrete", foundation.get("concrete_grade_cap", grade)),
                      ("bedding", "基础素砼垫层", "foundation", "m3", "concrete", foundation.get("bedding_grade", ""))])
    parts.extend([("tie_net", "桩顶横系梁净量", "foundation", "m3", "concrete", foundation.get("concrete_grade_tie", grade)),
                  ("piles", "灌注桩桩身", "foundation", "m3", "concrete", foundation.get("concrete_grade_pile", "")),
                  ("underfill", "基底混凝土换填", "foundation", "m3", "concrete", foundation.get("underfill_grade", "C15")),
                  ("bearing_count", "支座及垫石预留", "support", "count", "支座", ""),
                  ("bearing_pad", "垫石混凝土", "support", "m3", "concrete", pier["top_interface"].get("bearing_pad_grade", ""))])
    for key, name in (("drill_soil", "覆盖层成孔"), ("drill_strong", "强风化成孔"), ("drill_weak", "弱风化嵌岩成孔")):
        parts.append((key, name, "foundation", "m", "成孔", ""))
    for key, name, category, unit, material, grade in parts:
        quantity = pier["quantities"].get(key, 0.)
        if not quantity:
            continue
        yield {"asset_id": asset["asset_id"], "original_asset_id": asset.get("original_asset_id", asset["asset_id"]),
               "asset_name": asset.get("name", ""), "route_id": asset.get("route_id"),
               "station_start": pier["station"], "station_end": pier["station"], "scope_category": category,
               "component_id": "substructure_"+key, "pier_id": pier["pier_id"], "name": name,
               "grade": grade, "material": material, "unit": unit, "quantity": quantity,
               "method": CONTRACT, "source_ids": [pier["pier_id"], pier["preset_id"]],
               "formula": (pier.get("formulas") or {}).get(key, ""), "geometry_included": True}


def attach_substructure_schedule(payload, assets, pits):
    pits_by_pier = defaultdict(list)
    measured = {r["asset_id"]: r for r in payload.get("rows", payload.get("assets", ()))}
    for pit in pits:
        key = pit.get("substructure_pier_id")
        if key and pit["asset_id"] in measured:
            pits_by_pier[pit["parent_asset_id"], key].append(measured[pit["asset_id"]])
    records = []
    for asset in assets:
        layout = asset.get("section", {}).get("aqueduct_frame_layout") or {}
        if layout.get("schema_version") != 2:
            continue
        for pier in layout["generated_snapshot"]["piers"]:
            pit_rows = pits_by_pier[asset["asset_id"], pier["pier_id"]]
            records.append(dict(deepcopy(pier), asset_id=asset["asset_id"], name=asset.get("name", ""),
                                route_id=asset.get("route_id"), layout_id=layout["layout_id"],
                                pit_ids=[r["asset_id"] for r in pit_rows],
                                pit_quantities={key: math.fsum(r.get(key, 0.) for r in pit_rows)
                                                for key in ("concrete_volume", "bedding_volume", "excavation_volume",
                                                            "backfill_volume", "overburden_volume", "bedrock_volume")}))
            payload["quantity_items"].extend(pier_quantity_items(asset, pier, bool(pit_rows)))
    if records:
        payload["aqueduct_substructure_piers"] = records
    return bool(records)


def schedule_matches_source(payload, snapshot, source):
    owners = {(r.get("route_id"), r.get("original_asset_id", r.get("asset_id"))): r.get("asset_id")
              for r in payload.get("assets", ())}
    expected = set()
    for i, route in enumerate(source.get("networks", ()), 1):
        route_id = str(route.get("route_id", route.get("network_id", route.get("name", f"route-{i}"))))
        for asset in route.get("assets", ()):
            owner_id = owners.get((route_id, asset.get("asset_id")))
            layout = asset.get("section", {}).get("aqueduct_frame_layout") or {}
            if owner_id and layout.get("schema_version") == 2:
                expected.update((owner_id, p["pier_id"]) for p in layout["piers"])
    records = payload.get("aqueduct_substructure_piers") or []
    if not expected:
        return not records and "aqueduct_substructure_policy" not in snapshot
    return (payload.get("aqueduct_substructure_policy") == snapshot.get("aqueduct_substructure_policy") == TAKEOFF_POLICY
            and len(expected) == len(records)
            and expected == {(r.get("asset_id"),r.get("pier_id")) for r in records})
