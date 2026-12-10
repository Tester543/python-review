@echo off
setlocal
cd /d "%~dp0"

if exist ".venv\Scripts\python.exe" goto dependencies
where py >nul 2>&1
if not errorlevel 1 py -3.12 -m venv .venv
if exist ".venv\Scripts\python.exe" goto dependencies
where py >nul 2>&1
if not errorlevel 1 py -3 -m venv .venv
if exist ".venv\Scripts\python.exe" goto dependencies
where python >nul 2>&1
if not errorlevel 1 python -m venv .venv
if exist ".venv\Scripts\python.exe" goto dependencies
if exist "%USERPROFILE%\anaconda3\python.exe" "%USERPROFILE%\anaconda3\python.exe" -m venv .venv
if exist ".venv\Scripts\python.exe" goto dependencies
if exist "%LOCALAPPDATA%\QwenReview\venv\Scripts\python.exe" "%LOCALAPPDATA%\QwenReview\venv\Scripts\python.exe" -m venv .venv
if not exist ".venv\Scripts\python.exe" goto failure

:dependencies
".venv\Scripts\python.exe" -m pip --version >nul 2>&1
if errorlevel 1 ".venv\Scripts\python.exe" -m ensurepip
if errorlevel 1 goto failure
rem Skip reinstalling packages when the saved requirements match.
fc /b requirements.txt ".venv\requirements-installed.txt" >nul 2>&1
if not errorlevel 1 goto serve
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 goto failure
copy /y requirements.txt ".venv\requirements-installed.txt" >nul

:serve
echo Open http://127.0.0.1:8000
".venv\Scripts\python.exe" -m uvicorn backend.main:app --host 127.0.0.1 --port 8000 --workers 1
if errorlevel 1 goto failure
exit /b 0

:failure
echo Setup or server startup failed. See the output above and GUIDE.md.
exit /b 1
