"""工作台右栏的下部结构成果摘要。"""
from collections import Counter

from 土石方计算.services.aqueduct_body_supports import unmatched_support_stations


def substructure_summaries(part):
    layout = part["section"]["aqueduct_frame_layout"]
    rows = layout["generated_snapshot"]["piers"]
    totals = Counter()
    models = Counter()
    heights, lengths = [], []
    for row in rows:
        totals.update(row["quantities"])
        models[row["preset"]["name"]] += 1
        if row["frame_height_m"] > 0:
            heights.append(row["frame_height_m"])
        lengths.extend(p["length_m"] for p in row.get("piles",[]))
    support = [f"支承 {len(rows)} 处", "、".join(f"{name} {n} 处" for name,n in models.items())]
    if heights:
        support.append(f"排架高 {min(heights):g}～{max(heights):g} m")
    support.append(f"盖梁挡块 {totals['cap']:.3f} · 柱 {totals['columns']:.3f} · "
                   f"横梁 {totals['beams_x']+totals['beams_y']:.3f} m³")
    families = {"stepped_spread":"板基", "pile_cap":"承台", "end_abutment":"端基"}
    lower = []
    for kind,name in families.items():
        v = sum(r["quantities"]["footing"] for r in rows if r["foundation_kind"]==kind)
        if v:
            lower.append(f"{name} {v:.3f} m³")
    if totals["tie_net"]:
        lower.append(f"桩顶系梁 {totals['tie_net']:.3f} m³")
    if totals["bedding"]:
        lower.append(f"垫层 {totals['bedding']:.3f} m³")
    if lengths:
        lower += [f"灌注桩 {len(lengths)} 根 · {sum(lengths):g} m · {totals['piles']:.3f} m³",
                  f"成孔（土 / 强风化 / 弱风化） {totals['drill_soil']:.3f} / "
                  f"{totals['drill_strong']:.3f} / {totals['drill_weak']:.3f} m"]
    def slopes(key):
        values = sorted({v for r in rows for v in (r.get("pit_defaults",layout["pit_defaults"])[key]).values()})
        return "、".join(f"1:{v:g}" for v in values)
    lower.append(f"基坑坡比　土 {slopes('overburden_slope')} / 岩 {slopes('rock_slope')}")
    if part["section"].get("aqueduct_body"):
        missing,extra = unmatched_support_stations(part)
        if not missing and not extra:
            lower.append("槽身与支承已对齐")
    return "\n".join(support), "\n".join(lower)
