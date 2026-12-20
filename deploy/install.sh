#!/usr/bin/env bash
# Installation idempotente du serveur local + service systemd utilisateur.
set -euo pipefail

root="$(cd "$(dirname "$0")/.." && pwd)"
data="$HOME/.local/share/cours-transcribe"
unit_dir="$HOME/.config/systemd/user"

command -v ffmpeg >/dev/null || { echo "ffmpeg requis (ex. sudo apt install ffmpeg)" >&2; exit 1; }
command -v systemctl >/dev/null || { echo "systemd requis" >&2; exit 1; }

[ -x "$data/venv/bin/python" ] || python3 -m venv "$data/venv"
py="$data/venv/bin/python"
"$py" -m pip install --quiet --upgrade pip
# Moteurs : faster-whisper (small/medium), Parakeet (onnx-asr), whisper.cpp (pywhispercpp).
"$py" -m pip install --quiet --upgrade faster-whisper "onnx-asr[cpu,hub]"

# whisper.cpp : wheel CPU par défaut (fiable). Pour l'accélération GPU Vulkan (iGPU AMD/Intel),
# relancer avec COURS_VULKAN=1 — nécessite les en-têtes Vulkan + le compilateur de shaders glslc
# (paquets système, ex. Debian/Parrot : sudo apt install libvulkan-dev glslc) et cmake.
if [ "${COURS_VULKAN:-0}" = "1" ] && command -v glslc >/dev/null \
    && { pkg-config --exists vulkan 2>/dev/null || [ -f /usr/include/vulkan/vulkan.h ]; }; then
  echo "Vulkan détecté : compilation de pywhispercpp avec GGML_VULKAN=1…"
  "$py" -m pip install --quiet cmake
  if ! CMAKE_ARGS="-DGGML_VULKAN=1" "$py" -m pip install --quiet --no-binary pywhispercpp --force-reinstall pywhispercpp; then
    echo "Échec de la compilation Vulkan : repli sur le wheel CPU." >&2
    "$py" -m pip install --quiet pywhispercpp
  fi
else
  [ "${COURS_VULKAN:-0}" = "1" ] && echo "COURS_VULKAN=1 mais glslc/en-têtes Vulkan absents : wheel CPU." >&2
  "$py" -m pip install --quiet --upgrade pywhispercpp
fi
"$py" -c "import faster_whisper, onnx_asr, numpy, pywhispercpp"

mkdir -p "$data/app" "$unit_dir" "$HOME/cours-transcripts"
rm -rf "$data/app/cours_transcribe"
cp -r "$root/server/cours_transcribe" "$data/app/"
find "$data/app" -name __pycache__ -prune -exec rm -rf {} +
install -m 644 "$root/deploy/cours-transcribe.service" "$unit_dir/"

systemctl --user daemon-reload
systemctl --user enable cours-transcribe.service
systemctl --user restart cours-transcribe.service
echo "OK : service démarré. Vérification : curl http://127.0.0.1:8765/health"
echo "Le premier usage de chaque modèle le télécharge (ex. large-v3-turbo-q8_0 ggml, ~874 Mo)."
