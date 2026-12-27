# Refonte du site (FastAPI + HTMX) — plan d'implémentation

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Remplacer l'interface Streamlit de PickMySupplier par un site FastAPI + Jinja2 + HTMX au style « clair et professionnel », migré page par page sans toucher au cœur Python.

**Architecture:** Le cœur `sourcing_intel_cli/` reçoit quelques ajouts purs et testés (classement « meilleurs choix », solde de crédits, traitement page par page, lecture/écriture sans Streamlit). Un nouveau paquet `web/` (FastAPI, un seul processus Uvicorn) sert les pages ; les relevés tournent dans des threads et l'état vit en mémoire, les données en SQLite sous `sessions/<session_id>/` comme aujourd'hui. Caddy route `/classic/*` vers Streamlit et le reste vers le nouveau site jusqu'au retrait de Streamlit.

**Tech Stack:** Python 3.12.12, FastAPI, Uvicorn, Jinja2, python-multipart, itsdangerous, HTMX 2 (fichier vendu), ECharts 5.6.0 (fichier vendu), CSS à la main, pandas/SQLModel existants, pytest + `fastapi.testclient`.

**Spec:** `docs/superpowers/specs/2026-12-26-site-redesign-fastapi-design.md`

## Global Constraints

- Indentation par **tabulations** ; docstrings **Sphinx/reST** (`:param x:`, `:type x:`, `:return:`, `:rtype:`) ; type hints sur toutes les signatures ; logs via `loguru.logger`, jamais `print`.
- Dépendances épinglées en **`==`** dans `requirements.txt` (jamais `>=`).
- Toujours `python -m pytest` et `python -m ruff check .` (jamais `pytest` / `ruff` seuls).
- Jamais « Alibaba » dans un nom de fichier, de variable, un commentaire, ni dans les textes du site (dire « B2B marketplace »).
- Site **en anglais seul**, `<html lang="en">`.
- Palette : texte `#0f172a`, secondaire `#64748b`, bordures `#e2e8f0`, fond de cartes `#f8fafc`, accent `#0f766e`, accent clair `#14b8a6` ; police Inter, chiffres en IBM Plex Mono.
- Pied de page sur toutes les pages : `Portfolio project — not affiliated with any marketplace.`
- Clé ScrapingBee du visiteur : **mémoire serveur uniquement** — jamais sur disque, dans un journal, une URL du site, ni renvoyée au navigateur (affichage `•••• ` + 4 derniers caractères).
- `SCRAPINGBEE_API_KEY` jamais dans `deploy/.env` du VPS.
- Aucune fonction commerciale (comptes payants, abonnement, paiement).
- Commits : messages en français style conventionnel (`feat(web): …`), **sans** ligne `Co-Authored-By` ni mention d'IA. Une PR par phase ; merge seulement avec l'accord explicite de l'utilisateur.
- Après chaque modification de code : `graphify update .`.

## Review Focus

- **Mots-clés tordus** (`"!!!"`, 500 caractères, `"../../etc"`) : le relevé tourne dans un dossier sûr (`slugify` + `safe_child`), jamais d'erreur 500 — test dans Task 12.
- **Relancer les mêmes mots-clés** : l'acheteur attend une recherche neuve, pas l'ancienne mélangée à la nouvelle — la base de ce slug est supprimée avant le relevé ; test dans Task 12.
- **Quantité / note saisies invalides** (`abc`, `-5`, `0`, vide, `1e12`) : filtre ignoré, message sous le champ, jamais d'erreur 500 — test dans Task 9.
- **Clé collée avec espaces ou retour à la ligne** : nettoyée avant usage et avant l'affichage `•••• XXXX` — test dans Task 12.
- **Suivi d'un relevé inconnu** (conteneur redémarré, onglet resté ouvert) : le fragment dit que la recherche a été interrompue, pointe vers Explore, et arrête l'interrogation (HTTP 286) — test dans Task 14.

---

## Phase 0 — Préparer le cœur (aucun changement visible)

### Task 1: MOQ inconnue = valeur manquante

**Files:**
- Modify: `sourcing_intel_cli/data_coverage.py` (`RATING_COLUMNS` l.24, `FIELD_LABELS` l.37, `mark_missing_values` l.91, `unavailable_columns` l.115, `missing_share` l.144)
- Test: `tests/test_data_coverage.py`

**Interfaces:**
- Produces: constante `ZERO_MEANS_MISSING: tuple[str, ...] = (*RATING_COLUMNS, "minimum_to_order")` ; `FIELD_LABELS["minimum_to_order"] = "minimum order quantity (MOQ)"`. `mark_missing_values`, `unavailable_columns`, `missing_share` traitent `minimum_to_order` comme une note (≤ 0 → NaN).

- [ ] **Step 1: Write the failing tests** (dans `TestMarkMissingValues` / `TestMissingShare`, avec `_scraped_df()` auquel on ajoute `"minimum_to_order": [2.0, 0.0, 100.0, 1.0]`)

```python
def test_unknown_moq_becomes_missing(self):
	df = mark_missing_values(_scraped_df())
	assert math.isnan(df.loc[1, "minimum_to_order"])
	assert df.loc[2, "minimum_to_order"] == 100.0

def test_reports_partially_blank_moq(self):
	share = missing_share(mark_missing_values(_scraped_df()))
	assert share["minimum_to_order"] == pytest.approx(0.25)
```

- [ ] **Step 2: Run** `python -m pytest tests/test_data_coverage.py -v` — Expected: 2 FAIL (KeyError / pas NaN).
- [ ] **Step 3: Implement** — `ZERO_MEANS_MISSING` remplace `RATING_COLUMNS` dans les trois fonctions ; ajouter le libellé. Vérifier que `demo_data.py` (MOQ ∈ {1,5,10,20,50,100}) n'est pas affecté.
- [ ] **Step 4: Run** `python -m pytest -q` — Expected: tout PASS (dont `test_complete_dataset_has_nothing_unavailable`).
- [ ] **Step 5: Commit** — `fix(data): une MOQ absente (0) devient une valeur manquante`

### Task 2: Classement « meilleurs choix » (`best_picks.py`)

**Files:**
- Create: `sourcing_intel_cli/best_picks.py`
- Test: `tests/test_best_picks.py`

**Interfaces:**
- Consumes: DataFrame issu de `mark_missing_values` (colonnes `min_price`, `minimum_to_order`, `review_score`, `review_count`, `supplier_name`, `short_name`).
- Produces:
  - `RATING_COLUMN = "review_score"`
  - `@dataclass(frozen=True) class OfferFilter: quantity: int | None = None; min_rating: float | None = None; show_unrated: bool = False; show_unknown_moq: bool = False`
  - `@dataclass(frozen=True) class FilterResult: offers: pd.DataFrame; hidden_unrated: int; hidden_unknown_moq: int; excluded_by_moq: int`
  - `filter_offers(df: pd.DataFrame, flt: OfferFilter) -> FilterResult` — trié par `min_price` croissant.
  - `@dataclass(frozen=True) class Pick: key: str; label: str; rule: str; row: pd.Series`
  - `best_picks(offers: pd.DataFrame) -> list[Pick]`
  - `coverage(df: pd.DataFrame) -> dict[str, float]` → `{"ratings": share_non_nan, "moq": share_non_nan}`
  - `parse_quantity(raw: str | None) -> tuple[int | None, str | None]` et `parse_min_rating(raw: str | None) -> tuple[float | None, str | None]` → (valeur, message d'erreur anglais ou None).

Règles (spec §5.4) :
- `quantity` fixée : MOQ > quantité → exclue (`excluded_by_moq`) ; MOQ NaN → masquée sauf `show_unknown_moq` (`hidden_unknown_moq`).
- `min_rating` fixée : note < min → exclue ; note NaN → masquée sauf `show_unrated` (`hidden_unrated`).
- `best_picks` : vide si `offers` vide. Toujours `cheapest` (label `"Cheapest"`, rule `"Lowest price"`). S'il existe au moins une note : `best_rated` (`"Best rated"`, tri note ↓, `review_count` ↓, `min_price` ↑) et `best_balance` (`"Best balance"`, rule `"Cheapest among the better-rated half"`, offres notées avec note ≥ médiane, la moins chère ; égalité : note ↓ puis `review_count` ↓). Sinon : `lowest_moq` (`"Lowest MOQ"`, MOQ connue la plus basse, égalité `min_price` ↑), absent si aucune MOQ connue.
- `parse_quantity` : entier 1…1 000 000 000 sinon `(None, "Enter a whole number of units, e.g. 200.")` ; vide → `(None, None)`. `parse_min_rating` : 0…5 sinon `(None, "Enter a rating between 0 and 5.")`.

- [ ] **Step 1: Write the failing tests** — fixture `_offers()` : 5 offres (prix 5.80/6.47/15.99/3.20/4.00 ; MOQ 100/2/1/NaN/1000 ; note 4.6/4.9/NaN/4.5/4.8 ; avis 10/121/0/10/3).

```python
def test_quantity_excludes_higher_moq_and_hides_unknown():
	r = filter_offers(_offers(), OfferFilter(quantity=200))
	assert list(r.offers["min_price"]) == [5.80, 6.47, 15.99]
	assert r.excluded_by_moq == 1 and r.hidden_unknown_moq == 1

def test_show_unknown_moq_keeps_it():
	r = filter_offers(_offers(), OfferFilter(quantity=200, show_unknown_moq=True))
	assert 3.20 in list(r.offers["min_price"]) and r.hidden_unknown_moq == 0

def test_min_rating_hides_unrated_and_counts_them():
	r = filter_offers(_offers(), OfferFilter(min_rating=4.6))
	assert list(r.offers["min_price"]) == [4.00, 5.80, 6.47]
	assert r.hidden_unrated == 1

def test_no_filter_keeps_everything_sorted_by_price():
	r = filter_offers(_offers(), OfferFilter())
	assert list(r.offers["min_price"]) == [3.20, 4.00, 5.80, 6.47, 15.99]

def test_picks_with_ratings():
	picks = {p.key: p for p in best_picks(filter_offers(_offers(), OfferFilter()).offers)}
	assert set(picks) == {"cheapest", "best_rated", "best_balance"}
	assert picks["cheapest"].row["min_price"] == 3.20
	assert picks["best_rated"].row["review_score"] == 4.9
	# notes 4.5/4.6/4.8/4.9 -> médiane 4.7 -> {4.8 à 4.00, 4.9 à 6.47} -> 4.00
	assert picks["best_balance"].row["min_price"] == 4.00

def test_picks_without_any_rating():
	df = _offers().assign(review_score=float("nan"))
	keys = [p.key for p in best_picks(df)]
	assert keys == ["cheapest", "lowest_moq"]

def test_picks_empty():
	assert best_picks(_offers().iloc[0:0]) == []

def test_best_rated_tie_breaks_on_review_count():
	df = _offers().assign(review_score=4.9)
	pick = next(p for p in best_picks(df) if p.key == "best_rated")
	assert pick.row["review_count"] == 121

def test_coverage():
	assert coverage(_offers()) == {"ratings": pytest.approx(0.8), "moq": pytest.approx(0.8)}

@pytest.mark.parametrize("raw", ["abc", "-5", "0", "1e12", "2.5"])
def test_parse_quantity_rejects(raw):
	assert parse_quantity(raw) == (None, "Enter a whole number of units, e.g. 200.")

def test_parse_quantity_accepts_and_blank():
	assert parse_quantity(" 200 ") == (200, None) and parse_quantity("") == (None, None)

@pytest.mark.parametrize("raw,expected", [("4.5", (4.5, None)), ("", (None, None)), ("7", (None, "Enter a rating between 0 and 5."))])
def test_parse_min_rating(raw, expected):
	assert parse_min_rating(raw) == expected
```

- [ ] **Step 2: Run** `python -m pytest tests/test_best_picks.py -v` — Expected: FAIL (`ModuleNotFoundError`).
- [ ] **Step 3: Implement** `sourcing_intel_cli/best_picks.py` (pandas pur, ne modifie pas l'entrée).
- [ ] **Step 4: Run** `python -m pytest tests/test_best_picks.py -v` — Expected: PASS.
- [ ] **Step 5: Commit** — `feat(core): classement des offres (quantité, note) et cartes « meilleurs choix »`

### Task 3: Solde de crédits ScrapingBee

**Files:**
- Create: `sourcing_intel_cli/scrapingbee_usage.py`
- Test: `tests/test_scrapingbee_usage.py`

**Interfaces:**
- Consumes: `ScrapingBeeKeyError(message, reason)` de `proxies_providers.py`.
- Produces:
  - `USAGE_ENDPOINT = "https://app.scrapingbee.com/api/v1/usage"`
  - `@dataclass(frozen=True) class CreditBalance: max_credits: int; used_credits: int` + propriété `remaining -> int` (jamais < 0).
  - `fetch_credit_balance(api_key: str, *, opener: Callable[..., Any] = urllib.request.urlopen, timeout: float = 5.0) -> CreditBalance` — `urllib` stdlib (pas de nouvelle dépendance). 401 → `ScrapingBeeKeyError(reason="quota")` si le corps contient « limit reached », sinon `reason="invalid"` (même règle que `_QUOTA_REACHED`). Toute autre erreur réseau → `RuntimeError("Could not reach ScrapingBee")`. **Ne journalise jamais l'URL** (elle contient la clé).

- [ ] **Step 1: Write the failing tests** — faux `opener` qui renvoie un objet avec `.read()` / lève `urllib.error.HTTPError`.

```python
def test_balance_from_usage_json():
	body = b'{"max_api_credit": 1000, "used_api_credit": 410, "max_concurrency": 5}'
	b = fetch_credit_balance("k", opener=_fake(body))
	assert (b.max_credits, b.used_credits, b.remaining) == (1000, 410, 590)

def test_401_invalid_key():
	with pytest.raises(ScrapingBeeKeyError) as e:
		fetch_credit_balance("k", opener=_http_error(401, b"Invalid api key"))
	assert e.value.reason == "invalid"

def test_401_quota():
	with pytest.raises(ScrapingBeeKeyError) as e:
		fetch_credit_balance("k", opener=_http_error(401, b"Monthly API calls limit reached: 1000"))
	assert e.value.reason == "quota"

def test_key_never_logged(caplog_loguru):
	fetch_credit_balance("SECRETKEY123", opener=_fake(b'{"max_api_credit":1,"used_api_credit":0}'))
	assert "SECRETKEY123" not in caplog_loguru.text
```
(`caplog_loguru` : fixture locale qui ajoute un sink loguru vers une liste.)

- [ ] **Step 2: Run** `python -m pytest tests/test_scrapingbee_usage.py -v` — Expected: FAIL.
- [ ] **Step 3: Implement** `scrapingbee_usage.py` (URL construite avec `urlencode({"api_key": api_key})`).
- [ ] **Step 4: Run** — Expected: PASS. Puis **vrai appel** : `python -c "from sourcing_intel_cli import SCRAPINGBEE_API_KEY as k; from sourcing_intel_cli.scrapingbee_usage import fetch_credit_balance as f; print(f(k).remaining)"` — Expected: un entier (590 au 2026-12-26 si rien n'a été dépensé).
- [ ] **Step 5: Commit** — `feat(core): lecture du solde de crédits ScrapingBee (appel gratuit)`

### Task 4: Relevé page par page + durée par page

**Files:**
- Modify: `sourcing_intel_cli/proxies_providers.py` (`ScrapeMode` l.68, `SCRAPE_MODES`, `_collect_html_pages` l.235, `ScrapingBeeProxyProvider.sync_scraper` l.301)
- Test: `tests/test_proxies_providers.py` (réutiliser `_StubResponse` / `_StubAPIRequest` l.36-46)

**Interfaces:**
- Produces:
  - `ScrapeMode.seconds_per_page: int` (nouveau champ, après `products_per_page`). Valeurs provisoires : `api` = 15, `html` = 90 — **remplacées par des mesures réelles dans Task 14**.
  - `PageCallback = Callable[[int, str], None]` (numéro de page 1-based, contenu brut).
  - `_collect_html_pages(..., mode: str = "api", on_page: PageCallback | None = None) -> list[str]` : appelle `on_page(n, html)` **juste après** chaque page valide, avant la suivante ; une exception levée par `on_page` interrompt le relevé (propagée).
  - `sync_scraper(..., mode: str = "api", on_page: PageCallback | None = None) -> None` : avec `on_page`, **pas** de `write_to_disk` final (c'est au rappel d'enregistrer) ; sans `on_page`, comportement actuel inchangé (Streamlit).

- [ ] **Step 1: Write the failing tests**

```python
def test_on_page_called_per_page_in_order():
	seen = []
	_collect_html_pages(_StubAPIRequest([_ok_page(1), _ok_page(2)]), "e", "k", "earbuds", 2, _NoProgress(), 0, mode="html", on_page=lambda n, h: seen.append(n))
	assert seen == [1, 2]

def test_captcha_on_page_2_after_page_1_was_delivered():
	seen = []
	with pytest.raises(TargetSiteBlockedError):
		_collect_html_pages(_StubAPIRequest([_ok_page(1), _captcha_page()]), "e", "k", "earbuds", 2, _NoProgress(), 0, mode="html", on_page=lambda n, h: seen.append(n))
	assert seen == [1]

def test_every_mode_has_seconds_per_page():
	assert all(m.seconds_per_page > 0 for m in SCRAPE_MODES.values())
```
(Adapter les helpers `_ok_page` / `_captcha_page` / `_NoProgress` à ceux qui existent déjà dans le fichier.)

- [ ] **Step 2: Run** `python -m pytest tests/test_proxies_providers.py -v` — Expected: 3 FAIL.
- [ ] **Step 3: Implement** les deux paramètres et le champ.
- [ ] **Step 4: Run** `python -m pytest -q` — Expected: tout PASS (les tests Streamlit/AppTest existants inchangés).
- [ ] **Step 5: Commit** — `feat(scraper): rappel par page (on_page) pour garder les pages déjà relevées`

### Task 5: Lecture et écriture sans Streamlit (`explore_data.py`, `ingest.py`)

**Files:**
- Create: `sourcing_intel_cli/explore_data.py`, `sourcing_intel_cli/ingest.py`
- Modify: `app.py:105-176` (les fonctions déplacées deviennent de minces enveloppes `st.cache_*` qui appellent le cœur)
- Test: `tests/test_explore_data.py`, `tests/test_ingest.py`

**Interfaces:**
- Consumes: `run_quality_checks`, `write_quality_report`, `summarize_product_names`, `create_db_engine`, `save_all_changes`, `add_suppliers_to_db`, `add_products_to_db`, `PageParser`, `write_to_disk`, `generate_demo_data`, `DB_PREFIX`.
- Produces:
  - `explore_data.load_products_with_suppliers(db_path: Path) -> pd.DataFrame` — même requête que `app.py`, **plus `ORDER BY Product.id`** (ordre d'arrivée, utilisé par le suivi progressif) ; DataFrame vide si le fichier n'existe pas.
  - `explore_data.load_world_geojson() -> dict` (avec `functools.lru_cache(maxsize=1)`).
  - `ingest.DEMO_DB_NAME = f"{DB_PREFIX}_demo"` ; `ingest.DEMO_DB = Path(f"{DEMO_DB_NAME}.sqlite")`.
  - `@dataclass(frozen=True) class IngestResult: suppliers: int; products: int; issues: list[QualityIssue]`
  - `ingest.ingest_batch(raw_suppliers: list[SupplierDict], raw_products: list[ProductDict], db_name: str, report_path: Path | None = None) -> IngestResult` — qualité → noms courts → insertion ; aucune dépendance Streamlit ; lève l'exception d'écriture (l'appelant décide quoi afficher).
  - `ingest.ingest_page(content: str, page_number: int, save_in: Path, db_name: str, report_path: Path | None = None) -> IngestResult` — écrit la page seule dans `save_in / f"page_{page_number}"` (via `write_to_disk`), la lit avec `PageParser` sur ce sous-dossier, puis `ingest_batch`.
  - `ingest.ensure_demo_db() -> Path` — crée la base d'exemple une seule fois (verrou `threading.Lock` module), renvoie `DEMO_DB`.

- [ ] **Step 1: Write the failing tests**

```python
def test_ingest_page_from_cards_fixture(tmp_path):
	html = Path("tests/fixtures/scraped_pages_cards/page_1.html").read_text(encoding="utf-8")
	r = ingest_page(html, 1, tmp_path / "pages", str(tmp_path / "db" / "t"))
	assert r.products == 3 and r.suppliers == 2
	df = load_products_with_suppliers(tmp_path / "db" / "t.sqlite")
	assert len(df) == 3

def test_two_pages_same_supplier_link_to_one_row(tmp_path):
	html = Path("tests/fixtures/scraped_pages_cards/page_1.html").read_text(encoding="utf-8")
	ingest_page(html, 1, tmp_path / "p", str(tmp_path / "db" / "t"))
	ingest_page(html.replace("Pro X", "Pro Y"), 2, tmp_path / "p", str(tmp_path / "db" / "t"))
	df = load_products_with_suppliers(tmp_path / "db" / "t.sqlite")
	assert df["supplier_name"].nunique() == 2 and len(df) == 4

def test_rows_come_back_in_insertion_order(tmp_path):
	...  # ingère page 1 puis page 2 ; les 3 premières lignes sont celles de la page 1

def test_missing_db_gives_empty_frame(tmp_path):
	assert load_products_with_suppliers(tmp_path / "nope.sqlite").empty

def test_ensure_demo_db_is_idempotent(tmp_path, monkeypatch):
	monkeypatch.chdir(tmp_path)
	first = ensure_demo_db(); n = len(load_products_with_suppliers(first))
	ensure_demo_db()
	assert len(load_products_with_suppliers(first)) == n > 0
```
(Patcher `summarize_product_names` pour ne pas appeler Groq : `monkeypatch.setattr("sourcing_intel_cli.ingest.summarize_product_names", lambda names: {n: n for n in names})`. Vérifier les comptes exacts du fixture en lançant le test : 3 cartes valides, 1 malformée.)

- [ ] **Step 2: Run** `python -m pytest tests/test_explore_data.py tests/test_ingest.py -v` — Expected: FAIL (modules absents).
- [ ] **Step 3: Implement** les deux modules ; dans `app.py`, `load_products_with_suppliers` = `st.cache_data(explore_data.load_products_with_suppliers)` et `_load_world_geojson` appelle `explore_data.load_world_geojson`. `_validate_and_insert` et `_open_demo` de `app.py` restent tels quels (supprimés en Phase 4).
- [ ] **Step 4: Run** `python -m pytest -q && python -m ruff check .` — Expected: tout PASS. Lancer `python -m streamlit run app.py`, ouvrir Explore sur la démo : graphiques identiques.
- [ ] **Step 5: Commit** — `refactor(core): lecture et insertion sans Streamlit (explore_data, ingest)`

---

## Phase 1 — Squelette, Accueil, Help, mise en ligne (PR 1)

### Task 6: Squelette du site

**Files:**
- Create: `web/__init__.py`, `web/main.py`, `web/sessions.py`, `web/templates/base.html`, `web/static/css/site.css`, `web/static/vendor/htmx-2.0.4.min.js`, `web/static/vendor/echarts-5.6.0.min.js`
- Modify: `requirements.txt`
- Test: `tests/web/test_skeleton.py`, `tests/web/conftest.py`

**Interfaces:**
- Produces:
  - `web.main.create_app(*, secret_key: str | None = None) -> FastAPI` ; module-level `app = create_app()` (lit `WEB_SECRET_KEY`, sinon clé aléatoire au démarrage + avertissement loguru).
  - `GET /health` → `{"status": "ok"}`.
  - `web.sessions.session_id(request: Request) -> str` (dépendance FastAPI) : id hex 12 caractères dans la session Starlette (`SessionMiddleware`, cookie `pms_session`, `https_only` si `WEB_HTTPS_ONLY=1`, `same_site="lax"`).
  - `web.sessions.csrf_token(request: Request) -> str` = HMAC-SHA256(secret, session_id) hex ; `web.sessions.require_csrf` (dépendance) : compare le champ de formulaire `csrf_token` ou l'en-tête `X-CSRF-Token` avec `hmac.compare_digest`, sinon 403.
  - `web.main.templates` (`Jinja2Templates`, autoescape) ; contexte commun : `csrf_token`, `nav_active`.
  - `base.html` : `<html lang="en">`, nav `PickMySupplier · Explore · Search · Help` (liens provisoires `/classic/explore`, `/classic/scraper`), bloc `credits` vide, `<body hx-headers='{"X-CSRF-Token": "…"}'>`, pied de page exact (Global Constraints), HTMX et ECharts chargés depuis `/static/vendor/`.
  - `site.css` : variables `:root` de la palette, mise en page ≤ 1100 px, tableau défilant dans `.table-wrap`.
- `tests/web/conftest.py` : fixture `client` = `TestClient(create_app(secret_key="test"))` avec un attribut `client.csrf` (jeton de sa session, lu après un premier `GET /help`) et `monkeypatch.chdir(tmp_path)` pour que `sessions/` et la base d'exemple soient créés dans un dossier temporaire ; `client_a` / `client_b` = deux clients distincts (deux sessions).
- Dépendances ajoutées en `==` (dernières stables au moment de l'ajout, vérifiées avec `pip index versions <paquet>`) : `fastapi`, `uvicorn`, `jinja2`, `python-multipart`, `itsdangerous`, et `httpx` dans `requirements-dev.txt` (requis par `TestClient`).
- Fichiers vendus : télécharger depuis jsDelivr les versions exactes (htmx.org@2.0.4, echarts@5.6.0) et vérifier leur SHA-384 contre celui publié par jsDelivr ; noter la source et le hash en commentaire d'en-tête dans `web/static/vendor/README.md`.

- [ ] **Step 1: Write the failing tests**

```python
def test_health(client):
	assert client.get("/health").json() == {"status": "ok"}

def test_session_cookie_is_httponly_lax(client):
	r = client.get("/help")
	cookie = r.headers["set-cookie"]
	assert "pms_session=" in cookie and "httponly" in cookie.lower() and "samesite=lax" in cookie.lower()

def test_csrf_rejected_without_token(client):
	assert client.post("/_csrf-probe").status_code == 403

def test_footer_and_lang(client):
	html = client.get("/help").text
	assert '<html lang="en">' in html
	assert "Portfolio project — not affiliated with any marketplace." in html
```
(`/_csrf-probe` : route POST de test enregistrée par la fixture `client` seulement ; `/help` existe dès ce task avec un contenu minimal, complété en Task 7.)

- [ ] **Step 2: Run** `python -m pytest tests/web -v` — Expected: FAIL.
- [ ] **Step 3: Implement** squelette, sessions, CSRF, base, CSS, fichiers vendus.
- [ ] **Step 4: Run** `python -m pytest -q && python -m ruff check .` — Expected: PASS. `python -m uvicorn web.main:app --reload` puis ouvrir http://localhost:8000/help : pied de page, nav, police.
- [ ] **Step 5: Commit** — `feat(web): squelette FastAPI (sessions, CSRF, gabarit de base, style clair)`

### Task 7: Pages Accueil et Help

**Files:**
- Create: `web/routes/pages.py`, `web/charts.py`, `web/static/js/charts.js`, `web/templates/home.html`, `web/templates/help.html`, `web/templates/_chart.html`
- Modify: `web/main.py` (inclure le routeur)
- Test: `tests/web/test_pages.py`, `tests/web/test_charts.py`

**Interfaces:**
- Consumes: `ensure_demo_db`, `load_products_with_suppliers`, `mark_missing_values`, `build_histogram_option`, `build_map_option`, `build_scatter_option`, `load_world_geojson`, `SCRAPE_MODES` (dont `seconds_per_page`, `credits_per_page`).
- Produces:
  - `web.charts.LIGHT_SERIES_COLORS = ["#0f766e", "#14b8a6", "#0f172a", "#64748b"]`
  - `web.charts.light_option(option: dict) -> dict` — copie profonde ; remplace `color`, met `textStyle.color = "#0f172a"`, et pour une carte `visualMap.inRange.color = ["#e2e8f0", "#0f766e"]`.
  - `web.charts.chart_context(option: dict, *, height: int = 420, map_name: str | None = None) -> dict` → `{"option": light_option(option), "height": height, "map_name": map_name}` pour `_chart.html`, qui émet `<div class="chart" style="height:{{height}}px"></div><script type="application/json" class="chart-data">{{ payload | tojson }}</script>`.
  - `GET /world.json` → GeoJSON (en-tête `Cache-Control: public, max-age=86400`).
  - `charts.js` : pour chaque `.chart-data`, `echarts.init(div)` (thème clair par défaut), enregistre la carte via `fetch('/world.json')` si `map_name`, `setOption`, redimensionnement.
  - `GET /` : promesse, 2 boutons (`Start a search` → `/classic/scraper`, `See an example (free)` → `/classic/explore`), « How it works » (durées et crédits tirés de `SCRAPE_MODES`, format « ~1 min 30 s / page · 75 credits »), « What we collect » (liste unique ; « depends on mode » sur badge vérifié, certifications, product/shipping/service ratings), 3 miniatures (prix, carte des pays, note vs nombre d'avis) sur la démo, chacune liée à l'exemple.
  - `GET /help` : contenu de `app.py::page_aide` réécrit (clé gratuite, deux modes, champs, « No reviews yet », « MOQ unknown », cartes meilleurs choix, unité de MOQ supposée en pièces).
- Textes : jamais « Alibaba ».

- [ ] **Step 1: Write the failing tests**

```python
def test_home_shows_modes_and_example_links(client):
	html = client.get("/").text
	assert "See an example (free)" in html and "Start a search" in html
	assert f'{SCRAPE_MODES["html"].credits_per_page} credits' in html
	assert html.count('class="chart-data"') == 3

def test_light_option_recolors_without_mutating():
	opt = {"color": ["#5b8ff9"], "series": [{"type": "bar"}]}
	out = light_option(opt)
	assert out["color"][0] == "#0f766e" and opt["color"] == ["#5b8ff9"]

def test_chart_payload_cannot_close_script_tag(client_with_evil_demo):
	html = client_with_evil_demo.get("/").text
	assert "</script><img" not in html

def test_no_brand_name_in_pages(client):
	for path in ("/", "/help"):
		assert "alibaba" not in client.get(path).text.lower()
```
(`client_with_evil_demo` : démo dont un fournisseur s'appelle `</script><img src=x onerror=alert(1)>`.)

- [ ] **Step 2: Run** `python -m pytest tests/web -v` — Expected: FAIL.
- [ ] **Step 3: Implement** routes, gabarits, `charts.py`, `charts.js`.
- [ ] **Step 4: Verify** — `python -m pytest -q` PASS ; dans un vrai navigateur sur `uvicorn` : les 3 miniatures s'affichent en couleurs claires. **Contrôle XSS des infobulles** : démo avec un nom de fournisseur `<img src=x onerror=console.log('XSS')>`, survoler la barre / le point / le pays, lire la console. Si `XSS` apparaît : ajouter `"renderMode": "richText"` dans le `tooltip` de `light_option` (et retester jusqu'à absence du message).
- [ ] **Step 5: Commit** — `feat(web): pages Accueil et Help, graphiques ECharts en thème clair`

### Task 8: Mise en ligne de la phase 1 (Streamlit sous `/classic`)

**Files:**
- Modify: `app.py:1026-1029` (`st.Page(..., url_path="explore")`, `url_path="scraper"`, `url_path="help"`), `Dockerfile`, `deploy/docker-compose.yml`, `deploy/caddy/Caddyfile`, `deploy/.env.example`, `deploy/README.md`
- Test: `tests/web/test_deploy_config.py`

**Interfaces:**
- Produces:
  - Image unique ; `Dockerfile` : `EXPOSE 8501 8000`, pas de `HEALTHCHECK` global (déplacé dans compose), `CMD` par défaut = Uvicorn `python -m uvicorn web.main:app --host 0.0.0.0 --port 8000 --proxy-headers --forwarded-allow-ips=*`.
  - compose : service `web` (port 8000, healthcheck `http://localhost:8000/health`) et service `classic` (même image, commande Streamlit actuelle + `--server.baseUrlPath=classic`, healthcheck `http://localhost:8501/classic/_stcore/health`) ; les deux montent `sessions` et `logs` ; `caddy` dépend des deux.
  - Caddyfile : `handle /classic* { reverse_proxy classic:8501 }` puis `handle { reverse_proxy web:8000 }`, en-têtes de sécurité inchangés.
  - `deploy/.env.example` : `WEB_SECRET_KEY=` (générer avec `python -c "import secrets; print(secrets.token_hex(32))"`) et `WEB_HTTPS_ONLY=1`.

- [ ] **Step 1: Write the failing test** — lecture texte des fichiers de déploiement :

```python
def test_caddy_routes_classic_then_web():
	c = Path("deploy/caddy/Caddyfile").read_text()
	assert c.index("handle /classic*") < c.index("reverse_proxy web:8000")

def test_compose_has_web_and_classic_with_healthchecks():
	y = Path("deploy/docker-compose.yml").read_text()
	assert "baseUrlPath=classic" in y and "/classic/_stcore/health" in y and "localhost:8000/health" in y

def test_env_example_never_lists_scrapingbee_key():
	assert "SCRAPINGBEE_API_KEY=" not in Path("deploy/.env.example").read_text()
```

- [ ] **Step 2: Run** `python -m pytest tests/web/test_deploy_config.py -v` — Expected: FAIL.
- [ ] **Step 3: Implement** les fichiers ; `deploy/README.md` : nouvelle variable `WEB_SECRET_KEY` à créer sur le serveur **avant** le merge.
- [ ] **Step 4: Verify** — `python -m pytest -q && python -m ruff check .` PASS ; en local : `streamlit run app.py --server.baseUrlPath=classic` + `uvicorn` ; http://localhost:8501/classic/explore s'ouvre sur Explore.
- [ ] **Step 5: Commit, PR, déploiement** — commit `feat(deploy): nouveau site à la racine, Streamlit sous /classic` ; `graphify update .` ; pousser la branche, ouvrir la **PR 1** ; demander à l'utilisateur d'ajouter `WEB_SECRET_KEY` et `WEB_HTTPS_ONLY=1` dans `/opt/pickmysupplier/deploy/.env` (ou le faire par SSH avec son accord) ; merge **seulement avec son accord** ; après le déploiement auto : `curl -s https://pickmysupplier.com/health` → `{"status":"ok"}`, `curl -sI https://pickmysupplier.com/classic/` → 200, et contrôle visuel de `/`, `/help`, `/classic/explore` dans le navigateur.

---

## Phase 2 — Explore (PR 2)

### Task 9: Page Explore — sélecteur, filtres, cartes, tableau

**Files:**
- Create: `web/routes/explore.py`, `web/templates/explore.html`, `web/templates/_explore_results.html`, `web/datasets_web.py`
- Test: `tests/web/test_explore.py`

**Interfaces:**
- Consumes: `best_picks` (Task 2), `load_products_with_suppliers` / `ensure_demo_db` (Task 5), `mark_missing_values`, `discover_databases`, `dataset_label`, `safe_child`, `session_id`.
- Produces:
  - `web.datasets_web.list_datasets(session_id: str) -> dict[str, Path]` — clé `"example"` → `DEMO_DB` (si présente) + les recherches de la session (`dataset_label`) ; une recherche appelée « example » devient `"example (your search)"`.
  - `web.datasets_web.resolve_dataset(session_id: str, key: str) -> Path | None` — `None` si la clé n'appartient pas à la session.
  - `GET /explore?dataset=<key>&quantity=&min_rating=&show_unrated=1&show_unknown_moq=1&sort=<col>&dir=asc|desc` → page complète ; même route avec en-tête `HX-Request` → seulement `_explore_results.html` (formulaire en `hx-get`, `hx-trigger="change, keyup changed delay:400ms"`, `hx-push-url="true"`).
  - `GET /explore/download?dataset=<key>` → CSV (`text/csv`, `Content-Disposition: attachment; filename="<key>.csv"`).
  - Contenu : ligne de couverture « Ratings for 82 % of offers · MOQ for 100 % » ; cartes (`Pick.label`, fournisseur, prix, note, `Pick.rule` en petit) ; liens « N unrated offers hidden — show » / « N offers with unknown MOQ hidden — show » (ajoutent le paramètre) ; « N offers need more than your quantity » (information) ; tableau (Supplier, Product = `short_name`, Price = « $5.80–7.20 », MOQ ou « MOQ unknown », Rating = « 4.6 (10) » ou « — · No reviews yet », Country, Years, Verified si la colonne est disponible) ; état vide « No offer matches these filters. Try a larger quantity or a lower minimum rating. » ; messages d'erreur de `parse_quantity` / `parse_min_rating` sous les champs.
  - Si aucune note dans le jeu : le champ Min. rating est masqué et une ligne explique « This search has no ratings, so offers can only be compared on price and MOQ. »

- [ ] **Step 1: Write the failing tests**

```python
def test_example_dataset_opens_with_cards(client):
	html = client.get("/explore?dataset=example").text
	assert "Cheapest" in html and "Best balance" in html and "Ratings for" in html

def test_quantity_filter_and_hidden_unknown_moq(client_with_dataset):
	html = client_with_dataset.get("/explore?dataset=mine&quantity=200").text
	assert "offers with unknown MOQ hidden" in html and "MOQ unknown" not in html

@pytest.mark.parametrize("raw", ["abc", "-5", "0", "1e12"])
def test_invalid_quantity_never_500(client, raw):
	r = client.get(f"/explore?dataset=example&quantity={raw}")
	assert r.status_code == 200 and "Enter a whole number of units" in r.text

def test_empty_after_filters(client):
	html = client.get("/explore?dataset=example&min_rating=5").text
	assert "No offer matches these filters" in html

def test_other_session_dataset_is_not_reachable(client_a, client_b_with_dataset):
	assert client_a.get("/explore?dataset=mine").status_code == 404

def test_htmx_request_returns_fragment_only(client):
	r = client.get("/explore?dataset=example", headers={"HX-Request": "true"})
	assert "<html" not in r.text and "Cheapest" in r.text

def test_csv_download(client):
	r = client.get("/explore/download?dataset=example")
	assert r.headers["content-type"].startswith("text/csv") and "supplier_name" in r.text
```
(`client_with_dataset` : base créée via `ingest_page` dans `sessions/<id>/db/` du client, avec une offre MOQ inconnue.)

- [ ] **Step 2: Run** `python -m pytest tests/web/test_explore.py -v` — Expected: FAIL.
- [ ] **Step 3: Implement**.
- [ ] **Step 4: Verify** — tests PASS ; navigateur : taper une quantité met à jour cartes et tableau sans rechargement, l'URL suit, retour arrière OK, affichage téléphone (fenêtre 390 px) sans défilement horizontal de page.
- [ ] **Step 5: Commit** — `feat(web): page Explore (filtres quantité/note, meilleurs choix, données manquantes)`

### Task 10: Recherche en langage naturel et graphiques sur Explore

**Files:**
- Create: `web/routes/nl.py`, `web/templates/_nl_result.html`, `web/templates/_explore_charts.html`, `web/rate_limit.py`
- Modify: `web/templates/explore.html`, `web/templates/base.html` + `web/templates/home.html` (liens Explore → `/explore`, « See an example » → `/explore?dataset=example`)
- Test: `tests/web/test_nl.py`, `tests/web/test_rate_limit.py`

**Interfaces:**
- Consumes: `build_query_spec`, `apply_query_spec`, `with_ranking_metric`, `ranking_chart`, `build_chart`, `suggest_chart_type`, `chart_data_table`, `example_questions`, `unavailable_columns`, `unavailable_fields_mentioned`, `FIELD_LABELS`, `chart_context` (Task 7).
- Produces:
  - `web.rate_limit.SlidingWindowLimiter(limit: int, window_seconds: float, clock: Callable[[], float] = time.monotonic)` avec `allow(key: str) -> bool` (thread-safe). Instance NL : `limit=30, window_seconds=3600`.
  - `POST /explore/ask` (CSRF requis) : champs `dataset`, `question`, `chart` ∈ {auto, none, histogram, bar, box, scatter, map} → fragment `_nl_result.html`. Comportements repris d'`app.py:497-602` : avertissement champ absent, « I didn't understand that question… », « No results for this question. », graphique + tableau « View chart data », erreurs Groq → message générique. Limite dépassée → « You've asked a lot of questions in the last hour — try again later. » (HTTP 429).
  - `_explore_charts.html` : les graphiques fixes d'`app.py:604-672` (mêmes règles de remplacement quand une colonne est indisponible), via `chart_context`.
  - Questions d'exemple cliquables (`example_questions`) qui remplissent le champ.

- [ ] **Step 1: Write the failing tests** (Groq simulé par `monkeypatch` sur `web.routes.nl.build_query_spec`)

```python
def test_ask_returns_table_and_chart(client, fake_spec):
	r = client.post("/explore/ask", data={"dataset": "example", "question": "cheapest suppliers in chine", "chart": "auto", "csrf_token": client.csrf})
	assert r.status_code == 200 and 'class="chart-data"' in r.text

def test_ask_warns_on_unavailable_field(client_with_dataset, fake_spec):
	r = client_with_dataset.post("/explore/ask", data={"dataset": "mine", "question": "verified suppliers", "chart": "none", "csrf_token": client_with_dataset.csrf})
	assert "can't be applied" in r.text

def test_ask_requires_csrf(client):
	assert client.post("/explore/ask", data={"dataset": "example", "question": "x", "chart": "auto"}).status_code == 403

def test_groq_failure_is_generic(client, failing_spec):
	r = client.post("/explore/ask", data={"dataset": "example", "question": "x", "chart": "auto", "csrf_token": client.csrf})
	assert "The search failed" in r.text and "Traceback" not in r.text

def test_limiter_window():
	t = [0.0]; lim = SlidingWindowLimiter(2, 10, clock=lambda: t[0])
	assert lim.allow("s") and lim.allow("s") and not lim.allow("s")
	t[0] = 11; assert lim.allow("s")
```

- [ ] **Step 2: Run** `python -m pytest tests/web -v` — Expected: FAIL.
- [ ] **Step 3: Implement**.
- [ ] **Step 4: Verify** — `python -m pytest -q && python -m ruff check .` PASS ; **vrai appel Groq** dans le navigateur avec une question d'exemple : tableau + graphique cohérents.
- [ ] **Step 5: Commit, PR 2** — `feat(web): recherche en langage naturel et graphiques sur Explore` ; `graphify update .` ; PR 2, merge avec accord ; vérifier en production `/explore?dataset=example` et une vraie question.

---

## Phase 3 — Search (PR 3)

### Task 11: Clé ScrapingBee en mémoire et pastille de crédits

**Files:**
- Create: `web/keys.py`, `web/routes/credits.py`, `web/templates/_credits_pill.html`, `web/templates/_key_form.html`
- Modify: `web/templates/base.html` (bloc `credits` : `<span hx-get="/credits" hx-trigger="load, credits-changed from:body">`)
- Test: `tests/web/test_keys.py`

**Interfaces:**
- Consumes: `fetch_credit_balance`, `CreditBalance`, `ScrapingBeeKeyError` (Task 3).
- Produces:
  - `web.keys.KeyStore` (thread-safe, en mémoire) : `set(session_id: str, raw_key: str) -> str` (nettoie espaces et retours à la ligne, refuse vide → `ValueError`, renvoie la clé nettoyée), `get(session_id) -> str | None`, `clear(session_id) -> None`, `masked(session_id) -> str | None` (`"•••• " + 4 derniers`). Entrées expirées après 48 h sans usage (même durée que `cleanup_stale_sessions`). Instance unique `web.keys.key_store`.
  - `POST /key` (CSRF) : champ `api_key` → enregistre, renvoie la pastille + en-tête `HX-Trigger: credits-changed`. `POST /key/clear` (CSRF).
  - `GET /credits` → `_credits_pill.html` : sans clé « Add my key » ; avec clé « Credits 590 / 1,000 » (chiffres en mono) ; `ScrapingBeeKeyError` → « Key not working » + raison (quota épuisé / clé refusée, mêmes textes qu'`app.py:819-828`) ; `RuntimeError` → « Credits unavailable ».
  - Les fonctions qui loguent ne reçoivent jamais la clé en argument formaté.

- [ ] **Step 1: Write the failing tests**

```python
def test_key_is_stripped_and_masked():
	ks = KeyStore(); ks.set("s", "  ABCD1234XYZ9\n")
	assert ks.get("s") == "ABCD1234XYZ9" and ks.masked("s") == "•••• XYZ9"

def test_pill_without_key(client):
	assert "Add my key" in client.get("/credits").text

def test_pill_shows_remaining(client, fake_balance_590):
	client.post("/key", data={"api_key": "KEY123456", "csrf_token": client.csrf})
	assert "590" in client.get("/credits").text

def test_key_never_echoed_in_any_page(client, fake_balance_590):
	client.post("/key", data={"api_key": "SECRETKEY987", "csrf_token": client.csrf})
	for path in ("/", "/help", "/explore?dataset=example", "/credits", "/search"):
		assert "SECRETKEY987" not in client.get(path).text

def test_key_not_written_to_disk(client, tmp_path, fake_balance_590):
	client.post("/key", data={"api_key": "SECRETKEY987", "csrf_token": client.csrf})
	assert not any("SECRETKEY987" in p.read_text(errors="ignore") for p in Path("sessions").rglob("*") if p.is_file())

def test_sessions_do_not_share_keys(client_a, client_b, fake_balance_590):
	client_a.post("/key", data={"api_key": "AAAA1111", "csrf_token": client_a.csrf})
	assert "Add my key" in client_b.get("/credits").text
```
(`/search` existe à partir de Task 13 : ajouter ce chemin à la boucle à ce moment-là.)

- [ ] **Step 2: Run** `python -m pytest tests/web/test_keys.py -v` — Expected: FAIL.
- [ ] **Step 3: Implement**.
- [ ] **Step 4: Run** `python -m pytest -q` — Expected: PASS. Vrai test navigateur avec la clé de l'utilisateur **saisie par l'utilisateur lui-même** : la pastille affiche le solde réel.
- [ ] **Step 5: Commit** — `feat(web): clé ScrapingBee en mémoire et pastille de crédits restants`

### Task 12: Relevés en arrière-plan (`JobManager`)

**Files:**
- Create: `web/jobs.py`
- Test: `tests/web/test_jobs.py`

**Interfaces:**
- Consumes: `ScrapingBeeProxyProvider.sync_scraper(..., on_page=...)` (Task 4), `ingest_page` (Task 5), `SCRAPE_MODES`, `other_mode`, `TargetSiteBlockedError`, `ScrapingBeeKeyError`, `slugify`, `safe_child`, `DB_PREFIX`.
- Produces:
  - `JobState = Literal["running", "done", "blocked", "no_products", "key_error", "failed"]`
  - `@dataclass class Job: id: str; session_id: str; keywords: str; slug: str; mode: str; pages: int; db_path: Path; started_at: float; state: JobState = "running"; pages_done: int = 0; products: int = 0; error_reason: str | None = None; finished_at: float | None = None` + propriété `seconds_left -> int | None` (`(pages - pages_done) * SCRAPE_MODES[mode].seconds_per_page`, `None` si fini).
  - `class JobManager(max_workers: int = 3, scraper: Callable[..., None] = ScrapingBeeProxyProvider.sync_scraper, sessions_root: Path = Path("sessions"))` :
    - `start(session_id: str, keywords: str, mode: str, pages: int, api_key: str) -> Job` — lève `AlreadyRunning` si la session a un job `running`, `ServerBusy` si `max_workers` jobs tournent. Dossiers : `safe_child(Path(f"{sessions_root}/{session_id}/scraped_pages"), slug)` (vidé avant) et base `sessions/<id>/db/{DB_PREFIX}_{slug}.sqlite` **supprimée avant** le relevé.
    - `get(session_id: str, job_id: str) -> Job | None` — `None` si le job n'existe pas **ou** appartient à une autre session.
    - `latest(session_id: str) -> Job | None`.
  - Pendant le relevé : `on_page(n, html)` → `ingest_page(...)`, `pages_done = n`, `products += result.products`. Fin : `done` ; `TargetSiteBlockedError` → `blocked` (`error_reason = e.mode`) ; 0 produit après la page 1 → `no_products` (arrêt du relevé en levant une exception interne depuis `on_page`) ; `ScrapingBeeKeyError` → `key_error` (`error_reason = e.reason`) ; toute autre exception → `failed` + `logger.exception` (sans la clé).
  - Les pages déjà ingérées restent en base quel que soit l'état final.

- [ ] **Step 1: Write the failing tests** — faux `scraper` qui appelle `on_page` avec le fixture `scraped_pages_cards/page_1.html` (variantes de titre par page), puis lève éventuellement.

```python
def test_blocked_on_page_2_keeps_page_1(tmp_path):
	jm = JobManager(scraper=_fake_scraper(pages=2, block_at=2), sessions_root=tmp_path)
	job = _run(jm.start("s1", "wireless earbuds", "html", 2, "k"))
	assert job.state == "blocked" and job.error_reason == "html" and job.pages_done == 1
	assert len(load_products_with_suppliers(job.db_path)) == 3

def test_one_running_job_per_session(tmp_path):
	jm = JobManager(scraper=_slow_scraper(), sessions_root=tmp_path)
	jm.start("s1", "a", "html", 1, "k")
	with pytest.raises(AlreadyRunning):
		jm.start("s1", "b", "html", 1, "k")

def test_server_busy_over_limit(tmp_path):
	jm = JobManager(max_workers=1, scraper=_slow_scraper(), sessions_root=tmp_path)
	jm.start("s1", "a", "html", 1, "k")
	with pytest.raises(ServerBusy):
		jm.start("s2", "b", "html", 1, "k")

def test_job_of_other_session_is_invisible(tmp_path):
	jm = JobManager(scraper=_fake_scraper(pages=1), sessions_root=tmp_path)
	job = jm.start("s1", "a", "html", 1, "k")
	assert jm.get("s2", job.id) is None

@pytest.mark.parametrize("kw", ["!!!", "x" * 500, "../../etc"])
def test_odd_keywords_stay_inside_session_folder(tmp_path, kw):
	jm = JobManager(scraper=_fake_scraper(pages=1), sessions_root=tmp_path)
	job = _run(jm.start("s1", kw, "html", 1, "k"))
	assert job.db_path.resolve().is_relative_to((tmp_path / "s1").resolve())

def test_same_keywords_start_fresh(tmp_path):
	jm = JobManager(scraper=_fake_scraper(pages=1), sessions_root=tmp_path)
	_run(jm.start("s1", "earbuds", "html", 1, "k"))
	job = _run(jm.start("s1", "earbuds", "html", 1, "k"))
	assert len(load_products_with_suppliers(job.db_path)) == 3

def test_page_without_products_stops_with_no_products(tmp_path):
	...  # faux scraper qui renvoie une page HTML vide -> state == "no_products"

def test_key_error_state(tmp_path):
	...  # faux scraper qui lève ScrapingBeeKeyError(reason="quota") -> state == "key_error", error_reason == "quota"
```
(`_run(job)` attend la fin du thread avec un délai max de 10 s. `ingest_page` reçoit un `summarize_product_names` simulé.)

- [ ] **Step 2: Run** `python -m pytest tests/web/test_jobs.py -v` — Expected: FAIL.
- [ ] **Step 3: Implement** `web/jobs.py` (`ThreadPoolExecutor`, verrou pour le registre).
- [ ] **Step 4: Run** `python -m pytest -q` — Expected: PASS.
- [ ] **Step 5: Commit** — `feat(web): relevés en arrière-plan, page par page, une recherche par visiteur`

### Task 13: Page Search — formulaire, suivi progressif, repli sur l'autre mode

**Files:**
- Create: `web/routes/search.py`, `web/templates/search.html`, `web/templates/_job_progress.html`, `web/templates/_job_rows.html`
- Modify: `web/templates/base.html` + `home.html` (liens Search → `/search`), `tests/web/test_keys.py` (ajouter `/search` à la boucle)
- Test: `tests/web/test_search.py`

**Interfaces:**
- Consumes: `JobManager` / `Job` / `AlreadyRunning` / `ServerBusy` (Task 12), `key_store` (Task 11), `SCRAPE_MODES`, `other_mode`, `DEFAULT_SCRAPE_MODE`, `load_products_with_suppliers`, `mark_missing_values`.
- Produces:
  - Instance unique `web.routes.search.job_manager = JobManager()`.
  - `GET /search` : formulaire (keywords, mode radio avec gains/manques, pages 1–50 défaut 1), estimation sous le formulaire mise à jour en HTMX (`GET /search/estimate?mode=&pages=` → « ≈ 120 products · ≈ 3 min · 150 credits. You'll have 530 left. » ; sans clé, la partie « left » est omise ; coût > solde → avertissement « This may use more credits than you have left — the search stops by itself when they run out. »). Bouton désactivé sans clé, avec le formulaire de clé (Task 11) en ligne. Modes ayant échoué dans la session marqués « failed earlier in this session ».
  - `POST /search` (CSRF) → démarre le job, renvoie `_job_progress.html` ; `AlreadyRunning` → « A search is already running for you. » ; `ServerBusy` → « Server busy, try again in a minute. » ; mots-clés vides → message sous le champ.
  - `GET /search/jobs/{job_id}/progress?shown=<int>` → barre, page courante, temps restant, puis les lignes `rows[shown:]` (ordre d'insertion) ajoutées **en bas** (`hx-swap-oob="beforeend:#offer-rows"`), bandeau « +N new offers » ; en-tête `HX-Trigger: credits-changed` quand `pages_done` a avancé. Tant que `running` : `hx-trigger="every 2s"`. Fin → réponse HTTP **286** (arrêt de l'interrogation HTMX) avec l'état final :
    - `done` : « N offers from M suppliers » + bouton « Compare them » → `/explore?dataset=<slug>` ;
    - `blocked` / `no_products` : message d'`app.py::_offer_other_mode` (mode, crédits dépensés), offres déjà relevées conservées, bouton `POST /search/retry` (mode = `other_mode`), ou, si les deux modes ont échoué dans la session, « already failed in this session too… » + lien vers l'exemple ;
    - `key_error` : textes quota / clé refusée ;
    - `failed` : « The search failed. Try again in a moment. ».
  - Job inconnu (redémarrage, autre session) → HTTP 286 + « This search was interrupted (the server restarted). Any offers already collected are in Explore. » + lien `/explore`.
  - Modes échoués suivis par session dans un `dict[str, set[str]]` en mémoire de `search.py`.

- [ ] **Step 1: Write the failing tests** (`job_manager` remplacé par un `JobManager` à faux scraper via fixture)

```python
def test_estimate_with_balance(client_with_key_590):
	html = client_with_key_590.get("/search/estimate?mode=html&pages=2").text
	assert "150 credits" in html and "530 left" in html

def test_start_then_poll_until_done(client_with_key_590):
	r = client_with_key_590.post("/search", data={"keywords": "wireless earbuds", "mode": "html", "pages": "1", "csrf_token": client_with_key_590.csrf})
	job_id = _job_id(r.text)
	final = _poll_until_286(client_with_key_590, job_id)
	assert "Compare them" in final.text and "/explore?dataset=wireless_earbuds" in final.text

def test_rows_are_appended_not_replaced(client_with_key_590):
	...  # 2 pages ; après la page 1 le fragment contient 3 lignes ; avec shown=3 il ne renvoie que les 3 nouvelles

def test_blocked_offers_retry_with_other_mode(client_with_key_590, blocking_scraper):
	final = _start_and_finish(client_with_key_590, mode="api")
	assert "Retry with Results page mode" in final.text

def test_both_modes_failed_points_to_example(client_with_key_590, blocking_scraper):
	_start_and_finish(client_with_key_590, mode="api")
	final = _start_and_finish(client_with_key_590, mode="html")
	assert "already failed in this session too" in final.text and "Retry with" not in final.text

def test_unknown_job_stops_polling(client):
	r = client.get("/search/jobs/deadbeef/progress?shown=0")
	assert r.status_code == 286 and "was interrupted" in r.text

def test_start_requires_key_and_csrf(client):
	assert client.post("/search", data={"keywords": "x", "mode": "html", "pages": "1"}).status_code == 403
```

- [ ] **Step 2: Run** `python -m pytest tests/web/test_search.py -v` — Expected: FAIL.
- [ ] **Step 3: Implement**.
- [ ] **Step 4: Measure real durations** — avec l'accord de l'utilisateur (coût annoncé : 1 page `html` = 75 crédits, 1 page `api` = 10 crédits), lancer depuis le site local deux relevés d'une page avec **sa** clé saisie par lui, relever `finished_at - started_at` dans les logs, et mettre ces valeurs (arrondies à la dizaine de secondes supérieure) dans `SCRAPE_MODES[...].seconds_per_page` ; le test `test_every_mode_has_seconds_per_page` reste vert. Vérifier pendant ce relevé : lignes qui arrivent, pastille qui baisse, bouton « Compare them ».
- [ ] **Step 5: Commit, PR 3** — `feat(web): page Search avec résultats au fur et à mesure et repli sur l'autre mode` ; `graphify update .` ; PR 3, merge avec accord ; en production : un vrai relevé d'une page (avec accord sur les crédits), puis Explore sur ce relevé.

---

## Phase 4 — Retrait de Streamlit (PR 4)

### Task 14: Supprimer Streamlit et mettre la documentation à jour

**Files:**
- Delete: `app.py`, `.streamlit/`, `tests/` qui ne testent que `app.py` (s'il y en a — vérifier avec `grep -rl "app.py\|AppTest" tests`)
- Modify: `requirements.txt` (retirer `streamlit` et ses seules dépendances transitives épinglées si elles ne servent plus — vérifier avec `pip show`), `sourcing_intel_cli/__init__.py` (repli `st.secrets` : retiré **sauf** ce dont `site_move.py` a besoin — `site_move.py` est conservé tant que l'ancienne adresse Streamlit Cloud existe, voir spec §7.8 ; si `__init__.py` importe `streamlit` à la volée, garder l'import protégé par `try/except ImportError`), `Dockerfile` (`EXPOSE 8000`, `HEALTHCHECK` sur `/health`), `deploy/docker-compose.yml` (retirer `classic`), `deploy/caddy/Caddyfile` (retirer `handle /classic*`, et ajouter `redir /classic/* / permanent`), `CLAUDE.md` (Ce que fait le projet, Stack, Structure, Flux de données étape 5, Historique des décisions : entrée 2026-12-26 « Sortie de Streamlit »), `README.md`, `CONTRIBUTING.md` si concerné
- Test: `tests/web/test_deploy_config.py`

- [ ] **Step 1: Write the failing tests**

```python
def test_no_streamlit_left():
	assert "streamlit" not in Path("requirements.txt").read_text().lower()
	assert not Path("app.py").exists()

def test_classic_redirects_home():
	assert "redir /classic/* / permanent" in Path("deploy/caddy/Caddyfile").read_text()
```

- [ ] **Step 2: Run** — Expected: FAIL.
- [ ] **Step 3: Implement** les suppressions et la documentation (pas de mention d'IA ni de `CLAUDE.md` dans le README).
- [ ] **Step 4: Verify** — `python -m pytest -q && python -m ruff check .` PASS ; `python -m uvicorn web.main:app` : parcours complet Accueil → exemple → Explore → question NL → Search (faux relevé ou vrai avec accord) → Help.
- [ ] **Step 5: Commit, PR 4** — `feat: retrait de Streamlit, le nouveau site remplace app.py` ; `graphify update .` ; mettre à jour la mémoire projet (`project_vps_hosting_ovh.md` : deux services puis un seul ; nouvelle entrée sur la refonte) ; PR 4, merge avec accord ; en production : `/health`, `/classic/explore` → redirection vers `/`, parcours complet.
