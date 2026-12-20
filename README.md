# Perch

**Perch** est un copilote de navigateur calme et soigné — un perroquet perché sur ton épaule qui
veille sur ton onglet. Une seule extension MV3 (Brave/Chrome) + un petit serveur local Python,
**100% local**, qui empile plusieurs modules :

- **Transcribe** — capture l'audio de **l'onglet actif** (visio, réunions, vidéos) et le transcrit
  **en direct** ; un `.md` horodaté dans `~/cours-transcripts/`. Moteur unique **whisper.cpp
  large-v3-turbo** (ggml Q8_0), accéléré **GPU Vulkan**.
- **Toolbox** (hors-ligne) — utilitaires DevSecOps au clavier : base64, URL, décodeur JWT,
  hash SHA-256/SHA-1, UUID v4, timestamp Unix ↔ date, prettify/minify JSON, décodage HTML+URL.
- **Send to Orca** — pousse le contexte de l'onglet (URL, titre, sélection) vers un agent Orca ;
  **destinataires configurables** (pour viser l'Orca du travail, une autre instance).

> L'analyse de l'onglet actif (en-têtes de sécurité, cookies, scan de secrets) a été retirée de
> Perch : elle vit désormais dans un outil dédié séparé.

```
extension/  Extension MV3 (popup à modules, tabCapture + offscreen, assets/icônes Perch)
server/     Serveur HTTP local 127.0.0.1:8765 (stdlib Python + whisper.cpp via pywhispercpp)
deploy/     Service systemd --user + script d'installation
scripts/    Packaging de l'extension + bootstrap une-commande
```

> Le produit s'appelle **Perch** ; le composant serveur local conserve son nom technique
> historique `cours-transcribe` (service systemd, chemins d'install) pour ne pas casser les
> installations existantes.

## Identité

Direction artistique **mauve + orange sur fond sombre** (la DA du portfolio du propriétaire,
partagée avec son autre extension) — **zéro vert/teal**. Tokens CSS : fond `--ink #18131f`,
surfaces `--ink-raised/--ink-high`, marque `--mauve #69407b` / `--mauve-light #b999c7`, action/
accent `--orange #d96542` / `--orange-hover #ed7752`, texte `--text/--text-soft/--muted`.

Typo **embarquée localement** (la CSP MV3 bloque les polices distantes) dans `extension/fonts/`,
déclarée en `@font-face` : **Bricolage Grotesque** (titres, `--font-display`), **DM Sans** (corps,
`--font-sans`), **JetBrains Mono** (valeurs techniques, `--font-mono`).

Mascotte : perroquet géométrique **corps mauve, bec orange**, sur pastille `--ink` —
`extension/assets/perch-mark.svg` (source des icônes PNG 16/32/48/128) et
`extension/assets/perch-wordmark.svg` (perroquet sur son perchoir + mot-symbole). Thème **sombre
par défaut** ; un mode clair dérivé est disponible dans les réglages. Transitions douces (`--ease`,
`prefers-reduced-motion` respecté).

## Le popup, module par module

Un **header** (mascotte + mot « Perch » + pastille santé serveur + bouton réglages rond) surmonte
la **carte hero** du module actif ; une **barre d'onglets** en bas navigue entre les 3 modules.
Certains modules ouvrent un détail avec **bouton retour** (liste des transcriptions, réglages).

1. **Transcribe** — titre optionnel, **Démarrer / Arrêter**, chrono, transcription live, puis
   **Copier le Markdown**. « Transcriptions enregistrées » ouvre la liste (ouvrir / copier /
   supprimer). Inchangé fonctionnellement : streaming, onglet audible, `.md`.
2. **Toolbox** — un *segmented control* choisit l'outil, un autre le mode ; entrée → **Exécuter**
   → sortie copiable. Tout en local, rien n'est envoyé. Le registre d'outils est extensible (un
   simple tableau dans `popup.js`).
3. **Send to Orca** — aperçu du contexte (titre, URL, sélection si dispo) puis un bouton par
   destinataire **configurable** ; « Gérer les destinataires » ouvre l'éditeur.

### Send to Orca — destinataires configurables

Les destinataires ne sont **pas codés en dur**. Ils vivent dans une config éditable (écran
**Réglages → Destinataires Orca**, ou « Gérer les destinataires » depuis le module), persistée
**côté extension** (`chrome.storage`, source de l'UI) **et côté serveur**
(`~/.local/share/cours-transcribe/perch-recipients.json`, override `PERCH_RECIPIENTS`). Chaque
destinataire = `{ label, bot, env (optionnel), type }`. Le serveur construit la commande depuis sa
**liste blanche dynamique** (liste d'arguments, **jamais** via un shell ; `bot`/`env` validés
contre une charte stricte) :

```bash
orca orchestration send [--on <env>] --to bot:<name> --type <handoff|question|status> \
    --subject '[Perch] <titre>' --body '<URL + titre + sélection>'
```

**Orca du travail (autre instance).** Il suffit d'ajouter un destinataire avec le **nom
d'environnement Orca** du travail dans « Serveur / env » (passé à `--on <env>`) ; laisser vide
pour l'Orca local. Par défaut, `Bot-Laptop` (local), `Bot-Ecole` et `Raph` (`--on Orca-`) sont
pré-remplis et modifiables.

En cas d'échec (CLI absente, destinataire indisponible, identité d'émission manquante), l'endpoint
renvoie un **statut lisible** affiché dans le popup. Pour que l'émission réelle aboutisse, le
service doit disposer d'une **identité Orca** (être lancé depuis une session Orca, ou
`PERCH_ORCA_BIN` + un handle terminal) ; sinon `orca` répond `no_active_sender_terminal` et Perch
l'indique proprement.

## Quickstart (sans sudo, CPU)

Linux avec systemd utilisateur, aucun `sudo` :

```bash
git clone https://github.com/ldesfontaine/cours-transcribe.git
cd cours-transcribe
./deploy/install.sh            # détecte les prérequis, installe en espace utilisateur
curl http://127.0.0.1:8765/health
```

`install.sh` vérifie les prérequis (`ffmpeg`, `python3` + `venv`, systemd) et, s'il en manque,
affiche la commande d'install exacte. Il détecte tout seul le GPU Vulkan : sinon il installe la
version **CPU** (zéro `sudo`) et affiche la ligne exacte pour passer au GPU plus tard.

Si `ffmpeg` manque (seul prérequis système courant) : `sudo apt install ffmpeg`.

### Charger l'extension (non empaquetée)

1. Ouvrir `brave://extensions` (ou `chrome://extensions`).
2. Activer le **Mode développeur** (coin supérieur droit).
3. **Charger l'extension non empaquetée** → choisir le dossier `extension/` du dépôt.

### Partager l'extension (zip)

```bash
./scripts/package-extension.sh        # ou : make package
```

produit `dist/perch-extension-v<version>.zip`. Le destinataire le dézippe puis suit les 3 étapes
« Charger l'extension non empaquetée » ci-dessus.

### Bootstrap (une commande)

```bash
curl -fsSL https://raw.githubusercontent.com/ldesfontaine/cours-transcribe/main/scripts/bootstrap.sh | bash
```

clone (ou met à jour) le dépôt dans `~/cours-transcribe` puis lance `install.sh`.

## Pour la vitesse GPU (Vulkan)

Le CPU suffit pour démarrer ; pour la vitesse, un GPU/iGPU **Vulkan** (AMD/Intel/NVIDIA) accélère
nettement. Il faut `glslc` et les en-têtes Vulkan — sur Debian/Parrot :

```bash
sudo apt install libvulkan-dev glslc git
COURS_VULKAN=1 ./deploy/install.sh     # (re)compile pywhispercpp avec le backend Vulkan
```

Une fois ces paquets présents, `./deploy/install.sh` **détecte** Vulkan et build GPU
automatiquement. Pour forcer le CPU : `COURS_VULKAN=0 ./deploy/install.sh`. Si le GPU ou la
compilation échoue, repli propre sur le CPU (wheel précompilé).

Confirmer que le GPU est utilisé :

```bash
curl -s http://127.0.0.1:8765/health          # "vulkan_built": true, puis "gpu_device" après une transcription
journalctl --user -u cours-transcribe | grep -i vulkan   # "using Vulkan0 backend"
```

## Sécurité

- **Aucune capacité d'action/clic sur la page.** Toolbox est local ; Send to Orca ne lit que
  titre, URL et (si demandé) la **sélection**, via `chrome.scripting.executeScript` **déclenché par
  l'utilisateur** (activeTab), en **lecture seule** (`getSelection()`), sans jamais modifier la page.
- **Pas de `externally_connectable`** : aucune page web ne peut messager l'extension.
- **CORS strict** `chrome-extension://`, serveur **127.0.0.1 uniquement**, anti DNS-rebinding,
  CSP MV3 par défaut. La commande `orca` est construite en **liste d'arguments** (jamais via un
  shell), `bot`/`env` validés contre une charte stricte.
- **Moindre privilège** : `tabCapture`, `offscreen`, `activeTab`, `storage`, `scripting`
  (sélection, read-only) ; host-permissions limitées à `http://127.0.0.1:*/*`. La permission
  `cookies` a été retirée avec le module Inspect.
- Tout contenu de page est traité comme **donnée**, jamais comme instruction.

## Modèle

Un seul modèle, téléchargé automatiquement au premier usage (local, gratuit) :
**whisper.cpp large-v3-turbo-q8_0** (ggml de ggml-org, ~874 Mo), en cache dans
`~/.local/share/pywhispercpp/models/`. Ordre de résolution :

1. `WHISPER_CPP_MODEL` : chemin d'un fichier ggml `.bin` précis.
2. Un `.bin` trouvé dans `~/.local/share/cours-transcribe/models/`, `~/.cache/whisper.cpp/` ou le cache pywhispercpp.
3. Sinon, `WHISPER_CPP_REF` (défaut `large-v3-turbo-q8_0`) est téléchargé depuis ggml-org.

Le modèle est chargé paresseusement et **déchargé après inactivité** (`COURS_IDLE_UNLOAD`, 300 s par défaut).

## Configuration du serveur (variables d'environnement)

| Variable | Défaut | Rôle |
|---|---|---|
| `COURS_PORT` | `8765` | Port d'écoute (127.0.0.1 uniquement) |
| `WHISPER_THREADS` | `6` | Threads CPU (repli CPU) |
| `COURS_OUTPUT_DIR` | `~/cours-transcripts` | Dossier de sortie |
| `COURS_KEEP_AUDIO` | `0` | `1` : garde l'audio à côté du `.md` |
| `WHISPER_INITIAL_PROMPT` | vide | Prompt initial (aussi `?prompt=`) |
| `WHISPER_CPP_MODEL` | vide | Chemin d'un fichier ggml `.bin` à utiliser |
| `WHISPER_CPP_REF` | `large-v3-turbo-q8_0` | Nom ggml-org à télécharger |
| `COURS_IDLE_UNLOAD` | `300` | Décharge le modèle après N s (`0` = jamais) |
| `COURS_VULKAN` | auto | `1` force GPU, `0` force CPU |
| `PERCH_ORCA_BIN` | auto | Chemin de la CLI `orca` pour Send to Orca (sinon `which orca` puis emplacements connus) |
| `PERCH_RECIPIENTS` | `~/.local/share/cours-transcribe/perch-recipients.json` | Fichier de config des destinataires Orca |

## API

- `GET /health` → `status`, `model`, `streaming`, `whisper_cpp_model`, `vulkan_built`, `gpu_device`
- **Transcribe (streaming)** :
  - `POST /stream/start?course=&prompt=` → `202 {job_id}`
  - `POST /stream/chunk?job=<id>` (corps = PCM Int16 LE 16 kHz mono) → `200`
  - `POST /stream/stop?job=<id>` → `200` (finalise, écrit le `.md`)
- **Transcribe (batch)** : `POST /transcribe?course=&prompt=` (corps = WebM/Opus) → `202 {job_id}`
- `GET /jobs/{id}` → `queued|running|done|error`, `progress`, `transcript`, `md_path`, `markdown`
- `GET /outputs`, `GET /outputs/{fichier}[/view]`, `DELETE /outputs/{fichier}`
- **Send to Orca** :
  - `GET /orca/recipients` → `{recipients:[{id, label, bot, env, type}]}`
  - `PUT /orca/recipients` (JSON `{recipients:[…]}`) → liste validée et persistée
  - `POST /orca/send` (JSON `{recipient:<id>, title, url, selection}`) → `{ok, detail}`

Seules les origines `chrome-extension://` sont acceptées (CORS strict) ; écoute 127.0.0.1 uniquement.

## Tests

```bash
make test                      # équivaut aux deux commandes ci-dessous
cd server && python3 -m unittest discover -s tests -t .   # (nécessite numpy, présent dans le venv d'install)
for f in extension/*.js; do node --check "$f"; done
```

Les tests couvrent le serveur (transcribe, streaming, outputs) et **Send to Orca** + config des
destinataires mockés (`test_orca.py`).

## Mise à jour

```bash
cd ~/cours-transcribe && git pull && ./deploy/install.sh
```
