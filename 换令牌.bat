@echo off
chcp 65001 >nul
title 更换 WorkBuddy 签到的 GitHub 令牌
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0rotate.ps1"
echo.
pause
