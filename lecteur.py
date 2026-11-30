"""Service lecteur d'empreintes (tourne en permanence sur le Pi, lancé par systemd).

Il ne lit le capteur que pendant un appel ouvert par un enseignant depuis le site,
et enregistre chaque doigt reconnu comme pointage du cours de cet appel.
Il traite aussi les demandes envoyées par le site (table lecteur_demande) :
- « enrolement » : l'admin enregistre l'empreinte d'un étudiant depuis la page Étudiants ;
- « connexion » : un étudiant se connecte au site avec son empreinte.
"""
import os
import sqlite3
import time
from datetime import datetime, timedelta

BASE = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.environ.get("PRESENCES_DB", os.path.join(BASE, "presences.db"))
PORT = os.environ.get("LECTEUR_PORT", "/dev/ttyUSB0")
VITESSE = int(os.environ.get("LECTEUR_VITESSE", "57600"))
SEUIL_RETARD = timedelta(minutes=10)    # après le début du cours (ou de l'appel s'il a été lancé en retard)
FERMETURE_AUTO = timedelta(minutes=15)  # l'appel se ferme seul 15 min après la fin du cours
PAUSE_APRES_DOIGT = 1.5                 # secondes, le temps de retirer le doigt
ATTENTE_DOIGT = 30                      # secondes pour poser (ou retirer) le doigt lors d'une demande


def journal(*morceaux):
    print(datetime.now().strftime("%H:%M:%S"), *morceaux, flush=True)


def connexion():
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    return conn


db = connexion()


def maintenant():
    return datetime.now().replace(microsecond=0)


def attendre_base():
    """Le site crée les tables au démarrage : on attend qu'elles existent."""
    while True:
        try:
            db.execute("SELECT 1 FROM appel LIMIT 1")
            db.execute("SELECT 1 FROM lecteur_etat LIMIT 1")
            db.execute("SELECT 1 FROM lecteur_demande LIMIT 1")
            return
        except sqlite3.OperationalError:
            journal("Base pas encore prête, nouvel essai dans 3 s")
            time.sleep(3)


_derniere_maj = 0.0


def etat(connecte, message, forcer=False):
    """Signale au site que le service tourne (toutes les 2 s au plus)."""
    global _derniere_maj
    if not forcer and time.monotonic() - _derniere_maj < 2:
        return
    _derniere_maj = time.monotonic()
    db.execute("INSERT INTO lecteur_etat (id, maj, connecte, message) VALUES (1, ?, ?, ?) "
               "ON CONFLICT(id) DO UPDATE SET maj = excluded.maj, connecte = excluded.connecte, "
               "message = excluded.message", (maintenant().isoformat(), int(connecte), message))
    db.commit()


def evenement(seance_id, etudiant_id, type_, message):
    db.execute("INSERT INTO lecteur_evenement (horodatage, seance_id, etudiant_id, type, message) "
               "VALUES (?, ?, ?, ?, ?)", (maintenant().isoformat(), seance_id, etudiant_id, type_, message))
    db.commit()
    journal(message)


def ancetres(groupe):
    parents = {r["nom"]: r["parent"] for r in db.execute("SELECT nom, parent FROM groupe")}
    vus, courant = set(), groupe
    while courant and courant not in vus:
        vus.add(courant)
        courant = parents.get(courant)
    return vus


def concerne(groupes_cours, groupe_etudiant):
    gs = [x.strip() for x in (groupes_cours or "").split(",") if x.strip()]
    return not gs or bool(set(gs) & ancetres(groupe_etudiant))


def appel_en_cours():
    a = db.execute(
        "SELECT a.id, a.seance_id, a.ouvert_le, s.debut, s.fin, s.salle, s.groupe, s.intitule "
        "FROM appel a JOIN seance s ON s.id = a.seance_id WHERE a.actif = 1 ORDER BY a.id DESC LIMIT 1"
    ).fetchone()
    if a and datetime.fromisoformat(a["fin"]) + FERMETURE_AUTO < maintenant():
        db.execute("UPDATE appel SET actif = 0, ferme_le = ?, ferme_par = 'automatique' WHERE id = ?",
                   (maintenant().isoformat(), a["id"]))
        db.commit()
        journal("Appel fermé automatiquement (cours terminé)")
        return None
    return a


def ouvrir_capteur():
    from pyfingerprint.pyfingerprint import PyFingerprint
    capteur = PyFingerprint(PORT, VITESSE, 0xFFFFFFFF, 0x00000000)
    if not capteur.verifyPassword():
        raise RuntimeError("le capteur refuse le mot de passe")
    return capteur


def traiter_doigt(capteur, a):
    capteur.convertImage(0x01)
    position, _score = capteur.searchTemplate()
    sid = a["seance_id"]
    if position == -1:
        evenement(sid, None, "inconnu", "Empreinte inconnue : réessaie ou va voir l'enseignant")
        return
    e = db.execute("SELECT * FROM etudiant WHERE empreinte_id = ?", (position,)).fetchone()
    if e is None:
        evenement(sid, None, "inconnu", f"Empreinte n° {position} enregistrée mais liée à aucun étudiant")
        return
    nom = f"{e['prenom']} {e['nom']}"
    if db.execute("SELECT 1 FROM pointage WHERE etudiant_id = ? AND seance_id = ?", (e["id"], sid)).fetchone():
        evenement(sid, e["id"], "deja", f"{nom} : déjà pointé")
        return
    if not concerne(a["groupe"], e["groupe"]):
        evenement(sid, e["id"], "refus", f"{nom} n'est pas inscrit à ce cours (groupe {e['groupe'] or '—'})")
        return
    now = maintenant()
    reference = max(datetime.fromisoformat(a["debut"]), datetime.fromisoformat(a["ouvert_le"]))
    statut = "present" if now <= reference + SEUIL_RETARD else "retard"
    db.execute("INSERT INTO pointage (etudiant_id, seance_id, salle, horodatage, statut) VALUES (?, ?, ?, ?, ?)",
               (e["id"], sid, a["salle"], now.isoformat(), statut))
    db.commit()
    evenement(sid, e["id"], statut, f"{nom} : {'présent' if statut == 'present' else 'en retard'}")


# ---------------------------------------------------------------- demandes envoyées par le site
class DemandeArretee(Exception):
    """La demande a été annulée depuis le site ou le temps est écoulé."""


def prendre_demande():
    d = db.execute("SELECT * FROM lecteur_demande WHERE statut = 'attente' ORDER BY id LIMIT 1").fetchone()
    if d is None:
        return None
    pris = db.execute("UPDATE lecteur_demande SET statut = 'en_cours' WHERE id = ? AND statut = 'attente'",
                      (d["id"],)).rowcount
    db.commit()
    return d if pris else None


def etape(d, message):
    db.execute("UPDATE lecteur_demande SET etape = ? WHERE id = ?", (message, d["id"]))
    db.commit()
    etat(True, message, forcer=True)


def terminer(d, statut, message, **champs):
    cols = "".join(f", {c} = ?" for c in champs)
    db.execute(f"UPDATE lecteur_demande SET statut = ?, etape = ?, termine_le = ?{cols} "
               f"WHERE id = ? AND statut = 'en_cours'",
               (statut, message, maintenant().isoformat(), *champs.values(), d["id"]))
    db.commit()
    journal(f"Demande {d['id']} ({d['type']}) : {message}")


def verifier_toujours_active(d, limite):
    r = db.execute("SELECT statut FROM lecteur_demande WHERE id = ?", (d["id"],)).fetchone()
    if r is None or r["statut"] != "en_cours":
        raise DemandeArretee()
    if time.monotonic() > limite:
        terminer(d, "expire", "Temps écoulé : aucun doigt détecté.")
        raise DemandeArretee()


def attendre_doigt(capteur, d):
    limite = time.monotonic() + ATTENTE_DOIGT
    while not capteur.readImage():
        verifier_toujours_active(d, limite)
        time.sleep(0.1)


def attendre_retrait(capteur, d):
    limite = time.monotonic() + ATTENTE_DOIGT
    while capteur.readImage():
        verifier_toujours_active(d, limite)
        time.sleep(0.1)


def position_libre(capteur):
    """Première position vide dans le capteur ET pas déjà attribuée dans la base."""
    prises = {r[0] for r in db.execute("SELECT empreinte_id FROM etudiant")}
    capacite = capteur.getStorageCapacity()
    for page in range((capacite + 255) // 256):
        for i, occupee in enumerate(capteur.getTemplateIndex(page)):
            pos = page * 256 + i
            if pos < capacite and not occupee and pos not in prises:
                return pos
    raise RuntimeError("capteur plein")


def associer(capteur, d, position):
    """Pour un étudiant déjà inscrit : remplace son ancienne empreinte par la nouvelle."""
    if d["etudiant_id"] is None:
        return
    e = db.execute("SELECT * FROM etudiant WHERE id = ?", (d["etudiant_id"],)).fetchone()
    if e is None:
        return
    ancienne = e["empreinte_id"]
    db.execute("UPDATE etudiant SET empreinte_id = ? WHERE id = ?", (position, e["id"]))
    db.commit()
    if ancienne is not None and ancienne != position:
        try:
            capteur.deleteTemplate(ancienne)
        except Exception as err:
            journal(f"Ancienne empreinte n° {ancienne} non effacée du capteur :", repr(err))


def enrolement(capteur, d):
    etape(d, "Pose le doigt sur le lecteur")
    attendre_doigt(capteur, d)
    capteur.convertImage(0x01)
    deja, _score = capteur.searchTemplate()
    if deja >= 0:
        e = db.execute("SELECT * FROM etudiant WHERE empreinte_id = ?", (deja,)).fetchone()
        if e is not None and e["id"] != d["etudiant_id"]:
            terminer(d, "echec", f"Ce doigt est déjà enregistré pour {e['prenom']} {e['nom']} (position {deja}).")
            return
        associer(capteur, d, deja)   # empreinte déjà dans le capteur mais libre : on la réutilise
        terminer(d, "ok", f"Empreinte déjà présente dans le capteur : position {deja} réutilisée.", position=deja)
        return
    etape(d, "Retire le doigt…")
    attendre_retrait(capteur, d)
    etape(d, "Repose le même doigt")
    attendre_doigt(capteur, d)
    capteur.convertImage(0x02)
    if capteur.compareCharacteristics() == 0:
        terminer(d, "echec", "Les deux lectures ne correspondent pas : recommence avec le même doigt.")
        return
    capteur.createTemplate()
    position = position_libre(capteur)
    capteur.storeTemplate(position, 0x01)
    associer(capteur, d, position)
    terminer(d, "ok", f"Empreinte enregistrée (position {position}).", position=position)


def connexion_empreinte(capteur, d):
    etape(d, "Pose ton doigt sur le lecteur")
    attendre_doigt(capteur, d)
    capteur.convertImage(0x01)
    position, _score = capteur.searchTemplate()
    e = db.execute("SELECT * FROM etudiant WHERE empreinte_id = ?", (position,)).fetchone() \
        if position >= 0 else None
    if e is None:
        terminer(d, "echec", "Empreinte inconnue : réessaie ou connecte-toi avec ton mot de passe.")
        return
    terminer(d, "ok", "Empreinte reconnue.", resultat_etudiant_id=e["id"])


def traiter_demande(capteur, d):
    try:
        if d["type"] == "enrolement":
            enrolement(capteur, d)
        else:
            connexion_empreinte(capteur, d)
    except DemandeArretee:
        journal(f"Demande {d['id']} arrêtée (annulée ou temps écoulé)")
    except Exception:
        terminer(d, "echec", "Erreur du lecteur, réessaie.")
        raise
    time.sleep(PAUSE_APRES_DOIGT)


def main():
    attendre_base()
    journal(f"Service lecteur démarré (capteur {PORT}, base {DB_PATH})")
    capteur = None
    while True:
        try:
            if capteur is None:
                try:
                    capteur = ouvrir_capteur()
                    journal("Capteur connecté")
                    etat(True, "Lecteur prêt", forcer=True)
                except Exception as err:  # câble débranché, mauvais port, droits…
                    etat(False, f"Lecteur non détecté sur {PORT} : vérifie le câble USB ({err.__class__.__name__})",
                         forcer=True)
                    time.sleep(5)
                    continue
            d = prendre_demande()
            if d is not None:
                traiter_demande(capteur, d)
                continue
            a = appel_en_cours()
            if a is None:
                etat(True, "Lecteur prêt, en attente d'un appel")
                time.sleep(0.5)
                continue
            etat(True, f"Appel en cours : {a['intitule'] or 'cours'} ({a['salle']})")
            if capteur.readImage():
                traiter_doigt(capteur, a)
                time.sleep(PAUSE_APRES_DOIGT)
            else:
                time.sleep(0.1)
        except sqlite3.OperationalError as err:
            journal("Base occupée :", err)
            time.sleep(1)
        except Exception as err:
            journal("Erreur capteur :", repr(err))
            capteur = None
            etat(False, "Erreur de lecture, reconnexion au capteur…", forcer=True)
            time.sleep(3)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        journal("Arrêt")
