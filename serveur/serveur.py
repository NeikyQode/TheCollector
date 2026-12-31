"""TheCollector sur un serveur Linux, version LÉGÈRE et SANS ROOT.

Le serveur fait seulement des tâches courtes lancées par cron (aucun service permanent, aucun port ouvert,
aucun tableau de bord) avec au plus 1 requête Roblox toutes les 1,5 s. Il ne garde que 8 jours de relevés :
le PC récupère les nouveautés quand il s'allume et garde tout l'historique (le tableau de bord tourne sur le PC).

Lancé par les .bat de ce dossier (Windows 10/11 : ssh et scp sont fournis avec Windows) :
  python serveur/serveur.py cle         1. crée ta clé SSH (aucun mot de passe à taper ni à envoyer)
  python serveur/serveur.py installer   2. envoie le code + ta base actuelle et installe (dans un compte simple)
  python serveur/serveur.py recuperer   3. ramène seulement le NOUVEAU sur le PC
  python serveur/serveur.py etat        4. montre si les tâches tournent, combien de requêtes, la place prise
  python serveur/serveur.py maj         5. envoie seulement le code (après une modification)
  python serveur/serveur.py auto        (au démarrage de Windows) comme « recuperer », sans rien demander

L'adresse « utilisateur@hôte » se lit dans la variable THECOLLECTOR_SERVEUR (fichier .env à la racine ou environnement),
sinon dans serveur/ip.txt (ignoré par git), sinon elle est demandée. Aucun mot de passe.
"""
from __future__ import annotations

import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ICI = Path(__file__).resolve().parent
FICHIER_IP = ICI / "ip.txt"
CLE = Path.home() / ".ssh" / "id_ed25519"
DISTANT = "$HOME/thecollector"          # dossier sur le serveur, dans le compte de l'utilisateur
DISTANT_SCP = "thecollector"            # le même, vu par scp (relatif au dossier personnel)
SSH_OPTS = ["-o", "StrictHostKeyChecking=accept-new", "-o", "ServerAliveInterval=30", "-o", "BatchMode=yes"]

CODE = ["roblox_tracker", "keywords.txt", "watchlist.txt", "watchlist_suivi_rapide.txt", "wikis_manuels.txt", "README.md"]
DONNEES_DB = ["roblox.db"]
DONNEES_AUTRES: list[str] = []  # doc Roblox et wikis : faits sur le PC, pas sur le serveur


def _env_serveur() -> str:
    """THECOLLECTOR_SERVEUR=utilisateur@hote, depuis l'environnement ou le fichier .env (jamais versionné)."""
    v = os.environ.get("THECOLLECTOR_SERVEUR", "").strip()
    env = ROOT / ".env"
    if not v and env.exists():
        for ligne in env.read_text(encoding="utf-8").splitlines():
            if ligne.strip().startswith("THECOLLECTOR_SERVEUR="):
                v = ligne.split("=", 1)[1].strip().strip('"').strip("'")
    return v


def _cible(demander: bool = False) -> str:
    v = _env_serveur()
    if v and not demander:
        return v
    if FICHIER_IP.exists() and not demander:
        c = FICHIER_IP.read_text(encoding="utf-8").strip()
        if c:
            return c
    ip = input("Adresse IP ou nom du serveur (ex. 203.0.113.10) : ").strip()
    if not ip:
        sys.exit("Pas d'adresse : arrêt.")
    user = input("Nom du compte sur le serveur : ").strip()
    if not user:
        sys.exit("Pas de nom de compte : arrêt.")
    c = f"{user}@{ip}"
    FICHIER_IP.write_text(c, encoding="utf-8")
    return c


def _ssh(cible: str, commande: str, entree: str | None = None, sortie: bool = False) -> str:
    r = subprocess.run(["ssh", *SSH_OPTS, cible, commande], input=entree, text=True, capture_output=sortie,
                       encoding="utf-8", errors="replace")
    if r.returncode != 0:
        if sortie and r.stderr:
            print(r.stderr)
        sys.exit(f"Échec de la connexion ou de la commande sur le serveur (code {r.returncode}). "
                 "Vérifie que ta clé publique a bien été ajoutée au compte (voir LISEZMOI).")
    return r.stdout if sortie else ""


def _scp(src: str, dst: str) -> None:
    if subprocess.run(["scp", *SSH_OPTS, src, dst]).returncode != 0:
        sys.exit("Échec de la copie (scp).")


def _sauvegarde_sqlite(src: Path, dst: Path) -> None:
    s, d = sqlite3.connect(f"file:{src}?mode=ro", uri=True), sqlite3.connect(dst)
    with d:
        s.backup(d)
    s.close()
    d.close()


def _archive_code(dest: Path) -> None:
    with tarfile.open(dest, "w:gz") as t:
        for nom in CODE:
            p = ROOT / nom
            if p.exists():
                t.add(p, arcname=nom, filter=lambda i: None if "__pycache__" in i.name else i)


def _archive_donnees(dest: Path, tmp: Path) -> dict:
    with tarfile.open(dest, "w:gz") as t:
        for nom in DONNEES_DB:
            src = ROOT / "data" / nom
            if src.exists():
                print(f"  copie propre de {nom} ({src.stat().st_size // 1_000_000} Mo)...")
                _sauvegarde_sqlite(src, tmp / nom)
                t.add(tmp / nom, arcname=f"data/{nom}")
        for nom in DONNEES_AUTRES:
            if (ROOT / nom).exists():
                t.add(ROOT / nom, arcname=nom)
        # point de départ du relais : le serveur a exactement la base du PC à cet instant
        sys.path.insert(0, str(ROOT))
        from roblox_tracker import relais
        e = relais.etat_initial(tmp / "roblox.db")
        (tmp / "relais_ack.json").write_text(json.dumps({"snap": e["snap"], "sort": e["sort"], "date": e["depuis"]}),
                                            encoding="utf-8")
        t.add(tmp / "relais_ack.json", arcname="data/relais_ack.json")
        return e


def _envoyer_et_installer(cible: str, avec_donnees: bool) -> dict | None:
    etat = None
    with tempfile.TemporaryDirectory() as d:
        tmp = Path(d)
        print("Préparation du code...")
        _archive_code(tmp / "tc_code.tgz")
        fichiers = [tmp / "tc_code.tgz", ICI / "installer_serveur.sh"]
        if avec_donnees:
            print("Préparation de ta base actuelle (pour ne pas repartir de zéro)...")
            etat = _archive_donnees(tmp / "tc_donnees.tgz", tmp)
            fichiers.append(tmp / "tc_donnees.tgz")
        print(f"Envoi ({sum(f.stat().st_size for f in fichiers) // 1_000_000} Mo)...")
        for f in fichiers:
            _scp(str(f), f"{cible}:")
    print("Installation sur le serveur (dont un 1er relevé de test, ~3 min)...\n")
    _ssh(cible, "sed -i 's/\\r$//' installer_serveur.sh && bash installer_serveur.sh")
    return etat


# ---------------------------------------------------------------- commandes

def cle() -> None:
    if not CLE.exists():
        CLE.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(["ssh-keygen", "-t", "ed25519", "-N", "", "-C", "roblox-tracker", "-f", str(CLE)], check=True)
    pub = CLE.with_suffix(".pub").read_text(encoding="utf-8").strip()
    try:
        subprocess.run("clip", input=pub, text=True, shell=True, check=True)
        copie = " (déjà copiée : Ctrl+V pour la coller)"
    except Exception:  # noqa: BLE001
        copie = ""
    print("\nTa clé PUBLIQUE" + copie + " :\n\n" + pub + "\n")
    print("Envoie-la à la personne qui gère le serveur (ou colle-la chez l'hébergeur, rubrique « SSH key »).")
    print("C'est la partie publique : elle peut être montrée sans risque. Le fichier id_ed25519 (sans .pub)")
    print("reste sur ton PC et ne doit être envoyé à personne.")


def installer() -> None:
    if not CLE.exists():
        sys.exit("Lance d'abord 1_creer_cle.bat.")
    cible = _cible(demander=True)
    print("\nTest de connexion...")
    print(_ssh(cible, "whoami && uname -sr && python3 --version", sortie=True))
    etat = _envoyer_et_installer(cible, avec_donnees=True)
    if etat and not (ROOT / "data" / "relais.json").exists():
        (ROOT / "data" / "relais.json").write_text(json.dumps(etat), encoding="utf-8")
    print("\nN'utilise plus lancer_collecte.bat sur le PC : la collecte, c'est le serveur.")
    print("Le tableau de bord, c'est toujours lancer_app.bat sur le PC (après 3_recuperer_base.bat).")


def maj() -> None:
    _envoyer_et_installer(_cible(), avec_donnees=False)


def recuperer() -> None:
    """Ramène seulement ce qui est nouveau depuis la dernière fois ; le serveur pourra ensuite l'effacer."""
    cible = _cible()
    f_etat = ROOT / "data" / "relais.json"
    if not f_etat.exists():
        sys.exit("data/relais.json manquant : l'installation ne s'est pas terminée (relance 2_installer_serveur.bat).")
    e = json.loads(f_etat.read_text(encoding="utf-8"))
    print("Le serveur prépare les nouveautés depuis", e["depuis"][:16].replace("T", " "), "(UTC)...")
    env = f"{DISTANT}/data/envoi"
    _ssh(cible, f"cd {DISTANT} && rm -rf {env} && mkdir -p {env} && "
                f"python3 -m roblox_tracker relais exporter --snap {e['snap']} --run {e['run']} --sort {e['sort']} "
                f"--depuis {e['depuis']} --sortie {env}/relais.db > {env}/meta.json && "
                f"tar -czf {DISTANT}/data/envoi.tgz -C {env} .")
    with tempfile.TemporaryDirectory() as d:
        tmp = Path(d)
        _scp(f"{cible}:{DISTANT_SCP}/data/envoi.tgz", str(tmp))
        with tarfile.open(tmp / "envoi.tgz") as t:
            if hasattr(tarfile, "data_filter"):
                t.extractall(tmp / "x", filter="data")
            else:
                t.extractall(tmp / "x")
        x = tmp / "x"
        sys.path.insert(0, str(ROOT))
        from roblox_tracker import relais
        try:
            m = relais.importer(x / "relais.db")
        except sqlite3.OperationalError as err:
            sys.exit(f"Base du PC occupée ({err}) : ferme le tableau de bord du PC puis relance.")
    # le PC a bien tout : le serveur pourra effacer ces relevés quand ils auront plus de 8 jours
    _ssh(cible, f"cd {DISTANT} && python3 -m roblox_tracker relais ack --snap {m['snap']} --sort {m['sort']} "
                f"&& rm -rf {env} {DISTANT}/data/envoi.tgz")
    n = m["n"]
    f = lambda v: f"{v:,}".replace(",", " ")  # noqa: E731
    print(f"\nReçu : {f(n['snapshots'])} relevés, {f(n['games'])} jeux nouveaux ou mis à jour, "
          f"{f(n['enrich'])} fiches passes/badges.")
    print("Recalcul des indicateurs et des mécaniques sur tout l'historique du PC...")
    for etape in ("metrics", "mecaniques"):
        subprocess.run([sys.executable, "-m", "roblox_tracker", etape], cwd=ROOT)


SCRIPT_ETAT = r"""
import sqlite3, os, subprocess
d = os.path.expanduser('~/thecollector')
db = d + '/data/roblox.db'
c = sqlite3.connect('file:' + db + '?mode=ro', uri=True)
print('Jeux dans la base :', c.execute('SELECT COUNT(*) FROM games').fetchone()[0])
print('Relevés sur 24 h :', c.execute("SELECT COUNT(*) FROM snapshots WHERE collected_at >= strftime('%Y-%m-%dT%H:%M:%S','now','-1 day')").fetchone()[0])
print('Taille de la base :', os.path.getsize(db) // 1000000, 'Mo')
cron = subprocess.run(['crontab', '-l'], capture_output=True, text=True).stdout
print('Tâches cron installées :', sum('roblox_tracker' in l for l in cron.splitlines()))
print(subprocess.run(['df', '-h', d], capture_output=True, text=True).stdout.splitlines()[-1])
log = d + '/data/leger.log'
if os.path.exists(log):
    print('\nDernières tâches :')
    print(''.join(open(log, encoding='utf-8', errors='replace').readlines()[-8:]))
"""


def etat() -> None:
    print(_ssh(_cible(), "python3 -", entree=SCRIPT_ETAT, sortie=True))


def auto() -> None:
    """Au démarrage du PC : attend le réseau, essaie 3 fois, sans rien demander."""
    if not FICHIER_IP.exists():
        return
    time.sleep(60)
    for essai in range(3):
        try:
            recuperer()
            break
        except SystemExit as e:
            print("Essai", essai + 1, "raté :", e)
            time.sleep(120)
    # Ce qui reste sur le PC (avant, lancé par lancer_collecte.bat) : doc Roblox + wikis, vidéos YouTube
    for bat in ("wikis_auto.bat", "videos_auto.bat"):
        if (ROOT / bat).exists():
            subprocess.Popen(["cmd", "/c", "start", "", "/min", "cmd", "/c", bat], cwd=ROOT)


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    fonctions = {"cle": cle, "installer": installer, "maj": maj, "recuperer": recuperer, "etat": etat, "auto": auto}
    if cmd not in fonctions:
        print(__doc__)
        sys.exit(1)
    fonctions[cmd]()
