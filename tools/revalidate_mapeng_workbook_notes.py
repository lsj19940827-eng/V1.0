"""Revalidate a wording-only workbook revision against the accepted geometry."""
from datetime import datetime, timezone
import gc
from verify_mapeng_full_delivery import (
    OUT, DELIVERY, EVIDENCE, read, write, sha, ensure, close, manifest,
    sequence_sha, verify_workbook, stage_native_excel, VOLUME_KEYS,
)


def main():
    final=read(OUT/"全线交付最终验收.json")
    ensure(final["status"]=="PASS", "必须先完成全线重开验收")
    before={r["path"]:r for r in final["final_files"]}
    after={r["path"]:r for r in manifest(DELIVERY)}
    allowed={"工程量.xlsx","工程量.xlsx.audit.json","成果清单.json","先读_全线成果.txt"}
    ensure(before.keys()==after.keys(), "最终文件集合改变")
    changed={name for name in before if before[name]!=after[name]}
    ensure(changed <= allowed and "工程量.xlsx" in changed, "说明修订改变了工程或断面图")
    metadata=read(EVIDENCE/"工程量表/workbook_verification.json")
    ensure(metadata["passed"] and metadata["outputSha256"]==sha(DELIVERY/"工程量.xlsx"), "工作簿作者证据未绑定最终字节")
    payload=read(OUT/"全线当前计算结果.json")
    accepted=read(EVIDENCE/"保存工程与量表图纸核对.json")
    ensure(payload["input_hash"]==final["input_hash"], "计算输入身份改变")
    ensure(sequence_sha(sorted(s["section_id"] for s in payload["sections"]))==accepted["section_ids_sha256"], "断面身份改变")
    for key in VOLUME_KEYS:
        close(payload[key],final["quantities"][key],"既有验收工程量 "+key)
    checked=verify_workbook(payload)
    del payload
    gc.collect()
    stage_native_excel()
    for path,digest in final["source_sha256_unchanged"].items():
        ensure(sha(path)==digest,"原始来源改变："+path)
    ensure(after=={r["path"]:r for r in manifest(DELIVERY)},"重算验收改变最终文件")
    report={"status":"PASS","revision":"仅明确圆涵现有开放切槽完成面，不改既有计算参数和数量",
            "changed_files":sorted(changed),"unchanged_geometry_project_and_resources":True,
            "previous_sha256":{name:before[name]["sha256"] for name in changed},
            "current_sha256":{name:after[name]["sha256"] for name in changed},
            "workbook":checked,"native_excel":read(EVIDENCE/"原生Excel只读重算验收.json"),
            "verified_at":datetime.now(timezone.utc).isoformat()}
    write(EVIDENCE/"完成面说明修订复核.json",report,pretty=False)
    final.update(workbook=checked,native_excel=report["native_excel"],final_files=list(after.values()),
                 wording_revision=report,final_artifact_bytes_unchanged_by_acceptance=True)
    write(OUT/"全线交付最终验收.json",final,pretty=False)
    print("说明修订后的完整量表及原生Excel重算通过，工程、图纸及资源字节未变。",flush=True)


if __name__=="__main__":main()
