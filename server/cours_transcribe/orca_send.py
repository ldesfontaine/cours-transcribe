"""Send to Orca : pousse le contexte de l'onglet actif vers un agent Orca via la CLI `orca`.

Best-effort et à faible surface : la commande est construite en liste d'arguments (jamais via un
shell), le destinataire est validé contre une liste blanche, et toute erreur (CLI absente,
destinataire indisponible, code de retour non nul) est renvoyée telle quelle à l'UI.

Commande exacte utilisée (handoff inter-agent, cf. `orca orchestration send --help`) :

    orca orchestration send [--on <serveur>] --to bot:<Nom> --type handoff \
        --subject '[Perch] <titre>' --body '<URL + titre + sélection>'

- Bot-Laptop est local  -> pas de `--on`.
- Bot-Ecole et Raph sont sur le serveur Orca pairé « Orca- » -> `--on Orca-`.
"""
import os
import shutil
import subprocess
from pathlib import Path

# Liste blanche : nom d'affichage -> serveur Orca hôte (None = local).
RECIPIENTS = {
    "Bot-Laptop": None,
    "Bot-Ecole": "Orca-",
    "Raph": "Orca-",
}

TIMEOUT = 25
MAX_SELECTION = 2000

# Emplacements fouillés pour trouver la CLI `orca` (le service systemd --user a un PATH minimal
# qui n'inclut pas forcément le shim Orca). PERCH_ORCA_BIN force un chemin explicite.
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


def build_command(recipient: str, subject: str, body: str) -> list:
    """Construit la commande `orca` (liste d'arguments, pas de shell). Lève si destinataire inconnu."""
    if recipient not in RECIPIENTS:
        raise ValueError(f"destinataire inconnu : {recipient}")
    cmd = [resolve_orca_bin(), "orchestration", "send"]
    on = RECIPIENTS[recipient]
    if on:
        cmd += ["--on", on]
    cmd += ["--to", f"bot:{recipient}", "--type", "handoff",
            "--subject", subject, "--body", body]
    return cmd


def _compose(title: str, url: str, selection: str) -> tuple:
    title = (title or "").strip() or "(sans titre)"
    subject = f"[Perch] {title}"[:200]
    lines = [f"Titre : {title}", f"URL : {url}".strip()]
    selection = (selection or "").strip()
    if selection:
        lines.append("")
        lines.append("Sélection :")
        lines.append(selection[:MAX_SELECTION])
    lines.append("")
    lines.append("— Envoyé depuis Perch (contexte d'onglet, lecture seule).")
    return subject, "\n".join(lines)


def send_to_orca(payload: dict, runner=subprocess.run) -> dict:
    """Envoie le contexte à un destinataire Orca. Renvoie {'ok': bool, 'detail': str}.

    `runner` est injectable pour les tests (signature compatible `subprocess.run`).
    """
    recipient = (payload.get("recipient") or "").strip()
    if recipient not in RECIPIENTS:
        return {"ok": False, "detail": f"destinataire non autorisé : {recipient or '(vide)'}"}
    subject, body = _compose(payload.get("title", ""), payload.get("url", ""), payload.get("selection", ""))
    cmd = build_command(recipient, subject, body)
    try:
        completed = runner(cmd, capture_output=True, text=True, timeout=TIMEOUT)
    except FileNotFoundError:
        return {"ok": False, "detail": "CLI `orca` introuvable sur le serveur local."}
    except subprocess.TimeoutExpired:
        return {"ok": False, "detail": f"délai dépassé ({TIMEOUT}s)."}
    except Exception as exc:  # best-effort : jamais de 500
        return {"ok": False, "detail": str(exc) or exc.__class__.__name__}

    if completed.returncode == 0:
        detail = (completed.stdout or "").strip() or f"Transmis à {recipient}."
        return {"ok": True, "detail": detail[:500]}
    err = (completed.stderr or completed.stdout or "").strip() or f"code de retour {completed.returncode}"
    if "no_active_sender_terminal" in err:
        err = ("le service local n'a pas d'identité Orca pour émettre "
               "(lancer le service depuis une session Orca, cf. README).")
    return {"ok": False, "detail": err[:500]}
