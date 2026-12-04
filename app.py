"""Plateforme de présences SAÉ 502 — accès administration et étudiants.

Utilise la même base SQLite (presences.db) que pointage.py.
Lancement : flask --app app run --host 0.0.0.0 --port 5000
"""
import csv
import io
import os
import re
import secrets
import time
import unicodedata
import sqlite3
import zlib
from datetime import datetime, timedelta, timezone
from functools import wraps

from flask import (Flask, Response, abort, flash, g, jsonify, redirect, render_template,
                   request, session, url_for)
from markupsafe import Markup, escape
from werkzeug.security import check_password_hash, generate_password_hash

import logique

try:
    from zoneinfo import ZoneInfo
    FUSEAU = ZoneInfo(os.environ.get("FUSEAU_PRESENCES", "Indian/Reunion"))
except Exception:  # pas de base de fuseaux : La Réunion = UTC+4 toute l'année
    ZoneInfo = None
    FUSEAU = timezone(timedelta(hours=4))

BASE = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.environ.get("PRESENCES_DB", os.path.join(BASE, "presences.db"))
STATUTS = ["present", "retard", "absent", "justifie"]
LIBELLES = {
    "present": ("Présent", "ok"),
    "retard": ("Retard", "warn"),
    "absent": ("Absent", "ko"),
    "justifie": ("Justifié", "info"),
    "non_pointe": ("Non pointé", "neutre"),
    "hors_seance": ("Hors séance", "neutre"),
    "a_venir": ("À venir", "neutre"),
}
MDP_MIN = 8
# Organisation de la promo (modifiable dans la page Groupes) : groupe → groupe parent.
GROUPES_DEFAUT = [("BUT RT3", None), ("TD1", "BUT RT3"), ("TD2", "BUT RT3"),
                  ("TP1", "TD1"), ("TP2a", "TD1"), ("TP2b", "TD1"), ("TP3", "TD2")]


# ---------------------------------------------------------------- config
def charger_cle():
    chemin = os.path.join(BASE, ".secret_key")
    if not os.path.exists(chemin):
        fd = os.open(chemin, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as fh:
            fh.write(secrets.token_hex(32))
    with open(chemin) as fh:
        return fh.read().strip()


def charger_cle_borne(nouvelle=False):
    """Clé secrète que la borne envoie dans l'en-tête X-Cle-Lecteur (fichier .cle_lecteur, jamais sur GitHub)."""
    chemin = os.path.join(BASE, ".cle_lecteur")
    if nouvelle or not os.path.exists(chemin):
        tmp = chemin + ".tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as fh:
            fh.write(secrets.token_urlsafe(32))
        os.replace(tmp, chemin)
    with open(chemin) as fh:
        return fh.read().strip()


app = Flask(__name__)
app.config.update(
    SECRET_KEY=charger_cle(),
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    PERMANENT_SESSION_LIFETIME=timedelta(hours=2),
    MAX_CONTENT_LENGTH=5 * 1024 * 1024,
)


# ---------------------------------------------------------------- base de données
SCHEMA = """
CREATE TABLE IF NOT EXISTS etudiant (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  nom TEXT NOT NULL,
  prenom TEXT NOT NULL,
  groupe TEXT,
  empreinte_id INTEGER UNIQUE NOT NULL
);
CREATE TABLE IF NOT EXISTS seance (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  salle TEXT NOT NULL,
  debut TEXT NOT NULL,
  fin TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS pointage (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  etudiant_id INTEGER NOT NULL REFERENCES etudiant(id),
  seance_id INTEGER REFERENCES seance(id),
  salle TEXT NOT NULL,
  horodatage TEXT NOT NULL,
  statut TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS utilisateur (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  identifiant TEXT UNIQUE NOT NULL,
  mot_de_passe TEXT NOT NULL,
  role TEXT NOT NULL CHECK (role IN ('admin', 'enseignant', 'etudiant')),
  etudiant_id INTEGER UNIQUE REFERENCES etudiant(id)
);
CREATE TABLE IF NOT EXISTS journal (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  horodatage TEXT NOT NULL,
  utilisateur TEXT NOT NULL,
  action TEXT NOT NULL,
  detail TEXT
);
CREATE TABLE IF NOT EXISTS groupe (
  nom TEXT PRIMARY KEY,
  parent TEXT REFERENCES groupe(nom)
);
CREATE TABLE IF NOT EXISTS appel (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  seance_id INTEGER NOT NULL REFERENCES seance(id),
  ouvert_par TEXT NOT NULL,
  ouvert_le TEXT NOT NULL,
  ferme_le TEXT,
  ferme_par TEXT,
  actif INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS lecteur_etat (
  id INTEGER PRIMARY KEY CHECK (id = 1),
  maj TEXT NOT NULL,
  connecte INTEGER NOT NULL,
  message TEXT
);
CREATE TABLE IF NOT EXISTS lecteur_demande (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  type TEXT NOT NULL CHECK (type IN ('enrolement', 'connexion')),
  cree_le TEXT NOT NULL,
  etudiant_id INTEGER,            -- enrôlement : étudiant à (ré)associer, NULL pour un nouvel étudiant
  statut TEXT NOT NULL DEFAULT 'attente',  -- attente, en_cours, ok, echec, annule, expire, utilise
  etape TEXT,                     -- message affiché sur la page
  position INTEGER,               -- enrôlement : position de l'empreinte dans le capteur
  resultat_etudiant_id INTEGER,   -- (ancienne version, plus utilisé)
  termine_le TEXT
);
CREATE TABLE IF NOT EXISTS controle (       -- contrôles aléatoires des cours en autonomie
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  seance_id INTEGER NOT NULL REFERENCES seance(id),
  debut TEXT NOT NULL,
  fin TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS controle_pointage (
  controle_id INTEGER NOT NULL REFERENCES controle(id),
  etudiant_id INTEGER NOT NULL REFERENCES etudiant(id),
  horodatage TEXT NOT NULL,
  PRIMARY KEY (controle_id, etudiant_id)
);
CREATE TABLE IF NOT EXISTS lecteur_evenement (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  horodatage TEXT NOT NULL,
  seance_id INTEGER,
  etudiant_id INTEGER,
  type TEXT NOT NULL,
  message TEXT NOT NULL
);
"""

MIGRATION_UTILISATEUR = """
CREATE TABLE utilisateur_v2 (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  identifiant TEXT UNIQUE NOT NULL,
  mot_de_passe TEXT NOT NULL,
  role TEXT NOT NULL CHECK (role IN ('admin', 'enseignant', 'etudiant')),
  etudiant_id INTEGER UNIQUE REFERENCES etudiant(id)
);
INSERT INTO utilisateur_v2 (id, identifiant, mot_de_passe, role, etudiant_id)
  SELECT id, identifiant, mot_de_passe, role, etudiant_id FROM utilisateur;
DROP TABLE utilisateur;
ALTER TABLE utilisateur_v2 RENAME TO utilisateur;
"""


def colonnes(conn, table):
    return {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}


def init_db():
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.execute("PRAGMA journal_mode=WAL")  # plusieurs requêtes (pages, borne) écrivent en même temps
    conn.executescript(SCHEMA)
    ddl = conn.execute("SELECT sql FROM sqlite_master WHERE name = 'utilisateur'").fetchone()[0]
    if "enseignant" not in ddl:  # ancienne base : on ajoute le rôle enseignant
        conn.executescript("BEGIN;" + MIGRATION_UTILISATEUR + "COMMIT;")
    for col in ("groupe", "intitule", "enseignant", "uid_ade"):
        if col not in colonnes(conn, "seance"):
            conn.execute(f"ALTER TABLE seance ADD COLUMN {col} TEXT")
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_seance_uid ON seance(uid_ade)")
    for col, typ in (("empreinte_id", "INTEGER"), ("seuil_retard", "INTEGER")):
        if col not in colonnes(conn, "utilisateur"):
            conn.execute(f"ALTER TABLE utilisateur ADD COLUMN {col} {typ}")
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_utilisateur_empreinte ON utilisateur(empreinte_id)")
    for col, typ in (("utilisateur_id", "INTEGER"), ("identifiant", "TEXT"), ("resultat_utilisateur_id", "INTEGER")):
        if col not in colonnes(conn, "lecteur_demande"):
            conn.execute(f"ALTER TABLE lecteur_demande ADD COLUMN {col} {typ}")
    for col, typ in (("adresse", "TEXT"), ("en_attente", "INTEGER")):
        if col not in colonnes(conn, "lecteur_etat"):
            conn.execute(f"ALTER TABLE lecteur_etat ADD COLUMN {col} {typ}")
    if "enseignant_ade" not in colonnes(conn, "utilisateur"):
        conn.execute("ALTER TABLE utilisateur ADD COLUMN enseignant_ade TEXT")   # nom tel qu'écrit dans ADE
    if "mdp_provisoire" not in colonnes(conn, "utilisateur"):
        conn.execute("ALTER TABLE utilisateur ADD COLUMN mdp_provisoire INTEGER NOT NULL DEFAULT 0")
    for col in ("motif", "corrige_par"):
        if col not in colonnes(conn, "pointage"):
            conn.execute(f"ALTER TABLE pointage ADD COLUMN {col} TEXT")
    if conn.execute("SELECT COUNT(*) FROM groupe").fetchone()[0] == 0:
        conn.executemany("INSERT INTO groupe (nom, parent) VALUES (?, ?)", GROUPES_DEFAUT)
    conn.commit()
    conn.close()


def db():
    if "db" not in g:
        g.db = sqlite3.connect(DB_PATH, timeout=10)
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys = ON")
    return g.db


@app.teardown_appcontext
def fermer_db(_exc):
    conn = g.pop("db", None)
    if conn is not None:
        conn.close()


def maintenant():
    return datetime.now().replace(microsecond=0)


def journaliser(action, detail=""):
    db().execute(
        "INSERT INTO journal (horodatage, utilisateur, action, detail) VALUES (?,?,?,?)",
        (maintenant().isoformat(), session.get("identifiant", "?"), action, detail),
    )


# ---------------------------------------------------------------- groupes
def parents():
    if "parents" not in g:
        g.parents = {r["nom"]: r["parent"] for r in db().execute("SELECT nom, parent FROM groupe")}
    return g.parents


def ancetres(groupe):
    """Le groupe et tous ceux qui le contiennent : TP1 → {TP1, TD1, BUT RT3}."""
    vus, courant = set(), groupe
    while courant and courant not in vus:
        vus.add(courant)
        courant = parents().get(courant)
    return vus


def groupes_de(s):
    return [x.strip() for x in (s["groupe"] or "").split(",") if x.strip()]


def normaliser_groupes(texte_groupes):
    liste = [x.strip() for x in (texte_groupes or "").split(",") if x.strip()]
    return ", ".join(dict.fromkeys(liste)) or None


def concerne(s, groupe_etudiant):
    """Un cours sans groupe concerne tout le monde ; sinon il faut un groupe en commun."""
    gs = groupes_de(s)
    return not gs or bool(set(gs) & ancetres(groupe_etudiant))


def liste_groupes():
    return [r["nom"] for r in db().execute("SELECT nom FROM groupe ORDER BY nom")]


# ---------------------------------------------------------------- sécurité
def csrf_token():
    if "csrf" not in session:
        session["csrf"] = secrets.token_hex(16)
    return session["csrf"]


@app.before_request
def verifier_csrf():
    if request.path.startswith("/api/lecteur/"):
        return   # pas de session : la borne s'authentifie avec sa clé (cle_borne_requise)
    if request.method in ("POST", "PATCH", "PUT", "DELETE"):
        jeton = request.form.get("csrf") or request.headers.get("X-CSRF-Token", "")
        if not jeton or not secrets.compare_digest(jeton, session.get("csrf", "")):
            abort(400, "Jeton CSRF invalide, recharge la page.")


def connexion_requise(role=None):
    def deco(vue):
        @wraps(vue)
        def enveloppe(*args, **kwargs):
            if "uid" not in session:
                return redirect(url_for("login"))
            if session.get("mdp_provisoire") and request.endpoint != "mot_de_passe":
                flash("Mot de passe provisoire : choisis ton propre mot de passe avant de continuer.", "ko")
                return redirect(url_for("mot_de_passe"))
            roles = (role,) if isinstance(role, str) else role
            if role and session.get("role") not in roles:
                abort(403)
            return vue(*args, **kwargs)
        return enveloppe
    return deco


# Limitation simple des essais de connexion (en mémoire) : 5 échecs → 5 min de blocage.
ECHECS = {}
HASH_LEURRE = generate_password_hash(secrets.token_hex(8))


def est_bloque(ident):
    nb, jusqua = ECHECS.get(ident, (0, None))
    if jusqua and maintenant() >= jusqua:
        ECHECS.pop(ident, None)
        return False
    return bool(jusqua)


def noter_echec(ident):
    nb, _ = ECHECS.get(ident, (0, None))
    nb += 1
    ECHECS[ident] = (nb, maintenant() + timedelta(minutes=5) if nb >= 5 else None)


# ---------------------------------------------------------------- outils d'affichage
def badge(statut):
    libelle, classe = LIBELLES.get(statut, (statut, "neutre"))
    return Markup(f'<span class="badge {classe}">{escape(libelle)}</span>')


def fmt_date(iso):
    try:
        return datetime.fromisoformat(iso).strftime("%d/%m/%Y")
    except (TypeError, ValueError):
        return iso or ""


def fmt_heure(iso):
    try:
        return datetime.fromisoformat(iso).strftime("%H:%M")
    except (TypeError, ValueError):
        return ""


app.jinja_env.globals.update(csrf_token=csrf_token, badge=badge, statuts=STATUTS, libelles=LIBELLES)
app.jinja_env.filters.update(date=fmt_date, heure=fmt_heure)


def statut_etudiant(s, p, now):
    if p:
        return p["statut"]
    if datetime.fromisoformat(s["debut"]) > now:
        return "a_venir"
    if datetime.fromisoformat(s["fin"]) >= now:
        return "non_pointe"
    return "absent"


def est_autonomie(s):
    """Cours en autonomie : pas d'enseignant dans l'emploi du temps, ou « autonomie » dans l'intitulé."""
    return "autonom" in (s["intitule"] or "").lower() or not (s["enseignant"] or "").strip()


def controles_passes(sid):
    """Contrôles aléatoires déjà commencés (les futurs restent secrets)."""
    return db().execute("SELECT * FROM controle WHERE seance_id = ? AND debut <= ? ORDER BY debut",
                        (sid, maintenant().isoformat())).fetchall()


def controle_en_cours(sid):
    now = maintenant().isoformat()
    return db().execute("SELECT * FROM controle WHERE seance_id = ? AND debut <= ? AND fin > ?",
                        (sid, now, now)).fetchone()


def bilan_seance(s):
    """Une ligne par étudiant attendu (ou ayant pointé) avec son statut."""
    pointages = {p["etudiant_id"]: p for p in
                 db().execute("SELECT * FROM pointage WHERE seance_id = ?", (s["id"],))}
    nb_controles = len(controles_passes(s["id"]))
    valides = {r[0]: r[1] for r in db().execute(
        "SELECT cp.etudiant_id, COUNT(*) FROM controle_pointage cp JOIN controle c ON c.id = cp.controle_id "
        "WHERE c.seance_id = ? GROUP BY cp.etudiant_id", (s["id"],))}
    etudiants = [e for e in db().execute("SELECT * FROM etudiant ORDER BY nom, prenom")
                 if e["id"] in pointages or concerne(s, e["groupe"])]
    now = maintenant()
    lignes = []
    for e in etudiants:
        p = pointages.get(e["id"])
        statut = statut_etudiant(s, p, now)
        if statut == "a_venir":
            statut = "non_pointe"
        lignes.append({
            "etudiant": e,
            "statut": statut,
            "heure": fmt_heure(p["horodatage"]) if p and p["statut"] in ("present", "retard") else "",
            "motif": (p["motif"] or "") if p else "",
            "corrige_par": (p["corrige_par"] or "") if p else "",
            "controles": f"{valides.get(e['id'], 0)}/{nb_controles}" if nb_controles else "",
            "controles_manques": nb_controles - valides.get(e["id"], 0) if nb_controles else 0,
        })
    return lignes


def compter(lignes):
    total = {"present": 0, "retard": 0, "absent": 0, "justifie": 0, "non_pointe": 0}
    for l in lignes:
        if l["statut"] in total:
            total[l["statut"]] += 1
    return total


# ---------------------------------------------------------------- connexion
@app.route("/")
def accueil():
    if "uid" not in session:
        return redirect(url_for("login"))
    if session.get("role") == "admin":
        return redirect(url_for("admin_calendrier"))
    if session.get("role") == "enseignant":
        return redirect(url_for("appel_liste"))
    return redirect(url_for("etudiant_calendrier"))


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        ident = request.form.get("identifiant", "").strip()
        mdp = request.form.get("mot_de_passe", "")
        if est_bloque(ident):
            flash("Trop d'essais. Réessaie dans quelques minutes.", "ko")
            return render_template("login.html"), 429
        u = db().execute("SELECT * FROM utilisateur WHERE identifiant = ?", (ident,)).fetchone()
        valide = check_password_hash(u["mot_de_passe"] if u else HASH_LEURRE, mdp)
        if not (u and valide):
            noter_echec(ident)
            flash("Identifiant ou mot de passe incorrect.", "ko")
            return render_template("login.html"), 401
        ECHECS.pop(ident, None)
        session.clear()
        session.permanent = True
        session.update(uid=u["id"], identifiant=u["identifiant"], role=u["role"],
                       etudiant_id=u["etudiant_id"], mdp_provisoire=bool(u["mdp_provisoire"]))
        journaliser("connexion")
        db().commit()
        return redirect(url_for("accueil"))
    return render_template("login.html")


@app.route("/logout", methods=["POST"])
def logout():
    session.clear()
    return redirect(url_for("login"))


@app.route("/mot-de-passe", methods=["GET", "POST"])
@connexion_requise()
def mot_de_passe():
    if request.method == "POST":
        u = db().execute("SELECT * FROM utilisateur WHERE id = ?", (session["uid"],)).fetchone()
        ancien = request.form.get("ancien", "")
        nouveau = request.form.get("nouveau", "")
        if not check_password_hash(u["mot_de_passe"], ancien):
            flash("Ancien mot de passe incorrect.", "ko")
        elif len(nouveau) < MDP_MIN:
            flash(f"Le nouveau mot de passe doit faire au moins {MDP_MIN} caractères.", "ko")
        elif nouveau != request.form.get("confirmation", ""):
            flash("La confirmation ne correspond pas.", "ko")
        elif nouveau == ancien:
            flash("Le nouveau mot de passe doit être différent de l'ancien.", "ko")
        else:
            db().execute("UPDATE utilisateur SET mot_de_passe = ?, mdp_provisoire = 0 WHERE id = ?",
                         (generate_password_hash(nouveau), u["id"]))
            session.pop("mdp_provisoire", None)
            journaliser("changement_mot_de_passe")
            db().commit()
            flash("Mot de passe modifié.", "ok")
            return redirect(url_for("accueil"))
    moi = db().execute("SELECT * FROM utilisateur WHERE id = ?", (session["uid"],)).fetchone()
    return render_template("mot_de_passe.html", moi=moi)


# ---------------------------------------------------------------- créneaux (règles communes)
PALETTE = ["#0b6e8a", "#7a4fb5", "#c0582c", "#2f8a4c", "#b0337a", "#5c6f1d", "#3d5ab8"]
DUREE_MAX = timedelta(hours=12)


def couleur_groupe(groupe_txt):
    premier = (groupe_txt or "").split(",")[0].strip()
    if not premier:
        return "#5f6b7a"
    return PALETTE[zlib.crc32(premier.encode()) % len(PALETTE)]


def erreur_json(message, code=400):
    return jsonify(erreur=message), code


def lire_date(valeur):
    try:
        return datetime.fromisoformat(str(valeur)[:19])
    except (TypeError, ValueError):
        return None


def conflit_salle(salle, debut, fin, exclure=None):
    """Renvoie le cours qui occupe déjà la salle sur ce créneau, s'il y en a un."""
    return db().execute(
        "SELECT * FROM seance WHERE salle = ? AND id IS NOT ? AND debut < ? AND fin > ? LIMIT 1",
        (salle, exclure, fin.isoformat(), debut.isoformat())).fetchone()


def verifier_creneau(salle, debut, fin, exclure=None):
    if not salle:
        return "La salle est obligatoire."
    if debut is None or fin is None:
        return "Date ou heure invalide."
    if fin <= debut:
        return "L'heure de fin doit être après l'heure de début."
    if fin - debut > DUREE_MAX:
        return "Un cours ne peut pas dépasser 12 heures."
    autre = conflit_salle(salle, debut, fin, exclure)
    if autre:
        return (f"La salle {salle} est déjà occupée le {fmt_date(autre['debut'])} "
                f"de {fmt_heure(autre['debut'])} à {fmt_heure(autre['fin'])} "
                f"({autre['intitule'] or 'cours'}).")
    return None


def seance_vers_json(s, nb_pointages=0, statut=None):
    d = {
        "id": s["id"], "intitule": s["intitule"], "salle": s["salle"], "groupe": s["groupe"],
        "enseignant": s["enseignant"], "debut": s["debut"][:19], "fin": s["fin"][:19],
        "couleur": couleur_groupe(s["groupe"]), "nb_pointages": nb_pointages,
    }
    if statut:
        d["statut"], d["statut_libelle"] = statut, LIBELLES[statut][0]
    return d


def texte(data, cle, defaut=None, longueur=80):
    v = data.get(cle, defaut)
    v = "" if v is None else str(v)
    return v.strip()[:longueur] or None


def seances_entre(debut, fin):
    return db().execute(
        "SELECT s.*, (SELECT COUNT(*) FROM pointage p WHERE p.seance_id = s.id) AS nb "
        "FROM seance s WHERE s.debut < ? AND s.fin > ? ORDER BY s.debut",
        (fin.isoformat(), debut.isoformat())).fetchall()


# ---------------------------------------------------------------- administration : séances
@app.route("/admin", methods=["GET", "POST"])
@connexion_requise("admin")
def admin_seances():
    if request.method == "POST":
        f = request.form
        try:
            debut = datetime.fromisoformat(f"{f['date']}T{f['heure_debut']}")
            fin = datetime.fromisoformat(f"{f['date']}T{f['heure_fin']}")
        except (KeyError, ValueError):
            flash("Date ou heures invalides.", "ko")
            return redirect(url_for("admin_seances"))
        salle = f.get("salle", "").strip()
        probleme = verifier_creneau(salle, debut, fin)
        if probleme:
            flash(probleme, "ko")
            return redirect(url_for("admin_seances"))
        cur = db().execute(
            "INSERT INTO seance (salle, debut, fin, groupe, intitule) VALUES (?,?,?,?,?)",
            (salle, debut.isoformat(), fin.isoformat(),
             normaliser_groupes(f.get("groupe")), f.get("intitule", "").strip() or None))
        journaliser("creation_seance", f"séance {cur.lastrowid} {salle} {debut:%d/%m %H:%M}")
        db().commit()
        flash("Séance créée.", "ok")
        return redirect(url_for("admin_seances"))

    now = maintenant()
    seances = db().execute(
        "SELECT * FROM seance WHERE debut >= ? AND debut <= ? ORDER BY debut DESC",
        ((now - timedelta(days=30)).isoformat(), now.replace(hour=23, minute=59).isoformat())).fetchall()
    lignes = [{"s": s, "n": compter(bilan_seance(s))} for s in seances]
    return render_template("admin_seances.html", lignes=lignes,
                           aujourdhui=now.date().isoformat())


def seance_ou_404(sid):
    s = db().execute("SELECT * FROM seance WHERE id = ?", (sid,)).fetchone()
    if s is None:
        abort(404)
    return s


@app.route("/admin/seance/<int:sid>")
@connexion_requise("admin")
def admin_seance(sid):
    s = seance_ou_404(sid)
    lignes = bilan_seance(s)
    return render_template("admin_seance.html", s=s, lignes=lignes, n=compter(lignes))


@app.route("/admin/seance/<int:sid>/corriger", methods=["POST"])
@connexion_requise("admin")
def admin_corriger(sid):
    s = seance_ou_404(sid)
    try:
        eid = int(request.form["etudiant_id"])
    except (KeyError, ValueError):
        abort(400)
    statut = request.form.get("statut", "")
    motif = request.form.get("motif", "").strip()
    if statut not in STATUTS or not motif:
        flash("Choisis un statut et indique un motif (obligatoire).", "ko")
        return redirect(url_for("admin_seance", sid=sid))
    e = db().execute("SELECT * FROM etudiant WHERE id = ?", (eid,)).fetchone()
    if e is None:
        abort(404)
    p = db().execute("SELECT * FROM pointage WHERE seance_id = ? AND etudiant_id = ?",
                     (sid, eid)).fetchone()
    avant = p["statut"] if p else "aucun pointage"
    if p:
        db().execute("UPDATE pointage SET statut = ?, motif = ?, corrige_par = ? WHERE id = ?",
                     (statut, motif, session["identifiant"], p["id"]))
    else:
        db().execute(
            "INSERT INTO pointage (etudiant_id, seance_id, salle, horodatage, statut, motif, corrige_par) "
            "VALUES (?,?,?,?,?,?,?)",
            (eid, sid, s["salle"], maintenant().isoformat(), statut, motif, session["identifiant"]))
    journaliser("correction_presence",
                f"séance {sid}, {e['prenom']} {e['nom']} : {avant} → {statut} ({motif})")
    db().commit()
    flash(f"Présence de {e['prenom']} {e['nom']} corrigée.", "ok")
    return redirect(url_for("admin_seance", sid=sid))


def cellule_csv(v):
    v = "" if v is None else str(v)
    # Évite l'injection de formules à l'ouverture dans un tableur.
    return "'" + v if v[:1] in ("=", "+", "-", "@", "\t", "\r") else v


@app.route("/admin/seance/<int:sid>/export.csv")
@connexion_requise("admin")
def admin_export(sid):
    s = seance_ou_404(sid)
    sortie = io.StringIO()
    w = csv.writer(sortie, delimiter=";")
    w.writerow(["Date", "Début", "Fin", "Cours", "Salle", "Groupe", "Nom", "Prénom", "Statut", "Heure", "Motif",
                "Contrôles validés"])
    for l in bilan_seance(s):
        e = l["etudiant"]
        w.writerow([cellule_csv(x) for x in (
            fmt_date(s["debut"]), fmt_heure(s["debut"]), fmt_heure(s["fin"]), s["intitule"], s["salle"],
            e["groupe"], e["nom"], e["prenom"], LIBELLES[l["statut"]][0], l["heure"], l["motif"], l["controles"])])
    journaliser("export_csv", f"séance {sid}")
    db().commit()
    return Response("﻿" + sortie.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": f"attachment; filename=seance_{sid}.csv"})


# ---------------------------------------------------------------- administration : étudiants et groupes
@app.route("/admin/etudiants", methods=["GET", "POST"])
@connexion_requise("admin")
def admin_etudiants():
    if request.method == "POST":
        f = request.form
        nom, prenom = f.get("nom", "").strip(), f.get("prenom", "").strip()
        groupe = f.get("groupe", "").strip() or None
        try:
            position = int(f.get("empreinte_id", ""))
        except ValueError:
            position = None
        if not nom or not prenom or position is None:
            flash("Nom, prénom et position d'empreinte sont obligatoires.", "ko")
            return redirect(url_for("admin_etudiants"))
        try:
            db().execute("INSERT INTO etudiant (nom, prenom, groupe, empreinte_id) VALUES (?,?,?,?)",
                         (nom, prenom, groupe, position))
        except sqlite3.IntegrityError:
            flash(f"La position {position} est déjà liée à un étudiant.", "ko")
            return redirect(url_for("admin_etudiants"))
        journaliser("ajout_etudiant", f"{prenom} {nom} (position {position}, {groupe or 'sans groupe'})")
        db().commit()
        flash(f"{prenom} {nom} ajouté. Crée-lui un compte dans la liste.", "ok")
        return redirect(url_for("admin_etudiants"))

    etudiants = db().execute(
        "SELECT e.*, u.identifiant FROM etudiant e "
        "LEFT JOIN utilisateur u ON u.etudiant_id = e.id ORDER BY e.nom, e.prenom").fetchall()
    return render_template("admin_etudiants.html", etudiants=etudiants, groupes=liste_groupes())


@app.route("/admin/etudiants/<int:eid>/groupe", methods=["POST"])
@connexion_requise("admin")
def admin_groupe_etudiant(eid):
    e = db().execute("SELECT * FROM etudiant WHERE id = ?", (eid,)).fetchone()
    if e is None:
        abort(404)
    groupe = request.form.get("groupe", "").strip() or None
    db().execute("UPDATE etudiant SET groupe = ? WHERE id = ?", (groupe, eid))
    journaliser("changement_groupe", f"{e['prenom']} {e['nom']} : {e['groupe'] or '—'} → {groupe or '—'}")
    db().commit()
    flash(f"{e['prenom']} {e['nom']} est maintenant dans le groupe {groupe or '—'}.", "ok")
    return redirect(url_for("admin_etudiants"))


@app.route("/admin/etudiants/<int:eid>/compte", methods=["POST"])
@connexion_requise("admin")
def admin_compte(eid):
    e = db().execute("SELECT * FROM etudiant WHERE id = ?", (eid,)).fetchone()
    if e is None:
        abort(404)
    mdp = request.form.get("mot_de_passe", "")
    if len(mdp) < MDP_MIN:
        flash(f"Le mot de passe doit faire au moins {MDP_MIN} caractères.", "ko")
        return redirect(url_for("admin_etudiants"))
    u = db().execute("SELECT * FROM utilisateur WHERE etudiant_id = ?", (eid,)).fetchone()
    if u:
        db().execute("UPDATE utilisateur SET mot_de_passe = ? WHERE id = ?",
                     (generate_password_hash(mdp), u["id"]))
        journaliser("reinitialisation_mot_de_passe", u["identifiant"])
        flash(f"Mot de passe de {u['identifiant']} réinitialisé.", "ok")
    else:
        ident = request.form.get("identifiant", "").strip()
        if not ident:
            flash("Indique un identifiant.", "ko")
            return redirect(url_for("admin_etudiants"))
        try:
            db().execute("INSERT INTO utilisateur (identifiant, mot_de_passe, role, etudiant_id) "
                         "VALUES (?,?, 'etudiant', ?)", (ident, generate_password_hash(mdp), eid))
        except sqlite3.IntegrityError:
            flash(f"L'identifiant {ident} est déjà pris.", "ko")
            return redirect(url_for("admin_etudiants"))
        journaliser("creation_compte_etudiant", f"{ident} → {e['prenom']} {e['nom']}")
        flash(f"Compte {ident} créé.", "ok")
    db().commit()
    return redirect(url_for("admin_etudiants"))


@app.route("/admin/groupes", methods=["GET", "POST"])
@connexion_requise("admin")
def admin_groupes():
    if request.method == "POST":
        nom = request.form.get("nom", "").strip()[:30]
        parent = request.form.get("parent", "").strip() or None
        if not nom or "," in nom:
            flash("Nom de groupe invalide (pas de virgule).", "ko")
            return redirect(url_for("admin_groupes"))
        if parent and (parent not in parents() or nom in ancetres(parent)):
            flash("Ce groupe parent est impossible (il créerait une boucle).", "ko")
            return redirect(url_for("admin_groupes"))
        existe = nom in parents()
        db().execute("INSERT INTO groupe (nom, parent) VALUES (?, ?) "
                     "ON CONFLICT(nom) DO UPDATE SET parent = excluded.parent", (nom, parent))
        journaliser("groupe", f"{nom} → dans {parent or 'aucun'}")
        db().commit()
        flash(f"Groupe {nom} {'modifié' if existe else 'ajouté'}.", "ok")
        return redirect(url_for("admin_groupes"))

    lignes = []
    for nom in liste_groupes():
        lignes.append({
            "nom": nom, "parent": parents().get(nom),
            "chemin": " → ".join(sorted(ancetres(nom), key=lambda x: -len(ancetres(x)))),
            "nb": db().execute("SELECT COUNT(*) FROM etudiant WHERE groupe = ?", (nom,)).fetchone()[0],
        })
    return render_template("admin_groupes.html", lignes=lignes, groupes=liste_groupes())


# ---------------------------------------------------------------- import de l'emploi du temps ADE (.ics)
RE_GROUPE = re.compile(r"^(?:(\S+)\s+)?(BUT\s.+)$")
IGNORER = re.compile(r"vacances|facultati", re.I)


def ics_texte(v):
    return (v.replace("\\n", "\n").replace("\\N", "\n").replace("\\,", ",")
             .replace("\\;", ";").replace("\\\\", "\\"))


def ics_evenements(contenu):
    txt = contenu.replace("\r\n", "\n").replace("\r", "\n")
    txt = re.sub(r"\n[ \t]", "", txt)  # lignes repliées (RFC 5545)
    for bloc in re.findall(r"BEGIN:VEVENT\n(.*?)END:VEVENT", txt, re.S):
        champs = {}
        for ligne in bloc.split("\n"):
            if ":" in ligne:
                cle, val = ligne.split(":", 1)
                nom, *params = cle.split(";")
                champs[nom.upper()] = (val, params)
        yield champs


def ics_date(valeur, params):
    if "T" not in valeur:
        return None  # journée entière : ignorée
    if valeur.endswith("Z"):
        d = datetime.strptime(valeur, "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
        return d.astimezone(FUSEAU).replace(tzinfo=None)
    d = datetime.strptime(valeur[:15], "%Y%m%dT%H%M%S")
    tzid = next((p.split("=", 1)[1] for p in params if p.upper().startswith("TZID=")), None)
    if tzid and ZoneInfo:
        try:
            return d.replace(tzinfo=ZoneInfo(tzid)).astimezone(FUSEAU).replace(tzinfo=None)
        except Exception:
            pass
    return d


def ics_description(desc):
    """ADE : une ligne par groupe ('TP1 BUT RT3', 'BUT RT3'), puis les enseignants."""
    groupes, personnes = [], []
    for ligne in ics_texte(desc).split("\n"):
        ligne = ligne.strip()
        if not ligne or ligne.startswith("(Exported"):
            continue
        m = RE_GROUPE.match(ligne)
        if m:
            groupes.append((m.group(1) or m.group(2), m.group(2) if m.group(1) else None))
        else:
            personnes.append(ligne)
    return groupes, personnes


def importer_ics(contenu, ignorer_facultatif=True):
    crees = maj = ignores = 0
    for ev in ics_evenements(contenu):
        intitule = re.sub(r"\s+", " ", ics_texte(ev.get("SUMMARY", ("", []))[0])).strip()[:120] or "Cours"
        if ignorer_facultatif and IGNORER.search(intitule):
            ignores += 1
            continue
        try:
            debut = ics_date(*ev["DTSTART"])
            fin = ics_date(*ev["DTEND"]) if "DTEND" in ev else None
        except (KeyError, ValueError):
            debut = fin = None
        if not debut or not fin or fin <= debut:
            ignores += 1
            continue
        salle = ", ".join(x.strip() for x in ics_texte(ev.get("LOCATION", ("", []))[0]).split(",") if x.strip())
        groupes, personnes = ics_description(ev.get("DESCRIPTION", ("", []))[0])
        for nom, promo in groupes:  # groupes inconnus : rattachés à leur promo
            if promo and promo not in parents():
                db().execute("INSERT OR IGNORE INTO groupe (nom, parent) VALUES (?, NULL)", (promo,))
                parents()[promo] = None
            if nom not in parents():
                db().execute("INSERT OR IGNORE INTO groupe (nom, parent) VALUES (?, ?)", (nom, promo))
                parents()[nom] = promo
        valeurs = (intitule, salle[:60] or "Non précisée", debut.isoformat(), fin.isoformat(),
                   normaliser_groupes(", ".join(n for n, _ in groupes)), ", ".join(personnes)[:120] or None)
        uid = ev.get("UID", ("", []))[0].strip() or None
        existant = db().execute("SELECT id FROM seance WHERE uid_ade = ?", (uid,)).fetchone() if uid else None
        if existant:
            db().execute("UPDATE seance SET intitule = ?, salle = ?, debut = ?, fin = ?, groupe = ?, enseignant = ? "
                         "WHERE id = ?", valeurs + (existant["id"],))
            maj += 1
        else:
            db().execute("INSERT INTO seance (intitule, salle, debut, fin, groupe, enseignant, uid_ade) "
                         "VALUES (?,?,?,?,?,?,?)", valeurs + (uid,))
            crees += 1
    return crees, maj, ignores


@app.route("/admin/import", methods=["GET", "POST"])
@connexion_requise("admin")
def admin_import():
    if request.method == "POST":
        fichier = request.files.get("fichier")
        if not fichier or not fichier.filename.lower().endswith(".ics"):
            flash("Choisis un fichier .ics exporté depuis ADE.", "ko")
            return redirect(url_for("admin_import"))
        contenu = fichier.read().decode("utf-8", errors="replace")
        if "BEGIN:VCALENDAR" not in contenu:
            flash("Ce fichier n'est pas un calendrier .ics valide.", "ko")
            return redirect(url_for("admin_import"))
        crees, maj, ignores = importer_ics(contenu, bool(request.form.get("ignorer")))
        journaliser("import_ics", f"{fichier.filename} : {crees} créés, {maj} mis à jour, {ignores} ignorés")
        db().commit()
        flash(f"Import terminé : {crees} cours créés, {maj} mis à jour, {ignores} ignorés.", "ok")
        return redirect(url_for("admin_calendrier"))
    return render_template("admin_import.html")


# ---------------------------------------------------------------- calendrier administration
@app.route("/admin/calendrier")
@connexion_requise("admin")
def admin_calendrier():
    return render_template("calendrier.html", lecture=False, groupes=liste_groupes(),
                           api=url_for("api_seances"))


@app.route("/admin/api/seances", methods=["GET", "POST"])
@connexion_requise("admin")
def api_seances():
    if request.method == "GET":
        debut, fin = lire_date(request.args.get("start")), lire_date(request.args.get("end"))
        if debut is None or fin is None:
            return erreur_json("Paramètres start et end obligatoires.")
        filtre = request.args.get("groupe", "").strip()
        lignes = [s for s in seances_entre(debut, fin) if not filtre or concerne(s, filtre)]
        return jsonify([seance_vers_json(s, s["nb"]) for s in lignes])

    data = request.get_json(silent=True) or {}
    salle, intitule = texte(data, "salle", longueur=60), texte(data, "intitule", longueur=120)
    groupe = normaliser_groupes(texte(data, "groupe"))
    debut, fin = lire_date(data.get("debut")), lire_date(data.get("fin"))
    try:
        repeter = max(1, min(int(data.get("repeter", 1)), 30))
    except (TypeError, ValueError):
        repeter = 1
    creneaux = []
    for i in range(repeter):
        d = debut + timedelta(weeks=i) if debut else None
        f = fin + timedelta(weeks=i) if fin else None
        probleme = verifier_creneau(salle, d, f)
        if probleme:
            if repeter > 1 and d:
                probleme = f"Semaine du {d:%d/%m} : {probleme}"
            return erreur_json(probleme, 409 if "occupée" in probleme else 400)
        creneaux.append((d, f))
    ids = []
    for d, f in creneaux:
        cur = db().execute(
            "INSERT INTO seance (salle, debut, fin, groupe, intitule) VALUES (?,?,?,?,?)",
            (salle, d.isoformat(), f.isoformat(), groupe, intitule))
        ids.append(cur.lastrowid)
    journaliser("creation_seance",
                f"{intitule or 'cours'} {salle} {debut:%d/%m %H:%M}–{fin:%H:%M}"
                + (f", {repeter} semaines" if repeter > 1 else ""))
    db().commit()
    return jsonify(ids=ids, nb=len(ids)), 201


@app.route("/admin/api/seances/<int:sid>", methods=["PATCH", "DELETE"])
@connexion_requise("admin")
def api_seance(sid):
    s = db().execute("SELECT * FROM seance WHERE id = ?", (sid,)).fetchone()
    if s is None:
        return erreur_json("Cours introuvable.", 404)
    nb = db().execute("SELECT COUNT(*) FROM pointage WHERE seance_id = ?", (sid,)).fetchone()[0]

    if request.method == "DELETE":
        if nb:
            return erreur_json(f"Ce cours a déjà {nb} pointage(s) : il ne peut pas être supprimé. "
                               "Corrige plutôt les présences.", 409)
        db().execute("DELETE FROM seance WHERE id = ?", (sid,))
        journaliser("suppression_seance",
                    f"{s['intitule'] or 'cours'} {s['salle']} {fmt_date(s['debut'])} {fmt_heure(s['debut'])}")
        db().commit()
        return jsonify(ok=True)

    data = request.get_json(silent=True) or {}
    salle = texte(data, "salle", s["salle"], longueur=60)
    groupe = normaliser_groupes(texte(data, "groupe")) if "groupe" in data else s["groupe"]
    intitule = texte(data, "intitule", longueur=120) if "intitule" in data else s["intitule"]
    debut = lire_date(data.get("debut", s["debut"]))
    fin = lire_date(data.get("fin", s["fin"]))
    probleme = verifier_creneau(salle, debut, fin, exclure=sid)
    if probleme:
        return erreur_json(probleme, 409 if "occupée" in probleme else 400)
    db().execute("UPDATE seance SET salle = ?, groupe = ?, intitule = ?, debut = ?, fin = ? WHERE id = ?",
                 (salle, groupe, intitule, debut.isoformat(), fin.isoformat(), sid))
    journaliser("modification_seance",
                f"séance {sid} : {fmt_date(s['debut'])} {fmt_heure(s['debut'])}–{fmt_heure(s['fin'])} {s['salle']}"
                f" → {debut:%d/%m/%Y %H:%M}–{fin:%H:%M} {salle}")
    db().commit()
    s = db().execute("SELECT * FROM seance WHERE id = ?", (sid,)).fetchone()
    return jsonify(seance_vers_json(s, nb))


# ---------------------------------------------------------------- comptes administration / enseignants
@app.route("/admin/comptes", methods=["GET", "POST"])
@connexion_requise("admin")
def admin_comptes():
    if request.method == "POST":
        ident = request.form.get("identifiant", "").strip()[:40]
        mdp = request.form.get("mot_de_passe", "")
        role = request.form.get("role", "")
        if not ident or role not in ("enseignant", "admin"):
            flash("Identifiant et rôle obligatoires.", "ko")
        elif len(mdp) < MDP_MIN:
            flash(f"Le mot de passe doit faire au moins {MDP_MIN} caractères.", "ko")
        else:
            try:
                db().execute("INSERT INTO utilisateur (identifiant, mot_de_passe, role) VALUES (?,?,?)",
                             (ident, generate_password_hash(mdp), role))
                journaliser("creation_compte", f"{ident} ({role})")
                db().commit()
                flash(f"Compte {ident} ({role}) créé.", "ok")
            except sqlite3.IntegrityError:
                flash(f"L'identifiant {ident} est déjà pris.", "ko")
        return redirect(url_for("admin_comptes"))
    comptes = db().execute("SELECT * FROM utilisateur WHERE role != 'etudiant' ORDER BY role, identifiant").fetchall()
    return render_template("admin_comptes.html", comptes=comptes, edt=enseignants_edt_et_comptes(),
                           mdp_defaut=MDP_DEFAUT_ENSEIGNANT)


# ---------------------------------------------------------------- comptes enseignants depuis l'emploi du temps
MDP_DEFAUT_ENSEIGNANT = "123456789"   # provisoire : l'enseignant doit le changer à sa 1re connexion


def enseignants_edt():
    """Noms des enseignants tels qu'ils apparaissent dans les séances importées d'ADE."""
    noms = set()
    for r in db().execute("SELECT enseignant FROM seance WHERE enseignant IS NOT NULL AND enseignant != ''"):
        noms.update(n.strip() for n in r["enseignant"].split(",") if n.strip())
    return sorted(noms, key=str.casefold)


def sans_accents(texte):
    return "".join(c for c in unicodedata.normalize("NFKD", texte) if not unicodedata.combining(c))


def identifiant_propose(nom_ade, pris):
    """« HOAREAU Cédric » → « cedric.hoareau » ; numéroté si déjà pris."""
    mots = sans_accents(nom_ade).split()
    nom = [m for m in mots if m.isupper() and len(m) > 1]
    prenom = [m for m in mots if m not in nom]
    morceaux = (prenom + nom) if nom and prenom else mots
    base = re.sub(r"[^a-z0-9.\-]", "", ".".join(m.lower() for m in morceaux)).strip(".-")[:36] or "enseignant"
    ident, n = base, 2
    while ident in pris:
        ident, n = f"{base}{n}", n + 1
    return ident


def enseignants_edt_et_comptes():
    comptes = {r["enseignant_ade"]: r["identifiant"] for r in
               db().execute("SELECT enseignant_ade, identifiant FROM utilisateur WHERE enseignant_ade IS NOT NULL")}
    pris = {r[0] for r in db().execute("SELECT identifiant FROM utilisateur")}
    lignes = []
    for nom in enseignants_edt():
        if nom in comptes:
            lignes.append({"nom": nom, "identifiant": comptes[nom], "existe": True})
        else:
            ident = identifiant_propose(nom, pris)
            pris.add(ident)
            lignes.append({"nom": nom, "identifiant": ident, "existe": False})
    return lignes


@app.route("/admin/comptes/enseignants-edt", methods=["POST"])
@connexion_requise("admin")
def admin_comptes_edt():
    mdp = request.form.get("mot_de_passe", "") or MDP_DEFAUT_ENSEIGNANT
    if len(mdp) < MDP_MIN:
        flash(f"Le mot de passe doit faire au moins {MDP_MIN} caractères.", "ko")
        return redirect(url_for("admin_comptes"))
    crees = []
    for l in enseignants_edt_et_comptes():
        if l["existe"]:
            continue
        db().execute("INSERT INTO utilisateur (identifiant, mot_de_passe, role, enseignant_ade, mdp_provisoire) "
                     "VALUES (?, ?, 'enseignant', ?, 1)", (l["identifiant"], generate_password_hash(mdp), l["nom"]))
        crees.append(l["identifiant"])
    if crees:
        journaliser("creation_comptes_edt", ", ".join(crees))
        db().commit()
        flash(f"{len(crees)} compte(s) enseignant créé(s) : {', '.join(crees)}. "
              "Mot de passe provisoire, à changer à la première connexion.", "ok")
    else:
        flash("Aucun compte à créer : tous les enseignants de l'emploi du temps en ont déjà un.", "ok")
    return redirect(url_for("admin_comptes"))


@app.route("/admin/comptes/<int:uid>/mot-de-passe", methods=["POST"])
@connexion_requise("admin")
def admin_compte_mdp(uid):
    u = db().execute("SELECT * FROM utilisateur WHERE id = ? AND role != 'etudiant'", (uid,)).fetchone()
    if u is None:
        abort(404)
    mdp = request.form.get("mot_de_passe", "")
    if len(mdp) < MDP_MIN:
        flash(f"Le mot de passe doit faire au moins {MDP_MIN} caractères.", "ko")
    else:
        db().execute("UPDATE utilisateur SET mot_de_passe = ?, mdp_provisoire = 1 WHERE id = ?",
                     (generate_password_hash(mdp), uid))
        journaliser("reinitialisation_mot_de_passe", u["identifiant"])
        db().commit()
        flash(f"Mot de passe de {u['identifiant']} réinitialisé.", "ok")
    return redirect(url_for("admin_comptes"))


# ---------------------------------------------------------------- appel lancé par l'enseignant
FERMETURE_AUTO = timedelta(minutes=15)   # l'appel se ferme seul 15 min après la fin du cours
LECTEUR_HORS_LIGNE = 15                  # secondes sans nouvelles de la borne


AVANCE_APPEL = timedelta(minutes=10)     # l'appel s'ouvre tout seul 10 min avant le début du cours
SEUIL_RETARD_DEFAUT = 10                 # minutes, si l'enseignant n'a rien choisi


def fermer_appels_expires():
    """Ferme les appels des cours finis, ouvre tout seul ceux des cours qui commencent et tire les
    contrôles aléatoires (logique.gerer_appels). Appelé par les pages et à chaque synchro de la borne."""
    logique.gerer_appels(db())


def appels_actifs():
    return db().execute(
        "SELECT a.*, s.intitule, s.salle, s.debut, s.fin FROM appel a JOIN seance s ON s.id = a.seance_id "
        "WHERE a.actif = 1 ORDER BY s.debut").fetchall()


def etat_lecteur():
    lec = db().execute("SELECT * FROM lecteur_etat WHERE id = 1").fetchone()
    if lec is None:
        return {"en_ligne": False, "connecte": False, "maj": None, "adresse": None, "en_attente": 0,
                "message": "La borne d'empreintes ne s'est encore jamais connectée au serveur."}
    age = (maintenant() - datetime.fromisoformat(lec["maj"])).total_seconds()
    en_ligne = age < LECTEUR_HORS_LIGNE
    return {"en_ligne": en_ligne, "connecte": en_ligne and bool(lec["connecte"]), "maj": lec["maj"],
            "adresse": lec["adresse"], "en_attente": lec["en_attente"] or 0,
            "message": lec["message"] if en_ligne else
            f"La borne ne répond plus (dernier contact à {fmt_heure(lec['maj'])})."}


@app.route("/appel")
@connexion_requise(("admin", "enseignant"))
def appel_liste():
    fermer_appels_expires()
    now = maintenant()
    seances = db().execute("SELECT * FROM seance WHERE substr(debut, 1, 10) = ? ORDER BY debut",
                           (now.date().isoformat(),)).fetchall()
    lignes = [{"s": s, "termine": datetime.fromisoformat(s["fin"]) + FERMETURE_AUTO < now,
               "n": compter(bilan_seance(s))} for s in seances]
    actifs = appels_actifs()
    moi = db().execute("SELECT * FROM utilisateur WHERE id = ?", (session["uid"],)).fetchone()
    return render_template("appel_liste.html", lignes=lignes, actifs=actifs,
                           ids_actifs={a["seance_id"] for a in actifs}, lecteur=etat_lecteur(), moi=moi,
                           seuil=moi["seuil_retard"] if moi["seuil_retard"] is not None else SEUIL_RETARD_DEFAUT)


@app.route("/appel/reglages", methods=["POST"])
@connexion_requise("enseignant")
def appel_reglages():
    try:
        seuil = int(request.form.get("seuil_retard", ""))
    except ValueError:
        seuil = -1
    if not 0 <= seuil <= 120:
        flash("Le seuil de retard doit être entre 0 et 120 minutes.", "ko")
    else:
        db().execute("UPDATE utilisateur SET seuil_retard = ? WHERE id = ?", (seuil, session["uid"]))
        journaliser("seuil_retard", f"{seuil} min")
        db().commit()
        flash(f"Tes étudiants seront notés en retard après {seuil} minute(s).", "ok")
    return redirect(url_for("appel_liste"))


@app.route("/appel/<int:sid>/ouvrir", methods=["POST"])
@connexion_requise(("admin", "enseignant"))
def appel_ouvrir(sid):
    s = seance_ou_404(sid)
    now = maintenant()
    if datetime.fromisoformat(s["fin"]) + FERMETURE_AUTO < now:
        flash("Ce cours est terminé : l'appel ne peut plus être lancé.", "ko")
        return redirect(url_for("appel_liste"))
    # Plusieurs cours peuvent avoir leur appel ouvert en même temps (chaque étudiant pointe pour le sien).
    db().execute("INSERT INTO appel (seance_id, ouvert_par, ouvert_le, actif) SELECT ?, ?, ?, 1 "
                 "WHERE NOT EXISTS (SELECT 1 FROM appel WHERE seance_id = ? AND actif = 1)",
                 (sid, session["identifiant"], now.isoformat(), sid))
    journaliser("ouverture_appel", f"séance {sid} {s['intitule'] or 'cours'} {s['salle']}")
    db().commit()
    return redirect(url_for("appel_direct", sid=sid))


@app.route("/appel/<int:sid>/fermer", methods=["POST"])
@connexion_requise(("admin", "enseignant"))
def appel_fermer(sid):
    seance_ou_404(sid)
    db().execute("UPDATE appel SET actif = 0, ferme_le = ?, ferme_par = ? WHERE seance_id = ? AND actif = 1",
                 (maintenant().isoformat(), session["identifiant"], sid))
    journaliser("fermeture_appel", f"séance {sid}")
    db().commit()
    flash("Appel terminé.", "ok")
    return redirect(url_for("appel_liste"))


@app.route("/appel/<int:sid>")
@connexion_requise(("admin", "enseignant"))
def appel_direct(sid):
    s = seance_ou_404(sid)
    return render_template("appel.html", s=s)


@app.route("/appel/<int:sid>/etat.json")
@connexion_requise(("admin", "enseignant"))
def appel_etat(sid):
    s = seance_ou_404(sid)
    fermer_appels_expires()
    a = db().execute("SELECT * FROM appel WHERE seance_id = ? ORDER BY id DESC LIMIT 1", (sid,)).fetchone()
    lignes = bilan_seance(s)
    evenements = db().execute(
        "SELECT * FROM lecteur_evenement WHERE seance_id = ? ORDER BY id DESC LIMIT 15", (sid,)).fetchall()
    return jsonify(
        actif=bool(a and a["actif"]),
        ouvert_par=a["ouvert_par"] if a else None,
        ouvert_le=fmt_heure(a["ouvert_le"]) if a else None,
        lecteur=etat_lecteur(),
        compteurs=compter(lignes),
        lignes=[{"nom": l["etudiant"]["nom"], "prenom": l["etudiant"]["prenom"],
                 "groupe": l["etudiant"]["groupe"], "statut": l["statut"],
                 "libelle": LIBELLES[l["statut"]][0], "heure": l["heure"],
                 "controles": l["controles"], "controles_manques": l["controles_manques"]} for l in lignes],
        autonomie=est_autonomie(s),
        controle=({"fin": fmt_heure(c["fin"])} if (c := controle_en_cours(sid)) else None),
        evenements=[{"heure": e["horodatage"][11:19], "type": e["type"], "message": e["message"]}
                    for e in evenements],
    )


# ---------------------------------------------------------------- empreintes depuis le site
# Le capteur est sur la borne (borne.py), qui interroge le serveur par l'API. Le site lui passe des
# « demandes » par la base : enregistrer une empreinte (admin) ou reconnaître un étudiant
# qui se connecte. Une seule demande à la fois, et jamais pendant un appel (sinon le doigt
# posé pour pointer serait pris par la demande).
DEMANDE_ATTENTE_MAX = timedelta(seconds=40)   # demande jamais prise par le lecteur
DEMANDE_DUREE_MAX = timedelta(seconds=90)     # demande commencée mais jamais finie


def expirer_demandes():
    now = maintenant()
    db().execute("UPDATE lecteur_demande SET statut = 'expire', etape = 'Temps écoulé.', termine_le = ? "
                 "WHERE (statut = 'attente' AND cree_le < ?) OR (statut = 'en_cours' AND cree_le < ?)",
                 (now.isoformat(), (now - DEMANDE_ATTENTE_MAX).isoformat(),
                  (now - DEMANDE_DUREE_MAX).isoformat()))
    db().commit()


def creer_demande(type_, etudiant_id=None, utilisateur_id=None, identifiant=None):
    """Renvoie (id, None) ou (None, message d'erreur).
    Pendant un appel : pas d'enregistrement d'empreinte, et la connexion demande l'identifiant
    (le doigt ne connecte que la personne qui l'a écrit, et compte quand même pour le pointage)."""
    fermer_appels_expires()
    expirer_demandes()
    if not etat_lecteur()["connecte"]:
        return None, "Le lecteur d'empreintes n'est pas connecté au Pi."
    if appels_actifs():
        if type_ == "enrolement":
            return None, "Un appel est en cours : le lecteur sert au pointage, réessaie après le cours."
        if not identifiant:
            return None, "Un cours est en cours : écris d'abord ton identifiant, puis clique sur le bouton."
    if db().execute("SELECT 1 FROM lecteur_demande WHERE statut IN ('attente', 'en_cours')").fetchone():
        return None, "Le lecteur est déjà occupé, réessaie dans quelques secondes."
    cur = db().execute("INSERT INTO lecteur_demande (type, cree_le, etudiant_id, utilisateur_id, identifiant, etape) "
                       "VALUES (?,?,?,?,?,?)", (type_, maintenant().isoformat(), etudiant_id, utilisateur_id,
                                                identifiant or None, "En attente du lecteur…"))
    db().commit()
    return cur.lastrowid, None


def demande_json(d):
    return {"id": d["id"], "statut": d["statut"], "etape": d["etape"], "position": d["position"]}


def annuler_demande(did):
    db().execute("UPDATE lecteur_demande SET statut = 'annule', etape = 'Annulé.', termine_le = ? "
                 "WHERE id = ? AND statut IN ('attente', 'en_cours')", (maintenant().isoformat(), did))
    db().commit()


@app.route("/admin/api/empreinte", methods=["POST"])
@connexion_requise("admin")
def api_empreinte_creer():
    data = request.get_json(silent=True) or {}
    eid, uid = data.get("etudiant_id"), data.get("utilisateur_id")
    if eid is not None and db().execute("SELECT 1 FROM etudiant WHERE id = ?", (eid,)).fetchone() is None:
        return erreur_json("Étudiant introuvable.", 404)
    if uid is not None and db().execute("SELECT 1 FROM utilisateur WHERE id = ? AND role != 'etudiant'",
                                        (uid,)).fetchone() is None:
        return erreur_json("Compte introuvable.", 404)
    did, erreur = creer_demande("enrolement", etudiant_id=eid, utilisateur_id=uid if eid is None else None)
    if erreur:
        return erreur_json(erreur, 409)
    cible = f"étudiant {eid}" if eid else (f"compte {uid}" if uid else "nouvel étudiant")
    journaliser("enrolement_empreinte", f"demande {did}, {cible}")
    db().commit()
    return jsonify(id=did)


@app.route("/admin/api/empreinte/<int:did>")
@connexion_requise("admin")
def api_empreinte_etat(did):
    expirer_demandes()
    d = db().execute("SELECT * FROM lecteur_demande WHERE id = ? AND type = 'enrolement'", (did,)).fetchone()
    if d is None:
        abort(404)
    return jsonify(demande_json(d))


@app.route("/admin/api/empreinte/<int:did>/annuler", methods=["POST"])
@connexion_requise("admin")
def api_empreinte_annuler(did):
    annuler_demande(did)
    return jsonify(ok=True)


@app.route("/mon-empreinte", methods=["POST"])
@connexion_requise(("admin", "enseignant"))
def mon_empreinte_creer():
    did, erreur = creer_demande("enrolement", utilisateur_id=session["uid"])
    if erreur:
        return erreur_json(erreur, 409)
    journaliser("enrolement_empreinte", f"demande {did}, sa propre empreinte")
    db().commit()
    return jsonify(id=did)


@app.route("/mon-empreinte/<int:did>")
@connexion_requise(("admin", "enseignant"))
def mon_empreinte_etat(did):
    expirer_demandes()
    d = db().execute("SELECT * FROM lecteur_demande WHERE id = ? AND utilisateur_id = ?",
                     (did, session["uid"])).fetchone()
    if d is None:
        abort(404)
    return jsonify(demande_json(d))


@app.route("/mon-empreinte/<int:did>/annuler", methods=["POST"])
@connexion_requise(("admin", "enseignant"))
def mon_empreinte_annuler(did):
    if db().execute("SELECT 1 FROM lecteur_demande WHERE id = ? AND utilisateur_id = ?",
                    (did, session["uid"])).fetchone():
        annuler_demande(did)
    return jsonify(ok=True)


@app.route("/login/empreinte", methods=["POST"])
def login_empreinte_creer():
    identifiant = str((request.get_json(silent=True) or {}).get("identifiant", "")).strip()[:40]
    did, erreur = creer_demande("connexion", identifiant=identifiant)
    if erreur:
        return erreur_json(erreur, 409)
    session["demande_connexion"] = did   # seul ce navigateur pourra utiliser le résultat
    return jsonify(id=did)


@app.route("/login/empreinte/<int:did>")
def login_empreinte_etat(did):
    if session.get("demande_connexion") != did:
        abort(403)
    expirer_demandes()
    d = db().execute("SELECT * FROM lecteur_demande WHERE id = ? AND type = 'connexion'", (did,)).fetchone()
    if d is None:
        abort(404)
    if d["statut"] != "ok":
        return jsonify(demande_json(d))
    # Empreinte reconnue : le serveur a trouvé le compte (étudiant, enseignant ou admin).
    db().execute("UPDATE lecteur_demande SET statut = 'utilise' WHERE id = ?", (did,))
    u = db().execute("SELECT * FROM utilisateur WHERE id = ?", (d["resultat_utilisateur_id"],)).fetchone()
    if u is None:
        db().commit()
        return jsonify(statut="echec", etape="Compte introuvable : demande à l'administration.")
    session.clear()
    session.permanent = True
    session.update(uid=u["id"], identifiant=u["identifiant"], role=u["role"], etudiant_id=u["etudiant_id"],
                   mdp_provisoire=bool(u["mdp_provisoire"]))
    journaliser("connexion_empreinte")
    db().commit()
    return jsonify(statut="connecte", etape="Empreinte reconnue, connexion…", redirection=url_for("accueil"))


@app.route("/login/empreinte/<int:did>/annuler", methods=["POST"])
def login_empreinte_annuler(did):
    if session.get("demande_connexion") == did:
        annuler_demande(did)
    return jsonify(ok=True)


# ---------------------------------------------------------------- API de la borne d'empreintes
# La borne (2e Raspberry Pi, borne.py) n'a que le capteur. Toutes les secondes elle appelle
# /api/lecteur/synchro ; quand un doigt est posé, elle envoie sa position à /api/lecteur/lecture.
# Elle s'authentifie avec la clé de .cle_lecteur dans l'en-tête X-Cle-Lecteur. Documentation : README.
_derniere_gestion = [0.0]


def cle_borne_requise(vue):
    @wraps(vue)
    def enveloppe(*args, **kwargs):
        cle = request.headers.get("X-Cle-Lecteur", "")
        if not cle or not secrets.compare_digest(cle, charger_cle_borne()):
            return erreur_json("Clé de la borne absente ou incorrecte.", 401)
        return vue(*args, **kwargs)
    return enveloppe


def donnees_borne():
    return request.get_json(silent=True) or {}


def demande_pour_borne():
    """Prochaine demande qui a besoin du capteur, marquée « en cours ». Pendant un cours, une connexion
    n'a pas besoin du capteur en exclusivité : elle attend le doigt de cette personne (logique.connecter_si_attendu)."""
    appel = bool(appels_actifs())
    while True:
        d = db().execute("SELECT * FROM lecteur_demande WHERE statut = 'attente' ORDER BY id LIMIT 1").fetchone()
        if d is None:
            return None
        if not db().execute("UPDATE lecteur_demande SET statut = 'en_cours' WHERE id = ? AND statut = 'attente'",
                            (d["id"],)).rowcount:
            continue
        db().commit()
        if d["type"] == "connexion" and appel:
            if d["identifiant"]:
                db().execute("UPDATE lecteur_demande SET etape = 'Pose ton doigt sur le lecteur' WHERE id = ?", (d["id"],))
                db().commit()
            else:
                logique.terminer(db(), d, "echec", "Un cours est en cours : écris ton identifiant, puis réessaie.")
            continue
        return {"id": d["id"], "type": d["type"], "identifiant": d["identifiant"],
                "positions_prises": logique.positions_prises(db())}


@app.route("/api/lecteur/synchro", methods=["POST"])
@cle_borne_requise
def api_borne_synchro():
    """Battement de cœur de la borne : elle dit si son capteur marche, le serveur répond s'il y a
    un appel en cours (lire les doigts) et lui passe la prochaine demande d'empreinte."""
    data = donnees_borne()
    connecte = bool(data.get("capteur"))
    if time.monotonic() - _derniere_gestion[0] > 5:
        _derniere_gestion[0] = time.monotonic()
        fermer_appels_expires()
    expirer_demandes()
    logique.expirer_connexions(db())
    actifs = appels_actifs()
    demande = demande_pour_borne() if connecte else None
    now = maintenant()
    if not connecte:
        message = str(data.get("message") or "Capteur non détecté sur la borne.")[:200]
    elif demande:
        message = "Enregistrement d'empreinte en cours" if demande["type"] == "enrolement" else "Connexion par empreinte en cours"
    elif actifs:
        en_controle = any(logique.controle_a(db(), a["seance_id"], now) for a in actifs)
        message = ("Contrôle de présence en cours : " if en_controle else "Appel en cours : ") + \
            ", ".join(f"{a['intitule'] or 'cours'} ({a['salle']})" for a in actifs)
    else:
        message = "Borne prête, en attente du prochain cours"
    db().execute("INSERT INTO lecteur_etat (id, maj, connecte, message, adresse, en_attente) VALUES (1, ?, ?, ?, ?, ?) "
                 "ON CONFLICT(id) DO UPDATE SET maj = excluded.maj, connecte = excluded.connecte, "
                 "message = excluded.message, adresse = excluded.adresse, en_attente = excluded.en_attente",
                 (now.isoformat(), int(connecte), message, request.remote_addr, int(data.get("en_attente") or 0)))
    db().commit()
    return jsonify(appel_en_cours=bool(actifs), message=message, demande=demande, heure=now.isoformat())


@app.route("/api/lecteur/lecture", methods=["POST"])
@cle_borne_requise
def api_borne_lecture():
    """Un doigt posé : {"position": n° dans le capteur (-1 si inconnu), "age": secondes depuis la lecture}.
    `age` permet de rattraper les pointages gardés par la borne pendant une coupure du serveur."""
    data = donnees_borne()
    try:
        position = int(data.get("position"))
        age = max(0, min(int(data.get("age") or 0), 12 * 3600))
    except (TypeError, ValueError):
        return erreur_json("Champs position (entier) et age (secondes) attendus.")
    quand = maintenant() - timedelta(seconds=age)
    if age < 30:
        logique.connecter_si_attendu(db(), position)
    type_, message = logique.pointer(db(), position, quand)
    return jsonify(type=type_, message=message, horodatage=quand.isoformat())


@app.route("/api/lecteur/demande/<int:did>/etape", methods=["POST"])
@cle_borne_requise
def api_borne_etape(did):
    """Avancement d'une demande ({"message": …}, ou rien pour savoir seulement si elle est toujours active)."""
    message = donnees_borne().get("message")
    if message:
        db().execute("UPDATE lecteur_demande SET etape = ? WHERE id = ? AND statut = 'en_cours'", (str(message)[:200], did))
        db().commit()
    d = db().execute("SELECT statut FROM lecteur_demande WHERE id = ?", (did,)).fetchone()
    return jsonify(continuer=bool(d and d["statut"] == "en_cours"))


@app.route("/api/lecteur/demande/<int:did>/fin", methods=["POST"])
@cle_borne_requise
def api_borne_fin(did):
    """Fin d'une demande : {"statut": "ok" | "echec" | "expire", "message"?, "position"?, "deja"?}.
    Réponse pour un enregistrement : {"statut", "message", "effacer": position à effacer du capteur ou null}."""
    data = donnees_borne()
    d = db().execute("SELECT * FROM lecteur_demande WHERE id = ?", (did,)).fetchone()
    if d is None:
        return erreur_json("Demande introuvable.", 404)
    if d["statut"] != "en_cours":
        return jsonify(statut=d["statut"], message=d["etape"], effacer=None)
    statut = data.get("statut")
    if statut == "ok":
        try:
            position = int(data.get("position"))
        except (TypeError, ValueError):
            return erreur_json("Champ position (entier) attendu.")
        if d["type"] == "enrolement":
            statut, message, effacer = logique.finir_enrolement(db(), d, position, bool(data.get("deja")))
            return jsonify(statut=statut, message=message, effacer=effacer)
        statut, message = logique.finir_connexion(db(), d, position)
        return jsonify(statut=statut, message=message, effacer=None)
    message = str(data.get("message") or ("Temps écoulé : aucun doigt détecté." if statut == "expire"
                                          else "Erreur de la borne, réessaie."))[:200]
    logique.terminer(db(), d, "expire" if statut == "expire" else "echec", message)
    return jsonify(statut=statut, message=message, effacer=None)


@app.route("/admin/borne", methods=["GET", "POST"])
@connexion_requise("admin")
def admin_borne():
    if request.method == "POST":
        charger_cle_borne(nouvelle=True)
        journaliser("nouvelle_cle_borne")
        db().commit()
        flash("Nouvelle clé créée : la borne est refusée tant que tu ne lui as pas donné cette clé.", "ok")
        return redirect(url_for("admin_borne"))
    return render_template("admin_borne.html", lecteur=etat_lecteur(), cle=charger_cle_borne(),
                           serveur=request.host_url.rstrip("/"))


@app.route("/admin/journal")
@connexion_requise("admin")
def admin_journal():
    entrees = db().execute("SELECT * FROM journal ORDER BY id DESC LIMIT 300").fetchall()
    return render_template("admin_journal.html", entrees=entrees)


# ---------------------------------------------------------------- espace étudiant
def controle_pour_etudiant():
    """Contrôle aléatoire en cours pour l'étudiant connecté et pas encore validé (sinon None)."""
    if session.get("role") != "etudiant":
        return None
    e = db().execute("SELECT * FROM etudiant WHERE id = ?", (session.get("etudiant_id"),)).fetchone()
    if e is None:
        return None
    now = maintenant().isoformat()
    for c in db().execute("SELECT c.*, s.intitule, s.groupe FROM controle c JOIN seance s ON s.id = c.seance_id "
                          "WHERE c.debut <= ? AND c.fin > ?", (now, now)).fetchall():
        if concerne(c, e["groupe"]) and not db().execute(
                "SELECT 1 FROM controle_pointage WHERE controle_id = ? AND etudiant_id = ?", (c["id"], e["id"])).fetchone():
            return {"fin": fmt_heure(c["fin"]), "intitule": c["intitule"] or "ton cours"}
    return None


app.jinja_env.globals.update(controle_pour_etudiant=controle_pour_etudiant, est_autonomie=est_autonomie)


def etudiant_connecte():
    e = db().execute("SELECT * FROM etudiant WHERE id = ?", (session.get("etudiant_id"),)).fetchone()
    if e is None:
        abort(403)
    return e


@app.route("/etudiant/calendrier")
@connexion_requise("etudiant")
def etudiant_calendrier():
    e = etudiant_connecte()
    return render_template("calendrier.html", lecture=True, e=e, api=url_for("api_etudiant_seances"))


@app.route("/etudiant/api/seances")
@connexion_requise("etudiant")
def api_etudiant_seances():
    e = etudiant_connecte()
    debut, fin = lire_date(request.args.get("start")), lire_date(request.args.get("end"))
    if debut is None or fin is None:
        return erreur_json("Paramètres start et end obligatoires.")
    pointages = {p["seance_id"]: p for p in
                 db().execute("SELECT * FROM pointage WHERE etudiant_id = ?", (e["id"],))}
    now = maintenant()
    resultat = []
    for s in seances_entre(debut, fin):
        if s["id"] in pointages or concerne(s, e["groupe"]):
            resultat.append(seance_vers_json(s, statut=statut_etudiant(s, pointages.get(s["id"]), now)))
    return jsonify(resultat)


@app.route("/etudiant")
@connexion_requise("etudiant")
def etudiant_accueil():
    e = etudiant_connecte()
    now = maintenant()
    pointages = {p["seance_id"]: p for p in
                 db().execute("SELECT * FROM pointage WHERE etudiant_id = ?", (e["id"],))}
    seances = db().execute("SELECT * FROM seance WHERE debut <= ? ORDER BY debut DESC",
                           (now.isoformat(),)).fetchall()
    lignes, total = [], {"present": 0, "retard": 0, "absent": 0, "justifie": 0}
    for s in seances:
        if s["id"] not in pointages and not concerne(s, e["groupe"]):
            continue
        p = pointages.get(s["id"])
        statut = statut_etudiant(s, p, now)
        if statut in total:
            total[statut] += 1
        lignes.append({"s": s, "statut": statut,
                       "heure": fmt_heure(p["horodatage"]) if p and p["statut"] in ("present", "retard") else "",
                       "motif": (p["motif"] or "") if p else ""})
    return render_template("etudiant.html", e=e, lignes=lignes[:300], total=total)


@app.errorhandler(403)
def interdit(_e):
    return render_template("erreur.html", code=403, message="Accès interdit."), 403


@app.errorhandler(404)
def introuvable(_e):
    return render_template("erreur.html", code=404, message="Page introuvable."), 404


@app.errorhandler(413)
def trop_gros(_e):
    return render_template("erreur.html", code=413, message="Fichier trop volumineux (5 Mo maximum)."), 413


init_db()
charger_cle_borne()   # crée .cle_lecteur au premier démarrage
