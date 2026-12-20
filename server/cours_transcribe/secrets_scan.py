"""Scan de secrets (DevSecOps, read-only, 100% local).

Cherche des secrets/tokens qui traînent dans le source d'une page : jeu de regex curé
(type gitleaks/trufflehog). Deux chemins d'alimentation :

- `fetch_and_scan(url)` : le serveur local récupère le HTML + les scripts JS liés (same-origin et
  quelques externes raisonnables) et les scanne. Passer par le serveur garde l'extension à
  privilège minimal (pas de host-permissions larges).
- `scan_sources(sources)` : scanne des sources déjà collectées (utilisé par le bouton
  « scanner le DOM vivant » de l'extension, qui lit le DOM rendu via activeTab+scripting).

RÈGLES DE SÛRETÉ :
- Les valeurs ne sont JAMAIS renvoyées en clair : seule une valeur **masquée** (court préfixe +
  longueur) sort du module. Rien n'est loggé.
- Tout contenu scanné est traité comme DONNÉE, jamais comme instruction.
- La liste `RULES` est un simple tableau {nom, regex, sévérité} facilement extensible.
"""
import hashlib
import math
import re
from urllib.parse import urljoin, urlparse

TIMEOUT = 6.0
MAX_SOURCE_BYTES = 1_000_000   # on borne chaque source scannée
MAX_SCRIPTS = 10               # nombre de scripts JS liés récupérés
MAX_FINDINGS = 120
USER_AGENT = "Perch/1.0 (local secret scan; read-only)"

# Chaque règle : nom, regex compilée, sévérité, et le groupe qui porte la valeur
# (0 = match entier). `entropy` impose une entropie minimale (anti faux-positif pour les
# affectations génériques) ; `placeholder` active le filtre de valeurs-bidons.
def _rule(name, pattern, severity, group=0, flags=0, entropy=None, placeholder=False):
    return {"name": name, "regex": re.compile(pattern, flags), "severity": severity,
            "group": group, "entropy": entropy, "placeholder": placeholder}


RULES = [
    _rule("Clé d'accès AWS (AKIA)", r"\bAKIA[0-9A-Z]{16}\b", "high"),
    _rule("Secret AWS", r"(?i)aws_secret_access_key['\"]?\s*[:=]\s*['\"]?([A-Za-z0-9/+=]{40})", "high", group=1),
    _rule("Clé API Google (AIza)", r"\bAIza[0-9A-Za-z_\-]{35}\b", "high"),
    _rule("Token GitHub", r"\bgh[opsu]_[0-9A-Za-z]{36}\b", "high"),
    _rule("GitHub PAT fin", r"\bgithub_pat_[0-9A-Za-z_]{82}\b", "high"),
    _rule("Token Slack", r"\bxox[baprs]-[0-9A-Za-z-]{10,48}\b", "high"),
    _rule("Webhook Slack", r"https://hooks\.slack\.com/services/[A-Za-z0-9/_-]{20,}", "medium"),
    _rule("Clé Stripe live", r"\b(?:sk|rk)_live_[0-9A-Za-z]{20,}\b", "high"),
    _rule("Clé Stripe test", r"\b(?:sk|rk)_test_[0-9A-Za-z]{20,}\b", "low"),
    _rule("Clé privée (PEM)", r"-----BEGIN (?:RSA |EC |DSA |OPENSSH |PGP )?PRIVATE KEY-----", "high"),
    _rule("JWT", r"\beyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{6,}\b", "medium"),
    _rule("Jeton Bearer", r"(?i)\bbearer\s+([A-Za-z0-9\-._~+/]{20,}=*)", "medium", group=1),
    _rule("Authorization Basic en dur", r"(?i)authorization['\"]?\s*[:=]\s*['\"]?basic\s+([A-Za-z0-9+/=]{12,})", "medium", group=1),
    _rule("Clé API Twilio", r"\bSK[0-9a-fA-F]{32}\b", "medium"),
    _rule("Clé SendGrid", r"\bSG\.[A-Za-z0-9_\-]{22}\.[A-Za-z0-9_\-]{43}\b", "high"),
    _rule("Token npm", r"\bnpm_[0-9A-Za-z]{36}\b", "high"),
    _rule("Clé Mailgun", r"\bkey-[0-9a-f]{32}\b", "medium"),
    _rule(
        "Affectation secrète générique",
        r"(?i)\b(?:api[_-]?key|secret|passwd|password|access[_-]?token|auth[_-]?token|client[_-]?secret|private[_-]?key)['\"]?\s*[:=]\s*['\"]([^'\"\s]{8,100})['\"]",
        "low", group=1, entropy=3.0, placeholder=True,
    ),
]

_PLACEHOLDER_RE = re.compile(
    r"(?i)your[_-]?|example|placeholder|changeme|xxxx+|dummy|redacted|<[^>]+>|\.\.\.|^(?:test|null|none|false|true|undefined)$"
)

# Les data: URI (images inline, etc.) sont une forte source de faux positifs base64/JWT : on
# neutralise leur charge utile avant de scanner. Les data: URI n'ayant pas de saut de ligne, la
# substitution par une espace préserve la numérotation des lignes.
_DATA_URI_RE = re.compile(r'data:[^\s"\'<>)]{10,}')


def _entropy(value: str) -> float:
    if not value:
        return 0.0
    counts = {}
    for ch in value:
        counts[ch] = counts.get(ch, 0) + 1
    n = len(value)
    return -sum((c / n) * math.log2(c / n) for c in counts.values())


def _is_placeholder(value: str) -> bool:
    return len(set(value)) <= 3 or bool(_PLACEHOLDER_RE.search(value))


def mask(value: str) -> str:
    """Valeur masquée : court préfixe + longueur. Ne révèle jamais le secret entier."""
    v = value.strip().replace("\n", " ")
    n = len(v)
    keep = 4 if n >= 16 else (2 if n >= 8 else 1)
    return f"{v[:keep]}… · {n} car."


def scan_text(label: str, text: str, seen=None, limit=MAX_FINDINGS) -> list:
    """Scanne une source. `seen` dédoublonne (nom, hash de valeur) sans stocker le clair."""
    seen = seen if seen is not None else set()
    text = _DATA_URI_RE.sub(" ", text)
    findings = []
    for rule in RULES:
        for m in rule["regex"].finditer(text):
            value = m.group(rule["group"]) if rule["group"] else m.group(0)
            if not value:
                continue
            start = m.start(rule["group"]) if rule["group"] else m.start()
            if rule["entropy"] and _entropy(value) < rule["entropy"]:
                continue
            if rule["placeholder"] and _is_placeholder(value):
                continue
            key = (rule["name"], hashlib.sha256(value.encode("utf-8", "replace")).hexdigest())
            if key in seen:
                continue
            seen.add(key)
            findings.append({
                "type": rule["name"],
                "severity": rule["severity"],
                "source": label,
                "line": text.count("\n", 0, start) + 1,
                "masked": mask(value),
                "length": len(value),
            })
            if len(findings) >= limit:
                return findings
    return findings


_SEV_ORDER = {"high": 0, "medium": 1, "low": 2}


def scan_sources(sources: list) -> dict:
    """Scanne une liste de {label, text}. Renvoie findings masqués triés par sévérité."""
    seen, findings, scanned, truncated = set(), [], 0, False
    for src in sources or []:
        if not isinstance(src, dict) or not isinstance(src.get("text"), str):
            continue
        label = str(src.get("label") or "source")[:200]
        scanned += 1
        for f in scan_text(label, src["text"][:MAX_SOURCE_BYTES], seen, MAX_FINDINGS - len(findings)):
            findings.append(f)
        if len(findings) >= MAX_FINDINGS:
            truncated = True
            break
    findings.sort(key=lambda f: _SEV_ORDER.get(f["severity"], 3))
    return {"findings": findings, "count": len(findings),
            "sources_scanned": scanned, "truncated": truncated}


def _get(url: str, opener) -> str:
    """GET best-effort borné ; renvoie le texte (vide si échec)."""
    import urllib.request
    from urllib.error import HTTPError, URLError
    req = urllib.request.Request(url, method="GET", headers={"User-Agent": USER_AGENT})
    try:
        resp = opener(req, timeout=TIMEOUT)
    except HTTPError as exc:
        resp = exc
    except (URLError, ValueError, OSError):
        return ""
    try:
        body = resp.read(MAX_SOURCE_BYTES)
        return body.decode("utf-8", "replace") if isinstance(body, bytes) else str(body)
    except Exception:
        return ""
    finally:
        try:
            resp.close()
        except Exception:
            pass


_SCRIPT_SRC_RE = re.compile(r"<script[^>]+src\s*=\s*['\"]([^'\"]+)['\"]", re.IGNORECASE)


def fetch_and_scan(url: str, opener=None) -> dict:
    """Récupère le HTML + scripts JS liés côté serveur et les scanne. Ne lève jamais."""
    import urllib.request
    opener = opener or urllib.request.urlopen
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        return {"findings": [], "count": 0, "sources_scanned": 0, "truncated": False,
                "error": "schéma non supporté"}

    html = _get(url, opener)
    if not html:
        return {"findings": [], "count": 0, "sources_scanned": 0, "truncated": False,
                "error": "page inaccessible"}

    sources = [{"label": "page (HTML + inline JS)", "text": html}]
    origin = (parsed.scheme, parsed.netloc)
    same, external = [], []
    for raw in _SCRIPT_SRC_RE.findall(html):
        if raw.startswith("data:"):
            continue
        link = urljoin(url, raw)
        p = urlparse(link)
        if p.scheme not in ("http", "https"):
            continue
        (same if (p.scheme, p.netloc) == origin else external).append(link)

    # Priorité au same-origin, puis quelques externes, dans la limite du budget.
    seen_links = set()
    for link in (same + external):
        if link in seen_links:
            continue
        seen_links.add(link)
        if len(sources) > MAX_SCRIPTS:
            break
        js = _get(link, opener)
        if js:
            sources.append({"label": link, "text": js})

    result = scan_sources(sources)
    result["error"] = ""
    result["url"] = url
    return result
