@echo off
cd /d "%~dp0"
echo Collecte massive TheCollector. Laisse cette fenetre ouverte, Ctrl+C pour arreter.
start "Videos Roblox" /min cmd /c videos_auto.bat
start "Wikis Roblox" /min cmd /c wikis_auto.bat
python -m roblox_tracker crawl
pause
