"""Notifications ntfy : visites (regroupées) et incidents (dédoublonnés).

Les envois se font dans des threads démons, avec un délai maximal de 5 s ;
un échec est journalisé (type d'exception seulement) puis ignoré.
"""

import os
import queue
import threading
import time
import urllib.request
from collections import deque
from collections.abc import Callable
from urllib.parse import quote

from loguru import logger

VISITS_PER_HOUR = 10
INCIDENT_COOLDOWN_SECONDS = 900
SEND_TIMEOUT_SECONDS = 5
INCIDENTS_PER_HOUR = 20
QUEUE_SIZE = 50
MAX_FINGERPRINTS = 500
MAX_TEXT_LENGTH = 200
_WORKER_IDLE_SECONDS = 0.5
_HOUR_SECONDS = 3600
_TITLE = "PickMySupplier"
_REFERRER_LABELS = {
	"google": "Google",
	"linkedin": "LinkedIn",
	"github": "GitHub",
	"other": "Other",
	"direct": "direct",
}


def _clean(text: str) -> str:
	"""Remplace les retours à la ligne et tronque le texte.

	:param text: Texte brut.
	:type text: str
	:return: Texte sur une ligne, d'au plus ``MAX_TEXT_LENGTH`` caractères.
	:rtype: str
	"""
	return " ".join(str(text).split())[:MAX_TEXT_LENGTH]


def _http_send(url: str, message: str, headers: dict[str, str]) -> None:
	"""Envoie un message à ntfy par POST (corps UTF-8).

	:param url: URL complète, sujet compris.
	:type url: str
	:param message: Corps du message.
	:type message: str
	:param headers: En-têtes ntfy (Title, Priority, Tags), ASCII.
	:type headers: dict[str, str]
	:return: Rien.
	:rtype: None
	"""
	request = urllib.request.Request(url, data=message.encode("utf-8"), headers=headers, method="POST")
	with urllib.request.urlopen(request, timeout=SEND_TIMEOUT_SECONDS):  # noqa: S310
		pass


class Notifier:
	"""Pousse des notifications ntfy sans jamais gêner le site."""

	def __init__(
		self,
		url: str = "https://ntfy.sh",
		topic: str | None = None,
		*,
		sender: Callable[[str, str, dict[str, str]], None] | None = None,
		clock: Callable[[], float] = time.time,
	) -> None:
		"""Crée le notifieur.

		:param url: Serveur ntfy.
		:type url: str
		:param topic: Sujet (secret) ; ``None`` désactive les envois.
		:type topic: str | None
		:param sender: Fonction d'envoi ``(url, message, headers)`` ; HTTP par défaut.
		:type sender: Callable[[str, str, dict[str, str]], None] | None
		:param clock: Horloge en secondes.
		:type clock: Callable[[], float]
		"""
		self._base = url.rstrip("/")
		self._topic = topic or None
		self._sender = sender or _http_send
		self._clock = clock
		self._lock = threading.Lock()
		self._visit_times: deque[float] = deque()
		self._overflow = 0
		self._incident_times: deque[float] = deque()
		self._alert_overflow = 0
		self._incidents: dict[tuple[str, str], tuple[float, int]] = {}
		self._queue: queue.Queue[tuple[str, str, dict[str, str]]] = queue.Queue(maxsize=QUEUE_SIZE)
		self._worker: threading.Thread | None = None
		self._dropped = 0

	@classmethod
	def from_env(cls) -> "Notifier":
		"""Construit le notifieur depuis ``NTFY_URL`` et ``NTFY_TOPIC``.

		:return: Le notifieur configuré.
		:rtype: Notifier
		"""
		return cls(os.environ.get("NTFY_URL") or "https://ntfy.sh", os.environ.get("NTFY_TOPIC") or None)

	@property
	def enabled(self) -> bool:
		"""Indique si un sujet est configuré.

		:return: ``True`` si les notifications sont actives.
		:rtype: bool
		"""
		return self._topic is not None

	def visit(self, landing: str, device: str, referrer: str) -> None:
		"""Notifie une nouvelle visite, ou la compte pour le résumé horaire.

		:param landing: Page d'arrivée.
		:type landing: str
		:param device: Type d'appareil.
		:type device: str
		:param referrer: Catégorie de provenance.
		:type referrer: str
		:return: Rien.
		:rtype: None
		"""
		if not self.enabled:
			return
		landing = _clean(landing)
		now = self._clock()
		with self._lock:
			while self._visit_times and now - self._visit_times[0] >= _HOUR_SECONDS:
				self._visit_times.popleft()
			if len(self._visit_times) >= VISITS_PER_HOUR:
				self._overflow += 1
				return
			self._visit_times.append(now)
		label = _REFERRER_LABELS.get(referrer, "Other")
		self._dispatch(f"Visit · {landing} · {device} · from {label}", {"Title": _TITLE, "Tags": "eyes"})

	def flush_digest(self) -> None:
		"""Envoie le résumé des visites non notifiées, puis remet le compteur à zéro.

		:return: Rien.
		:rtype: None
		"""
		if not self.enabled:
			return
		with self._lock:
			visits, self._overflow = self._overflow, 0
			alerts, self._alert_overflow = self._alert_overflow, 0
		parts = []
		if visits:
			parts.append(f"{visits} more visits")
		if alerts:
			parts.append(f"{alerts} more alerts")
		if parts:
			self._dispatch(" and ".join(parts) + " in the last hour", {"Title": _TITLE, "Tags": "eyes"})

	def incident(self, kind: str, severity: str, target: str, message: str) -> None:
		"""Notifie un incident, au plus une fois par 15 minutes et par empreinte.

		:param kind: Type d'incident.
		:type kind: str
		:param severity: ``error``, ``warning`` ou ``info`` (ignoré).
		:type severity: str
		:param target: Cible de l'incident.
		:type target: str
		:param message: Message court.
		:type message: str
		:return: Rien.
		:rtype: None
		"""
		if not self.enabled or severity not in ("error", "warning"):
			return
		kind, target, message = _clean(kind), _clean(target), _clean(message)
		now = self._clock()
		key = (kind, target)
		with self._lock:
			last, suppressed = self._incidents.get(key, (None, 0))
			if last is not None and now - last < INCIDENT_COOLDOWN_SECONDS:
				self._incidents[key] = (last, suppressed + 1)
				return
			while self._incident_times and now - self._incident_times[0] >= _HOUR_SECONDS:
				self._incident_times.popleft()
			if len(self._incident_times) >= INCIDENTS_PER_HOUR:
				self._alert_overflow += 1
				return
			self._incident_times.append(now)
			self._incidents.pop(key, None)
			for old in [k for k, (t, _) in self._incidents.items() if now - t >= INCIDENT_COOLDOWN_SECONDS]:
				del self._incidents[old]
			while len(self._incidents) >= MAX_FINGERPRINTS:
				del self._incidents[next(iter(self._incidents))]
			self._incidents[key] = (now, 0)
		text = f"{kind} · {target} · {message}"
		if suppressed:
			text += f" (×{suppressed} since last alert)"
		if severity == "error":
			headers = {"Title": _TITLE, "Priority": "high", "Tags": "rotating_light"}
		else:
			headers = {"Title": _TITLE, "Priority": "default", "Tags": "warning"}
		self._dispatch(text, headers)

	def drain(self, timeout: float = 5.0) -> None:
		"""Attend que la file soit vide et le worker inactif (utile aux tests).

		:param timeout: Attente maximale totale en secondes.
		:type timeout: float
		:return: Rien.
		:rtype: None
		"""
		deadline = time.monotonic() + timeout
		while self._queue.unfinished_tasks and time.monotonic() < deadline:
			time.sleep(0.005)

	def _dispatch(self, message: str, headers: dict[str, str]) -> None:
		"""Met le message en file ; ne bloque ni ne lève jamais.

		:param message: Corps du message.
		:type message: str
		:param headers: En-têtes ntfy.
		:type headers: dict[str, str]
		:return: Rien.
		:rtype: None
		"""
		try:
			url = f"{self._base}/{quote(self._topic or '', safe='')}"
			with self._lock:
				try:
					self._queue.put_nowait((url, message, headers))
				except queue.Full:
					self._dropped += 1
					return
				if self._worker is None:
					# Retenu seulement une fois démarré : un échec de start() laisse le prochain envoi réessayer.
					worker = threading.Thread(target=self._run, daemon=True)
					worker.start()
					self._worker = worker
		except Exception as error:  # noqa: BLE001
			logger.warning("ntfy enqueue failed: {}", type(error).__name__)

	def _run(self) -> None:
		"""Boucle du worker : envoie les messages, s'arrête quand la file reste vide.

		:return: Rien.
		:rtype: None
		"""
		while True:
			try:
				item = self._queue.get(timeout=_WORKER_IDLE_SECONDS)
			except queue.Empty:
				with self._lock:
					if self._queue.empty():
						self._worker = None
						return
				continue
			try:
				self._send(*item)
			finally:
				self._queue.task_done()

	def _send(self, url: str, message: str, headers: dict[str, str]) -> None:
		"""Appelle l'expéditeur en avalant toute erreur.

		:param url: URL complète (jamais journalisée).
		:type url: str
		:param message: Corps du message.
		:type message: str
		:param headers: En-têtes ntfy.
		:type headers: dict[str, str]
		:return: Rien.
		:rtype: None
		"""
		try:
			self._sender(url, message, headers)
		except Exception as error:  # noqa: BLE001
			logger.warning("ntfy send failed: {}", type(error).__name__)
