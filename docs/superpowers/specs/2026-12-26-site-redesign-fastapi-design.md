# Refonte du site : sortir de Streamlit (FastAPI + HTMX)

Status: brouillon — décisions prises en chat le 2026-12-26, en attente de
validation de la version écrite.

Légende : **[décidé]** = choisi par l'utilisateur en chat ; **[proposé]** =
proposé en chat par l'assistant et accepté sans modification ;
**[choix de l'assistant]** = tranché en rédigeant ce document, pas discuté
en chat — à vérifier en priorité à la relecture ;
**[à l'appréciation du constructeur]** = détail laissé à qui construit, sans
effet sur ce que voit le visiteur.

## 1. Pourquoi

L'utilisateur veut deux choses **[décidé]** : **un site plus beau**, et **un
site qui ressemble et se comporte comme un vrai produit**, ce que Streamlit
ne permet pas (mise en page contrainte, rechargement complet à chaque clic,
allure reconnaissable de « tableau de bord Streamlit »).

« Vrai produit » veut dire ici **l'allure et la fluidité**, pas la vente.
Deux contraintes de `CLAUDE.md` restent en vigueur et ne sont pas
négociables dans ce chantier :

- le site reste **clairement présenté comme un projet de portfolio** ;
- **aucune fonction commerciale** (comptes payants, abonnement, paiement)
  tant que l'utilisateur n'a pas confirmé avoir vérifié la situation
  juridique ;
- et, toujours : jamais « Alibaba » dans un nom de fichier, de variable,
  un commentaire — ni dans les textes du site (on dit « B2B marketplace »).

## 2. Pour qui

**[décidé]** Un **acheteur qui veut comparer des fournisseurs rapidement**.
En arrivant, il doit comprendre d'un coup d'œil :

1. comment le site l'aide concrètement ;
2. quelles données le site est capable de relever ;
3. comment ça fonctionne ;
4. combien de temps ça prend pour avoir ses données ;
5. quels graphiques il peut obtenir ;
6. **combien de crédits ScrapingBee il lui reste**.

Sur la page de résultats, ce qu'il cherche à décider **[décidé]** : **le
meilleur fournisseur selon le prix, la note et la commande minimum (MOQ)**.

## 3. Objectifs, non-objectifs, anti-objectifs

**Objectifs**
- Remplacer l'interface Streamlit (`app.py`) par un site web classique au
  design libre, style « clair et professionnel ».
- Garder intact le cœur Python (scraping, deux modes, contrôle qualité,
  SQLite, recherche en langage naturel, couverture des données, graphiques
  ECharts) et ses tests.
- Rendre le relevé (plusieurs minutes) agréable à suivre : résultats qui
  arrivent au fur et à mesure.
- Afficher en permanence les crédits restants du visiteur.

**Non-objectifs**
- Comptes utilisateurs, mots de passe, historique au-delà de la visite
  (les sessions restent anonymes, comme aujourd'hui).
- Version française du site (anglais seul, voir §5.1).
- Changer les sources de données, les modes de scraping ou le modèle de
  données au-delà de ce que ce document cite.
- Mode sombre (le site actuel est sombre ; le nouveau est clair — un mode
  sombre pourra venir plus tard, les couleurs passent par des variables CSS
  pour le permettre).

**Anti-objectifs** (ce qui ferait échouer le chantier même si « ça marche »)
- Un classement qui **cache des offres en silence** ou traite une donnée
  manquante comme une vraie valeur (une note vide comptée 0, une MOQ
  inconnue comptée « pas de minimum »).
- Un site qui ressemble à un produit commercial sans la mention portfolio.
- Une clé ScrapingBee de visiteur qui finit sur disque, dans un journal ou
  dans une URL.
- Un visiteur qui voit les données d'un autre (régression de l'isolation
  par session, voir `2026-09-05-session-scoped-data-isolation-design.md`).

## 4. Approches envisagées

| | Approche | Coût | Verdict |
|---|---|---|---|
| A | Refonte poussée **dans Streamlit** (CSS sur mesure, éléments Streamlit masqués) | quelques jours | Écartée : ne règle pas le fond (mise en page, rechargements, allure Streamlit) — un joli tableau de bord, pas un produit. |
| **B** | **FastAPI + pages HTML rendues par Python (Jinja2) + HTMX** | 2 à 4 semaines | **Retenue [décidé]** : design libre, tout reste en Python, cœur et graphiques réutilisés tels quels, même VPS/Docker/Caddy. |
| C | FastAPI + app **React / Next.js** | 6 semaines et plus | Écartée : deux langages, une chaîne d'outils JavaScript à apprendre, le plus éloigné d'un profil d'analyste de données. |

Écart assumé par rapport au résumé de B donné en chat (« + Tailwind ») :
voir §7.3, **[proposé]** CSS écrit à la main plutôt que Tailwind.

## 5. Ce que voit le visiteur

### 5.1 Règles communes

- **Langue : anglais seul [décidé]**. `<html lang="en">` pour que le
  traducteur intégré du navigateur propose la traduction (l'utilisateur
  compte dessus pour les autres langues).
- **Style : « clair et professionnel » [décidé]** — fond blanc, gris
  ardoise (`#0f172a` texte, `#64748b` secondaire, `#e2e8f0` bordures,
  `#f8fafc` fonds de cartes), accent vert sarcelle (`#0f766e`, clair
  `#14b8a6`), typographie Inter, **chiffres en police à chasse fixe**
  (IBM Plex Mono). Référence visuelle : la maquette « 2. Clair et
  professionnel » (`.superpowers/brainstorm/…/style-visuel.html`, locale,
  non committée). Les graphiques ECharts reprennent cette palette (thème
  clair, plus le thème « dark » officiel).
- **Navigation** : `PickMySupplier` · Explore · Search · Help, et à droite
  la **pastille de crédits** (§5.6).
- **Pied de page [proposé]** : « Portfolio project — not affiliated with
  any marketplace. » sur toutes les pages.
- Le site fonctionne sur téléphone (tableau qui défile horizontalement dans
  son cadre, pas la page).

### 5.2 Accueil — structure « vitrine » [décidé]

Maquette de référence : option A de `accueil-layouts.html`. De haut en bas :

1. **La promesse** en une phrase (ex. « Compare hundreds of suppliers in
   minutes ») + sous-titre (prix, MOQ, notes, ancienneté côte à côte), et
   deux boutons : **« Start a search »** (→ Search) et **« See an example
   (free) »** (→ Explore sur le jeu d'exemple).
2. **How it works**, 3 étapes avec **la durée de chacune** : vos mots-clés
   (quelques secondes) · on relève les offres (durée et crédits par page,
   **mesurés**, voir §7.5) · vous comparez (immédiat).
3. **What we collect** : **une seule liste de champs [proposé]** — prix
   min/max, commande minimum, ventes, note et nombre d'avis, pays, années
   comme fournisseur, badge vérifié, certifications. Un champ qui n'existe
   que dans un des deux modes porte la mention « depends on mode ».
4. **Charts you get** : **de vrais graphiques en miniature tirés du jeu
   d'exemple [proposé]** (prix par fournisseur, carte des pays, note vs
   prix) ; un clic ouvre l'exemple complet dans Explore.

### 5.3 Search — résultats au fur et à mesure [décidé]

Maquette de référence : option B de `recherche-progression.html`.

**Formulaire** : mots-clés, mode (Search API / Results page, mêmes libellés
et explications « ce qu'on gagne / ce qui manque » qu'aujourd'hui), nombre
de pages (1 à 50, 1 par défaut, comme aujourd'hui). **Avant le lancement**, sous le formulaire : produits attendus,
durée estimée, coût en crédits, et **crédits restants après la recherche**
(ex. « ≈ 120 products · ≈ 3 min · 150 credits. You'll have 530 left. »).
Bouton désactivé sans clé, avec un lien pour la saisir (§5.6). Si le coût
dépasse le solde connu : avertissement, lancement quand même possible
**[à l'appréciation du constructeur]** — le relevé s'arrête de lui-même au
quota (erreur `ScrapingBeeKeyError` raison `quota` déjà gérée).

**Pendant le relevé [proposé, accepté]** :
- barre de progression, page en cours, temps restant estimé ;
- le tableau comparatif se remplit **dès que la page 1 est arrivée** ;
- les nouvelles offres s'ajoutent **en bas**, avec un bandeau « +60 new
  offers » — **les lignes déjà affichées ne bougent jamais** pendant le
  relevé ;
- tri, filtres et graphiques deviennent disponibles **à la fin**.

**Chaque page est traitée dès son arrivée [proposé, accepté]** : lecture,
contrôle qualité, enregistrement en base. Conséquence voulue : si le site
cible bloque la page 2, **l'acheteur garde les offres de la page 1**.
Aujourd'hui ce n'est pas le cas (voir §7.4).

**En cas d'échec** : comportement actuel conservé — message clair, arrêt
sans dépenser plus, proposition « Retry with <other mode> » ; si les deux
modes ont échoué dans la session, plus de proposition et renvoi vers
l'exemple. Ce qui a déjà été relevé reste affiché.

**À la fin** : bouton vers Explore sur ce jeu de données (ou bascule en
place sur la vue Explore — **[à l'appréciation du constructeur]**).

### 5.4 Explore — trouver le meilleur fournisseur [décidé]

Une ligne du tableau = **une offre** (un produit d'un fournisseur), avec le
nom du fournisseur bien visible **[choix de l'assistant]** : un même
fournisseur peut avoir plusieurs offres à des prix et MOQ différents, et
c'est l'offre que l'acheteur compare.

**« Rating » = `review_score`** (moyenne des avis acheteurs, sur 5)
**[choix de l'assistant]** : c'est la seule note présente dans **les deux**
modes (`product_score` n'existe qu'en mode Search API).

En haut : **sélecteur de jeu de données** (l'exemple, ou une recherche de
cette visite).

**Filtres puis classement (option 1) [décidé]** :
- **Quantity** : la quantité que l'acheteur veut commander. **La MOQ est
  une limite, pas un critère** : une offre dont la MOQ dépasse la quantité
  est exclue.
- **Min. rating** : note minimum.
- Ce qui reste est **trié par prix** (prix minimum de la fourchette,
  fourchette complète affichée) ; tri par autre colonne possible au clic.

**Trois cartes « meilleurs choix »** au-dessus du tableau, calculées sur
les offres filtrées :
- **Cheapest** — le prix le plus bas ;
- **Best rated** — la meilleure note (à égalité : le plus d'avis, puis le
  moins cher) **[choix de l'assistant]** ;
- **Best balance** — règle **[choix de l'assistant]** (en chat : « une
  petite règle, affichée telle quelle ») : *l'offre la moins chère parmi la
  meilleure moitié des offres notées* (moitié = note ≥ médiane des notes
  des offres filtrées). La règle est écrite telle quelle sous la carte
  (« Cheapest among the better-rated half »), pas de score caché.

Colonnes : fournisseur, produit (nom court), prix, MOQ, note (+ nombre
d'avis), pays, années comme fournisseur, badge vérifié si disponible.

**Données manquantes — règles [décidé]** (prolongement de
`data_coverage.py`) :

| Situation | Comportement |
|---|---|
| Offre **sans note** | Affichée avec « — · No reviews yet ». Si une note minimum est fixée, elle est masquée **et le site le dit** : « 12 unrated offers hidden — show ». Jamais de disparition silencieuse. |
| **MOQ inconnue** (le site ne l'indique pas ; stockée 0 aujourd'hui) | Affichée « MOQ unknown », jamais « 0 ». L'offre reste visible mais **n'est pas retenue d'office par le filtre de quantité** (même mécanisme « N offers with unknown MOQ hidden — show »). |
| **Aucune note** dans tout le jeu | Filtre de note et cartes « Best rated » / « Best balance » masqués ; restent « Cheapest » et **« Lowest MOQ »** ; une ligne explique pourquoi. |
| Toujours | Ligne de couverture au-dessus du tableau : « Ratings for 82 % of offers · MOQ for 100 % ». |

Le prix ne manque jamais : une offre sans prix est déjà écartée à la
lecture (`scrape_from_disk.py`).

**Sous le tableau [proposé]** : la recherche en langage naturel (comportement
actuel : spec JSON Groq + exécution pandas déterministe, avertissement si la
question porte sur un champ absent), puis les graphiques fixes actuels,
avec les mêmes règles de couverture (graphique remplacé ou signalé quand la
donnée manque).

### 5.5 Help [proposé]

Le guide actuel réécrit dans le nouveau style : obtenir une clé
ScrapingBee gratuite, les deux modes et leur coût, la signification de
chaque champ (y compris ce que « No reviews yet » et « MOQ unknown »
veulent dire), comment lire les cartes « meilleurs choix ».

### 5.6 Clé ScrapingBee et pastille de crédits

- **[décidé]** Pastille en haut à droite sur toutes les pages : « Credits
  590 / 1,000 ». Sans clé : « Add my key » (ouvre la saisie).
- **Source vérifiée par un vrai appel le 2026-12-26** :
  `GET https://app.scrapingbee.com/api/v1/usage?api_key=…` répond en
  ~0,8 s, `{"max_api_credit", "used_api_credit", "max_concurrency",
  "current_concurrency", "renewal_subscription_date"}`. **L'appel ne coûte
  aucun crédit** (deux appels de suite, `used_api_credit` inchangé).
  Restant = `max_api_credit − used_api_credit`.
- Rafraîchie au chargement de chaque page et après chaque page relevée
  **[proposé]**. Une clé refusée (401) → pastille « Key not working » et
  le même message qu'aujourd'hui (quota épuisé vs clé invalide).
- **Stockage de la clé [proposé]** : uniquement **en mémoire côté
  serveur**, rattachée à la session anonyme, le temps de la visite. Jamais
  sur disque, jamais dans un journal, jamais dans une URL du site, jamais
  renvoyée au navigateur une fois saisie (le champ montre « •••• 7K3J »).
  Un redémarrage du conteneur l'efface : le visiteur la ressaisit.
- Le repli `SCRAPINGBEE_API_KEY` du `.env` reste interdit sur le VPS
  (règle 2026-09-06, inchangée).

## 6. Ce qui ne change pas

Tout `sourcing_intel_cli/` sauf les ajouts listés en §7.4 :
`proxies_providers.py` (modes, captcha, erreurs de clé), `scrape_from_disk.py`,
`data_quality.py`, `engine_and_database.py`, `nl_search.py`,
`chart_builder.py` (les dicts d'`option` ECharts ; seul le rendu change),
`data_coverage.py`, `datasets.py` (slug strict + `safe_child`, isolation
`sessions/<session_id>/`, nettoyage des sessions de plus de 48 h),
`demo_data.py`, `product_naming.py`, `rankings.py`. Les tests existants
doivent tous rester verts.

## 7. Comment c'est construit

### 7.1 Pile

- **FastAPI** + **Uvicorn** (un seul processus, un seul worker — l'état des
  relevés en cours et les clés vivent en mémoire, voir §7.4), **Jinja2**
  (échappement automatique activé), **HTMX** pour les fragments.
- Nouvelles dépendances épinglées en `==` comme les autres (règle
  2026-11-17) : `fastapi`, `uvicorn`, `jinja2`, `python-multipart`
  (formulaires), `itsdangerous` (cookie de session signé). Versions :
  **[à l'appréciation du constructeur]**, les plus récentes stables au
  moment de l'ajout.
- **HTMX** et **ECharts** servis comme fichiers statiques versionnés dans le
  dépôt **[choix de l'assistant]** (pas de CDN à l'exécution — cohérent avec
  « un projet fixe qui ne bouge que par nécessité »). Polices : Google Fonts
  ou fichiers locaux **[à l'appréciation du constructeur]**.

### 7.2 Organisation du code [à l'appréciation du constructeur, sauf mention]

Une proposition : `web/` à la racine (au même niveau que
`sourcing_intel_cli/`), avec `main.py` (app FastAPI, routes), `jobs.py`
(relevés en arrière-plan), `sessions.py` (session anonyme + clé en
mémoire), `templates/`, `static/`. Le cœur reste importé par
`from sourcing_intel_cli.xxx import …`. La logique de classement (§5.4 :
filtres, cartes, règles de données manquantes) va dans le cœur, en
fonctions pandas pures testées (par ex. `sourcing_intel_cli/best_picks.py`),
**pas** dans les templates.

### 7.3 Style

**[choix de l'assistant]** CSS écrit à la main avec des variables (`:root { --text:
#0f172a; --accent: #0f766e; … }`) plutôt que Tailwind : le site a 4 pages,
et Tailwind en production demande une étape de compilation (binaire ou
Node) dans le build Docker. Les variables gardent la porte ouverte à un
mode sombre.

### 7.4 Relevés en arrière-plan et résultats progressifs

- Un relevé tourne dans un **thread** (pool limité) : Playwright est utilisé
  en mode synchrone (`sync_playwright`), qui ne peut pas tourner dans la
  boucle asyncio de FastAPI.
- **Limites [choix de l'assistant]** : 1 relevé en cours par session ; **3 au maximum
  sur tout le serveur** (le VPS a 4 Go ; le 2026-12-26 un processus de
  l'utilisateur a été arrêté faute de mémoire sur sa machine — on reste
  prudent). Au-delà : message « Server busy, try again in a minute ».
- **Changement nécessaire dans le cœur** : aujourd'hui
  `_collect_html_pages` garde toutes les pages en mémoire et
  `sync_scraper` n'appelle `write_to_disk` qu'**à la fin** — un captcha en
  page 2 lève `TargetSiteBlockedError` et **la page 1 est perdue**. Il faut
  un rappel par page (par ex. paramètre `on_page(index, html)`) qui
  enregistre la page, la lit (`PageParser`), la valide
  (`run_quality_checks`) et l'insère (`add_*_to_db`) aussitôt. Le
  raccourcissement des noms (`product_naming`, un appel Groq groupé) se
  fait alors par page.
- **Suivi côté navigateur [choix de l'assistant]** : HTMX interroge le serveur toutes
  les ~2 s (`hx-trigger="every 2s"`) et reçoit uniquement les nouvelles
  lignes + l'état (page, temps restant, crédits). Plus simple que les
  websockets ou le streaming, et suffisant pour des pages qui arrivent
  toutes les minutes. L'interrogation s'arrête quand le relevé est fini.
- L'état d'un relevé (en cours / pages faites / offres / erreur et mode
  bloqué) vit en mémoire ; les données, elles, sont en SQLite dans
  `sessions/<session_id>/db/` comme aujourd'hui. Un redémarrage du
  conteneur interrompt les relevés en cours (acceptable).

### 7.5 Durées affichées

Les durées par page **doivent être mesurées avec de vrais relevés** dans
chaque mode avant d'être affichées (règle du projet : valider par de vrais
appels). Elles sont stockées dans `ScrapeMode` (nouveau champ, par ex.
`seconds_per_page`), à côté de `credits_per_page`. Les « ~1–2 min / page »
des maquettes sont des valeurs provisoires.

### 7.6 Sessions et sécurité

- Session anonyme : identifiant aléatoire dans un **cookie signé**
  (`HttpOnly`, `Secure`, `SameSite=Lax`), même rôle que l'actuel
  `_get_session_id()` ; même dossier `sessions/<session_id>/`.
- **Jeton CSRF** sur chaque formulaire et requête HTMX qui modifie l'état
  (lancer un relevé, saisir la clé, lancer une recherche NL).
- **Échappement** : Jinja2 en auto-échappement ; les données des graphiques
  passent par `tojson`. **Attention aux infobulles ECharts**, qui rendent
  du HTML par défaut : les noms de produits / fournisseurs scrapés doivent y
  être échappés (une XSS stockée de ce type a déjà été trouvée sur ce
  projet lors du passage au rendu ECharts brut).
- La recherche NL consomme la clé Groq **du propriétaire** : limiter le
  nombre de requêtes par session **[à l'appréciation du constructeur]**
  (par ex. 30 / heure).
- Journaux : jamais la clé, jamais l'URL ScrapingBee complète (elle
  contient la clé en paramètre).

### 7.7 Correction de données liée (cœur)

`data_coverage.mark_missing_values` : **`minimum_to_order` à 0 devient
manquant** (comme les notes à 0). Une MOQ de 0 n'existe pas sur le site ;
c'est `parse_moq_text` qui renvoie 0 quand le texte est absent. Mettre à
jour `unavailable_columns` / `missing_share` en conséquence et les tests.

### 7.8 Mise en ligne page par page [proposé, accepté]

Même VPS, même `docker-compose.yml`, même Caddy, même GitHub Action.

1. **Accueil + Help** sur le nouveau site. Streamlit passe sous un
   préfixe (`server.baseUrlPath = "classic"`, donc `/classic/…`) ; Caddy
   envoie `/classic/*` (websockets compris) au conteneur Streamlit et le
   reste au nouveau site. Les boutons de l'accueil pointent vers
   `/classic/…` pour Explore et Search. **La pastille de crédits
   n'apparaît qu'à l'étape 3 [choix de l'assistant]** : avant, la clé se
   saisit dans `/classic` et les deux sites ne partagent pas de session —
   une pastille « Add my key » sur l'accueil serait trompeuse.
2. **Explore** sur le nouveau site (jeu d'exemple + recherches faites sur
   le nouveau site). Limite assumée : les sessions des deux sites sont
   distinctes, donc une recherche faite dans `/classic` ne s'ouvre que dans
   l'Explore de `/classic` jusqu'à l'étape 3.
3. **Search** sur le nouveau site, avec les résultats progressifs.
4. **Retrait de Streamlit** : conteneur, `app.py`, dépendance `streamlit`,
   `.streamlit/` ; mise à jour de `CLAUDE.md` (section Stack, Structure,
   Historique des décisions), du `README`, du `Dockerfile` (port, healthcheck
   sur une route `/health`).

L'ancienne adresse `pickmysupplier.streamlit.app` (page « site has
moved », `site_move.py`, secret `MOVED_TO_URL`) reste telle quelle ; elle
tourne sur Streamlit Cloud, pas sur le VPS. `site_move.py` est conservé
tant que cette page existe.

### 7.9 Tests

- Tests existants : inchangés et verts.
- Nouveau cœur (`best_picks` ou équivalent) : tests pandas purs — filtre
  quantité/MOQ, MOQ inconnue, offres sans note, jeu sans aucune note,
  règle « Best balance », égalités.
- Site : `fastapi.testclient.TestClient` — chaque page répond, la clé
  n'apparaît jamais dans le HTML renvoyé, CSRF refusé sans jeton,
  isolation entre deux sessions, relevé simulé (faux `sync_scraper` comme
  dans les tests AppTest actuels) qui bloque en page 2 et garde la page 1.
- Avant chaque bascule (§7.8) : vérification dans un vrai navigateur, puis
  un vrai relevé en production.
- `python -m pytest` et `python -m ruff check .`, tabulations, docstrings
  Sphinx (conventions de `CLAUDE.md`).

## 8. Limites connues

- La **MOQ perd son unité** au parsing (« 2 cartons » → 2) ; c'est presque
  toujours des pièces. Le filtre de quantité suppose des pièces. Noté dans
  Help.
- Le prix comparé est le **bas de la fourchette** : le vrai prix dépend de
  la quantité (paliers), que le site source ne donne pas dans les
  résultats.
- Clés et relevés en cours perdus au redémarrage du conteneur.
- Le scraping en direct reste fragile (captcha, 75 crédits/page en mode
  Results page) ; l'exemple gratuit reste le chemin garanti.

## 9. Laissé au constructeur

Versions exactes des nouvelles dépendances, organisation fine de `web/`,
textes exacts des pages (dans l'esprit des maquettes), polices locales ou
Google Fonts, détails visuels non couverts par la palette, bascule ou
redirection en fin de relevé (§5.3), comportement quand le coût dépasse le
solde (§5.3), limite de la recherche NL (§7.6).
