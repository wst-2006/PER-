from __future__ import annotations

from perq.research import composite, diagnostics
from test_factors import DAYS, make_market


def test_deciles_are_monotone_for_planted_signal(tmp_path):
    make_market(tmp_path)
    composite.build_scores(tmp_path, horizon=5, window=120, min_history=40, min_stocks=50)
    r = diagnostics.score_deciles(tmp_path, "prior", DAYS[150], DAYS[-30], horizon=5, top_n=10, every=1, min_stocks=50)
    ew = r["decile_excess_ew_bp"]
    assert r["days"] > 100 and len(ew) == 10 and ew[-1] > ew[0]
    assert abs(sum(ew)) < 5                                  # 各组超额之和约为 0
    assert r["top_n_excess_bp"] > 0 and r["monthly_ic"]
