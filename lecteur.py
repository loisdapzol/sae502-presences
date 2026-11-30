"""Service lecteur d'empreintes (tourne en permanence sur le Pi, lancé par systemd).

- Ouvre tout seul l'appel de chaque cours (AVANCE_APPEL avant le début) et le ferme
  15 min après la fin : l'enseignant n'a rien à lancer.
- Pendant un appel, chaque doigt reconnu est enregistré comme pointage du cours de l'étudiant,
  « présent » ou « en retard » selon le seuil choisi par l'enseignant (page Appel du site).
- Traite les demandes envoyées par le site (table lecteur_demande) :
  « enrolement » : enregistrer l'empreinte d'un étudiant, d'un enseignant ou d'un admin ;
  « connexion »  : se connecter au site avec son empreinte.
- Cours en autonomie (sans enseignant, ou « autonomie » dans l'intitulé) : des contrôles de présence
  sont tirés au hasard pendant le cours (1 par heure, 5 min chacun) ; les étudiants doivent reposer
  leur doigt pendant le contrôle. Pendant un appel, la personne doit
                   d'abord écrire son identifiant : le doigt ne connecte que si c'est le sien,
                   et il compte quand même pour le pointage.
"""
import os
import random
import sqlite3
import time
from datetime import datetime, timedelta

BASE = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.environ.get("PRESENCES_DB", os.path.join(BASE, "presences.db"))
PORT = os.environ.get("LECTEUR_PORT", "/dev/ttyUSB0")
VITESSE = int(os.environ.get("LECTEUR_VITESSE", "57600"))
SEUIL_RETARD_DEFAUT = 10                # minutes, si l'enseignant n'a rien choisi
AVANCE_APPEL = timedelta(minutes=10)    # l'appel s'ouvre tout seul 10 min avant le début du cours
FERMETURE_AUTO = timedelta(minutes=15)  # et se ferme 15 min après la fin
PAUSE_APRES_DOIGT = 1.5                 # secondes, le temps de retirer le doigt
ATTENTE_DOIGT = 30                      # secondes pour poser (ou retirer) le doigt lors d'une demande
DUREE_CONTROLE = timedelta(minutes=5)   # cours en autonomie : durée d'un contrôle aléatoire
MARGE_DEBUT_CONTROLE = timedelta(minutes=15)  # pas de contrôle dans les 15 premières minutes
MARGE_FIN_CONTROLE = timedelta(minutes=10)    # ni dans les 10 dernières
HASARD = random.SystemRandom()          # horaires imprévisibles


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
    """Le site crée les tables et colonnes au démarrage : on attend qu'elles existent."""
    while True:
        try:
            db.execute("SELECT 1 FROM appel LIMIT 1")
            db.execute("SELECT 1 FROM lecteur_etat LIMIT 1")
            db.execute("SELECT identifiant, utilisateur_id, resultat_utilisateur_id FROM lecteur_demande LIMIT 1")
            db.execute("SELECT empreinte_id, seuil_retard, enseignant_ade FROM utilisateur LIMIT 1")
            db.execute("SELECT 1 FROM controle_pointage LIMIT 1")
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


# ---------------------------------------------------------------- appels automatiques
_dernier_controle = 0.0


def gerer_appels():
    """Toutes les 5 s : ferme les appels des cours finis, ouvre ceux des cours qui commencent.
    Un cours dont l'appel a déjà été ouvert (puis fermé par l'enseignant) n'est pas rouvert."""
    global _dernier_controle
    if time.monotonic() - _dernier_controle < 5:
        return
    _dernier_controle = time.monotonic()
    now = maintenant()
    db.execute("UPDATE appel SET actif = 0, ferme_le = ?, ferme_par = 'automatique' "
               "WHERE actif = 1 AND seance_id IN (SELECT id FROM seance WHERE fin < ?)",
               (now.isoformat(), (now - FERMETURE_AUTO).isoformat()))
    ouverts = db.execute(
        "INSERT INTO appel (seance_id, ouvert_par, ouvert_le, actif) "
        "SELECT s.id, 'automatique', ?, 1 FROM seance s WHERE s.debut <= ? AND s.fin > ? "
        "AND NOT EXISTS (SELECT 1 FROM appel a WHERE a.seance_id = s.id)",
        (now.isoformat(), (now + AVANCE_APPEL).isoformat(), now.isoformat())).rowcount
    db.commit()
    if ouverts:
        journal(f"{ouverts} appel(s) ouvert(s) automatiquement")
    planifier_controles()


def est_autonomie(intitule, enseignant):
    return "autonom" in (intitule or "").lower() or not (enseignant or "").strip()


def planifier_controles():
    """Cours en autonomie dont l'appel est ouvert : tire au hasard les horaires des contrôles
    (1 par heure de cours, chacun dans sa tranche, jamais au tout début ni à la toute fin)."""
    for s in db.execute("SELECT s.* FROM appel a JOIN seance s ON s.id = a.seance_id WHERE a.actif = 1 "
                        "AND NOT EXISTS (SELECT 1 FROM controle c WHERE c.seance_id = s.id)").fetchall():
        if not est_autonomie(s["intitule"], s["enseignant"]):
            continue
        debut, fin = datetime.fromisoformat(s["debut"]), datetime.fromisoformat(s["fin"])
        zone_debut, zone_fin = debut + MARGE_DEBUT_CONTROLE, fin - MARGE_FIN_CONTROLE
        if zone_fin - zone_debut < DUREE_CONTROLE:
            continue   # cours trop court
        n = max(1, round((fin - debut) / timedelta(hours=1)))
        n = min(n, int((zone_fin - zone_debut) / DUREE_CONTROLE))
        tranche = (zone_fin - zone_debut) / n
        for i in range(n):
            marge = max(0, (tranche - DUREE_CONTROLE).total_seconds())
            t = (zone_debut + tranche * i + timedelta(seconds=HASARD.uniform(0, marge))).replace(second=0)
            db.execute("INSERT INTO controle (seance_id, debut, fin) VALUES (?, ?, ?)",
                       (s["id"], t.isoformat(), (t + DUREE_CONTROLE).isoformat()))
        db.commit()
        journal(f"{n} contrôle(s) aléatoire(s) prévu(s) pour « {s['intitule'] or 'cours'} » (autonomie)")


def controle_actif(seance_id, now):
    return db.execute("SELECT * FROM controle WHERE seance_id = ? AND debut <= ? AND fin > ?",
                      (seance_id, now.isoformat(), now.isoformat())).fetchone()


def appels_en_cours():
    return db.execute(
        "SELECT a.id, a.seance_id, a.ouvert_par, a.ouvert_le, s.debut, s.fin, s.salle, s.groupe, "
        "s.intitule, s.enseignant FROM appel a JOIN seance s ON s.id = a.seance_id "
        "WHERE a.actif = 1 ORDER BY s.debut").fetchall()


def seuil_retard(a):
    """Seuil choisi par l'enseignant du cours (nom ADE) ou par celui qui a lancé l'appel."""
    noms = [n.strip() for n in (a["enseignant"] or "").split(",") if n.strip()]
    condition = "identifiant = ?" + (f" OR enseignant_ade IN ({','.join('?' * len(noms))})" if noms else "")
    r = db.execute(f"SELECT MAX(seuil_retard) FROM utilisateur WHERE role = 'enseignant' "
                   f"AND seuil_retard IS NOT NULL AND ({condition})", (a["ouvert_par"], *noms)).fetchone()
    return timedelta(minutes=r[0] if r and r[0] is not None else SEUIL_RETARD_DEFAUT)


# ---------------------------------------------------------------- à qui est ce doigt ?
def proprietaire(position):
    """('etudiant', ligne etudiant), ('personnel', ligne utilisateur) ou (None, None)."""
    if position < 0:
        return None, None
    e = db.execute("SELECT * FROM etudiant WHERE empreinte_id = ?", (position,)).fetchone()
    if e is not None:
        return "etudiant", e
    u = db.execute("SELECT * FROM utilisateur WHERE empreinte_id = ? AND role != 'etudiant'", (position,)).fetchone()
    if u is not None:
        return "personnel", u
    return None, None


def libelle(type_, ligne):
    return f"{ligne['prenom']} {ligne['nom']}" if type_ == "etudiant" else ligne["identifiant"]


def compte_de(type_, ligne):
    if type_ == "personnel":
        return ligne
    if type_ == "etudiant":
        return db.execute("SELECT * FROM utilisateur WHERE role = 'etudiant' AND etudiant_id = ?",
                          (ligne["id"],)).fetchone()
    return None


# ---------------------------------------------------------------- pointage
def pointer(appels, position):
    sid0 = appels[0]["seance_id"]
    if position < 0:
        evenement(sid0, None, "inconnu", "Empreinte inconnue : réessaie ou va voir l'enseignant")
        return
    type_, e = proprietaire(position)
    if type_ is None:
        evenement(sid0, None, "inconnu", f"Empreinte n° {position} enregistrée mais liée à personne")
        return
    if type_ == "personnel":
        evenement(sid0, None, "info", f"{e['identifiant']} : empreinte du personnel, pas de pointage")
        return
    nom = libelle(type_, e)
    les_miens = [a for a in appels if concerne(a["groupe"], e["groupe"])]
    if not les_miens:
        evenement(sid0, e["id"], "refus", f"{nom} n'a pas cours en ce moment (groupe {e['groupe'] or '—'})")
        return
    a = les_miens[0]
    sid = a["seance_id"]
    now = maintenant()
    c = controle_actif(sid, now)
    if db.execute("SELECT 1 FROM pointage WHERE etudiant_id = ? AND seance_id = ?", (e["id"], sid)).fetchone():
        if c is None:
            evenement(sid, e["id"], "deja", f"{nom} : déjà pointé")
        elif db.execute("INSERT OR IGNORE INTO controle_pointage (controle_id, etudiant_id, horodatage) "
                        "VALUES (?, ?, ?)", (c["id"], e["id"], now.isoformat())).rowcount:
            db.commit()
            evenement(sid, e["id"], "controle", f"{nom} : contrôle validé ({now.strftime('%H:%M')})")
        else:
            evenement(sid, e["id"], "deja", f"{nom} : contrôle déjà validé")
        return
    # Appel automatique : on compte depuis le début du cours. Appel lancé à la main après le début :
    # on compte depuis l'heure où l'enseignant l'a lancé.
    reference = datetime.fromisoformat(a["debut"])
    if a["ouvert_par"] != "automatique":
        reference = max(reference, datetime.fromisoformat(a["ouvert_le"]))
    statut = "present" if now <= reference + seuil_retard(a) else "retard"
    db.execute("INSERT INTO pointage (etudiant_id, seance_id, salle, horodatage, statut) VALUES (?, ?, ?, ?, ?)",
               (e["id"], sid, a["salle"], now.isoformat(), statut))
    if c is not None:   # arrivé pendant un contrôle : il compte aussi
        db.execute("INSERT OR IGNORE INTO controle_pointage (controle_id, etudiant_id, horodatage) VALUES (?, ?, ?)",
                   (c["id"], e["id"], now.isoformat()))
    db.commit()
    evenement(sid, e["id"], statut,
              f"{nom} : {'présent' if statut == 'present' else 'en retard'} ({now.strftime('%H:%M')})")


def ouvrir_capteur():
    from pyfingerprint.pyfingerprint import PyFingerprint
    capteur = PyFingerprint(PORT, VITESSE, 0xFFFFFFFF, 0x00000000)
    if not capteur.verifyPassword():
        raise RuntimeError("le capteur refuse le mot de passe")
    return capteur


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
    prises = {r[0] for r in db.execute("SELECT empreinte_id FROM etudiant UNION "
                                       "SELECT empreinte_id FROM utilisateur WHERE empreinte_id IS NOT NULL")}
    capacite = capteur.getStorageCapacity()
    for page in range((capacite + 255) // 256):
        for i, occupee in enumerate(capteur.getTemplateIndex(page)):
            pos = page * 256 + i
            if pos < capacite and not occupee and pos not in prises:
                return pos
    raise RuntimeError("capteur plein")


def est_la_cible(d, type_, ligne):
    return ((type_ == "etudiant" and ligne["id"] == d["etudiant_id"]) or
            (type_ == "personnel" and ligne["id"] == d["utilisateur_id"]))


def associer(capteur, d, position):
    """Compte existant (étudiant ou personnel) : remplace son ancienne empreinte par la nouvelle."""
    if d["etudiant_id"] is not None:
        table, ident = "etudiant", d["etudiant_id"]
    elif d["utilisateur_id"] is not None:
        table, ident = "utilisateur", d["utilisateur_id"]
    else:
        return   # nouvel étudiant : le site enregistre la position avec le formulaire
    r = db.execute(f"SELECT empreinte_id FROM {table} WHERE id = ?", (ident,)).fetchone()
    if r is None:
        return
    ancienne = r[0]
    db.execute(f"UPDATE {table} SET empreinte_id = ? WHERE id = ?", (position, ident))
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
        type_, ligne = proprietaire(deja)
        if type_ is not None and not est_la_cible(d, type_, ligne):
            terminer(d, "echec", f"Ce doigt est déjà enregistré pour {libelle(type_, ligne)} (position {deja}).")
            return
        associer(capteur, d, deja)   # déjà dans le capteur et libre (ou déjà à cette personne) : on garde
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
    """Hors appel : le lecteur attend le doigt et reconnaît directement la personne."""
    etape(d, "Pose ton doigt sur le lecteur")
    attendre_doigt(capteur, d)
    capteur.convertImage(0x01)
    position, _score = capteur.searchTemplate()
    type_, ligne = proprietaire(position)
    if type_ is None:
        terminer(d, "echec", "Empreinte inconnue : réessaie ou connecte-toi avec ton mot de passe.")
        return
    compte = compte_de(type_, ligne)
    if compte is None:
        terminer(d, "echec", "Empreinte reconnue, mais tu n'as pas encore de compte : demande à l'administration.")
    elif d["identifiant"] and compte["identifiant"] != d["identifiant"]:
        terminer(d, "echec", "Cette empreinte ne correspond pas à cet identifiant.")
    else:
        terminer(d, "ok", "Empreinte reconnue.", resultat_utilisateur_id=compte["id"])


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


def connexion_pendant_appel(d):
    """Pendant un appel, on ne bloque pas le lecteur : la demande attend le doigt de CETTE personne."""
    if not d["identifiant"]:
        terminer(d, "echec", "Un cours est en cours : écris ton identifiant, puis réessaie.")
    else:
        etape(d, "Pose ton doigt sur le lecteur")


def connecter_si_attendu(position):
    type_, ligne = proprietaire(position)
    compte = compte_de(type_, ligne)
    if compte is None:
        return
    d = db.execute("SELECT * FROM lecteur_demande WHERE type = 'connexion' AND statut = 'en_cours' "
                   "AND identifiant = ? ORDER BY id DESC LIMIT 1", (compte["identifiant"],)).fetchone()
    if d is not None:
        terminer(d, "ok", "Empreinte reconnue.", resultat_utilisateur_id=compte["id"])


def expirer_connexions():
    limite = (maintenant() - timedelta(seconds=ATTENTE_DOIGT)).isoformat()
    db.execute("UPDATE lecteur_demande SET statut = 'expire', etape = 'Temps écoulé : aucun doigt détecté.', "
               "termine_le = ? WHERE type = 'connexion' AND statut = 'en_cours' AND cree_le < ?",
               (maintenant().isoformat(), limite))
    db.commit()


# ---------------------------------------------------------------- boucle principale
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
            gerer_appels()
            appels = appels_en_cours()
            d = prendre_demande()
            if d is not None:
                if d["type"] == "connexion" and appels:
                    connexion_pendant_appel(d)
                else:
                    traiter_demande(capteur, d)
                continue
            if not appels:
                etat(True, "Lecteur prêt, en attente du prochain cours")
                time.sleep(0.5)
                continue
            expirer_connexions()
            noms = ", ".join(f"{a['intitule'] or 'cours'} ({a['salle']})" for a in appels)
            now = maintenant()
            en_controle = [a for a in appels if controle_actif(a["seance_id"], now)]
            etat(True, ("Contrôle de présence en cours : " if en_controle else "Appel en cours : ") + noms)
            if capteur.readImage():
                capteur.convertImage(0x01)
                position, _score = capteur.searchTemplate()
                connecter_si_attendu(position)
                pointer(appels, position)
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
