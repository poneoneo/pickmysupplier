"""Per-search dataset naming and discovery.

Each live/demo scrape gets its own SQLite database, named after its search
keywords, so results from different searches never accumulate into the
same table (a shared `sourcing_intel.sqlite` used to mix e.g. a "thinkpad"
search with an earlier "wireless earbuds" one). `slugify` derives the
shared name used for both the scraped-pages folder and the database file;
`discover_databases`/`dataset_label` back the dataset picker in `app.py`.
"""

from __future__ import annotations

import re
import shutil
import time
from collections.abc import Collection
from pathlib import Path

DB_PREFIX = "sourcing_intel"
# Separates a search's slug from a dataset suffix (e.g. the mode of a retry):
# `slugify` never keeps a ".", so a suffix can never be confused with keywords.
DATASET_SUFFIX_SEP = "."


_UNSAFE_SLUG_CHARS = re.compile(r"[^\w-]+")
SLUG_MAX_LENGTH = 80


def slugify(keywords: str) -> str:
	"""Turn free-text search keywords into a filesystem-safe slug.

	Shared by the scraped-pages folder and the per-search database file
	name, so a given search's raw HTML and its database stay obviously
	paired (both derived from e.g. "wireless earbuds" -> "wireless_earbuds").
	Always a single, harmless path component: everything but letters,
	digits, "_" and "-" becomes "_" — the Scraper page deletes this folder
	before a new attempt, and keywords like "../../.." used to make it
	point at the app folder itself.

	:param keywords: The raw search keywords typed by the user.
	:type keywords: str
	:return: A non-empty slug of at most `SLUG_MAX_LENGTH` characters
		("search" if nothing usable is left).
	:rtype: str
	"""
	slug = _UNSAFE_SLUG_CHARS.sub("_", keywords.strip()).strip("_")[:SLUG_MAX_LENGTH].strip("_")
	return slug or "search"


def safe_child(base: Path, name: str) -> Path:
	"""Resolve `base / name`, refusing anything but a direct child of `base`.

	Defence in depth before deleting or writing a folder named from user
	input (on top of `slugify`).

	:param base: The parent folder.
	:type base: Path
	:param name: The child's name.
	:type name: str
	:raises ValueError: If `base / name` doesn't resolve to a direct child
		of `base` (e.g. "..", "a/b", "").
	:return: The resolved child path.
	:rtype: Path
	"""
	resolved_base = Path(base).resolve()
	target = (resolved_base / name).resolve()
	if not name or target.parent != resolved_base:
		raise ValueError(f"{name!r} is not a direct child of {resolved_base}")
	return target


def discover_databases(root: Path = Path(".")) -> list[Path]:
	"""List every per-search SQLite database under `root`.

	Also returns the legacy single `sourcing_intel.sqlite` (from before
	per-search databases existed — may hold a mix of several old searches)
	if it's still around; `dataset_label` marks it as such.

	:param root: Directory to search in — the project root by default.
	:return: Database paths, most recently modified first.
	"""
	candidates = list(root.glob(f"{DB_PREFIX}_*.sqlite"))
	legacy = root / f"{DB_PREFIX}.sqlite"
	if legacy.exists():
		candidates.append(legacy)
	return sorted(candidates, key=lambda p: p.stat().st_mtime, reverse=True)


def dataset_label(db_path: Path) -> str:
	"""Human-readable label for a database file, for the dataset selector.

	:param db_path: A database path as returned by `discover_databases`.
	:return: The search keywords it was created for (e.g. "wireless earbuds",
		or "wireless earbuds (results page)" for a database with a suffix),
		or a legacy marker for the pre-per-search `sourcing_intel.sqlite`.
	"""
	stem = db_path.stem
	if stem == DB_PREFIX:
		return f"{DB_PREFIX} (ancien, recherches mélangées)"
	name = stem.removeprefix(f"{DB_PREFIX}_")
	base, sep, suffix = name.partition(DATASET_SUFFIX_SEP)
	label = base.replace("_", " ")
	return f"{label} ({suffix.replace('_', ' ')})" if sep and suffix else label


def cleanup_stale_sessions(
	root: Path = Path("sessions"),
	max_age_hours: int = 48,
	keep: Collection[str] = (),
) -> None:
	"""Delete session directories whose newest file is older than max_age_hours.

	Best-effort disk housekeeping for the per-session storage a live scrape
	creates (see `web/jobs.py`) — without this, `sessions/` would
	grow forever on the shared hosting disk, since nothing else ever removes
	a visitor's directory after they leave. Runs on a shared, actively-written
	disk (other visitors may be scraping concurrently), so every filesystem
	call here tolerates `OSError`: a file can vanish between being listed by
	`rglob` and being `stat`'d a moment later (a finished scrape's own
	SQLite `-wal`/`-shm` churn, e.g.), and `shutil.rmtree` can hit a
	permission error or a partially-removed tree. None of that should ever
	propagate — the web app's lifespan purge loop (`web/main.py::_purge_loop`)
	calls it in the background every hour, passing the sessions with a
	search still running as `keep`; the loop logs a failure and retries at
	the next pass, but an exception here would still skip that whole pass.

	:param root: Directory containing one subdirectory per session.
	:type root: Path
	:param max_age_hours: A session directory is deleted once its most
		recently modified file is older than this, in hours.
	:type max_age_hours: int
	:param keep: Session directory names never deleted (e.g. sessions with a
		scrape still running, whose files may not have changed for a while).
	:type keep: Collection[str]
	:return: None
	:rtype: None
	"""
	if not root.exists():
		return
	cutoff = time.time() - max_age_hours * 3600
	for session_dir in root.iterdir():
		if not session_dir.is_dir() or session_dir.name in keep:
			continue
		mtimes = []
		for p in session_dir.rglob("*"):
			try:
				if not p.is_file():
					continue
				mtimes.append(p.stat().st_mtime)
			except OSError:
				# Vanished between rglob() listing it and stat() here —
				# is_file() also calls stat() internally, so it must be
				# inside the same guard — skip this one file rather than
				# crashing the whole cleanup pass.
				continue
		try:
			newest_mtime = max(mtimes) if mtimes else session_dir.stat().st_mtime
		except OSError:
			# Even the directory itself is no longer stat-able (e.g. removed
			# by a concurrent cleanup pass) — treat it as "just modified" so
			# it's simply skipped this round instead of raising.
			newest_mtime = time.time()
		if newest_mtime < cutoff:
			shutil.rmtree(session_dir, ignore_errors=True)
