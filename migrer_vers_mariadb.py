"""Copie l'ancienne base SQLite (presences.db) dans MariaDB. À lancer une fois sur le serveur :
    cd ~/sae502 && venv/bin/python migrer_vers_mariadb.py [presences.db]

- refuse de tourner si la base MariaDB contient déjà des étudiants ou des comptes ;
- garde les numéros (id) pour que les liens entre tables restent bons ;
- les anciennes positions d'empreinte (capteur série en panne) ne sont pas reprises : chaque étudiant
  reçoit une lettre (a, b, c…), et son empreinte est à réenregistrer sur le lecteur IBM (page Étudiants).
"""
import os
import sqlite3
import sys

import basedb

BASE = os.path.dirname(os.path.abspath(__file__))
SOURCE = sys.argv[1] if len(sys.argv) > 1 else os.path.join(BASE, "presences.db")
# Dans l'ordre des dépendances (une table après celles qu'elle référence).
TABLES = ["etudiant", "seance", "utilisateur", "pointage", "journal", "groupe", "appel", "lecteur_etat",
          "lecteur_demande", "controle", "controle_pointage", "lecteur_evenement"]
IGNORER = {"empreinte_id", "position", "resultat_etudiant_id"}

if not os.path.exists(SOURCE):
    sys.exit(f"Base SQLite introuvable : {SOURCE}")

import app as plateforme  # noqa: E402  crée les tables MariaDB manquantes
import logique  # noqa: E402

src = sqlite3.connect(SOURCE)
src.row_factory = sqlite3.Row
dst = basedb.connecter()

if dst.execute("SELECT (SELECT COUNT(*) FROM etudiant) + (SELECT COUNT(*) FROM utilisateur)").fetchone()[0]:
    sys.exit("La base MariaDB contient déjà des étudiants ou des comptes : migration annulée.")

dst.execute("SET FOREIGN_KEY_CHECKS = 0")
for table in ("groupe",):   # créée avec les groupes par défaut : on reprend ceux de l'ancienne base
    dst.execute(f"DELETE FROM {table}")
for table in TABLES:
    if not src.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)).fetchone():
        continue
    cibles = {r[0] for r in dst.execute(f"SHOW COLUMNS FROM {table}")}
    lignes = src.execute(f"SELECT * FROM {table}").fetchall()
    if not lignes:
        print(f"{table:18} 0")
        continue
    cols = [c for c in lignes[0].keys() if c in cibles and c not in IGNORER]
    dst.executemany(f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                    [[l[c] for c in cols] for l in lignes])
    print(f"{table:18} {len(lignes)}")
dst.execute("SET FOREIGN_KEY_CHECKS = 1")

for e in dst.execute("SELECT id FROM etudiant WHERE lettre IS NULL ORDER BY id").fetchall():
    try:
        dst.execute("UPDATE etudiant SET lettre = ? WHERE id = ?", (logique.nouvelle_lettre(dst), e["id"]))
    except logique.PlusDeLettre:
        print("Plus de 26 étudiants : les suivants n'ont pas de lettre.")
        break
dst.execute("INSERT INTO journal (horodatage, utilisateur, action, detail) VALUES (?, 'système', 'migration_mariadb', ?)",
            (logique.maintenant().isoformat(), f"depuis {os.path.basename(SOURCE)}"))
dst.commit()
print("Migration terminée. Lettres données aux étudiants ; empreintes à enregistrer sur le lecteur IBM.")
