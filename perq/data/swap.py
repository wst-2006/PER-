"""整目录重建时"先写到旁边、再逐个文件替换"，代替"先删整个目录、再写"。

好处：
1. 重建中途失败时，原来的目录完好无损（此前先删后写，失败会留下空目录，下游全部读不到）。
2. 每天重建时文件名基本不变，替换就是覆盖写入；只有真正多出来的旧文件才会被删除（平时为零个），
   不会出现每晚批量删除几十个文件的操作。
"""
from __future__ import annotations

import os
import shutil
from pathlib import Path


def staging_dir(target: Path) -> Path:
    """target 旁边的临时目录。上次中途失败留下的临时目录先清掉（它只含本程序写出的中间文件）。"""
    staging = target.with_name(target.name + ".staging")
    if staging.exists():
        shutil.rmtree(staging)
    staging.parent.mkdir(parents=True, exist_ok=True)
    return staging


def swap_in(staging: Path, target: Path) -> dict[str, int]:
    """把 staging 里的文件逐个移到 target 的对应位置（覆盖同名文件），删除 target 里多出来的旧文件，最后移除 staging。"""
    new = {p.relative_to(staging) for p in staging.rglob("*") if p.is_file()}
    if not new:
        raise RuntimeError(f"{staging} 里没有文件，拒绝替换 {target}")
    target.mkdir(parents=True, exist_ok=True)
    old = {p.relative_to(target) for p in target.rglob("*") if p.is_file()}
    for rel in sorted(new):
        dst = target / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        os.replace(staging / rel, dst)
    stale = sorted(old - new)
    for rel in stale:
        (target / rel).unlink()
    for folder in sorted((p for p in target.rglob("*") if p.is_dir()), key=lambda p: len(p.parts), reverse=True):
        if not any(folder.iterdir()):
            folder.rmdir()
    for folder in sorted((p for p in staging.rglob("*") if p.is_dir()), key=lambda p: len(p.parts), reverse=True):
        folder.rmdir()
    staging.rmdir()
    return {"replaced": len(new & old), "added": len(new - old), "removed_stale": len(stale)}
