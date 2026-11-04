# Plateforme de présences – SAÉ 502

Interface web (Flask) branchée sur `presences.db`, la même base que `pointage.py`.

- **Administration** : séances, liste des présents/retards/absents, correction avec motif obligatoire,
  export CSV, étudiants et comptes, journal de toutes les actions.
- **Calendrier** (admin) : cours à la semaine, création en glissant sur un créneau, déplacement et
  changement de durée à la souris, répétition hebdomadaire, vue « comme TP1 ».
- **Import ADE** : fichier .ics exporté d'ADE (intitulé, salle, groupes, enseignant), réimportable.
- **Groupes** : TP1, TP2a, TP2b → TD1 ; TP3 → TD2 ; tout le monde → BUT RT3 (modifiable).
- **Étudiant** : son emploi du temps (uniquement ses cours) et son historique de présences.
- **pointage.py** : `python pointage.py <SALLE>` avec le nom ADE de la salle du lecteur.

## Installation sur le Pi (dans ~/sae502)

```bash
cd ~/sae502 && source venv/bin/activate
unzip -o plateforme-presences.zip
pip install -r requirements.txt
python creer_admin.py
flask --app app run --host 0.0.0.0 --port 5000
```

Puis, depuis un PC du même réseau : `http://<adresse IP du Pi>:5000` (adresse : `hostname -I`).

## Sécurité en place

- Mots de passe hachés (werkzeug), jamais stockés en clair.
- Accès par rôle : un étudiant ne voit que ses propres présences.
- Jeton CSRF sur tous les formulaires, cookie de session HttpOnly / SameSite.
- Blocage 5 minutes après 5 échecs de connexion sur un identifiant.
- Journal horodaté : connexions, corrections, exports, comptes.
- Export CSV protégé contre l'injection de formules.

## Limites (prototype)

- Serveur de développement Flask en HTTP : pour la mise en production, passer par HTTPS
  (gunicorn + nginx) et une vraie base (MariaDB / PostgreSQL).
- `.secret_key` et `presences.db` ne doivent jamais être mis dans Git.
