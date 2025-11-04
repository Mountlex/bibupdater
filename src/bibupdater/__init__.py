"""Public package interface for :mod:`bibupdater`."""

from .bib import BibSource, load_bibtex, write_bibtex
from .cli import BibUpdater, main
from .dblp import DblpMatch, fetch_bibtex, search

__all__ = [
	"__version__",
	"BibSource",
	"BibUpdater",
	"DblpMatch",
	"fetch_bibtex",
	"load_bibtex",
	"main",
	"search",
	"write_bibtex",
]

__version__ = "0.1.0"
