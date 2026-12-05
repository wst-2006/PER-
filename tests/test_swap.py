"""先写临时目录、再逐个替换：失败时原目录不受影响；文件名不变时不删除任何文件；多余旧文件会清掉。"""
from __future__ import annotations

import pytest

from perq.data.swap import staging_dir, swap_in


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def test_swap_replaces_in_place_and_removes_only_stale(tmp_path):
    target = tmp_path / "panel"
    write(target / "year=2024" / "part-0.parquet", "old24")
    write(target / "year=2015" / "part-0.parquet", "old15")
    staging = staging_dir(target)
    write(staging / "year=2024" / "part-0.parquet", "new24")
    write(staging / "year=2025" / "part-0.parquet", "new25")
    out = swap_in(staging, target)
    assert out == {"replaced": 1, "added": 1, "removed_stale": 1}
    assert (target / "year=2024" / "part-0.parquet").read_text(encoding="utf-8") == "new24"
    assert not (target / "year=2015").exists() and not staging.exists()


def test_failed_rebuild_leaves_target_intact(tmp_path):
    target = tmp_path / "panel"
    write(target / "year=2024" / "part-0.parquet", "old")
    staging = staging_dir(target)
    write(staging / "year=2024" / "half-written", "x")         # 模拟上次中途失败的残留
    staging = staging_dir(target)                               # 再次重建时先清掉残留
    assert not any(staging.rglob("*"))
    with pytest.raises(RuntimeError):
        swap_in(staging, target)                                # 什么也没写出来，拒绝替换
    assert (target / "year=2024" / "part-0.parquet").read_text(encoding="utf-8") == "old"
