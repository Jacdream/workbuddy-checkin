<#
.SYNOPSIS
    注册 / 卸载 "WorkBuddy 自动签到" 的计划任务（方案一：本机开机自动领取）

.DESCRIPTION
    会创建两个任务：
      1) WorkBuddy签到-登录时   登录 Windows 后 1 分钟执行一次
      2) WorkBuddy签到-每日     每天 09:30 执行（错过时间会自动补跑，失败重试 3 次）

.PARAMETER Uninstall
    删除上面两个任务

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\install_tasks.ps1
    powershell -ExecutionPolicy Bypass -File .\install_tasks.ps1 -Uninstall
#>
param(
    [switch]$Uninstall,
    [string]$Python = ""
)

$ErrorActionPreference = 'Stop'
$taskNames = @('WorkBuddy签到-登录时', 'WorkBuddy签到-每日')

if ($Uninstall) {
    foreach ($n in $taskNames) {
        if (Get-ScheduledTask -TaskName $n -ErrorAction SilentlyContinue) {
            Unregister-ScheduledTask -TaskName $n -Confirm:$false
            Write-Host "已删除任务: $n" -ForegroundColor Yellow
        }
    }
    return
}

$script = Join-Path $PSScriptRoot 'run_all.py'
if (-not (Test-Path $script)) { throw "找不到脚本: $script" }

# 自动探测 pythonw.exe：WorkBuddy 升级可能改变 Python 版本目录，不能写死路径
if (-not $Python) {
    $verRoot = Join-Path $env:USERPROFILE '.workbuddy\binaries\python\versions'
    if (Test-Path $verRoot) {
        $dirs = Get-ChildItem $verRoot -Directory -ErrorAction SilentlyContinue |
                Sort-Object { try { [version]$_.Name } catch { [version]'0.0' } } -Descending
        foreach ($d in $dirs) {
            $cand = Join-Path $d.FullName 'pythonw.exe'
            if (Test-Path $cand) { $Python = $cand; break }
        }
    }
}
if (-not $Python) {
    $cmd = Get-Command pythonw.exe -ErrorAction SilentlyContinue
    if ($cmd) { $Python = $cmd.Source }
}
if (-not $Python -or -not (Test-Path $Python)) {
    $cmd = Get-Command python.exe -ErrorAction SilentlyContinue
    if ($cmd) { $Python = $cmd.Source }
}
if (-not $Python -or -not (Test-Path $Python)) { throw "找不到 pythonw.exe，请用 -Python 参数手动指定" }
Write-Host "使用解释器: $Python" -ForegroundColor DarkGray

$action = New-ScheduledTaskAction -Execute $Python `
    -Argument "`"$script`"" -WorkingDirectory $PSScriptRoot

$settings = New-ScheduledTaskSettingsSet `
    -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -StartWhenAvailable `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 30) `
    -MultipleInstances IgnoreNew

# 1) 登录时触发
$tLogon = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$tLogon.Delay = 'PT1M'
Register-ScheduledTask -TaskName 'WorkBuddy签到-登录时' -Action $action -Trigger $tLogon `
    -Settings $settings -Description '登录后自动领取 WorkBuddy 每日积分' -Force | Out-Null
Write-Host "已创建: WorkBuddy签到-登录时（登录后 1 分钟）" -ForegroundColor Green

# 2) 每日 09:30 触发
$tDaily = New-ScheduledTaskTrigger -Daily -At '09:30'
Register-ScheduledTask -TaskName 'WorkBuddy签到-每日' -Action $action -Trigger $tDaily `
    -Settings $settings -Description '每天 09:30 自动领取 WorkBuddy 每日积分' -Force | Out-Null
Write-Host "已创建: WorkBuddy签到-每日（每天 09:30，错过会自动补跑）" -ForegroundColor Green

Write-Host ''
Write-Host '现在可以立即测试一次：' -ForegroundColor Cyan
Write-Host "  Start-ScheduledTask -TaskName 'WorkBuddy签到-每日'"
Write-Host "  然后看日志: $env:LOCALAPPDATA\wbcheckin\checkin.log"
