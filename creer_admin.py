"""Crée un compte administrateur (à lancer sur le serveur, dans ~/sae502)."""
import getpass
import sys

from werkzeug.security import generate_password_hash

import app as plateforme  # crée les tables manquantes au passage
import basedb

ident = input("Identifiant administrateur : ").strip()
if not ident:
    sys.exit("Identifiant vide.")
mdp = getpass.getpass("Mot de passe (8 caractères minimum) : ")
if len(mdp) < plateforme.MDP_MIN:
    sys.exit("Mot de passe trop court.")
if mdp != getpass.getpass("Confirmation : "):
    sys.exit("Les deux mots de passe ne correspondent pas.")

conn = basedb.connecter()
try:
    conn.execute("INSERT INTO utilisateur (identifiant, mot_de_passe, role) VALUES (?, ?, 'admin')",
                 (ident, generate_password_hash(mdp)))
except basedb.IntegrityError:
    sys.exit(f"L'identifiant {ident} existe déjà.")
conn.commit()
print(f"Compte administrateur créé : {ident}")
