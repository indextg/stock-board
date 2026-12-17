@echo off
chcp 65001 >nul
title 自选股量化看板 [127.0.0.1:8000]
cd /d "%~dp0"

where python >nul 2>nul
if errorlevel 1 goto :no_python

set "KILLED=0"
for /f "tokens=2,4,5" %%a in ('netstat -ano -p tcp') do (
    if /i "%%b"=="LISTENING" (
        if "%%a"=="127.0.0.1:8000" call :kill_old %%c
        if "%%a"=="0.0.0.0:8000" call :kill_old %%c
        if "%%a"=="[::1]:8000" call :kill_old %%c
        if "%%a"=="[::]:8000" call :kill_old %%c
    )
)
if "%KILLED%"=="1" ping 127.0.0.1 -n 2 >nul

python start.py
if errorlevel 1 goto :after_exit
exit /b 0

:after_exit
ping 127.0.0.1 -n 3 >nul
for /f "tokens=2,4" %%a in ('netstat -ano -p tcp') do (
    if /i "%%b"=="LISTENING" (
        if "%%a"=="127.0.0.1:8000" exit /b 0
        if "%%a"=="0.0.0.0:8000" exit /b 0
    )
)
echo.
echo 服务已退出，若启动报错请查看上方提示信息。
pause
exit /b 1

:kill_old
if "%~1"=="" goto :eof
if "%~1"=="0" goto :eof
echo 检测到旧服务正在运行 (PID: %~1)，正在自动关闭并重启...
taskkill /F /T /PID %~1 >nul 2>nul
set "KILLED=1"
goto :eof

:no_python
echo.
echo 启动失败，请确认已安装 Python 并加入 PATH。
pause
exit /b 1
