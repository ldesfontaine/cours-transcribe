"""Configuration du serveur, lue depuis l'environnement."""
import os
from dataclasses import dataclass
from pathlib import Path

PARAKEET_MODEL = "parakeet-tdt-0.6b-v3"
WHISPER_CPP_MODELS = ("large-v3-turbo",)          # moteur whisper.cpp (GGUF ggml-org), streaming + batch
FASTER_WHISPER_MODELS = ("small", "medium")        # fallback léger CTranslate2 (CPU)
WHISPER_MODELS = WHISPER_CPP_MODELS + FASTER_WHISPER_MODELS
AVAILABLE_MODELS = (PARAKEET_MODEL, *FASTER_WHISPER_MODELS, *WHISPER_CPP_MODELS)
DEFAULT_MODEL = PARAKEET_MODEL

# Nom de modèle pywhispercpp (téléchargé depuis ggml-org si aucun fichier local trouvé).
WHISPER_CPP_DEFAULT_REF = "large-v3-turbo-q8_0"

# Emplacements fouillés pour trouver un modèle whisper.cpp déjà présent (format ggml `.bin`).
# NB : le GGUF d'Orca (~/.config/orca/speech-models/.../*.gguf) est au format transcribe.cpp,
# incompatible avec whisper.cpp ; on n'y cherche que d'éventuels `.bin` ggml (jamais le `.gguf`).
WHISPER_CPP_SEARCH_DIRS = (
    Path.home() / ".local/share/cours-transcribe/models",
    Path.home() / ".cache/whisper.cpp",
    Path.home() / ".local/share/pywhispercpp/models",
    Path.home() / ".config/orca/speech-models/whisper-large-v3-turbo",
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

    @classmethod
    def from_env(cls, env=os.environ) -> "Settings":
        return cls(
            port=int(env.get("COURS_PORT", cls.port)),
            threads=int(env.get("WHISPER_THREADS", cls.threads)),
            output_dir=Path(env.get("COURS_OUTPUT_DIR", cls.output_dir)).expanduser(),
            keep_audio=env.get("COURS_KEEP_AUDIO", "0") == "1",
            initial_prompt=env.get("WHISPER_INITIAL_PROMPT", cls.initial_prompt),
            whisper_cpp_model=resolve_whisper_cpp_model(env),
        )
