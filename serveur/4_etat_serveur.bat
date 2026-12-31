@echo off
chcp 65001 >nul
cd /d "%~dp0.."
set PYTHONIOENCODING=utf-8
echo Etat des taches sur le serveur
python serveur\serveur.py etat
pause
