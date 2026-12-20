#!/usr/bin/env bash
# Empaquète l'extension Perch (extension/) en un .zip partageable dans dist/.
# Le zip contient les fichiers à la racine : il suffit de le dézipper et de pointer
# « Charger l'extension non empaquetée » sur le dossier obtenu.
# (Pas de publication Chrome Web Store : décision du propriétaire, hors scope.)
set -euo pipefail

root="$(cd "$(dirname "$0")/.." && pwd)"
src="$root/extension"
dist="$root/dist"

command -v zip >/dev/null 2>&1 || { echo "zip requis : sudo apt install zip" >&2; exit 1; }
[ -f "$src/manifest.json" ] || { echo "extension/manifest.json introuvable" >&2; exit 1; }

# Version lue dans le manifest (sans dépendance à jq).
version="$(sed -n 's/.*"version"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p' "$src/manifest.json" | head -n1)"
version="${version:-dev}"
out="$dist/perch-extension-v$version.zip"

mkdir -p "$dist"
rm -f "$out"
# -r -X : arborescence de extension/ préservée, sans attributs parasites ; on exclut les dotfiles.
( cd "$src" && zip -q -r -X "$out" . -x '.*' -x '*/.*' )

echo "Extension empaquetée : $out"
echo "Partage : envoyez ce .zip ; le destinataire le dézippe puis « Charger l'extension non empaquetée » sur le dossier."
