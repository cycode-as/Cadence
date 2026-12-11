"""Strip UTF-8 BOM from all text files under frontend/."""

from __future__ import annotations

import sys
from pathlib import Path

FRONTEND_DIR = Path(__file__).resolve().parent.parent
EXTENSIONS = {".json", ".html", ".js", ".css", ".py", ".md"}
UTF8_BOM = b"\xef\xbb\xbf"


def strip_boms(root: Path = FRONTEND_DIR) -> list[Path]:
    """Remove leading UTF-8 BOM from matching files and return modified paths."""
    cleaned: list[Path] = []
    for path in sorted(root.rglob("*")):
        if "__pycache__" in path.parts or not path.is_file():
            continue
        if path.suffix.lower() not in EXTENSIONS:
            continue
        raw = path.read_bytes()
        if raw.startswith(UTF8_BOM):
            path.write_bytes(raw[len(UTF8_BOM):])
            cleaned.append(path)
    return cleaned


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    cleaned = strip_boms()
    print(f"Stripped UTF-8 BOM from {len(cleaned)} file(s).")
    for path in cleaned:
        print(f"  CLEANED: {path.relative_to(FRONTEND_DIR).as_posix()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
