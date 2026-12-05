@echo off
setlocal
cd /d "%~dp0\.."

if exist "dist\PracticeVisionWeb\PracticeVisionWeb.exe" (
    start "" "dist\PracticeVisionWeb\PracticeVisionWeb.exe" %*
    exit /b 0
)

if exist ".venv-clean\Scripts\python.exe" (
    ".venv-clean\Scripts\python.exe" scripts\launch_web_app.py %*
    exit /b %ERRORLEVEL%
)

python scripts\launch_web_app.py %*
