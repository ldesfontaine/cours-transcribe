"""Inspect : récupération best-effort de la posture sécurité d'une URL (read-only, 100% local).

Méthode retenue : le serveur local fait une requête GET best-effort sur l'URL de l'onglet et
lit les en-têtes de réponse. Passer par le serveur (et non par un `fetch` dans l'extension) évite
d'avoir à déclarer des host-permissions larges ni à contourner CORS côté extension : l'extension
reste au strict minimum de privilèges (activeTab + cookies). Les cookies, eux, sont lus côté
extension via `chrome.cookies` (l'API expose HttpOnly, contrairement à `document.cookie`).

Expose `fetch_posture(url)` -> dict sérialisable JSON.
"""
import re
import urllib.request
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse

# En-têtes de sécurité remontés à l'UI (clés en minuscules, insensibles à la casse à la lecture).
SECURITY_HEADERS = (
    "content-security-policy",
    "strict-transport-security",
    "x-frame-options",
    "x-content-type-options",
    "referrer-policy",
    "permissions-policy",
)

TIMEOUT = 6.0
MAX_BODY = 512 * 1024  # on ne lit qu'un extrait du HTML pour repérer le contenu mixte
USER_AGENT = "Perch/1.0 (local security inspect; read-only)"
# src="http://…", href='http://…', action=http://… (ressources non chiffrées sur une page https)
_MIXED_RE = re.compile(r"""(?:src|href|action)\s*=\s*["']?(http://[^"'\s>]+)""", re.IGNORECASE)


def fetch_posture(url: str, opener=urllib.request.urlopen) -> dict:
    """Requête GET best-effort ; renvoie schéma, en-têtes de sécurité présents et contenu mixte.

    N'échoue jamais : en cas d'erreur réseau, `error` est renseigné et `headers` reste vide.
    """
    parsed = urlparse(url)
    scheme = parsed.scheme.lower()
    result = {"scheme": scheme, "final_url": url, "status": None,
              "headers": {}, "mixed_content": [], "error": ""}
    if scheme not in ("http", "https"):
        result["error"] = "schéma non supporté"
        return result

    request = urllib.request.Request(url, method="GET", headers={"User-Agent": USER_AGENT})
    try:
        response = opener(request, timeout=TIMEOUT)
    except HTTPError as exc:  # 4xx/5xx exposent quand même leurs en-têtes
        response = exc
    except (URLError, ValueError, OSError) as exc:
        result["error"] = str(getattr(exc, "reason", exc)) or exc.__class__.__name__
        return result

    try:
        result["status"] = getattr(response, "status", None) or response.getcode()
        result["final_url"] = response.geturl()
        raw = response.headers
        for name in SECURITY_HEADERS:
            value = raw.get(name)
            if value is not None:
                result["headers"][name] = value.strip()
        if urlparse(result["final_url"]).scheme == "https":
            body = response.read(MAX_BODY)
            text = body.decode("utf-8", errors="replace") if isinstance(body, bytes) else str(body)
            seen = []
            for match in _MIXED_RE.findall(text):
                if match not in seen:
                    seen.append(match)
                if len(seen) >= 20:
                    break
            result["mixed_content"] = seen
    except Exception as exc:  # lecture best-effort : on ne casse jamais la réponse de l'endpoint
        result["error"] = str(exc) or exc.__class__.__name__
    finally:
        try:
            response.close()
        except Exception:
            pass
    return result
