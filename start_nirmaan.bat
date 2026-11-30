@echo off
title Project Nirmaan - Platform Launcher
echo ==============================================================
echo           PROJECT NIRMAAN - STARTING APPLICATION
echo ==============================================================
echo.

cd /d "%~dp0"
set "GOOGLE_APPLICATION_CREDENTIALS=%~dp0backend\service-account.json"

echo [1/3] Starting FastAPI Python Backend (port 8000)...
start "Nirmaan Backend Server" cmd /k "python backend/run.py"

echo [2/3] Starting React Vite Frontend (port 5173)...
start "Nirmaan Frontend Server" cmd /k "cd frontend && npm run dev"

echo [3/3] Waiting for servers to initialize...
timeout /t 3 /nobreak >nul

echo Opening Nirmaan in your browser...
start "" "http://localhost:5173/"

echo.
echo ==============================================================
echo Nirmaan is up and running!
echo Frontend URL: http://localhost:5173/
echo Backend API:  http://127.0.0.1:8000/
echo.
echo Authentication Provider: Firebase Authentication
echo Configure Firebase credentials in frontend/.env and backend/.env
echo Seed users with: python backend/setup_firebase_users.py
echo Supported Roles: Child, Teacher, Therapist, Parent, Administrator
echo ==============================================================
echo.
pause
