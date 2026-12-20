# Tab Transcribe

Capture l'audio de **l'onglet actif** du navigateur (visio, réunions, vidéos) en un clic et le transcrit
**localement et en direct** (streaming), affiché au fur et à mesure dans le popup. Un seul moteur, aucun
réglage : **whisper.cpp** avec le modèle **large-v3-turbo** (ggml Q8_0), accéléré **GPU Vulkan**.
Résultat : un `.md` horodaté dans `~/cours-transcripts/`. L'audio de l'onglet reste audible pendant la capture.

```
extension/  Extension MV3 (tabCapture + offscreen document + popup)
server/     Serveur HTTP local 127.0.0.1:8765 (stdlib Python + whisper.cpp via pywhispercpp)
deploy/     Service systemd --user + script d'installation
scripts/    Packaging de l'extension + bootstrap une-commande
```

## Quickstart (sans sudo, CPU)

Chemin minimal pour n'importe qui — Linux avec systemd utilisateur, aucun `sudo` :

```bash
git clone https://github.com/ldesfontaine/cours-transcribe.git
cd cours-transcribe
./deploy/install.sh            # détecte les prérequis, installe en espace utilisateur
curl http://127.0.0.1:8765/health
```

`install.sh` vérifie les prérequis (`ffmpeg`, `python3` + `venv`, systemd) et, s'il en manque,
affiche la commande d'install exacte. Il détecte tout seul si le GPU Vulkan est disponible :
sinon il installe la version **CPU** (zéro `sudo`) et, à la fin, affiche la ligne exacte pour
passer au GPU plus tard. Le résumé final rappelle le mode retenu et les 3 étapes pour charger
l'extension.

Si `ffmpeg` manque (seul prérequis système courant) :

```bash
sudo apt install ffmpeg
```

### Charger l'extension (non empaquetée)

1. Ouvrir `brave://extensions` (ou `chrome://extensions`).
2. Activer le **Mode développeur** (coin supérieur droit).
3. **Charger l'extension non empaquetée** → choisir le dossier `extension/` du dépôt.

### Partager l'extension (zip)

Pour donner l'extension à quelqu'un d'autre :

```bash
./scripts/package-extension.sh        # ou : make package
```

produit `dist/tab-transcribe-extension-v<version>.zip`. Le destinataire le dézippe puis suit
les 3 étapes « Charger l'extension non empaquetée » ci-dessus sur le dossier obtenu.
_(Pas de publication sur le Chrome Web Store : décision du propriétaire, hors scope.)_

### Bootstrap (une commande)

```bash
curl -fsSL https://raw.githubusercontent.com/ldesfontaine/cours-transcribe/main/scripts/bootstrap.sh | bash
```

clone (ou met à jour) le dépôt dans `~/cours-transcribe` puis lance `install.sh`.

## Pour la vitesse GPU (Vulkan)

Le CPU suffit pour démarrer ; pour la vitesse, un GPU/iGPU **Vulkan** (AMD/Intel/NVIDIA) accélère
nettement la transcription. Il faut le compilateur de shaders `glslc` et les en-têtes Vulkan —
sur Debian/Parrot :

```bash
sudo apt install libvulkan-dev glslc git
COURS_VULKAN=1 ./deploy/install.sh     # (re)compile pywhispercpp avec le backend Vulkan
```

Une fois ces paquets présents, `./deploy/install.sh` **détecte** Vulkan et build GPU
automatiquement, sans avoir à poser `COURS_VULKAN=1`. Pour forcer le CPU :
`COURS_VULKAN=0 ./deploy/install.sh`.

La compilation Vulkan est **entièrement en espace utilisateur** : `install.sh` récupère les
en-têtes SPIRV-Headers dans `~/.local/share/cours-transcribe/vulkan-build/` et recolle les
RUNPATH, sans rien installer au niveau système au-delà des deux paquets ci-dessus. Si le GPU ou
la compilation échoue, il **retombe proprement sur le CPU** (wheel précompilé).

Confirmer que le GPU est utilisé :

```bash
curl -s http://127.0.0.1:8765/health          # "vulkan_built": true, puis "gpu_device" après une transcription
journalctl --user -u cours-transcribe | grep -i vulkan   # "using Vulkan0 backend"
```

## Fonctionnement en direct

L'extension capture l'audio de l'onglet, le **rééchantillonne en PCM 16 kHz mono** et l'envoie au serveur
par petits morceaux (~1 s) pendant l'enregistrement (`offscreen.js` via Web Audio). Le serveur transcrit
par **fenêtres glissantes** : les segments stabilisés sont « validés » et affichés, les derniers restent
provisoires et sont réaffinés. Au **Stop**, un dernier passage valide tout et écrit le `.md`.

## Mise à jour

```bash
cd ~/cours-transcribe && git pull && ./deploy/install.sh
```

## Utilisation

1. Ouvrir l'onglet à capturer, cliquer sur l'icône de l'extension.
2. (Optionnel) un titre, puis **Start** (badge `REC`). La transcription s'affiche **en direct**.
3. **Stop** : finalisation ; le chemin du `.md` s'affiche, avec **Copier le Markdown**.
4. Onglet **Outputs** : liste des transcriptions, **Open** (vue HTML sombre), copie, suppression.

## Modèle

Un seul modèle, téléchargé automatiquement au premier usage (local, gratuit, aucun compte requis) :
**whisper.cpp large-v3-turbo-q8_0** (format ggml de ggml-org, ~874 Mo), mis en cache dans
`~/.local/share/pywhispercpp/models/`.

Ordre de résolution du fichier modèle :

1. `WHISPER_CPP_MODEL` : chemin d'un fichier ggml `.bin` précis.
2. Un `.bin` trouvé dans `~/.local/share/cours-transcribe/models/`, `~/.cache/whisper.cpp/` ou le cache pywhispercpp.
3. Sinon, `WHISPER_CPP_REF` (défaut `large-v3-turbo-q8_0`) est **téléchargé** depuis ggml-org.

Téléchargement manuel (machine hors-ligne) :

```bash
mkdir -p ~/.local/share/cours-transcribe/models
curl -L -o ~/.local/share/cours-transcribe/models/ggml-large-v3-turbo-q8_0.bin \
  https://huggingface.co/ggml-org/whisper.cpp/resolve/main/ggml-large-v3-turbo-q8_0.bin
```

Le modèle est chargé paresseusement et **déchargé après inactivité** (`COURS_IDLE_UNLOAD`, 300 s par défaut)
pour ne pas occuper la RAM/VRAM pour rien.

## Configuration du serveur (variables d'environnement)

| Variable | Défaut | Rôle |
|---|---|---|
| `COURS_PORT` | `8765` | Port d'écoute (127.0.0.1 uniquement) |
| `WHISPER_THREADS` | `6` | Threads CPU (utilisés si repli CPU) |
| `COURS_OUTPUT_DIR` | `~/cours-transcripts` | Dossier de sortie |
| `COURS_KEEP_AUDIO` | `0` | `1` : garde l'audio (`.webm` en batch, `.wav` en streaming) à côté du `.md` |
| `WHISPER_INITIAL_PROMPT` | vide | Prompt initial (aussi par requête : `?prompt=`) |
| `WHISPER_CPP_MODEL` | vide | Chemin d'un fichier ggml `.bin` à utiliser |
| `WHISPER_CPP_REF` | `large-v3-turbo-q8_0` | Nom ggml-org à télécharger si aucun fichier local |
| `COURS_IDLE_UNLOAD` | `300` | Décharge le modèle après N s d'inactivité (`0` = jamais) |
| `COURS_VULKAN` | auto (à l'install) | `1` force le build GPU, `0` force le wheel CPU ; non défini = auto-détection |

Pour les modifier : `systemctl --user edit cours-transcribe` puis `systemctl --user restart cours-transcribe`.

## API

- `GET /health` → `status`, `model`, `streaming`, `whisper_cpp_model`, `vulkan_built`, `gpu_device`
  (nom du GPU une fois le modèle chargé, ex. `AMD Radeon Graphics (RADV GFX1150)`, sinon `null`)
- **Streaming** :
  - `POST /stream/start?course=&prompt=` → `202 {job_id}`
  - `POST /stream/chunk?job=<id>` (corps = PCM Int16 LE 16 kHz mono) → `200`
  - `POST /stream/stop?job=<id>` → `200` (finalise, écrit le `.md`)
- **Batch** : `POST /transcribe?course=&prompt=` (corps = audio WebM/Opus) → `202 {job_id}`
- `GET /jobs/{id}` → `queued|running|done|error`, `progress`, `transcript` (texte en direct), `md_path`, `markdown`
- `GET /outputs`, `GET /outputs/{fichier}`, `GET /outputs/{fichier}/view`, `DELETE /outputs/{fichier}`

Seules les origines `chrome-extension://` sont acceptées (CORS strict) ; écoute 127.0.0.1 uniquement.

## Tests

```bash
make test                      # équivaut aux deux commandes ci-dessous
cd server && python3 -m unittest discover -s tests -t .
for f in extension/*.js; do node --check "$f"; done
```
