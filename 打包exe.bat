@echo off
chcp 65001 >nul
title 打包自选股为单文件 exe
cd /d "%~dp0"

where pyinstaller >nul 2>nul
if errorlevel 1 (
    echo [1/3] 首次打包，正在安装 PyInstaller...
    python -m pip install --user pyinstaller
    if errorlevel 1 goto :fail
)

echo [2/3] 正在打包为单文件 exe...
python -m PyInstaller --noconfirm --clean --onefile --name 自选股 --icon icon.ico ^
  --exclude-module akshare --exclude-module pandas --exclude-module numpy ^
  --add-data "index.html;." --add-data "echarts.min.js;." start.py
if errorlevel 1 goto :fail

echo.
echo [3/3] 打包完成！
echo 输出文件：%~dp0dist\自选股.exe
echo 把 自选股.exe 单独发给别人，双击即可运行（无需安装 Python）。
echo.
pause
exit /b 0

:fail
echo.
echo 打包失败，请检查上方错误信息。
pause
exit /b 1
