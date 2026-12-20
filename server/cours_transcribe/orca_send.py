"""Send to Orca : pousse le contexte de l'onglet actif vers un agent Orca via la CLI `orca`.

Les destinataires ne sont PAS codés en dur : ils viennent d'une config éditable
(`RecipientStore`), persistée côté serveur (fichier JSON) et côté extension (chrome.storage).
Lucas utilise au travail une AUTRE instance Orca : il lui suffit d'ajouter un destinataire avec
le bon `env` (passé à `--on <environnement>`).

Best-effort et à faible surface : la commande est construite en liste d'arguments (JAMAIS via un
shell), le destinataire est résolu depuis la liste blanche dynamique, les champs `bot`/`env` sont
validés contre une charte stricte, et toute erreur (CLI absente, destinataire indisponible, code
de retour non nul, identité d'émission manquante) est renvoyée telle quelle à l'UI.

Commande construite (cf. `orca orchestration send --help`) :

    orca orchestration send [--on <env>] --to bot:<Nom> --type <type> \
        --subject '[Perch] <titre>' --body '<URL + titre + sélection>'
"""
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

TIMEOUT = 25
MAX_SELECTION = 2000
TYPES = ("handoff", "question", "status")

# Destinataires par défaut, pré-remplis et modifiables depuis les réglages.
DEFAULTS = [
    {"id": "bot-laptop", "label": "Bot-Laptop", "bot": "Bot-Laptop", "env": "", "type": "handoff"},
    {"id": "bot-ecole", "label": "Bot-Ecole", "bot": "Bot-Ecole", "env": "Orca-", "type": "handoff"},
    {"id": "raph", "label": "Raph", "bot": "Raph", "env": "Orca-", "type": "handoff"},
]

# Chartes strictes : bot = jeton simple ; env = nom d'environnement Orca (peut contenir espace/tiret).
_BOT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,63}$")
_ENV_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ._:-]{0,63}$")
_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")

# Emplacements fouillés pour trouver la CLI `orca` (le service systemd --user a un PATH minimal).
_ORCA_CANDIDATES = (
    Path.home() / ".config/orca/linux-orca-cli-shim/orca",
    Path.home() / ".local/bin/orca",
    Path("/usr/local/bin/orca"),
)


def resolve_orca_bin() -> str:
    """Chemin de la CLI `orca` : PERCH_ORCA_BIN > which('orca') > emplacements connus > 'orca'."""
    explicit = os.environ.get("PERCH_ORCA_BIN", "").strip()
    if explicit:
        return explicit
    found = shutil.which("orca")
    if found:
        return found
    for candidate in _ORCA_CANDIDATES:
        if candidate.is_file():
            return str(candidate)
    return "orca"


def _slug(label: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", (label or "").lower()).strip("-")
    return s or "dest"


def clean_recipient(item: dict) -> dict:
    """Valide/normalise un destinataire. Lève ValueError si bot/env/type invalides."""
    if not isinstance(item, dict):
        raise ValueError("destinataire invalide")
    bot = str(item.get("bot", "")).strip()
    if not _BOT_RE.match(bot):
        raise ValueError(f"nom de bot invalide : {bot!r}")
    env = str(item.get("env", "") or "").strip()
    if env and not _ENV_RE.match(env):
        raise ValueError(f"environnement invalide : {env!r}")
    rtype = str(item.get("type", "handoff")).strip() or "handoff"
    if rtype not in TYPES:
        raise ValueError(f"type invalide : {rtype!r}")
    label = (str(item.get("label", "")).strip() or bot)[:60]
    rid = str(item.get("id", "")).strip()
    if not _ID_RE.match(rid):
        rid = _slug(label)
    return {"id": rid, "label": label, "bot": bot, "env": env, "type": rtype}


class RecipientStore:
    """Liste blanche dynamique des destinataires Orca, persistée en JSON (si un chemin est donné)."""

    def __init__(self, path=None):
        self._path = Path(path) if path else None
        self._items = None  # chargé paresseusement

    def _load(self):
        if self._path and self._path.is_file():
            try:
                raw = json.loads(self._path.read_text(encoding="utf-8"))
                items = [clean_recipient(x) for x in raw]
                if items:
                    return items
            except (ValueError, OSError):
                pass
        return [dict(d) for d in DEFAULTS]

    def list(self) -> list:
        if self._items is None:
            self._items = self._load()
        return [dict(x) for x in self._items]

    def replace(self, items) -> list:
        if not isinstance(items, list):
            raise ValueError("liste attendue")
        cleaned, ids = [], set()
        for x in items:
            rec = clean_recipient(x)
            while rec["id"] in ids:
                rec["id"] += "-2"
            ids.add(rec["id"])
            cleaned.append(rec)
        self._items = cleaned
        if self._path:
            try:
                self._path.parent.mkdir(parents=True, exist_ok=True)
                self._path.write_text(json.dumps(cleaned, ensure_ascii=False, indent=2), encoding="utf-8")
            except OSError:
                pass  # best-effort : la config en mémoire reste valide pour cette session
        return cleaned

    def get(self, recipient_id: str):
        for x in self.list():
            if x["id"] == recipient_id:
                return x
        return None


def build_command(recipient: dict, subject: str, body: str) -> list:
    """Construit la commande `orca` (liste d'arguments, pas de shell) depuis un destinataire validé."""
    rec = clean_recipient(recipient)
    cmd = [resolve_orca_bin(), "orchestration", "send"]
    if rec["env"]:
        cmd += ["--on", rec["env"]]
    cmd += ["--to", f"bot:{rec['bot']}", "--type", rec["type"],
            "--subject", subject, "--body", body]
    return cmd


def _compose(title: str, url: str, selection: str) -> tuple:
    title = (title or "").strip() or "(sans titre)"
    subject = f"[Perch] {title}"[:200]
    lines = [f"Titre : {title}", f"URL : {url}".strip()]
    selection = (selection or "").strip()
    if selection:
        lines += ["", "Sélection :", selection[:MAX_SELECTION]]
    lines += ["", "— Envoyé depuis Perch (contexte d'onglet, lecture seule)."]
    return subject, "\n".join(lines)


def send_to_orca(recipient: dict, payload: dict, runner=subprocess.run) -> dict:
    """Envoie le contexte à un destinataire déjà résolu. Renvoie {'ok': bool, 'detail': str}.

    `runner` est injectable pour les tests (signature compatible `subprocess.run`).
    """
    subject, body = _compose(payload.get("title", ""), payload.get("url", ""), payload.get("selection", ""))
    try:
        cmd = build_command(recipient, subject, body)
    except ValueError as exc:
        return {"ok": False, "detail": str(exc)}
    try:
        completed = runner(cmd, capture_output=True, text=True, timeout=TIMEOUT)
    except FileNotFoundError:
        return {"ok": False, "detail": "CLI `orca` introuvable sur le serveur local."}
    except subprocess.TimeoutExpired:
        return {"ok": False, "detail": f"délai dépassé ({TIMEOUT}s)."}
    except Exception as exc:  # best-effort : jamais de 500
        return {"ok": False, "detail": str(exc) or exc.__class__.__name__}

    if completed.returncode == 0:
        detail = (completed.stdout or "").strip() or f"Transmis à {recipient.get('label') or recipient.get('bot')}."
        return {"ok": True, "detail": detail[:500]}
    err = (completed.stderr or completed.stdout or "").strip() or f"code de retour {completed.returncode}"
    if "no_active_sender_terminal" in err:
        err = ("le service local n'a pas d'identité Orca pour émettre "
               "(lancer le service depuis une session Orca, cf. README).")
    return {"ok": False, "detail": err[:500]}
