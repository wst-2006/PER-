"""实现缺口分解（由设计方提供，受保护）。

T015 显示：确认区里打分最高的 30 只股票每 10 天平均跑赢股票池 61 个基点（约年化 15%），
而冻结组合的年化超额只有 0.9%。这里逐项拆解差距来自哪里：换手缓冲、小市值上限、调仓间隔、交易成本。

同时修正了两处口径：
1. 此前打分只给"次日能买进"的股票，这依赖决策时还不知道的信息；现在当天股票池里的股票都打分。
2. 融资融券明细在次日早上才公布，因子整体顺延一个交易日（每日出单时拿不到当天的数据）。
本任务先重建第二批因子与面板，用同一设定重训模型，再做分解。开发区与确认区各做一遍（确认区已经用过，只作诊断）。

用法：
    python scripts/run_gap.py [--data-dir ...] [--task T016] [--threads 8] [--skip factors,panel,models]
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _common as c  # noqa: E402
from perq.engine.costs import CostModel  # noqa: E402
from perq.engine.market import MarketData  # noqa: E402
from perq.features import factors_v2  # noqa: E402
from perq.research import backtest_report, diagnostics, gbm, panel  # noqa: E402

PERIODS = {"dev": ("20160104", "20241231"), "confirm": ("20250102", "20260630")}
ZERO = CostModel(commission_rate=0.0, min_commission=0.0, slippage=0.0, statutory_scale=0.0)
VARIANTS = {
    "冻结设定": dict(buffer=2.0, max_small_share=0.3, rebalance=10, costs=None),
    "不限小市值": dict(buffer=2.0, max_small_share=1.0, rebalance=10, costs=None),
    "无缓冲": dict(buffer=1.0, max_small_share=0.3, rebalance=10, costs=None),
    "无缓冲且不限小市值": dict(buffer=1.0, max_small_share=1.0, rebalance=10, costs=None),
    "无缓冲且不限小市值，零成本": dict(buffer=1.0, max_small_share=1.0, rebalance=10, costs=ZERO),
    "冻结设定，零成本": dict(buffer=2.0, max_small_share=0.3, rebalance=10, costs=ZERO),
}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-dir")
    parser.add_argument("--task", default="T016")
    parser.add_argument("--threads", type=int, default=8)
    parser.add_argument("--spec", default=str(c.REPO_ROOT / "config" / "frozen_v1.json"))
    parser.add_argument("--skip", default="")
    args = parser.parse_args()
    skip = set(filter(None, args.skip.split(",")))
    started = c.utc_now()
    root = c.data_root(args.data_dir)
    out = c.REPO_ROOT / "results" / args.task
    spec = json.loads(Path(args.spec).read_text(encoding="utf-8"))
    m = spec["model"]
    timings: dict[str, int] = {}

    if "factors" not in skip:
        t = time.time()
        c.write_json(out / "factors_v2.json", factors_v2.build_factors_v2(root, "2GB", 4))
        timings["factors_v2"] = round(time.time() - t)
    if "panel" not in skip:
        t = time.time()
        c.write_json(out / "panel.json", panel.build_panel(root, version=spec["data"]["factor_versions"]))
        timings["panel"] = round(time.time() - t)
    if "models" not in skip:
        for period, (start, end) in PERIODS.items():
            t = time.time()
            s = gbm.walk_forward(root, f"gapfix_{period}", objective=m["objective"], horizon=m["horizon"], window=m["window"],
                                 retrain_every=m["retrain_every"], day_step=m["day_step"], rounds=m["rounds"], seed=m["seed"],
                                 version=spec["data"]["factor_versions"], start=start, end=end, threads=args.threads)
            timings[f"model_{period}"] = round(time.time() - t)
            c.write_json(out / f"model_{period}.json", s)
            print(period, s["score_ic"])

    market = MarketData.from_curated(root)
    rows = []
    for period, (start, end) in PERIODS.items():
        scheme = f"gapfix_{period}"
        diag = diagnostics.score_deciles(root, scheme, start, end)
        c.write_json(out / f"deciles_{period}.json", diag)
        for label, v in VARIANTS.items():
            t = time.time()
            rep = backtest_report.run(root, scheme, start, end, n=30, rebalance=v["rebalance"], buffer=v["buffer"],
                                      max_small_share=v["max_small_share"], costs=v["costs"], market=market)
            rows.append({"period": period, "variant": label, "annual_return": rep["annual_return"],
                         "benchmark_annual_return": rep["benchmark_annual_return"], "annual_excess": rep["annual_excess"],
                         "information_ratio": rep["information_ratio"], "max_drawdown": rep["max_drawdown"],
                         "turnover": rep["annual_turnover_two_sided"], "fees": rep["fees_share_of_start_nav_per_year"],
                         "unfilled": json.dumps(rep["unfilled_by_reason"], ensure_ascii=False),
                         "top30_excess_bp_per_10d": diag.get("top_n_excess_bp"), "seconds": round(time.time() - t)})
            print(rows[-1])
    with (out / "gap.csv").open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    c.write_run_meta(out, started, {"task": args.task, "stage_seconds": timings}, name="run_meta_gap.json")
    return 0


if __name__ == "__main__":
    sys.exit(main())
