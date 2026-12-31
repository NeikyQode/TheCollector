#!/bin/bash
# Installe (ou met à jour) TheCollector dans le compte Linux COURANT, SANS root ni sudo.
# Lancé tout seul par serveur.py depuis le PC. Rien n'est installé en dehors de ~/thecollector et du crontab du compte.
set -euo pipefail
DIR="$HOME/thecollector"
PY="$(command -v python3 || true)"

echo "== 1/4 Vérifications"
[ -n "$PY" ] || { echo "python3 introuvable : demande à l'admin du serveur d'installer python3 (3.10 ou plus)."; exit 1; }
"$PY" -c 'import sys, sqlite3; assert sys.version_info >= (3, 10), "Python 3.10+ requis, trouvé " + sys.version; print("Python", sys.version.split()[0], "OK")'
command -v crontab >/dev/null || { echo "crontab introuvable : demande à l'admin d'autoriser cron pour ce compte."; exit 1; }
[ "$(id -u)" != "0" ] || echo "Attention : tu es connecté en root ; un compte simple (sans droits admin) est préférable."

echo "== 2/4 Code et données (dans $DIR)"
mkdir -p "$DIR/data"
tar -xzf "$HOME/tc_code.tgz" -C "$DIR"
if [ -f "$HOME/tc_donnees.tgz" ]; then
  if [ -f "$DIR/data/roblox.db" ]; then
    echo "Base déjà présente sur le serveur : on la GARDE."
  else
    tar -xzf "$HOME/tc_donnees.tgz" -C "$DIR"
    echo "Base du PC copiée."
  fi
fi
rm -f "$HOME/tc_code.tgz" "$HOME/tc_donnees.tgz"
find "$DIR" -name __pycache__ -type d -prune -exec rm -rf {} +
chmod 700 "$DIR"

echo "== 3/4 Tâches cron (courtes, une seule à la fois, 1 requête / 3 s max)"
BLOC="# thecollector (debut) - ne pas modifier a la main, reinstalle par serveur.py
PYTHONIOENCODING=utf-8
5 * * * * cd $DIR && $PY -m roblox_tracker leger releve >> data/leger.log 2>&1
20 3 * * * cd $DIR && $PY -m roblox_tracker leger quotidien >> data/leger.log 2>&1
30 13 * * 3 cd $DIR && $PY -m roblox_tracker leger enrichir >> data/leger.log 2>&1
40 5 * * * cd $DIR && $PY -m roblox_tracker relais nettoyer >> data/nuit.log 2>&1
# thecollector (fin)"
( { crontab -l 2>/dev/null || true; } | sed '/# thecollector (debut)/,/# thecollector (fin)/d' ; echo "$BLOC" ) | crontab -
crontab -l | grep -c roblox_tracker | xargs echo "Tâches installées :"

echo "== 4/4 Premier relevé de test"
cd "$DIR" && PYTHONIOENCODING=utf-8 "$PY" -m roblox_tracker leger releve | tee -a data/leger.log
echo
du -sh "$DIR" | awk '{print "Place prise : " $1}'
echo "TERMINE. Pour tout arrêter : crontab -e (supprimer le bloc thecollector). Pour tout supprimer : rm -rf ~/thecollector"
