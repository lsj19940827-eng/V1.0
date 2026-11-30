"""Run the same batch/earthwork services used by the desktop workbench."""
from __future__ import annotations
import argparse
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--case")
    args = parser.parse_args()
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    sys.stdout.reconfigure(encoding="utf8")
    from app_渠系计算前端.bootstrap import initialize_runtime_environment, ensure_application
    initialize_runtime_environment()
    app = ensure_application([])
    from 土石方计算.services.quantity_workflow import discover_quantity_cases, run_quantity_case
    cases = discover_quantity_cases(args.folder)
    if args.case:
        cases = [c for c in cases if args.case in c["name"]]
    if not cases:
        raise ValueError("没有匹配算例")
    for case in cases:
        result = run_quantity_case(case, args.output,
            progress=lambda *r: print(json.dumps(r, ensure_ascii=False), flush=True))
        print(json.dumps(result, ensure_ascii=False), flush=True)

if __name__ == "__main__":
    main()
