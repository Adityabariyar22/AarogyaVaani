@echo off
cd /d "%~dp0"
echo Starting ArogyaVaani (Round 1 Prototype)...
echo.
where py >nul 2>nul
if %errorlevel%==0 (
    py -3 app.py --open
) else (
    python app.py --open
)
pause
