"""Requêtes en lecture seule du tableau de bord d'administration.

Toutes les fonctions prennent une connexion ``sqlite3`` (jamais d'écriture), une
période (clé de ``PERIODS``) et ``now`` (secondes Unix UTC). Les périodes sont
des fenêtres glissantes se terminant à ``now`` ; la période précédente a la même
durée et la précède immédiatement. Une base absente ou vide (tables manquantes)
donne des résultats vides ou nuls, jamais une exception.

Toute métrique liée aux visites joint ``visits`` : les lignes ``page_views`` /
``feature_events`` dont la visite est inconnue (premier battement perdu) sont ignorées.
"""

import functools
import os
import sqlite3
import statistics
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from loguru import logger

from web.analytics.events import FEATURES, SUCCESS_STEP

PERIODS: dict[str, int] = {"24h": 1, "7d": 7, "30d": 30, "90d": 90}
DEFAULT_TIMEZONE = "America/Toronto"
OPEN_WINDOW_S = 24 * 3600

# Étapes latérales : hors de l'entonnoir ordonné, exposées par ``funnel_failures``.
FAILURE_STEPS: dict[str, tuple[str, ...]] = {
	"search": ("blocked", "retried"),
	"key": ("refused",),
}
# Échecs terminaux : une visite qui les atteint sans succès n'est pas un abandon (spec §5.1).
TERMINAL_FAILURES: dict[str, tuple[str, ...]] = {"search": ("blocked",)}
DEFAULT_PERIOD = "7d"
# Fonctionnalités qui sont une page entière : leur temps est le temps visible sur la page.
PAGE_FEATURES: dict[str, str] = {"search": "/search", "help": "/help"}
# Fonctionnalités sans durée (comptage seulement).
NO_DURATION_FEATURES = ("csv_export",)

_warned_zones: set[str] = set()


def admin_timezone() -> ZoneInfo:
	"""Fuseau du propriétaire : variable ``ADMIN_TIMEZONE``, sinon America/Toronto.

	Un fuseau invalide retombe sur le défaut avec un seul avertissement par valeur.

	:return: le fuseau horaire à utiliser pour les jours locaux
	:rtype: ZoneInfo
	"""
	name = os.environ.get("ADMIN_TIMEZONE", "").strip() or DEFAULT_TIMEZONE
	try:
		return ZoneInfo(name)
	except (ZoneInfoNotFoundError, ValueError, OSError):
		if name not in _warned_zones:
			_warned_zones.add(name)
			logger.warning("ADMIN_TIMEZONE invalide ({}), repli sur {}", name, DEFAULT_TIMEZONE)
		return ZoneInfo(DEFAULT_TIMEZONE)


def _safe(default: Callable[[], Any]) -> Callable:
	"""Décorateur : une base sans tables renvoie ``default()`` au lieu de lever.

	:param default: fabrique de la valeur vide
	:type default: Callable[[], Any]
	:return: le décorateur
	:rtype: Callable
	"""

	def decorate(func: Callable) -> Callable:
		@functools.wraps(func)
		def wrapper(*args: Any, **kwargs: Any) -> Any:
			try:
				return func(*args, **kwargs)
			except sqlite3.OperationalError as error:
				if "no such table" in str(error):
					return default()
				raise

		return wrapper

	return decorate


def normalize_period(period: str | None) -> str:
	"""Période valide : une clé inconnue retombe sur ``7d``.

	:param period: clé de ``PERIODS`` (ou n'importe quoi)
	:type period: str | None
	:return: une clé de ``PERIODS``
	:rtype: str
	"""
	return period if period in PERIODS else DEFAULT_PERIOD


def _window(period: str, now: float) -> tuple[float, float, float]:
	"""Bornes de la période et de la précédente (période inconnue = ``7d``).

	:param period: clé de ``PERIODS``
	:type period: str
	:param now: instant courant (secondes Unix)
	:type now: float
	:return: (début précédent, début courant, now)
	:rtype: tuple[float, float, float]
	"""
	length = PERIODS[normalize_period(period)] * 86400
	return now - 2 * length, now - length, now


def _event_count(
	conn: sqlite3.Connection,
	feature: str,
	step: str,
	start: float,
	end: float,
	*,
	closed_end: bool = True,
) -> int:
	"""Nombre de lignes d'une étape (visites existantes seulement) dans [start, end] (ou [start, end[).

	:param conn: connexion SQLite
	:type conn: sqlite3.Connection
	:param feature: fonctionnalité
	:type feature: str
	:param step: étape
	:type step: str
	:param start: début (inclus)
	:type start: float
	:param end: fin
	:type end: float
	:param closed_end: fin incluse
	:type closed_end: bool
	:return: nombre de lignes
	:rtype: int
	"""
	op = "<=" if closed_end else "<"
	return conn.execute(
		"SELECT COUNT(*) FROM feature_events e JOIN visits v ON v.id = e.visit_id "
		f"WHERE e.feature = ? AND e.step = ? AND e.at >= ? AND e.at {op} ?",
		(feature, step, start, end),
	).fetchone()[0]


def _status(conn: sqlite3.Connection, now: float) -> dict | None:
	"""Incident le plus grave et récent des dernières 24 h.

	:param conn: connexion SQLite
	:type conn: sqlite3.Connection
	:param now: instant courant
	:type now: float
	:return: l'incident ``error`` le plus récent, sinon ``warning``, sinon ``None``
	:rtype: dict | None
	"""
	for severity in ("error", "warning"):
		row = conn.execute(
			"SELECT kind, target, at, severity FROM incidents "
			"WHERE severity = ? AND at >= ? AND at <= ? ORDER BY at DESC, rowid DESC LIMIT 1",
			(severity, now - OPEN_WINDOW_S, now),
		).fetchone()
		if row:
			return {"kind": row[0], "target": row[1], "at": row[2], "severity": row[3]}
	return None


_OVERVIEW_KEYS = (
	"median_visit_ms",
	"searches_started",
	"searches_blocked",
	"questions_asked",
	"questions_unanswered",
)


def _overview_block(
	conn: sqlite3.Connection, start: float, end: float, *, closed_end: bool
) -> dict:
	"""Chiffres de la vue d'ensemble sur une fenêtre.

	:param conn: connexion SQLite
	:type conn: sqlite3.Connection
	:param start: début (inclus)
	:type start: float
	:param end: fin
	:type end: float
	:param closed_end: fin incluse
	:type closed_end: bool
	:return: ``visits`` + les clés de ``_OVERVIEW_KEYS``
	:rtype: dict
	"""
	op = "<=" if closed_end else "<"
	durations = [
		row[0]
		for row in conn.execute(
			f"SELECT visible_ms FROM visits WHERE started >= ? AND started {op} ?", (start, end)
		)
	]

	def count(feature: str, step: str) -> int:
		return _event_count(conn, feature, step, start, end, closed_end=closed_end)

	asked = count("nl_question", "asked")
	return {
		"visits": len(durations),
		"median_visit_ms": statistics.median(durations) if durations else None,
		"searches_started": count("search", "started") + count("search", "retried"),
		"searches_blocked": count("search", "blocked"),
		"questions_asked": asked,
		"questions_unanswered": max(asked - count("nl_question", "answered"), 0),
	}


def _empty_overview() -> dict:
	"""Vue d'ensemble d'une base sans tables.

	:return: zéros, médianes ``None``, ``status`` ``None``
	:rtype: dict
	"""
	result: dict = {"visits": 0, "visits_prev": 0, "status": None}
	for key in _OVERVIEW_KEYS:
		result[key] = None if key == "median_visit_ms" else 0
		result[f"{key}_prev"] = result[key]
	return result


@_safe(_empty_overview)
def overview(conn: sqlite3.Connection, period: str, now: float) -> dict:
	"""Chiffres clés de la vue d'ensemble, chacun avec sa valeur de la période précédente (``*_prev``).

	``median_visit_ms`` : médiane du temps visible des visites de la période (``None`` sans visite).
	``searches_started`` : lignes ``search:started`` + ``search:retried`` (les deux lancent une recherche) ;
	``searches_blocked`` : lignes ``search:blocked`` (sous-ensemble des précédentes) ; ``questions_asked`` :
	lignes ``nl_question:asked`` ; ``questions_unanswered`` : ``asked`` - ``answered`` (lignes, minimum 0).
	Toutes ces lignes sont rattachées à une visite connue ; l'unité est la recherche / la question, pas le
	visiteur. Les clés ``*_prev`` (``visits_prev``, ``median_visit_ms_prev``, ``searches_started_prev``,
	``searches_blocked_prev``, ``questions_asked_prev``, ``questions_unanswered_prev``) ont la même définition
	sur la période précédente. ``status`` : l'incident ``error`` le plus récent des dernières 24 h, sinon le
	``warning`` le plus récent, sinon ``None`` (dict ``kind``/``target``/``at``/``severity``).

	:param conn: connexion SQLite
	:type conn: sqlite3.Connection
	:param period: clé de ``PERIODS`` (inconnue = ``7d``)
	:type period: str
	:param now: instant courant (secondes Unix)
	:type now: float
	:return: les chiffres de la vue d'ensemble
	:rtype: dict
	"""
	prev_start, start, end = _window(period, now)
	# Période courante [start, end] (comme les graphiques et les listes), précédente [prev_start, start[ :
	# une visite n'est jamais comptée dans les deux.
	result = _overview_block(conn, start, end, closed_end=True)
	previous = _overview_block(conn, prev_start, start, closed_end=False)
	result["visits_prev"] = previous["visits"]
	for key in _OVERVIEW_KEYS:
		result[f"{key}_prev"] = previous[key]
	result["status"] = _status(conn, now)
	return result


def _bucket_ids(period: str, start: float, end: float, tz: ZoneInfo) -> list[Any]:
	"""Identifiants des seaux : jours locaux (``date``) ou heures UTC (``int``, ``24h``).

	Les heures sont identifiées par leur instant UTC, jamais par l'heure locale : deux datetimes
	aware du même fuseau sont égaux à l'heure murale près (``fold`` ignoré), donc les clés de dict
	fusionneraient les deux heures 01:00 du jour de retour à l'heure normale.

	:param period: clé de ``PERIODS`` valide
	:type period: str
	:param start: début de période
	:type start: float
	:param end: fin de période
	:type end: float
	:param tz: fuseau du propriétaire
	:type tz: ZoneInfo
	:return: les identifiants dans l'ordre chronologique
	:rtype: list[int | date]
	"""
	if period == "24h":
		return list(range(int(start // 3600), int(end // 3600) + 1))
	first = datetime.fromtimestamp(start, tz).date()
	last = datetime.fromtimestamp(end, tz).date()
	return [first + timedelta(days=i) for i in range((last - first).days + 1)]


def _bucket_of(period: str, ts: float, tz: ZoneInfo) -> Any:
	"""Identifiant du seau d'un instant (même type que ``_bucket_ids``).

	:param period: clé de ``PERIODS`` valide
	:type period: str
	:param ts: instant (secondes Unix)
	:type ts: float
	:param tz: fuseau du propriétaire
	:type tz: ZoneInfo
	:return: l'heure UTC (``24h``) ou le jour local
	:rtype: int | date
	"""
	return int(ts // 3600) if period == "24h" else datetime.fromtimestamp(ts, tz).date()


def _bucket_label(bucket: Any, tz: ZoneInfo) -> Any:
	"""Étiquette publique d'un seau : ``date`` locale, ou ``datetime`` aware au début de l'heure.

	:param bucket: identifiant de ``_bucket_ids``
	:type bucket: int | date
	:param tz: fuseau du propriétaire
	:type tz: ZoneInfo
	:return: l'étiquette
	:rtype: datetime | date
	"""
	return datetime.fromtimestamp(bucket * 3600, tz) if isinstance(bucket, int) else bucket


@_safe(list)
def visits_per_day(
	conn: sqlite3.Connection, period: str, now: float, tz: ZoneInfo
) -> list[tuple[Any, int]]:
	"""Visites par jour local (``7d``/``30d``/``90d``) ou par heure locale (``24h``).

	Pour ``7d``/``30d``/``90d`` : un seau par jour calendrier de ``tz`` (``date``), du jour du début de période
	(partiel) au jour de ``now``, jours vides à 0, ordre chronologique. Pour ``24h`` : 25 seaux horaires
	(``datetime`` aware dans ``tz``), de l'heure (partielle) du début de période à l'heure courante, pour que le
	total égale ``overview.visits`` ; l'heure est découpée sur l'instant UTC, donc un jour de changement d'heure
	ne double ni ne perd aucun seau. Une période inconnue vaut ``7d``.

	:param conn: connexion SQLite
	:type conn: sqlite3.Connection
	:param period: clé de ``PERIODS``
	:type period: str
	:param now: instant courant (secondes Unix)
	:type now: float
	:param tz: fuseau du propriétaire
	:type tz: ZoneInfo
	:return: liste (seau, nombre de visites)
	:rtype: list[tuple[datetime | date, int]]
	"""
	period = normalize_period(period)
	_prev, start, end = _window(period, now)
	counts = dict.fromkeys(_bucket_ids(period, start, end, tz), 0)
	for (ts,) in conn.execute(
		"SELECT started FROM visits WHERE started >= ? AND started <= ?", (start, end)
	):
		counts[_bucket_of(period, ts, tz)] += 1
	return [(_bucket_label(bucket, tz), n) for bucket, n in counts.items()]


@_safe(list)
def incidents_timeline(
	conn: sqlite3.Connection, period: str, now: float, tz: ZoneInfo
) -> list[dict]:
	"""Incidents par seau, type et gravité (repères sur la courbe des visites).

	Même seaux et même type de clé que ``visits_per_day`` (``date`` locale, ou ``datetime`` horaire pour
	``24h``), dans la clé ``day``. Les incidents ``info`` sont exclus, sauf ``app_started`` (marqueur de
	déploiement).

	:param conn: connexion SQLite
	:type conn: sqlite3.Connection
	:param period: clé de ``PERIODS``
	:type period: str
	:param now: instant courant
	:type now: float
	:param tz: fuseau du propriétaire
	:type tz: ZoneInfo
	:return: dicts ``day``, ``kind``, ``severity``, ``count``, triés par seau puis type
	:rtype: list[dict]
	"""
	period = normalize_period(period)
	_prev, start, end = _window(period, now)
	counts: dict[tuple[Any, str, str], int] = {}
	for at, kind, severity in conn.execute(
		"SELECT at, kind, severity FROM incidents WHERE at >= ? AND at <= ? "
		"AND (severity != 'info' OR kind = 'app_started')",
		(start, end),
	):
		key = (_bucket_of(period, at, tz), kind, severity)
		counts[key] = counts.get(key, 0) + 1
	return [
		{"day": _bucket_label(bucket, tz), "kind": kind, "severity": severity, "count": count}
		for (bucket, kind, severity), count in sorted(counts.items())
	]


@_safe(list)
def top_pages(conn: sqlite3.Connection, period: str, now: float) -> list[tuple[str, int]]:
	"""Pages les plus vues (pages vues de visites connues).

	:param conn: connexion SQLite
	:type conn: sqlite3.Connection
	:param period: clé de ``PERIODS``
	:type period: str
	:param now: instant courant
	:type now: float
	:return: (chemin, vues), décroissant
	:rtype: list[tuple[str, int]]
	"""
	_prev, start, end = _window(period, now)
	return [
		(row[0], row[1])
		for row in conn.execute(
			"SELECT p.path, COUNT(*) AS n FROM page_views p JOIN visits v ON v.id = p.visit_id "
			"WHERE p.at >= ? AND p.at <= ? GROUP BY p.path ORDER BY n DESC, p.path",
			(start, end),
		)
	]


def _visit_groups(
	conn: sqlite3.Connection, column: str, start: float, end: float
) -> list[tuple[str, int]]:
	"""Visites de la période regroupées par une colonne de ``visits``.

	:param conn: connexion SQLite
	:type conn: sqlite3.Connection
	:param column: ``referrer``, ``device`` ou ``landing`` (liste fermée)
	:type column: str
	:param start: début
	:type start: float
	:param end: fin
	:type end: float
	:return: (valeur, visites), décroissant
	:rtype: list[tuple[str, int]]
	"""
	if column not in ("referrer", "device", "landing"):
		raise ValueError(column)
	return [
		(row[0], row[1])
		for row in conn.execute(
			f"SELECT {column}, COUNT(*) AS n FROM visits WHERE started >= ? AND started <= ? "
			f"GROUP BY {column} ORDER BY n DESC, {column}",
			(start, end),
		)
	]


@_safe(list)
def referrers(conn: sqlite3.Connection, period: str, now: float) -> list[tuple[str, int]]:
	"""Visites par provenance (catégorie).

	:param conn: connexion SQLite
	:type conn: sqlite3.Connection
	:param period: clé de ``PERIODS``
	:type period: str
	:param now: instant courant
	:type now: float
	:return: (provenance, visites), décroissant
	:rtype: list[tuple[str, int]]
	"""
	_prev, start, end = _window(period, now)
	return _visit_groups(conn, "referrer", start, end)


@_safe(list)
def devices(conn: sqlite3.Connection, period: str, now: float) -> list[tuple[str, int]]:
	"""Visites par type d'appareil.

	:param conn: connexion SQLite
	:type conn: sqlite3.Connection
	:param period: clé de ``PERIODS``
	:type period: str
	:param now: instant courant
	:type now: float
	:return: (appareil, visites), décroissant
	:rtype: list[tuple[str, int]]
	"""
	_prev, start, end = _window(period, now)
	return _visit_groups(conn, "device", start, end)


@_safe(list)
def landing_pages(conn: sqlite3.Connection, period: str, now: float) -> list[tuple[str, int]]:
	"""Visites par page d'arrivée.

	:param conn: connexion SQLite
	:type conn: sqlite3.Connection
	:param period: clé de ``PERIODS``
	:type period: str
	:param now: instant courant
	:type now: float
	:return: (page, visites), décroissant
	:rtype: list[tuple[str, int]]
	"""
	_prev, start, end = _window(period, now)
	return _visit_groups(conn, "landing", start, end)


@_safe(list)
def recent_visits(conn: sqlite3.Connection, period: str, now: float, limit: int = 50) -> list[dict]:
	"""Dernières visites de la période, la plus récente d'abord.

	:param conn: connexion SQLite
	:type conn: sqlite3.Connection
	:param period: clé de ``PERIODS``
	:type period: str
	:param now: instant courant
	:type now: float
	:param limit: nombre maximal de visites
	:type limit: int
	:return: dicts ``started``, ``landing``, ``device``, ``referrer``, ``visible_ms``, ``pages``
	:rtype: list[dict]
	"""
	_prev, start, end = _window(period, now)
	rows = conn.execute(
		"SELECT v.started, v.landing, v.device, v.referrer, v.visible_ms, "
		"(SELECT COUNT(*) FROM page_views p WHERE p.visit_id = v.id) "
		"FROM visits v WHERE v.started >= ? AND v.started <= ? ORDER BY v.started DESC, v.id LIMIT ?",
		(start, end, limit),
	)
	return [
		{
			"started": r[0],
			"landing": r[1],
			"device": r[2],
			"referrer": r[3],
			"visible_ms": r[4],
			"pages": r[5],
		}
		for r in rows
	]


# Tranches de durée visible d'une visite : (étiquette, borne haute exclue en ms ; None = sans borne).
DURATION_BUCKETS: tuple[tuple[str, int | None], ...] = (
	("< 10 s", 10_000),
	("10–30 s", 30_000),
	("30 s–2 min", 120_000),
	("2–10 min", 600_000),
	("> 10 min", None),
)


@_safe(list)
def visit_durations(conn: sqlite3.Connection, period: str, now: float) -> list[tuple[str, int]]:
	"""Répartition des visites de la période par durée visible (tranches de ``DURATION_BUCKETS``).

	Calculée sur toutes les visites de la période (``recent_visits`` est limitée à 50).

	:param conn: connexion SQLite
	:type conn: sqlite3.Connection
	:param period: clé de ``PERIODS``
	:type period: str
	:param now: instant courant
	:type now: float
	:return: (tranche, visites) dans l'ordre des tranches, zéros compris ; liste vide sans visite
	:rtype: list[tuple[str, int]]
	"""
	_prev, start, end = _window(period, now)
	cases = " ".join(
		f"WHEN COALESCE(visible_ms, 0) < {limit} THEN {index}"
		for index, (_label, limit) in enumerate(DURATION_BUCKETS)
		if limit is not None
	)
	counts = dict(
		conn.execute(
			f"SELECT CASE {cases} ELSE {len(DURATION_BUCKETS) - 1} END AS bucket, COUNT(*) "
			"FROM visits WHERE started >= ? AND started <= ? GROUP BY bucket",
			(start, end),
		).fetchall()
	)
	if not counts:
		return []
	return [(label, counts.get(index, 0)) for index, (label, _limit) in enumerate(DURATION_BUCKETS)]


def _ordered_steps(feature: str) -> tuple[str, ...]:
	"""Étapes de l'entonnoir d'une fonctionnalité, sans les étapes d'échec.

	:param feature: fonctionnalité
	:type feature: str
	:return: étapes dans l'ordre de ``FEATURES``
	:rtype: tuple[str, ...]
	"""
	failures = FAILURE_STEPS.get(feature, ())
	return tuple(step for step in FEATURES[feature] if step not in failures)


def _step_visits(
	conn: sqlite3.Connection, feature: str, start: float, end: float
) -> dict[str, set[str]]:
	"""Visites distinctes par étape (visites connues, événements dans [start, end]).

	:param conn: connexion SQLite
	:type conn: sqlite3.Connection
	:param feature: fonctionnalité
	:type feature: str
	:param start: début (inclus)
	:type start: float
	:param end: fin (incluse)
	:type end: float
	:return: étape -> ensemble d'identifiants de visite
	:rtype: dict[str, set[str]]
	"""
	result: dict[str, set[str]] = {}
	for step, visit_id in conn.execute(
		"SELECT DISTINCT e.step, e.visit_id FROM feature_events e JOIN visits v ON v.id = e.visit_id "
		"WHERE e.feature = ? AND e.at >= ? AND e.at <= ?",
		(feature, start, end),
	):
		result.setdefault(step, set()).add(visit_id)
	return result


@_safe(list)
def funnel(
	conn: sqlite3.Connection, period: str, now: float, feature: str
) -> list[tuple[str, int]]:
	"""Entonnoir d'une fonctionnalité : visites distinctes par étape, ordre de ``FEATURES``.

	Les étapes d'échec (``search:blocked``, ``key:refused``) en sont exclues (voir ``funnel_failures``) ; les
	étapes sans visite valent 0. Une fonctionnalité inconnue donne une liste vide.

	:param conn: connexion SQLite
	:type conn: sqlite3.Connection
	:param period: clé de ``PERIODS``
	:type period: str
	:param now: instant courant
	:type now: float
	:param feature: clé de ``FEATURES``
	:type feature: str
	:return: (étape, visites distinctes)
	:rtype: list[tuple[str, int]]
	"""
	if feature not in FEATURES:
		return []
	_prev, start, end = _window(period, now)
	by_step = _step_visits(conn, feature, start, end)
	return [(step, len(by_step.get(step, ()))) for step in _ordered_steps(feature)]


@_safe(list)
def funnel_conversion(
	conn: sqlite3.Connection, period: str, now: float, feature: str
) -> list[tuple[str, int, int | None]]:
	"""Entonnoir avec conversion réelle : pour chaque étape, visites distinctes et visites venues de l'étape d'avant.

	Le nombre brut reste celui de ``funnel`` (une visite peut atteindre une étape sans l'étape précédente, par
	exemple une question posée sans ouvrir la zone). ``kept`` = |visites à l'étape n ∩ visites à l'étape n−1|,
	donc ``kept / nombre de l'étape n−1`` ne dépasse jamais 100 %. Pas d'intersection cumulative : un événement
	précoce manqué ne met pas à zéro toutes les étapes suivantes.

	:param conn: connexion SQLite
	:type conn: sqlite3.Connection
	:param period: clé de ``PERIODS``
	:type period: str
	:param now: instant courant
	:type now: float
	:param feature: clé de ``FEATURES``
	:type feature: str
	:return: (étape, visites distinctes, visites présentes aussi à l'étape précédente ; ``None`` pour la première)
	:rtype: list[tuple[str, int, int | None]]
	"""
	if feature not in FEATURES:
		return []
	_prev, start, end = _window(period, now)
	by_step = _step_visits(conn, feature, start, end)
	rows: list[tuple[str, int, int | None]] = []
	previous: set[str] | None = None
	for step in _ordered_steps(feature):
		visits = by_step.get(step, set())
		rows.append((step, len(visits), None if previous is None else len(visits & previous)))
		previous = visits
	return rows


@_safe(list)
def funnel_failures(
	conn: sqlite3.Connection, period: str, now: float, feature: str
) -> list[tuple[str, int]]:
	"""Étapes d'échec d'une fonctionnalité : visites distinctes par étape.

	:param conn: connexion SQLite
	:type conn: sqlite3.Connection
	:param period: clé de ``PERIODS``
	:type period: str
	:param now: instant courant
	:type now: float
	:param feature: clé de ``FEATURES``
	:type feature: str
	:return: (étape latérale, visites distinctes) : ``search`` -> blocked, retried ; ``key`` -> refused ; sinon vide
	:rtype: list[tuple[str, int]]
	"""
	if feature not in FEATURES:
		return []
	_prev, start, end = _window(period, now)
	by_step = _step_visits(conn, feature, start, end)
	return [(step, len(by_step.get(step, ()))) for step in FAILURE_STEPS.get(feature, ())]


def _visitors(
	conn: sqlite3.Connection, feature: str, start: float, end: float, *, closed_end: bool
) -> int:
	"""Visites distinctes ayant au moins une étape de la fonctionnalité.

	:param conn: connexion SQLite
	:type conn: sqlite3.Connection
	:param feature: fonctionnalité
	:type feature: str
	:param start: début (inclus)
	:type start: float
	:param end: fin
	:type end: float
	:param closed_end: fin incluse
	:type closed_end: bool
	:return: nombre de visites
	:rtype: int
	"""
	op = "<=" if closed_end else "<"
	return conn.execute(
		"SELECT COUNT(DISTINCT e.visit_id) FROM feature_events e JOIN visits v ON v.id = e.visit_id "
		f"WHERE e.feature = ? AND e.at >= ? AND e.at {op} ?",
		(feature, start, end),
	).fetchone()[0]


def _avg_ms(conn: sqlite3.Connection, feature: str, start: float, end: float) -> float | None:
	"""Temps moyen passé sur une fonctionnalité (voir ``features_table``).

	:param conn: connexion SQLite
	:type conn: sqlite3.Connection
	:param feature: fonctionnalité
	:type feature: str
	:param start: début
	:type start: float
	:param end: fin
	:type end: float
	:return: durée moyenne en ms, ou ``None``
	:rtype: float | None
	"""
	if feature in NO_DURATION_FEATURES:
		return None
	if feature in PAGE_FEATURES:
		row = conn.execute(
			"SELECT AVG(total) FROM (SELECT SUM(p.visible_ms) AS total FROM page_views p "
			"JOIN visits v ON v.id = p.visit_id WHERE p.path = ? AND p.at >= ? AND p.at <= ? GROUP BY p.visit_id)",
			(PAGE_FEATURES[feature], start, end),
		).fetchone()
	else:
		row = conn.execute(
			"SELECT AVG(span) FROM (SELECT MIN((MAX(e.at) - MIN(e.at)) * 1000.0, v.visible_ms) AS span "
			"FROM feature_events e JOIN visits v ON v.id = e.visit_id "
			"WHERE e.feature = ? AND e.at >= ? AND e.at <= ? "
			"GROUP BY e.visit_id, v.visible_ms HAVING COUNT(*) >= 2)",
			(feature, start, end),
		).fetchone()
	return None if row[0] is None else float(row[0])


def _abandon_rate(conn: sqlite3.Connection, feature: str, start: float, end: float) -> float | None:
	"""Part des visites qui ont commencé sans réussir ni échouer (``None`` sans entonnoir ou sans début).

	Numérateur : visites ayant la première étape, sans l'étape de succès ni un échec terminal
	(``TERMINAL_FAILURES``, ex. ``search:blocked``) ; dénominateur : visites ayant la première étape.

	:param conn: connexion SQLite
	:type conn: sqlite3.Connection
	:param feature: fonctionnalité
	:type feature: str
	:param start: début
	:type start: float
	:param end: fin
	:type end: float
	:return: taux d'abandon entre 0 et 1, ou ``None``
	:rtype: float | None
	"""
	steps = _ordered_steps(feature)
	success = SUCCESS_STEP.get(feature)
	if len(steps) < 2 or success is None:
		return None
	by_step = _step_visits(conn, feature, start, end)
	began = by_step.get(steps[0], set())
	if not began:
		return None
	succeeded = began & by_step.get(success, set())
	failed: set[str] = set()
	for step in TERMINAL_FAILURES.get(feature, ()):
		failed |= by_step.get(step, set())
	failed = (failed & began) - succeeded
	return (len(began) - len(succeeded) - len(failed)) / len(began)


@_safe(list)
def features_table(conn: sqlite3.Connection, period: str, now: float) -> list[dict]:
	"""Tableau de toutes les fonctionnalités ; liste vide si la période n'a aucune étape enregistrée.

	Définitions (spec §5.1) : ``visitors`` = visites distinctes ayant au moins une étape de la fonctionnalité.
	``avg_ms`` : pour ``search`` et ``help`` (pages entières), temps visible sur ``/search`` / ``/help``, sommé
	par visite puis moyenné sur les visites ayant vu la page ; pour les fonctionnalités dans une page, pour
	chaque visite ``MIN((dernière étape - première étape) * 1000, visible_ms de la visite)`` (l'écart ne peut pas
	dépasser le temps visible de la visite), moyenné sur les visites ayant au moins 2 lignes d'étape ; ``None``
	pour ``csv_export`` ou sans donnée. ``abandon_rate`` = (visites ayant la première étape, sans succès ni échec
	terminal comme ``search:blocked``) / (visites ayant la première étape), ``None`` sans entonnoir (une seule
	étape) ou sans début. ``delta`` = variation relative des visiteurs vs la période précédente
	(0.25 = +25 %), ``None`` si la période précédente n'en avait aucun.

	:param conn: connexion SQLite
	:type conn: sqlite3.Connection
	:param period: clé de ``PERIODS``
	:type period: str
	:param now: instant courant
	:type now: float
	:return: dicts ``feature``, ``visitors``, ``visitors_prev``, ``avg_ms``, ``abandon_rate``, ``delta``
	:rtype: list[dict]
	"""
	prev_start, start, end = _window(period, now)
	any_row = conn.execute(
		"SELECT 1 FROM feature_events e JOIN visits v ON v.id = e.visit_id WHERE e.at >= ? AND e.at <= ? LIMIT 1",
		(start, end),
	).fetchone()
	if any_row is None:
		return []
	rows = []
	for feature in FEATURES:
		visitors = _visitors(conn, feature, start, end, closed_end=True)
		prev = _visitors(conn, feature, prev_start, start, closed_end=False)
		rows.append(
			{
				"feature": feature,
				"visitors": visitors,
				"visitors_prev": prev,
				"avg_ms": _avg_ms(conn, feature, start, end),
				"abandon_rate": _abandon_rate(conn, feature, start, end),
				"delta": (visitors - prev) / prev if prev else None,
			}
		)
	return rows


@_safe(list)
def incident_groups(
	conn: sqlite3.Connection,
	period: str,
	now: float,
	severity: str | None = None,
	kind: str | None = None,
) -> list[dict]:
	"""Incidents regroupés par empreinte (et gravité) sur la période.

	Sans ``severity``, seuls ``warning`` et ``error`` sont renvoyés ; ``severity="info"`` (ou toute valeur
	explicite) ne renvoie que cette gravité. ``open`` = dernière occurrence il y a moins de 24 h. Tri : ouverts
	d'abord, puis dernière occurrence la plus récente.

	:param conn: connexion SQLite
	:type conn: sqlite3.Connection
	:param period: clé de ``PERIODS``
	:type period: str
	:param now: instant courant
	:type now: float
	:param severity: gravité demandée, ``None`` pour warning + error
	:type severity: str | None
	:param kind: type d'incident à filtrer
	:type kind: str | None
	:return: dicts ``fingerprint``, ``kind``, ``target``, ``severity``, ``count``, ``first``, ``last``, ``open``,
		``message`` (dernier message)
	:rtype: list[dict]
	"""
	_prev, start, end = _window(period, now)
	sql = (
		"SELECT fingerprint, kind, target, severity, COUNT(*), MIN(at), MAX(at), "
		"(SELECT message FROM incidents i2 WHERE i2.fingerprint = i.fingerprint AND i2.severity = i.severity "
		"AND i2.at >= ? AND i2.at <= ? ORDER BY i2.at DESC, i2.rowid DESC LIMIT 1) "
		"FROM incidents i WHERE at >= ? AND at <= ?"
	)
	args: list[Any] = [start, end, start, end]
	if severity is None:
		sql += " AND severity IN ('warning', 'error')"
	else:
		sql += " AND severity = ?"
		args.append(severity)
	if kind is not None:
		sql += " AND kind = ?"
		args.append(kind)
	sql += " GROUP BY fingerprint, severity"
	groups = [
		{
			"fingerprint": r[0],
			"kind": r[1],
			"target": r[2],
			"severity": r[3],
			"count": r[4],
			"first": r[5],
			"last": r[6],
			"open": now - r[6] < OPEN_WINDOW_S,
			"message": r[7],
		}
		for r in conn.execute(sql, args)
	]
	groups.sort(key=lambda g: (not g["open"], -g["last"]))
	return groups


@_safe(list)
def journal(conn: sqlite3.Connection, limit: int = 200) -> list[dict]:
	"""Journal brut des derniers incidents, toutes gravités, le plus récent d'abord.

	:param conn: connexion SQLite
	:type conn: sqlite3.Connection
	:param limit: nombre maximal de lignes
	:type limit: int
	:return: dicts ``at``, ``kind``, ``severity``, ``target``, ``message``, ``fingerprint``
	:rtype: list[dict]
	"""
	rows = conn.execute(
		"SELECT at, kind, severity, target, message, fingerprint FROM incidents ORDER BY at DESC, rowid DESC LIMIT ?",
		(limit,),
	)
	return [
		{
			"at": r[0],
			"kind": r[1],
			"severity": r[2],
			"target": r[3],
			"message": r[4],
			"fingerprint": r[5],
		}
		for r in rows
	]
