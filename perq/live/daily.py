"""前向纸面交易。

每个交易日收盘、数据更新之后：
1. 按冻结设定的重训间隔，必要时用截至"今天 − h − 1"的全部已到期样本重训模型并存档；
2. 用当前模型给今天的股票池打分，追加写入 scores/<名称>_live/（已存在的日期不覆盖）；
3. 从纸面交易起始日开始，用引擎把每一天的真实开盘成交重放一遍，得到今天收盘后的持仓与现金；
4. 输出明天开盘要执行的指令单。

打分只追加、不改写，所以账本可以随时从头重放、结果不变；模型只在重训日变化，存档可追溯。
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np

from ..engine.costs import CostModel, round_buy_shares
from ..engine.engine import BUY, SELL, Backtester
from ..engine.market import MarketData
from ..features import registry
from ..portfolio.topn import TopN
from ..research import gbm
from ..research.composite import ScoreBook
from ..research.panel import load_panel, panel_days


def _paths(root: Path, name: str) -> dict[str, Path]:
    return {"models": root / "models" / name, "scores": root / "scores" / f"{name}_live", "paper": root / "paper" / name}


def _features(spec: dict[str, Any]) -> list[str]:
    return list(registry.meta(tuple(spec["data"]["factor_versions"].split("+"))))


# ---------------------------------------------------------------- 模型

def latest_model(root: Path, name: str) -> dict[str, Any] | None:
    folder = _paths(root, name)["models"]
    metas = sorted(folder.glob("*.json"))
    return json.loads(metas[-1].read_text(encoding="utf-8")) if metas else None


def train(root: Path, name: str, spec: dict[str, Any], asof: str, threads: int = 4) -> dict[str, Any]:
    """在 asof 收盘后重训：训练样本的信号日不晚于 asof 之前第 h + 1 个交易日。"""
    m = spec["model"]
    version = spec["data"]["factor_versions"]
    days = panel_days(root, version)
    if asof not in days:
        raise ValueError(f"面板里没有 {asof}")
    t = days.index(asof)
    last = t - m["horizon"] - 1
    train_days = days[:last + 1][::-1][::m["day_step"]][::-1]
    frame = load_panel(root, train_days[0], train_days[-1], version)
    frame = frame[frame["trade_date"].isin(set(train_days)) & frame[f"y_fwd_{m['horizon']}"].notna()]
    features = _features(spec)
    model = gbm._train(frame, features, m["objective"], m["horizon"], m["rounds"], 20, threads, m["seed"])
    folder = _paths(root, name)["models"]
    folder.mkdir(parents=True, exist_ok=True)
    model.save_model(str(folder / f"{asof}.txt"))
    meta = {"asof": asof, "train_first": train_days[0], "train_last": train_days[-1], "train_days": len(train_days),
            "train_rows": int(len(frame)), "features": features, "model_file": f"{asof}.txt",
            "trained_at_utc": datetime.now(timezone.utc).isoformat()}
    (folder / f"{asof}.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
    return meta


def needs_retrain(root: Path, name: str, spec: dict[str, Any], day: str) -> bool:
    meta = latest_model(root, name)
    if meta is None:
        return True
    days = panel_days(root, spec["data"]["factor_versions"])
    if meta["asof"] not in days or day not in days:
        return True
    return days.index(day) - days.index(meta["asof"]) >= spec["model"]["retrain_every"]


def score(root: Path, name: str, spec: dict[str, Any], day: str, threads: int = 4, overwrite: bool = False) -> dict[str, Any]:
    """用最新模型给 day 打分，追加写入。已有该日打分且未要求覆盖时直接返回。"""
    import lightgbm as lgb

    out = _paths(root, name)["scores"] / f"year={day[:4]}" / f"day={day}.parquet"
    if out.exists() and not overwrite:
        return {"day": day, "status": "exists"}
    meta = latest_model(root, name)
    if meta is None or meta["asof"] > day:
        raise RuntimeError("没有可用于该日的模型")
    model = lgb.Booster(model_file=str(_paths(root, name)["models"] / meta["model_file"]))
    frame = load_panel(root, day, day, spec["data"]["factor_versions"])
    if len(frame) == 0:
        raise RuntimeError(f"面板里没有 {day} 的股票")
    frame["score"] = model.predict(frame[meta["features"]].to_numpy(dtype=np.float32), num_threads=threads).astype("float32")
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(".tmp")
    frame[["ts_code", "trade_date", "score"]].to_parquet(tmp, index=False)
    tmp.replace(out)
    return {"day": day, "status": "scored", "stocks": int(len(frame)), "model_asof": meta["asof"]}


# ---------------------------------------------------------------- 数据到齐检查

def feature_coverage(root: Path, spec: dict[str, Any], day: str, lookback: int = 20,
                     min_ratio: float = 0.5) -> dict[str, Any]:
    """打分只追加、不改写，所以打分之前必须确认当天各类数据已经发布齐全。

    逐个因子比较当天的非空比例与此前 lookback 个交易日的中位数；低于中位数的 min_ratio 倍即视为没到齐
    （例如晚上数据商还没更新资金流向或筹码分布）。返回 {"ok": bool, "alerts": {因子: [当天, 往常]}}。
    """
    version = spec["data"]["factor_versions"]
    days = panel_days(root, version)
    if day not in days:
        raise ValueError(f"面板里没有 {day}")
    t = days.index(day)
    history = days[max(0, t - lookback):t]
    if not history:
        return {"ok": True, "alerts": {}, "note": "没有可比较的历史"}
    features = _features(spec)
    frame = load_panel(root, history[0], day, version)
    share = frame[features].notna().groupby(frame["trade_date"]).mean()
    today, usual = share.loc[day], share.loc[history].median()
    alerts = {f: [round(float(today[f]), 3), round(float(usual[f]), 3)]
              for f in features if usual[f] > 0.05 and today[f] < min_ratio * usual[f]}
    return {"ok": not alerts, "alerts": alerts}


# ---------------------------------------------------------------- 纸面账本

def paper_state(root: Path, name: str) -> dict[str, Any]:
    path = _paths(root, name)["paper"] / "state.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def replay(root: Path, name: str, spec: dict[str, Any], start: str, end: str,
           market: MarketData | None = None) -> Any:
    port, cst = spec["portfolio"], spec["costs"]
    costs = CostModel(commission_rate=cst["commission_rate"], min_commission=cst["min_commission"], slippage=cst["slippage"])
    strategy = TopN(ScoreBook(root, f"{name}_live"), n=port["n"], rebalance=port["rebalance"], buffer=port["buffer"],
                    max_small_share=port["max_small_share"])
    market = market or MarketData.from_curated(root)
    return Backtester(market, costs, cash=port["cash"]).run(strategy, start, end), market


def order_sheet(root: Path, result: Any, market: MarketData, day: str) -> dict[str, Any]:
    import pandas as pd

    stocks = pd.read_parquet(root / "curated" / "stocks.parquet", columns=["ts_code", "name", "board"]).set_index("ts_code")
    bars = market.day(day)
    nav = result.daily[-1]["nav"]
    rows = []
    for o in result.next_orders:
        board = stocks["board"].get(o.ts_code)
        close = float(bars.loc[o.ts_code, "close"]) if bars is not None and o.ts_code in bars.index else float("nan")
        held = result.final_positions.get(o.ts_code)
        if o.side == SELL:
            shares = held.shares if (held and o.shares is None) else (o.shares or 0.0)
        else:
            shares = round_buy_shares(o.shares or 0.0, board)
        if shares <= 0:
            continue
        rows.append({"代码": o.ts_code, "名称": stocks["name"].get(o.ts_code, ""), "方向": "买入" if o.side == BUY else "卖出",
                     "股数": int(round(shares)), "参考价（今日收盘）": round(close, 2),
                     "估算金额": round(shares * close, 0), "占净值": round(shares * close / nav, 4), "原因": o.reason})
    positions = []
    for code, pos in sorted(result.final_positions.items()):
        positions.append({"代码": code, "名称": stocks["name"].get(code, ""), "股数": int(round(pos.shares)),
                          "收盘价": round(pos.last_close, 2), "市值": round(pos.shares * pos.last_close, 0),
                          "占净值": round(pos.shares * pos.last_close / nav, 4)})
    return {"orders": rows, "positions": positions, "nav": round(nav, 2), "cash": round(result.final_cash, 2)}


def render_markdown(day: str, sheet: dict[str, Any], summary: dict[str, Any]) -> str:
    lines = [f"# 指令单：{day} 收盘后生成，下一交易日开盘执行", "",
             f"- 纸面账户净值：{sheet['nav']:,.0f} 元；现金 {sheet['cash']:,.0f} 元",
             f"- 起始日 {summary['start']}，累计收益 {summary['total_return']:.2%}；同期股票池等权 {summary['benchmark_return']:.2%}",
             f"- 模型训练截至 {summary['model_asof']}{'（今天刚重训）' if summary['retrained_today'] else ''}；"
             f"打分股票 {summary['scored_stocks']} 只", "",
             "成交规则与回测相同：开盘价成交；开盘涨停的买单作废，开盘跌停或停牌的卖单顺延。股数已按整手规则取整。", "",
             "**参考价是今天的收盘价；纸面账本按下一交易日的开盘价记账，实际成交金额与表中估算会有差异。**", "",
             "## 指令", ""]
    if sheet["orders"]:
        cols = list(sheet["orders"][0])
        lines += ["| " + " | ".join(cols) + " |", "|" + " --- |" * len(cols)]
        lines += ["| " + " | ".join(str(r[c]) for c in cols) + " |" for r in sheet["orders"]]
    else:
        lines.append("今天不是调仓日，或没有需要执行的指令。")
    lines += ["", "## 收盘持仓", ""]
    if sheet["positions"]:
        cols = list(sheet["positions"][0])
        lines += ["| " + " | ".join(cols) + " |", "|" + " --- |" * len(cols)]
        lines += ["| " + " | ".join(str(r[c]) for c in cols) + " |" for r in sheet["positions"]]
    else:
        lines.append("空仓。")
    lines += ["", "本指令单由研究系统按冻结设定自动生成，用于纸面验证，不构成投资建议。"]
    return "\n".join(lines) + "\n"


def _count(series: Any) -> int:
    return 0 if series is None else int(len(series))


def run_day(root: str | Path, spec: dict[str, Any], day: str | None = None, threads: int = 4,
            start: str | None = None) -> dict[str, Any]:
    """对 day（默认面板里最新的交易日）执行完整的每日步骤，返回摘要。"""
    from ..research.backtest_report import benchmark_returns

    root = Path(root)
    name = spec["name"]
    days = panel_days(root, spec["data"]["factor_versions"])
    day = day or days[-1]
    paths = _paths(root, name)
    state = paper_state(root, name)
    if not state:
        state = {"name": name, "start": start or day, "created_at_utc": datetime.now(timezone.utc).isoformat()}
        paths["paper"].mkdir(parents=True, exist_ok=True)
        (paths["paper"] / "state.json").write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
    trained = train(root, name, spec, day, threads) if needs_retrain(root, name, spec, day) else None
    # 起始日以来每一天都要有打分（补上漏跑的日子；已有的不改）
    for d in [x for x in days if state["start"] <= x <= day]:
        score(root, name, spec, d, threads)
    result, market = replay(root, name, spec, state["start"], day)
    sheet = order_sheet(root, result, market, day)
    bench = benchmark_returns(root, state["start"], day)
    bench_total = float(np.prod([1 + bench[d] for d in sorted(bench) if d > state["start"]]) - 1) if bench else 0.0
    meta = latest_model(root, name)
    summary = {"day": day, "start": state["start"], "nav": sheet["nav"],
               "total_return": sheet["nav"] / spec["portfolio"]["cash"] - 1, "benchmark_return": bench_total,
               "orders": len(sheet["orders"]), "positions": len(sheet["positions"]),
               "model_asof": meta["asof"], "retrained_today": trained is not None,
               "scored_stocks": _count(ScoreBook(root, f"{name}_live").day(day))}
    folder = paths["paper"] / day
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "order_sheet.md").write_text(render_markdown(day, sheet, summary), encoding="utf-8")
    (folder / "order_sheet.json").write_text(json.dumps({"summary": summary, **sheet}, ensure_ascii=False, indent=1),
                                             encoding="utf-8")
    return summary
