#!/bin/bash
# Met à jour la plateforme depuis GitHub et relance le serveur web.
# Usage (sur le Pi) : bash ~/sae502/maj.sh
set -e
cd "$(dirname "$0")"
git pull --ff-only
source venv/bin/activate
pip install -q -r requirements.txt
pkill -f "flask --app app run" || true
nohup flask --app app run --host 0.0.0.0 --port 5000 > web.log 2>&1 &
sleep 1
echo "Plateforme à jour : $(git log -1 --format='%h %s')"
echo "Adresse : http://$(hostname -I | awk '{print $1}'):5000"
