@echo off
chcp 65001 >nul
set "DEST=%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\TheCollector_relais.bat"
(echo @echo off& echo start "TheCollector relais" /min cmd /c "%~dp0recuperer_auto.bat") > "%DEST%"
echo Active : a chaque demarrage de Windows, le PC recupere les nouveautes du serveur (fenetre reduite, journal dans data\relais_log.txt).
echo Pour arreter : 7_desactiver_au_demarrage.bat
pause
