@echo off
setlocal EnableExtensions
chcp 65001 >nul
title File Governance 安装
cd /d "%~dp0"

echo ========================================
echo   File Governance 离线安装
echo   适用：Windows 64 位 + Python 3.12 64 位
echo ========================================
echo.

if exist ".venv\Scripts\file-governance.exe" (
  echo 已经安装，无需重复安装。
  echo 请双击“启动 File Governance.cmd”开始使用。
  pause
  exit /b 0
)

set "FG_PYTHON="
where py >nul 2>nul
if not errorlevel 1 (
  py -3.12 -c "import sys; assert sys.version_info[:2] == (3, 12) and sys.maxsize > 2**32" >nul 2>nul
  if not errorlevel 1 set "FG_PYTHON=py -3.12"
)

if not defined FG_PYTHON (
  where python >nul 2>nul
  if not errorlevel 1 (
    python -c "import sys; assert sys.version_info[:2] == (3, 12) and sys.maxsize > 2**32" >nul 2>nul
    if not errorlevel 1 set "FG_PYTHON=python"
  )
)

if not defined FG_PYTHON (
  echo 没有找到 64 位 Python 3.12。
  echo 请先安装 64 位 Python 3.12，然后重新运行本文件。
  echo 安装不会修改你的个人文件。
  pause
  exit /b 1
)

echo 正在创建独立运行环境……
%FG_PYTHON% -m venv ".venv"
if errorlevel 1 goto :failed

echo 正在离线安装工具和全部组件……
".venv\Scripts\python.exe" -m pip install --no-index --find-links="%~dp0packages" "%~dp0packages\file_governance-0.2.0-py3-none-any.whl"
if errorlevel 1 goto :failed

".venv\Scripts\file-governance.exe" version >nul
if errorlevel 1 goto :failed

echo.
echo 安装完成。
echo 以后双击“启动 File Governance.cmd”即可使用。
echo 你的文件不会因安装而被扫描、移动或删除。
pause
exit /b 0

:failed
echo.
echo 安装未完成。请保留本窗口中的错误信息，确认安装目录可写后重试。
pause
exit /b 1
