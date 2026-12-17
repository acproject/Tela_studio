@echo off
chcp 65001 >nul
set PYTHONUTF8=1
set PYTHONIOENCODING=utf-8
cd /d "%~dp0"
title Tela Studio v0.5.3
echo [Tela Studio v0.5.3] 原作者 Shawll (panxxpan) 永久免费开源：https://github.com/panxxpan/Tela-H3-Studio
echo [防骗提醒] 严禁任何付费倒卖整合包！如花钱购买请立即向平台申请【仅退款】！
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0studio\bootstrap.ps1"
if errorlevel 1 (
    echo.
    pause
)
