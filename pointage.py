"""Pointage par empreinte. Usage : python pointage.py [SALLE]   (ex. python pointage.py RT-GENIE-INFO)"""
import sqlite3
import sys
import time
from datetime import datetime, timedelta

from pyfingerprint.pyfingerprint import PyFingerprint

SALLE = sys.argv[1] if len(sys.argv) > 1 else "SALLE1"   # salle où se trouve le lecteur
SEUIL_RETARD_MIN = 10
AVANCE_MIN = 15          # on peut pointer jusqu'à 15 min avant le début
PORT = "/dev/ttyUSB0"

f = PyFingerprint(PORT, 57600, 0xFFFFFFFF, 0x00000000)
if not f.verifyPassword():
    raise SystemExit("Capteur non accessible")
db = sqlite3.connect("presences.db")


def seance_en_cours(now):
    """Cours en cours (ou qui commence dans 15 min) dans cette salle."""
    lignes = db.execute(
        "SELECT id, debut, salle FROM seance WHERE debut <= ? AND fin >= ? ORDER BY debut",
        ((now + timedelta(minutes=AVANCE_MIN)).isoformat(timespec="seconds"),
         now.isoformat(timespec="seconds"))).fetchall()
    for sid, debut, salles in lignes:
        if SALLE in [x.strip() for x in salles.split(",")]:   # ADE : "RT-GB-TD2, SPLATE"
            return sid, datetime.fromisoformat(debut)
    return None


print(f"Pointage actif - salle {SALLE} (Ctrl+C pour arrêter)")
try:
    while True:
        if not f.readImage():
            time.sleep(0.1)
            continue
        f.convertImage(0x01)
        pos, score = f.searchTemplate()
        now = datetime.now()
        heure = now.strftime("%H:%M:%S")
        if pos == -1:
            print(heure, "Empreinte inconnue")
            time.sleep(2)
            continue
        et = db.execute("SELECT id, nom, prenom FROM etudiant WHERE empreinte_id = ?", (pos,)).fetchone()
        if et is None:
            print(heure, f"Position {pos} non liée à un étudiant")
            time.sleep(2)
            continue
        seance = seance_en_cours(now)
        if seance is None:
            sid, statut = None, "hors_seance"
        else:
            sid, debut = seance
            statut = "present" if now <= debut + timedelta(minutes=SEUIL_RETARD_MIN) else "retard"
            deja = db.execute("SELECT 1 FROM pointage WHERE etudiant_id = ? AND seance_id = ?",
                              (et[0], sid)).fetchone()
            if deja:
                print(heure, f"{et[2]} {et[1]} : déjà pointé")
                time.sleep(2)
                continue
        db.execute("INSERT INTO pointage (etudiant_id, seance_id, salle, horodatage, statut) "
                   "VALUES (?,?,?,?,?)", (et[0], sid, SALLE, now.isoformat(timespec="seconds"), statut))
        db.commit()
        print(f"{heure} {et[2]} {et[1]} : {statut}")
        time.sleep(2)
except KeyboardInterrupt:
    print("Arrêt")
