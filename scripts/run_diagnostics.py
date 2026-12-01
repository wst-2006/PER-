"""确认区事后诊断（由设计方提供，受保护）。

确认区已经打开过，这里只做诊断，不据此修改冻结设定：
同一个模型在开发区与确认区的十分组超额、前 30 只的超额、逐月 IC，以及线性合成基线的同样指标。

用法：
    python scripts/run_diagnostics.py [--data-dir ...] [--task T015]
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _common as c  # noqa: E402
from perq.research import diagnostics  # noqa: E402

CASES = {
    "dev_candidate": ("cand_s42", "20160104", "20241231"),
    "dev_linear": ("prior", "20160104", "20241231"),
    "confirm_frozen": ("confirm_frozen_v1", "20250102", "20260630"),
    "confirm_linear": ("prior_confirm", "20250102", "20260630"),
}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-dir")
    parser.add_argument("--task", default="T015")
    args = parser.parse_args()
    started = c.utc_now()
    root = c.data_root(args.data_dir)
    out = c.REPO_ROOT / "results" / args.task
    report = {}
    for label, (scheme, start, end) in CASES.items():
        if not (root / "scores" / scheme).exists():
            report[label] = {"missing_scores": scheme}
            continue
        report[label] = diagnostics.score_deciles(root, scheme, start, end)
        r = report[label]
        print(label, r.get("decile_excess_ew_bp"), r.get("top_n_excess_bp"))
    c.write_json(out / "diagnostics.json", report)
    c.write_run_meta(out, started, {"task": args.task}, name="run_meta_diagnostics.json")
    return 0


if __name__ == "__main__":
    sys.exit(main())
