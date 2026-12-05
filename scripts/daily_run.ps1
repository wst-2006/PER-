# 每日流程的无人值守入口（由设计方提供，受保护）。供 Windows "任务计划程序" 调用，屏幕输出写入 logs\daily_<时间>.log。
# 手动运行：powershell -ExecutionPolicy Bypass -File D:\PER\scripts\daily_run.ps1
$repo = Split-Path -Parent $PSScriptRoot
$logs = Join-Path $repo "logs"
New-Item -ItemType Directory -Force $logs | Out-Null
$log = Join-Path $logs ("daily_" + (Get-Date -Format "yyyyMMdd_HHmm") + ".log")
$env:PYTHONIOENCODING = "utf-8"
Set-Location $repo
& (Join-Path $repo ".venv\Scripts\python.exe") (Join-Path $repo "scripts\daily_run.py") 2>&1 |
    ForEach-Object { "$_" } | Out-File -FilePath $log -Encoding utf8
exit $LASTEXITCODE
