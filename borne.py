"""Borne de pointage (2e Raspberry Pi, avec le lecteur d'empreintes IBM, un écran et un clavier),
lancée par systemd (presences-borne).

L'étudiant tape SA LETTRE (a, b, c…) au clavier, puis glisse son doigt sur le lecteur. L'écran est une page
web locale http://127.0.0.1:8080 affichée en plein écran par Chromium (mode kiosque). La borne ne garde aucune donnée sur les étudiants :
tout est sur le serveur (site Flask, app.py, base MariaDB).

- Toutes les secondes : POST /api/lecteur/synchro → le serveur dit s'il y a un appel en cours et donne la
  prochaine demande d'empreinte (seulement si un lecteur d'empreintes est branché).
- Lettre tapée : POST /api/lecteur/identite {"lettre"} → le serveur renvoie l'empreinte enregistrée pour
  cette lettre ; la puce du lecteur la compare au doigt glissé (oui / non) ; puis POST /api/lecteur/lecture
  {"lettre", "correspond"} → présent / en retard / refusé, affiché à l'écran.
- Serveur injoignable : pas de vérification possible (l'empreinte est sur le serveur) ; sans lecteur
  (LECTEUR=aucun), les lettres tapées sont gardées dans file_attente.json avec leur heure, puis renvoyées.

Lecteur IBM / UPEK TouchStrip (USB 0483:2016), piloté par libfprint : il sait seulement VÉRIFIER un doigt
contre un modèle donné, pas retrouver à qui appartient un doigt. D'où la lettre tapée avant le doigt.

Configuration (fichier borne.env, écrit par installer_borne.sh) :
  SERVEUR=http://192.168.41.10:5000   CLE_LECTEUR=…   LECTEUR=ibm|aucun   PORT_ECRAN=8080
"""
import base64
import json
import os
import queue
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

BASE = os.path.dirname(os.path.abspath(__file__))
SERVEUR = os.environ.get("SERVEUR", "http://127.0.0.1:5000").rstrip("/")
CLE = os.environ.get("CLE_LECTEUR", "")
LECTEUR = os.environ.get("LECTEUR", "ibm").strip().lower()
PORT_ECRAN = int(os.environ.get("PORT_ECRAN", "8080"))
FICHIER_ATTENTE = os.environ.get("FILE_ATTENTE", os.path.join(BASE, "file_attente.json"))
PAGE_ECRAN = os.path.join(BASE, "borne_ecran.html")
INTERVALLE_SYNCHRO = 1.0      # secondes entre deux synchros avec le serveur
ATTENTE_DOIGT = 20            # secondes pour glisser le doigt
DELAI_RESEAU = 4              # secondes avant d'abandonner une requête
RESULTAT_AFFICHE = 5          # secondes d'affichage du résultat avant de revenir au clavier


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
            return [l for l in json.load(fh) if "lettre" in l]   # les anciennes lectures sont abandonnées
    except (OSError, ValueError):
        return []


def ecrire_attente(lectures):
    tmp = FICHIER_ATTENTE + ".tmp"
    with open(tmp, "w") as fh:
        json.dump(lectures, fh)
    os.replace(tmp, FICHIER_ATTENTE)


def garder(lecture):
    lectures = lire_attente()
    lectures.append(lecture)
    ecrire_attente(lectures)
    journal(f"Serveur injoignable : lettre gardée ({len(lectures)} en attente)")


def vider_attente():
    """Renvoie les lettres gardées, la plus ancienne d'abord. L'âge permet au serveur de les dater."""
    lectures = lire_attente()
    while lectures:
        l = lectures[0]
        donnees = {"lettre": l["lettre"], "age": max(1, int(time.time() - l["instant"]))}
        if "correspond" in l:
            donnees["correspond"] = l["correspond"]
        try:
            journal("Rattrapage :", api("/api/lecteur/lecture", donnees).get("message"))
        except RequeteRefusee:
            journal("Rattrapage refusé par le serveur : lettre abandonnée")
        lectures.pop(0)
        ecrire_attente(lectures)


# ---------------------------------------------------------------- écran (page web locale en plein écran)
class Ecran:
    """Ce que la page affiche : saisie de la lettre, consigne en cours, ou résultat. Lu par la page toutes les 0,5 s."""

    def __init__(self):
        self._verrou = threading.Lock()
        self._etat = {"mode": "saisie", "titre": "", "message": "", "classe": "info",
                      "info": "Connexion au serveur…", "en_ligne": False, "empreinte": LECTEUR != "aucun"}
        self._jusqua = 0.0

    def afficher(self, mode, titre, message="", classe="info", duree=None):
        with self._verrou:
            self._etat.update(mode=mode, titre=titre, message=message, classe=classe)
            self._jusqua = time.monotonic() + duree if duree else 0.0

    def info(self, **champs):
        with self._verrou:
            self._etat.update(champs)

    def lire(self):
        with self._verrou:
            if self._jusqua and time.monotonic() > self._jusqua:
                self._etat.update(mode="saisie", titre="", message="", classe="info")
                self._jusqua = 0.0
            return dict(self._etat)


ECRAN = Ecran()
LETTRES = queue.Queue()   # lettres tapées sur la page, traités par la boucle principale (seule à piloter le lecteur)


class PageEcran(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def envoyer(self, code, type_, corps):
        self.send_response(code)
        self.send_header("Content-Type", type_)
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(corps)

    def do_GET(self):
        if self.path == "/etat":
            self.envoyer(200, "application/json", json.dumps(ECRAN.lire()).encode())
        elif self.path in ("/", "/index.html"):
            with open(PAGE_ECRAN, "rb") as fh:
                self.envoyer(200, "text/html; charset=utf-8", fh.read())
        else:
            self.envoyer(404, "text/plain", b"introuvable")

    def do_POST(self):
        if self.path != "/lettre":
            return self.envoyer(404, "text/plain", b"introuvable")
        try:
            longueur = min(int(self.headers.get("Content-Length") or 0), 1000)
            lettre = str(json.loads(self.rfile.read(longueur) or b"{}").get("lettre", "")).strip().lower()
        except ValueError:
            lettre = ""
        if len(lettre) != 1 or not "a" <= lettre <= "z":
            return self.envoyer(400, "application/json", b'{"erreur": "une lettre attendue"}')
        if ECRAN.lire()["mode"] != "saisie":
            return self.envoyer(409, "application/json", b'{"erreur": "borne occup\\u00e9e"}')
        ECRAN.afficher("occupe", "Vérification…")
        LETTRES.put(lettre)
        self.envoyer(202, "application/json", b"{}")


def demarrer_page():
    serveur = ThreadingHTTPServer(("127.0.0.1", PORT_ECRAN), PageEcran)
    threading.Thread(target=serveur.serve_forever, daemon=True).start()
    journal(f"Écran de la borne : http://127.0.0.1:{PORT_ECRAN}")


# ---------------------------------------------------------------- lecteur d'empreintes IBM (optionnel)
class LecteurIBM:
    """Lecteur IBM / UPEK TouchStrip (USB 0483:2016) piloté par libfprint (paquets gir1.2-fprint-2.0, python3-gi).
    La puce du lecteur fait tout (image, minuties, comparaison) : on n'obtient qu'un modèle opaque à
    l'enregistrement, et un oui / non à la vérification."""

    def __init__(self):
        import gi
        gi.require_version("FPrint", "2.0")
        from gi.repository import FPrint, Gio, GLib
        self.FPrint, self.Gio, self.GLib = FPrint, Gio, GLib
        self.ctx = FPrint.Context()   # à garder : s'il est libéré, libusb se ferme sous le lecteur ouvert
        self.ctx.enumerate()
        appareils = self.ctx.get_devices()
        if not appareils:
            raise RuntimeError("aucun lecteur USB 0483:2016 détecté")
        self.dev = appareils[0]
        self.dev.open_sync(None)
        self.etapes = self.dev.get_nr_enroll_stages()

    def fermer(self):
        try:
            self.dev.close_sync(None)
        except Exception:
            pass

    def _annulable(self, delai):
        c = self.Gio.Cancellable()
        minuteur = threading.Timer(delai, c.cancel)
        minuteur.start()
        return c, minuteur

    def _reessayer(self, err):
        """Balayage raté (trop court, doigt de travers…) : on peut recommencer."""
        return "retry" in (err.domain or "")

    def verifier(self, modele, consigne):
        """True / False, ou None si aucun doigt dans le temps imparti."""
        empreinte = self.FPrint.Print.deserialize(modele)
        for essai in range(3):
            c, minuteur = self._annulable(ATTENTE_DOIGT)
            try:
                correspond, _lu = self.dev.verify_sync(empreinte, c, None, None)
                return bool(correspond)
            except self.GLib.Error as err:
                if c.is_cancelled():
                    return None
                if not self._reessayer(err) or essai == 2:
                    raise
                consigne(self.CONSEILS.get(err.code, self.CONSEILS[0]))
            finally:
                minuteur.cancel()
        return None

    # Balayage raté pendant l'enregistrement : codes FP_DEVICE_RETRY de libfprint → conseil en français.
    CONSEILS = {0: "Balayage raté : recommence.",
                1: "Balayage trop court : pose le doigt plus haut et glisse jusqu'au bout.",
                2: "Doigt pas centré : glisse-le bien au milieu du lecteur.",
                3: "Retire ton doigt, puis glisse-le à nouveau.",
                4: "Trop rapide : glisse ton doigt plus lentement."}
    ESSAIS_ENREGISTREMENT = 5

    def enregistrer(self, nom, consigne):
        """Enregistre un doigt (plusieurs balayages). Renvoie le modèle (octets) ou None si temps écoulé.

        Le pilote upekts de libfprint 1.94 abandonne tout l'enregistrement quand le lecteur renvoie un code
        d'état qu'il ne connaît pas (« Unrecognised scan status code », par exemple 0x05 après un balayage
        raté) : on rouvre alors le lecteur et on recommence, au lieu d'échouer."""
        for essai in range(1, self.ESSAIS_ENREGISTREMENT + 1):
            modele = self.FPrint.Print.new(self.dev)
            modele.set_username(nom[:40])

            def progression(*args):
                etape = next((a for a in args if isinstance(a, int) and not isinstance(a, bool)), 0)
                erreur = next((a for a in args if isinstance(a, self.GLib.Error)), None)
                if erreur is not None:
                    consigne(self.CONSEILS.get(erreur.code, self.CONSEILS[0]))
                elif etape < self.etapes:
                    consigne(f"Balayage {etape}/{self.etapes} réussi : glisse encore le doigt.")
                else:
                    consigne("Dernier balayage réussi : enregistrement…")

            c, minuteur = self._annulable(ATTENTE_DOIGT * self.etapes)
            try:
                resultat = self.dev.enroll_sync(modele, c, progression, None)
                break
            except self.GLib.Error as err:
                if c.is_cancelled():
                    return None
                if "Unrecognised scan status" not in (err.message or "") or essai == self.ESSAIS_ENREGISTREMENT:
                    raise
                journal(f"Enregistrement : {err.message} (essai {essai}), on recommence")
                consigne(f"Balayage non reconnu par le lecteur : on recommence ({essai + 1}/{self.ESSAIS_ENREGISTREMENT}). "
                         "Glisse ton doigt à plat, régulièrement, de haut en bas.")
                self.fermer()               # le pilote a abandonné : on remet le lecteur à zéro
                self.dev.open_sync(None)
            finally:
                minuteur.cancel()
        donnees = resultat.serialize()
        if isinstance(donnees, tuple):
            donnees = next(x for x in donnees if not isinstance(x, bool))
        return bytes(donnees)


def ouvrir_lecteur():
    if LECTEUR == "ibm":
        return LecteurIBM()
    raise RuntimeError(f"LECTEUR={LECTEUR} inconnu (aucun ou ibm)")


# ---------------------------------------------------------------- lettre tapée, puis doigt
CLASSES = {"present": "ok", "retard": "ok", "controle": "ok", "deja": "info", "info": "info"}


def afficher_resultat(rep):
    classe = CLASSES.get(rep.get("type"), "ko")
    titre = {"ok": "C'est noté !", "info": "Déjà fait"}.get(classe, "Refusé")
    ECRAN.afficher("resultat", titre, rep.get("message") or "", classe, RESULTAT_AFFICHE)
    journal(rep.get("message"))


def traiter_lettre(lecteur, lettre):
    instant = time.time()
    try:
        if lecteur is None:
            afficher_resultat(api("/api/lecteur/lecture", {"lettre": lettre, "age": 0}))
            return
        ident = api("/api/lecteur/identite", {"lettre": lettre})
        if not ident.get("ok"):
            ECRAN.afficher("resultat", "Refusé", ident.get("message") or "Lettre inconnue.", "ko", RESULTAT_AFFICHE)
            return
        ECRAN.afficher("doigt", f"Lettre {lettre.upper()} : {ident.get('prenom') or ident.get('nom')}",
                       "Glisse ton doigt sur le lecteur, de haut en bas.")
        correspond = lecteur.verifier(base64.b64decode(ident["modele"]),
                                      lambda m: ECRAN.afficher("doigt", "Encore une fois", m, "ko"))
        if correspond is None:
            ECRAN.afficher("resultat", "Temps écoulé", "Aucun doigt détecté : retape ta lettre.", "ko", RESULTAT_AFFICHE)
            return
        afficher_resultat(api("/api/lecteur/lecture", {"lettre": lettre, "correspond": correspond, "age": 0}))
    except RequeteRefusee:
        ECRAN.afficher("resultat", "Refusé", "Le serveur refuse cette lettre.", "ko", RESULTAT_AFFICHE)
    except ServeurInjoignable:
        if lecteur is None:
            garder({"lettre": lettre, "instant": instant})
            ECRAN.afficher("resultat", "Lettre gardée", "Serveur injoignable : ta lettre est gardée et sera envoyée "
                           "dès que possible.", "info", RESULTAT_AFFICHE)
        else:
            ECRAN.afficher("resultat", "Serveur injoignable", "Réessaie dans un instant.", "ko", RESULTAT_AFFICHE)


# ---------------------------------------------------------------- demandes envoyées par le site
def etape(d, message):
    ECRAN.afficher("occupe", d["titre_ecran"], message)
    try:
        return api(f"/api/lecteur/demande/{d['id']}/etape", {"message": message}).get("continuer", False)
    except ServeurInjoignable:
        return True


def fin(d, statut, **champs):
    rep = api(f"/api/lecteur/demande/{d['id']}/fin", {"statut": statut, **champs})
    journal(f"Demande {d['id']} ({d['type']}) : {rep.get('message')}")
    classe = "ok" if rep.get("statut") == "ok" else "ko"
    ECRAN.afficher("resultat", d["titre_ecran"], rep.get("message") or "", classe, RESULTAT_AFFICHE)
    return rep


def traiter_demande(lecteur, d):
    """Enregistrement d'une empreinte (admin) ou connexion au site par empreinte."""
    try:
        if d["type"] == "enrolement":
            d["titre_ecran"] = f"Enregistrement : {d['nom']}"
            etape(d, f"Glisse le doigt {lecteur.etapes} fois sur le lecteur")
            modele = lecteur.enregistrer(d["nom"], lambda m: etape(d, m))
            if modele is None:
                fin(d, "expire")
            else:
                fin(d, "ok", modele=base64.b64encode(modele).decode())
        else:
            d["titre_ecran"] = f"Connexion au site : {d['identifiant']}"
            etape(d, "Glisse ton doigt sur le lecteur")
            correspond = lecteur.verifier(base64.b64decode(d["modele"]), lambda m: etape(d, m))
            if correspond is None:
                fin(d, "expire")
            else:
                fin(d, "ok", correspond=correspond)
    except (ServeurInjoignable, RequeteRefusee) as err:
        journal(f"Demande {d['id']} abandonnée : {err}")
        ECRAN.afficher("saisie", "")
    except Exception as err:
        try:
            fin(d, "echec", message=f"Erreur du lecteur : {err}")
        except (ServeurInjoignable, RequeteRefusee):
            pass
        raise


# ---------------------------------------------------------------- boucle principale
def main():
    if not CLE:
        raise SystemExit("CLE_LECTEUR manquante : lance installer_borne.sh avec l'adresse du serveur et la clé")
    journal(f"Borne démarrée (serveur {SERVEUR}, lecteur d'empreintes : {LECTEUR})")
    demarrer_page()
    lecteur, erreur_lecteur, dernier_essai = None, "", 0.0
    derniere_synchro, hors_ligne = 0.0, False
    while True:
        try:
            if LECTEUR != "aucun" and lecteur is None and time.monotonic() - dernier_essai > 10:
                dernier_essai = time.monotonic()
                try:
                    lecteur = ouvrir_lecteur()
                    erreur_lecteur = ""
                    journal("Lecteur d'empreintes connecté")
                except Exception as err:  # débranché, droits USB, paquets manquants…
                    erreur_lecteur = f"Lecteur d'empreintes non détecté ({err})"[:200]
            if time.monotonic() - derniere_synchro >= INTERVALLE_SYNCHRO:
                derniere_synchro = time.monotonic()
                pret = LECTEUR == "aucun" or lecteur is not None
                try:
                    rep = api("/api/lecteur/synchro", {
                        "capteur": pret, "empreinte": lecteur is not None, "message": erreur_lecteur,
                        "en_attente": len(lire_attente()), "occupe": ECRAN.lire()["mode"] != "saisie"})
                    if hors_ligne:
                        journal("Serveur de nouveau joignable")
                        hors_ligne = False
                    ECRAN.info(info=rep.get("message") or "", en_ligne=True, empreinte=lecteur is not None)
                    vider_attente()
                    if lecteur is not None and rep.get("demande"):
                        traiter_demande(lecteur, rep["demande"])
                        continue
                except RequeteRefusee as err:
                    journal("Synchro refusée par le serveur :", err)
                except ServeurInjoignable as err:
                    if not hors_ligne:
                        journal(f"Serveur injoignable ({err})")
                        hors_ligne = True
                    ECRAN.info(info="Serveur injoignable : pointage impossible pour l'instant.",
                               en_ligne=False)
            try:
                lettre = LETTRES.get(timeout=0.2)
            except queue.Empty:
                continue
            traiter_lettre(lecteur, lettre)
        except Exception as err:
            journal("Erreur :", repr(err))
            ECRAN.afficher("resultat", "Erreur", "Problème sur la borne : réessaie.", "ko", RESULTAT_AFFICHE)
            if lecteur is not None:
                lecteur.fermer()
                lecteur = None
            time.sleep(2)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        journal("Arrêt")
