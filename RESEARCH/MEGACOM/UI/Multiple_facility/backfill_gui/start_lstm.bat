@echo off
cd /d "%~dp0"
python lstm_batch.py %*
exit /b %errorlevel%
