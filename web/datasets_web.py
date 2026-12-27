"""Which datasets a visitor may open: the shared example and their own searches."""

import re
from pathlib import Path

from sourcing_intel_cli.datasets import dataset_label, discover_databases
from sourcing_intel_cli.ingest import DEMO_DB

EXAMPLE_KEY = "example"
SESSIONS_DIR = Path("sessions")
_SESSION_ID = re.compile(r"[0-9a-f]{12}")


def session_db_dir(session_id: str) -> Path | None:
	"""Folder holding a session's search databases (not created here).

	:param session_id: visitor's session id
	:type session_id: str
	:return: the folder, or ``None`` if the id is not a well-formed session id
	:rtype: Path | None
	"""
	if not _SESSION_ID.fullmatch(session_id):
		return None
	return SESSIONS_DIR / session_id / "db"


def list_datasets(session_id: str) -> dict[str, Path]:
	"""Datasets the visitor can open, in selector order.

	``"example"`` (the shared example, when it exists) comes first, then this
	session's own searches (most recent first). A search named "example" is
	listed as ``"example (your search)"``.

	:param session_id: visitor's session id
	:type session_id: str
	:return: key shown in the selector -> database path
	:rtype: dict[str, Path]
	"""
	datasets: dict[str, Path] = {}
	if DEMO_DB.exists():
		datasets[EXAMPLE_KEY] = DEMO_DB
	folder = session_db_dir(session_id)
	if folder is not None and folder.is_dir():
		for path in discover_databases(folder):
			key = dataset_label(path)
			if key in datasets:
				key = f"{key} (your search)"
			datasets[key] = path
	return datasets


def resolve_dataset(session_id: str, key: str) -> Path | None:
	"""Database for a dataset key, only if it belongs to this visitor.

	The key is only ever looked up among the listed datasets, never joined to
	a path, so no key can point outside the session's folder.

	:param session_id: visitor's session id
	:type session_id: str
	:param key: key from the selector
	:type key: str
	:return: the database path, or ``None`` if the key is unknown
	:rtype: Path | None
	"""
	return list_datasets(session_id).get(key)
