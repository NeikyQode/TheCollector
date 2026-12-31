@echo off
cd /d "%~dp0"
echo Captures EN JEU (vraie DA) : chaque jeu s'ouvre dans Roblox, 3 captures, puis se ferme (~75 s par jeu).
echo Utilise un COMPTE SECONDAIRE connecte dans l'appli Roblox. N'utilise pas le PC pendant ce temps. Ctrl+C pour arreter.
echo Les jeux retires ou reserves a un age plus eleve que ton compte sont sautes automatiquement.
echo.
set /p AGE="Age verifie du compte Roblox (13, 16 ou 18, Entree = 13) : "
if "%AGE%"=="" set AGE=13
set /p THEME="Theme (Entree = tous les themes) : "
if "%THEME%"=="" (python -m roblox_tracker captures --age %AGE%) else (python -m roblox_tracker captures --age %AGE% --theme "%THEME%" --n 20)
pause
