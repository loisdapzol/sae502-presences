#!/bin/bash
# À lancer UNE fois sur le SERVEUR : bash ~/sae502/installer_mariadb.sh
# Installe MariaDB, crée la base « presences » et son utilisateur (mot de passe aléatoire rangé dans
# .db_mariadb, lisible par toi seul, jamais sur GitHub), puis y copie l'ancienne base SQLite si elle existe.
set -e
DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$DIR"

echo "1/4 Installation de MariaDB"
sudo apt-get install -y -q mariadb-server >/dev/null
sudo systemctl enable --now mariadb

echo "2/4 Base « presences » et utilisateur « presences »"
if [ ! -f .db_mariadb ]; then
  MDP=$(python3 -c 'import secrets; print(secrets.token_urlsafe(24))')
  sudo mariadb <<SQL
CREATE DATABASE IF NOT EXISTS presences CHARACTER SET utf8mb4 COLLATE utf8mb4_bin;
CREATE USER IF NOT EXISTS 'presences'@'localhost' IDENTIFIED BY '$MDP';
ALTER USER 'presences'@'localhost' IDENTIFIED BY '$MDP';
GRANT ALL PRIVILEGES ON presences.* TO 'presences'@'localhost';
FLUSH PRIVILEGES;
SQL
  (umask 077; printf 'MARIADB_HOTE=localhost\nMARIADB_BASE=presences\nMARIADB_UTILISATEUR=presences\nMARIADB_MDP=%s\n' "$MDP" > .db_mariadb)
else
  echo "   .db_mariadb existe déjà : base gardée telle quelle"
fi

echo "3/4 Bibliothèque Python PyMySQL"
[ -d venv ] || python3 -m venv venv
venv/bin/pip install -q -r requirements.txt

echo "4/4 Reprise de l'ancienne base SQLite"
systemctl --user stop presences-web.service 2>/dev/null || true
if [ -f presences.db ]; then
  venv/bin/python migrer_vers_mariadb.py presences.db
  for f in presences.db presences.db-wal presences.db-shm; do [ -f "$f" ] && mv "$f" "$f.migre"; done
  echo "   Ancienne base gardée en presences.db.migre"
else
  venv/bin/python -c "import app" && echo "   Pas d'ancienne base : tables créées vides (lance creer_admin.py)"
fi
systemctl --user start presences-web.service 2>/dev/null || true
echo "MariaDB prêt. Contenu : sudo mariadb presences -e 'SHOW TABLES'"
