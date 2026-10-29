<#
.SYNOPSIS
    安全换令牌：粘贴时不回显、不写入命令历史、不留在屏幕或对话里。
.DESCRIPTION
    提示你粘贴新令牌 → 立即加密保存 + 刷新 Secret → 提示删旧令牌。
.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\rotate.ps1
#>
$ErrorActionPreference = 'Stop'
$here = Split-Path -Parent $MyInvocation.MyCommand.Path

# 自动找 Python：优先 WorkBuddy 自带的最高版本
$py = $null
$verRoot = Join-Path $env:USERPROFILE '.workbuddy\binaries\python\versions'
if (Test-Path $verRoot) {
    $dirs = Get-ChildItem $verRoot -Directory | Sort-Object { try { [version]$_.Name } catch { [version]'0.0' } } -Descending
    foreach ($d in $dirs) {
        $cand = Join-Path $d.FullName 'python.exe'
        if (Test-Path $cand) { $py = $cand; break }
    }
}
if (-not $py) {
    $cmd = Get-Command python.exe -ErrorAction SilentlyContinue
    if ($cmd) { $py = $cmd.Source }
}
if (-not $py) { throw '找不到 python.exe，请手动指定' }

Write-Host ''
Write-Host '=== 更换 GitHub 令牌 ===' -ForegroundColor Cyan
Write-Host '请粘贴新的令牌（ghp_ 开头），粘贴时屏幕不会显示内容，粘贴完按回车：'
$secure = Read-Host -AsSecureString
$bstr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure)
try {
    $token = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($bstr)
} finally {
    [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr)
}

$token = $token.Trim()
if ($token.Length -lt 20) {
    Write-Host '令牌太短，可能没粘贴上，已取消。' -ForegroundColor Red
    exit 1
}

Write-Host ''
$env:WB_NEW_PAT = $token
try {
    & $py (Join-Path $here 'rotate_token.py') --pat $env:WB_NEW_PAT
} finally {
    Remove-Item Env:\WB_NEW_PAT -ErrorAction SilentlyContinue
    $token = $null
}
Write-Host ''
Write-Host '完成。如果上面全是 ✅，就可以去 https://github.com/settings/tokens 删掉旧令牌了。' -ForegroundColor Green
