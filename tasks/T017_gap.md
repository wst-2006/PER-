# T017 实现缺口分解

**前置**：T016 已合入；用户 `git pull --ff-only`；校验与测试通过。**不要和每日流程同时运行**（两者都会重建面板）。

**目的**：T015 显示，确认区里打分最高的 30 只股票每 10 天平均跑赢股票池 61 个基点（粗算年化约 15%），
冻结组合的年化超额却只有 0.9%；开发区也有类似的落差。本任务用修正口径后的面板重训同一设定的模型，
然后逐项去掉组合层的约束（换手缓冲、小市值上限、交易成本），看差距落在哪里。

开发区（2016–2024）是主要依据；确认区已经用过一次，这里只作诊断，结果不会用来修改冻结设定。

## 步骤（由用户在自己的窗口运行，预计 1–2 小时）

```powershell
D:\PER\.venv\Scripts\python.exe D:\PER\scripts\run_gap.py --task T017 --threads 8
```

中途断了可以跳过已完成的步骤：`--skip factors,panel` 或 `--skip factors,panel,models`。

## 提交（由执行代理完成）

`results/T017/` 下的 `gap.csv`、`deciles_dev.json`、`deciles_confirm.json`、`model_dev.json`、`model_confirm.json`、
`panel.json`、`factors_v2.json`、`run_meta_gap.json`、`REPORT.md`。提交信息 `T017: 实现缺口分解`。

## 报告中请列出

`gap.csv` 全表；两段时期的 `score_ic`；两段时期的 `top_n_excess_bp` 与十分组等权超额。只报告数字。
