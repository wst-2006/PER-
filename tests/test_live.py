"""每日流程测试：重训时点、打分只追加、账本可重放、指令单与次日成交一致。"""
from __future__ import annotations

import json

import pytest

from perq.live import daily
from perq.research import panel
from test_factors import DAYS, make_market

SPEC = {
    "name": "t_live",
    "data": {"factor_versions": "v1"},
    "model": {"objective": "reg", "horizon": 5, "window": None, "day_step": 2, "rounds": 30, "retrain_every": 5, "seed": 1},
    "portfolio": {"n": 10, "rebalance": 3, "buffer": 2.0, "max_small_share": 1.0, "exposure_mode": "none", "cash": 1_000_000.0},
    "costs": {"commission_rate": 0.00025, "min_commission": 5.0, "slippage": 0.001},
}


@pytest.fixture(scope="module")
def world(tmp_path_factory):
    root = tmp_path_factory.mktemp("live")
    make_market(root)
    panel.build_panel(root, min_stocks=50, version="v1")
    return root


def test_daily_runs_retrain_on_schedule_and_never_rewrite_scores(world):
    start = DAYS[200]
    first = daily.run_day(world, SPEC, start, threads=2, start=start)
    assert first["retrained_today"] and first["orders"] == 10 and first["positions"] == 0
    meta = daily.latest_model(world, "t_live")
    days = panel.panel_days(world, "v1")
    assert days.index(meta["asof"]) - days.index(meta["train_last"]) == 6        # 剔除未到期的 5 + 1 天
    score_file = world / "scores" / "t_live_live" / f"year={start[:4]}" / f"day={start}.parquet"
    stamp = score_file.stat().st_mtime_ns
    log = [first]
    for d in DAYS[201:208]:
        log.append(daily.run_day(world, SPEC, d, threads=2))
    assert score_file.stat().st_mtime_ns == stamp                                # 已有的打分不被改写
    assert [x["retrained_today"] for x in log] == [True, False, False, False, False, True, False, False]
    assert log[1]["positions"] == 10                                             # 第一天的买单在次日开盘成交
    assert all(x["start"] == start for x in log)


def test_replay_is_deterministic_and_sheet_matches_engine(world):
    day = DAYS[207]
    a = daily.run_day(world, SPEC, day, threads=2)
    b = daily.run_day(world, SPEC, day, threads=2)
    assert a == b
    sheet = json.loads((world / "paper" / "t_live" / day / "order_sheet.json").read_text(encoding="utf-8"))
    assert sheet["summary"]["nav"] == a["nav"] and len(sheet["positions"]) == a["positions"]
    for row in sheet["orders"]:
        assert row["股数"] > 0 and row["方向"] in ("买入", "卖出")
        if row["方向"] == "买入":
            assert row["股数"] % 100 == 0                                        # 主板整手
    md = (world / "paper" / "t_live" / day / "order_sheet.md").read_text(encoding="utf-8")
    assert "指令单" in md and "不构成投资建议" in md


def test_coverage_check_flags_missing_feature_data(world, tmp_path):
    import shutil

    import pandas as pd

    day = DAYS[220]
    assert daily.feature_coverage(world, SPEC, day)["ok"]
    # 复制一份面板，把当天某个因子整列清空，模拟数据商还没更新
    root = tmp_path / "w"
    shutil.copytree(panel.panel_dir(world, "v1"), panel.panel_dir(root, "v1"))
    path = panel.panel_dir(root, "v1") / f"year={day[:4]}" / "part-0.parquet"
    frame = pd.read_parquet(path)
    name = daily._features(SPEC)[0]
    frame.loc[frame["trade_date"] == day, name] = float("nan")
    frame.to_parquet(path, index=False)
    out = daily.feature_coverage(root, SPEC, day)
    assert not out["ok"] and list(out["alerts"]) == [name]
