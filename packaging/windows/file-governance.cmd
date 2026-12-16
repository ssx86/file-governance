@echo off
setlocal EnableExtensions
cd /d "%~dp0"
if not exist ".venv\Scripts\file-governance.exe" (
  echo 尚未安装。请先运行“安装.cmd”。 1>&2
  exit /b 1
)
".venv\Scripts\file-governance.exe" %*
