# Page admin (journal, alertes, mesure d'audience) — plan d'implémentation

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Ajouter au site une mesure d'audience anonyme, l'enregistrement des incidents, des notifications ntfy et une page `/admin` protégée (vues Vue d'ensemble · Visites · Fonctionnalités · Incidents et journal).

**Architecture:** Un paquet `web/analytics/` (stockage SQLite, validation des événements, notifications ntfy, requêtes du tableau de bord, point d'entrée `POST /t`) et un paquet `web/admin/` (mot de passe haché, connexion, pages). Un script `web/static/js/track.js` envoie les événements du navigateur ; le serveur enregistre lui-même les étapes et incidents qu'il voit. Tout tourne dans le processus Uvicorn existant.

**Tech Stack:** FastAPI, Jinja2, HTMX 2.0.4, ECharts 5.6.0 (vendus), SQLite (`sqlite3` stdlib, mode WAL), `hashlib.scrypt`, `urllib` pour ntfy — **aucune nouvelle dépendance**.

**Spec:** `docs/superpowers/specs/2026-12-30-admin-analytics-design.md`

## Global Constraints

- Conventions du projet (`CLAUDE.md`) : tabulations, docstrings Sphinx (`:param:`, `:type:`, `:return:`, `:rtype:`), type hints, `loguru.logger` (jamais `print` hors CLI), `python -m pytest` et `python -m ruff check .`, dépendances `==`.
- Aucune nouvelle dépendance Python ni JS.
- Textes visibles en **anglais**, y compris la page admin. Jamais « Alibaba » dans un nouveau nom ou texte.
- **Jamais stockés** (base, journal, notification) : adresse IP, texte saisi (mots-clés, question, clé ScrapingBee), URL complète du référent, identifiant de session (`pms_session`). `client_key` reste en mémoire.
- Conservation : **90 jours** (`ANALYTICS_RETENTION_DAYS = 90`).
- Notifications : une par visite ; au-delà de **10 visites par heure** → résumé horaire ; un même incident (empreinte type + cible) au plus **un message par 15 minutes** ; `error` et `warning` notifiés, `info` jamais ; délai d'envoi **5 s** ; sans `NTFY_TOPIC`, aucune notification.
- `POST /t` : JSON ≤ **4096 octets** ; accepté seulement si `Origin` = hôte du site **ou** `Sec-Fetch-Site: same-origin` ; **120 événements/min par visite**, **600/min par client** ; réponse **204** toujours.
- Admin : `ADMIN_PASSWORD_HASH` (scrypt), **404** sur `/admin*` si absent ; **5 tentatives / 15 min** par client ; connexion valable **12 h** ; pages `noindex` + `Cache-Control: no-store`.
- Fichiers statiques référencés par `static_url(...)` ; tout nouveau gabarit l'utilise.
- Fichiers de configuration (`Dockerfile`, compose) : vérifier qu'aucune séquence littérale `\n`/`\t` n'y est écrite.
- Ne jamais lancer de vrai relevé ni d'appel Groq/ScrapingBee/ntfy réel dans les tests.

## Review Focus

- **Base d'analyse indisponible** (fichier verrouillé, disque plein, dossier absent) : le site continue de fonctionner, `/t` répond 204, l'erreur est journalisée sans traceback en boucle — test dans Task 4.
- **ntfy lent ou en panne** : aucune requête du site n'attend ntfy — test dans Task 3.
- **Jours comptés à la mauvaise heure** : les regroupements « par jour » de l'admin suivent le fuseau du propriétaire (`ADMIN_TIMEZONE`, défaut `America/Toronto`), pas UTC — test dans Task 8.
- **Onglet laissé ouvert des jours** : le temps visible est plafonné (≤ 20 s par battement, ≤ 4 h par visite) pour ne pas fausser les moyennes — test dans Task 2.
- **Base vide (premier jour)** : chaque vue admin affiche ses états vides, sans erreur ni « 0 » trompeur — test dans Task 9 et Task 10.

---

### Task 1: Stockage des événements (`web/analytics/store.py`)

**Files:**
- Create: `web/analytics/__init__.py`, `web/analytics/store.py`
- Test: `tests/web/test_analytics_store.py`

**Interfaces:**
- Produces:
  - `ANALYTICS_RETENTION_DAYS = 90`
  - `class AnalyticsStore(path: Path, clock: Callable[[], float] = time.time)` — thread-safe (un verrou, connexion `check_same_thread=False`, `PRAGMA journal_mode=WAL`, crée le dossier et le schéma au premier usage).
  - `start_visit(visit_id: str, landing: str, referrer: str, device: str) -> bool` — `True` si la visite est nouvelle (sert à la notification), `False` si déjà connue.
  - `page_view(visit_id: str, path: str) -> None`
  - `visible_time(visit_id: str, path: str, ms: int) -> None` — ajoute au total de la visite et à la page.
  - `feature_step(visit_id: str | None, feature: str, step: str, ms: int | None = None) -> None` — `visit_id=None` = étape non rattachée.
  - `incident(kind: str, severity: str, target: str, message: str) -> str` — retourne l'empreinte (`f"{kind}:{target}"`).
  - `purge(older_than_days: int = ANALYTICS_RETENTION_DAYS) -> int` — lignes supprimées.
  - `connect() -> sqlite3.Connection` — lecture pour les requêtes (Task 8).
  - Tables : `visits(id TEXT PK, started REAL, last_seen REAL, landing TEXT, referrer TEXT, device TEXT, visible_ms INTEGER)`, `page_views(visit_id, path, at REAL, visible_ms INTEGER)`, `feature_events(visit_id, feature, step, at REAL, ms INTEGER)`, `incidents(at REAL, kind, severity, target, message, fingerprint)` ; index sur les colonnes de temps.

- [ ] **Step 1: Write the failing tests**

```python
def test_start_visit_is_new_once(tmp_path):
	s = AnalyticsStore(tmp_path / "a.sqlite")
	assert s.start_visit("v" * 32, "/explore", "linkedin", "desktop") is True
	assert s.start_visit("v" * 32, "/explore", "linkedin", "desktop") is False

def test_visible_time_accumulates(tmp_path): ...  # 2 × 15000 ms → visits.visible_ms == 30000

def test_purge_removes_old_rows(tmp_path):
	t = [1_000_000.0]; s = AnalyticsStore(tmp_path / "a.sqlite", clock=lambda: t[0])
	s.start_visit("a" * 32, "/", "direct", "mobile"); s.incident("search_blocked", "warning", "search", "captcha")
	t[0] += 91 * 86400
	assert s.purge() >= 2

def test_concurrent_writes(tmp_path): ...  # 8 threads × 50 feature_step → 400 rows, no exception
```

- [ ] **Step 2: Run** `python -m pytest tests/web/test_analytics_store.py -v` — Expected: FAIL (module absent).
- [ ] **Step 3: Implement** `web/analytics/store.py`.
- [ ] **Step 4: Run** the tests — Expected: PASS.
- [ ] **Step 5: Commit** — `feat(analytics): stockage SQLite des visites, étapes et incidents`

### Task 2: Validation des événements du navigateur (`web/analytics/events.py`)

**Files:**
- Create: `web/analytics/events.py`
- Test: `tests/web/test_analytics_events.py`

**Interfaces:**
- Produces:
  - `PAGES = ("/", "/explore", "/search", "/help")`, `REFERRERS = ("google", "linkedin", "github", "direct", "other")`, `DEVICES = ("desktop", "mobile", "tablet")`
  - `FEATURES: dict[str, tuple[str, ...]]` — étapes autorisées par fonctionnalité, dans l'ordre de l'entonnoir (spec §5.1) :
    `explore_filters: ("changed", "cards_shown")`, `best_picks: ("shown", "opened")`, `nl_question: ("opened", "asked", "answered", "chart_shown")`, `csv_export: ("clicked",)`, `search: ("opened", "estimated", "started", "first_page", "done", "blocked", "retried")`, `key: ("form_opened", "added", "refused")`, `help: ("opened",)`.
  - `SERVER_STEPS = {("nl_question", "answered"), ("search", "first_page"), ("search", "done"), ("search", "blocked"), ("key", "refused")}` — refusées si envoyées par le navigateur.
  - `SUCCESS_STEP = {"explore_filters": "cards_shown", "best_picks": "opened", "nl_question": "chart_shown", "search": "done", "key": "added"}`
  - `MAX_BEAT_MS = 20_000`, `MAX_VISIT_MS = 4 * 3600 * 1000`, `MAX_BODY = 4096`
  - `@dataclass(frozen=True) class Beacon: visit_id: str; events: list[dict]`
  - `parse_beacon(raw: bytes) -> Beacon | None` — JSON `{"v": "<32 hex>", "e": [{"t": "start", "path", "ref", "dev"} | {"t": "view", "path"} | {"t": "beat", "path", "ms"} | {"t": "step", "f", "s"}]}` ; ≤ 20 événements ; tout champ inconnu, valeur hors liste ou schéma faux → `None` (tout le lot rejeté) ; `ms` borné à `0..MAX_BEAT_MS` (au-delà : ramené à `MAX_BEAT_MS`).
  - `is_bot(user_agent: str | None) -> bool` — `None`/vide → `True` ; motifs `bot|crawl|spider|slurp|headless|lighthouse|curl|wget|python-requests|httpx` (insensible à la casse).

- [ ] **Step 1: Write the failing tests** — valide, `visit_id` non hexadécimal, page inconnue, étape serveur envoyée par le navigateur (`("search","done")`) → `None`, corps > 4096 → `None`, `ms=999999` ramené à 20000, 21 événements → `None`, `is_bot("Googlebot/2.1")` vrai, `is_bot("Mozilla/5.0 … Chrome/140")` faux, `is_bot(None)` vrai.
- [ ] **Step 2: Run** `python -m pytest tests/web/test_analytics_events.py -v` — Expected: FAIL.
- [ ] **Step 3: Implement** `web/analytics/events.py`.
- [ ] **Step 4: Run** — Expected: PASS.
- [ ] **Step 5: Commit** — `feat(analytics): validation stricte des événements du navigateur`

### Task 3: Notifications ntfy (`web/analytics/notify.py`)

**Files:**
- Create: `web/analytics/notify.py`
- Test: `tests/web/test_analytics_notify.py`

**Interfaces:**
- Produces:
  - `VISITS_PER_HOUR = 10`, `INCIDENT_COOLDOWN_SECONDS = 900`, `SEND_TIMEOUT_SECONDS = 5`
  - `class Notifier(url: str = "https://ntfy.sh", topic: str | None = None, *, sender: Callable[[str, str, dict[str, str]], None] | None = None, clock: Callable[[], float] = time.time)` — `sender(url, message, headers)` par défaut = `urllib` POST avec timeout 5 s, exécuté dans un **thread démon** ; toute exception journalisée (`logger.warning`, sans l'URL du sujet) et ignorée. `topic=None` → méthodes sans effet.
  - `@classmethod from_env() -> Notifier` (`NTFY_URL`, `NTFY_TOPIC`).
  - `visit(landing: str, device: str, referrer: str) -> None` — message `f"Visit · {landing} · {device} · from {Referrer}"` (`direct` → `"direct"`, sinon capitalisé : `LinkedIn`, `Google`, `GitHub`, `Other`), titre `PickMySupplier`, tag `eyes`. Au-delà de 10 dans l'heure glissante : compteur ; `flush_digest() -> None` envoie `f"{n} more visits in the last hour"` puis remet à zéro (appelée par la boucle horaire, Task 4).
  - `incident(kind: str, severity: str, target: str, message: str) -> None` — `info` ignoré ; par empreinte, un envoi puis silence 15 min ; l'envoi suivant porte `f"(×{n} since last alert)"` ; `error` → en-tête `Priority: high`, tag `rotating_light` ; `warning` → `Priority: default`, tag `warning`.

- [ ] **Step 1: Write the failing tests** (avec un `sender` qui enregistre les appels et une horloge simulée) : 1 visite → 1 message au bon texte ; 12 visites dans l'heure → 10 messages puis `flush_digest()` → `"2 more visits in the last hour"` ; même incident ×3 en 10 min → 1 message, puis à t+16 min → message contenant `×2` ; `info` → 0 ; `topic=None` → 0 ; un `sender` qui dort 3 s : `visit()` rend la main en < 0,2 s (Review Focus) ; un `sender` qui lève : aucune exception propagée ; aucun message ne contient de chiffre d'IP (regex `\d+\.\d+\.\d+\.\d+`).
- [ ] **Step 2: Run** `python -m pytest tests/web/test_analytics_notify.py -v` — Expected: FAIL.
- [ ] **Step 3: Implement** `web/analytics/notify.py`.
- [ ] **Step 4: Run** — Expected: PASS.
- [ ] **Step 5: Commit** — `feat(analytics): notifications ntfy (visites regroupées, incidents dédoublonnés)`

### Task 4: Service d'analyse et point d'entrée `POST /t`

**Files:**
- Create: `web/analytics/service.py`, `web/analytics/routes.py`
- Modify: `web/main.py` (routeur, gestionnaire d'exceptions 500 → incident, lifespan : purge 90 j + `flush_digest` dans la boucle horaire existante, incident `app_started`)
- Test: `tests/web/test_analytics_service.py`, `tests/web/test_track_endpoint.py`

**Interfaces:**
- Consumes: Tasks 1-3 ; `web.rate_limit.SlidingWindowLimiter`, `client_key` ; `web.sessions` (drapeau admin lu dans `request.session["admin_at"]`, posé en Task 7).
- Produces:
  - `class Analytics(store: AnalyticsStore, notifier: Notifier)` avec `from_env() -> Analytics` (base `analytics/analytics.sqlite` relative au CWD — `/app` en production) et méthodes qui **n'élèvent jamais d'exception** (erreurs journalisées une fois par minute au plus) :
    `handle_beacon(beacon: Beacon) -> None` (start → `start_visit` puis `notifier.visit` si nouvelle ; view ; beat → `visible_time` ; step → `feature_step`),
    `server_step(visit_id: str | None, feature: str, step: str) -> None`,
    `incident(kind: str, severity: str, target: str, message: str) -> None` (store + notifier ; `rate_limited` : au plus une ligne par empreinte et par minute),
    `hourly() -> None` (purge 90 j + `flush_digest`).
  - Module : `analytics: Analytics` (singleton créé par `from_env()`, remplaçable dans les tests) et `get_analytics() -> Analytics`.
  - `VISIT_HEADER = "X-Visit-Id"` et `visit_id_of(request: Request) -> str | None` (32 hex sinon `None`).
  - `POST /t` : contrôle `Origin`/`Sec-Fetch-Site` (Global Constraints), ignore si `DNT: 1` ou `Sec-GPC: 1`, si `is_bot(UA)`, si la session est admin ; limites 120/min par visite et 600/min par client ; `parse_beacon` ; toujours 204.
  - Incidents serveur posés ici : `server_error` (`error`, cible = chemin sans requête ; le gestionnaire renvoie la page d'erreur générique existante ou un 500 texte simple), `app_started` (`info`).

- [ ] **Step 1: Write the failing tests** : beacon valide → ligne en base + 1 notification (notifier simulé) ; sans `Origin` ni `Sec-Fetch-Site` → 204 et rien en base ; `Origin: https://evil.example` → rien ; `DNT: 1` → rien ; UA robot → rien ; session admin → rien ; 121e événement d'une visite dans la minute → ignoré ; route qui lève → réponse 500 + incident `server_error` en base ; **base indisponible** (chemin dans un fichier existant au lieu d'un dossier) : `GET /` 200 et `POST /t` 204 (Review Focus) ; `hourly()` purge et appelle `flush_digest`.
- [ ] **Step 2: Run** `python -m pytest tests/web/test_analytics_service.py tests/web/test_track_endpoint.py -v` — Expected: FAIL.
- [ ] **Step 3: Implement** service, routes et câblage dans `web/main.py` (la boucle `_purge_loop` appelle aussi `analytics.hourly()` via `asyncio.to_thread`).
- [ ] **Step 4: Run** the tests, then `python -m pytest -q` — Expected: PASS, sans avertissement.
- [ ] **Step 5: Commit** — `feat(analytics): point d'entrée /t, incidents serveur et purge à 90 jours`

### Task 5: Script de mesure et instrumentation des pages

**Files:**
- Create: `web/static/js/track.js`
- Modify: `web/templates/base.html` (inclure `track.js` via `static_url`, `defer`, sauf si `no_tracking` est vrai dans le contexte), `web/templates/explore.html`, `_explore_results.html`, `_explore_ask.html`, `search.html`, `_key_form.html`, `help.html` (attributs `data-feature` / `data-step`), `web/templates/help.html` (paragraphe vie privée)
- Test: `tests/web/test_tracking_markup.py`

**Interfaces:**
- Consumes: Task 2 (`FEATURES`, schéma du beacon), Task 4 (`POST /t`, `X-Visit-Id`).
- Produces (navigateur) :
  - Identifiant : `sessionStorage["pms_visit"]` (32 hex via `crypto.getRandomValues`), créé au premier chargement ; premier envoi `{"t":"start", path, ref, dev}` puis `{"t":"view"}` à chaque page.
  - Pas de mesure si `navigator.doNotTrack === "1"`, `navigator.globalPrivacyControl === true` ou `localStorage["pms_no_track"] === "1"`.
  - Provenance calculée dans le navigateur depuis `document.referrer` (hôte seulement) : `google`/`linkedin`/`github` par nom d'hôte, même hôte ou vide → `direct`, sinon `other`.
  - Appareil depuis `window.innerWidth` : `< 640` mobile, `< 1024` tablet, sinon desktop.
  - Temps visible : chronomètre actif seulement si `document.visibilityState === "visible"` ; battement toutes les 15 s et sur `pagehide`/`visibilitychange→hidden` (`navigator.sendBeacon("/t", Blob JSON)`).
  - Étapes : clic/`change` délégué sur `[data-feature][data-step]` → `{"t":"step"}` ; étapes affichées (`cards_shown`, `chart_shown`, `estimated`, `shown`) envoyées quand l'élément marqué `data-feature-shown` apparaît après un swap HTMX (`htmx:afterSwap`).
  - En-tête `X-Visit-Id` ajouté à chaque requête HTMX (`htmx:configRequest`).
  - Aucune erreur du script ne se propage (tout enveloppé dans `try`).
- Help : paragraphe « Privacy » (anglais) : mesure anonyme, pas de cookie publicitaire ni d'IP stockée, données gardées 90 jours, respect de Do Not Track.

- [ ] **Step 1: Write the failing tests** : `/`, `/explore?dataset=example`, `/search`, `/help` incluent `track.js?v=` ; chaque fonctionnalité de `FEATURES` (sauf étapes serveur) a au moins un élément `data-feature`/`data-step` correspondant dans la page qui l'héberge ; aucune valeur `data-step` hors `FEATURES` ; Help contient « 90 days » et « Do Not Track » ; `track.js` ne contient ni `document.cookie` ni `localStorage.setItem` hors de la clé `pms_no_track`.
- [ ] **Step 2: Run** `python -m pytest tests/web/test_tracking_markup.py -v` — Expected: FAIL.
- [ ] **Step 3: Implement** `track.js` et les attributs dans les gabarits.
- [ ] **Step 4: Run** — Expected: PASS ; `python -m pytest -q` vert.
- [ ] **Step 5: Commit** — `feat(analytics): script de mesure anonyme et fonctionnalités instrumentées`

(Vérification dans un vrai navigateur par le contrôleur après cette tâche : un parcours Explore → question → Search produit les lignes attendues en base locale.)

### Task 6: Étapes et incidents vus par le serveur

**Files:**
- Modify: `web/jobs.py` (`Job.visit_id: str | None = None`, `JobManager.start(..., visit_id: str | None = None)`), `web/routes/search.py` (`_launch` passe `visit_id_of(request)` ; `record_job_outcome` enregistre `search/first_page` au premier `pages_done`… voir ci-dessous), `web/routes/nl.py` (`answered` après une réponse avec résultat ; incident `nl_failed` dans le `except`), `web/routes/credits.py` (`key/refused` + incident `key_refused` `warning`), routes limitées (incident `rate_limited` `info`)
- Test: `tests/web/test_server_steps.py`

**Interfaces:**
- Consumes: Task 4 (`get_analytics()`, `visit_id_of`).
- Produces : à la fin d'un relevé (`on_finish`) : `done` → `server_step(visit_id, "search", "done")` ; `blocked` → step `blocked` + incident `search_blocked` (`warning`, cible = mode) ; `failed` → incident `search_failed` (`error`) ; `key_error` → incident `key_refused` (`warning`). `first_page` : enregistré par `JobManager` quand `pages_done` passe de 0 à 1 (rappel `on_progress` optionnel, ou dans `record_job_outcome` si `pages_done ≥ 1` — choix du constructeur, mais une seule fois par relevé). NL : `answered` seulement si la réponse contient au moins une ligne ; `nl_failed` (`error`, cible `nl_question`) dans le `except` existant. Messages courts, sans texte saisi ni clé.

- [ ] **Step 1: Write the failing tests** (Analytics simulé) : relevé fini `done` avec `X-Visit-Id` → étapes `first_page` et `done` rattachées à la visite ; `blocked` → étape + incident `search_blocked` ; Groq simulé en erreur → incident `nl_failed`, message sans la question ; question avec résultat → `answered` ; clé refusée → incident `key_refused` ; aucun message d'incident ne contient la clé ni les mots-clés.
- [ ] **Step 2: Run** `python -m pytest tests/web/test_server_steps.py -v` — Expected: FAIL.
- [ ] **Step 3: Implement** les appels.
- [ ] **Step 4: Run** — Expected: PASS ; suite complète verte.
- [ ] **Step 5: Commit** — `feat(analytics): étapes et incidents enregistrés par le serveur`

### Task 7: Connexion admin (`web/admin/`)

**Files:**
- Create: `web/admin/__init__.py`, `web/admin/auth.py`, `web/admin_password.py` (commande `python -m web.admin_password`), `web/templates/admin_login.html`
- Modify: `web/main.py` (routeur admin)
- Test: `tests/web/test_admin_auth.py`

**Interfaces:**
- Produces:
  - `hash_password(password: str) -> str` — `"scrypt$16384$8$1$<sel b64>$<hash b64>"`, sel 16 octets.
  - `verify_password(password: str, encoded: str) -> bool` — temps constant, `False` sur format invalide.
  - `ADMIN_SESSION_HOURS = 12`, `LOGIN_ATTEMPTS = 5`, `LOGIN_WINDOW_SECONDS = 900`
  - `require_admin(request: Request) -> None` (dépendance) : sans `ADMIN_PASSWORD_HASH` → 404 ; non connecté ou expiré → redirection 303 vers `/admin/login`.
  - `is_admin(request: Request) -> bool` (utilisé par `/t`).
  - `GET /admin/login`, `POST /admin/login` (CSRF, limite par `client_key`, message générique « Wrong password. »), `POST /admin/logout` (CSRF).
  - En-têtes sur toutes les réponses `/admin*` : `Cache-Control: no-store`, `X-Robots-Tag: noindex` (+ `<meta name="robots" content="noindex">`).
  - `python -m web.admin_password` : lit le mot de passe deux fois avec `getpass`, refuse < 12 caractères, affiche `ADMIN_PASSWORD_HASH=<hash>`.

- [ ] **Step 1: Write the failing tests** : hachage/vérification aller-retour et refus d'un mauvais mot de passe ; `/admin` → 404 sans variable ; avec variable → 303 vers `/admin/login` ; bon mot de passe → 303 vers `/admin`, puis `/admin` 200 ; 6e essai en 15 min → refus même avec le bon mot de passe ; POST sans CSRF → 403 ; horloge +12 h 1 min → de nouveau 303 ; en-têtes `no-store` et `noindex` présents ; la commande refuse un mot de passe de 8 caractères (getpass simulé).
- [ ] **Step 2: Run** `python -m pytest tests/web/test_admin_auth.py -v` — Expected: FAIL.
- [ ] **Step 3: Implement** (la route `/admin` minimale renvoie un gabarit vide en attendant Task 9).
- [ ] **Step 4: Run** — Expected: PASS ; suite complète verte.
- [ ] **Step 5: Commit** — `feat(admin): connexion par mot de passe haché, limite de tentatives`

### Task 8: Requêtes du tableau de bord (`web/analytics/queries.py`)

**Files:**
- Create: `web/analytics/queries.py`
- Test: `tests/web/test_analytics_queries.py`

**Interfaces:**
- Consumes: Task 1 (`AnalyticsStore.connect()`), Task 2 (`FEATURES`, `SUCCESS_STEP`).
- Produces (toutes pures, prennent `conn` + `period` + `now: float` + `tz: ZoneInfo`) :
  - `PERIODS = {"24h": 1, "7d": 7, "30d": 30, "90d": 90}` (jours) ; `ADMIN_TIMEZONE` lu dans l'env, défaut `"America/Toronto"`.
  - `overview(...) -> dict` : `visits`, `visits_prev`, `median_visit_ms`, `searches_started`, `searches_blocked`, `questions_asked`, `questions_unanswered`, `status` (incident `error` ou `warning` le plus récent des dernières 24 h, ou `None`).
  - `visits_per_day(...) -> list[tuple[date, int]]` — jours du fuseau, jours sans visite = 0, dans l'ordre.
  - `incidents_timeline(...) -> list[dict]` (jour, type, gravité, nombre) pour les repères sur la courbe.
  - `top_pages(...)`, `referrers(...)`, `devices(...)`, `landing_pages(...) -> list[tuple[str, int]]` ; `recent_visits(..., limit=50) -> list[dict]`.
  - `features_table(...) -> list[dict]` : par fonctionnalité `visitors`, `avg_ms` (définitions spec §5.1), `abandon_rate` (`None` si pas d'entonnoir), `delta` vs période précédente.
  - `funnel(..., feature: str) -> list[tuple[str, int]]` — visites distinctes par étape, dans l'ordre de `FEATURES` (étapes d'échec comme `blocked`/`refused` à part : `funnel_failures(...)`).
  - `incident_groups(..., severity: str | None, kind: str | None) -> list[dict]` (empreinte, gravité, nombre, première, dernière, `open` = dernière < 24 h) ; `journal(conn, limit=200) -> list[dict]`.

- [ ] **Step 1: Write the failing tests** (base remplie par une fixture déterministe) : visites comptées sur 7 j et période précédente ; médiane sur 3 durées ; **visite à 23 h 30 heure de Toronto = 04 h 30 UTC le lendemain → comptée le jour local** (Review Focus) ; jours vides = 0 ; entonnoir `nl_question` 140/118/101/64 ; abandon = 1 − (succès / début) ; `features_table` sans données → liste vide (pas d'erreur) ; `incident_groups` regroupe par empreinte et marque `open`.
- [ ] **Step 2: Run** `python -m pytest tests/web/test_analytics_queries.py -v` — Expected: FAIL.
- [ ] **Step 3: Implement** en SQL (agrégats côté SQLite, conversion de fuseau en Python sur les instants).
- [ ] **Step 4: Run** — Expected: PASS.
- [ ] **Step 5: Commit** — `feat(analytics): requêtes du tableau de bord (fuseau local, entonnoirs, abandon)`

### Task 9: Page admin — mise en page, Vue d'ensemble et Visites

**Files:**
- Create: `web/admin/routes.py`, `web/templates/admin_base.html`, `admin_overview.html`, `admin_visits.html`, `web/static/css/admin.css` (si le CSS du site ne suffit pas)
- Modify: `web/main.py` si besoin
- Test: `tests/web/test_admin_pages.py`

**Interfaces:**
- Consumes: Task 7 (`require_admin`), Task 8 (requêtes), `web.charts.chart_context`, `render(..., no_tracking=True)`.
- Produces : `GET /admin?period=7d` (Vue d'ensemble), `GET /admin/visits?period=…` ; période invalide → `7d`. Mise en page selon la maquette B (spec §8) : barre du haut (nom + « Admin », 4 vues, période, « updated … ago », bouton Log out), ligne d'état, 4 relevés avec évolution, visites par jour **avec repères d'incidents** (ECharts `markLine`), incidents récents, « Where time goes », pages et provenance ; vue Visites : visites/jour, répartition des durées, pages d'arrivée, pages vues, provenance, appareils, 50 dernières visites. Chaque bloc : titre + phrase d'explication + état vide (« No visits in this period yet »).

- [ ] **Step 1: Write the failing tests** : sans connexion → 303 ; connecté, base vide → 200 avec les états vides et sans « 0 % » trompeur (Review Focus) ; base remplie → les chiffres de la fixture Task 8 apparaissent ; `period=abc` → page 7 j ; aucune page admin n'inclut `track.js` ; les graphiques passent par `chart_context` (`class="chart-data"`).
- [ ] **Step 2: Run** `python -m pytest tests/web/test_admin_pages.py -v` — Expected: FAIL.
- [ ] **Step 3: Implement**.
- [ ] **Step 4: Run** — Expected: PASS ; puis vérification visuelle avec le skill de design : `node "$HOME/.claude/skills/design-taste-frontend/scripts/look.mjs" <page rendue en HTML statique> --kind dashboard` et correction de ses remarques.
- [ ] **Step 5: Commit** — `feat(admin): vue d'ensemble et vue Visites`

### Task 10: Page admin — Fonctionnalités, Incidents et journal, « ne pas compter ce navigateur »

**Files:**
- Create: `web/templates/admin_features.html`, `_admin_funnel.html`, `admin_incidents.html`, `web/static/js/admin.js`
- Modify: `web/admin/routes.py`
- Test: `tests/web/test_admin_pages.py`

**Interfaces:**
- Consumes: Task 8, Task 9 (`admin_base.html`).
- Produces : `GET /admin/features?period=…` (tableau `features_table`, une ligne cliquable charge en HTMX `GET /admin/features/funnel?feature=…&period=…` → `_admin_funnel.html` avec l'entonnoir et les échecs à part ; fonctionnalité inconnue → 404) ; `GET /admin/incidents?period=…&severity=…&kind=…` (groupes + journal brut 200 lignes, valeurs de filtre hors liste ignorées) ; interrupteur « Don't count this browser » dans la barre du haut, géré par `admin.js` (`localStorage["pms_no_track"]`), état affiché correctement au chargement.

- [ ] **Step 1: Write the failing tests** : tableau avec toutes les fonctionnalités ayant des données ; entonnoir `nl_question` aux bons nombres ; `feature=../x` → 404 ; filtre `severity=error` ; journal limité à 200 lignes ; base vide → états vides (Review Focus) ; l'interrupteur est présent et `admin.js` versionné.
- [ ] **Step 2: Run** — Expected: FAIL.
- [ ] **Step 3: Implement**.
- [ ] **Step 4: Run** — Expected: PASS ; `look.mjs` comme en Task 9.
- [ ] **Step 5: Commit** — `feat(admin): vues Fonctionnalités (entonnoirs) et Incidents et journal`

### Task 11: Déploiement et documentation

**Files:**
- Modify: `deploy/docker-compose.yml` (volume `analytics:/app/analytics` pour `web`, déclaré en bas), `Dockerfile` (`mkdir -p analytics` + propriétaire `app`, comme `sessions` et `logs`), `deploy/.env.example` (`NTFY_URL`, `NTFY_TOPIC`, `ADMIN_PASSWORD_HASH`, `ADMIN_TIMEZONE`, avec commentaires), `deploy/README.md`, `CLAUDE.md` (structure `web/analytics/`, `web/admin/`, variables, Historique 2026-12-30 « Page admin et mesure d'audience »), `README.md` (fonctionnalité admin en une phrase, sans mention d'IA)
- Test: `tests/web/test_deploy_config.py`

- [ ] **Step 1: Write the failing tests** : le volume `analytics` est monté sur `/app/analytics` pour `web` et déclaré ; le `Dockerfile` crée `analytics` avec le bon propriétaire ; `.env.example` liste les 4 variables et toujours pas `SCRAPINGBEE_API_KEY=` ; aucune ligne de `Dockerfile`/compose ne contient de `\n` littéral.
- [ ] **Step 2: Run** `python -m pytest tests/web/test_deploy_config.py -v` — Expected: FAIL.
- [ ] **Step 3: Implement** config et documentation.
- [ ] **Step 4: Run** `python -m pytest -q && python -m ruff check .` — Expected: tout vert.
- [ ] **Step 5: Commit, PR (avec l'accord de l'utilisateur)** — `feat(deploy): volume des mesures, variables ntfy et admin, documentation` ; avant le merge : le propriétaire lance `python -m web.admin_password` et met `ADMIN_PASSWORD_HASH`, `NTFY_TOPIC` (sujet aléatoire généré sur le serveur) dans `/opt/pickmysupplier/deploy/.env` ; image construite et vérifiée sur le serveur (comme pour la PR 4) ; après le déploiement : connexion admin réelle par le propriétaire, notification ntfy reçue sur son téléphone.
