@echo off
rem Lance au demarrage de Windows (dossier Demarrage) : ramene les nouveautes du serveur, sans rien demander.
cd /d "%~dp0.."
set PYTHONIOENCODING=utf-8
python serveur\serveur.py auto >> data\relais_log.txt 2>&1
