"""每日收盘后运行（由设计方提供，受保护）：更新数据 → 质量门禁 → 重建因子与面板 → 打分 → 纸面账本 → 次日指令单。

用法（交易日 20:30 以后；资金流向、筹码分布等数据晚上才更新）：
    python scripts/daily_run.py [--data-dir ...] [--spec config/frozen_v1.json] [--skip-sync] [--threads 8]
输出：
    <数据目录>/paper/<名称>/<日期>/order_sheet.md 与 order_sheet.json   （含股票代码，只留在本机）
    results/paper/<名称>/<日期>.json                                    （只有净值、收益、指令数，不含股票代码，可提交）
任何一步失败、或数据质量门禁未通过，都不会生成指令单。
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _common as c  # noqa: E402
from perq.data import backfill, curated, quality  # noqa: E402
from perq.data.store import RawStore  # noqa: E402
from perq.features import factors, factors_v2, labels  # noqa: E402
from perq.live import daily  # noqa: E402
from perq.research import panel  # noqa: E402

MIN_DAY_COVERAGE = 0.95


def latest_complete_day(root: Path) -> tuple[str, dict]:
    """最新一个"数据完整"的交易日：当日日线行数不少于前一交易日的 95%（盘中或数据尚未发布时会少很多）。"""
    import duckdb

    rows = duckdb.sql(f"""SELECT trade_date, count(*) FROM read_parquet('{(root / 'curated' / 'bars').as_posix()}/*/*.parquet',
                          hive_partitioning=true) GROUP BY 1 ORDER BY 1 DESC LIMIT 2""").fetchall()
    (d1, n1), (d0, n0) = rows[0], rows[1]
    if n1 >= MIN_DAY_COVERAGE * n0:
        return d1, {"latest": d1, "rows": n1, "previous_rows": n0}
    return d0, {"latest": d1, "rows": n1, "previous_rows": n0, "note": "最新一天数据不完整，改用前一交易日"}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-dir")
    parser.add_argument("--spec", default=str(c.REPO_ROOT / "config" / "frozen_v1.json"))
    parser.add_argument("--skip-sync", action="store_true")
    parser.add_argument("--threads", type=int, default=8)
    parser.add_argument("--memory", default="2GB")
    parser.add_argument("--allow-incomplete", action="store_true", help="数据未到齐也照常出单（不建议）")
    args = parser.parse_args()

    started = c.utc_now()
    root = c.data_root(args.data_dir)
    spec = json.loads(Path(args.spec).read_text(encoding="utf-8"))
    timings: dict[str, int] = {}

    def stage(name, fn):
        t = time.time()
        out = fn()
        timings[name] = round(time.time() - t)
        print(f"[{name}] {timings[name]} 秒", flush=True)
        return out

    if not args.skip_sync:
        rep = stage("sync", lambda: backfill.run(c.get_pro(), RawStore(root), tiers=(1,), workers=4))
        failed = {k: v.get("last_error") for k, v in rep["datasets"].items() if v.get("failed")}
        if failed:
            print("以下数据集有失败的分区（不影响出单，下次运行会重试）：", failed)
    stage("curated", lambda: curated.build_all(root, args.memory, 4))
    dq = stage("quality", lambda: quality.run(root, args.memory))
    if not dq["pass"]:
        bad = {k: v for k, v in dq["gates"].items() if not v["pass"]}
        raise SystemExit(f"数据质量门禁未通过，今天不出指令单：{bad}")
    day, freshness = latest_complete_day(root)
    print("信号日：", day, freshness)
    stage("labels", lambda: labels.build_labels(root, memory_limit=args.memory))
    stage("factors_v1", lambda: factors.build_factors(root, args.memory, 4))
    if "v2" in spec["data"]["factor_versions"]:
        stage("factors_v2", lambda: factors_v2.build_factors_v2(root, args.memory, 4))
    stage("panel", lambda: panel.build_panel(root, version=spec["data"]["factor_versions"]))
    coverage = daily.feature_coverage(root, spec, day)
    if not coverage["ok"] and not args.allow_incomplete:
        raise SystemExit(f"{day} 以下因子的数据明显少于往常，可能数据商尚未更新完毕（打分一旦写入不再修改，所以今天先不出单）。"
                         f"请晚些（建议 20:30 以后）重新运行：{coverage['alerts']}")
    summary = stage("paper", lambda: daily.run_day(root, spec, day, threads=args.threads))
    summary.update({"freshness": freshness, "coverage_alerts": coverage["alerts"], "stage_seconds": timings})
    c.write_json(c.REPO_ROOT / "results" / "paper" / spec["name"] / f"{day}.json", summary)
    sheet = root / "paper" / spec["name"] / day / "order_sheet.md"
    print(f"\n完成。指令单：{sheet}")
    print(f"纸面净值 {summary['nav']:,.0f}，累计 {summary['total_return']:.2%}，同期股票池等权 {summary['benchmark_return']:.2%}；"
          f"明日指令 {summary['orders']} 条")
    print(f"模型训练截至 {summary['model_asof']}，" + ("今天重训了模型。" if summary["retrained_today"] else "今天未重训。"))
    c.write_run_meta(c.REPO_ROOT / "results" / "paper" / spec["name"], started, {"day": day}, name="run_meta_latest.json")
    return 0


if __name__ == "__main__":
    sys.exit(main())
