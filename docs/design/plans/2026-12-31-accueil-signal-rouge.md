# Accueil « Signal rouge » — plan d'implémentation

**Goal:** Donner au site l'identité « Signal rouge » et remplacer l'accueil par une page dont la démo jouable montre combien le visiteur économise selon sa quantité.

**Architecture:** Trois PR successives : identité commune (en-tête, pied, couleurs, polices), Explore (filtres compris affichés, « Best buy »), puis l'accueil. Le serveur calcule avec `best_picks.py` l'état de la démo à chaque seuil de quantité et rend la page complète à 20 unités ; `home.js` ne fait que choisir l'état et mettre à jour l'affichage, sans connaître les règles.

**Tech Stack:** FastAPI, Jinja2, HTMX 2.0.4, JavaScript et CSS simples, SVG en ligne. **Aucune nouvelle dépendance.**

**Spec:** `docs/design/specs/2026-12-30-home-live-demo-design.md`. Maquette, qui fait foi pour l'apparence et les textes : `docs/design/specs/2026-12-30-home-live-demo-mockup.html`.

## Global Constraints

- Conventions du projet : tabulations, docstrings Sphinx, type hints, `loguru.logger`, `python -m pytest`, `python -m ruff check .`, dépendances `==`.
- Textes visibles en **anglais**. Jamais « Alibaba » dans un nouveau nom, texte ou commentaire.
- Couleurs : bleu nuit `#15296b`, rouge `#d1125a` (meilleur achat, « Find them. », bouton principal de l'accueil ; rien d'autre), jaune `#ffd60a` (économie et bande finale de l'accueil ; rien d'autre), encre `#0d1836`, texte `#2c3752`, discret `#485370`, fond `#f1f4f9`, traits `#d3dae8`, seconde moitié des titres `#4a66b8`.
- Polices : Archivo (nom du site, grands titres), Inter (tout le reste). Plus aucune mention d'IBM Plex Mono.
- Accueil : aucun texte sous **20 px** (ordinateur) ou **18 px** (téléphone, ≤ 960 px), sauf le nom près du logo sur téléphone (17 px) et les axes du graphique.
- **Aucune animation automatique** ; lignes du tableau : 420 ms, seulement après un geste, aucune si « réduire les animations ».
- Rien n'a l'air cliquable s'il ne l'est pas.
- Tout fichier statique passe par `static_url(...)`.
- Aucun appel réel à Groq ou ScrapingBee dans les tests.
- Commits : format de `CONTRIBUTING.md` (emoji, type, description en français), un seul type de changement par commit. Après une modification de code : `graphify update .`.

## Review Focus

- **Quantité restaurée par le navigateur** (rechargement, bouton Retour) : curseur et contenu doivent concorder — test en Task 7.
- **JavaScript absent ou bloqué** : page complète à 20 unités, sans curseur inerte — test en Task 6.
- **Filtre ignoré par la recherche** (colonne inconnue, valeur du mauvais type) : il ne doit pas apparaître comme « compris » — test en Task 3.
- **HTML dans une valeur de filtre** (elle vient de la question) : affiché comme du texte — test en Task 3.
- **Formulaire de clé ouvert dans le nouvel en-tête à 320 px** : entièrement visible et fermable — contrôle en Task 1.

## Fichiers

| Fichier | Rôle |
|---|---|
| `web/templates/_marks.html` (nouveau) | Macros des carrés et du logo |
| `web/static/favicon.svg` (nouveau) | Croix blanche sur rouge |
| `web/templates/base.html`, `web/static/css/site.css` | En-tête, pied, couleurs et polices communes |
| `web/charts.py`, `web/admin/display.py`, `web/templates/admin_base.html` | Couleurs et polices des graphiques et de l'admin |
| `sourcing_intel_cli/query_summary.py` (nouveau) | Filtres compris → phrases courtes |
| `web/home_demo.py` (nouveau) | États de la démo, calculés par `best_picks.py` |
| `web/templates/home.html`, `web/static/css/home.css` (nouveau) | La page |
| `web/static/js/home.js` (nouveau) | Réaction au curseur |

## Avant de commencer

La PR 52 touche aussi `base.html` et `site.css` : la fusionner ou la fermer d'abord. Chaque PR part de `main` à jour, après fusion de la précédente. Une fusion met le site en ligne : attendre l'accord du propriétaire à chaque fois.

---

# PR 1 — Identité commune (`feature/identite-signal-rouge`)

### Task 1: Logo, en-tête, pied de page et favicon

**Files:**
- Create: `web/templates/_marks.html`, `web/static/favicon.svg`
- Modify: `web/templates/base.html`, `web/templates/admin_base.html`, `web/static/css/site.css`
- Test: `tests/web/test_skeleton.py`

**Interfaces:**
- Produces, dans `_marks.html` :
  - `mark_symbols()` : un `<svg>` masqué contenant `<symbol>` `mark-best`, `mark-pick`, `mark-open`, `mark-closed` (`viewBox="0 0 60 60"`, tracés de `MARK.best`, `alt`, `in`, `out` de la maquette).
  - `mark(kind)` : `<svg class="mark" aria-hidden="true"><use href="#mark-{kind}"></use></svg>`, `kind` parmi `best | pick | open | closed`.
  - `logo()` : les trois carrés de la maquette (`open`, `best`, `closed`), autonome.
- Produces, dans `base.html` : blocs `styles` (après `site.css`), `vendor` (contient la balise ECharts), `body_class`, `main_class` (défaut `container`).

- [ ] **Step 1: Write the failing tests**

```python
def test_header_has_the_logo_and_a_search_button(client):
	html = client.get("/help").text
	header = html.split("<header", 1)[1].split("</header>", 1)[0]
	assert "<svg" in header and "PickMySupplier" in header
	assert 'href="/search"' in header and "Start a search" in header
	assert 'hx-get="/credits"' in header


def test_search_page_does_not_link_to_itself_as_a_button(client):
	header = client.get("/search").text.split("<header", 1)[1].split("</header>", 1)[0]
	assert "Start a search" not in header


def test_footer_and_lang(client):  # remplace le test existant
	html = client.get("/help").text
	assert '<html lang="en">' in html
	assert "Portfolio project, not affiliated with any marketplace." in html
	assert "Example offers are made up. Live searches show real ones." in html


def test_favicon_and_fonts(client):
	html = client.get("/help").text
	assert 'rel="icon"' in html and "favicon.svg?v=" in html
	assert "family=Archivo" in html and "family=Inter" in html and "Plex" not in html
	assert client.get("/static/favicon.svg").status_code == 200
```

- [ ] **Step 2: Run** `python -m pytest tests/web/test_skeleton.py -q` — attendu : 4 échecs.
- [ ] **Step 3: Créer `_marks.html` et `favicon.svg`** avec les tracés de la maquette.
- [ ] **Step 4: Modifier `base.html`** : blocs ci-dessus, liens de polices de la maquette, favicon, logo, `nav-credits` entre les liens et le bouton « Start a search » (absent si `nav_active == "search"`), pied de page à deux phrases. Mêmes polices et favicon dans `admin_base.html`.
- [ ] **Step 5: Modifier `site.css`** : en-tête et pied larges de 1424 px sur **toutes** les pages (le logo ne bouge pas d'une page à l'autre), tailles de la maquette (`.nav`, `.brand`, `.pill`, `footer`) ; à ≤ 960 px, la pastille des crédits passe sur sa propre ligne. Le contenu des autres pages reste à 1100 px.
- [ ] **Step 6: Run** `python -m pytest tests/web -q` — attendu : tout passe.
- [ ] **Step 7: Contrôler dans un navigateur** `/help`, `/search`, `/explore` à 320, 390 et 1440 px : pas de débordement ; à 320 px, « Add my key » ouvre un formulaire entièrement visible, utilisable et fermable.
- [ ] **Step 8: Commit** — `✨ feat: logo, en-tête et pied de page Signal rouge`

### Task 2: Couleurs et chiffres sur tout le site

**Files:**
- Modify: `web/static/css/site.css`, `web/charts.py`, `web/admin/display.py`
- Test: `tests/web/test_charts.py`, `tests/web/test_static_versions.py`

**Interfaces:**
- Consumes: polices chargées par la Task 1.
- Produces: variables `--accent: #15296b`, `--accent-light: #2a47a0`, `--text: #0d1836`, `--text-secondary: #485370`, `--border: #d3dae8`, `--card-bg: #f1f4f9`, `--font-display` (Archivo), `--font-sans` (Inter). `--font-mono` est supprimée ; `.num` et `.mono` prennent Inter avec `font-variant-numeric: tabular-nums`.

- [ ] **Step 1: Write the failing tests** (et remplacer les deux valeurs vertes attendues dans `test_charts.py` par `#15296b` et `["#d3dae8", "#15296b"]`)

```python
def test_old_identity_is_gone() -> None:
	root = BASE_DIR
	files = [*root.glob("static/css/*.css"), *root.glob("static/js/*.js"), *root.glob("templates/*.html"), *root.rglob("*.py")]
	for path in files:
		text = path.read_text(encoding="utf-8").lower()
		for old in ("0f766e", "14b8a6", "ccfbf1", "0f172a", "ibm plex", "--font-mono"):
			assert old not in text, (path.name, old)
```

- [ ] **Step 2: Run** `python -m pytest tests/web/test_charts.py tests/web/test_static_versions.py -q` — attendu : échecs sur les anciennes valeurs.
- [ ] **Step 3: Remplacer les valeurs.** Séries de `LIGHT_SERIES_COLORS` : `["#15296b", "#4a66b8", "#0d1836", "#485370"]`. Fond de `.new-offers` : `#e6ebf8`. Ni rouge ni jaune de marque ici ; le rouge d'erreur `#b91c1c` et l'ambre des avertissements ne changent pas. Dans `display.py`, police `Inter`.
- [ ] **Step 4: Run** `python -m pytest tests/web -q` et `python -m ruff check .` — attendu : tout passe.
- [ ] **Step 5: Contrôler à l'œil** Explore (graphiques et carte), Search, Help et `/admin` : aucun reste de vert, textes lisibles.
- [ ] **Step 6: Commit** — `🎨 style: bleu nuit et Inter sur toutes les pages` ; ouvrir la PR 1.

---

# PR 2 — Explore (`feature/explore-filtres-compris`)

### Task 3: Montrer ce que le site a compris

**Files:**
- Create: `sourcing_intel_cli/query_summary.py`, `tests/test_query_summary.py`
- Modify: `sourcing_intel_cli/nl_search.py`, `web/routes/nl.py`, `web/templates/_nl_result.html`, `web/static/css/site.css`
- Test: `tests/test_nl_search.py`, `tests/web/test_nl.py`

**Interfaces:**
- Produces:
  - `nl_search.applied_filters(df: pd.DataFrame, spec: dict) -> list[dict]` : filtres fusionnés et réellement applicables (colonne connue, opérateur connu, valeur non nulle, aucun `TypeError`/`ValueError` sur `df`). `apply_query_spec` l'utilise, sans changer de résultat.
  - `query_summary.describe_query_spec(df: pd.DataFrame, spec: dict) -> list[str]`.
- Libellés : `min_price` « price », `max_price` « highest price », `review_score` « rating », `review_count` « reviews », `minimum_to_order` « minimum order », `ordered_or_sold` « units sold », `country_name` « country », `supplier_name` « supplier », `product_name` et `short_name` « product », `years_as_gold_supplier` « years as a supplier » ; sinon `FIELD_LABELS`, sinon le nom de colonne avec des espaces.
- Opérateurs : `==` « is », `!=` « is not », `<`, `≤`, `>`, `≥`, `in` « is A or B », `contains` « contains ». Pays par `country_display_name`, booléens « yes »/« no », `120.0` → « 120 ».
- Tri : `min_price` croissant « cheapest first » ; sinon « {libellé}, lowest first » ou « highest first ». Limite : « 5 highest » ou « 5 lowest » si `keep` est donné, sinon « limit 5 ».

- [ ] **Step 1: Write the failing tests**

```python
DF = pd.DataFrame({"min_price": [72.01, 161.45], "review_score": [4.2, 4.1], "country_name": ["italie", "chine"]})


def test_describes_filters_sort_and_limit():
	spec = {
		"filters": [{"column": "min_price", "op": "<", "value": 120.0}, {"column": "review_score", "op": ">=", "value": 4}],
		"sort_by": "min_price", "ascending": True, "limit": 10,
	}
	assert describe_query_spec(DF, spec) == ["price < 120", "rating ≥ 4", "cheapest first", "limit 10"]


def test_countries_are_in_english_and_merged():
	spec = {"filters": [{"column": "country_name", "op": "==", "value": v} for v in ("chine", "italie")]}
	assert describe_query_spec(DF, spec) == ["country is China or Italy"]


def test_ignored_filters_are_not_claimed():
	spec = {"filters": [
		{"column": "color", "op": "==", "value": "red"},
		{"column": "min_price", "op": "<", "value": "cheap"},
		{"column": "min_price", "op": "<", "value": None},
	]}
	assert applied_filters(DF, spec) == [] and describe_query_spec(DF, spec) == []


def test_keep_says_which_end():
	spec = {"sort_by": "review_score", "ascending": False, "limit": 5, "keep": "highest"}
	assert describe_query_spec(DF, spec) == ["rating, highest first", "5 highest"]


@pytest.mark.parametrize("spec", [None, [], {"filters": "x"}, {"sort_by": 3, "limit": "5"}])
def test_malformed_spec_gives_nothing(spec):
	assert describe_query_spec(DF, spec) == []
```

Dans `tests/web/test_nl.py` :

```python
def test_answer_shows_what_was_understood(client, fake_spec):
	html = _ask(client).text
	assert "What the site understood" in html
	assert "country is China" in html and "cheapest first" in html


def test_understood_values_are_escaped(client, monkeypatch):
	bad = [{"column": "supplier_name", "op": "!=", "value": "<img src=x>"}]
	monkeypatch.setattr(nl, "build_query_spec", lambda q, df: _spec(filters=bad))
	html = _ask(client).text
	assert "<img src=x>" not in html and "&lt;img src=x&gt;" in html


def test_no_match_still_shows_what_was_understood(client, monkeypatch):
	none = [{"column": "min_price", "op": "<", "value": 0}]
	monkeypatch.setattr(nl, "build_query_spec", lambda q, df: _spec(filters=none))
	html = _ask(client).text
	assert "No results for this question." in html and "price &lt; 0" in html
```

- [ ] **Step 2: Run** `python -m pytest tests/test_query_summary.py tests/web/test_nl.py -q` — attendu : échecs d'import, puis texte absent.
- [ ] **Step 3: Implémenter** `applied_filters` et `describe_query_spec`. `applied_filters` tolère un `spec` ou des `filters` du mauvais type.
- [ ] **Step 4: Afficher** : `ctx["understood"]` rempli dans `_answer` **après** le cas « I didn't understand that question » ; liste `<ul class="understood">` au-dessus du résultat, puces de la maquette (`.chip`), non cliquables.
- [ ] **Step 5: Run** `python -m pytest tests/test_nl_search.py tests/test_query_summary.py tests/web/test_nl.py -q` — attendu : tout passe.
- [ ] **Step 6: Vérifier une vraie question** en local avec la clé Groq de l'auteur : « Which phone cases cost under $120 and are rated 4 or more? » ; les puces correspondent au tableau obtenu.
- [ ] **Step 7: Commit** — `✨ feat: afficher les filtres compris sous chaque réponse`

### Task 4: « Best balance » devient « Best buy »

**Files:**
- Modify: `sourcing_intel_cli/best_picks.py`, `README.md`
- Test: `tests/test_best_picks.py`, `tests/web/test_explore.py`

**Interfaces:**
- Produces: `Pick.label == "Best buy"` pour la clé `best_balance`, **clé et règle inchangées**.

- [ ] **Step 1: Modifier les tests** : `"Best buy" in html and "Best balance" not in html` dans `test_explore.py` ; `picks["best_balance"].label == "Best buy"` dans `test_best_picks.py`.
- [ ] **Step 2: Run** `python -m pytest tests/test_best_picks.py tests/web/test_explore.py -q` — attendu : 2 échecs.
- [ ] **Step 3: Changer** le libellé, la docstring et la ligne du README ; relancer — attendu : tout passe.
- [ ] **Step 4: Commit** — `✨ feat: la carte Best balance s'appelle Best buy` ; ouvrir la PR 2.

---

# PR 3 — Accueil (`feature/accueil-demo`)

### Task 5: Données de la démo

**Files:**
- Create: `web/home_demo.py`, `tests/web/test_home_demo.py`

**Interfaces:**
- Consumes: `filter_offers`, `best_picks`, `OfferFilter`, `country_display_name`.
- Produces:
  - `DEMO_CATEGORY = "phone case"`, `DEMO_MIN = 1`, `DEMO_MAX = 120`, `DEMO_START = 20`, `DEMO_TICKS = (1, 20, 50, 100)`.
  - `build_home_demo(df: pd.DataFrame) -> dict` : `{"offers": [...], "states": [...]}`. Offre : `id` (rang par prix croissant, 0 à 7), `supplier`, `country`, `model`, `price`, `moq`, `rating`. État : `from`, `cheapest`, `best_rated`, `best_buy` (des `id`), `middle_price` (**non arrondi**), `middle_rating`. `ValueError` si la catégorie est vide ou si un prix, une commande minimum ou une note manque.
  - `state_at(demo: dict, quantity: int) -> dict` : état du plus grand `from` ≤ quantité.
  - `saving(demo: dict, quantity: int) -> float` : (prix médian − prix du meilleur achat) × quantité.

- [ ] **Step 1: Write the failing tests** (`df` = `pages._load_demo_df()`)

```python
def test_eight_offers_cheapest_first(demo):
	assert [o["price"] for o in demo["offers"]] == [35.55, 72.01, 75.75, 111.38, 156.59, 161.45, 164.93, 199.22]
	assert demo["offers"][3] == {
		"id": 3, "supplier": "Supplier 04", "country": "Italy", "model": "Model 038", "price": 111.38, "moq": 20, "rating": 4.0,
	}


def test_states_follow_best_picks(demo):
	got = [(s["from"], s["cheapest"], s["best_rated"], s["best_buy"]) for s in demo["states"]]
	assert got == [(1, 0, 6, 5), (10, 0, 6, 5), (20, 0, 6, 3), (50, 0, 6, 0), (100, 0, 6, 1)]


@pytest.mark.parametrize("quantity, amount", [(1, 0), (10, 17), (20, 953), (50, 6052), (100, 6198)])
def test_savings_of_the_spec(demo, quantity, amount):
	assert round(saving(demo, quantity)) == amount


def test_state_between_two_thresholds(demo):
	assert state_at(demo, 49)["from"] == 20 and state_at(demo, 120)["from"] == 100


def test_incomplete_category_is_refused(df):
	with pytest.raises(ValueError):
		build_home_demo(df.assign(review_score=float("nan")))
```

- [ ] **Step 2: Run** `python -m pytest tests/web/test_home_demo.py -q` — attendu : échec d'import.
- [ ] **Step 3: Implémenter** : types Python natifs partout (le résultat part en JSON), aucune règle de choix réécrite.
- [ ] **Step 4: Run** la même commande — attendu : tout passe.
- [ ] **Step 5: Commit** — `✨ feat: données de la démo de l'accueil`

### Task 6: La page, complète sans JavaScript

**Files:**
- Create: `web/static/css/home.css`
- Modify: `web/templates/home.html`, `web/routes/pages.py`, `web/main.py`, `web/static/css/site.css`, `web/charts.py`
- Test: `tests/web/test_pages.py`, `tests/web/conftest.py`, `tests/web/test_purge.py`, `tests/web/test_charts.py`

**Interfaces:**
- Consumes: Task 1 (`mark`, `mark_symbols`, blocs), Task 5.
- Produces, dans `pages.py` :
  - `home_demo() -> dict` (`lru_cache(maxsize=1)`) et `warm_home_demo() -> dict | None` (`None` et journal si échec) ; remplacent `demo_charts` et `warm_demo_charts`, aussi dans `main.py` et les tests.
  - `search_example(pages: int = 3) -> dict` : `pages`, `credits`, `credits_per_page`, `offers`, `offers_per_page`, `seconds_per_page`, `duration`, calculés depuis `SCRAPE_MODES[DEFAULT_SCRAPE_MODE]`.
- Produces, dans le HTML (lu par `home.js`) : `<script type="application/json" id="home-demo">` ; `#q` (curseur), `#qv`, `#fit`, `#fit-live` (`role="status"`, visuellement masqué), `.tick[data-quantity]`, `.tile[data-offer]`, `tr[data-offer]`, `circle[data-offer]`, `#mid`, `#pick-cheapest`, `#pick-rated`, `#pick-saving`.

- [ ] **Step 1: Write the failing tests** (remplacent `test_home_shows_modes_and_example_links`)

```python
def test_home_is_complete_at_twenty_units(client):
	html = client.get("/").text
	assert "Somewhere, someone sells it for less." in html
	assert "6 of 8 offers" in html and "Order 50 and 1 more opens up." in html
	assert "You save on 20 units" in html and "$953" in html
	assert "Supplier 04 at $111.38 each. The middle price is $159.02." in html
	assert html.count("<tr data-offer=") == 8 and 'id="home-demo"' in html
	assert 'href="/explore?dataset=example"' in html


def test_live_search_figures_come_from_the_mode(client, monkeypatch):
	mode = dataclasses.replace(SCRAPE_MODES["html"], credits_per_page=10, products_per_page=40, seconds_per_page=60)
	monkeypatch.setitem(SCRAPE_MODES, "html", mode)
	html = client.get("/").text
	assert "<b>30</b>" in html and "<b>≈ 120</b>" in html and "<b>≈ 3 min</b>" in html


def test_home_says_what_a_live_search_cannot_see(client):
	text = client.get("/").text
	only = text.split("In the example only", 1)[1]
	for field in ("Certifications", "Product rating", "Shipping rating", "Supplier service rating"):
		assert field in only


def test_slider_is_hidden_without_javascript(client):
	assert '<div class="slide" id="slide" hidden>' in client.get("/").text


def test_home_does_not_load_echarts(client):
	assert "echarts" not in client.get("/").text
	assert "echarts" in client.get("/explore?dataset=example").text


def test_home_survives_demo_failure(app, monkeypatch):  # adapte le test existant
	monkeypatch.setattr(pages, "_load_demo_df", boom)
	pages.home_demo.cache_clear()
	r = TestClient(app).get("/")
	assert r.status_code == 200 and "Try it on the example" in r.text
	assert 'id="home-demo"' not in r.text and 'class="tile' not in r.text
```

`test_chart_payload_cannot_close_script_tag` reste, sur le JSON de la démo.

- [ ] **Step 2: Run** `python -m pytest tests/web/test_pages.py -q` — attendu : échecs.
- [ ] **Step 3: Écrire `pages.py`, puis `home.html`** : huit blocs dans l'ordre de la spec, textes de la maquette. JSON par `|tojson`. L'encart « Ask in plain English » de la démo est un lien vers `/explore?dataset=example`. Bande et démo dans un même `{% if demo %}`.
- [ ] **Step 4: Écrire `home.css`** à partir des styles finaux de la maquette : une règle par sélecteur (la maquette en empile plusieurs versions), variables de `site.css`. `#q` reçoit `touch-action: pan-y`.
- [ ] **Step 5: Supprimer ce qui ne sert plus** : styles `.hero`, `.actions`, `.steps`, `.plain`, `.fields` de `site.css` ; paramètre `compact` de `chart_context` et son test. Garder `.lead` (Search), `.chart-grid` et `/world.json` (Explore), `mode_summaries` (Help).
- [ ] **Step 6: Run** `python -m pytest tests/web -q` et `python -m ruff check .` — attendu : tout passe.
- [ ] **Step 7: Commit** — `✨ feat: nouvel accueil Signal rouge`

### Task 7: Le curseur

**Files:**
- Create: `web/static/js/home.js`, `tests/web/test_home_browser.py`
- Modify: `web/templates/home.html`, `web/analytics/events.py`, `web/admin/display.py`
- Test: `tests/web/test_analytics_events.py`

**Interfaces:**
- Consumes: identifiants HTML de la Task 6, JSON de la Task 5, symboles `#mark-*`.
- Produces: `FEATURES["home_demo"] = ("shown", "changed")`, `SUCCESS_STEP["home_demo"] = "changed"`, libellés « Home demo », « Saw the demo », « Moved the quantity ». Balisage : `data-feature-shown="home_demo:shown"` sur la démo, `data-feature="home_demo" data-step="changed"` sur `#q`. `track.js` n'envoie déjà ces étapes qu'une fois par page.

Comportement de `home.js` :
- Au chargement : retirer `hidden` du curseur, puis afficher la valeur **réelle** du champ. Recommencer à l'événement `pageshow` : le navigateur peut restaurer la valeur après l'exécution du script.
- `input` : tout mettre à jour. `change` : recopier la phrase dans `#fit-live`.
- Clic sur un repère : changer la valeur, puis émettre `input` et `change` (`bubbles: true`), pour garder un seul chemin.
- Carré : `closed` si la commande minimum dépasse la quantité, sinon `best`, sinon `pick`, sinon `open`.
- Économie ≤ 0 : « At N units », « No saving yet », « More offers open from M units. »
- Déplacement des lignes : reprendre la fonction `table` de la maquette (mesurer, déplacer, animer 420 ms).
- Aucune médiane, aucun tri par note, aucun choix d'offre dans ce fichier.

- [ ] **Step 1: Write the failing tests.** `test_home_browser.py` lance le site avec Uvicorn dans un fil et Chromium par Playwright ; module ignoré (`pytest.skip`) si Chromium n'est pas installé, comme en CI.

```python
@pytest.mark.parametrize("quantity, offers, amount", [
	(1, "3 of 8", "No saving yet"), (10, "4 of 8", "$17"), (20, "6 of 8", "$953"),
	(50, "7 of 8", "$6,052"), (100, "8 of 8", "$6,198"),
])
def test_slider_matches_the_python_rules(page, quantity, offers, amount):
	set_quantity(page, quantity)
	assert offers in page.inner_text("#fit")
	assert page.inner_text("#pick-saving .v") == amount


def test_restored_quantity_is_rendered(page):
	page.add_init_script("document.addEventListener('DOMContentLoaded', () => { document.querySelector('#q').value = 100 })")
	page.reload()
	assert "8 of 8" in page.inner_text("#fit") and page.inner_text("#qv") == "100 units"


def test_tick_and_keyboard(page):
	page.click(".tick[data-quantity='50']")
	assert page.inner_text("#qv") == "50 units"
	page.focus("#q")
	page.keyboard.press("ArrowRight")
	assert page.inner_text("#qv") == "51 units"


def test_red_wins_when_the_best_buy_is_also_the_cheapest(page):
	set_quantity(page, 50)
	assert page.get_attribute("tr[data-offer='0'] use", "href") == "#mark-best"


def test_nothing_moves_on_its_own(page):
	assert page.evaluate("document.getAnimations().length") == 0


@pytest.mark.parametrize("width", [320, 360, 390, 768, 1024, 1440, 1920])
def test_no_overflow_and_no_small_text(page, width):
	page.set_viewport_size({"width": width, "height": 900})
	assert page.evaluate("document.documentElement.scrollWidth") <= width
	assert small_texts(page, minimum=18 if width <= 960 else 20) == []
```

`set_quantity` règle la valeur et émet `input` ; `small_texts` liste les textes visibles sous le minimum, hors `.brand` et texte du graphique. Même fichier : aucune erreur de console, et aucune animation après un clic avec `reduced_motion="reduce"`.

Dans `test_analytics_events.py` : un lot avec `home_demo:shown` et `home_demo:changed` est accepté, `home_demo:played` est refusé.

- [ ] **Step 2: Run** `python -m pytest tests/web/test_home_browser.py tests/web/test_analytics_events.py -q` — attendu : échecs.
- [ ] **Step 3: Implémenter** `home.js`, le balisage et la mesure.
- [ ] **Step 4: Run** `python -m pytest tests/web -q` et `python -m ruff check .` — attendu : tout passe, `test_tracking_markup.py` compris.
- [ ] **Step 5: Commit** — `✨ feat: la démo de l'accueil réagit à la quantité`

### Task 8: Comparaison avec la maquette et documentation

**Files:**
- Modify: `README.md`, `CLAUDE.md`

- [ ] **Step 1: Comparer** des captures du site et de la maquette à 1440 et 390 px, à 1, 20 et 100 unités. Corriger tout écart que la section « Écarts voulus » de la spec ne prévoit pas.
- [ ] **Step 2: Vérifier au doigt**, sur un vrai téléphone ou en émulation tactile : glisser le curseur ne fait pas défiler la page, et la page défile normalement quand on part du curseur vers le bas.
- [ ] **Step 3: README** : remplacer la description de l'accueil (promesse, démo, relevé en direct, questions, champs présents ou absents) ; ajouter les filtres affichés dans la partie Explore.
- [ ] **Step 4: `CLAUDE.md`** : thème et couleurs, `web/home_demo.py`, `query_summary.py` et `home.js` dans la structure, entrée d'historique (identité, animations automatiques refusées, règles calculées par le serveur seulement).
- [ ] **Step 5: Run** la suite complète et `python -m ruff check .` — attendu : tout passe. Puis `graphify update .`.
- [ ] **Step 6: Commit** — `📝 docs: accueil Signal rouge` ; ouvrir la PR 3.
- [ ] **Step 7: Après fusion et mise en ligne**, vérifier `https://pickmysupplier.com` : curseur, bouton vers l'exemple, polices chargées, aucune erreur de console.
