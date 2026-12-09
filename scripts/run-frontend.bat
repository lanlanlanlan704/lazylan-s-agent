@echo off
chcp 65001 >nul
cd /d "%~dp0..\frontend"

echo 前端地址: http://127.0.0.1:5173
echo.
call npm run dev -- --host 127.0.0.1
echo.
echo [前端已退出] 上面是报错信息，按任意键关闭
pause
