"""Formatage Markdown et nommage des fichiers de transcription."""
import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

PARAGRAPH_SECONDS = 60


@dataclass(frozen=True)
class Segment:
    start: float
    end: float
    text: str


def format_timestamp(seconds: float) -> str:
    total = int(seconds)
    return f"{total // 3600:02d}:{total % 3600 // 60:02d}:{total % 60:02d}"


def slugify(name: str, default: str = "session") -> str:
    ascii_name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", ascii_name).strip("-").lower()
    return slug[:60] or default


def build_filename(started: datetime, course: str) -> str:
    return f"{started:%Y-%m-%d_%Hh%M}_{slugify(course)}.md"


def unique_path(directory: Path, filename: str) -> Path:
    path = directory / filename
    stem, suffix, counter = path.stem, path.suffix, 2
    while path.exists():
        path = directory / f"{stem}-{counter}{suffix}"
        counter += 1
    return path


def render_markdown(segments, *, started: datetime, course: str, model: str, duration: float) -> str:
    course_label = course.strip() or "session"
    lines = [
        "---",
        f"date: {started:%Y-%m-%d}",
        f'heure: "{started:%H:%M}"',
        f"titre: {course_label}",
        f"modele: {model}",
        f'duree: "{format_timestamp(duration)}"',
        "---",
        "",
        f"# {course_label} — {started:%Y-%m-%d %H:%M}",
        "",
    ]
    paragraph, paragraph_start = [], None
    for seg in segments:
        text = seg.text.strip()
        if not text:
            continue
        if paragraph_start is None:
            paragraph_start = seg.start
        elif seg.start - paragraph_start >= PARAGRAPH_SECONDS:
            lines += [f"**[{format_timestamp(paragraph_start)}]** {' '.join(paragraph)}", ""]
            paragraph, paragraph_start = [], seg.start
        paragraph.append(text)
    if paragraph:
        lines += [f"**[{format_timestamp(paragraph_start)}]** {' '.join(paragraph)}", ""]
    return "\n".join(lines)
