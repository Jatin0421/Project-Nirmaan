@echo off
title Stop Nirmaan Servers
echo ========================================================
echo         STOPPING PROJECT NIRMAAN SERVERS
echo ========================================================
echo.

echo Stopping backend on port 8000...
for /f "tokens=5" %%a in ('netstat -aon ^| findstr :8000 ^| findstr LISTENING') do (
    taskkill /f /pid %%a 2>nul
)

echo Stopping frontend on port 5173...
for /f "tokens=5" %%a in ('netstat -aon ^| findstr :5173 ^| findstr LISTENING') do (
    taskkill /f /pid %%a 2>nul
)

echo.
echo Both servers have been stopped successfully.
pause
