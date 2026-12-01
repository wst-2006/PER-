# T015 确认区事后诊断

**前置**：用户 `git pull --ff-only`；`python tools/verify_integrity.py` 通过。本任务只读已有的打分，不训练模型，几分钟即可完成。

**目的**：确认区里模型的打分 IC 仍有 0.09，但持有前 30 只几乎没有超额。这次把同一模型在开发区与确认区的打分各分十组，看排序能力分布在哪一端。这只是诊断，不会据此修改冻结设定。

## 步骤（由用户在自己的窗口运行）

```powershell
D:\PER\.venv\Scripts\python.exe D:\PER\scripts\run_diagnostics.py --task T015
```

## 提交（由执行代理完成）

`results/T015/diagnostics.json`、`run_meta_diagnostics.json`、`REPORT.md`。提交信息：`T015: 确认区诊断`。

## 报告中请列出

四种情形各自的 `decile_excess_ew_bp`、`decile_excess_vw_bp`、`top_n_excess_bp`、`top_n_hit_rate`，以及确认区两种情形的 `monthly_ic`。只报告数字。

---

## 设计方对 T014 的确认（2026-12-01）

T014 有效，只运行了一次，没有改动设定。结果解读见 `docs/FINDINGS.md` 的 F7。你提的第 4 点（小市值权重 30.9%）：上限约束的是"买入时市值最小 20% 的股票数量"，买入后的价格变动和股票池重新排序会让权重漂移，属于设计口径，不是代码错误。
