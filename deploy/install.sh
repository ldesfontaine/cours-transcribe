#!/usr/bin/env bash
# Installation idempotente du serveur local + service systemd utilisateur.
set -euo pipefail

root="$(cd "$(dirname "$0")/.." && pwd)"
data="$HOME/.local/share/cours-transcribe"
unit_dir="$HOME/.config/systemd/user"

command -v ffmpeg >/dev/null || { echo "ffmpeg requis (ex. sudo apt install ffmpeg)" >&2; exit 1; }
command -v systemctl >/dev/null || { echo "systemd requis" >&2; exit 1; }

[ -x "$data/venv/bin/python" ] || python3 -m venv "$data/venv"
"$data/venv/bin/python" -m pip install --quiet --upgrade faster-whisper "onnx-asr[cpu,hub]"
"$data/venv/bin/python" -c "import faster_whisper, onnx_asr, numpy"

mkdir -p "$data/app" "$unit_dir" "$HOME/cours-transcripts"
rm -rf "$data/app/cours_transcribe"
cp -r "$root/server/cours_transcribe" "$data/app/"
find "$data/app" -name __pycache__ -prune -exec rm -rf {} +
install -m 644 "$root/deploy/cours-transcribe.service" "$unit_dir/"

systemctl --user daemon-reload
systemctl --user enable cours-transcribe.service
systemctl --user restart cours-transcribe.service
echo "OK : service démarré. Vérification : curl http://127.0.0.1:8765/health"
echo "Le premier usage de chaque modèle le télécharge."
