"""Validation stricte des événements envoyés par le navigateur à ``POST /t``."""

import json
import re
from dataclasses import dataclass

PAGES = ("/", "/explore", "/search", "/help")
REFERRERS = ("google", "linkedin", "github", "direct", "other")
DEVICES = ("desktop", "mobile", "tablet")

FEATURES: dict[str, tuple[str, ...]] = {
	"home_demo": ("shown", "changed"),
	"explore_filters": ("changed", "cards_shown"),
	"best_picks": ("shown", "opened"),
	"nl_question": ("opened", "asked", "answered", "chart_shown"),
	"csv_export": ("clicked",),
	"search": ("opened", "estimated", "started", "first_page", "done", "blocked"),
	"key": ("form_opened", "added", "refused"),
	"help": ("opened",),
}

# Étapes enregistrées par le serveur : refusées si le navigateur les envoie.
SERVER_STEPS = {
	("nl_question", "answered"),
	("search", "first_page"),
	("search", "done"),
	("search", "blocked"),
	("key", "refused"),
}

# Dernière étape « réussie » de chaque entonnoir.
SUCCESS_STEP = {
	"home_demo": "changed",
	"explore_filters": "cards_shown",
	"best_picks": "opened",
	"nl_question": "chart_shown",
	"search": "done",
	"key": "added",
}

MAX_BEAT_MS = 20_000
MAX_VISIT_MS = 4 * 3600 * 1000
MAX_BODY = 4096
MAX_EVENTS = 20

_VISIT_ID = re.compile(r"[0-9a-f]{32}")
# « bot » en fin de mot ou suivi de « / » (Googlebot/2.1, PetalBot;, a bot) ;
# pas « CUBOT » (marque de téléphones) ni un mot qui contient « bot » au milieu.
_BOT = re.compile(
	r"(?<!cu)bot\b|bot/|crawl|spider|slurp|headless|lighthouse|curl|wget|python-requests|httpx",
	re.IGNORECASE,
)


@dataclass(frozen=True)
class Beacon:
	"""Lot d'événements validé d'une visite."""

	visit_id: str
	events: list[dict]


def _is_int(value: object) -> bool:
	"""Vrai pour un entier JSON (les booléens sont exclus)."""
	return isinstance(value, int) and not isinstance(value, bool)


def _parse_event(raw: object) -> dict | None:
	"""Valide un événement et renvoie sa forme normalisée.

	:param raw: événement décodé du JSON
	:type raw: object
	:return: événement normalisé, ou ``None`` s'il est invalide
	:rtype: dict | None
	"""
	if not isinstance(raw, dict):
		return None
	kind = raw.get("t")
	if kind == "start":
		if set(raw) != {"t", "path", "ref", "dev"}:
			return None
		if raw["path"] not in PAGES or raw["ref"] not in REFERRERS or raw["dev"] not in DEVICES:
			return None
		return {"t": "start", "path": raw["path"], "ref": raw["ref"], "dev": raw["dev"]}
	if kind == "view":
		if set(raw) != {"t", "path"} or raw["path"] not in PAGES:
			return None
		return {"t": "view", "path": raw["path"]}
	if kind == "beat":
		if set(raw) != {"t", "path", "ms"} or raw["path"] not in PAGES:
			return None
		ms = raw["ms"]
		if not _is_int(ms) or ms < 0:
			return None
		return {"t": "beat", "path": raw["path"], "ms": min(ms, MAX_BEAT_MS)}
	if kind == "step":
		if set(raw) != {"t", "f", "s"}:
			return None
		feature, step = raw["f"], raw["s"]
		if not isinstance(feature, str) or feature not in FEATURES:
			return None
		if not isinstance(step, str) or step not in FEATURES[feature]:
			return None
		if (feature, step) in SERVER_STEPS:
			return None
		return {"t": "step", "f": feature, "s": step}
	return None


def parse_beacon(raw: bytes) -> Beacon | None:
	"""Décode et valide un corps de requête ``POST /t`` (tout ou rien).

	:param raw: corps brut de la requête
	:type raw: bytes
	:return: le lot validé, ou ``None`` si quoi que ce soit est invalide
	:rtype: Beacon | None
	"""
	if not isinstance(raw, bytes | bytearray) or len(raw) > MAX_BODY:
		return None
	try:
		data = json.loads(
			bytes(raw).decode("utf-8"),
			parse_constant=lambda _name: (_ for _ in ()).throw(ValueError("constante JSON refusée")),
		)
	except (ValueError, RecursionError):
		return None
	if not isinstance(data, dict) or set(data) != {"v", "e"}:
		return None
	visit_id, raw_events = data["v"], data["e"]
	if not isinstance(visit_id, str) or not _VISIT_ID.fullmatch(visit_id):
		return None
	if not isinstance(raw_events, list) or not 1 <= len(raw_events) <= MAX_EVENTS:
		return None
	parsed: list[dict] = []
	for index, item in enumerate(raw_events):
		event = _parse_event(item)
		if event is None:
			return None
		if event["t"] == "start" and index != 0:
			return None
		parsed.append(event)
	return Beacon(visit_id=visit_id, events=parsed)


def is_bot(user_agent: str | None) -> bool:
	"""Détecte un robot d'après son agent utilisateur.

	:param user_agent: valeur de l'en-tête ``User-Agent``
	:type user_agent: str | None
	:return: vrai si absent, vide ou correspondant à un robot connu
	:rtype: bool
	"""
	if not user_agent:
		return True
	return _BOT.search(user_agent) is not None
