#!/usr/bin/env bash
# Installation idempotente du serveur local + service systemd utilisateur.
# Un seul moteur : whisper.cpp (ggml large-v3-turbo-q8_0) via pywhispercpp.
#
# Par défaut, ZÉRO sudo : si les prérequis Vulkan (glslc + en-têtes) sont déjà là,
# on compile le backend GPU automatiquement ; sinon on installe le wheel CPU et on
# affiche en fin d'install la ligne exacte pour passer au GPU plus tard.
#   COURS_VULKAN=1  force la compilation GPU (repli CPU si elle échoue)
#   COURS_VULKAN=0  force le wheel CPU
#   (non défini)    auto : GPU si les prérequis sont présents, sinon CPU
set -euo pipefail

root="$(cd "$(dirname "$0")/.." && pwd)"
data="$HOME/.local/share/cours-transcribe"
unit_dir="$HOME/.config/systemd/user"
build="$data/vulkan-build"

say()  { printf '%s\n' "$*"; }
bad()  { printf '\033[31m✗ %s\033[0m\n' "$*" >&2; }
ok()   { printf '\033[32m✓ %s\033[0m\n' "$*"; }

# --- Prérequis de base (message précis + commande d'install si manquant) -------
missing=0
require() {  # require <commande> <message d'installation>
  if command -v "$1" >/dev/null 2>&1; then
    ok "$1"
  else
    bad "$1 manquant — installez-le : $2"
    missing=1
  fi
}
say "Vérification des prérequis…"
require ffmpeg    "sudo apt install ffmpeg"
require python3   "sudo apt install python3 python3-venv"
require systemctl "systemd requis (session utilisateur avec systemd --user)"
# python3 -m venv peut manquer même si python3 est là (paquet python3-venv).
if command -v python3 >/dev/null 2>&1 && ! python3 -m venv --help >/dev/null 2>&1; then
  bad "module venv absent — installez-le : sudo apt install python3-venv"
  missing=1
elif command -v python3 >/dev/null 2>&1; then
  ok "python3 -m venv"
fi
if [ "$missing" = 1 ]; then
  bad "Prérequis manquants (voir ci-dessus). Installez-les puis relancez ./deploy/install.sh"
  exit 1
fi

# --- venv utilisateur ----------------------------------------------------------
[ -x "$data/venv/bin/python" ] || python3 -m venv "$data/venv"
py="$data/venv/bin/python"
"$py" -m pip install --quiet --upgrade pip

install_cpu() {
  say "whisper.cpp : installation du wheel CPU (pywhispercpp)…"
  "$py" -m pip install --quiet --upgrade pywhispercpp
}

# Vrai si de quoi compiler le backend Vulkan sans sudo est déjà présent :
#   - glslc (shaderc) pour compiler les shaders ;
#   - les en-têtes Vulkan (paquet libvulkan-dev : vulkan/vulkan.h).
have_vulkan_prereqs() {
  command -v glslc >/dev/null 2>&1 || return 1
  command -v git   >/dev/null 2>&1 || return 1
  if command -v pkg-config >/dev/null 2>&1 && pkg-config --exists vulkan 2>/dev/null; then
    return 0
  fi
  for d in /usr/include /usr/local/include "${VULKAN_SDK:-}/include"; do
    [ -n "$d" ] && [ -f "$d/vulkan/vulkan.h" ] && return 0
  done
  return 1
}

# Compile pywhispercpp avec le backend Vulkan, 100 % en espace utilisateur (sans sudo) :
#   - glslc (shaderc) fait la compilation des shaders ; un lien glslangValidator->glslc
#     satisfait le find_package() de l'ancien whisper.cpp vendu par pywhispercpp (jamais appelé) ;
#   - SPIRV-Headers (en-têtes seuls) installés dans un préfixe local ;
#   - le RUNPATH des .so est recollé sur $ORIGIN après coup (pas d'étape repairwheel).
install_vulkan() {
  command -v glslc >/dev/null || { bad "glslc absent"; return 1; }
  command -v git >/dev/null || { bad "git absent"; return 1; }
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

  say "whisper.cpp : compilation avec GGML_VULKAN=1 (GPU)…"
  PATH="$build/bin:$vbin:$PATH" \
    CMAKE_ARGS="-DGGML_VULKAN=1 -DCMAKE_PREFIX_PATH=$build/spirv -DCMAKE_CXX_FLAGS=-I$build/spirv/include" \
    "$py" -m pip install --no-binary pywhispercpp --force-reinstall pywhispercpp

  # Recolle le RUNPATH : les .so se trouvent les unes les autres dans site-packages.
  local sp; sp="$("$py" -c 'import site; print(site.getsitepackages()[0])')"
  for f in "$sp"/_pywhispercpp*.so "$sp"/libwhisper.so* "$sp"/libggml*.so*; do
    [ -f "$f" ] && "$vbin/patchelf" --set-rpath '$ORIGIN' "$f"
  done
}

# --- Choix du mode : explicite (COURS_VULKAN) sinon auto-détection -------------
if [ -n "${COURS_VULKAN:-}" ]; then
  [ "$COURS_VULKAN" = "1" ] && want_gpu=1 || want_gpu=0
elif have_vulkan_prereqs; then
  say "Prérequis Vulkan détectés (glslc + en-têtes) → build GPU."
  want_gpu=1
else
  say "Prérequis Vulkan absents → build CPU (aucun sudo requis)."
  want_gpu=0
fi

mode="cpu"
if [ "$want_gpu" = 1 ]; then
  if install_vulkan; then mode="gpu"; else bad "Build Vulkan échoué : repli sur le wheel CPU."; install_cpu; fi
else
  install_cpu
fi
"$py" -c "import pywhispercpp, numpy" 2>/dev/null || "$py" -m pip install --quiet numpy
"$py" -c "import pywhispercpp, numpy"

# --- Déploiement de l'app + service systemd utilisateur ------------------------
mkdir -p "$data/app" "$unit_dir" "$HOME/cours-transcripts"
rm -rf "$data/app/cours_transcribe"
cp -r "$root/server/cours_transcribe" "$data/app/"
find "$data/app" -name __pycache__ -prune -exec rm -rf {} +
install -m 644 "$root/deploy/cours-transcribe.service" "$unit_dir/"

systemctl --user daemon-reload
systemctl --user enable cours-transcribe.service >/dev/null 2>&1 || systemctl --user enable cours-transcribe.service
systemctl --user restart cours-transcribe.service

# --- Résumé final lisible ------------------------------------------------------
echo
if [ "$mode" = "gpu" ]; then
  ok "Installé en mode GPU (Vulkan)."
else
  ok "Installé en mode CPU."
  if ! have_vulkan_prereqs; then
    say "Pour la vitesse GPU plus tard (Vulkan) :"
    say "    sudo apt install libvulkan-dev glslc git"
    say "    COURS_VULKAN=1 ./deploy/install.sh"
  fi
fi
echo
ok "Service démarré. Santé : curl http://127.0.0.1:8765/health"
say "Le premier usage télécharge le modèle large-v3-turbo-q8_0 (ggml, ~874 Mo)."
echo
say "Charger l'extension Perch dans le navigateur (3 étapes) :"
say "  1. Ouvrir  brave://extensions  (ou  chrome://extensions )"
say "  2. Activer le « Mode développeur » (coin supérieur droit)"
say "  3. « Charger l'extension non empaquetée » → choisir le dossier :"
say "       $root/extension"
