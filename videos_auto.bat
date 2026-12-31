@echo off
rem Lancement automatique (sans pause) : planificateur Windows + lancer_collecte.bat
cd /d "%~dp0"
python -m pip install --upgrade --quiet --disable-pip-version-check yt-dlp youtube-transcript-api
python -m roblox_tracker videos >> data\videos_log.txt 2>&1
