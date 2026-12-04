#!/bin/bash
# À lancer UNE fois sur la borne (le Raspberry Pi qui a le capteur d'empreintes) :
#   bash ~/sae502/installer_borne.sh http://192.168.41.10:5000 <clé>
# La clé est affichée sur le site, page Admin → Borne. Relancer le script la change (nouvelle clé, autre serveur).
set -e
DIR="$(cd "$(dirname "$0")" && pwd)"
SERVEUR="${1:?Usage : bash installer_borne.sh http://ADRESSE_DU_SERVEUR:5000 CLE}"
CLE="${2:?Usage : bash installer_borne.sh http://ADRESSE_DU_SERVEUR:5000 CLE}"
UNITES="$HOME/.config/systemd/user"

echo "1/4 Environnement Python et bibliothèque du capteur"
[ -d "$DIR/venv" ] || python3 -m venv "$DIR/venv"
"$DIR/venv/bin/pip" install -q pyfingerprint

echo "2/4 Configuration (borne.env, lisible par toi seul)"
umask 077
cat > "$DIR/borne.env" <<CONF
SERVEUR=$SERVEUR
CLE_LECTEUR=$CLE
LECTEUR_PORT=/dev/ttyUSB0
CONF
umask 022

echo "3/4 Accès au port série du capteur"
sudo usermod -aG dialout "$USER"

echo "4/4 Service presences-borne (démarre tout seul au boot)"
mkdir -p "$UNITES"
cat > "$UNITES/presences-borne.service" <<UNIT
[Unit]
Description=Borne d'empreintes (envoie les pointages au serveur)
After=network-online.target

[Service]
WorkingDirectory=$DIR
EnvironmentFile=$DIR/borne.env
Environment=PYTHONUNBUFFERED=1
ExecStart=$DIR/venv/bin/python $DIR/borne.py
Restart=always
RestartSec=3

[Install]
WantedBy=default.target
UNIT
sudo loginctl enable-linger "$USER"
systemctl --user daemon-reload
systemctl --user enable presences-borne.service
systemctl --user restart presences-borne.service
sleep 4
systemctl --user --no-pager -n 5 status presences-borne.service | grep -E "Active:|Borne|Capteur|Serveur|clé" || true
echo
echo "Test de l'API depuis la borne :"
curl -s -m 5 -X POST -H "Content-Type: application/json" -H "X-Cle-Lecteur: $CLE" -d '{"capteur": false}' \
  "$SERVEUR/api/lecteur/synchro" | head -c 300; echo
echo "Si le capteur n'est pas détecté : débranche/rebranche-le, puis redémarre la borne (sudo reboot) pour le groupe dialout."
