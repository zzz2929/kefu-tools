@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"

rem =====================================================================
rem  No hardcoded interpreter or project path.
rem  Interpreter lookup order:
rem    1) KEFU_PYTHON environment variable (full path to python.exe)
rem    2) .venv inside this folder (used as-is when present)
rem    3) the py launcher (py -3)
rem    4) python from PATH
rem  Everything else is relative to this file (%~dp0).
rem =====================================================================

set "VENV_PY=%~dp0.venv\Scripts\python.exe"
set "BASEPY="

if defined KEFU_PYTHON if exist "%KEFU_PYTHON%" set "BASEPY=%KEFU_PYTHON%"

if not defined BASEPY (
  where py >nul 2>nul
  if not errorlevel 1 set "BASEPY=py -3"
)

if not defined BASEPY (
  where python >nul 2>nul
  if not errorlevel 1 set "BASEPY=python"
)

rem ---- virtual environment already there: just run ----
if exist "%VENV_PY%" goto run

rem ---- no virtual environment: create one with the interpreter we found ----
if not defined BASEPY goto nopython

echo [1/2] Creating virtual environment ...
%BASEPY% -m venv .venv
if errorlevel 1 (
  echo Failed to create virtual environment.
  pause
  exit /b 1
)
if not exist "%VENV_PY%" (
  echo Virtual environment created, but python.exe was not found inside it.
  pause
  exit /b 1
)

echo [2/2] Installing dependencies ...
"%VENV_PY%" -m pip install --upgrade pip -q
"%VENV_PY%" -m pip install -r requirements.txt
if errorlevel 1 (
  echo Retry with mirror ...
  "%VENV_PY%" -m pip install -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple
)

:run
echo.
echo  ============================================
echo   Kefu Workbench  ^|  http://127.0.0.1:8765
echo   Keep this window open. Ctrl+C to stop.
echo  ============================================
echo.
if exist "%VENV_PY%" (
  "%VENV_PY%" "%~dp0app.py"
) else (
  %BASEPY% "%~dp0app.py"
)
pause
exit /b 0

:nopython
echo Python 3.10+ not found.
echo Install it from https://www.python.org/downloads/ and tick "Add python.exe to PATH",
echo or point KEFU_PYTHON at the interpreter, for example:
echo    set KEFU_PYTHON=C:\Path\To\Python\python.exe
pause
exit /b 1
