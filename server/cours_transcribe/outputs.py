"""Accès en lecture au dossier de sortie : liste, lecture, validation des noms."""
import re
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

SAFE_NAME = re.compile(r"^[^/\\\x00][^/\\\x00]*\.md$")
HEAD_BYTES = 2048


class InvalidFilename(ValueError):
    pass


def resolve_output(output_dir: Path, filename: str) -> Path:
    """Nom simple `.md` résolu strictement dans `output_dir`, sinon InvalidFilename."""
    if not SAFE_NAME.match(filename) or filename.startswith(".") or ".." in filename:
        raise InvalidFilename(filename)
    base = output_dir.resolve()
    candidate = base / filename
    path = candidate.resolve()
    if candidate.is_symlink() or path.parent != base or not path.is_file():
        raise InvalidFilename(filename)
    return path


def title_of(path: Path) -> str:
    head = path.read_bytes()[:HEAD_BYTES].decode("utf-8", errors="replace")
    for line in head.splitlines():
        if line.startswith("# "):
            return line[2:].strip()
    return path.stem


def list_outputs(output_dir: Path, base_url: str) -> list:
    if not output_dir.is_dir():
        return []
    files = [p for p in output_dir.glob("*.md") if p.is_file() and not p.is_symlink()]
    files.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    entries = []
    for path in files:
        stat = path.stat()
        entries.append({
            "filename": path.name,
            "title": title_of(path),
            "modified_at": datetime.fromtimestamp(stat.st_mtime).isoformat(timespec="seconds"),
            "size_bytes": stat.st_size,
            "path": str(path),
            "view_url": f"{base_url}/outputs/{quote(path.name)}/view",
        })
    return entries
