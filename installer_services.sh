#!/bin/bash
# À lancer UNE fois sur le Pi : bash ~/sae502/installer_services.sh
# Installe le site web et le lecteur d'empreintes comme services qui démarrent seuls au boot.
set -e
DIR="$(cd "$(dirname "$0")" && pwd)"
UNITES="$HOME/.config/systemd/user"
mkdir -p "$UNITES"

cat > "$UNITES/presences-web.service" <<UNIT
[Unit]
Description=Plateforme de présences (site web)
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

cat > "$UNITES/presences-lecteur.service" <<UNIT
[Unit]
Description=Lecteur d'empreintes (pointage pendant l'appel)
After=presences-web.service

[Service]
WorkingDirectory=$DIR
Environment=PYTHONUNBUFFERED=1
ExecStart=$DIR/venv/bin/python $DIR/lecteur.py
Restart=always
RestartSec=3

[Install]
WantedBy=default.target
UNIT

# Arrête les anciens lancements manuels (flask en nohup, pointage.py)
pkill -f "flask --app app run" || true
pkill -f "pointage.py" || true

# Les services utilisateur continuent sans session ouverte et démarrent au boot
sudo loginctl enable-linger "$USER"
systemctl --user daemon-reload
systemctl --user enable --now presences-web.service presences-lecteur.service
sleep 3
systemctl --user --no-pager --lines=0 status presences-web.service presences-lecteur.service | grep -E "presences|Active:"
echo
echo "Site : http://$(hostname -I | awk '{print $1}'):5000"
echo "Journaux du lecteur : journalctl --user -u presences-lecteur -f"
