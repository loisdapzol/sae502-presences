# Plateforme de présences – SAÉ 502

Contrôle des présences par empreinte digitale pour l'IUT de La Réunion. Le Raspberry Pi sert
uniquement de serveur : le site web et le lecteur d'empreintes tournent comme services et
démarrent tout seuls au boot. Tout se pilote depuis le navigateur.

## Comment se passe un cours

1. L'enseignant se connecte au site, ouvre **Appel** et clique **Démarrer l'appel** sur son cours.
2. Les étudiants posent leur doigt sur le lecteur : le pointage est enregistré directement
   (présent, ou en retard après 10 minutes), et la page de l'enseignant se met à jour en direct.
3. L'enseignant clique **Terminer l'appel** (sinon l'appel se ferme seul 15 min après la fin du cours).

Un étudiant qui n'est pas dans un groupe du cours est refusé ; un doigt posé hors appel est ignoré.

## Rôles

- **Administration** : calendrier (glisser-déposer), import ADE (.ics), groupes TP/TD, étudiants
  (empreinte enregistrée depuis le site avec le bouton **Empreinte**, ou **Refaire** dans la liste),
  comptes enseignants, corrections de présence avec motif, export CSV, journal.
- **Enseignant** : lancer et suivre l'appel des cours du jour.
- **Étudiant** : son emploi du temps (uniquement ses cours) et son historique de présences.
  Il peut se connecter avec son mot de passe ou avec son empreinte (bouton sur la page de connexion,
  réservé aux étudiants ; indisponible pendant un appel, le lecteur servant alors au pointage).

## Installation sur le Pi (une seule fois)

```bash
cd ~/sae502
git init -b main
git remote add origin https://github.com/loisdapzol/sae502-presences.git
git fetch origin
git checkout -f -B main --track origin/main
python3 -m venv venv && source venv/bin/activate && pip install -r requirements.txt pyfingerprint
python creer_admin.py            # si aucun compte administrateur n'existe encore
bash installer_services.sh       # site + lecteur au démarrage du Pi
```

## Mise à jour

```bash
bash ~/sae502/maj.sh
```

## Dépannage

- État des services : `systemctl --user status presences-web presences-lecteur`
- Journal du lecteur en direct : `journalctl --user -u presences-lecteur -f`
- Le lecteur utilise `/dev/ttyUSB0` (variable `LECTEUR_PORT` pour en changer).

## Sécurité en place

- Mots de passe hachés, accès par rôle, jeton CSRF, cookie de session HttpOnly / SameSite.
- Blocage 5 minutes après 5 échecs de connexion sur un identifiant.
- Journal horodaté : connexions, appels, corrections, exports, comptes.
- L'empreinte reste dans le capteur : la base ne stocke que son numéro de position.
- `presences.db` et `.secret_key` ne sont jamais envoyés sur GitHub (`.gitignore`).

## Limites (prototype)

Serveur Flask en HTTP sur le réseau local : pour une mise en production, passer en HTTPS
(gunicorn + nginx) et sur une base MariaDB / PostgreSQL.
