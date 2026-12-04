# Plateforme de présences – SAÉ 502

Contrôle des présences par empreinte digitale pour l'IUT de La Réunion, sur **deux Raspberry Pi** :

| Pi | Adresse | Rôle | Service |
| --- | --- | --- | --- |
| Serveur | 192.168.41.10 | Site web (Flask), base **MariaDB**, toute la logique, API de la borne | `presences-web` |
| Borne | 192.168.41.11 | Lecteur d'empreintes IBM + écran tactile 3.5" : l'étudiant touche **sa lettre** puis glisse son doigt | `presences-borne` |

La borne ne garde aucune donnée sur les étudiants. Tout se pilote depuis le navigateur.

### Une lettre, puis le doigt

Le capteur d'empreintes série d'origine est tombé en panne. Le lecteur IBM qui le remplace (UPEK TouchStrip,
USB `0483:2016`) ne sait que **vérifier** un doigt contre une empreinte donnée, pas **retrouver** à qui
appartient un doigt (voir le compte rendu remis à l'enseignant). D'où le fonctionnement :

1. chaque personne a une **lettre** (a, b, c… : 26 au maximum), donnée par le site et visible dans son espace ;
2. sur la borne, l'étudiant tape sa lettre : la borne demande au serveur l'empreinte enregistrée pour
   cette lettre (stockée dans MariaDB) ;
3. il glisse son doigt sur le lecteur : la puce du lecteur compare le doigt à cette empreinte et répond
   oui ou non. Oui → présence enregistrée ; non → refusé.

L'empreinte de chacun s'enregistre depuis le site (bouton **Empreinte**, 3 balayages sur la borne).
Sans lecteur branché (`LECTEUR=aucun` dans `borne.env`), la lettre seule suffit : pratique pour tester.

## Comment se passe un cours

1. L'appel s'ouvre **tout seul** 10 minutes avant le début de chaque cours (l'enseignant peut aussi
   le démarrer plus tôt depuis **Appel**).
2. Les étudiants tapent leur lettre sur la borne puis glissent leur doigt : le pointage est enregistré sur le serveur avec l'heure
   (présent, ou en retard après le seuil choisi par l'enseignant dans **Appel**, 10 min par défaut),
   l'écran de la borne affiche le résultat, et la page de l'enseignant se met à jour en direct.
   Si plusieurs cours ont lieu en même temps, chaque étudiant est pointé pour le sien (d'après son groupe).
3. L'appel se ferme seul 15 min après la fin du cours (ou plus tôt avec **Terminer l'appel**).
4. **Cours en autonomie** (sans enseignant dans l'emploi du temps, ou « autonomie » dans l'intitulé) :
   des contrôles de présence sont tirés au hasard pendant le cours (1 par heure, 5 min chacun, jamais
   dans les 15 premières ni les 10 dernières minutes). Pendant un contrôle, les étudiants repassent
   à la borne (lettre + doigt) ; la page de l'appel et l'export CSV indiquent les contrôles validés ou manqués.
5. **Serveur coupé** : la borne ne peut pas vérifier le doigt (les empreintes sont sur le serveur) ;
   elle affiche « Serveur injoignable ». (Sans lecteur, elle garde les lettres tapées dans
   `file_attente.json` et les renvoie avec leur heure dès que le serveur répond.)

Un étudiant qui n'est pas dans un groupe du cours est refusé ; un passage hors appel est ignoré.
Après 5 échecs à la suite (lettre inconnue ou doigt refusé), la borne refuse tout pendant 30 secondes.

## Rôles

- **Administration** : calendrier (glisser-déposer), emploi du temps **ADE mis à jour tout seul toutes les heures**
  (lien « Générer URL » d'ADE collé dans **Import**) ou import d'un fichier .ics, groupes TP/TD, étudiants
  (lettre donnée à l'ajout, bouton **Changer** ; empreinte enregistrée avec le bouton **Empreinte**),
  comptes enseignants, corrections de présence avec motif, export CSV, journal, état de la **Borne**.
  Page **Absences** : absences, retards, justifiés et contrôles manqués d'un étudiant, d'un groupe
  (sous-groupes compris) ou de toute la promo, sur un jour, une semaine, un mois ou entre deux dates,
  avec le total par étudiant (heures d'absence) et l'export CSV du détail ou du total.
- **Enseignant** : suivre l'appel des cours du jour, choisir sa politique de retard.
- **Étudiant** : son emploi du temps (uniquement ses cours), son historique de présences et sa lettre.

Connexion au site par empreinte (tous les rôles) : écrire son identifiant, cliquer sur le bouton, puis
glisser son doigt sur la borne.

## Base de données MariaDB

- Base `presences`, utilisateur `presences` (mot de passe aléatoire dans `~/sae502/.db_mariadb`).
- `basedb.py` donne au site la même interface que `sqlite3` (requêtes avec `?`, lignes `r["nom"]`).
- Tables : `etudiant` (avec `lettre`, `modele` = empreinte du lecteur IBM), `utilisateur`, `seance`, `groupe`,
  `appel`, `pointage`, `controle`, `controle_pointage`, `lecteur_etat`, `lecteur_demande`,
  `lecteur_evenement`, `journal`. Dates en texte ISO (`2026-12-04T08:00:00`).
- Consulter : `sudo mariadb presences -e "SELECT nom, prenom, groupe, lettre, modele_le FROM etudiant"`.

## API de la borne

Le serveur expose une API JSON sur `http://192.168.41.10:5000/api/lecteur/…`. Chaque requête est un
`POST` avec l'en-tête `X-Cle-Lecteur: <clé>` (fichier `.cle_lecteur` du serveur, aussi visible dans
**Admin → Borne**) ; sans la bonne clé, le serveur répond `401`.

| Route | La borne envoie | Le serveur répond |
| --- | --- | --- |
| `/api/lecteur/synchro` (chaque seconde) | `{"capteur": true, "empreinte": true, "message": "", "en_attente": 0, "occupe": false}` | `{"appel_en_cours": true, "message": "Appel en cours : …", "demande": null \| {…}}` |
| `/api/lecteur/identite` (lettre tapée) | `{"lettre": "a"}` | `{"ok": true, "nom", "prenom", "modele": base64}` ou `{"ok": false, "message"}` |
| `/api/lecteur/lecture` (doigt vérifié) | `{"lettre": "a", "correspond": true, "age": 0}` | `{"type": "present" \| "retard" \| "controle" \| "deja" \| "refus" \| "doigt_refuse" \| "inconnu" \| "hors_appel", "message", "horodatage"}` |
| `/api/lecteur/demande/<id>/etape` | `{"message": "Glisse le doigt…"}` ou `{}` | `{"continuer": true}` (false = annulée depuis le site) |
| `/api/lecteur/demande/<id>/fin` | `{"statut": "ok", "modele": base64}` (enregistrement) ou `{"statut": "ok", "correspond": true}` (connexion) ou `{"statut": "echec" \| "expire", "message"}` | `{"statut", "message"}` |

Exemple depuis n'importe quel poste du réseau :

```bash
curl -X POST -H "Content-Type: application/json" -H "X-Cle-Lecteur: $(cat ~/sae502/.cle_lecteur)" \
     -d '{"capteur": true}' http://192.168.41.10:5000/api/lecteur/synchro
```

## Installation

Les deux Pi doivent avoir Internet : sur le réseau de l'IUT, seules les adresses données par DHCP
sortent. Garder le DHCP **et** l'adresse fixe (`nmcli con mod netplan-eth0 ipv4.method auto`).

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
bash ~/sae502/installer_mariadb.sh     # MariaDB + base + reprise de l'ancienne presences.db s'il y en a une
bash ~/sae502/installer_services.sh    # site au démarrage du Pi
cd ~/sae502 && venv/bin/python creer_admin.py   # si aucun compte administrateur n'existe encore
cat ~/sae502/.cle_lecteur              # clé à donner à la borne
```

**Borne (192.168.41.11)**, lecteur IBM branché en USB, écran tactile 3.5" enfiché sur les broches GPIO :

```bash
bash ~/sae502/installer_borne.sh http://192.168.41.10:5000 <clé>               # lecteur IBM + écran 3.5"
bash ~/sae502/installer_borne.sh http://192.168.41.10:5000 <clé> ibm hdmi      # écran HDMI à la place
bash ~/sae502/installer_borne.sh http://192.168.41.10:5000 <clé> aucun         # lettre seule, sans lecteur (test)
sudo reboot                                                                    # l'écran s'ouvre en plein écran
```

L'écran 3.5" (480×320, contrôleur ILI9486, tactile XPT2046, type « 3.5inch RPi LCD ») est activé dans
`/boot/firmware/config.txt` (bloc « borne SAE502 », overlay `piscreen` en mode DRM, paysage). Si un écran HDMI
est aussi branché, il est éteint pour que la page s'affiche sur le 3.5". Si le toucher tombe à côté
(axes inversés), relancer l'installation avec un autre réglage puis redémarrer, par exemple :
`TACTILE=invy bash ~/sae502/installer_borne.sh …` (essayer aussi `invx,invy`, `swapxy,invx`, `swapxy`).

## Mise à jour (sur chaque Pi)

```bash
bash ~/sae502/maj.sh
```

## Dépannage

- Serveur : `systemctl --user status presences-web --no-pager -n 20`
- Borne : `systemctl --user status presences-borne --no-pager -n 20`
- État de la borne vu par le serveur : page **Admin → Borne**.
- Emploi du temps pas à jour : **Admin → Import** affiche la dernière mise à jour ADE et son résultat ;
  bouton **Mettre à jour maintenant**. Un cours retiré d'ADE n'est supprimé que s'il est à venir, sans appel ni pointage.
- Écran de la borne : `http://127.0.0.1:8080` sur la borne (Alt+F4 pour quitter le plein écran).
- Écran 3.5" noir ou blanc : `wlr-randr` doit lister une sortie `SPI-1` ; sinon vérifier le bloc
  « borne SAE502 » de `/boot/firmware/config.txt` et `sudo dmesg | grep -i ili9486`.
- « Le serveur refuse la clé » : relancer `installer_borne.sh` avec la clé de **Admin → Borne**.
- Tester le lecteur IBM : `/usr/bin/python3 ~/sae502/test_lecteur_ibm.py info`.

## Sécurité en place

- Mots de passe hachés, accès par rôle, jeton CSRF, cookie de session HttpOnly / SameSite.
- Blocage 5 minutes après 5 échecs de connexion sur un identifiant ; pause de 30 s après 5 échecs à la borne.
- API de la borne protégée par une clé secrète (comparaison à temps constant), régénérable.
- L'écran de la borne n'écoute que sur la borne elle-même (`127.0.0.1`).
- Base MariaDB accessible seulement depuis le serveur (`localhost`), avec son propre utilisateur.
- Journal horodaté : connexions, appels, corrections, exports, comptes, lettres, empreintes.
- `.db_mariadb`, `.secret_key`, `.cle_lecteur`, `borne.env` ne sont jamais envoyés sur GitHub (`.gitignore`).

## Limites (prototype)

- L'empreinte n'est pas lisible : c'est un modèle opaque du lecteur UPEK, qui ne sert qu'avec ce lecteur.
- 26 personnes au maximum (une lettre chacune) : assez pour la démonstration. Pour une promo entière,
  un lecteur qui sait identifier seul (comme l'ancien module série) permettrait de se passer de la lettre.
- Serveur Flask en HTTP sur le réseau local : la clé de la borne et les sessions circulent en clair.
  Pour une mise en production, passer en HTTPS (gunicorn + nginx).
