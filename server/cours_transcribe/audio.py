"""Conversion audio (WebM/Opus -> WAV PCM 16 kHz mono) et lecture par fenêtres."""
import subprocess
import wave
from pathlib import Path

SAMPLE_RATE = 16000


class AudioConversionError(RuntimeError):
    pass


def convert_to_wav(source: Path, target: Path) -> None:
    cmd = ["ffmpeg", "-nostdin", "-y", "-loglevel", "error", "-i", str(source),
           "-vn", "-ac", "1", "-ar", str(SAMPLE_RATE), "-c:a", "pcm_s16le", str(target)]
    try:
        result = subprocess.run(cmd, capture_output=True, text=True)
    except FileNotFoundError:
        raise AudioConversionError("ffmpeg est introuvable : installez-le (ex. sudo apt install ffmpeg).") from None
    if result.returncode != 0:
        raise AudioConversionError(f"Conversion audio impossible : {result.stderr.strip()[-300:]}")


def wav_duration(path: Path) -> float:
    with wave.open(str(path), "rb") as wav:
        return wav.getnframes() / wav.getframerate()


def iter_windows(path: Path, window_seconds: float):
    """Produit (offset_secondes, échantillons float32 mono) sans charger tout le fichier."""
    import numpy as np

    with wave.open(str(path), "rb") as wav:
        frames = int(window_seconds * wav.getframerate())
        offset = 0
        while True:
            raw = wav.readframes(frames)
            if not raw:
                return
            samples = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
            yield offset / wav.getframerate(), samples
            offset += len(samples)
