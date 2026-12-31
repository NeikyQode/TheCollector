@echo off
chcp 65001 >nul
cd /d "%~dp0.."
set PYTHONIOENCODING=utf-8
echo Envoie le nouveau code au serveur (la base reste)
python serveur\serveur.py maj
pause
