#!/usr/bin/env bash
# Installation idempotente du serveur local + service systemd utilisateur.
# Un seul moteur : whisper.cpp (ggml large-v3-turbo-q8_0) via pywhispercpp.
set -euo pipefail

root="$(cd "$(dirname "$0")/.." && pwd)"
data="$HOME/.local/share/cours-transcribe"
unit_dir="$HOME/.config/systemd/user"
build="$data/vulkan-build"

command -v ffmpeg >/dev/null || { echo "ffmpeg requis (ex. sudo apt install ffmpeg)" >&2; exit 1; }
command -v systemctl >/dev/null || { echo "systemd requis" >&2; exit 1; }

[ -x "$data/venv/bin/python" ] || python3 -m venv "$data/venv"
py="$data/venv/bin/python"
"$py" -m pip install --quiet --upgrade pip

install_cpu() {
  echo "whisper.cpp : installation du wheel CPU (pywhispercpp)."
  "$py" -m pip install --quiet --upgrade pywhispercpp
}

# Compile pywhispercpp avec le backend Vulkan, 100 % en espace utilisateur (sans sudo) :
#   - glslc (shaderc) fait la compilation des shaders ; un lien glslangValidator->glslc
#     satisfait le find_package() de l'ancien whisper.cpp vendu par pywhispercpp (jamais appelé) ;
#   - SPIRV-Headers (en-têtes seuls) installés dans un préfixe local ;
#   - le RUNPATH des .so est recollé sur $ORIGIN après coup (pas d'étape repairwheel).
install_vulkan() {
  command -v glslc >/dev/null || { echo "glslc absent" >&2; return 1; }
  command -v git >/dev/null || { echo "git absent" >&2; return 1; }
  local vbin="$data/venv/bin"
  "$py" -m pip install --quiet cmake ninja patchelf

  mkdir -p "$build/bin"
  ln -sf "$(command -v glslc)" "$build/bin/glslangValidator"

  local spirv_cfg="$build/spirv/share/cmake/SPIRV-Headers/SPIRV-HeadersConfig.cmake"
  if [ ! -f "$spirv_cfg" ]; then
    rm -rf "$build/SPIRV-Headers"
    git clone --depth 1 https://github.com/KhronosGroup/SPIRV-Headers "$build/SPIRV-Headers"
    PATH="$vbin:$PATH" "$vbin/cmake" -S "$build/SPIRV-Headers" -B "$build/SPIRV-Headers/build" \
      -G Ninja -DCMAKE_INSTALL_PREFIX="$build/spirv" >/dev/null
    PATH="$vbin:$PATH" "$vbin/cmake" --install "$build/SPIRV-Headers/build" >/dev/null
  fi

  echo "whisper.cpp : compilation avec GGML_VULKAN=1 (GPU)…"
  PATH="$build/bin:$vbin:$PATH" \
    CMAKE_ARGS="-DGGML_VULKAN=1 -DCMAKE_PREFIX_PATH=$build/spirv -DCMAKE_CXX_FLAGS=-I$build/spirv/include" \
    "$py" -m pip install --no-binary pywhispercpp --force-reinstall pywhispercpp

  # Recolle le RUNPATH : les .so se trouvent les unes les autres dans site-packages.
  local sp; sp="$("$py" -c 'import site; print(site.getsitepackages()[0])')"
  for f in "$sp"/_pywhispercpp*.so "$sp"/libwhisper.so* "$sp"/libggml*.so*; do
    [ -f "$f" ] && "$vbin/patchelf" --set-rpath '$ORIGIN' "$f"
  done
}

if [ "${COURS_VULKAN:-1}" = "1" ]; then
  install_vulkan || { echo "Build Vulkan échoué : repli sur le wheel CPU." >&2; install_cpu; }
else
  install_cpu
fi
"$py" -c "import pywhispercpp, numpy"

mkdir -p "$data/app" "$unit_dir" "$HOME/cours-transcripts"
rm -rf "$data/app/cours_transcribe"
cp -r "$root/server/cours_transcribe" "$data/app/"
find "$data/app" -name __pycache__ -prune -exec rm -rf {} +
install -m 644 "$root/deploy/cours-transcribe.service" "$unit_dir/"

systemctl --user daemon-reload
systemctl --user enable cours-transcribe.service
systemctl --user restart cours-transcribe.service
echo "OK : service démarré. Vérification : curl http://127.0.0.1:8765/health (champ gpu_device une fois une transcription lancée)."
echo "Le premier usage télécharge le modèle large-v3-turbo-q8_0 (ggml, ~874 Mo)."
