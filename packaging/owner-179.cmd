@echo off
setlocal
if not defined LOCALAPPDATA goto refused
if exist "%LOCALAPPDATA%\MarvinApp" goto refused
if exist "%LOCALAPPDATA%\Marvin" goto refused
if not exist "%~dp0feed\v0.1.2\marvin-update.json.sig" goto refused
if not exist "%~dp0Setup.exe" goto refused
echo Marvin PR 179 - TEST UPDATE - isolated Windows VM only.
if /i not "%GITHUB_ACTIONS%"=="true" (
    choice /m "Install in this clean disposable VM"
    if errorlevel 2 exit /b 1
    if not errorlevel 1 exit /b 1
)
set "MARVIN_QA_RELEASES=%~dp0feed"
set "MARVIN_QA_EVIDENCE=%~dp0evidence"
if not exist "%MARVIN_QA_EVIDENCE%" mkdir "%MARVIN_QA_EVIDENCE%"
start "" /wait "%~dp0Setup.exe" --silent
if errorlevel 1 goto failed
if not exist "%LOCALAPPDATA%\MarvinApp\current\Marvin.exe" goto failed
start "" "%LOCALAPPDATA%\MarvinApp\current\Marvin.exe"
exit /b 0
:refused
echo Stop. Use a fresh VM with no existing Marvin installation or data. Extract the entire ZIP.
goto stop
:failed
echo Setup failed. Do not run again over an existing installation.
:stop
if /i not "%GITHUB_ACTIONS%"=="true" pause
exit /b 1
