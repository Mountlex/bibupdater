"""Helpers for interacting with the DBLP API."""

from __future__ import annotations

import difflib
import logging
import re
import time
import urllib.parse
from dataclasses import dataclass
from typing import Iterable, List, Optional

import requests
import bibtexparser
from bibtexparser.bparser import BibTexParser
from bibtexparser.bwriter import BibTexWriter

LOGGER = logging.getLogger(__name__)

_API_URL = "https://dblp.org/search/publ/api"
_BIBTEX_URL_TEMPLATE = "https://dblp.org/rec/{key}.bib?param=0"
_BIBTEX_FULL_URL_TEMPLATE = "https://dblp.org/rec/{key}.bib?param=1"
_BIBTEX_HEADERS = {"Accept": "application/x-bibtex"}
_REQUEST_TIMEOUT = 15

_AUTHOR_SPLIT_RE = re.compile(r"\s+and\s+", flags=re.IGNORECASE)
_LATEX_COMMAND_RE = re.compile(r"\\[a-zA-Z]+|\\.", flags=re.UNICODE)


@dataclass
class DblpMatch:
    """Represents a single DBLP hit."""

    key: str
    title: str
    authors: List[str]
    year: Optional[str]
    url: Optional[str]
    score: float
    entry_type: str
    venue: Optional[str]


def _normalize(text: str) -> str:
    cleaned = re.sub(r"[^a-z0-9]+", " ", text.lower())
    return " ".join(cleaned.split())


def _strip_latex(value: Optional[str]) -> Optional[str]:
    if not value:
        return value

    text = value
    text = _LATEX_COMMAND_RE.sub("", text)
    text = text.replace("{", "").replace("}", "")
    text = text.replace("~", " ")
    text = text.replace("'", "")
    return " ".join(text.split())


def _title_score(candidate: str, expected: str) -> float:
    return difflib.SequenceMatcher(None, _normalize(candidate), _normalize(expected)).ratio()


def _classify_key(key: str, venue: Optional[str]) -> str:
    venue_lower = (venue or "").lower()
    if key.startswith("journals/corr/") or "arxiv" in venue_lower or "corr" in venue_lower:
        return "preprint"
    if key.startswith("books/") or key.startswith("reference/"):
        return "book"
    if key.startswith("journals/"):
        return "journal"
    if key.startswith("conf/") or "/conf/" in key:
        return "conference"
    if key.startswith("series/"):
        return "series"
    return "other"


def search(
    title: str,
    author_field: Optional[str],
    *,
    year: Optional[str] = None,
    max_results: int = 5,
    session: Optional[requests.Session] = None,
) -> List[DblpMatch]:
    """Search DBLP for the given title and author list."""

    if not title:
        raise ValueError("Title is required to perform a DBLP search")

    stripped_title = _strip_latex(title) or title
    query_parts: List[str] = [stripped_title]
    first_author_raw: Optional[str] = None
    first_author_norm: Optional[str] = None
    if author_field:
        stripped_author_field = _strip_latex(author_field) or author_field
        raw_authors = _AUTHOR_SPLIT_RE.split(stripped_author_field)
        for raw in raw_authors:
            raw = raw.strip()
            if not raw:
                continue
            if first_author_raw is None:
                first_author_raw = raw
                first_author_norm = _normalize(raw)
        if first_author_raw:
            query_parts.append(first_author_raw)

    query = " ".join(query_parts)
    encoded_query = urllib.parse.quote_plus(query)
    url = f"{_API_URL}?q={encoded_query}&format=json&h={max_results}"
    LOGGER.debug("Searching DBLP with URL %s", url)

    session = session or requests.Session()

    try:
        response = session.get(url, timeout=_REQUEST_TIMEOUT)
        response.raise_for_status()
    except requests.RequestException as exc:
        raise RuntimeError(f"DBLP search failed: {exc}") from exc

    try:
        payload = response.json()
    except ValueError as exc:
        raise RuntimeError("DBLP returned invalid JSON") from exc

    hits = payload.get("result", {}).get("hits", {}).get("hit", [])
    if isinstance(hits, dict):  # DBLP returns object if single hit
        hits = [hits]

    matches: List[DblpMatch] = []
    for hit in hits:
        info = hit.get("info", {})
        key = info.get("key")
        hit_title = info.get("title")
        if not key or not hit_title:
            continue

        hit_authors: List[str] = []
        authors = info.get("authors", {})
        if isinstance(authors, dict):
            author_entries: Iterable = authors.get("author", [])
            if isinstance(author_entries, dict):
                author_entries = [author_entries]
            for author_data in author_entries:
                if isinstance(author_data, dict):
                    author_value = author_data.get("text") or author_data.get("value")
                    if author_value:
                        hit_authors.append(author_value)
        year = info.get("year")
        url_value = info.get("url")

        score = _title_score(hit_title, stripped_title or title)
        if first_author_norm:
            hit_author_norms = [_normalize(a) for a in hit_authors]
            if hit_author_norms:
                if any(first_author_norm in candidate for candidate in hit_author_norms):
                    score = min(1.0, score + 0.15)
                else:
                    score = max(0.0, score - 0.2)

        if year and info.get("year") and year.strip() == str(info.get("year")).strip():
            score = min(1.0, score + 0.1)

        venue = (
            info.get("venue")
            or info.get("journal")
            or info.get("booktitle")
            or info.get("series")
        )

        matches.append(
            DblpMatch(
                key=key,
                title=hit_title,
                authors=hit_authors,
                year=year,
                url=url_value,
                score=min(score, 1.0),
                entry_type=_classify_key(key, venue),
                venue=venue,
            )
        )

    return sorted(matches, key=lambda m: m.score, reverse=True)


def fetch_bibtex(key: str, *, session: Optional[requests.Session] = None, throttle_seconds: float = 0.0) -> str:
    """Download the condensed BibTeX entry for the provided DBLP key."""

    if not key:
        raise ValueError("DBLP key is required")

    url = _BIBTEX_URL_TEMPLATE.format(key=urllib.parse.quote(key, safe="/"))
    LOGGER.debug("Fetching BibTeX from %s", url)

    session = session or requests.Session()
    try:
        response = session.get(url, timeout=_REQUEST_TIMEOUT)
        response.raise_for_status()
    except requests.RequestException as exc:
        raise RuntimeError(f"Failed to fetch BibTeX for {key}: {exc}") from exc

    condensed_bib = response.text

    condensed_bib = _inject_full_metadata(condensed_bib, key, session)

    if throttle_seconds:
        time.sleep(throttle_seconds)

    return condensed_bib


def _inject_full_metadata(condensed_bib: str, key: str, session: requests.Session) -> str:
    """Augment condensed BibTeX with URL/DOI fields from the full record when missing."""

    try:
        condensed_parser = BibTexParser(common_strings=True)
        condensed_parser.ignore_nonstandard_types = False
        condensed_db = bibtexparser.loads(condensed_bib, parser=condensed_parser)
    except Exception as exc:  # pragma: no cover - defensive
        LOGGER.debug("Failed to parse condensed BibTeX for %s: %s", key, exc)
        return condensed_bib

    if not condensed_db.entries:
        return condensed_bib

    entry = condensed_db.entries[0]
    modified = False
    for meta_field in ("biburl", "bibsource", "timestamp"):
        if entry.pop(meta_field, None) is not None:
            modified = True

    needs_url = "url" not in entry or not entry["url"].strip()
    needs_doi = "doi" not in entry or not entry["doi"].strip()

    if needs_url or needs_doi:
        full_url = _BIBTEX_FULL_URL_TEMPLATE.format(key=urllib.parse.quote(key, safe="/"))
        LOGGER.debug("Fetching full BibTeX from %s", full_url)

        try:
            response = session.get(full_url, timeout=_REQUEST_TIMEOUT, headers=_BIBTEX_HEADERS)
            response.raise_for_status()
        except requests.RequestException as exc:
            LOGGER.debug("Failed to fetch full BibTeX for %s: %s", key, exc)
            return _render_bib(condensed_db) if modified else condensed_bib

        try:
            full_parser = BibTexParser(common_strings=True)
            full_parser.ignore_nonstandard_types = False
            full_db = bibtexparser.loads(response.text, parser=full_parser)
        except Exception as exc:  # pragma: no cover - defensive
            LOGGER.debug("Failed to parse full BibTeX for %s: %s", key, exc)
            return _render_bib(condensed_db) if modified else condensed_bib

        if full_db.entries:
            full_entry = full_db.entries[0]

            if needs_url:
                url_value = full_entry.get("url")
                if url_value:
                    entry["url"] = url_value
                    modified = True

            if needs_doi:
                doi_value = full_entry.get("doi")
                if doi_value:
                    entry["doi"] = doi_value
                    modified = True

    if not modified:
        return condensed_bib

    return _render_bib(condensed_db)


def _render_bib(database: bibtexparser.bibdatabase.BibDatabase) -> str:
    writer = BibTexWriter()
    writer.order_entries_by = None
    writer.indent = "    "
    writer.comma_first = False

    try:
        return writer.write(database)
    except Exception as exc:  # pragma: no cover - defensive
        LOGGER.debug("Failed to render BibTeX: %s", exc)
        raise
