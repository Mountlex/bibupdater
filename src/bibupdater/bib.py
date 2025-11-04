"""Utilities for reading and writing BibTeX files."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Iterable, List, Optional

import bibtexparser
from bibtexparser.bparser import BibTexParser
from bibtexparser.bwriter import BibTexWriter


@dataclass
class BibSource:
    """Represents a loaded BibTeX database."""

    entries: List[dict]
    comments: List[str]


def load_bibtex(path: Path) -> BibSource:
    """Load a BibTeX database from *path* while preserving comments."""

    parser = BibTexParser(common_strings=True)
    parser.ignore_nonstandard_types = False
    with path.open("r", encoding="utf-8") as handle:
        database = bibtexparser.load(handle, parser=parser)
    return BibSource(entries=list(database.entries), comments=list(database.comments))


def write_bibtex(
    entries: Iterable[dict],
    path: Path,
    comments: Iterable[str] | None = None,
    status_notes: Optional[Dict[str, str]] = None,
) -> None:
    """Serialise *entries* to *path*, inserting status comments when provided."""

    database = bibtexparser.bibdatabase.BibDatabase()
    database.entries = list(entries)
    database.comments = list(comments) if comments else []

    writer = BibTexWriter()
    writer.order_entries_by = None  # preserve original order
    writer.indent = "    "
    writer.comma_first = False

    content = writer.write(database)
    if status_notes:
        content = _inject_status_comments(content, status_notes)

    with path.open("w", encoding="utf-8") as handle:
        handle.write(content)


_ENTRY_HEADER_RE = re.compile(r"^@[^@{]+\{([^,]+),")


def _inject_status_comments(content: str, status_notes: Dict[str, str]) -> str:
    """Insert comment markers that explain why specific entries were skipped."""

    lines = content.splitlines()
    output_lines: List[str] = []
    for line in lines:
        match = _ENTRY_HEADER_RE.match(line)
        if match:
            entry_id = match.group(1)
            note = status_notes.get(entry_id)
            if note:
                output_lines.append(f"@comment{{bibupdater: {note}}}")
        output_lines.append(line)
    return "\n".join(output_lines) + ("\n" if content.endswith("\n") else "")
