@echo off
setlocal
title HVF Sovereign C2 Auto-Launcher
cd /d "%~dp0"
where ollama >nul 2>nul
if %errorlevel% equ 0 (
    tasklist /fi "imagename eq ollama.exe" | find /i "ollama.exe" >nul
    if errorlevel 1 start /min "" ollama serve
)
if exist "%~dp0mediamtx.exe" (
    tasklist /fi "imagename eq mediamtx.exe" | find /i "mediamtx.exe" >nul
    if errorlevel 1 start /min "" "%~dp0mediamtx.exe"
)
netstat -ano | findstr ":8501 " | findstr "LISTENING" >nul
if errorlevel 1 (
    start /min "" python -m streamlit run "%~dp0ebony_console_GREEN.py" --server.address 127.0.0.1 --server.port 8501 --server.headless true
    timeout /t 3 /nobreak >nul
)
start "" "http://127.0.0.1:8501"
endlocal