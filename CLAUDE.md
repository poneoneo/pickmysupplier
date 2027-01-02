# CLAUDE.md — sourcing_intel_cli

Ce fichier donne à Claude Code tout le contexte nécessaire pour travailler sur
ce projet sans repartir de zéro. Lis-le en entier avant toute modification.

## Contexte et objectif du projet

Portfolio personnel pour O'Neal, agent de vente télécom (Vidéotron) en
reconversion vers l'analyse de données. **Ce projet n'est pas destiné à la
commercialisation** — c'est une pièce de portfolio, à garder privée ou
clairement labellisée comme projet éducatif.

**Historique important** : ce projet s'appelait à l'origine
`aba_cli_scrapper` / `Alibaba-CLI-Scraper` et scrapait Alibaba.com. Il a été
renommé en `sourcing_intel_cli` pour retirer toute référence à la marque
Alibaba, après une discussion sur les risques juridiques du scraping (les
CGU d'Alibaba interdisent explicitement la récupération systématique de
contenu — voir précédent *hiQ v. LinkedIn* : le CFAA ne s'applique pas au
scraping de pages publiques, mais la violation de contrat (CGU) reste un
risque réel et a fait perdre ce type d'affaire par le passé). Le projet cible
toujours le même type de site (marketplace B2B), mais :
- **Ne jamais réintroduire "Alibaba" dans un nom de fichier, variable, ou
  commentaire.**
- **Ne jamais aider à transformer ce projet en produit commercial** sans que
  l'utilisateur ait explicitement confirmé avoir vérifié la situation
  juridique.
- Rester conscient que le scraping en lui-même reste une zone grise légale,
  acceptée ici uniquement dans un cadre non-commercial/portfolio.

## Ce que fait le projet

Pipeline de sourcing B2B : scrape une marketplace de produits/fournisseurs,
valide les données, les stocke, puis permet de les explorer via un
**site FastAPI + Jinja2 + HTMX** (package `web/`) — recherche en langage
naturel + graphiques. Il n'y a plus de CLI ni de serveur MCP (retirés
volontairement pour réduire l'ambition/complexité — voir section Historique
des décisions). Streamlit a lui aussi été retiré (2026-12-27) : `app.py`
ne sert plus que de page « le site a déménagé » pour l'ancienne adresse
Streamlit Cloud.

Le site a 4 pages (`web/routes/`, templates dans `web/templates/`, site en
anglais) : **Home** (pitch), **Explore** (sélecteur de jeu de données +
recherche en langage naturel + graphiques), **Search** (scraping en direct
page par page, relevé en arrière-plan, arrêt dès un captcha — la clé
ScrapingBee personnelle du visiteur est **obligatoire**, gardée en mémoire
serveur seulement, pas de clé partagée : voir Historique des décisions,
2026-09-06 ; pastille « Credits used » dans la barre de navigation =
crédits **consommés** comme sur le tableau de bord ScrapingBee, avec une
petite jauge ambre dès 80 %, rouge dès 95 % ; estimation avant lancement
avec « N / max used after this search » ; durée par page mesurée :
~40 s en mode Results page, voir `SCRAPE_MODES`), **Help** (guide d'onboarding : où trouver une clé ScrapingBee
gratuite, comment les données sont organisées, mode d'emploi). Thème clair
« Signal rouge » : bleu nuit `#15296b`, rouge `#d1125a` (le meilleur achat),
jaune `#ffd60a` (l'économie) ; Archivo pour le nom et les grands titres, Inter
pour le reste ; un carré = une offre (`_marks.html`).

## Stack technique

- **Scraping** : Playwright (`playwright.request` comme client HTTP pur, pas de
  navigateur piloté), via ScrapingBee (API REST, proxy stealth avec rendu JS),
  qui lit la page de résultats HTML publique du site (cartes produits) — voir
  Historique des décisions (2026-12-31 : l'API de recherche interne a été
  retirée).
  Syphoon a été retiré (service disparu) puis BrightData (CDP, Scraping
  Browser) a aussi été retiré le 2026-08-20 à la demande de l'utilisateur —
  ScrapingBee est maintenant le seul fournisseur de proxy. Chaque visiteur
  doit fournir sa propre clé gratuite pour scraper (page Search : le
  formulaire refuse de lancer un relevé sans clé ; la clé reste en mémoire
  serveur, `web/keys.py`) — pas de clé partagée/démo sur le site public, voir
  Historique des décisions (2026-09-06).
- **Parsing HTML** : `selectolax`
- **Modèles/DB** : SQLModel + SQLAlchemy, backend SQLite uniquement
  (`create_db_engine` accepte n'importe quelle URL SQLAlchemy, mais aucune
  interface ne propose autre chose que SQLite — le support MySQL dédié a
  été retiré, voir Historique des décisions)
- **Validation des données** : module maison déterministe (pas de LLM),
  voir section dédiée ci-dessous
- **Interface** : FastAPI + Jinja2 + HTMX (`web/main.py`, lancé par Uvicorn) — remplace l'ancien CLI Typer/Click puis l'app Streamlit ; `app.py` (Streamlit) = page « déménagé » seulement
- **Recherche en langage naturel** : appel direct à l'API Groq
  (`sourcing_intel_cli/nl_search.py`), **pas** de génération/exécution de
  code arbitraire. Historique : utilisait `datahorse` (qui fait exactement
  ça — demande à un LLM d'écrire une fonction pandas et l'`exec()`), retiré
  après tests réels le 2026-08-15 : avec le petit modèle
  `llama-3.1-8b-instant`, le code généré changeait à chaque appel pour la
  même question (parfois cassé, parfois de bonnes colonnes dans le mauvais
  ordre côté graphique). `build_query_spec()` demande à la place une petite
  spec JSON structurée (`{"filters": [...], "sort_by", "ascending",
  "limit", "columns"}` — via le JSON mode de Groq), et `apply_query_spec()`
  l'exécute nous-mêmes avec pandas, de façon déterministe. `datahorse` a
  été retiré des dépendances. Jamais de connexion DB directe depuis une
  requête utilisateur — contrainte de sécurité volontaire, voir plus bas.
  **Important** : le LLM ne voit jamais les vraies valeurs des colonnes
  catégorielles (seulement noms/types) — `build_value_hints()` les injecte
  dans le prompt, sinon un filtre sur `country_name` devine `"China"` alors
  que les données stockent `"chine"` (minuscule, français — voir
  `utils_scrapping.country_name`), et retourne silencieusement zéro ligne.
  Un type de produit nommé dans la question (« phone cases ») devient un
  filtre `contains` sur `product_name`, cherché mot à mot, au singulier comme
  au pluriel (`nl_search._names_product`) : « phone cases » trouve « Case for
  iPhone » ; « products », « offers » seuls ne filtrent rien.
- **Visualisation** : ECharts 5.6.0, thème clair — `chart_builder.py`
  construit les dicts d'`option` ECharts (histogramme/barres/boîte à
  moustaches/nuage de points/carte) au lieu de `plotly.express` (retiré).
  Côté site : `web/charts.py` (`light_option()` adapte l'option au thème
  clair, `chart_context()` prépare le contexte du template), le template
  `web/templates/_chart.html` embarque l'option en JSON dans un
  `<script class="chart-data">`, et `web/static/js/charts.js` l'initialise
  (idempotent, compatible avec les échanges de DOM d'HTMX, redimensionne les
  graphiques). `echarts-5.6.0.min.js` et `htmx-2.0.4.min.js` sont **vendus**
  dans `web/static/vendor/` (pas de CDN). `render_echarts_html()` de
  `chart_builder.py` (rendu HTML brut pour Streamlit) n'est plus utilisé par
  le site ; historique : le package `streamlit-echarts` avait été retiré le
  2026-09-06 (ne dessinait plus aucune série sous Streamlit 1.61.1).
- **Logs** : `loguru` ; **affichage terminal legacy** : `rich` (encore
  utilisé dans `proxies_providers.py` pour les messages de progression)

## Structure du projet

```
sourcing_intel_cli_project/
├── app.py                          # Page « le site a déménagé » (Streamlit Cloud seulement)
├── Dockerfile / deploy/            # Image + Caddy + docker-compose (un seul service `web`)
├── requirements.txt
├── web/                            # Site FastAPI + Jinja2 + HTMX (jamais d'import streamlit)
│   ├── main.py                     #   create_app() : middleware de session, routes, /health ;
│   │                                 lifespan (préchauffe de la démo Home + purge horaire des sessions)
│   ├── rendering.py                #   moteur Jinja2, BASE_DIR, rendu partagé des templates
│   ├── sessions.py                 #   session anonyme (cookie signé) + jeton CSRF
│   ├── keys.py                     #   clé ScrapingBee du visiteur : mémoire serveur uniquement
│   ├── jobs.py                     #   JobManager : relevés en arrière-plan, page par page
│   ├── rate_limit.py               #   limiteur à fenêtre glissante, en mémoire
│   ├── charts.py                   #   light_option() / chart_context() : options ECharts thème clair
│   ├── home_demo.py                #   démo de l'accueil : 8 offres + un état par seuil de quantité (best_picks)
│   ├── explore_view.py             #   Explore : repères du curseur, mur de carrés, liste classée, lignes du tableau (pur)
│   ├── datasets_web.py             #   jeux de données ouvrables par un visiteur (exemple + les siens)
│   ├── admin_password.py           #   `python -m web.admin_password` : produit ADMIN_PASSWORD_HASH (propriétaire seulement)
│   ├── analytics/                  #   mesure d'audience anonyme (SQLite `analytics/analytics.sqlite`)
│   │   ├── store.py                #     schéma + écritures : visites, étapes de fonctionnalités, incidents ; purge à 90 jours
│   │   ├── events.py               #     validation stricte des événements reçus par POST /t
│   │   ├── routes.py               #     POST /t : toujours 204, origine vérifiée, limites par visite/client
│   │   ├── service.py              #     classe Analytics : relie store + notify, ne lève jamais d'exception
│   │   ├── notify.py               #     notifications ntfy (visites regroupées, incidents dédoublonnés)
│   │   └── queries.py              #     requêtes en lecture seule du tableau de bord
│   ├── admin/                      #   page /admin réservée au propriétaire (textes en anglais)
│   │   ├── passwords.py            #     hachage scrypt (bibliothèque standard)
│   │   ├── auth.py                 #     connexion : 5 essais / 15 min, session 12 h, 404 sans hash configuré
│   │   ├── display.py              #     fuseau du propriétaire, durées, variations, options ECharts
│   │   └── routes.py               #     vues Overview, Visits, Features (entonnoirs), Incidents & log
│   ├── routes/                     #   pages.py (Home, Help, world.json), explore.py, nl.py (questions),
│   │                                 search.py (relevés en direct), credits.py (pastille + formulaire de clé)
│   ├── templates/                  #   base.html, home/help/explore/search.html + fragments HTMX (_*.html), _marks.html (carrés, logo)
│   └── static/                     #   css/site.css + home.css + explore.css, js/charts.js + explore.js + home.js + count_switch.js, vendor/ (echarts, htmx)
└── sourcing_intel_cli/
    ├── __init__.py                  # Charge .env (ou st.secrets en repli, utile pour app.py sur Streamlit Cloud) : SCRAPINGBEE_API_KEY, GROQ_API_KEY, LOGURU_LEVEL
    ├── nl_search.py                    # build_query_spec() (Groq, JSON mode) + apply_query_spec()
    │                                     (exécution pandas déterministe) + build_value_hints()
    ├── query_summary.py                 # describe_query_spec() : phrases courtes des filtres, du tri et de la
    │                                     limite réellement appliqués (« What the site understood »)
    ├── chart_builder.py                  # suggest_chart_type() + build_chart() : sélection de
    │                                       graphique déterministe pour les résultats de recherche NL ;
    │                                       render_echarts_html() : rendu HTML brut (pas de wrapper)
    ├── product_naming.py                  # summarize_product_names() (Groq, repli déterministe
    │                                        truncate_at_word_boundary) : noms de produits raccourcis
    ├── data_coverage.py               # mark_missing_values() / unavailable_columns() : notes vides
    │                                     (0) -> manquantes, champs absents exclus des graphiques et des
    │                                     questions suggérées (voir Historique, 2026-11-18)
    ├── models.py                     # SQLModel: Product, Supplier
    ├── typed_datas.py                 # TypedDict: ProductDict, SupplierDict (contrat scraper -> DB)
    ├── engine_and_database.py          # Connexion DB, add_suppliers_to_db, add_products_to_db
    ├── data_quality.py                  # Agent de qualité déterministe (voir section dédiée)
    ├── demo_data.py                      # generate_demo_data() : dataset synthétique déterministe
    │                                       (seed=42), même forme qu'un vrai scrape, passe par le
    │                                       même pipeline run_quality_checks/add_*_to_db — sert de
    │                                       repli quand le scraping live échoue (site restructuré,
    │                                       plus de crédits proxy, pas de réseau)
    ├── scrape_from_disk.py               # PageParser: HTML brut -> ProductDict/SupplierDict
    ├── html_to_disk.py                    # Extraction JSON depuis le HTML scrapé (json_hunter)
    ├── utils_scrapping.py                  # Parsing de champs spécifiques (prix, certifications, etc.)
    ├── proxies_providers.py                 # ScrapingBeeProxyProvider (scraping)
    ├── proxies_utils.py                      # urls_pusher (utilitaire Playwright)
    └── pays_data.json                         # Table de correspondance code pays -> nom complet
```

**Important** : `web/` importe `from sourcing_intel_cli.xxx import ...` —
il doit rester au même niveau que `sourcing_intel_cli/`. Lancer avec
`python -m uvicorn web.main:app --port 8000` depuis la racine du projet.
Le code web résout templates/statiques relativement à `Path(__file__)`,
jamais au CWD.

## Modèle de données

**Supplier** : `name` (unique), `verification_mode`, `sopi_level` (int),
`country_name`, `years_as_gold_supplier` (int), `supplier_service_score` (float)

**Product** : `name` (unique **par fournisseur**, pas globalement — contrainte
composite `(name, supplier_id)` ; deux fournisseurs différents peuvent
légitimement poster un produit au même nom/titre, chacun à son propre prix —
un unique global aurait silencieusement jeté tous les fournisseurs sauf le
premier à scraper un titre donné, empêchant toute comparaison de prix entre
fournisseurs), `short_name` (nullable — voir
`product_naming.py` ci-dessous), `alibaba_guranteed` (bool — faute
d'orthographe conservée intentionnellement, cohérente entre le modèle et le
code d'insertion, ne pas "corriger" sans mettre à jour partout), `certifications`,
`minimum_to_order`, `ordered_or_sold`, `supplier_id` (FK, non-null en
pratique), `min_price`, `max_price`, `product_score`, `review_count`,
`review_score`, `shipping_time_score`, `is_full_promotion`,
`is_customizable`, `is_instant_order`, `trade_product`

**`short_name`** : les titres scrapés sont souvent de longues chaînes
marketing (`product_naming.summarize_product_names`, appelé dans
`ingest.ingest_batch` juste avant l'écriture en base). Résume via
Groq (JSON mode, un seul appel batché pour tous les noms trop longs d'un
scrape) ; si l'appel échoue ou que la réponse n'est pas fiable (manquante,
vide, ou pas réellement plus courte que l'original), repli déterministe
sans réseau sur `truncate_at_word_boundary` (coupe aux limites de mots,
retire les mots de remplissage marketing). Une ligne n'est donc jamais
perdue, seulement raccourcie. Comme `product` existait déjà avec des
lignes réelles avant l'ajout de cette colonne, et que ce projet n'a pas
d'outil de migration, `engine_and_database._ensure_product_short_name_column`
fait un `ALTER TABLE` idempotent au démarrage si la colonne manque.

## Flux de données (bout en bout)

Tout ce que produit un scrape en direct est namespacé sous
`sessions/<session_id>/` (`session_id` : 12 caractères hex dans le cookie de session signé,
`web/sessions.py::session_id`) — l'hébergement public reçoit plusieurs
visiteurs en même temps, donc sans cet espacement un visiteur pouvait voir
les données scrapées par un autre ; voir
`docs/design/specs/2026-09-05-session-scoped-data-isolation-design.md`
pour le détail.

1. `proxies_providers.py` scrape les pages une par une, dans un thread du
   gestionnaire de relevés (`web/jobs.py::JobManager`, 3 relevés max sur le
   serveur, 1 par visiteur) ; chaque page est passée au callback `on_page`
   puis sauvegardée via `ingest.ingest_page` → `html_to_disk.write_to_disk`,
   dans `sessions/<session_id>/scraped_pages/<slug>/page_<n>/` (chemins
   construits par `JobManager.start`, `slug` venant de
   `datasets.slugify(keywords)`). **Relance des mêmes
   mots-clés** : les pages vont d'abord dans un couple caché
   `db/.staging_sourcing_intel_<slug>.sqlite` + `scraped_pages/.staging_<slug>/`
   (jamais listé par `discover_databases`) ; à la première page **avec
   produits**, `os.replace` remplace la base du jeu précédent, puis les pages
   suivantes vont directement dans la vraie base. Un relevé qui n'a stocké
   aucun produit (captcha page 1, clé refusée, échec) laisse l'ancien jeu
   intact, déjà payé par le visiteur. Tout `sessions/` est gitignored en
   bloc, donc peu importe les mots-clés recherchés ou le visiteur, aucun
   HTML scrapé ne finit committé par erreur ; la boucle de purge du site
   (`web/main.py::_purge_loop`, toutes les heures) efface les sessions de
   plus de 48 h, sauf celles qui ont un relevé en cours
2. `scrape_from_disk.PageParser` relit ces fichiers HTML, extrait le JSON
   embarqué (`html_to_disk.json_hunter`), et produit des listes de
   `SupplierDict` / `ProductDict`
3. `data_quality.run_quality_checks` valide chaque ligne — **rejette la
   ligne fautive, garde le reste** (politique confirmée avec l'utilisateur,
   ne pas la changer en "tout bloquer" sans lui redemander)
4. `engine_and_database.add_suppliers_to_db` / `add_products_to_db`
   insèrent les lignes propres dans
   `sessions/<session_id>/db/sourcing_intel_<slug>.sqlite`, avec rollback +
   skip sur `IntegrityError` (doublon)
5. `web/` lit la base en lecture seule (`pandas.read_sql_query`, jamais
   d'écriture depuis cette voie) pour les graphiques fixes et la recherche
   en langage naturel (`nl_search.build_query_spec`/`apply_query_spec`,
   graphique choisi par `chart_builder.build_chart`)

## Agent de qualité des données (`data_quality.py`)

Règles déterministes, pas de jugement LLM :

- **Suppliers** : nom non vide et unique dans le batch ; `sopi_level` int
  non négatif ; `supplier_service_score` numérique non négatif ;
  `years_as_gold_supplier` convertible en int non négatif
- **Products** : nom non vide et unique **par fournisseur** dans le batch (le
  couple `(name, supplied_by)` — deux fournisseurs différents avec le même
  nom de produit sont conservés tous les deux, seul un même fournisseur qui
  répète le même nom est un vrai doublon) ; `supplied_by` doit
  correspondre à un fournisseur déjà validé (garantit que `supplier_id` ne
  sera jamais nul) ; `min_price <= max_price`, tous deux non négatifs ;
  tous les champs booléens strictement `bool` ; tous les champs numériques
  non négatifs

Produit un rapport (`QualityIssue`) écrit sur disque via
`write_quality_report` (`sessions/<session_id>/data_quality_report.json`,
réécrit à chaque page ingérée) ; le nouveau site ne l'affiche pas.

## Variables d'environnement (`.env` à la racine, non committé)

```
SCRAPINGBEE_API_KEY=
GROQ_API_KEY=
LOGURU_LEVEL=CRITICAL
WEB_SECRET_KEY=
WEB_HTTPS_ONLY=1
NTFY_URL=https://ntfy.sh
NTFY_TOPIC=
ADMIN_PASSWORD_HASH=
ADMIN_TIMEZONE=America/Toronto
```

- `WEB_SECRET_KEY` signe les cookies de session du site (`web/main.py`).
  **Obligatoire sur le serveur** (`/opt/pickmysupplier/deploy/.env`) : sans
  elle, une clé aléatoire est tirée à chaque démarrage et tous les visiteurs
  perdent leur session (et leur clé ScrapingBee) à chaque déploiement.
  Générer avec `python -c "import secrets; print(secrets.token_hex(32))"`.
  En local, optionnelle (avertissement dans les logs).
- `WEB_HTTPS_ONLY=1` réserve le cookie de session au HTTPS : toujours `1` en
  production, à laisser vide en local (http://localhost).
- `NTFY_URL` (défaut `https://ntfy.sh`) et `NTFY_TOPIC` : notifications ntfy.
  Sans `NTFY_TOPIC`, aucune notification. Le sujet doit être long et aléatoire
  (généré sur le serveur : `python -c "import secrets; print('pms-' +
  secrets.token_urlsafe(18))"`) — quiconque le connaît peut lire les alertes.
- `ADMIN_PASSWORD_HASH` : hachage scrypt du mot de passe admin, produit par
  `python -m web.admin_password` (lancé par le propriétaire), qui l'affiche
  entre apostrophes : à coller **avec** les apostrophes dans
  `deploy/.env`, car Compose interpole les `$`. Vide ou absent : toutes les
  adresses `/admin*` répondent 404. Le changer déconnecte l'admin.
- `ADMIN_TIMEZONE` (défaut `America/Toronto`) : fuseau d'affichage de la page
  admin.
- `SCRAPINGBEE_API_KEY` : filet de sécurité pour les tests locaux de
  l'auteur seulement, **jamais** sur le serveur (voir Historique,
  2026-09-06). Modèle du fichier serveur : `deploy/.env.example`.

Sur un hébergement sans `.env` (ex. Streamlit Community Cloud), `SCRAPINGBEE_API_KEY`
et `GROQ_API_KEY` peuvent aussi venir de `st.secrets` — voir le repli dans
`sourcing_intel_cli/__init__.py`.

## Conventions de code à respecter

- **Indentation par tabulations**, pas des espaces (cohérence avec le code
  existant)
- **Docstrings style Sphinx/reST** : `:param x: ...`, `:type x: ...`,
  `:return: ...`, `:rtype: ...` — tous les fichiers existants suivent ce
  format, le garder pour toute nouvelle fonction
- **Type hints** sur les signatures de fonction
- Logging via `loguru.logger`, jamais de `print()`/`rprint`

## Tests et CI

Suite pytest (`tests/`) + `ruff` + workflow GitHub Actions (`.github/workflows/ci.yml`,
déclenché sur push/PR vers `main`). Voir `CONTRIBUTING.md` pour la
convention de commits/branches.

**Toujours `python -m pytest` / `python -m ruff check .`, jamais `pytest`/
`ruff` seuls** — le package n'est pas installé (pas de `pip install -e .`),
donc seul `python -m` ajoute le répertoire courant à `sys.path` pour que
`import sourcing_intel_cli` fonctionne. `pytest` seul échoue avec
`ModuleNotFoundError`.

**Dépendances épinglées en version exacte (`==`), jamais `>=` seul** —
`requirements.txt`/`requirements-dev.txt` (voir Historique des décisions,
2026-11-17). Mettre à jour une dépendance est un choix explicite : changer
le numéro, relancer `python -m pytest`, puis commit.

## Limitations connues (non résolues intentionnellement)

- **Le scraping live et la recherche en langage naturel ont été validés
  avec de vrais appels** (voir historique des décisions) — mais le reste
  (rendu des graphiques fixes avec de gros volumes de données réelles,
  etc.) n'a toujours pas été testé en conditions réelles au-delà de ce qui
  est documenté ici. **Considère tout le reste comme non validé jusqu'à
  preuve du contraire.**
- **Purge des sessions** : `web/main.py` lance au démarrage puis toutes les
  heures `cleanup_stale_sessions` (données de plus de 48 h supprimées), en
  épargnant les sessions qui ont un relevé en cours
  (`JobManager.running_session_ids`). Elle ne tourne pas si le site est
  arrêté ; le `sessions/` du VPS est un volume Docker.

## Historique des décisions (pour éviter de revenir en arrière par erreur)

- Le projet avait une couche CLI (Typer/Click, `commands.py`) et un serveur
  MCP (`mcp_server.py`, avec orchestrateur et diagnostic de sélecteurs
  CSS) — **retirés délibérément** à la demande de l'utilisateur pour
  réduire l'ambition et centraliser sur une seule interface Streamlit.
  Ne pas les recréer sans demande explicite.
- `db_credentials.json` (pour MySQL) était protégé en écriture (`chmod 600`)
  dans l'ancienne version CLI — cette protection n'existe plus car MySQL
  n'est plus exposé ; à réintroduire si MySQL revient dans l'interface.
- Les chemins d'erreur `return typer.Exit(...)` de `proxies_providers.py`
  (reliquat de l'ancien CLI Typer/Click) ont été remplacés par de vraies
  exceptions (`RuntimeError`) ; `typer`/`click` ne sont plus importés nulle
  part dans le projet.
- Le support MySQL dédié (`pymysql`, gestion spécifique de
  `MySQLdbOperationalError` dans `engine_and_database.save_all_changes`) a
  été retiré — c'était du code mort depuis le retrait de l'ancien
  `commands.py`/`db-init mysql`. `create_db_engine` reste générique
  (accepte toute URL SQLAlchemy) mais plus rien ne construit d'URL MySQL
  côté interface.
- **Modèle Groq changé le 2026-08-17** : `llama-3.1-8b-instant` a été
  décommissionné côté Groq (erreur 404 `model_not_found`) ; `nl_search.py`
  et `product_naming.py` utilisent maintenant `openai/gpt-oss-20b`
  (`GROQ_MODEL`, remplacement suggéré par Groq pour ce type de charge
  légère/JSON mode). Revérifié avec un vrai appel Groq le 2026-08-24 —
  `build_query_spec()`/`apply_query_spec()` fonctionnent toujours
  correctement avec ce modèle.
- **BrightData retiré le 2026-08-20** à la demande de l'utilisateur —
  `BrightDataProxyProvider`, `_with_country_targeting`, `goto_task`
  (`proxies_utils.py`, devenu mort avec le retrait) et `BRIGHT_DATA_API_KEY`
  ont tous été supprimés. ScrapingBee (clé BYO gratuite) est maintenant le
  seul fournisseur de proxy — plus de sélecteur dans la page Scraper.
- **Hébergement public déployé le 2026-08-20** sur Streamlit Community
  Cloud : https://pickmysupplier.streamlit.app/ (repli `st.secrets` déjà en
  place, voir Variables d'environnement). L'app se met en veille après une
  période d'inactivité (comportement standard du tier gratuit) — un visiteur
  doit cliquer « Yes, get this app back up! » pour la réveiller, redémarrage
  vérifié en conditions réelles le 2026-08-25.
- **Clé ScrapingBee rendue obligatoire le 2026-09-06** — l'utilisateur ne
  veut plus qu'une clé "démo"/partagée existe comme chemin normal côté UI
  (elle avait fini par exister de fait sur le site public quand sa propre
  clé personnelle a été utilisée pour des tests). Page Scraper : le champ
  clé passe en étape 1 (avant les mots-clés), le bouton "Scrape live" est
  désactivé tant qu'aucune clé n'est saisie (`disabled=not keywords or not
  user_scrapingbee_key` dans `app.py::page_scraper`), et les messages
  d'avertissement "clé démo" ont été retirés (un seul message "ta clé ne
  fonctionne pas" reste, `sb_quota_exhausted_own_key` a disparu du
  session_state). Le fallback technique `SCRAPINGBEE_API_KEY`/`.env` dans
  `_resolve_scrapingbee_key` (`proxies_providers.py`) n'a pas été retiré du
  code (filet de sécurité pour les tests locaux de l'auteur), mais ne doit
  **jamais** être configuré dans `st.secrets` sur l'hébergement public —
  sinon on recrée exactement le problème qu'on vient de corriger.
- **Dépendances épinglées en version exacte le 2026-11-17** — après une
  pause de plusieurs semaines sans toucher au projet, le redémarrage du
  site sur Streamlit Cloud a réinstallé les dépendances depuis
  `requirements.txt` et tiré `selectolax==1.0.0` (sorti le 2026-10-03,
  retire complètement `selectolax.parser`) : `ImportError` au démarrage
  (`app.py` → `demo_data.py` → `utils_scrapping.py`). Fix en 2 temps (PR
  #31 puis ce commit) : migration du code vers `selectolax.lexbor`
  (`LexborHTMLParser`/`LexborNode`, API vérifiée équivalente — `css`,
  `css_first`, `attrs`/`attributes`, `text()`), puis — à la demande
  explicite de l'utilisateur, qui veut "un projet fixe qui ne mettra à
  jour ses deps que par nécessité du projet" — remplacement de **toutes**
  les bornes `>=` de `requirements.txt`/`requirements-dev.txt` par des
  épinglages exacts (`==`) sur les versions alors installées et testées
  (`pip freeze`, 198 tests + `ruff` verts). Révèle au passage que
  `pandas` (3.0.5) et `numpy` (2.5.2) avaient déjà silencieusement sauté
  une version majeure sans que personne ne le remarque — aucun crash
  visible, mais exactement le même risque latent que `selectolax`.
  Dependabot explicitement écarté (l'utilisateur ne veut pas de PR de mise
  à jour automatique) — une mise à jour de dépendance se fait maintenant
  à la main, numéro par numéro, dans `requirements.txt`.
- **Hébergement déplacé sur un VPS le 2026-11-18** (PR #34 + PR suivante) —
  l'utilisateur voulait un site **jamais en veille ET sur son propre
  domaine**, deux choses impossibles sur Streamlit Community Cloud gratuit.
  Hetzner écarté (tout en rupture de stock en novembre 2026, ~21 $/mois aux
  USA) au profit d'un **OVHcloud VPS-1** (2 vCore, 4 Go, Beauharnois QC,
  sans engagement, ~7,30 $ CAD/mois HT), IP `158.69.193.136`, domaine
  **pickmysupplier.com** (OVH, DNSSEC). Stack : `Dockerfile` + `deploy/`
  (Caddy pour le HTTPS automatique et la redirection `www` → domaine nu) ;
  la GitHub Action `deploy.yml` redéploie après chaque CI verte sur `main`,
  via une clé SSH restreinte côté serveur (`command=` dans
  `authorized_keys`) au seul `deploy/deploy.sh`. Secrets serveur dans
  `/opt/pickmysupplier/deploy/.env` (`DOMAIN`, `GROQ_API_KEY`,
  `LOGURU_LEVEL` — **jamais** `SCRAPINGBEE_API_KEY`, même règle que
  2026-09-06). Piège trouvé en conditions réelles : l'image Ubuntu d'OVH
  livre un `50-cloud-init.conf` avec `PasswordAuthentication yes`, et sshd
  garde la *première* valeur lue — le durcissement doit donc être en
  `00-…conf`. L'ancienne adresse `pickmysupplier.streamlit.app` est
  **gardée volontairement** (elle est sur le CV de l'utilisateur) mais
  n'affiche plus que « site has moved » + un bouton vers le nouveau
  domaine : `sourcing_intel_cli/site_move.py` valide `MOVED_TO_URL`, un
  réglage présent **uniquement** dans les secrets Streamlit Cloud (jamais
  sur le VPS). Streamlit Cloud n'offre pas de redirection serveur, et la
  tentative JS est bloquée par le sandbox des iframes Streamlit — le bouton
  est le chemin fiable, et cette adresse continue de se mettre en veille.

- **Scraping live réparé le 2026-11-18** (PR #39 + #40) — les visiteurs
  vidaient leurs crédits ScrapingBee sans rien obtenir. Mesuré avec de
  vrais appels : (1) en proxy premium + JS, la page de résultats HTML
  renvoyait un captcha 3 fois sur 3, facturé 25 crédits comme une vraie
  page (HTTP 200) ; (2) ScrapingBee répond 401 (pas 429) quand le quota
  mensuel est épuisé, et l'app disait alors « clé invalide » ; (3) la page
  HTML n'embarque plus le JSON `window.__page__data_sse*._offer_list` —
  les résultats n'y sont plus que dans les cartes `.fy26-product-card`,
  **sans** les scores produit/livraison/service ni les noms de
  certifications. Seul le proxy stealth (75 crédits/page) passait le
  captcha. Solution retenue, **avec l'accord explicite de l'utilisateur**
  (il a accepté le risque CGU supplémentaire d'appeler une API interne non
  documentée, au-delà du scraping de pages publiques) : le scraper
  interroge l'API de recherche produits du site
  (`proxies_utils.SEARCH_API_URL`, JSON, 40 offres/page) — tous les champs
  y sont (`supplierServiceScore` renommé `supplierService`), pour
  **10 crédits/page** (premium sans JS, `country_code` + `currency=USD`).
  Le proxy de base à 1 crédit marche aussi mais la devise suit le nœud de
  sortie même avec `currency=USD` (2 fois sur 3 en USD, sinon GBP) —
  écarté. Garde-fou : `is_usd_price` rejette toute offre hors USD (le
  symbole est retiré au parsing, elle serait sinon stockée comme des
  dollars). Seul champ perdu : le badge « vérifié » par offre (absent de
  l'API) → `verification_mode = "unknown"`, jamais deviné. Les pages HTML
  restent lisibles (`card_to_offer`, repli sur les cartes) si l'API
  disparaît. Arrêt dès le premier captcha (`TargetSiteBlockedError`) et
  `ScrapingBeeKeyError.reason` (`quota`/`invalid`) gardés.

- **Couverture des données le 2026-11-18** (même PR #40) — un scrape
  live ne remplit pas toutes les colonnes : pas de statut « vérifié »
  (`"unknown"`), les 5 booléens jamais fournis (False), et des notes
  laissées vides par le site (stockées 0.0). Lues telles quelles, elles
  faussaient l'analyse (une note vide comptée 0/5 tire toutes les moyennes
  vers le bas ; un graphique « Trade Assurance » à 0 % partout).
  `data_coverage.py` les transforme **à la lecture** (pas de migration de
  schéma) : notes à 0 -> NaN, `"unknown"` -> manquant ; colonnes sans
  aucune donnée -> exclues des graphiques fixes (remplacées ou signalées)
  et des questions suggérées (qui sont aussi remplies avec les vraies
  valeurs du jeu : pays, certification) ; avertissement si une question en
  langage naturel porte sur un champ absent (`apply_query_spec` ignore
  sinon le filtre en silence et renverrait tout, comme si tout était
  vérifié) ; note visible sur la page Explore (« non disponible », « en
  partie vide : X % »). Le jeu de démo, complet, n'est pas concerné.
  Trouvé au passage : 13 offres réelles sur 80 (produits sans avis, surtout
  de nouveaux fournisseurs) n'ont pas de clé `reviewCount` et étaient
  **jetées en silence** par un KeyError — biais vers les produits déjà
  notés. Les scores sont maintenant optionnels dans `_produtcs_appender`
  (68 produits retenus au lieu de 57 sur les mêmes pages).

- **Deux modes de scraping au choix le 2026-12-26** — le 2026-12-20,
  l'API de recherche s'est mise à répondre par un captcha à **toutes** les
  requêtes, premium comme stealth (mesuré : 10 puis 75 crédits pour rien),
  alors que la page de résultats HTML passait encore en stealth + JS
  (60 produits, 0 problème qualité, mesuré le 2026-12-26). Le visiteur
  choisit maintenant sur la page Scraper (`proxies_providers.SCRAPE_MODES`) :
  **Search API** (10 crédits/page, ~40 produits, toutes les notes et les
  noms de certifications, pas de badge « vérifié ») ou **Results page**
  (75 crédits/page, ~60 produits, badge « vérifié », sans notes
  produit/livraison/service ni certifications — `data_coverage.py` les
  signale). Mode présélectionné : `DEFAULT_SCRAPE_MODE` (celui qui
  marchait en dernier, à mettre à jour si ça change). Coût estimé affiché
  avant le lancement. Si un mode échoue (captcha, ou pages lues sans aucun
  produit), l'app arrête à la page 1, explique, et propose un bouton
  « Retry with <autre mode> » ; si les deux ont échoué dans la session,
  elle ne propose plus rien et renvoie vers la démo. **Remplacé le
  2026-12-31, voir plus bas.**

- **Sortie de Streamlit le 2026-12-27** — l'interface Streamlit
  (`app.py`, ~980 lignes, `st.navigation`) a été remplacée par un site
  FastAPI + Jinja2 + HTMX dans `web/`, migré page par page en PR :
  #43 (socle + Home/Help/Explore ; Streamlit sert d'abord sous `/classic`
  derrière Caddy) + #44 (correctif du matcher Caddy : `handle` n'accepte
  qu'un seul chemin, il faut un matcher nommé), #45, #46 (cache busting
  des fichiers statiques), puis la page Search et cette PR (retrait du
  service `classic`, `/classic` et `/classic/*` redirigés vers `/` par
  Caddy, `EXPOSE 8000` + `HEALTHCHECK` sur `/health`, doc à jour). La
  logique métier de `sourcing_intel_cli/` est restée la même.
  **`app.py` n'est pas supprimé** : l'ancienne adresse
  `pickmysupplier.streamlit.app` (sur le CV de l'utilisateur) exécute
  encore le `app.py` de `main` sur Streamlit Cloud, qui lit le
  `requirements.txt` racine. `app.py` se réduit donc à `_render_moved_page`
  (piloté par `MOVED_TO_URL`, `site_move.py`, repli sur
  `https://pickmysupplier.com`), et `streamlit==1.61.1` reste épinglé
  (avec `starlette==1.3.1` partagé). `.streamlit/config.toml` ne garde que
  `showErrorDetails` (le thème sombre n'a plus d'objet). Les replis
  `st.secrets` de `sourcing_intel_cli/__init__.py` restent (import protégé,
  Streamlit Cloud n'a pas de `.env`) ; `web/` n'importe jamais streamlit
  (testé). **Leçons** : (1) valider le Caddyfile avec le vrai binaire
  `caddy` (`caddy validate`) avant de merger, un test de texte ne détecte
  pas une syntaxe refusée ; (2) versionner les fichiers statiques
  (`?v=<hash>`) sinon les navigateurs gardent l'ancien CSS/JS après un
  déploiement.

- **Page admin et mesure d'audience le 2026-12-30** — le propriétaire veut
  savoir si le site est visité et ce qui casse, sans traqueur tiers.
  Mesure **maison et anonyme** (`web/analytics/`, SQLite
  `analytics/analytics.sqlite`, volume Docker `analytics`) ; spec :
  `docs/design/specs/2026-12-30-admin-analytics-design.md`.
  **Jamais stockés** : adresse IP, texte saisi (mots-clés, questions, clé
  ScrapingBee), référent complet (domaine seulement), identifiant de session
  (`pms_session`) ; la clé de client reste en mémoire. Do Not Track / Global
  Privacy Control **ne coupent plus** la mesure (choix du propriétaire le
  2026-12-30, qui veut le parcours de chaque visiteur ; Brave envoie GPC par
  défaut) : la page Help le dit et propose l'interrupteur « Don't count my
  visits » (`web/static/js/count_switch.js`, le même que « Don't count this
  browser » de l'admin, seul à écrire `localStorage.pms_no_track`). Sans
  identifiant de visite, aucune étape serveur n'est enregistrée.
  Journal d'accès d'Uvicorn désactivé (`--no-access-log` dans le
  `Dockerfile`) pour tenir la promesse « aucune IP » (Caddy n'a pas de
  directive `log`, donc ne journalise pas les requêtes). Piège trouvé en
  production : `sourcing_intel_cli/__init__.py` importait Streamlit pour
  lire `st.secrets` quand une clé manque (toujours le cas sur le VPS), et
  Streamlit réinstalle ses propres journaux sur `uvicorn.access`, ce qui
  rallumait le journal d'accès malgré l'option ; le repli `st.secrets` ne
  s'active plus que si Streamlit est déjà chargé (`streamlit run`). Un échec de
  question en langage naturel n'est journalisé que par son type
  d'exception. `POST /t` a aussi un budget global de 3000 événements/min
  (au pire une panne de mesure, jamais un disque plein) et ignore les
  événements d'une visite inconnue (sans `start`).
  Rétention de **90 jours**. Notifications ntfy : une par visite, résumé
  horaire au-delà de 10 visites par heure, le même incident au plus une fois
  par 15 minutes, `error`/`warning` notifiés, `info` jamais, délai d'envoi 5 s.
  Page `/admin` (anglais, `noindex`, `no-store`) : mot de passe haché en
  scrypt (`ADMIN_PASSWORD_HASH`), 5 essais par 15 minutes, session de 12 h,
  révoquée à la déconnexion, au redémarrage/déploiement et au changement du
  hash ; **404** partout si le hash n'est pas configuré. Le propriétaire se
  reconnecte donc après chaque déploiement.

- **API de recherche interne retirée le 2026-12-31** — à la demande de
  l'utilisateur. Elle répondait par un captcha à toutes les requêtes depuis
  le 2026-12-20, et appeler un point d'accès non public était le plus gros
  risque CGU du projet (au-delà du scraping de pages publiques). Il ne reste
  qu'un mode, **Results page** (`SCRAPE_MODES` n'a plus que `"html"`,
  `DEFAULT_SCRAPE_MODE`) : 75 crédits/page, ~60 produits, badge « vérifié »,
  sans notes produit/livraison/service ni noms de certifications (signalé par
  `data_coverage.py` ; l'accueil et l'aide disent « example dataset only »).
  Retirés avec : `urls_pusher`/`SEARCH_API_URL`, la lecture des pages `.json`
  (`scrape_from_disk`, `write_to_disk` n'écrit plus que du `.html`), le choix
  du mode sur la page Search, la route `POST /search/retry`, le registre des
  modes en échec par session, le `dataset_suffix` de `JobManager.start` et
  l'étape de mesure `search:retried`. Un champ `mode` envoyé au formulaire est
  ignoré (testé : il ne peut pas ramener l'API). Un relevé bloqué s'arrête,
  garde les offres déjà payées et renvoie vers l'exemple. Les règles de
  lecture des offres (avis manquants, prix hors USD rejetés…) restent testées
  directement sur des offres (`tests/fixtures/offer_dicts_sample.json`).

- **Identité « Signal rouge » et accueil jouable le 2026-12-31** (PR #54, #55
  puis l'accueil) — l'ancien accueil expliquait le site avec des listes ;
  l'utilisateur veut « montrer plutôt qu'expliquer ». Spec et maquette (qui
  fait foi pour l'apparence) : `docs/design/specs/2026-12-30-home-live-demo-*`.
  À ne pas défaire : **aucune animation automatique** (refusées par
  l'utilisateur ; les lignes ne glissent qu'après un geste) ; **20 px minimum**
  sur l'accueil (18 px à 960 px et moins) ; rouge = meilleur achat et jaune =
  économie, rien d'autre dans la démo ; rien n'a l'air cliquable sans l'être.
  **Une seule source pour les règles** : `web/home_demo.py` calcule avec
  `best_picks.py` un état par seuil de quantité (1, 10, 20, 50, 100), et
  `home.js` ne fait que lire l'état en vigueur. Le serveur rend la page
  complète à 20 unités (sans JavaScript, le curseur est masqué). Un test
  vérifie que le script redessine exactement ce que le serveur a dessiné :
  changer un texte de la démo demande donc de le changer dans `home.html` et
  dans `home.js`. `tests/web/test_home_browser.py` utilise un vrai Chromium et
  est **ignoré en CI** (navigateur non installé) : le lancer en local. ECharts
  n'est plus chargé sur l'accueil.

- **Explore « la meilleure offre d'abord » le 2027-01-01** — spec et maquette
  (qui fait foi) : `docs/design/specs/2027-01-01-explore-*`, plan
  `docs/design/plans/2027-01-01-explore.md`. Direction B choisie par
  l'utilisateur : grand curseur de quantité (« Any » puis 1, 10, 20, 50, 100…
  jusqu'à la plus grande MOQ du jeu, positions égales), mur d'un carré par
  offre (240 au plus), liste des 7 moins chères qui peuvent livrer (le Best
  buy toujours dedans), question en langage naturel, puis le tableau
  (`#offers`, mis à jour hors bande pour ne jamais effacer la question) avec
  les offres à commande trop grosse grisées à la fin. **Surligneur jaune** sur
  le nom et le prix du Best buy, voulu « comme un feutre mal tenu » : image SVG
  en CSS (`.hl::before`), jamais une étiquette nette ; plus de fond rose sous
  la ligne Best buy. Le serveur calcule tout (`best_picks.py` puis
  `web/explore_view.py`) ; `explore.js` ne fait que remplir le champ
  quantité et relancer HTMX (250 ms). Une offre est identifiée par
  `(supplier_name, product_name)` car `filter_offers` renumérote les lignes.
  20 px minimum (18 px au téléphone), page aussi large que l'en-tête.

- **Search et Help en « Signal rouge » le 2027-01-01** — conception courte :
  `docs/design/specs/2027-01-01-search-help-design.md`. Une feuille `pages.css`
  pour les deux pages (20 px minimum, 18 px au téléphone). Search : grand champ,
  boutons − / + autour du nombre de pages (`pages.js`, masqués sans JavaScript),
  estimation en reçu (phrase d'origine gardée en `visually-hidden`, reçu
  `aria-hidden`), encadré « How a search runs ». Help : sommaire collant, ancres
  (`/help#key`…), champs en liste de définitions, « Reading the picks » avec les
  quatre carrés d'Explore. Le surligneur `.hl` vit maintenant dans `site.css` et
  est un fond SVG cloné par ligne (un nom long sur deux lignes garde un trait par
  ligne) : ne pas revenir à un `::before`.

## Prochaines étapes possibles (non commencées)

- Commitizen (version bump + changelog automatique) et packaging pipx —
  tous deux explicitement reportés par l'utilisateur, voir
  `project_deferred_packaging_versioning` en mémoire

Export CSV, retrait de BrightData et hébergement public (annoncés dans le
README le 2026-08-20) sont maintenant faits — voir Historique des
décisions.

## graphify

This project has a knowledge graph at graphify-out/ with god nodes, community structure, and cross-file relationships.

Rules:
- For codebase questions, first run `graphify query "<question>"` when graphify-out/graph.json exists. Use `graphify path "<A>" "<B>"` for relationships and `graphify explain "<concept>"` for focused concepts. These return a scoped subgraph, usually much smaller than GRAPH_REPORT.md or raw grep output.
- If graphify-out/wiki/index.md exists, use it for broad navigation instead of raw source browsing.
- Read graphify-out/GRAPH_REPORT.md only for broad architecture review or when query/path/explain do not surface enough context.
- After modifying code, run `graphify update .` to keep the graph current (AST-only, no API cost).
