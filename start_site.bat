@echo off
cd /d "%~dp0"
echo Запуск «Сметы под лупой»...
echo Откройте в браузере: http://127.0.0.1:5000
echo Для остановки нажмите Ctrl+C
echo.
"%~dp0.venv\Scripts\python.exe" "%~dp0app.py"
if errorlevel 1 (
    echo.
    echo Ошибка запуска. Нажмите любую клавишу, чтобы закрыть.
    pause >nul
)
