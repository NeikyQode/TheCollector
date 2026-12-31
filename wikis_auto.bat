@echo off
cd /d "%~dp0"
python -m roblox_tracker savoir >> data\savoir_log.txt 2>&1
python -m roblox_tracker wikis >> data\wikis_log.txt 2>&1
