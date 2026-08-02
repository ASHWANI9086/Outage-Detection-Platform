@echo off
echo Starting KSPDB Power Grid Server...

cd backend
start /B python -m uvicorn main:app --reload

echo Waiting for server to boot...
timeout /t 5 /nobreak > nul

echo Injecting a test power fault...
python simulator_inject.py

echo Opening Operator Console...
start http://localhost:8000

echo System is running! Keep this window open. Press Ctrl+C to stop the server.
pause
