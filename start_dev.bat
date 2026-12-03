@echo off
setlocal DisableDelayedExpansion
pushd "%~dp0" || exit /b 1
set "MARVIN_PY=.venv\Scripts\python.exe"
if not exist "%MARVIN_PY%" goto setup
set "PYTHONPATH=%CD%\src"
set "PYTHONNOUSERSITE=1"
set "MARVIN_DEV_CHECKOUT=%CD%"
"%MARVIN_PY%" -c "import sys, struct; assert sys.version_info[:2]==(3,12) and struct.calcsize('P')==8; import marvin.runtime, socksio, win32job, win32security, win32crypt"
if errorlevel 1 goto setup
"%MARVIN_PY%" -m marvin --dev %*
set "MARVIN_EXIT=%errorlevel%"
if not "%MARVIN_EXIT%"=="0" goto failed
popd
exit /b 0
:setup
echo Install Python 3.12 x64 and uv, then run this command in the Marvin checkout:
echo     uv sync --locked --python 3.12
set "MARVIN_EXIT=1"
:failed
echo Marvin exited with code %MARVIN_EXIT%.
if not defined MARVIN_NO_PAUSE pause
popd
exit /b %MARVIN_EXIT%
