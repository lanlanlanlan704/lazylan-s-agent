@echo off
chcp 65001 >nul
if not exist "%~dp0..\output\memory-summary-demo\index.html" (
  echo 请先运行 scripts/prepare_memory_summary_demo.py 准备演示。
  pause
  exit /b 1
)
start "" msedge "%~dp0..\output\memory-summary-demo\index.html"
