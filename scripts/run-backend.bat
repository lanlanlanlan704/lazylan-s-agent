@echo off
chcp 65001 >nul
cd /d "%~dp0.."

set "PY="
if exist "backend\.venv\Scripts\python.exe" set "PY=backend\.venv\Scripts\python.exe"
if not defined PY if exist "backend\.venv-bike\Scripts\python.exe" set "PY=backend\.venv-bike\Scripts\python.exe"
if not defined PY if exist "..\_iotcheck\.venv\Scripts\python.exe" set "PY=..\_iotcheck\.venv\Scripts\python.exe"
if not defined PY where python >nul 2>nul && set "PY=python"
if not defined PY (
  echo [错误] 没找到 Python，请先装 Python 3.11+ 或建好虚拟环境
  pause
  exit /b 1
)
for %%I in ("%PY%") do set "PYABS=%%~fI"

echo 使用 Python: %PYABS%
echo 后端地址:   http://127.0.0.1:8000
echo.
cd backend
"%PYABS%" -m uvicorn app.main:app --reload --port 8000
echo.
echo [后端已退出] 上面是报错信息，按任意键关闭
pause
