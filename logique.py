"""Logique des présences côté serveur : appels automatiques, pointages, contrôles aléatoires,
fin des demandes d'empreinte. Utilisée par le site (app.py) et son API pour la borne.

Lecteur IBM (UPEK TouchStrip) : il sait seulement VÉRIFIER un doigt contre un modèle donné, pas
retrouver à qui il appartient. Chaque personne a donc une lettre (a, b, c…) : sur la borne, elle tape sa lettre, la borne récupère
le modèle d'empreinte de cette personne, puis la puce du lecteur dit si le doigt correspond.

Toutes les fonctions prennent la connexion à la base en premier argument (basedb.Connexion).
"""
import random
from datetime import datetime, timedelta

SEUIL_RETARD_DEFAUT = 10                # minutes, si l'enseignant n'a rien choisi
AVANCE_APPEL = timedelta(minutes=10)    # l'appel s'ouvre tout seul 10 min avant le début du cours
FERMETURE_AUTO = timedelta(minutes=15)  # et se ferme 15 min après la fin
DUREE_CONTROLE = timedelta(minutes=5)   # cours en autonomie : durée d'un contrôle aléatoire
MARGE_DEBUT_CONTROLE = timedelta(minutes=15)  # pas de contrôle dans les 15 premières minutes
MARGE_FIN_CONTROLE = timedelta(minutes=10)    # ni dans les 10 dernières
HASARD = random.SystemRandom()          # horaires des contrôles imprévisibles


def maintenant():
    return datetime.now().replace(microsecond=0)


# ---------------------------------------------------------------- groupes
def ancetres(db, groupe):
    parents = {r["nom"]: r["parent"] for r in db.execute("SELECT nom, parent FROM groupe")}
    vus, courant = set(), groupe
    while courant and courant not in vus:
        vus.add(courant)
        courant = parents.get(courant)
    return vus


def concerne(db, groupes_cours, groupe_etudiant):
    gs = [x.strip() for x in (groupes_cours or "").split(",") if x.strip()]
    return not gs or bool(set(gs) & ancetres(db, groupe_etudiant))


def est_autonomie(intitule, enseignant):
    """Cours en autonomie : pas d'enseignant dans l'emploi du temps, ou « autonomie » dans l'intitulé."""
    return "autonom" in (intitule or "").lower() or not (enseignant or "").strip()


# ---------------------------------------------------------------- appels automatiques
def gerer_appels(db):
    """Ferme les appels des cours finis, ouvre ceux des cours qui commencent, tire les contrôles.
    Un cours dont l'appel a déjà été ouvert (puis terminé par l'enseignant) n'est pas rouvert."""
    now = maintenant()
    db.execute("UPDATE appel SET actif = 0, ferme_le = ?, ferme_par = 'automatique' "
               "WHERE actif = 1 AND seance_id IN (SELECT id FROM seance WHERE fin < ?)",
               (now.isoformat(), (now - FERMETURE_AUTO).isoformat()))
    db.execute("INSERT INTO appel (seance_id, ouvert_par, ouvert_le, actif) "
               "SELECT s.id, 'automatique', ?, 1 FROM seance s WHERE s.debut <= ? AND s.fin > ? "
               "AND NOT EXISTS (SELECT 1 FROM appel a WHERE a.seance_id = s.id)",
               (now.isoformat(), (now + AVANCE_APPEL).isoformat(), now.isoformat()))
    db.commit()
    planifier_controles(db)


def planifier_controles(db):
    """Cours en autonomie dont l'appel est ouvert : 1 contrôle par heure de cours, chacun à un moment
    tiré au hasard dans sa tranche, jamais au tout début ni à la toute fin."""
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


def appels_a(db, quand):
    """Appels ouverts à cet instant (maintenant, ou l'heure d'un pointage envoyé en retard par la borne).
    Un appel automatique couvre son cours dès AVANCE_APPEL avant le début, même s'il a été créé plus tard
    (serveur arrêté au début du cours : les pointages gardés par la borne comptent quand même)."""
    q = quand.isoformat()
    candidats = db.execute(
        "SELECT a.id, a.seance_id, a.ouvert_par, a.ouvert_le, s.debut, s.fin, s.salle, s.groupe, "
        "s.intitule, s.enseignant FROM appel a JOIN seance s ON s.id = a.seance_id "
        "WHERE (a.actif = 1 OR a.ferme_le > ?) AND s.debut <= ? ORDER BY s.debut",
        (q, (quand + AVANCE_APPEL).isoformat())).fetchall()
    ouverts = []
    for a in candidats:
        debut_appel = datetime.fromisoformat(a["ouvert_le"])
        if a["ouvert_par"] == "automatique":
            debut_appel = min(debut_appel, datetime.fromisoformat(a["debut"]) - AVANCE_APPEL)
        if debut_appel <= quand:
            ouverts.append(a)
    return ouverts


def controle_a(db, seance_id, quand):
    q = quand.isoformat()
    return db.execute("SELECT * FROM controle WHERE seance_id = ? AND debut <= ? AND fin > ?",
                      (seance_id, q, q)).fetchone()


def seuil_retard(db, a):
    """Seuil choisi par l'enseignant du cours (nom ADE) ou par celui qui a lancé l'appel."""
    noms = [n.strip() for n in (a["enseignant"] or "").split(",") if n.strip()]
    condition = "identifiant = ?" + (f" OR enseignant_ade IN ({','.join('?' * len(noms))})" if noms else "")
    r = db.execute(f"SELECT MAX(seuil_retard) FROM utilisateur WHERE role = 'enseignant' "
                   f"AND seuil_retard IS NOT NULL AND ({condition})", (a["ouvert_par"], *noms)).fetchone()
    return timedelta(minutes=r[0] if r and r[0] is not None else SEUIL_RETARD_DEFAUT)


# ---------------------------------------------------------------- à qui est cette lettre ?
LETTRES = "abcdefghijklmnopqrstuvwxyz"


class PlusDeLettre(Exception):
    """Les 26 lettres sont déjà données."""


def nouvelle_lettre(db, sauf=None):
    """Première lettre libre (a, b, c…), unique parmi les étudiants et le personnel."""
    prises = {r[0] for r in db.execute("SELECT lettre FROM etudiant WHERE lettre IS NOT NULL UNION "
                                       "SELECT lettre FROM utilisateur WHERE lettre IS NOT NULL")}
    for lettre in LETTRES:
        if lettre not in prises and lettre != sauf:
            return lettre
    raise PlusDeLettre("Plus de lettre libre : 26 personnes au maximum sur la borne.")


def lettre_valide(texte):
    lettre = str(texte or "").strip().lower()
    return lettre if len(lettre) == 1 and lettre in LETTRES else None


def par_lettre(db, lettre):
    """('etudiant', ligne etudiant), ('personnel', ligne utilisateur) ou (None, None)."""
    lettre = lettre_valide(lettre)
    if not lettre:
        return None, None
    e = db.execute("SELECT * FROM etudiant WHERE lettre = ?", (lettre,)).fetchone()
    if e is not None:
        return "etudiant", e
    u = db.execute("SELECT * FROM utilisateur WHERE lettre = ? AND role != 'etudiant'", (lettre,)).fetchone()
    if u is not None:
        return "personnel", u
    return None, None


def identite_du_compte(db, compte):
    """Pour un compte du site : la ligne qui porte la lettre et l'empreinte (l'étudiant, ou le compte lui-même)."""
    if compte is None:
        return None, None
    if compte["role"] == "etudiant":
        e = db.execute("SELECT * FROM etudiant WHERE id = ?", (compte["etudiant_id"],)).fetchone()
        return ("etudiant", e) if e is not None else (None, None)
    return "personnel", compte


def libelle(type_, ligne):
    return f"{ligne['prenom']} {ligne['nom']}" if type_ == "etudiant" else ligne["identifiant"]


# ---------------------------------------------------------------- pointage
def evenement(db, seance_id, etudiant_id, type_, message):
    db.execute("INSERT INTO lecteur_evenement (horodatage, seance_id, etudiant_id, type, message) "
               "VALUES (?, ?, ?, ?, ?)", (maintenant().isoformat(), seance_id, etudiant_id, type_, message))
    db.commit()
    return type_, message


def pointer(db, lettre, correspond, quand):
    """Lettre tapée sur la borne à l'instant `quand`, puis doigt glissé : `correspond` dit si c'est bien
    l'empreinte de cette personne (None = borne sans lecteur, la lettre suffit). Renvoie (type, message)."""
    appels = appels_a(db, quand)
    if not appels:
        return "hors_appel", "Aucun appel en cours : pointage ignoré"
    sid0 = appels[0]["seance_id"]
    type_, e = par_lettre(db, lettre)
    if type_ is None:
        return evenement(db, sid0, None, "inconnu", "Lettre inconnue : réessaie ou va voir l'enseignant")
    nom = libelle(type_, e)
    if correspond is False:
        return evenement(db, sid0, e["id"] if type_ == "etudiant" else None, "doigt_refuse",
                         f"Lettre {e['lettre'].upper()} : l'empreinte ne correspond pas, réessaie")
    if type_ == "personnel":
        return evenement(db, sid0, None, "info", f"{nom} : personnel, pas de pointage")
    les_miens = [a for a in appels if concerne(db, a["groupe"], e["groupe"])]
    if not les_miens:
        return evenement(db, sid0, e["id"], "refus", f"{nom} n'a pas cours en ce moment (groupe {e['groupe'] or '—'})")
    a = les_miens[0]
    sid = a["seance_id"]
    c = controle_a(db, sid, quand)
    heure = quand.strftime("%H:%M")
    if db.execute("SELECT 1 FROM pointage WHERE etudiant_id = ? AND seance_id = ?", (e["id"], sid)).fetchone():
        if c is None:
            return evenement(db, sid, e["id"], "deja", f"{nom} : déjà pointé")
        if db.execute("INSERT OR IGNORE INTO controle_pointage (controle_id, etudiant_id, horodatage) "
                      "VALUES (?, ?, ?)", (c["id"], e["id"], quand.isoformat())).rowcount:
            db.commit()
            return evenement(db, sid, e["id"], "controle", f"{nom} : contrôle validé ({heure})")
        return evenement(db, sid, e["id"], "deja", f"{nom} : contrôle déjà validé")
    # Appel automatique : on compte depuis le début du cours. Appel lancé à la main après le début :
    # on compte depuis l'heure où l'enseignant l'a lancé.
    reference = datetime.fromisoformat(a["debut"])
    if a["ouvert_par"] != "automatique":
        reference = max(reference, datetime.fromisoformat(a["ouvert_le"]))
    statut = "present" if quand <= reference + seuil_retard(db, a) else "retard"
    db.execute("INSERT INTO pointage (etudiant_id, seance_id, salle, horodatage, statut) VALUES (?, ?, ?, ?, ?)",
               (e["id"], sid, a["salle"], quand.isoformat(), statut))
    if c is not None:   # arrivé pendant un contrôle : il compte aussi
        db.execute("INSERT OR IGNORE INTO controle_pointage (controle_id, etudiant_id, horodatage) VALUES (?, ?, ?)",
                   (c["id"], e["id"], quand.isoformat()))
    db.commit()
    return evenement(db, sid, e["id"], statut, f"{nom} : {'présent' if statut == 'present' else 'en retard'} ({heure})")


# ---------------------------------------------------------------- demandes envoyées par le site
def terminer(db, d, statut, message, **champs):
    cols = "".join(f", {c} = ?" for c in champs)
    db.execute(f"UPDATE lecteur_demande SET statut = ?, etape = ?, termine_le = ?{cols} "
               f"WHERE id = ? AND statut = 'en_cours'",
               (statut, message, maintenant().isoformat(), *champs.values(), d["id"]))
    db.commit()


def finir_enrolement(db, d, modele):
    """La borne a enregistré une empreinte (modèle UPEK) pour la cible de la demande.
    Lui donne une lettre si elle n'en a pas encore. Renvoie (statut, message)."""
    if d["etudiant_id"] is not None:
        table, ident = "etudiant", d["etudiant_id"]
    elif d["utilisateur_id"] is not None:
        table, ident = "utilisateur", d["utilisateur_id"]
    else:
        terminer(db, d, "echec", "Demande sans personne à enregistrer.")
        return "echec", "Demande sans personne à enregistrer."
    r = db.execute(f"SELECT lettre FROM {table} WHERE id = ?", (ident,)).fetchone()
    if r is None:
        terminer(db, d, "echec", "Personne introuvable.")
        return "echec", "Personne introuvable."
    try:
        lettre = r[0] or nouvelle_lettre(db)
    except PlusDeLettre as err:
        terminer(db, d, "echec", str(err))
        return "echec", str(err)
    db.execute(f"UPDATE {table} SET modele = ?, modele_le = ?, lettre = ? WHERE id = ?",
               (modele, maintenant().isoformat(), lettre, ident))
    message = f"Empreinte enregistrée pour la lettre {lettre.upper()}."
    terminer(db, d, "ok", message)
    return "ok", message


def finir_connexion(db, d, correspond):
    """La borne a vérifié le doigt de la personne qui veut se connecter au site."""
    compte = db.execute("SELECT * FROM utilisateur WHERE identifiant = ?", (d["identifiant"],)).fetchone()
    if compte is None or not correspond:
        message = "L'empreinte ne correspond pas : réessaie ou connecte-toi avec ton mot de passe."
        terminer(db, d, "echec", message)
        return "echec", message
    terminer(db, d, "ok", "Empreinte reconnue.", resultat_utilisateur_id=compte["id"])
    return "ok", "Empreinte reconnue."
