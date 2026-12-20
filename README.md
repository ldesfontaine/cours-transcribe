# cours-transcribe

Capture l'audio de **l'onglet actif** de Brave (visio, cours, réunions) en un clic et le transcrit
**localement et en direct** (streaming), affiché au fur et à mesure dans le popup. Moteurs : whisper.cpp
(large-v3-turbo), NVIDIA Parakeet ou faster-whisper. Résultat : un `.md` horodaté dans `~/cours-transcripts/`.
L'audio de l'onglet reste audible dans le casque pendant l'enregistrement.

```
extension/  Extension MV3 (tabCapture + offscreen document + popup)
server/     Serveur HTTP local 127.0.0.1:8765 (stdlib Python + moteurs de transcription)
deploy/     Service systemd --user + script d'installation
```

## Fonctionnement en direct

L'extension capture l'audio de l'onglet, le **rééchantillonne en PCM 16 kHz mono** et l'envoie au serveur
par petits morceaux (~1 s) pendant l'enregistrement (`offscreen.js` via Web Audio). Le serveur transcrit
par **fenêtres glissantes** : les segments stabilisés sont validés et affichés, les derniers restent
provisoires et sont réaffinés. Au **Stop**, un dernier passage valide tout et écrit le `.md`.

## Installation (Linux + systemd)

Prérequis : `ffmpeg`, `python3` (avec `venv`), systemd utilisateur. Le script crée le venv
`~/.local/share/cours-transcribe/venv`, y installe `pywhispercpp` (whisper.cpp), `faster-whisper` et
`onnx-asr` ; le serveur lui-même n'utilise que la stdlib.

```bash
git clone https://github.com/ldesfontaine/cours-transcribe.git
cd cours-transcribe
./deploy/install.sh
curl http://127.0.0.1:8765/health
```

Extension : `brave://extensions` → activer le *Mode développeur* → *Charger l'extension non empaquetée* → dossier `extension/`.

## Mise à jour

```bash
cd ~/cours-transcribe && git pull && ./deploy/install.sh
```

## Utilisation

1. Ouvrir l'onglet à capturer, cliquer sur l'icône de l'extension.
2. (Optionnel) titre/session et modèle, puis **Start** (badge `REC`). La transcription s'affiche **en direct**.
3. **Stop** : finalisation ; le chemin du `.md` s'affiche, avec **Copier le Markdown**.
4. Onglet **Outputs** : liste des transcriptions, **Open** (vue HTML sombre), copie, suppression.

## Moteurs

- **Parakeet** (`parakeet-tdt-0.6b-v3`, ONNX int8 via `onnx-asr`, défaut) : rapide, VAD Silero. `initial_prompt` ignoré.
- **whisper.cpp** (`large-v3-turbo`, via `pywhispercpp`) : lit un modèle **ggml** quantifié (Q8_0), CPU par
  défaut, **GPU Vulkan** en option (voir plus bas). `initial_prompt` appliqué.
- **faster-whisper** (`small`, `medium`, CTranslate2 int8, CPU) : fallback léger. `initial_prompt` appliqué.

## Obtenir les modèles

Tous les modèles sont **locaux et gratuits**. Au premier usage, chaque moteur télécharge automatiquement
son modèle dans un cache utilisateur ; aucune clé ni compte requis.

| Moteur | Téléchargement auto | Source | Emplacement du cache |
|---|---|---|---|
| Parakeet | oui | HuggingFace `istupakov/parakeet-tdt-0.6b-v3-onnx` + Silero | `~/.cache/huggingface/` |
| faster-whisper small/medium | oui | HuggingFace `Systran/faster-whisper-*` | `~/.cache/huggingface/` |
| whisper.cpp large-v3-turbo | oui | HuggingFace `ggml-org/whisper.cpp` (`large-v3-turbo-q8_0`, ggml, ~874 Mo) | `~/.local/share/pywhispercpp/models/` |

### whisper.cpp : choisir ou fournir le fichier ggml

Le moteur whisper.cpp lit un fichier **ggml** (format `ggml-*.bin` de ggml-org). Ordre de résolution :

1. `WHISPER_CPP_MODEL` : chemin d'un fichier `.bin` précis.
2. Un `.bin` trouvé dans `~/.local/share/cours-transcribe/models/`, `~/.cache/whisper.cpp/` ou le cache pywhispercpp.
3. Sinon, le nom `WHISPER_CPP_REF` (défaut `large-v3-turbo-q8_0`) est **téléchargé** depuis ggml-org.

Téléchargement manuel (pour éviter l'auto-download ou préparer une machine hors-ligne) :

```bash
mkdir -p ~/.local/share/cours-transcribe/models
curl -L -o ~/.local/share/cours-transcribe/models/ggml-large-v3-turbo-q8_0.bin \
  https://huggingface.co/ggml-org/whisper.cpp/resolve/main/ggml-large-v3-turbo-q8_0.bin
```

> **À propos du GGUF d'Orca.** Si Orca est installé, il possède un fichier
> `~/.config/orca/speech-models/whisper-large-v3-turbo/whisper-large-v3-turbo-Q8_0.gguf`. Ce fichier est au
> format **GGUF de `transcribe.cpp`** (le moteur d'Orca) et **n'est pas lisible par whisper.cpp** (qui attend
> le format ggml `ggml-*.bin`, magic `ggml`). Il ne peut donc pas être réutilisé ici : utilisez le fichier
> ggml de ggml-org ci-dessus (même modèle, taille quasi identique).

## GPU Vulkan (optionnel)

Le wheel `pywhispercpp` par défaut est **CPU**. Sur un GPU/iGPU Vulkan (AMD Radeon, Intel), on peut compiler
pywhispercpp avec le backend Vulkan. Prérequis système : le compilateur de shaders `glslc` et les en-têtes
Vulkan (ex. Debian/Parrot : `sudo apt install libvulkan-dev glslc`). Puis :

```bash
COURS_VULKAN=1 ./deploy/install.sh
```

Si `glslc`/les en-têtes manquent, l'installation **retombe sur le CPU** (aucune erreur bloquante).

## Configuration du serveur (variables d'environnement)

| Variable | Défaut | Rôle |
|---|---|---|
| `COURS_PORT` | `8765` | Port d'écoute (127.0.0.1 uniquement) |
| `WHISPER_THREADS` | `6` | Threads CPU (whisper.cpp et faster-whisper) |
| `COURS_OUTPUT_DIR` | `~/cours-transcripts` | Dossier de sortie |
| `COURS_KEEP_AUDIO` | `0` | `1` : garde l'audio (`.webm` en batch, `.wav` en streaming) à côté du `.md` |
| `WHISPER_INITIAL_PROMPT` | vide | Prompt initial (whisper.cpp/faster-whisper ; aussi par requête : `?prompt=`) |
| `WHISPER_CPP_MODEL` | vide | Chemin d'un fichier ggml `.bin` à utiliser pour large-v3-turbo |
| `WHISPER_CPP_REF` | `large-v3-turbo-q8_0` | Nom ggml-org à télécharger si aucun fichier local |
| `COURS_VULKAN` | `0` | `1` (à l'install) : tente la compilation Vulkan de pywhispercpp |

Pour les modifier : `systemctl --user edit cours-transcribe` puis `systemctl --user restart cours-transcribe`.

## API

- `GET /health` → statut, modèles autorisés, `streaming`, modèle whisper.cpp résolu
- **Batch** : `POST /transcribe?course=&model=&prompt=` (corps = audio WebM/Opus) → `202 {job_id}`
- **Streaming** :
  - `POST /stream/start?course=&model=&prompt=` → `202 {job_id}`
  - `POST /stream/chunk?job=<id>` (corps = PCM Int16 LE 16 kHz mono) → `200`
  - `POST /stream/stop?job=<id>` → `200` (finalise, écrit le `.md`)
- `GET /jobs/{id}` → `queued|running|done|error`, `progress`, `transcript` (texte en direct), `md_path`, `markdown`
- `GET /outputs` → liste des `.md` du dossier de sortie
- `GET /outputs/{fichier}` → Markdown brut ; `GET /outputs/{fichier}/view` → page HTML sombre
- `DELETE /outputs/{fichier}` → supprime la transcription

Seules les origines `chrome-extension://` sont acceptées (CORS strict) ; écoute 127.0.0.1 uniquement.

## Tests

```bash
cd server && python3 -m unittest discover -s tests -t .
for f in extension/*.js; do node --check "$f"; done
```
