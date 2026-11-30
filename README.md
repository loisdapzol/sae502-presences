# Plateforme de présences – SAÉ 502

Contrôle des présences par empreinte digitale pour l'IUT de La Réunion. Le Raspberry Pi sert
uniquement de serveur : le site web et le lecteur d'empreintes tournent comme services et
démarrent tout seuls au boot. Tout se pilote depuis le navigateur.

## Comment se passe un cours

1. L'appel s'ouvre **tout seul** 10 minutes avant le début de chaque cours (l'enseignant peut aussi
   le démarrer plus tôt depuis **Appel**).
2. Les étudiants posent leur doigt sur le lecteur : le pointage est enregistré avec l'heure
   (présent, ou en retard après le seuil choisi par l'enseignant dans **Appel**, 10 min par défaut),
   et la page de l'enseignant se met à jour en direct. Si plusieurs cours ont lieu en même temps,
   chaque étudiant est pointé pour le sien (d'après son groupe).
3. L'appel se ferme seul 15 min après la fin du cours (ou plus tôt avec **Terminer l'appel**).
4. **Cours en autonomie** (sans enseignant dans l'emploi du temps, ou « autonomie » dans l'intitulé) :
   des contrôles de présence sont tirés au hasard pendant le cours (1 par heure, 5 min chacun, jamais
   dans les 15 premières ni les 10 dernières minutes). Pendant un contrôle, les étudiants reposent
   leur doigt ; la page de l'appel et l'export CSV indiquent les contrôles validés ou manqués.

Un étudiant qui n'est pas dans un groupe du cours est refusé ; un doigt posé hors appel est ignoré.

## Rôles

- **Administration** : calendrier (glisser-déposer), import ADE (.ics), groupes TP/TD, étudiants
  (empreinte enregistrée depuis le site avec le bouton **Empreinte**, ou **Refaire** dans la liste),
  comptes enseignants, corrections de présence avec motif, export CSV, journal.
- **Enseignant** : suivre l'appel des cours du jour, choisir sa politique de retard, enregistrer son
  empreinte (**Mon compte**) pour se connecter avec.
- **Étudiant** : son emploi du temps (uniquement ses cours) et son historique de présences.
  Il peut se connecter avec son mot de passe ou avec son empreinte.

Connexion par empreinte (tous les rôles) : hors cours, le doigt suffit ; pendant un appel, il faut
d'abord écrire son identifiant (le doigt ne connecte que cette personne et compte aussi pour le pointage).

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
