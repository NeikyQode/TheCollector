@echo off
cd /d "%~dp0"
set PYTHONIOENCODING=utf-8
echo Captures de NUIT : tous les themes (environ 300 a 400 jeux, 5 a 7 h). Laisse le PC allume, ecran actif.
echo Compte SECONDAIRE 16+ conseille. Ctrl+C pour arreter.
python -m roblox_tracker captures --age 16 --tout --n 20
pause
