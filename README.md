# bibupdater

`bibupdater` keeps a BibTeX library in sync with the latest condensed metadata available from [DBLP](https://dblp.org/). It preserves the compact citation format used by DBLP while back-filling missing URL and DOI information and annotating skipped entries so you can review results quickly.

## Features

- Fetches condensed BibTeX from DBLP and adds missing URL/DOI fields from the full record.
- Detects when both journal and conference versions exist and lets you decide which to keep.
- Skips preprint-only matches (arXiv/CoRR) to avoid downgrading polished publications.
- Adds `@comment` markers that explain why an entry was skipped or limited.
- Works in interactive and non-interactive environments, defaulting to the safest behaviour when prompting is impossible.

## Installation

`bibupdater` targets Python 3.9+. Install from source during development:

```bash
python -m venv .venv
source .venv/bin/activate
pip install -e .
```

Once published, install from PyPI with `pip install bibupdater` (or use the source command above until then).

## Quick Start

```bash
bibupdater path/to/library.bib --output path/to/updated.bib
```

Use the module entry-point if you prefer:

```bash
python -m bibupdater path/to/library.bib --output path/to/updated.bib
```

If you omit `--output`, the input file is overwritten in place. Run with `--dry-run` to check matches without writing changes.

## Command-Line Options

| Flag | Description |
| ---- | ----------- |
| `--output PATH` | Write the updated BibTeX to `PATH`; defaults to the source file. |
| `--dry-run` | Fetch and report matches without touching the filesystem. |
| `--limit N` | Process at most `N` entries (useful for spot checks). |
| `--min-score FLOAT` | Reject matches below the provided similarity threshold (default `0.8`). |
| `--throttle SECONDS` | Sleep between DBLP requests to respect local rate limits. |
| `--interactive` | Prompt before each update to review and approve changes. |
| `--verbose` | Emit debug-level logging for troubleshooting. |

### Interactive Decisions

When both conference and journal editions are available, `bibupdater` asks which one to keep. The tool infers your preference from the existing entry when possible and only prompts when it is unsure. In non-interactive shells (e.g. CI) it automatically retains the conference version so runs never block.

### Interactive Mode

Pass `--interactive` to review each proposed update before applying it. The tool displays a side-by-side diff of the current and updated BibTeX entries, then prompts:

- **Y** (or Enter): accept the update
- **N**: keep the original entry
- **Q**: quit and preserve all remaining entries unchanged

This mode is helpful when you want fine-grained control over which updates to apply.

### Status Comments

The writer preserves any existing comments and inserts `@comment{bibupdater: ...}` rows immediately before an entry when it skips or limits processing. This makes it easy to grep for unresolved work.

## Development

Set up a development environment:

```bash
python -m venv .venv
source .venv/bin/activate
pip install -e .[dev]
```

Run the CLI against the provided sample data:

```bash
PYTHONPATH=src python -m bibupdater.cli test.bib --output out.bib
```

### Testing

Add tests using `pytest` (recommended). Once the `dev` extra is installed, run `pytest` from the project root.

### Releasing

1. Bump the version in `pyproject.toml` and `src/bibupdater/__init__.py`.
2. Build the distribution:

    ```bash
    python -m build
    ```

3. Upload to PyPI:

    ```bash
    python -m twine upload dist/*
    ```

The package metadata (classifiers, URLs, license) is configured in `pyproject.toml` so it is ready for publishing once you have credentials.
