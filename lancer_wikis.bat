@echo off
cd /d "%~dp0"
echo Lecture des wikis de joueurs (texte, tableaux, images d interface). Lent expres : 1 requete par seconde.
python -m roblox_tracker wikis %*
pause
