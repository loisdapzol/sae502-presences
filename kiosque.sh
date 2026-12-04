#!/bin/bash
# Affiche l'écran de la borne (lettre puis empreinte) en plein écran. Lancé à l'ouverture de la session
# graphique de la borne (~/.config/autostart/borne-kiosque.desktop, créé par installer_borne.sh).
# Pour quitter le plein écran : Alt+F4, ou Ctrl+Alt+T pour un terminal.
PAGE="http://127.0.0.1:${PORT_ECRAN:-8080}"
until curl -s -o /dev/null "$PAGE/etat"; do sleep 1; done   # attend que borne.py ait démarré
exec chromium --ozone-platform=wayland --kiosk --start-fullscreen --start-maximized --disable-features=Translate --lang=fr --noerrdialogs --disable-infobars --no-first-run --incognito \
  --disable-session-crashed-bubble --password-store=basic --check-for-update-interval=31536000 "$PAGE"
