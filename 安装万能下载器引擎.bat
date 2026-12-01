@echo off
chcp 65001 >nul
title 万能下载器引擎安装
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0setup-universal-downloader.ps1"
pause
