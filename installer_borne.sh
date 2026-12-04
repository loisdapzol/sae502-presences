#!/bin/bash
# À lancer UNE fois sur la borne (le Raspberry Pi avec l'écran et le clavier) :
#   bash ~/sae502/installer_borne.sh http://192.168.41.10:5000 <clé> [ibm|aucun] [lcd35|hdmi]
# La clé est affichée sur le site, page Admin → Borne. Relancer le script la change (nouvelle clé, autre serveur).
# 3e paramètre : lecteur d'empreintes (ibm par défaut : lettre puis doigt ; aucun : lettre seule, pour tester).
# 4e paramètre : écran (lcd35 par défaut : écran tactile 3.5" 480×320 sur les broches GPIO ; hdmi : écran HDMI).
set -e
DIR="$(cd "$(dirname "$0")" && pwd)"
SERVEUR="${1:?Usage : bash installer_borne.sh http://ADRESSE_DU_SERVEUR:5000 CLE [ibm|aucun] [lcd35|hdmi]}"
CLE="${2:?Usage : bash installer_borne.sh http://ADRESSE_DU_SERVEUR:5000 CLE [ibm|aucun] [lcd35|hdmi]}"
LECTEUR="${3:-ibm}"
ECRAN="${4:-lcd35}"
# Réglage du tactile de l'écran 3.5" : si le doigt et le point touché ne correspondent pas, essayer
# "invy", "invx,invy", "swapxy,invx"… puis relancer ce script et redémarrer.
TACTILE="${TACTILE:-invx}"
# Étalonnage du tactile (le capteur ne couvre que ~6 % → 95 % de l'écran) : x' = a·x + c, y' = e·y + f
CALIBRAGE="${CALIBRAGE:-1.104 0 -0.052 0 1.104 -0.052}"
CONFIG_BOOT=/boot/firmware/config.txt
UNITES="$HOME/.config/systemd/user"

echo "1/6 Paquets (navigateur pour l'écran, pilote du lecteur si LECTEUR=ibm)"
PAQUETS="chromium curl wlr-randr"
[ "$LECTEUR" = "ibm" ] && PAQUETS="$PAQUETS libfprint-2-2 gir1.2-fprint-2.0 python3-gi"
sudo apt-get install -y -q $PAQUETS >/dev/null

echo "2/6 Configuration (borne.env, lisible par toi seul)"
umask 077
cat > "$DIR/borne.env" <<CONF
SERVEUR=$SERVEUR
CLE_LECTEUR=$CLE
LECTEUR=$LECTEUR
PORT_ECRAN=8080
ECRAN=$ECRAN
CONF
umask 022

echo "3/6 Accès au lecteur d'empreintes"
if [ "$LECTEUR" = "ibm" ]; then
  echo 'SUBSYSTEM=="usb", ATTRS{idVendor}=="0483", ATTRS{idProduct}=="2016", MODE="0664", GROUP="plugdev"' \
    | sudo tee /etc/udev/rules.d/70-lecteur-ibm.rules >/dev/null
  sudo udevadm control --reload-rules && sudo udevadm trigger --subsystem-match=usb
  echo "   Lecteur IBM (USB 0483:2016) autorisé pour le groupe plugdev"
else
  echo "   Aucun lecteur : pointage par lettre seule (test)"
fi

echo "4/6 Écran"
DEBUT="# >>> borne SAE502 : écran 3.5\""
FIN="# <<< borne SAE502"
sudo sed -i "/^$DEBUT/,/^$FIN/d" "$CONFIG_BOOT"     # retire l'ancien réglage s'il y en a un
if [ "$ECRAN" = "lcd35" ]; then
  # Écran 3.5" « RPi LCD » (ILI9486 + tactile XPT2046 sur SPI), pilote DRM : marche avec le bureau Wayland.
  OPTIONS="drm,speed=16000000"     # le passage en paysage est fait par kiosque.sh
  for o in ${TACTILE//,/ }; do OPTIONS="$OPTIONS,$o"; done
  printf '%s\n' "$DEBUT" "[all]" "dtparam=spi=on" "dtoverlay=piscreen,$OPTIONS" "$FIN" | sudo tee -a "$CONFIG_BOOT" >/dev/null
  echo "KERNEL==\"event*\", ATTRS{name}==\"ADS7846 Touchscreen\", ENV{LIBINPUT_CALIBRATION_MATRIX}=\"$CALIBRAGE\""     | sudo tee /etc/udev/rules.d/71-tactile-borne.rules >/dev/null
  echo "   Écran tactile 3.5\" activé ($CONFIG_BOOT) : redémarrer la borne pour l'allumer"
else
  sudo rm -f /etc/udev/rules.d/71-tactile-borne.rules
  echo "   Écran HDMI"
fi

echo "5/6 Service presences-borne (démarre tout seul au boot)"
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

echo "6/6 Écran en plein écran à l'ouverture de session"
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
