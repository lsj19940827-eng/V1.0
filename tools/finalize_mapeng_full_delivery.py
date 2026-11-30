"""Finish the workbook layout and bind the delivered bytes before acceptance."""
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from recalculate_mapeng_full_crown import OUT,read,write,sha


def main():
    destination=OUT/"全线成果"
    saved=read(OUT/"全线成果保存核对.json")
    assert saved["status"]=="SAVED" and saved["dxf_all_sections_exact"]
    revised=OUT/"验收证据/工程量表/排版中.xlsx"
    metadata=read(OUT/"验收证据/工程量表/workbook_verification.json")
    assert metadata["passed"] and metadata["outputSha256"]==sha(revised)
    assert metadata["inputSha256"]==sha(OUT/"工作簿数据.json")
    workbook=destination/"工程量.xlsx"
    old_sha=sha(workbook)
    revised.replace(workbook)
    audit_path=destination/"工程量.xlsx.audit.json"
    audit=read(audit_path)
    audit.update(sha256=sha(workbook),path=str(workbook),layout_verified=True,
        layout_revision="断面编号完整显示；缺参数清单及圆涵暂用完成面说明已核对，计算数值和公式保持")
    write(audit_path,audit)
    metadata.update(outputPath=str(workbook),outputSha256=sha(workbook))
    write(OUT/"验收证据/工程量表/workbook_verification.json",metadata)
    write(OUT/"验收证据/工程量表/断面编号排版修订.json",{
        "previous_sha256":old_sha,"current_sha256":sha(workbook),"source_input_sha256":sha(OUT/"工作簿数据.json"),
        "reason":"长编号完整显示；集中清单明确圆涵开放切槽口径；计算数值及公式重算核对通过"})
    q=saved["volumes"]
    note=("马鹏支渠全线新规则成果\n\n"
        "范围：K0+000～K6+909.825；69个施工分段，7292个真实地形断面，3282个积分段。\n"
        "现有资料无渡槽、隧洞，按用户确认不另行补设。\n\n"
        "工程量.xlsx：工程量汇总、缺参数集中清单、分项工程量、全部断面面积、分段积分、材料构件明细与图纸依据。\n"
        "施工断面.dxf：A1可编辑图，包含平面、纵断面以及全部7292个计算横断面；以自动比例适配。\n"
        "算量工程.qxproj：在主程序打开可查看全线水面线及挖填结果，继续编辑施工参数和重算。\n"
        "搬移时必须携带同名的算量工程.qxproj.resources文件夹。\n\n"
        +"\n".join(f"{label}：{q[key]:,.3f} m³" for key,label in (("excavation_volume","天然开挖"),
            ("backfill_volume","结构周边回填"),("embankment_volume","新增填筑"),("total_fill_volume","总填方"),
            ("concrete_volume","结构混凝土"),("bedding_volume","垫层")))
        +"\n\nU型明渠沿渠身与附层外轮廓开挖，由渠顶平台外缘放上部坡；矩形、管涵与埋管规则分别处理。\n"
        "本次保留42条真实图纸绑定与两座倒虹吸现有连续管轴。净尺寸、高程和角度沿用水面线成果。\n"
        "回填口径待确认：5段圆涵沿用现有联合完成面，管顶以上保留开放切槽，未按恢复原地面或覆土计量；两座倒虹吸沿用按管顶覆土2.5m生成的暂定连续管轴。待补实际完成面与管道纵断面后重算受影响数量。\n"
        "22组有效施工暂用参数、专项资料缺项、图纸适用性确认，以及接缝、止水、钢筋、排水沟、支护、膜搭接、渐变局部异形等7类未另计项目，已集中列入量表；未计不解释为零。\n")
    (destination/"先读_全线成果.txt").write_text(note,encoding="utf8")
    manifest_path=destination/"成果清单.json"
    manifest=read(manifest_path)
    replacements={"工程量.xlsx","工程量.xlsx.audit.json","先读_全线成果.txt"}
    manifest["files"]=[row for row in manifest["files"] if row["path"] not in replacements]
    manifest["files"].extend({"path":name,"size":(destination/name).stat().st_size,"sha256":sha(destination/name)} for name in sorted(replacements))
    manifest["workbook_layout_verified"]=True
    write(manifest_path,manifest)
    failure=OUT/"本次交付失败记录.json"
    if failure.exists():
        old=read(failure);old.setdefault("original_status",old["status"])
        old.update(status="RESOLVED_HISTORICAL_FAILURE",
            resolution="工作簿未声明dimension时按实际行枚举计数，全部单元格和断面ID照原标准核对；已重新保存通过。",
            resolved_by=str(OUT/"全线成果保存核对.json"))
        write(failure,old)
    write(OUT/"交付进度.json",{"status":"SAVED","fraction":1.,"message":"全线成果已保存，正在独立重开验收"})
    print("全线最终工作簿排版和附件字节已绑定，可执行独立重开验收。",flush=True)


if __name__=="__main__":main()
