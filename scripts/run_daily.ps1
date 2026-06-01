# 上海房产经济雷达 — 每日自动采集脚本
# 用法: powershell -File scripts/run_daily.ps1
$ErrorActionPreference = "Stop"
$ProjectDir = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
Set-Location $ProjectDir

$LogFile = "data\pipeline.log"
$Stamp = Get-Date -Format "yyyy-MM-dd HH:mm:ss"

# 写日志头部
@"

========================================
  Radar 采集任务 — $Stamp
========================================
"@ | Out-File -Append -Encoding utf8 $LogFile

try {
    python run.py --report 2>&1 | Tee-Object -Append -FilePath $LogFile
    if ($LASTEXITCODE -ne 0) {
        throw "Python 脚本退出码: $LASTEXITCODE"
    }
    Write-Host "采集完成: $Stamp"
} catch {
    $err = "采集异常: $_"
    Write-Host $err
    $err | Out-File -Append -Encoding utf8 $LogFile
    exit 1
}
