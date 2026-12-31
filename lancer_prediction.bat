@echo off
cd /d "%~dp0"
python -m roblox_tracker predict --json exports\prediction.json
pause
