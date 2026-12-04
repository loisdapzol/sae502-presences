#!/bin/bash
# À lancer UNE fois sur la borne (le Raspberry Pi avec l'écran et le clavier) :
#   bash ~/sae502/installer_borne.sh http://192.168.41.10:5000 <clé> [ibm|aucun]
# La clé est affichée sur le site, page Admin → Borne. Relancer le script la change (nouvelle clé, autre serveur).
# 3e paramètre : lecteur d'empreintes (ibm par défaut : lettre puis doigt ; aucun : lettre seule, pour tester).
set -e
DIR="$(cd "$(dirname "$0")" && pwd)"
SERVEUR="${1:?Usage : bash installer_borne.sh http://ADRESSE_DU_SERVEUR:5000 CLE [ibm|aucun]}"
CLE="${2:?Usage : bash installer_borne.sh http://ADRESSE_DU_SERVEUR:5000 CLE [ibm|aucun]}"
LECTEUR="${3:-ibm}"
UNITES="$HOME/.config/systemd/user"

echo "1/5 Paquets (navigateur pour l'écran, pilote du lecteur si LECTEUR=ibm)"
PAQUETS="chromium curl"
[ "$LECTEUR" = "ibm" ] && PAQUETS="$PAQUETS libfprint-2-2 gir1.2-fprint-2.0 python3-gi"
sudo apt-get install -y -q $PAQUETS >/dev/null

echo "2/5 Configuration (borne.env, lisible par toi seul)"
umask 077
cat > "$DIR/borne.env" <<CONF
SERVEUR=$SERVEUR
CLE_LECTEUR=$CLE
LECTEUR=$LECTEUR
PORT_ECRAN=8080
CONF
umask 022

echo "3/5 Accès au lecteur d'empreintes"
if [ "$LECTEUR" = "ibm" ]; then
  echo 'SUBSYSTEM=="usb", ATTRS{idVendor}=="0483", ATTRS{idProduct}=="2016", MODE="0664", GROUP="plugdev"' \
    | sudo tee /etc/udev/rules.d/70-lecteur-ibm.rules >/dev/null
  sudo udevadm control --reload-rules && sudo udevadm trigger --subsystem-match=usb
  echo "   Lecteur IBM (USB 0483:2016) autorisé pour le groupe plugdev"
else
  echo "   Aucun lecteur : pointage par lettre seule (test)"
fi

echo "4/5 Service presences-borne (démarre tout seul au boot)"
mkdir -p "$UNITES"
cat > "$UNITES/presences-borne.service" <<UNIT
[Unit]
Description=Borne de pointage (lettre + empreinte, envoie les pointages au serveur)
After=network-online.target

[Service]
WorkingDirectory=$DIR
EnvironmentFile=$DIR/borne.env
Environment=PYTHONUNBUFFERED=1
ExecStart=/usr/bin/python3 $DIR/borne.py
Restart=always
RestartSec=3

[Install]
WantedBy=default.target
UNIT
sudo loginctl enable-linger "$USER"
systemctl --user daemon-reload
systemctl --user enable presences-borne.service
systemctl --user restart presences-borne.service

echo "5/5 Écran en plein écran à l'ouverture de session"
mkdir -p "$HOME/.config/autostart"
cat > "$HOME/.config/autostart/borne-kiosque.desktop" <<DESK
[Desktop Entry]
Type=Application
Name=Borne de pointage
Exec=bash $DIR/kiosque.sh
X-GNOME-Autostart-enabled=true
DESK

sleep 3
systemctl --user --no-pager -n 5 status presences-borne.service | grep -E "Active:|Borne|Écran|Lecteur|Serveur" || true
echo
echo "Test de l'API depuis la borne :"
curl -s -m 5 -X POST -H "Content-Type: application/json" -H "X-Cle-Lecteur: $CLE" \
  -d "{\"capteur\": false}" "$SERVEUR/api/lecteur/synchro" | head -c 300; echo
echo "L'écran de pointage s'ouvre en plein écran au prochain démarrage (sudo reboot), ou tout de suite :"
echo "   bash $DIR/kiosque.sh &"
