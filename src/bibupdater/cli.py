"""Command line interface for the bibupdater tool."""

from __future__ import annotations

import argparse
import logging
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional

import bibtexparser
import requests
from bibtexparser.bparser import BibTexParser

from . import bib, dblp

LOGGER = logging.getLogger("bibupdater")


@dataclass
class Stats:
    """Counters summarising the outcome of a run."""

    processed: int = 0
    updated: int = 0
    skipped: int = 0
    failed: int = 0


def _sanitize_note(note: str) -> str:
    """Compact whitespace in status messages so comment lines stay short."""

    return " ".join(note.split())


def _infer_preferred_entry_type(entry: dict) -> Optional[str]:
    """Guess whether the caller prefers a journal or conference record."""

    if entry.get("journal"):
        return "journal"
    if entry.get("booktitle"):
        return "conference"

    entry_type = (entry.get("ENTRYTYPE") or "").lower()
    if entry_type == "article":
        return "journal"
    if entry_type in {"inproceedings", "conference", "proceedings"}:
        return "conference"
    if entry_type in {"book", "inbook", "collection"}:
        return "book"

    return None


class BibUpdater:
    """Core coordinator that refreshes BibTeX entries from DBLP."""

    def __init__(self, *, min_score: float, throttle: float, interactive: bool = False) -> None:
        self._min_score = min_score
        self._throttle = throttle
        self._interactive = interactive
        self._session = requests.Session()

    def _format_match(self, match: dblp.DblpMatch) -> str:
        year = match.year or "?"
        venue = match.venue or match.key
        author_fragment = ", ".join(match.authors[:2]) if match.authors else "unknown"
        if len(match.authors or []) > 2:
            author_fragment += ", et al."
        kind = match.entry_type.capitalize()
        return (
            f"{kind}: {venue} ({year}) | {author_fragment} | score {match.score:.2f}"
        )  # pragma: no cover - display helper

    def _choose_version(self, entry_id: str, journal_match: dblp.DblpMatch, conference_match: dblp.DblpMatch) -> dblp.DblpMatch:
        """Prompt the caller to choose between journal and conference variants."""

        if not sys.stdin.isatty():
            LOGGER.info(
                "%s: non-interactive session; keeping conference version %s (%s)",
                entry_id,
                conference_match.key,
                conference_match.venue or "unknown venue",
            )
            return conference_match

        prompt = (
            f"Entry {entry_id} has both journal and conference versions on DBLP:\n"
            f"  [J] {self._format_match(journal_match)}\n"
            f"  [C] {self._format_match(conference_match)}\n"
            "Replace the conference entry with the journal version? [Y/n]: "
        )

        while True:
            choice = input(prompt).strip().lower()
            if choice in {"", "y", "yes", "j"}:
                return journal_match
            if choice in {"n", "no", "c"}:
                return conference_match
            print("Please respond with 'y' or 'n'.")

    def _confirm_update(self, entry_id: str, old_entry: dict, new_entry: dict, message: str) -> bool:
        """Show the old and new entry and ask the user whether to proceed with the update."""

        if not sys.stdin.isatty():
            return True

        from bibtexparser.bwriter import BibTexWriter

        writer = BibTexWriter()
        writer.indent = "    "
        writer.order_entries_by = None

        print(f"\n{'='*60}")
        print(f"Entry: {entry_id}")
        print(f"Update: {message}")
        print(f"{'='*60}")
        print("\n--- CURRENT ---")
        db_old = bibtexparser.bibdatabase.BibDatabase()
        db_old.entries = [old_entry]
        print(writer.write(db_old).strip())

        print("\n--- UPDATED ---")
        db_new = bibtexparser.bibdatabase.BibDatabase()
        db_new.entries = [new_entry]
        print(writer.write(db_new).strip())

        print(f"\n{'='*60}")
        while True:
            choice = input("Accept this update? [Y/n/q]: ").strip().lower()
            if choice in {"", "y", "yes"}:
                return True
            if choice in {"n", "no"}:
                return False
            if choice in {"q", "quit"}:
                raise KeyboardInterrupt("User requested quit")
            print("Please respond with 'y', 'n', or 'q'.")

    def update_entry(self, entry: dict) -> tuple[dict, str]:
        """Return an updated entry plus a human-readable status message."""

        entry_id = entry.get("ID", "<unknown>")
        title = entry.get("title")
        if not title:
            raise RuntimeError("entry is missing a title")

        authors = entry.get("author")
        matches = dblp.search(title, authors, year=entry.get("year"), session=self._session)
        if not matches:
            return entry, "no matches"

        journal_match = next((match for match in matches if match.entry_type == "journal"), None)
        conference_match = next((match for match in matches if match.entry_type == "conference"), None)

        preferred_type = _infer_preferred_entry_type(entry)
        selected = matches[0]

        if preferred_type == "book":
            allowed_types = {"book", "series"}
            book_match = next((match for match in matches if match.entry_type in allowed_types), None)
            if book_match:
                selected = book_match

        if (
            journal_match
            and conference_match
            and journal_match.score >= self._min_score
            and conference_match.score >= self._min_score
        ):
            if preferred_type == "journal":
                selected = journal_match
            elif preferred_type == "conference":
                selected = conference_match
            else:
                selected = self._choose_version(entry_id, journal_match, conference_match)
        elif preferred_type in {"journal", "conference"}:
            preferred_match = journal_match if preferred_type == "journal" else conference_match
            if preferred_match and preferred_match.score >= self._min_score:
                selected = preferred_match

        if preferred_type:
            allowed_types = {preferred_type}
            if preferred_type == "book":
                allowed_types.add("series")
            if selected.entry_type not in allowed_types:
                return entry, f"best match type {selected.entry_type} disagrees with expected {preferred_type}"

        if selected.score < self._min_score:
            return entry, f"best score {selected.score:.2f} below threshold {self._min_score:.2f}"

        bibtex_text = dblp.fetch_bibtex(selected.key, session=self._session, throttle_seconds=self._throttle)

        parser = BibTexParser(common_strings=True)
        parser.ignore_nonstandard_types = False
        database = bibtexparser.loads(bibtex_text, parser=parser)
        if not database.entries:
            raise RuntimeError("DBLP entry did not contain any BibTeX records")

        fetched_entry = database.entries[0]
        fetched_entry["ID"] = entry_id
        message = f"updated from {selected.key} (score {selected.score:.2f})"

        if self._interactive and fetched_entry != entry:
            if not self._confirm_update(entry_id, entry, fetched_entry, message):
                return entry, "skipped by user"

        return fetched_entry, message


def _configure_logging(verbose: bool) -> None:
    """Initialise logging using the CLI's preferred format."""

    level = logging.DEBUG if verbose else logging.INFO
    logging.basicConfig(level=level, format="%(levelname)s: %(message)s")


def build_parser() -> argparse.ArgumentParser:
    """Return the argument parser used by :func:`main`."""

    parser = argparse.ArgumentParser(description="Update BibTeX entries using DBLP metadata")
    parser.add_argument("input", type=Path, help="Path to the source BibTeX file")
    parser.add_argument("--output", type=Path, help="Where to write the updated BibTeX file (defaults to in-place overwrite)")
    parser.add_argument("--dry-run", action="store_true", help="Run without writing changes to disk")
    parser.add_argument("--limit", type=int, default=None, help="Limit the number of entries processed")
    parser.add_argument("--min-score", type=float, default=0.75, help="Minimum match score to accept a DBLP record")
    parser.add_argument("--throttle", type=float, default=0.0, help="Optional delay (seconds) between DBLP requests")
    parser.add_argument("--interactive", action="store_true", help="Prompt before each update to review changes")
    parser.add_argument("--verbose", action="store_true", help="Enable verbose logging output")
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    """Entry point for the console script and ``python -m bibupdater``."""

    parser = build_parser()
    args = parser.parse_args(argv)

    _configure_logging(args.verbose)

    input_path: Path = args.input
    if not input_path.exists():
        LOGGER.error("Input file %s does not exist", input_path)
        return 1

    try:
        source = bib.load_bibtex(input_path)
    except Exception as exc:  # pylint: disable=broad-exception-caught
        LOGGER.error("Failed to read %s: %s", input_path, exc)
        return 1

    total_entries = len(source.entries)
    if total_entries == 0:
        LOGGER.warning("No entries found in %s", input_path)

    updater = BibUpdater(min_score=args.min_score, throttle=args.throttle, interactive=args.interactive)
    stats = Stats()
    updated_entries: List[dict] = []
    status_notes: Dict[str, str] = {}

    limit = args.limit if args.limit is None or args.limit > 0 else None

    for index, entry in enumerate(source.entries, start=1):
        entry_id = entry.get("ID", f"entry_{index}")
        if limit and index > limit:
            stats.skipped += 1
            updated_entries.append(entry)
            LOGGER.info("[%d/%d] %s skipped (limit reached)", index, total_entries, entry_id)
            status_notes[entry_id] = _sanitize_note("skipped (limit reached)")
            continue

        stats.processed += 1

        try:
            new_entry, message = updater.update_entry(entry)
        except KeyboardInterrupt:
            LOGGER.warning("Interrupted by user; keeping remaining entries unchanged")
            updated_entries.extend(source.entries[index - 1:])
            break
        except Exception as exc:  # pylint: disable=broad-exception-caught
            stats.failed += 1
            updated_entries.append(entry)
            LOGGER.warning("[%d/%d] %s failed: %s", index, total_entries, entry_id, exc)
            status_notes[entry_id] = _sanitize_note(f"skipped (error: {exc})")
            continue

        if new_entry is entry:
            stats.skipped += 1
            updated_entries.append(entry)
            LOGGER.info("[%d/%d] %s skipped: %s", index, total_entries, entry_id, message)
            status_notes[entry_id] = _sanitize_note(f"skipped ({message})")
        elif new_entry == entry:
            stats.skipped += 1
            updated_entries.append(entry)
            LOGGER.info("[%d/%d] %s skipped: no changes", index, total_entries, entry_id)
            status_notes[entry_id] = _sanitize_note("skipped (no changes)")
        else:
            stats.updated += 1
            updated_entries.append(new_entry)
            LOGGER.info("[%d/%d] %s %s", index, total_entries, entry_id, message)

    if args.dry_run:
        LOGGER.info("Dry run complete: %d updated, %d skipped, %d failed", stats.updated, stats.skipped, stats.failed)
        return 0

    output_path = args.output or input_path
    try:
        bib.write_bibtex(updated_entries, output_path, comments=source.comments)
    except Exception as exc:  # pylint: disable=broad-exception-caught
        LOGGER.error("Failed to write %s: %s", output_path, exc)
        return 1

    LOGGER.info(
        "Finished updating %s -> %s: %d updated, %d skipped, %d failed",
        input_path,
        output_path,
        stats.updated,
        stats.skipped,
        stats.failed,
    )

    return 0


if __name__ == "__main__":
    sys.exit(main())
