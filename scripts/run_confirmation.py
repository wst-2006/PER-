"""确认区检验：用冻结的设定只运行一次（由设计方提供，受保护）。

- 设定读自 config/frozen_v1.json，并记录它的校验值
- 结束日期不得晚于 2026-06-30（之后是盲测区）
- 运行完成后在 results/<task>/OPENED.json 留下记录；该记录存在时拒绝再次运行。
  仅在上一次运行中途失败、需要用完全相同的设定重跑时，使用 --rerun-same-spec

用法：
    python scripts/run_confirmation.py [--data-dir ...] [--task T014] [--threads 8]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _common as c  # noqa: E402
from perq.engine.costs import CostModel  # noqa: E402
from perq.engine.market import MarketData  # noqa: E402
from perq.research import attribution, backtest_report, composite, gbm  # noqa: E402

BLIND_START = "20260701"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-dir")
    parser.add_argument("--task", default="T014")
    parser.add_argument("--threads", type=int, default=8)
    parser.add_argument("--spec", default=str(c.REPO_ROOT / "config" / "frozen_v1.json"))
    parser.add_argument("--rerun-same-spec", action="store_true")
    args = parser.parse_args()

    spec_path = Path(args.spec)
    spec_bytes = spec_path.read_bytes().replace(b"\r\n", b"\n")
    spec_hash = hashlib.sha256(spec_bytes).hexdigest()
    spec = json.loads(spec_bytes)
    conf, model, port = spec["confirmation"], spec["model"], spec["portfolio"]
    if conf["end"] >= BLIND_START:
        raise SystemExit("确认区结束日期进入了盲测区，拒绝运行")
    out = c.REPO_ROOT / "results" / args.task
    marker = out / "OPENED.json"
    if marker.exists():
        previous = json.loads(marker.read_text(encoding="utf-8"))
        if not args.rerun_same_spec or previous.get("spec_sha256") != spec_hash:
            raise SystemExit(f"确认区已经打开过（{previous.get('opened_at_utc')}），不允许再次运行")

    started = c.utc_now()
    root = c.data_root(args.data_dir)
    c.write_json(marker, {"opened_at_utc": started.isoformat(), "spec": spec_path.name, "spec_sha256": spec_hash})
    timings: dict[str, int] = {}

    t = time.time()
    name = "confirm_" + spec["name"]
    m = gbm.walk_forward(root, name, objective=model["objective"], horizon=model["horizon"], window=model["window"],
                         retrain_every=model["retrain_every"], day_step=model["day_step"], rounds=model["rounds"],
                         seed=model["seed"], version=spec["data"]["factor_versions"], start=conf["start"],
                         end=conf["end"], threads=args.threads)
    timings["model"] = round(time.time() - t)
    c.write_json(out / "model.json", m)

    t = time.time()
    composite.build_scores(root, start=conf["start"], end=conf["end"], suffix="_confirm")
    timings["linear_baseline"] = round(time.time() - t)

    import pandas as pd

    costs = CostModel(commission_rate=spec["costs"]["commission_rate"], min_commission=spec["costs"]["min_commission"],
                      slippage=spec["costs"]["slippage"])
    market = MarketData.from_curated(root)
    styles = attribution.style_returns(root, conf["start"], conf["end"])
    results = {}
    variants = {
        "frozen": (name, port["exposure_mode"]),
        "linear_prior": ("prior_confirm", port["exposure_mode"]),
        "frozen_with_trend": (name, "trend"),
    }
    t = time.time()
    for label, (scheme, mode) in variants.items():
        rep = backtest_report.run(root, scheme, conf["start"], conf["end"], n=port["n"], rebalance=port["rebalance"],
                                  buffer=port["buffer"], cash=port["cash"], costs=costs, market=market, keep_series=True,
                                  max_small_share=port["max_small_share"], exposure_mode=mode)
        series = rep.pop("_series")
        excess = pd.Series(np.array(series["strategy"]) - np.array(series["benchmark"]), index=series["dates"])
        rep["attribution"] = attribution.regress(excess, styles)
        rep["exposures"] = attribution.exposures(root, series["holdings"])
        monthly = pd.DataFrame({"s": series["strategy"], "b": series["benchmark"]}, index=pd.to_datetime(series["dates"]))
        grouped = (1 + monthly).groupby(monthly.index.to_period("M")).prod() - 1
        rep["monthly"] = {str(k): {"strategy": round(float(v["s"]), 4), "benchmark": round(float(v["b"]), 4)}
                          for k, v in grouped.iterrows()}
        results[label] = rep
        c.write_json(out / f"backtest_{label}.json", rep)
    timings["backtests"] = round(time.time() - t)

    frozen = results["frozen"]
    limit = -0.287
    verdict = {
        "primary_annual_excess": frozen["annual_excess"],
        "primary_pass": bool(frozen["annual_excess"] > 0),
        "secondary_max_relative_drawdown": frozen["max_relative_drawdown"],
        "secondary_limit": limit,
        "secondary_pass": bool(frozen["max_relative_drawdown"] >= limit),
    }
    verdict["pass"] = verdict["primary_pass"] and verdict["secondary_pass"]
    summary = {
        "spec": spec_path.name, "spec_sha256": spec_hash, "period": [conf["start"], conf["end"]], "verdict": verdict,
        "table": {label: {k: r.get(k) for k in ("annual_return", "benchmark_annual_return", "annual_excess",
                                                 "information_ratio", "max_drawdown", "max_relative_drawdown",
                                                 "annual_turnover_two_sided", "fees_share_of_start_nav_per_year")}
                  | {"alpha_after_styles": r["attribution"].get("alpha_annual"), "alpha_t": r["attribution"].get("alpha_t_nw"),
                     "smallest_quintile_weight": r["exposures"].get("size_quintile_weight", {}).get("Q1")}
                  for label, r in results.items()},
        "model_score_ic": m["score_ic"],
        "stage_seconds": timings,
    }
    c.write_json(out / "confirmation_summary.json", summary)
    c.write_run_meta(out, started, {"task": args.task}, name="run_meta_confirmation.json")
    print(json.dumps(summary, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
