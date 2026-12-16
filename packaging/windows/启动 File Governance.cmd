@echo off
setlocal EnableExtensions
chcp 65001 >nul
title File Governance
cd /d "%~dp0"
if not exist ".venv\Scripts\file-governance.exe" (
  echo 尚未安装。请先双击“安装.cmd”。
  pause
  exit /b 1
)
echo 正在启动 File Governance，浏览器会自动打开。
echo 使用期间请保留本窗口；按 Ctrl+C 可停止。
".venv\Scripts\file-governance.exe" ui
if errorlevel 1 (
  echo.
  echo 工具已停止。若刚才是主动按 Ctrl+C，可以直接关闭本窗口。
  pause
)
