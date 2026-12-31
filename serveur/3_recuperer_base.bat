@echo off
chcp 65001 >nul
cd /d "%~dp0.."
set PYTHONIOENCODING=utf-8
echo Ramene la base du serveur sur le PC (ferme d abord le tableau de bord du PC)
python serveur\serveur.py recuperer
pause
