#!/bin/bash
# Affiche l'écran de la borne (lettre puis empreinte) en plein écran. Lancé à l'ouverture de la session
# graphique de la borne (~/.config/autostart/borne-kiosque.desktop, créé par installer_borne.sh).
# Pour quitter le plein écran : Alt+F4, ou Ctrl+Alt+T pour un terminal.
DIR="$(cd "$(dirname "$0")" && pwd)"
[ -f "$DIR/borne.env" ] && . "$DIR/borne.env"
PAGE="http://127.0.0.1:${PORT_ECRAN:-8080}"

# Écran tactile 3.5" (SPI) : on n'affiche que lui, sinon la page pourrait s'ouvrir sur l'écran HDMI.
if [ "${ECRAN:-hdmi}" = "lcd35" ] && command -v wlr-randr >/dev/null; then
  for _ in $(seq 20); do wlr-randr | grep -q '^SPI-' && break; sleep 1; done
  if wlr-randr | grep -q '^SPI-'; then
    # Toujours en paysage (480×320) : si le pilote donne du portrait (320×480), on tourne l'image.
    # Image à l'envers ? ROTATION_ECRAN=180 (ou 270 si le pilote est en portrait) dans borne.env.
    LCD=$(wlr-randr | grep -o '^SPI-[0-9]*' | head -1)
    MODE=$(wlr-randr | sed -n "/^$LCD /,/^[A-Za-z]/p" | grep -m1 -o '[0-9]*x[0-9]* px.*current' | cut -d' ' -f1)
    if [ -n "$ROTATION_ECRAN" ]; then ROTATION="$ROTATION_ECRAN"
    elif [ "${MODE%x*}" -lt "${MODE#*x}" ] 2>/dev/null; then ROTATION=90
    else ROTATION=normal; fi
    wlr-randr --output "$LCD" --transform "$ROTATION"
    for sortie in $(wlr-randr | grep -E '^[A-Za-z]' | grep -v '^SPI-' | cut -d' ' -f1); do
      wlr-randr --output "$sortie" --off
    done
  else
    echo "Écran 3.5\" introuvable (pas de sortie SPI) : affichage sur l'écran HDMI." >&2
  fi
fi

until curl -s -o /dev/null "$PAGE/etat"; do sleep 1; done   # attend que borne.py ait démarré
exec chromium --ozone-platform=wayland --kiosk --start-fullscreen --start-maximized --disable-features=Translate --lang=fr --noerrdialogs --disable-infobars --no-first-run --incognito \
  --disable-pinch --overscroll-history-navigation=0 \
  --disable-session-crashed-bubble --password-store=basic --check-for-update-interval=31536000 --app="$PAGE"
