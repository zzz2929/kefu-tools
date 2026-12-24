@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"

rem =====================================================================
rem  No hardcoded interpreter or project path.
rem  Interpreter lookup order:
rem    1) KEFU_PYTHON environment variable (full path to python.exe)
rem    2) .venv inside this folder (used as-is when present)
rem    3) py -3.12 / 3.11 / 3.10, then py -3 (newest), then python from PATH
rem  Dependencies are split in two files:
rem    requirements.txt      core (must install)
rem    requirements-ocr.txt  offline OCR (optional, needs Python 3.10-3.12)
rem  .venv\.deps-ok records that the core deps are installed, so a half-made
rem  environment (venv created but install failed) is repaired on the next run.
rem =====================================================================

set "VENV_PY=%~dp0.venv\Scripts\python.exe"
set "DEPS_OK=%~dp0.venv\.deps-ok"
set "BASEPY="

if defined KEFU_PYTHON if exist "%KEFU_PYTHON%" set "BASEPY=%KEFU_PYTHON%"

rem ---- prefer a Python that still has OCR wheels, newest first ----
if not defined BASEPY (
  for %%v in (3.12 3.11 3.10) do (
    if not defined BASEPY (
      py -%%v -c "import sys" >nul 2>nul
      if not errorlevel 1 set "BASEPY=py -%%v"
    )
  )
)

if not defined BASEPY (
  where py >nul 2>nul
  if not errorlevel 1 set "BASEPY=py -3"
)

if not defined BASEPY (
  where python >nul 2>nul
  if not errorlevel 1 set "BASEPY=python"
)

if defined BASEPY (
  %BASEPY% -c "import sys;print('[python] ' + sys.version.split()[0] + '  ' + sys.executable)" 2>nul
)

rem ---- existing .venv: run it, unless core deps were never installed ----
if exist "%VENV_PY%" if exist "%DEPS_OK%" goto run

if not exist "%VENV_PY%" goto mkVenv

set "VENV_VER="
"%VENV_PY%" -c "import sys;print(sys.version_info[0]*100+sys.version_info[1])" > "%TEMP%\kefu_pyver.txt" 2>nul
set /p VENV_VER=<"%TEMP%\kefu_pyver.txt"
del "%TEMP%\kefu_pyver.txt" >nul 2>nul
if not defined VENV_VER goto deps
if "%VENV_VER%"=="" goto deps
if %VENV_VER% LSS 313 goto deps
echo  [note] .venv uses a newer Python ^(3.%VENV_VER:~1%^): OCR wheels stop at 3.12.
echo         Everything else works. To get poster OCR, install Python 3.12,
echo         delete the .venv folder and run start.bat again.
goto deps

:mkVenv
rem ---- no virtual environment: create one ----
if not defined BASEPY goto nopython
echo [1/3] Creating virtual environment ...
%BASEPY% -m venv .venv
if errorlevel 1 goto venvfail
if not exist "%VENV_PY%" goto venvfail

:deps

echo [2/3] Installing core dependencies ...
"%VENV_PY%" -m pip install --upgrade pip -q --disable-pip-version-check
call :pip_try "-r requirements.txt"
if errorlevel 1 goto depfail

echo [3/3] Installing OCR extras (optional) ...
call :pip_try "-r requirements-ocr.txt"
if errorlevel 1 (
  echo  [note] OCR extras were not installed. Only poster OCR is affected.
) else (
  echo  [ok] OCR ready.
)

> "%DEPS_OK%" echo ok

:run
if not exist "%VENV_PY%" goto launch_plain
"%VENV_PY%" -c "import fastapi, uvicorn, openpyxl" >nul 2>nul
if errorlevel 1 goto depfail
"%VENV_PY%" -c "import rapidocr_onnxruntime, cv2, numpy" >nul 2>nul
if errorlevel 1 echo  [note] Poster OCR unavailable ^(missing OCR components^); other pages are fine.

echo.
echo  ============================================
echo   Kefu Workbench  ^|  http://127.0.0.1:8765
echo   Keep this window open. Ctrl+C to stop.
echo  ============================================
echo.
"%VENV_PY%" "%~dp0app.py"
pause
exit /b 0

:launch_plain
echo  ============================================
echo   Kefu Workbench  ^|  http://127.0.0.1:8765
echo   Keep this window open. Ctrl+C to stop.
echo  ============================================
echo.
%BASEPY% "%~dp0app.py"
pause
exit /b 0

rem --------------------------------------------------------------- helpers
:pip_try
set "PIP_ARGS=%~1"
"%VENV_PY%" -m pip install %PIP_ARGS% --disable-pip-version-check
if not errorlevel 1 exit /b 0
echo   - default index failed, trying Tsinghua mirror ...
"%VENV_PY%" -m pip install %PIP_ARGS% -i https://pypi.tuna.tsinghua.edu.cn/simple --disable-pip-version-check
if not errorlevel 1 exit /b 0
echo   - trying Aliyun mirror ...
"%VENV_PY%" -m pip install %PIP_ARGS% -i https://mirrors.aliyun.com/pypi/simple --disable-pip-version-check
if not errorlevel 1 exit /b 0
exit /b 1

:depfail
echo.
echo Dependencies could not be installed (fastapi / uvicorn / openpyxl missing).
echo Try once by hand, then run start.bat again:
echo    "%VENV_PY%" -m pip install -r requirements.txt
echo    "%VENV_PY%" -m pip install -r requirements.txt -i https://mirrors.aliyun.com/pypi/simple
echo If it still fails, delete the .venv folder and run start.bat again.
pause
exit /b 1

:venvfail
echo Failed to create the virtual environment.
echo Point KEFU_PYTHON at a working python.exe, for example:
echo    set KEFU_PYTHON=C:\Path\To\Python\python.exe
pause
exit /b 1

:nopython
echo Python 3.10+ not found.
echo Install it from https://www.python.org/downloads/ and tick "Add python.exe to PATH",
echo or point KEFU_PYTHON at the interpreter, for example:
echo    set KEFU_PYTHON=C:\Path\To\Python\python.exe
pause
exit /b 1
