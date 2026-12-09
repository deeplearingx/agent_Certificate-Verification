@echo off
chcp 65001 >nul
setlocal
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0install.ps1" %*
set "EXIT_CODE=%ERRORLEVEL%"
if %EXIT_CODE% NEQ 0 (
    echo.
    echo [ERROR] Installation finished with exit code %EXIT_CODE%.
) else (
    echo.
    echo [OK] Installation complete. You can now double-click start.bat to launch the system.
)
pause
exit /b %EXIT_CODE%
