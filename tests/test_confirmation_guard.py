"""确认区脚本的守卫：冻结设定的结束日不得进入盲测区；打开过一次后拒绝再次运行。"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def run(args, tmp_path):
    return subprocess.run([sys.executable, str(ROOT / "scripts" / "run_confirmation.py"), "--data-dir", str(tmp_path / "data"),
                           *args], capture_output=True, text=True, cwd=ROOT, timeout=120)


def test_frozen_spec_is_well_formed():
    spec = json.loads((ROOT / "config" / "frozen_v1.json").read_text(encoding="utf-8"))
    assert spec["confirmation"]["end"] < spec["blind"]["start"] == "20260701"
    assert spec["portfolio"]["exposure_mode"] == "none" and spec["model"]["objective"] == "reg"


def test_refuses_blind_period_and_second_opening(tmp_path):
    spec = json.loads((ROOT / "config" / "frozen_v1.json").read_text(encoding="utf-8"))
    bad = dict(spec, confirmation=dict(spec["confirmation"], end="20260815"))
    bad_path = tmp_path / "bad.json"
    bad_path.write_text(json.dumps(bad, ensure_ascii=False), encoding="utf-8")
    res = run(["--spec", str(bad_path), "--task", "_guard_test"], tmp_path)
    assert res.returncode != 0 and "盲测区" in (res.stderr + res.stdout)

    marker_dir = ROOT / "results" / "_guard_test2"
    marker_dir.mkdir(parents=True, exist_ok=True)
    try:
        (marker_dir / "OPENED.json").write_text(json.dumps({"opened_at_utc": "x", "spec_sha256": "other"}), encoding="utf-8")
        res = run(["--task", "_guard_test2"], tmp_path)
        assert res.returncode != 0 and "已经打开过" in (res.stderr + res.stdout)
        res = run(["--task", "_guard_test2", "--rerun-same-spec"], tmp_path)
        assert res.returncode != 0 and "已经打开过" in (res.stderr + res.stdout)    # 设定不同，仍然拒绝
    finally:
        (marker_dir / "OPENED.json").unlink()
        marker_dir.rmdir()
