@echo off
cd /d "%~dp0"
echo Bibliotheque videos de devs Roblox : mise a jour des modules...
python -m pip install --upgrade --quiet --disable-pip-version-check yt-dlp youtube-transcript-api
python -m roblox_tracker videos %*
if exist exports\bibliotheque_videos.html start "" exports\bibliotheque_videos.html
pause
