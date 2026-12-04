#!/usr/bin/python3
"""Test du lecteur d'empreintes IBM (sans le service de la borne). Pilote le lecteur d'empreintes IBM (UPEK TouchStrip, USB 0483:2016) avec libfprint.

  /usr/bin/python3 test_lecteur_ibm.py info               -> infos sur le lecteur
  /usr/bin/python3 test_lecteur_ibm.py enroll  NOM        -> 3 balayages, enregistre NOM.fpt
  /usr/bin/python3 test_lecteur_ibm.py verify  NOM        -> 1 balayage, compare avec NOM.fpt
"""
import sys
import gi
gi.require_version("FPrint", "2.0")
from gi.repository import FPrint, GLib


def ouvrir():
    ctx = FPrint.Context()
    ctx.enumerate()
    devs = ctx.get_devices()
    if not devs:
        sys.exit("Aucun lecteur détecté (lsusb doit montrer 0483:2016).")
    dev = devs[0]
    dev.open_sync(None)
    return dev


def info(dev):
    print("Pilote :", dev.get_driver(), "|", dev.get_name())
    print("Type :", dev.get_scan_type().value_nick, "| balayages à l'enregistrement :", dev.get_nr_enroll_stages())
    for f in ("VERIFY", "IDENTIFY", "CAPTURE", "STORAGE"):
        print(f" {f:9}", dev.has_feature(getattr(FPrint.DeviceFeature, f)))


def enroll(dev, nom):
    modele = FPrint.Print.new(dev)
    modele.set_username(nom)

    def progression(*args):
        etape = next((a for a in args if isinstance(a, int) and not isinstance(a, bool)), 0)
        err = next((a for a in args if isinstance(a, GLib.Error)), None)
        if err:
            print("  balayage raté :", err.message, "-> recommence")
        else:
            print(f"  balayage {etape}/{dev.get_nr_enroll_stages()} OK")

    print(f"Glisse le doigt {dev.get_nr_enroll_stages()} fois sur le lecteur…")
    empreinte = dev.enroll_sync(modele, None, progression, None)
    donnees = empreinte.serialize()
    if isinstance(donnees, tuple):
        donnees = next(x for x in donnees if not isinstance(x, bool))
    donnees = bytes(donnees)
    with open(f"{nom}.fpt", "wb") as f:
        f.write(donnees)
    print(f"Enregistré dans {nom}.fpt ({len(donnees)} octets, format UPEK opaque)")
    print("Début du modèle :", donnees[:64].hex())


def verify(dev, nom):
    with open(f"{nom}.fpt", "rb") as f:
        empreinte = FPrint.Print.deserialize(f.read())
    print("Glisse le doigt une fois…")
    correspond, _lu = dev.verify_sync(empreinte, None, None, None)
    print("MÊME DOIGT" if correspond else "PAS LE MÊME DOIGT")


if __name__ == "__main__":
    if len(sys.argv) < 2 or sys.argv[1] not in ("info", "enroll", "verify") \
            or (sys.argv[1] != "info" and len(sys.argv) < 3):
        sys.exit(__doc__)
    dev = ouvrir()
    try:
        if sys.argv[1] == "info":
            info(dev)
        elif sys.argv[1] == "enroll":
            enroll(dev, sys.argv[2])
        else:
            verify(dev, sys.argv[2])
    finally:
        dev.close_sync(None)
