"""Configuration du serveur, lue depuis l'environnement.

Un seul moteur, un seul modèle : whisper.cpp avec le ggml large-v3-turbo-q8_0.
Aucun choix de modèle exposé.
"""
import os
from dataclasses import dataclass
from pathlib import Path

# Étiquette du modèle écrite dans les métadonnées du `.md`.
MODEL_LABEL = "whisper.cpp large-v3-turbo"

# Nom de modèle pywhispercpp (téléchargé depuis ggml-org si aucun fichier local trouvé).
WHISPER_CPP_DEFAULT_REF = "large-v3-turbo-q8_0"

# Emplacements fouillés pour trouver un modèle whisper.cpp déjà présent (format ggml `.bin`).
WHISPER_CPP_SEARCH_DIRS = (
    Path.home() / ".local/share/cours-transcribe/models",
    Path.home() / ".cache/whisper.cpp",
    Path.home() / ".local/share/pywhispercpp/models",
)
WHISPER_CPP_FILE_PATTERNS = ("*large-v3-turbo*.bin", "ggml-large-v3-turbo*.bin")


def resolve_whisper_cpp_model(env=os.environ) -> str:
    """Chemin d'un modèle ggml local si on en trouve un, sinon le nom pywhispercpp à télécharger.

    Priorité : `WHISPER_CPP_MODEL` (chemin explicite) > fichier `.bin` trouvé dans les
    emplacements connus > nom pywhispercpp (téléchargement auto depuis ggml-org).
    """
    explicit = env.get("WHISPER_CPP_MODEL", "").strip()
    if explicit:
        return explicit
    for directory in WHISPER_CPP_SEARCH_DIRS:
        if not directory.is_dir():
            continue
        for pattern in WHISPER_CPP_FILE_PATTERNS:
            for found in sorted(directory.glob(pattern)):
                if found.is_file():
                    return str(found)
    return env.get("WHISPER_CPP_REF", WHISPER_CPP_DEFAULT_REF)


@dataclass(frozen=True)
class Settings:
    host: str = "127.0.0.1"
    port: int = 8765
    threads: int = 6
    output_dir: Path = Path.home() / "cours-transcripts"
    keep_audio: bool = False
    initial_prompt: str = ""
    max_upload_bytes: int = 2 * 1024**3
    whisper_cpp_model: str = WHISPER_CPP_DEFAULT_REF
    idle_unload_seconds: int = 300  # décharge le modèle après ce délai d'inactivité (0 = jamais)
    # Config des destinataires Orca (Send to Orca), persistée côté serveur.
    recipients_path: Path = Path.home() / ".local/share/cours-transcribe/perch-recipients.json"

    @classmethod
    def from_env(cls, env=os.environ) -> "Settings":
        return cls(
            port=int(env.get("COURS_PORT", cls.port)),
            threads=int(env.get("WHISPER_THREADS", cls.threads)),
            output_dir=Path(env.get("COURS_OUTPUT_DIR", cls.output_dir)).expanduser(),
            keep_audio=env.get("COURS_KEEP_AUDIO", "0") == "1",
            initial_prompt=env.get("WHISPER_INITIAL_PROMPT", cls.initial_prompt),
            whisper_cpp_model=resolve_whisper_cpp_model(env),
            idle_unload_seconds=int(env.get("COURS_IDLE_UNLOAD", cls.idle_unload_seconds)),
            recipients_path=Path(env.get("PERCH_RECIPIENTS", cls.recipients_path)).expanduser(),
        )
