# 上海房产经济雷达 — Windows 计划任务安装脚本
# 用法: 以管理员身份运行
#   powershell -File scripts\setup_scheduler.ps1
# 可选参数:
#   -DailyHour 9    # 每日采集时间（默认上午9点）
#   -WeeklyDay 1    # 周报推送日（1=周一, 默认周一）
#   -WeeklyHour 10  # 周报推送时间（默认上午10点）

param(
    [int]$DailyHour = 9,
    [int]$WeeklyDay = 1,
    [int]$WeeklyHour = 10
)

$ErrorActionPreference = "Stop"
$ProjectDir = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
Set-Location $ProjectDir

# 查找 Python 路径
$pythonPath = (Get-Command python -ErrorAction SilentlyContinue).Source
if (-not $pythonPath) {
    $pythonPath = "C:\Users\$env:USERNAME\AppData\Local\Programs\Python\Python313\python.exe"
}
if (-not (Test-Path $pythonPath)) {
    Write-Error "找不到 Python，请确认已安装 Python 3.11+"
    exit 1
}

Write-Host "Python: $pythonPath"
Write-Host "项目目录: $ProjectDir"

# 任务名称
$dailyTaskName = "Radar采集_每日"
$weeklyTaskName = "Radar报告_每周"

# 删除旧任务（如存在）
$null = schtasks /delete /tn "$dailyTaskName" /f 2>&1
$null = schtasks /delete /tn "$weeklyTaskName" /f 2>&1

# 每日采集任务
$dailyCmd = "powershell -WindowStyle Hidden -File `"$ProjectDir\scripts\run_daily.ps1`""
$dailyResult = schtasks /create /tn "$dailyTaskName" /tr "$dailyCmd" /sc daily /st "$($DailyHour.ToString('00')):00" /f 2>&1

if ($LASTEXITCODE -eq 0) {
    Write-Host "✅ 每日采集任务已创建: 每天 $($DailyHour.ToString('00')):00"
} else {
    Write-Host "❌ 每日采集任务创建失败: $dailyResult"
}

# 每周报告推送任务
$weeklyCmd = "powershell -WindowStyle Hidden -Command `"Set-Location '$ProjectDir'; python run.py --push`""
$weeklyResult = schtasks /create /tn "$weeklyTaskName" /tr "$weeklyCmd" /sc weekly /d "MON" /st "$($WeeklyHour.ToString('00')):00" /f 2>&1

if ($LASTEXITCODE -eq 0) {
    Write-Host "✅ 每周报告任务已创建: 每周一 $($WeeklyHour.ToString('00')):00"
} else {
    Write-Host "❌ 每周报告任务创建失败: $weeklyResult"
}

Write-Host ""
Write-Host "已创建的任务:"
schtasks /query /tn "Radar*" /fo list 2>&1
Write-Host ""
Write-Host "提示: 在 taskschd.msc 中可查看/修改任务。"
Write-Host "手动测试: schtasks /run /tn `"$dailyTaskName`""
