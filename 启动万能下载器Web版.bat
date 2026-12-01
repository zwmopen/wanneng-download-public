@echo off
chcp 65001 >nul
title universal-downloader V2 Web
cd /d "%~dp0"
set "MATERIAL_HUB_CONFIG=%~dp0config\config.json"
echo.
echo   Starting universal-downloader V2 Web...
echo   Browser URL: http://127.0.0.1:5678
echo   Close this window to stop the service.
echo.
python -m universal_downloader.web.app
pause
