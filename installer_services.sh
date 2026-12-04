#!/bin/bash
# À lancer UNE fois sur le SERVEUR : bash ~/sae502/installer_services.sh
# Installe le site web comme service qui démarre seul au boot. Le capteur est sur la borne
# (2e Raspberry Pi) : voir installer_borne.sh.
set -e
DIR="$(cd "$(dirname "$0")" && pwd)"
UNITES="$HOME/.config/systemd/user"
mkdir -p "$UNITES"

cat > "$UNITES/presences-web.service" <<UNIT
[Unit]
Description=Plateforme de présences (site web + API de la borne)
After=network-online.target

[Service]
WorkingDirectory=$DIR
Environment=PYTHONUNBUFFERED=1
ExecStart=$DIR/venv/bin/flask --app app run --host 0.0.0.0 --port 5000
Restart=always
RestartSec=3

[Install]
WantedBy=default.target
UNIT

# Ancienne version (capteur branché sur le serveur) : le service lecteur n'existe plus
if systemctl --user is-enabled presences-lecteur.service >/dev/null 2>&1; then
  systemctl --user disable --now presences-lecteur.service
fi
pkill -f "flask --app app run" || true

sudo loginctl enable-linger "$USER"
systemctl --user daemon-reload
systemctl --user enable --now presences-web.service
sleep 3
systemctl --user --no-pager --lines=0 status presences-web.service | grep -E "presences|Active:"
echo
echo "Site : http://$(hostname -I | awk '{print $1}'):5000"
echo "Clé de la borne : cat $DIR/.cle_lecteur (ou page Admin → Borne)"
