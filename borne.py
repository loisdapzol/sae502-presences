"""Borne d'empreintes (2e Raspberry Pi, avec le capteur), lancée par systemd (presences-borne).

Elle ne garde aucune donnée sur les étudiants : tout est sur le serveur (site Flask, app.py).
- Toutes les secondes : POST /api/lecteur/synchro → le serveur dit s'il y a un appel en cours
  (lire les doigts) et donne la prochaine demande d'empreinte (enregistrement ou connexion au site).
- Doigt posé pendant un appel : POST /api/lecteur/lecture avec la position trouvée dans le capteur.
- Serveur injoignable : les lectures sont gardées dans file_attente.json avec leur heure, puis renvoyées.

Configuration (fichier borne.env, écrit par installer_borne.sh) :
  SERVEUR=http://192.168.41.10:5000   CLE_LECTEUR=…   LECTEUR_PORT=/dev/ttyUSB0
"""
import json
import os
import time
import urllib.error
import urllib.request
from datetime import datetime

BASE = os.path.dirname(os.path.abspath(__file__))
SERVEUR = os.environ.get("SERVEUR", "http://127.0.0.1:5000").rstrip("/")
CLE = os.environ.get("CLE_LECTEUR", "")
PORT = os.environ.get("LECTEUR_PORT", "/dev/ttyUSB0")
VITESSE = int(os.environ.get("LECTEUR_VITESSE", "57600"))
FICHIER_ATTENTE = os.environ.get("FILE_ATTENTE", os.path.join(BASE, "file_attente.json"))
INTERVALLE_SYNCHRO = 1.0      # secondes entre deux synchros avec le serveur
PAUSE_APRES_DOIGT = 1.5       # secondes, le temps de retirer le doigt
ATTENTE_DOIGT = 30            # secondes pour poser (ou retirer) le doigt lors d'une demande
DELAI_RESEAU = 4              # secondes avant d'abandonner une requête
HORS_LIGNE_MAX = 3 * 3600     # serveur injoignable : on continue de lire au plus 3 h sur le dernier état connu


def journal(*morceaux):
    print(datetime.now().strftime("%H:%M:%S"), *morceaux, flush=True)


# ---------------------------------------------------------------- dialogue avec le serveur
class ServeurInjoignable(Exception):
    pass


class RequeteRefusee(Exception):
    """Le serveur a répondu mais refuse la requête (données invalides) : inutile de la renvoyer."""


def api(chemin, donnees=None):
    """POST JSON vers le serveur, avec la clé. Lève ServeurInjoignable si le réseau ou le serveur ne répond pas."""
    corps = json.dumps(donnees or {}).encode()
    req = urllib.request.Request(SERVEUR + chemin, data=corps, method="POST", headers={
        "Content-Type": "application/json", "X-Cle-Lecteur": CLE})
    try:
        with urllib.request.urlopen(req, timeout=DELAI_RESEAU) as r:
            return json.loads(r.read().decode() or "{}")
    except urllib.error.HTTPError as err:
        if err.code == 401:
            journal("Le serveur refuse la clé de la borne : relance installer_borne.sh avec la bonne clé")
        if err.code in (400, 404):
            raise RequeteRefusee(f"HTTP {err.code}") from err
        raise ServeurInjoignable(f"HTTP {err.code}") from err
    except (urllib.error.URLError, OSError, ValueError) as err:
        raise ServeurInjoignable(str(err)) from err


# ---------------------------------------------------------------- file d'attente hors ligne
def lire_attente():
    try:
        with open(FICHIER_ATTENTE) as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return []


def ecrire_attente(lectures):
    tmp = FICHIER_ATTENTE + ".tmp"
    with open(tmp, "w") as fh:
        json.dump(lectures, fh)
    os.replace(tmp, FICHIER_ATTENTE)


def garder(position, instant):
    lectures = lire_attente()
    lectures.append({"position": position, "instant": instant})
    ecrire_attente(lectures)
    journal(f"Serveur injoignable : lecture gardée ({len(lectures)} en attente)")


def vider_attente():
    """Renvoie les lectures gardées, la plus ancienne d'abord. L'âge permet au serveur de les dater."""
    lectures = lire_attente()
    while lectures:
        l = lectures[0]
        try:
            rep = api("/api/lecteur/lecture", {"position": l["position"], "age": int(time.time() - l["instant"])})
            journal("Rattrapage :", rep.get("message"))
        except RequeteRefusee:
            journal("Rattrapage refusé par le serveur : lecture abandonnée")
        lectures.pop(0)
        ecrire_attente(lectures)


# ---------------------------------------------------------------- capteur
def ouvrir_capteur():
    from pyfingerprint.pyfingerprint import PyFingerprint
    capteur = PyFingerprint(PORT, VITESSE, 0xFFFFFFFF, 0x00000000)
    if not capteur.verifyPassword():
        raise RuntimeError("le capteur refuse le mot de passe")
    return capteur


def position_libre(capteur, prises):
    """Première position vide dans le capteur ET pas déjà attribuée dans la base du serveur."""
    prises = set(prises)
    capacite = capteur.getStorageCapacity()
    for page in range((capacite + 255) // 256):
        for i, occupee in enumerate(capteur.getTemplateIndex(page)):
            pos = page * 256 + i
            if pos < capacite and not occupee and pos not in prises:
                return pos
    raise RuntimeError("capteur plein")


def effacer(capteur, position):
    if position is None:
        return
    try:
        capteur.deleteTemplate(int(position))
        journal(f"Empreinte n° {position} effacée du capteur")
    except Exception as err:
        journal(f"Empreinte n° {position} non effacée :", repr(err))


# ---------------------------------------------------------------- demandes du site (enregistrement, connexion)
class DemandeArretee(Exception):
    """Annulée depuis le site, terminée par le serveur, ou temps écoulé."""


def etape(d, message=None):
    if not api(f"/api/lecteur/demande/{d['id']}/etape", {"message": message}).get("continuer"):
        raise DemandeArretee()
    if message:
        journal(f"Demande {d['id']} : {message}")


def fin(d, statut, **champs):
    rep = api(f"/api/lecteur/demande/{d['id']}/fin", {"statut": statut, **champs})
    journal(f"Demande {d['id']} ({d['type']}) : {rep.get('message')}")
    return rep


def attendre(capteur, d, doigt_pose):
    """Attend que le doigt soit posé (doigt_pose=True) ou retiré, en vérifiant chaque seconde
    auprès du serveur que la demande n'a pas été annulée."""
    limite, verif = time.monotonic() + ATTENTE_DOIGT, time.monotonic()
    while capteur.readImage() != doigt_pose:
        if time.monotonic() > limite:
            fin(d, "expire", message="Temps écoulé : aucun doigt détecté.")
            raise DemandeArretee()
        if time.monotonic() - verif > 1:
            verif = time.monotonic()
            etape(d)
        time.sleep(0.1)


def enrolement(capteur, d):
    etape(d, "Pose le doigt sur le lecteur")
    attendre(capteur, d, True)
    capteur.convertImage(0x01)
    deja, _score = capteur.searchTemplate()
    if deja >= 0:   # déjà dans le capteur : le serveur dit s'il est libre ou à quelqu'un d'autre
        rep = fin(d, "ok", position=deja, deja=True)
        effacer(capteur, rep.get("effacer"))
        return
    etape(d, "Retire le doigt…")
    attendre(capteur, d, False)
    etape(d, "Repose le même doigt")
    attendre(capteur, d, True)
    capteur.convertImage(0x02)
    if capteur.compareCharacteristics() == 0:
        fin(d, "echec", message="Les deux lectures ne correspondent pas : recommence avec le même doigt.")
        return
    capteur.createTemplate()
    position = position_libre(capteur, d.get("positions_prises") or [])
    capteur.storeTemplate(position, 0x01)
    rep = fin(d, "ok", position=position, deja=False)
    if rep.get("statut") != "ok":
        effacer(capteur, position)   # le serveur a refusé : on ne garde pas une empreinte orpheline
    effacer(capteur, rep.get("effacer") if rep.get("effacer") != position else None)


def connexion(capteur, d):
    etape(d, "Pose ton doigt sur le lecteur")
    attendre(capteur, d, True)
    capteur.convertImage(0x01)
    position, _score = capteur.searchTemplate()
    fin(d, "ok", position=position)


def traiter_demande(capteur, d):
    try:
        (enrolement if d["type"] == "enrolement" else connexion)(capteur, d)
    except DemandeArretee:
        journal(f"Demande {d['id']} arrêtée (annulée ou temps écoulé)")
    except (ServeurInjoignable, RequeteRefusee):
        journal(f"Demande {d['id']} abandonnée : le serveur ne répond pas")
    except Exception:
        try:
            fin(d, "echec", message="Erreur du lecteur, réessaie.")
        except (ServeurInjoignable, RequeteRefusee):
            pass
        raise
    time.sleep(PAUSE_APRES_DOIGT)


# ---------------------------------------------------------------- boucle principale
def lire_doigt(capteur):
    """Doigt posé pendant un appel : envoie sa position au serveur (ou la garde si le serveur est injoignable)."""
    capteur.convertImage(0x01)
    position, _score = capteur.searchTemplate()
    instant = time.time()
    try:
        vider_attente()
        rep = api("/api/lecteur/lecture", {"position": position, "age": 0})
        journal(rep.get("message"))
    except RequeteRefusee:
        journal("Lecture refusée par le serveur")
    except ServeurInjoignable:
        garder(position, instant)
    time.sleep(PAUSE_APRES_DOIGT)


def main():
    if not CLE:
        raise SystemExit("CLE_LECTEUR manquante : lance installer_borne.sh avec l'adresse du serveur et la clé")
    journal(f"Borne démarrée (serveur {SERVEUR}, capteur {PORT})")
    capteur, erreur_capteur = None, ""
    lire, derniere_synchro, dernier_succes, hors_ligne = False, 0.0, time.monotonic(), False
    while True:
        try:
            if capteur is None:
                try:
                    capteur = ouvrir_capteur()
                    erreur_capteur = ""
                    journal("Capteur connecté")
                except Exception as err:  # câble débranché, mauvais port, droits…
                    erreur_capteur = f"Capteur non détecté sur {PORT} : vérifie le câble USB ({err.__class__.__name__})"
            if time.monotonic() - derniere_synchro >= INTERVALLE_SYNCHRO:
                derniere_synchro = time.monotonic()
                try:
                    rep = api("/api/lecteur/synchro", {"capteur": capteur is not None, "message": erreur_capteur,
                                                       "en_attente": len(lire_attente())})
                    if hors_ligne:
                        journal("Serveur de nouveau joignable")
                        hors_ligne = False
                    dernier_succes = time.monotonic()
                    lire = bool(rep.get("appel_en_cours"))
                    vider_attente()
                    if capteur is not None and rep.get("demande"):
                        traiter_demande(capteur, rep["demande"])
                        continue
                except RequeteRefusee as err:
                    journal("Synchro refusée par le serveur :", err)
                except ServeurInjoignable as err:
                    if not hors_ligne:
                        journal(f"Serveur injoignable ({err}) : la borne garde les pointages")
                        hors_ligne = True
                    if time.monotonic() - dernier_succes > HORS_LIGNE_MAX:
                        lire = False
            if capteur is None:
                time.sleep(5)
                continue
            if lire and capteur.readImage():
                lire_doigt(capteur)
            else:
                time.sleep(0.1)
        except Exception as err:
            journal("Erreur capteur :", repr(err))
            capteur = None
            time.sleep(3)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        journal("Arrêt")
