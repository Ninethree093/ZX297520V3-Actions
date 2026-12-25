@echo off
setlocal
title UZ901 / ZX297520V3 一键救砖工具
set "TOOL=%~dp0UZ901救砖工具\zx_rescue.py"
if not exist "%TOOL%" set "TOOL=%~dp0zx_rescue.py"
if not exist "%TOOL%" (
    echo.
    echo [x] 找不到 zx_rescue.py
    echo     请确认 "UZ901救砖工具" 文件夹和本文件在同一个目录（默认都在桌面）。
    echo.
    pause
    exit /b 1
)

set "PY="
set "PYARGS="
py -3 -c "import sys; sys.exit(0 if sys.version_info >= (3, 8) else 1)" >nul 2>nul
if not errorlevel 1 (
    set "PY=py"
    set "PYARGS=-3"
)
if not defined PY (
    python -c "import sys; sys.exit(0 if sys.version_info >= (3, 8) else 1)" >nul 2>nul
    if not errorlevel 1 set "PY=python"
)
if not defined PY (
    python3 -c "import sys; sys.exit(0 if sys.version_info >= (3, 8) else 1)" >nul 2>nul
    if not errorlevel 1 set "PY=python3"
)
if not defined PY (
    for /d %%D in ("%LOCALAPPDATA%\Programs\Python\Python3*") do (
        if not defined PY if exist "%%~D\python.exe" set "PY=%%~D\python.exe"
    )
)
if not defined PY (
    for /d %%D in ("%ProgramFiles%\Python3*") do (
        if not defined PY if exist "%%~D\python.exe" set "PY=%%~D\python.exe"
    )
)
if not defined PY (
    if exist "%USERPROFILE%\.workbuddy-ai\binaries\python\versions\current\python.exe" set "PY=%USERPROFILE%\.workbuddy-ai\binaries\python\versions\current\python.exe"
)
if not defined PY (
    for /d %%D in ("%USERPROFILE%\.workbuddy-ai\binaries\python\versions\3*") do (
        if not defined PY if exist "%%~D\python.exe" set "PY=%%~D\python.exe"
    )
)
if not defined PY (
    echo.
    echo [x] 没有找到 Python 3.8 及以上版本。
    echo     请安装 Python（安装时勾选 "Add python.exe to PATH"）后再双击本脚本：
    echo     https://www.python.org/downloads/windows/
    echo     装好后不需要再安装任何其它组件，直接重新双击本脚本即可。
    echo.
    pause
    exit /b 1
)

echo 使用 Python: %PY% %PYARGS%
"%PY%" %PYARGS% -B "%TOOL%" menu %*
set "RC=%ERRORLEVEL%"
echo.
if not "%RC%"=="0" echo 程序退出码: %RC%
pause
exit /b %RC%
