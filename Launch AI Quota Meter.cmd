@echo off
where.exe pythonw.exe >nul 2>nul
if not errorlevel 1 (
    start "" pythonw.exe "%~dp0quota_widget.pyw"
    exit /b
)
where.exe pyw.exe >nul 2>nul
if not errorlevel 1 (
    start "" pyw.exe -3 "%~dp0quota_widget.pyw"
    exit /b
)
if exist "%USERPROFILE%\anaconda3\pythonw.exe" (
    start "" "%USERPROFILE%\anaconda3\pythonw.exe" "%~dp0quota_widget.pyw"
    exit /b
)
echo Python 3.10 or later with Tkinter is required to run AI Quota Meter.
pause
