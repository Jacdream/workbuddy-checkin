<#
.SYNOPSIS
    弹一个 Windows 系统通知（Toast），用于签到异常时提醒。
.PARAMETER Title
    通知标题
.PARAMETER Message
    通知正文
.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\notify.ps1 -Title "签到失败" -Message "详情见日志"
#>
param(
    [string]$Title = "WorkBuddy 签到",
    [string]$Message = ""
)

$ErrorActionPreference = 'SilentlyContinue'

try {
    [Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] | Out-Null
    [Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] | Out-Null

    $template = [Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent(
        [Windows.UI.Notifications.ToastTemplateType]::ToastText02)

    $texts = $template.GetElementsByTagName("text")
    $texts.Item(0).AppendChild($template.CreateTextNode($Title)) | Out-Null
    $texts.Item(1).AppendChild($template.CreateTextNode($Message)) | Out-Null

    $toast = [Windows.UI.Notifications.ToastNotification]::new($template)
    $notifier = [Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier("WorkBuddy签到")
    $notifier.Show($toast)
    exit 0
}
catch {
    # 系统通知不可用时的兜底：用气泡提示
    try {
        Add-Type -AssemblyName System.Windows.Forms
        $balloon = New-Object System.Windows.Forms.NotifyIcon
        $balloon.Icon = [System.Drawing.SystemIcons]::Warning
        $balloon.BalloonTipTitle = $Title
        $balloon.BalloonTipText = $Message
        $balloon.Visible = $true
        $balloon.ShowBalloonTip(10000)
        Start-Sleep -Seconds 3
        $balloon.Dispose()
        exit 0
    }
    catch {
        Write-Output "通知发送失败: $($_.Exception.Message)"
        exit 1
    }
}
