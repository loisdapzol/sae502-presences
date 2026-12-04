"""Ancien service lecteur (capteur branché sur le serveur) : remplacé par la borne (borne.py).

Le capteur est maintenant sur un 2e Raspberry Pi, qui envoie les pointages au serveur par l'API
/api/lecteur/… (voir README). La logique des appels et des pointages est dans logique.py.
"""
raise SystemExit("lecteur.py n'est plus utilisé : installe la borne avec installer_borne.sh (voir README).")
