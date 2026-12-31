"""Stockage SQLite anonyme des visites, étapes de fonctionnalités et incidents."""

import sqlite3
import threading
import time
from collections.abc import Callable
from pathlib import Path

ANALYTICS_RETENTION_DAYS = 90

_SCHEMA = """
CREATE TABLE IF NOT EXISTS visits (
	id TEXT PRIMARY KEY,
	started REAL,
	last_seen REAL,
	landing TEXT,
	referrer TEXT,
	device TEXT,
	visible_ms INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS page_views (
	visit_id TEXT,
	path TEXT,
	at REAL,
	visible_ms INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS feature_events (
	visit_id TEXT,
	feature TEXT,
	step TEXT,
	at REAL,
	ms INTEGER
);
CREATE TABLE IF NOT EXISTS incidents (
	at REAL,
	kind TEXT,
	severity TEXT,
	target TEXT,
	message TEXT,
	fingerprint TEXT
);
CREATE INDEX IF NOT EXISTS idx_visits_last_seen ON visits(last_seen);
CREATE INDEX IF NOT EXISTS idx_visits_started ON visits(started);
CREATE INDEX IF NOT EXISTS idx_page_views_at ON page_views(at);
CREATE INDEX IF NOT EXISTS idx_page_views_visit ON page_views(visit_id, path);
CREATE INDEX IF NOT EXISTS idx_feature_events_at ON feature_events(at);
CREATE INDEX IF NOT EXISTS idx_incidents_at ON incidents(at);
"""


class AnalyticsStore:
	"""Magasin SQLite thread-safe ; le dossier et le schéma sont créés au premier usage."""

	def __init__(self, path: Path, clock: Callable[[], float] = time.time) -> None:
		"""
		:param path: chemin du fichier SQLite
		:type path: Path
		:param clock: source de temps (secondes Unix), injectable pour les tests
		:type clock: Callable[[], float]
		"""
		self._path = Path(path)
		self._clock = clock
		self._lock = threading.Lock()
		self._conn: sqlite3.Connection | None = None

	def _open(self) -> sqlite3.Connection:
		"""Ouvre la connexion et crée le schéma si besoin (appelé sous verrou).

		:return: connexion d'écriture partagée
		:rtype: sqlite3.Connection
		"""
		if self._conn is None:
			self._path.parent.mkdir(parents=True, exist_ok=True)
			conn = sqlite3.connect(self._path, check_same_thread=False)
			try:
				conn.execute("PRAGMA journal_mode=WAL")
				conn.executescript(_SCHEMA)
				conn.commit()
			except Exception:
				conn.close()
				raise
			self._conn = conn
		return self._conn

	def _write(self, sql: str, args: tuple = ()) -> int:
		"""Exécute une écriture et la valide.

		:param sql: requête SQL
		:type sql: str
		:param args: paramètres
		:type args: tuple
		:return: nombre de lignes touchées
		:rtype: int
		"""
		with self._lock:
			conn = self._open()
			try:
				cur = conn.execute(sql, args)
				conn.commit()
			except Exception:
				conn.rollback()
				raise
			return cur.rowcount

	def start_visit(self, visit_id: str, landing: str, referrer: str, device: str) -> bool:
		"""Enregistre une visite ; atomique (INSERT OR IGNORE).

		:param visit_id: identifiant anonyme de visite
		:type visit_id: str
		:param landing: page d'arrivée
		:type landing: str
		:param referrer: origine (jamais l'URL complète)
		:type referrer: str
		:param device: type d'appareil
		:type device: str
		:return: True si la visite est nouvelle
		:rtype: bool
		"""
		now = self._clock()
		return (
			self._write(
				"INSERT OR IGNORE INTO visits (id, started, last_seen, landing, referrer, device, visible_ms) "
				"VALUES (?, ?, ?, ?, ?, ?, 0)",
				(visit_id, now, now, landing, referrer, device),
			)
			== 1
		)

	def visit_exists(self, visit_id: str) -> bool:
		"""Vrai si la visite a déjà une ligne dans ``visits``.

		:param visit_id: identifiant de visite
		:type visit_id: str
		:return: vrai si la visite est connue
		:rtype: bool
		"""
		with self._lock:
			conn = self._open()
			return conn.execute("SELECT 1 FROM visits WHERE id = ?", (visit_id,)).fetchone() is not None

	def page_view(self, visit_id: str, path: str) -> None:
		"""Enregistre une page vue et met à jour `last_seen`.

		:param visit_id: identifiant de visite
		:type visit_id: str
		:param path: chemin de la page
		:type path: str
		"""
		now = self._clock()
		with self._lock:
			conn = self._open()
			try:
				conn.execute(
					"INSERT INTO page_views (visit_id, path, at, visible_ms) VALUES (?, ?, ?, 0)",
					(visit_id, path, now),
				)
				conn.execute("UPDATE visits SET last_seen = ? WHERE id = ?", (now, visit_id))
				conn.commit()
			except Exception:
				conn.rollback()
				raise

	def visible_time(self, visit_id: str, path: str, ms: int) -> None:
		"""Ajoute du temps visible au total de la visite et à sa page la plus récente.

		:param visit_id: identifiant de visite
		:type visit_id: str
		:param path: chemin de la page
		:type path: str
		:param ms: durée visible en millisecondes
		:type ms: int
		"""
		now = self._clock()
		with self._lock:
			conn = self._open()
			try:
				conn.execute(
					"UPDATE visits SET visible_ms = visible_ms + ?, last_seen = ? WHERE id = ?",
					(ms, now, visit_id),
				)
				conn.execute(
					"UPDATE page_views SET visible_ms = visible_ms + ? WHERE rowid = "
					"(SELECT MAX(rowid) FROM page_views WHERE visit_id = ? AND path = ?)",
					(ms, visit_id, path),
				)
				conn.commit()
			except Exception:
				conn.rollback()
				raise

	def feature_step(self, visit_id: str | None, feature: str, step: str, ms: int | None = None) -> None:
		"""Enregistre une étape de fonctionnalité.

		:param visit_id: identifiant de visite, None si non rattachée
		:type visit_id: str | None
		:param feature: fonctionnalité
		:type feature: str
		:param step: étape
		:type step: str
		:param ms: durée optionnelle en millisecondes
		:type ms: int | None
		"""
		self._write(
			"INSERT INTO feature_events (visit_id, feature, step, at, ms) VALUES (?, ?, ?, ?, ?)",
			(visit_id, feature, step, self._clock(), ms),
		)

	def incident(self, kind: str, severity: str, target: str, message: str) -> str:
		"""Enregistre un incident.

		:param kind: type d'incident
		:type kind: str
		:param severity: gravité (info, warning, error)
		:type severity: str
		:param target: cible concernée
		:type target: str
		:param message: message court
		:type message: str
		:return: l'empreinte `kind:target`
		:rtype: str
		"""
		fingerprint = f"{kind}:{target}"
		self._write(
			"INSERT INTO incidents (at, kind, severity, target, message, fingerprint) VALUES (?, ?, ?, ?, ?, ?)",
			(self._clock(), kind, severity, target, message, fingerprint),
		)
		return fingerprint

	def purge(self, older_than_days: int = ANALYTICS_RETENTION_DAYS) -> int:
		"""Supprime les lignes plus anciennes que la durée de rétention.

		:param older_than_days: âge maximal en jours
		:type older_than_days: int
		:return: nombre de lignes supprimées
		:rtype: int
		"""
		cutoff = self._clock() - older_than_days * 86400
		deleted = 0
		with self._lock:
			conn = self._open()
			try:
				for table, column in (
					("visits", "last_seen"),
					("page_views", "at"),
					("feature_events", "at"),
					("incidents", "at"),
				):
					deleted += conn.execute(f"DELETE FROM {table} WHERE {column} < ?", (cutoff,)).rowcount
				conn.commit()
			except Exception:
				conn.rollback()
				raise
		return deleted

	def connect(self) -> sqlite3.Connection:
		"""Ouvre une nouvelle connexion de lecture ; l'appelant la ferme.

		:return: connexion SQLite
		:rtype: sqlite3.Connection
		"""
		with self._lock:
			self._open()
		return sqlite3.connect(self._path)

	def close(self) -> None:
		"""Ferme la connexion d'écriture partagée."""
		with self._lock:
			if self._conn is not None:
				self._conn.close()
				self._conn = None
