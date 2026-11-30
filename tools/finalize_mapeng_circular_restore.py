"""Bind the Mapeng culvert-revision workbook, comparison and delivery manifest."""
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))
from recalculate_mapeng_circular_restore import OUT, read, write, sha


def main():
    destination = OUT / "全线成果"
    saved = read(OUT / "全线成果保存核对.json")
    assert saved["status"] == "SAVED" and saved["dxf_all_sections_exact"]
    evidence = OUT / "验收证据/工程量表"
    metadata_path = evidence / "workbook_verification.json"
    metadata = read(metadata_path)
    assert metadata["passed"] and metadata["sheetCount"] == 10
    assert metadata["inputSha256"] == sha(OUT / "工作簿数据.json")
    workbook = destination / "工程量.xlsx"
    revised = evidence / "排版中.xlsx"
    if revised.exists():
        assert metadata["outputSha256"] == sha(revised)
        revised.replace(workbook)
    assert metadata["outputSha256"] == sha(workbook)
    comparison = read(OUT / "圆涵回填修订前后对比.json")
    assert comparison["status"] == "VERIFIED" and len(comparison["circular_culverts"]) == 5
    parameter_audit = read(OUT / "准备核查/马鹏全线路线与缺参集中核查.json")
    confirmation = parameter_audit["circular_restore_confirmation"]
    assert confirmation["value"] == "restore_terrain" and confirmation["status"] == "用户已明确确认"
    audit_path = destination / "工程量.xlsx.audit.json"
    audit = read(audit_path)
    audit.update(sha256=sha(workbook), path=str(workbook), layout_verified=True,
        circular_culvert_target_mode="restore_terrain", circular_culvert_count=5,
        circular_culvert_user_confirmed=True, comparison_sheet="修订前后对比", workbook_sheet_count=10,
        layout_revision="圆涵恢复原地面；确认规则与待补参数分列；全线6项及5圆涵前后量差逐项核对")
    write(audit_path, audit)
    metadata.update(outputPath=str(workbook), outputSha256=sha(workbook),
        circular_restore_confirmation=confirmation, comparisonPath=str(OUT / "圆涵回填修订前后对比.json"),
        comparisonSha256=sha(OUT / "圆涵回填修订前后对比.json"))
    write(metadata_path, metadata)
    q = saved["volumes"]
    counts = len(parameter_audit["effective_assumption_rows"])
    lines = [
        "马鹏支渠全线圆管涵回填修订成果", "",
        f"范围：K0+000～K6+909.825；69个施工分段，{saved['section_count']}个真实地形断面，{saved['segment_count']}个积分段。",
        "本次为全线重算，未使用局部TEST替代。现有资料无渡槽、隧洞，按用户确认不另行补设。", "",
        "本次确认：5段圆管涵（程序结构形式明渠-圆形）地下回填至原地面，完成面已由用户确认。",
        "低地形处保留原地面以上必要支承填筑，并单列新增填筑；圆涵填筑顶宽与坡比仅在该范围使用。",
        "U型明渠继续沿渠身与附层外轮廓开挖，由渠顶平台外缘接上部边坡。", "",
        "工程量.xlsx：原有9张全线量表及新增修订前后对比，集中列出仍缺参数和未计项目。",
        f"施工断面.dxf：可编辑A1图，包含平面、纵断面及全部{saved['section_count']}个计算横断面。",
        "算量工程.qxproj：用主程序打开查看全线水面线与挖填结果，可继续编辑施工参数并重算。",
        "搬移时必须携带同名的算量工程.qxproj.resources文件夹。", "",
    ]
    labels = (("excavation_volume", "天然开挖"), ("backfill_volume", "结构周边回填"), ("embankment_volume", "新增填筑"),
        ("total_fill_volume", "总填方"), ("concrete_volume", "结构混凝土"), ("bedding_volume", "垫层"))
    lines.extend(f"{label}：{q[key]:,.3f} m³" for key, label in labels)
    lines.extend(["", "净开挖量较前版增加0.010 m³。两版毛开挖均为146,980.550 m³；物理开挖范围未变。",
        "该微差来自回填轮廓顶点变化后横向共享条带的重叠扣重分区：扣重由444.348降为444.339 m³；净开挖差量等于扣重差量的反向值。"])
    lines.extend(["", f"5段圆涵周边回填合计增加：{comparison['circular_backfill_delta']:,.3f} m³。"])
    for row in comparison["circular_culverts"]:
        lines.append(f"圆涵 {row['station_start']:.3f}～{row['station_end']:.3f} m：回填由 {row['old_backfill_volume']:,.3f} 增至 {row['new_backfill_volume']:,.3f} m³，增加 {row['backfill_delta']:,.3f} m³。")
    lines.extend(["", "保留42条真实图纸绑定、69个施工分段、水面线净尺寸、高程和角度。",
        "两座倒虹吸继续保留按原地形与管顶覆土2.5m生成的暂定连续管轴；实际管道纵断面仍须补充。",
        f"仍有{counts}组有效施工暂用参数；U型联合完成面、施工坡比、工作面、管壁、垫层及圆涵低地形支承填筑参数等按集中清单补充确认。",
        "接缝、止水、钢筋、排水、支护、膜搭接损耗及渐变局部异形等7类未独立计量项目均已列明，数量待定，不代表工程量为0。",
        "前版成果原样保留，本目录为圆涵恢复原地面后的修订副本。", ""])
    (destination / "先读_全线成果.txt").write_text("\n".join(lines), encoding="utf8")
    comparison_copy = destination / "圆涵回填修订前后对比.json"
    write(comparison_copy, comparison)
    manifest_path = destination / "成果清单.json"
    manifest = read(manifest_path)
    replacements = {"工程量.xlsx", "工程量.xlsx.audit.json", "先读_全线成果.txt", comparison_copy.name}
    manifest["files"] = [row for row in manifest["files"] if row["path"] not in replacements]
    manifest["files"].extend({"path": name, "size": (destination / name).stat().st_size, "sha256": sha(destination / name)} for name in sorted(replacements))
    manifest.update(workbook_layout_verified=True, workbook_sheet_count=10, circular_culvert_target_mode="restore_terrain",
        circular_culvert_user_confirmed=True, circular_culvert_count=5, revision_comparison_included=True)
    write(manifest_path, manifest)
    write(OUT / "交付进度.json", {"status": "SAVED", "fraction": 1.0, "message": "圆管涵恢复原地面修订的全线成果已保存，正在独立重开验收"})
    print("圆涵恢复原地面修订的最终工作簿、前后差量与成果清单已绑定，可执行独立重开验收。", flush=True)


if __name__ == "__main__":
    main()
