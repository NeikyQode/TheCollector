@echo off
chcp 65001 >nul
cd /d "%~dp0.."
set PYTHONIOENCODING=utf-8
echo Etape 2 : installation sur le serveur (5 a 10 min)
python serveur\serveur.py installer
pause
