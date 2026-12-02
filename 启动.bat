@echo off
chcp 65001 >nul
cd /d "%~dp0"
title DeepSeek Harness 状态监测器

set "PY="
python -c "import tkinter;tkinter.Tcl()" >nul 2>nul && set "PY=python"
if not defined PY ( py -3.13 -c "import tkinter;tkinter.Tcl()" >nul 2>nul && set "PY=py -3.13" )
if not defined PY ( py -3 -c "import tkinter;tkinter.Tcl()" >nul 2>nul && set "PY=py -3" )
if not defined PY ( py -c "import tkinter;tkinter.Tcl()" >nul 2>nul && set "PY=py" )
if not defined PY ( if exist "%LOCALAPPDATA%\Programs\Python\Python313\python.exe" set "PY=%LOCALAPPDATA%\Programs\Python\Python313\python.exe" )
if not defined PY ( if exist "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" set "PY=%LOCALAPPDATA%\Programs\Python\Python312\python.exe" )
if not defined PY ( if exist "%LOCALAPPDATA%\Programs\Python\Python311\python.exe" set "PY=%LOCALAPPDATA%\Programs\Python\Python311\python.exe" )
if not defined PY ( if exist "C:\Python313\python.exe" set "PY=C:\Python313\python.exe" )

if not defined PY (
    echo [ERROR] No usable Python 3.10+ found. Install from https://www.python.org/downloads/
    pause
    exit /b 1
)
echo Interpreter: %PY%

%PY% -c "import psutil" >nul 2>nul
if errorlevel 1 (
    echo Installing psutil ...
    %PY% -m pip install psutil
)

start "" %PY% app.py
