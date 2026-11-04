"""Crée un compte administrateur (à lancer sur le Pi, dans ~/sae502)."""
import getpass
import sqlite3
import sys

from werkzeug.security import generate_password_hash

import app as plateforme  # crée les tables manquantes au passage

ident = input("Identifiant administrateur : ").strip()
if not ident:
    sys.exit("Identifiant vide.")
mdp = getpass.getpass("Mot de passe (8 caractères minimum) : ")
if len(mdp) < plateforme.MDP_MIN:
    sys.exit("Mot de passe trop court.")
if mdp != getpass.getpass("Confirmation : "):
    sys.exit("Les deux mots de passe ne correspondent pas.")

conn = sqlite3.connect(plateforme.DB_PATH)
try:
    conn.execute("INSERT INTO utilisateur (identifiant, mot_de_passe, role) VALUES (?, ?, 'admin')",
                 (ident, generate_password_hash(mdp)))
except sqlite3.IntegrityError:
    sys.exit(f"L'identifiant {ident} existe déjà.")
conn.commit()
print(f"Compte administrateur créé : {ident}")
