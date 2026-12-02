@echo off
chcp 65001 >nul
cd /d "%~dp0"
title 打包 exe

where python >nul 2>nul
if errorlevel 1 (
    echo [错误] 没有找到 Python
    pause
    exit /b
)

echo 1/3 安装依赖 ...
python -m pip install psutil pyinstaller -i https://pypi.tuna.tsinghua.edu.cn/simple

echo 2/3 打包中（约 1-3 分钟）...
python -m PyInstaller --noconfirm --clean -F -w -n DeepSeekHarnessMonitor app.py --hidden-import psutil

if not exist "dist\config.json" copy /y "config.json" "dist\config.json" >nul
if not exist "dist\使用说明.txt" copy /y "使用说明.txt" "dist\使用说明.txt" >nul 2>nul

echo 3/3 完成！exe 文件在 dist\DeepSeekHarnessMonitor.exe
echo 注意：config.json 必须和 exe 放在同一目录。
pause
