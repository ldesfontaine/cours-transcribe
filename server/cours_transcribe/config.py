"""Configuration du serveur, lue depuis l'environnement."""
import os
from dataclasses import dataclass
from pathlib import Path

PARAKEET_MODEL = "parakeet-tdt-0.6b-v3"
WHISPER_MODELS = ("small", "medium", "large-v3-turbo")
AVAILABLE_MODELS = (PARAKEET_MODEL, *WHISPER_MODELS)
DEFAULT_MODEL = PARAKEET_MODEL


@dataclass(frozen=True)
class Settings:
    host: str = "127.0.0.1"
    port: int = 8765
    threads: int = 6
    output_dir: Path = Path.home() / "cours-transcripts"
    keep_audio: bool = False
    initial_prompt: str = ""
    max_upload_bytes: int = 2 * 1024**3

    @classmethod
    def from_env(cls, env=os.environ) -> "Settings":
        return cls(
            port=int(env.get("COURS_PORT", cls.port)),
            threads=int(env.get("WHISPER_THREADS", cls.threads)),
            output_dir=Path(env.get("COURS_OUTPUT_DIR", cls.output_dir)).expanduser(),
            keep_audio=env.get("COURS_KEEP_AUDIO", "0") == "1",
            initial_prompt=env.get("WHISPER_INITIAL_PROMPT", cls.initial_prompt),
        )
