# cours-transcribe

Capture l'audio de **l'onglet actif** de Brave (visio, cours, réunions) en un clic et le transcrit
**localement** (NVIDIA Parakeet ou faster-whisper). Résultat : un `.md` horodaté dans `~/cours-transcripts/`.
L'audio de l'onglet reste audible dans le casque pendant l'enregistrement.

```
extension/  Extension MV3 (tabCapture + offscreen document + popup)
server/     Serveur HTTP local 127.0.0.1:8765 (stdlib Python + moteurs de transcription)
deploy/     Service systemd --user + script d'installation
```

## Installation (Linux + systemd)

Prérequis : `ffmpeg`, `python3` (avec `venv`), systemd utilisateur. Le script crée le venv `~/.local/share/cours-transcribe/venv`, y installe `faster-whisper` et `onnx-asr` ; le serveur lui-même n'utilise que la stdlib.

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

Le service, le venv et le dossier de sortie gardent les mêmes noms ; le script recopie le code et redémarre le service.

## Utilisation

1. Ouvrir l'onglet à capturer, cliquer sur l'icône de l'extension.
2. (Optionnel) titre/session et modèle (NVIDIA Parakeet v3 par défaut ; faster-whisper `small`, `medium`, `large-v3-turbo`), puis **Start** (badge `REC`).
3. **Stop** : l'audio part au serveur, la progression s'affiche (on peut fermer le popup, il reprend à la réouverture).
4. Le chemin du `.md` s'affiche, avec un bouton **Copier le Markdown**.
5. Onglet **Outputs** : liste des transcriptions, **Open** (vue HTML sombre), copie du chemin ou du Markdown, suppression avec confirmation.

## Configuration du serveur (variables d'environnement)

| Variable | Défaut | Rôle |
|---|---|---|
| `COURS_PORT` | `8765` | Port d'écoute (127.0.0.1 uniquement) |
| `WHISPER_THREADS` | `6` | Threads CPU de faster-whisper |
| `COURS_OUTPUT_DIR` | `~/cours-transcripts` | Dossier de sortie |
| `COURS_KEEP_AUDIO` | `0` | `1` : garde le `.webm` à côté du `.md` |
| `WHISPER_INITIAL_PROMPT` | vide | Prompt initial, faster-whisper uniquement (aussi par requête : `POST /transcribe?prompt=...`) |

Pour les modifier : `systemctl --user edit cours-transcribe` puis `systemctl --user restart cours-transcribe`.
Le premier usage de chaque modèle le télécharge.

## Moteurs

- **Parakeet** (`parakeet-tdt-0.6b-v3`, ONNX int8 via `onnx-asr`, défaut) : l'audio WebM/Opus est converti par `ffmpeg` en WAV 16 kHz mono, lu par fenêtres de 20 min (RAM bornée) et découpé par VAD Silero. `initial_prompt` est ignoré.
- **faster-whisper** (`small`, `medium`, `large-v3-turbo`) : CPU, int8, français, VAD, `initial_prompt` appliqué.

## API

- `GET /health` → statut, modèles autorisés
- `POST /transcribe?course=&model=&prompt=` (corps = audio WebM/Opus) → `202 {job_id}`
- `GET /outputs` → liste des `.md` du dossier de sortie, du plus récent au plus ancien
- `GET /outputs/{fichier}` → Markdown brut ; `GET /outputs/{fichier}/view` → page HTML sombre (boutons de copie)
- `DELETE /outputs/{fichier}` → supprime la transcription (`{"deleted": …}`, 404 si absente)
- `GET /jobs/{id}` → `queued|running|done|error`, `progress`, `md_path`, `markdown`

Seules les origines `chrome-extension://` sont acceptées (CORS strict).

## Tests

```bash
cd server && python3 -m unittest discover -s tests -t .
for f in extension/*.js; do node --check "$f"; done
```
