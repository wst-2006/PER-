"""打分的分组诊断：按打分把每日股票池分成十组，看各组随后的超额收益。

用来回答"排序能力在哪一端"：整体 IC 很高、但做多前几十只却赚不到钱时，问题通常出在头部。
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np

from .composite import ScoreBook

GROUPS = 10


def score_deciles(root: str | Path, scheme: str, start: str, end: str, horizon: int = 10,
                  top_n: int = 30, every: int = 5, min_stocks: int = 200) -> dict[str, Any]:
    """每隔 every 个交易日取一个截面。返回十分组的等权与市值加权超额、前 top_n 只的超额、逐月 IC。"""
    import duckdb
    import pandas as pd

    root = Path(root)
    labels = (root / "labels" / "v1").as_posix()
    feats = (root / "features" / "v1").as_posix()
    frame = duckdb.sql(f"""
        SELECT l.ts_code, l.trade_date, l.fwd_{horizon} AS y, f.circ_mv
        FROM read_parquet('{labels}/*/*.parquet', hive_partitioning=true) l
        JOIN read_parquet('{feats}/*/*.parquet', hive_partitioning=true) f USING (ts_code, trade_date)
        WHERE l.trade_date BETWEEN '{start}' AND '{end}' AND l.entry_ok AND l.fwd_{horizon} IS NOT NULL""").df()
    book = ScoreBook(root, scheme)
    days = sorted(frame["trade_date"].unique())[::every]
    ew, vw, cnt = np.zeros(GROUPS), np.zeros(GROUPS), 0
    top, ic_rows = [], []
    for day in days:
        score = book.day(day)
        if score is None:
            continue
        part = frame[frame["trade_date"] == day].copy()
        part["score"] = part["ts_code"].map(score)
        part = part.dropna(subset=["score"])
        if len(part) < min_stocks:
            continue
        part["excess"] = part["y"] - part["y"].mean()
        part["g"] = np.minimum((part["score"].rank(pct=True) * GROUPS).astype(int), GROUPS - 1)
        grouped = part.groupby("g")
        ew += grouped["excess"].mean().reindex(range(GROUPS)).fillna(0).to_numpy()
        vw += grouped.apply(lambda g: np.average(g["excess"], weights=g["circ_mv"]), include_groups=False)\
            .reindex(range(GROUPS)).fillna(0).to_numpy()
        cnt += 1
        top.append(part.nlargest(top_n, "score")["excess"].mean())
        ic_rows.append((day[:6], part["score"].rank().corr(part["y"].rank())))
    if not cnt:
        return {"days": 0}
    ic = pd.DataFrame(ic_rows, columns=["month", "ic"]).groupby("month")["ic"].mean()
    return {
        "scheme": scheme, "start": start, "end": end, "horizon": horizon, "days": cnt,
        "decile_excess_ew_bp": [round(float(v / cnt * 1e4), 1) for v in ew],
        "decile_excess_vw_bp": [round(float(v / cnt * 1e4), 1) for v in vw],
        "top_n_excess_bp": round(float(np.mean(top) * 1e4), 1),
        "top_n_hit_rate": round(float(np.mean(np.array(top) > 0)), 3),
        "monthly_ic": {k: round(float(v), 4) for k, v in ic.items()},
    }
