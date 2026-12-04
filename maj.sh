#!/bin/bash
# Met à jour depuis GitHub et relance ce qui tourne sur CE Pi (serveur et/ou borne).
# Usage : bash ~/sae502/maj.sh
set -e
cd "$(dirname "$0")"
git pull --ff-only
systemctl --user daemon-reload

if systemctl --user is-enabled presences-web.service >/dev/null 2>&1; then
  venv/bin/pip install -q -r requirements.txt
  [ -f .db_mariadb ] || echo "Base MariaDB pas encore installée : lance bash installer_mariadb.sh"
  # Ancienne version : le capteur était sur le serveur. Il est maintenant sur la borne.
  if systemctl --user is-enabled presences-lecteur.service >/dev/null 2>&1; then
    systemctl --user disable --now presences-lecteur.service
    echo "Ancien service lecteur arrêté : le capteur se branche maintenant sur la borne."
  fi
  systemctl --user restart presences-web.service
  echo "Serveur relancé : http://$(hostname -I | awk '{print $1}'):5000"
fi
if systemctl --user is-enabled presences-borne.service >/dev/null 2>&1; then
  systemctl --user restart presences-borne.service   # borne.py n'utilise que Python de base (+ libfprint si lecteur)
  echo "Borne relancée."
fi
if ! systemctl --user is-enabled presences-web.service >/dev/null 2>&1 \
   && ! systemctl --user is-enabled presences-borne.service >/dev/null 2>&1; then
  echo "Rien d'installé ici : serveur → bash installer_services.sh ; borne → bash installer_borne.sh …"
fi
sleep 2
echo "Version : $(git log -1 --format='%h %s')"
