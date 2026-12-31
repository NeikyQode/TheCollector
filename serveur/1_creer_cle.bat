@echo off
chcp 65001 >nul
cd /d "%~dp0.."
set PYTHONIOENCODING=utf-8
echo Etape 1 : cle SSH (une seule fois)
python serveur\serveur.py cle
pause
