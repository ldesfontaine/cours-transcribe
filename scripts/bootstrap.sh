#!/usr/bin/env bash
# Bootstrap en une commande : clone (ou met à jour) le dépôt puis lance l'install.
#
#   curl -fsSL https://raw.githubusercontent.com/ldesfontaine/cours-transcribe/main/scripts/bootstrap.sh | bash
#
# Variables : COURS_REPO (URL du dépôt), 1er argument = dossier cible (défaut ~/cours-transcribe).
set -euo pipefail

repo="${COURS_REPO:-https://github.com/ldesfontaine/cours-transcribe.git}"
dir="${1:-$HOME/cours-transcribe}"

command -v git >/dev/null 2>&1 || { echo "git requis : sudo apt install git" >&2; exit 1; }

if [ -d "$dir/.git" ]; then
  echo "Mise à jour de $dir…"
  git -C "$dir" pull --ff-only
else
  echo "Clonage dans $dir…"
  git clone "$repo" "$dir"
fi

cd "$dir"
exec ./deploy/install.sh
