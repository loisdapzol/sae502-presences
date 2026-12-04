# Plateforme de présences – SAÉ 502

Contrôle des présences par empreinte digitale pour l'IUT de La Réunion, sur **deux Raspberry Pi** :

| Pi | Adresse | Rôle | Service |
| --- | --- | --- | --- |
| Serveur | 192.168.41.10 | Site web (Flask), base SQLite, toute la logique, API de la borne | `presences-web` |
| Borne | 192.168.41.11 | Capteur d'empreintes ; envoie chaque doigt posé au serveur | `presences-borne` |

La borne ne garde aucune donnée sur les étudiants : elle ne connaît que les numéros d'empreinte
de son capteur. Tout se pilote depuis le navigateur.

## Comment se passe un cours

1. L'appel s'ouvre **tout seul** 10 minutes avant le début de chaque cours (l'enseignant peut aussi
   le démarrer plus tôt depuis **Appel**).
2. Les étudiants posent leur doigt sur la borne : le pointage est enregistré sur le serveur avec l'heure
   (présent, ou en retard après le seuil choisi par l'enseignant dans **Appel**, 10 min par défaut),
   et la page de l'enseignant se met à jour en direct. Si plusieurs cours ont lieu en même temps,
   chaque étudiant est pointé pour le sien (d'après son groupe).
3. L'appel se ferme seul 15 min après la fin du cours (ou plus tôt avec **Terminer l'appel**).
4. **Cours en autonomie** (sans enseignant dans l'emploi du temps, ou « autonomie » dans l'intitulé) :
   des contrôles de présence sont tirés au hasard pendant le cours (1 par heure, 5 min chacun, jamais
   dans les 15 premières ni les 10 dernières minutes). Pendant un contrôle, les étudiants reposent
   leur doigt ; la page de l'appel et l'export CSV indiquent les contrôles validés ou manqués.
5. **Serveur coupé** : la borne garde les pointages (`file_attente.json`) avec leur heure et les
   renvoie dès que le serveur répond ; ils sont datés à l'heure où le doigt a été posé.

Un étudiant qui n'est pas dans un groupe du cours est refusé ; un doigt posé hors appel est ignoré.

## Rôles

- **Administration** : calendrier (glisser-déposer), import ADE (.ics), groupes TP/TD, étudiants
  (empreinte enregistrée depuis le site avec le bouton **Empreinte**, ou **Refaire** dans la liste),
  comptes enseignants, corrections de présence avec motif, export CSV, journal, état de la **Borne**.
- **Enseignant** : suivre l'appel des cours du jour, choisir sa politique de retard, enregistrer son
  empreinte (**Mon compte**) pour se connecter avec.
- **Étudiant** : son emploi du temps (uniquement ses cours) et son historique de présences.
  Il peut se connecter avec son mot de passe ou avec son empreinte.

Connexion par empreinte (tous les rôles) : hors cours, le doigt suffit ; pendant un appel, il faut
d'abord écrire son identifiant (le doigt ne connecte que cette personne et compte aussi pour le pointage).

## API de la borne

Le serveur expose une API JSON sur `http://192.168.41.10:5000/api/lecteur/…`. Chaque requête est un
`POST` avec l'en-tête `X-Cle-Lecteur: <clé>` (fichier `.cle_lecteur` du serveur, aussi visible dans
**Admin → Borne**) ; sans la bonne clé, le serveur répond `401`.

| Route | La borne envoie | Le serveur répond |
| --- | --- | --- |
| `/api/lecteur/synchro` (chaque seconde) | `{"capteur": true, "message": "", "en_attente": 0}` | `{"appel_en_cours": true, "message": "Appel en cours : …", "demande": null \| {"id", "type", "identifiant", "positions_prises"}}` |
| `/api/lecteur/lecture` (doigt posé) | `{"position": 12, "age": 0}` (position -1 = inconnue ; age = secondes depuis la lecture) | `{"type": "present" \| "retard" \| "controle" \| "deja" \| "refus" \| "inconnu" \| "hors_appel", "message", "horodatage"}` |
| `/api/lecteur/demande/<id>/etape` | `{"message": "Pose le doigt…"}` ou `{}` | `{"continuer": true}` (false = annulée depuis le site) |
| `/api/lecteur/demande/<id>/fin` | `{"statut": "ok", "position": 12, "deja": false}` ou `{"statut": "echec" \| "expire", "message"}` | `{"statut", "message", "effacer": position à effacer du capteur ou null}` |

Exemple depuis n'importe quel poste du réseau :

```bash
curl -X POST -H "Content-Type: application/json" -H "X-Cle-Lecteur: $(cat ~/sae502/.cle_lecteur)" \
     -d '{"capteur": false}' http://192.168.41.10:5000/api/lecteur/synchro
```

## Installation

**Sur les deux Pi** (une seule fois) :

```bash
sudo apt install -y git python3-venv
mkdir -p ~/sae502 && cd ~/sae502
git init -b main
git remote add origin https://github.com/loisdapzol/sae502-presences.git
git fetch origin
git checkout -f -B main --track origin/main
python3 -m venv venv
```

**Serveur (192.168.41.10)** :

```bash
cd ~/sae502 && source venv/bin/activate && pip install -r requirements.txt
python creer_admin.py            # si aucun compte administrateur n'existe encore
bash installer_services.sh       # site au démarrage du Pi
cat ~/sae502/.cle_lecteur        # clé à donner à la borne (créée au premier démarrage du site)
```

**Borne (192.168.41.11)**, capteur branché en USB :

```bash
bash ~/sae502/installer_borne.sh http://192.168.41.10:5000 <clé>
```

## Mise à jour (sur chaque Pi)

```bash
bash ~/sae502/maj.sh
```

## Dépannage

- Serveur : `systemctl --user status presences-web --no-pager -n 20`
- Borne : `systemctl --user status presences-borne --no-pager -n 20`
- État de la borne vu par le serveur : page **Admin → Borne**.
- La borne utilise `/dev/ttyUSB0` (variable `LECTEUR_PORT` dans `borne.env`).
- « Le serveur refuse la clé » : relancer `installer_borne.sh` avec la clé de **Admin → Borne**.

## Sécurité en place

- Mots de passe hachés, accès par rôle, jeton CSRF, cookie de session HttpOnly / SameSite.
- Blocage 5 minutes après 5 échecs de connexion sur un identifiant.
- API de la borne protégée par une clé secrète (comparaison à temps constant), régénérable.
- Journal horodaté : connexions, appels, corrections, exports, comptes.
- L'empreinte reste dans le capteur : la base ne stocke que son numéro de position.
- `presences.db`, `.secret_key`, `.cle_lecteur`, `borne.env` ne sont jamais envoyés sur GitHub (`.gitignore`).

## Limites (prototype)

Serveur Flask en HTTP sur le réseau local : la clé de la borne et les sessions circulent en clair.
Pour une mise en production, passer en HTTPS (gunicorn + nginx) et sur une base MariaDB / PostgreSQL.
