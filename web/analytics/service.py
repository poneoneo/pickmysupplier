"""Service d'analyse : relie le magasin SQLite et le notifieur ntfy.

Aucune méthode publique de :class:`Analytics` ne lève d'exception : une base
indisponible ou un notifieur en panne ne doivent jamais gêner le site. Les
erreurs sont journalisées (type d'exception seulement) au plus une fois par
minute et par méthode.
"""

import re
import sqlite3
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from pathlib import Path

from fastapi import Request
from loguru import logger

from web.analytics.events import MAX_VISIT_MS, Beacon
from web.analytics.notify import Notifier
from web.analytics.store import ANALYTICS_RETENTION_DAYS, AnalyticsStore

DB_PATH = Path("analytics") / "analytics.sqlite"
VISIT_HEADER = "X-Visit-Id"
MAX_INCIDENT_TEXT = 200
MAX_TRACKED_VISITS = 10_000
MAX_THROTTLED_FINGERPRINTS = 500
ERROR_LOG_INTERVAL_SECONDS = 60
THROTTLE_INTERVAL_SECONDS = 60
# Incidents qu'un client peut provoquer à volonté : au plus une ligne par empreinte et par minute.
THROTTLED_KINDS = frozenset({"rate_limited", "server_error"})

_VISIT_ID = re.compile(r"[0-9a-f]{32}")


def visit_id_of(request: Request) -> str | None:
	"""Identifiant de visite porté par l'en-tête ``X-Visit-Id`` (requêtes HTMX).

	:param request: requête en cours
	:type request: Request
	:return: l'identifiant (32 caractères hexadécimaux minuscules), sinon ``None``
	:rtype: str | None
	"""
	value = request.headers.get(VISIT_HEADER)
	if isinstance(value, str) and _VISIT_ID.fullmatch(value):
		return value
	return None


def _short(text: str) -> str:
	"""Tronque un texte d'incident à ``MAX_INCIDENT_TEXT`` caractères.

	:param text: texte brut
	:type text: str
	:return: texte tronqué
	:rtype: str
	"""
	return str(text)[:MAX_INCIDENT_TEXT]


class Analytics:
	"""Enregistre visites, étapes et incidents, et prévient par ntfy."""

	def __init__(
		self, store: AnalyticsStore, notifier: Notifier, *, clock: Callable[[], float] = time.monotonic
	) -> None:
		"""
		:param store: magasin SQLite
		:type store: AnalyticsStore
		:param notifier: notifieur ntfy
		:type notifier: Notifier
		:param clock: horloge en secondes (limitation des journaux et des lignes d'incidents répétés)
		:type clock: Callable[[], float]
		"""
		self._store = store
		self._notifier = notifier
		self._clock = clock
		self._lock = threading.Lock()
		self._visible: OrderedDict[str, int] = OrderedDict()
		self._throttled: dict[str, float] = {}
		self._logged: dict[str, float] = {}

	@classmethod
	def from_env(cls) -> "Analytics":
		"""Construit le service : base ``analytics/analytics.sqlite`` relative au dossier courant.

		Rien n'est écrit sur le disque avant le premier enregistrement.

		:return: le service configuré
		:rtype: Analytics
		"""
		return cls(AnalyticsStore(DB_PATH), Notifier.from_env())

	def _failed(self, method: str, error: BaseException) -> None:
		"""Journalise une erreur, au plus une fois par minute et par méthode.

		:param method: nom de la méthode en échec
		:type method: str
		:param error: exception attrapée (seul son type est journalisé)
		:type error: BaseException
		:return: None
		:rtype: None
		"""
		try:
			now = self._clock()
			with self._lock:
				last = self._logged.get(method)
				if last is not None and now - last < ERROR_LOG_INTERVAL_SECONDS:
					return
				self._logged[method] = now
			logger.warning("Analytics {} failed: {}", method, type(error).__name__)
		except Exception:  # noqa: BLE001
			pass

	def _visible_allowance(self, visit_id: str, ms: int) -> int:
		"""Part de ``ms`` encore acceptable sous le plafond ``MAX_VISIT_MS`` de la visite.

		Le total courant est gardé en mémoire (LRU de ``MAX_TRACKED_VISITS`` visites).

		:param visit_id: identifiant de visite
		:type visit_id: str
		:param ms: durée annoncée en millisecondes
		:type ms: int
		:return: durée à enregistrer (0 si le plafond est atteint)
		:rtype: int
		"""
		with self._lock:
			total = self._visible.pop(visit_id, 0)
			allowed = max(0, min(ms, MAX_VISIT_MS - total))
			self._visible[visit_id] = total + allowed
			while len(self._visible) > MAX_TRACKED_VISITS:
				self._visible.popitem(last=False)
		return allowed

	def handle_beacon(self, beacon: Beacon) -> None:
		"""Enregistre un lot d'événements validé ; notifie une visite nouvelle.

		``view``, ``beat`` et ``step`` d'une visite sans ligne ``visits`` (pas de
		``start`` reçu, ou visite purgée) sont ignorés : aucune ligne orpheline.

		:param beacon: lot validé par ``parse_beacon``
		:type beacon: Beacon
		:return: None
		:rtype: None
		"""
		try:
			visit_id = beacon.visit_id
			known: bool | None = None
			for event in beacon.events:
				kind = event["t"]
				if kind == "start":
					if self._store.start_visit(visit_id, event["path"], event["ref"], event["dev"]):
						self._notifier.visit(event["path"], event["dev"], event["ref"])
					known = True
					continue
				if known is None:
					known = self._store.visit_exists(visit_id)
				if not known:
					continue
				if kind == "view":
					self._store.page_view(visit_id, event["path"])
				elif kind == "beat":
					ms = self._visible_allowance(visit_id, event["ms"])
					if ms:
						self._store.visible_time(visit_id, event["path"], ms)
				elif kind == "step":
					self._store.feature_step(visit_id, event["f"], event["s"])
		except Exception as error:  # noqa: BLE001
			self._failed("handle_beacon", error)

	def server_step(self, visit_id: str | None, feature: str, step: str) -> None:
		"""Enregistre une étape observée par le serveur, seulement pour une visite valide et connue.

		Sans identifiant valide (visiteur qui a refusé la mesure : Do Not Track, Global
		Privacy Control, navigateur exclu), ou si la visite n'a pas de ligne ``visits``,
		rien n'est stocké.

		:param visit_id: identifiant de visite (``X-Visit-Id``), ou ``None``
		:type visit_id: str | None
		:param feature: fonctionnalité
		:type feature: str
		:param step: étape
		:type step: str
		:return: None
		:rtype: None
		"""
		try:
			if not (isinstance(visit_id, str) and _VISIT_ID.fullmatch(visit_id)):
				return
			if not self._store.visit_exists(visit_id):
				return
			self._store.feature_step(visit_id, feature, step)
		except Exception as error:  # noqa: BLE001
			self._failed("server_step", error)

	def _stored_recently(self, fingerprint: str) -> bool:
		"""Vrai si une ligne de cette empreinte a été écrite il y a moins d'une minute.

		Sinon, retient l'instant présent pour cette empreinte (dictionnaire borné).

		:param fingerprint: empreinte ``kind:target``
		:type fingerprint: str
		:return: vrai s'il faut ignorer cette occurrence
		:rtype: bool
		"""
		now = self._clock()
		with self._lock:
			last = self._throttled.get(fingerprint)
			if last is not None and now - last < THROTTLE_INTERVAL_SECONDS:
				return True
			self._throttled.pop(fingerprint, None)
			if len(self._throttled) >= MAX_THROTTLED_FINGERPRINTS:
				for old in [k for k, t in self._throttled.items() if now - t >= THROTTLE_INTERVAL_SECONDS]:
					del self._throttled[old]
				while len(self._throttled) >= MAX_THROTTLED_FINGERPRINTS:
					del self._throttled[next(iter(self._throttled))]
			self._throttled[fingerprint] = now
		return False

	def incident(self, kind: str, severity: str, target: str, message: str) -> None:
		"""Enregistre un incident et le transmet au notifieur (qui filtre la gravité).

		``rate_limited`` et ``server_error`` : au plus une ligne par empreinte et par
		minute ; le notifieur reçoit quand même chaque occurrence (il dédoublonne sur
		15 minutes et compte les répétitions).

		:param kind: type d'incident
		:type kind: str
		:param severity: ``error``, ``warning`` ou ``info``
		:type severity: str
		:param target: page ou fonctionnalité concernée
		:type target: str
		:param message: message court, sans donnée personnelle
		:type message: str
		:return: None
		:rtype: None
		"""
		try:
			kind, target, message = _short(kind), _short(target), _short(message)
			if not (kind in THROTTLED_KINDS and self._stored_recently(f"{kind}:{target}")):
				self._store.incident(kind, severity, target, message)
		except Exception as error:  # noqa: BLE001
			self._failed("incident", error)
		try:
			self._notifier.incident(kind, severity, target, message)
		except Exception as error:  # noqa: BLE001
			self._failed("incident_notify", error)

	def hourly(self) -> None:
		"""Passe horaire : efface ce qui a plus de 90 jours, puis envoie le résumé des visites.

		:return: None
		:rtype: None
		"""
		try:
			self._store.purge(ANALYTICS_RETENTION_DAYS)
		except Exception as error:  # noqa: BLE001
			self._failed("hourly", error)
		try:
			self._notifier.flush_digest()
		except Exception as error:  # noqa: BLE001
			self._failed("flush_digest", error)

	def connect_readonly(self) -> sqlite3.Connection | None:
		"""Nouvelle connexion de lecture seule (``PRAGMA query_only``) pour la page admin ; l'appelant la ferme.

		:return: la connexion, ou ``None`` si la base est illisible (erreur journalisée)
		:rtype: sqlite3.Connection | None
		"""
		conn = None
		try:
			conn = self._store.connect()
			conn.execute("PRAGMA query_only = ON")
			return conn
		except Exception as error:  # noqa: BLE001
			if conn is not None:
				conn.close()
			self._failed("connect_readonly", error)
			return None

	def close(self) -> None:
		"""Ferme la connexion d'écriture du magasin (rouverte au besoin).

		:return: None
		:rtype: None
		"""
		try:
			self._store.close()
		except Exception as error:  # noqa: BLE001
			self._failed("close", error)


_analytics: Analytics | None = None
_singleton_lock = threading.Lock()


def get_analytics() -> Analytics:
	"""Service partagé, créé par :meth:`Analytics.from_env` au premier appel.

	:return: le service
	:rtype: Analytics
	"""
	global _analytics
	with _singleton_lock:
		if _analytics is None:
			_analytics = Analytics.from_env()
		return _analytics


def set_analytics(analytics: Analytics | None) -> None:
	"""Remplace le service partagé (tests) ; ``None`` le recréera au prochain appel.

	:param analytics: nouveau service, ou ``None``
	:type analytics: Analytics | None
	:return: None
	:rtype: None
	"""
	global _analytics
	with _singleton_lock:
		_analytics = analytics
