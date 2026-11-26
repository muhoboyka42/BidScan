@echo off
cd /d "%~dp0"
echo Starting BidScan...
echo Open in your browser: http://127.0.0.1:5000
echo Press Ctrl+C to stop the server.
echo.
"%~dp0.venv\Scripts\python.exe" "%~dp0app.py"
if errorlevel 1 (
    echo.
    echo Startup failed. Press any key to close this window.
    pause >nul
)
