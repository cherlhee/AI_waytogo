@echo off
setlocal
cd /d "%~dp0"
call conda activate megacom
if errorlevel 1 goto failed
set "MODE=cf"
if not "%~1"=="" set "MODE=%~1"
python -u batch_train_cf.py --dataset "%~dp0dataset" --start-date 2025-12-01 --end-date 2026-12-04 --mode "%MODE%"
set "RC=%ERRORLEVEL%"
echo Batch exit code: %RC%
pause
exit /b %RC%
:failed
echo Cannot activate megacom. Run from Anaconda Prompt.
pause
exit /b 1
