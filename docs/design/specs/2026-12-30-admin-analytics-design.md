# Page admin : journal, alertes et mesure d'audience

Status: brouillon — décisions prises en chat le 2026-12-30, en attente de
validation de la version écrite.

Légende : **[décidé]** = choisi par l'utilisateur ; **[proposé]** = proposé
pendant la conception et accepté (« ok ça me va ») ; **[choix de conception]** = tranché en rédigeant, à vérifier à la relecture ;
**[constructeur]** = laissé à qui construit, sans effet visible.

## 1. Pourquoi

Le propriétaire veut **savoir ce qui ne marche pas** et **ce qu'il faut
améliorer** sur pickmysupplier.com **[décidé]** :

1. voir la journalisation, et surtout les **alertes** quand quelque chose a
   échoué ;
2. savoir **combien de temps** les visiteurs restent, **sur quelles pages**
   ils cliquent et **combien de temps ils passent sur chaque fonctionnalité** ;
3. être **prévenu sur son téléphone** quand quelqu'un visite le site et quand
   une erreur arrive **[décidé]**.

Aujourd'hui le site ne garde presque rien : sessions anonymes effacées après
48 h, relevés en mémoire, un journal texte (`logs/app.log`) illisible pour
une page. Rien ne mesure l'usage.

## 2. Objectifs, non-objectifs, anti-objectifs

**Objectifs**
- Une page `/admin` réservée au propriétaire, organisée en **vues qui
  partagent la même période** (organisation B **[décidé]**).
- Des événements structurés (visites, usage des fonctionnalités, incidents)
  enregistrés sur le VPS.
- Des notifications **ntfy** **[décidé]** pour chaque nouvelle visite et
  chaque incident, sans avalanche.

**Non-objectifs**
- Comptes multiples, rôles, inscription : un seul administrateur.
- Enregistrement de session (« replay »), cartes de chaleur, suivi entre
  sites, publicité.
- Outil tiers d'audience (Google Analytics, Plausible…) : écarté (§4).
- Envoi de courriels.

**Anti-objectifs** (ce qui ferait échouer le projet même si « ça marche »)
- Une mesure qui exigerait un **bandeau de consentement aux cookies**.
- Stocker une **adresse IP**, un texte saisi (mots-clés, questions, clé
  ScrapingBee) ou quoi que ce soit qui identifie une personne.
- Un téléphone qui sonne pour chaque robot ou des dizaines de fois par
  heure.
- Une page admin accessible sans mot de passe, ou un mot de passe stocké en
  clair.
- Une mesure qui ralentit le site ou casse une page si elle échoue.

## 3. Contraintes

- Pile existante (voir `CLAUDE.md`) : FastAPI + Jinja2 + HTMX, un seul
  processus Uvicorn, SQLite, ECharts 5.6.0 vendu, CSS à la main, fichiers
  statiques versionnés par `static_url`, conventions du projet (tabulations,
  docstrings Sphinx, dépendances épinglées `==`, `python -m pytest`).
- VPS 4 Go : rien de lourd. Aucune nouvelle dépendance si la bibliothèque
  standard suffit.
- Vie privée **[proposé]** : mesure **anonyme**, sans IP, sans suivi
  inter-sites, conservation **90 jours** — conforme à l'esprit de la loi 25
  (Québec) et du RGPD sans bandeau de cookies ; une phrase dans la page Help.
- Site en anglais (textes visibles en anglais, y compris la page admin) ;
  ce document est en français.
- Projet portfolio, non commercial (`CLAUDE.md`).

## 4. Approches envisagées

| | Approche | Verdict |
|---|---|---|
| **A** | **Tout fait maison dans le site** : un petit script de mesure, des événements en SQLite, une page `/admin` en Jinja2 + ECharts, ntfy | **Retenue [décidé]** : léger, données 100 % chez soi et anonymes, mesure exactement ce qui est demandé (temps par fonctionnalité), erreurs et audience au même endroit, vrai projet d'analyste (modèle d'événements, SQL, tableau de bord). Quelques jours de travail. |
| B | Umami ou Plausible auto-hébergé sur le VPS | Écartée : un service et une base de plus sur 4 Go (Plausible gourmand), surtout des pages vues, alertes à faire à part. |
| C | Service en ligne (Google Analytics, Plausible hébergé) | Écartée : bandeau de cookies et données chez Google, ou ~9 $ US/mois ; pas d'alertes d'erreur. |

Organisation de la page : trois maquettes comparées (une page / vues /
incidents d'abord), refaites puis
vérifiées sur 5 largeurs ; **B retenue [décidé]** (maquette locale, non committée).

## 5. Ce que le site enregistre

### 5.1 Visites et usage (côté navigateur) [proposé]

- **Une visite** = la durée de vie d'un onglet sur le site
  (`sessionStorage`) : un identifiant aléatoire (128 bits), **sans lien**
  avec le cookie de session existant ni avec la clé ScrapingBee. Aucun
  nouveau cookie.
- **Une visite n'est comptée que si le navigateur exécute le script de
  mesure** (écarte presque tous les robots) ; en plus, le serveur rejette
  les agents utilisateurs de robots connus **[choix de conception]**.
- **Tout le monde est mesuré pareil**, y compris les navigateurs qui
  envoient *Do Not Track* ou *Global Privacy Control* **[décidé, 2026-12-30,
  après la mise en ligne]** : le propriétaire veut voir le parcours de chaque
  visiteur pour améliorer le site (Brave envoie GPC par défaut). La mesure
  reste anonyme, rien n'est vendu ni partagé, et la page Help le dit
  honnêtement et propose un interrupteur « Don't count my visits ». (Version
  initiale : rien n'était mesuré pour ces navigateurs.)
- Données d'une visite : page d'arrivée, **provenance en catégorie**
  (`google`, `linkedin`, `github`, `direct`, `other` — jamais l'URL
  complète du référent), type d'appareil (`desktop` / `mobile` / `tablet`,
  déduit de la largeur d'écran), durée, pages vues.
- **Temps** : compté seulement quand l'onglet est **visible**
  (`visibilitychange`), envoyé par battements toutes les 15 s et à la
  fermeture (`navigator.sendBeacon`, `pagehide`).
- **Fonctionnalités mesurées** (liste fermée côté serveur) et leurs étapes
  (entonnoirs) :

| Fonctionnalité | Étapes (entonnoir) |
|---|---|
| `explore_filters` | filtre modifié → cartes affichées |
| `best_picks` | cartes affichées → carte cliquée / ligne consultée |
| `nl_question` | zone ouverte → question posée → réponse obtenue → graphique affiché |
| `csv_export` | export cliqué |
| `search` | page ouverte → estimation affichée → recherche lancée → première page reçue → terminée / bloquée / relancée |
| `key` | formulaire ouvert → clé ajoutée → clé refusée |
| `help` | page ouverte |

  **Définitions** **[choix de conception]** :
  - *Temps passé sur une fonctionnalité* : pour une fonctionnalité qui est
    une page (`search`, `help`), le temps visible passé sur cette page ;
    pour une fonctionnalité dans une page (`explore_filters`, `best_picks`,
    `nl_question`, `key`), le temps visible entre sa première et sa dernière
    étape dans la visite ; `csv_export` n'a pas de durée (nombre seulement).
  - *Abandon* : part des visites qui ont atteint la première étape d'un
    entonnoir sans atteindre sa dernière étape « réussie » avant la fin de
    la visite (pour `search`, « terminée » ; « bloquée » compte comme un
    échec, pas un abandon, et apparaît à part).
  Seul le **nom** de l'étape est enregistré, jamais le contenu (pas les
  mots-clés, pas la question, pas la clé). Les étapes « côté serveur »
  (réponse obtenue, recherche terminée…) sont enregistrées par le serveur
  lui-même, pas par le navigateur **[choix de conception]** (plus fiable,
  rien à falsifier).
- Le script de mesure est chargé en `defer`, versionné par `static_url`,
  n'attend jamais de réponse, et une erreur de mesure n'affecte jamais la
  page. Il n'est pas chargé sur `/admin`.

### 5.2 Point d'entrée de mesure

- `POST /t` (JSON, ≤ 4 Ko). `sendBeacon` ne peut pas ajouter l'en-tête
  CSRF : à la place, le serveur exige **soit** un en-tête `Origin` égal au
  domaine du site, **soit** `Sec-Fetch-Site: same-origin` ; une requête
  sans aucun des deux est rejetée (mieux vaut perdre une rare visite dont
  l'extension retire ces en-têtes que laisser n'importe qui fabriquer des
  visites et des notifications) **[choix de conception]**. Le serveur
  valide le schéma (types d'événements, noms de pages et de
  fonctionnalités dans des listes fermées, valeurs bornées) et limite à
  120 événements par minute **par visite** et 600 par minute par client.
  La clé « client » (`client_key`, dérivée de l'IP comme dans
  `web/rate_limit.py`) reste **uniquement en mémoire**, n'est jamais écrite
  en base ni dans un journal **[choix de conception]**. Réponse `204`
  toujours (aucune information renvoyée).
- **Rattacher les étapes côté serveur à la visite** **[choix de conception]** : le script de mesure ajoute l'identifiant de visite dans
  un en-tête `X-Visit-Id` à chaque requête HTMX (`htmx:configRequest`).
  Le serveur l'utilise pour enregistrer ses propres étapes (« réponse
  obtenue », « recherche terminée » — l'identifiant est mémorisé dans le
  relevé au lancement et repris par `on_finish`). Ce n'est pas un cookie et
  il n'est **pas** relié au cookie de session : la séparation voulue en
  §5.1 est conservée. Un identifiant absent ou mal formé = **aucune étape
  enregistrée** (décision du 2026-12-30 : un visiteur qui a refusé la mesure
  n'envoie pas d'identifiant, et la page Help promet que rien n'est mesuré
  pour lui) ; les incidents, sans donnée visiteur, restent enregistrés.
- **Provenance** calculée **dans le navigateur** à partir de
  `document.referrer` ; seule la catégorie est envoyée **[choix de conception]**.

### 5.3 Incidents (côté serveur) [proposé]

Enregistrés par le serveur avec un **type**, une **gravité**
(`error` / `warning` / `info`), la page ou fonctionnalité concernée et un
message court sans donnée personnelle :
- erreur serveur non rattrapée (réponse 500) — gestionnaire d'exceptions ;
- recherche `blocked`, `failed`, `key_error` (à la fin d'un relevé,
  `JobManager.on_finish`) ;
- question en langage naturel sans réponse (Groq en erreur) ;
- démarrage de l'application (sert de marqueur de « déploiement ») ;
- dépassement d'une limite de requêtes (gravité `info`, non notifié ;
  **au plus une ligne par empreinte et par minute**, pour qu'un attaquant
  ne puisse pas remplir la base) **[choix de conception]**.
- Le marqueur de démarrage (« déploiement ») est de gravité `info` : visible
  sur la ligne du temps, **non notifié** **[choix de conception]**.

Les messages d'erreur ne doivent jamais contenir la clé ScrapingBee ni une
URL qui la porte (réutiliser l'assainissement existant).

### 5.4 Stockage et conservation

- Base SQLite dédiée `analytics/analytics.sqlite` sur un **nouveau volume
  Docker** `analytics` (persiste entre les déploiements, séparé de
  `sessions/` qui est purgé à 48 h) **[choix de conception]**. Mode WAL.
  Font partie du projet : l'ajout du volume dans
  `deploy/docker-compose.yml`, la création du dossier avec le bon
  propriétaire dans le `Dockerfile` (comme `sessions/` et `logs/`), et la
  documentation de `NTFY_URL`, `NTFY_TOPIC`, `ADMIN_PASSWORD_HASH` dans
  `deploy/.env.example` et `CLAUDE.md`.
- Tables (indicatif, **[constructeur]** pour le détail) : `visits`
  (id, début, fin, page d'arrivée, provenance, appareil, temps visible),
  `page_views`, `feature_events` (visite, fonctionnalité, étape, durée,
  instant), `incidents` (instant, type, gravité, cible, message, empreinte
  de regroupement).
- **Effacement après 90 jours**, par la boucle de purge horaire existante
  (`web/main.py::_purge_loop`).

## 6. Notifications ntfy [décidé : ntfy]

- Configuration serveur (`deploy/.env`, jamais commitée) : `NTFY_URL`
  (défaut `https://ntfy.sh`), `NTFY_TOPIC` (sujet aléatoire long — c'est
  la seule protection : qui connaît le sujet lit les messages). Sans
  `NTFY_TOPIC`, aucune notification (développement local, tests).
- **Nouvelle visite** **[proposé]** : une notification par visite, envoyée
  au premier événement de la visite. Contenu minimal, par exemple
  « Visit · /explore · desktop · from LinkedIn ». **Au-delà de 10 visites
  par heure**, les suivantes sont regroupées en un résumé envoyé à la fin de
  l'heure (« 12 more visits in the last hour »).
- **Incident** **[proposé]** : gravité `error` et `warning` notifiées ; une
  même empreinte (type + cible) n'envoie qu'**un message par 15 minutes**,
  le suivant indiquant le nombre d'occurrences. Priorité ntfy haute pour
  `error`.
- Envoi en arrière-plan (thread), délai maximal 5 s, échec journalisé et
  ignoré : une panne de ntfy ne gêne jamais le site.
- Jamais d'IP, de texte saisi, de clé ni d'URL complète dans un message.

## 7. Accès à la page admin [proposé]

- `/admin` et ses vues exigent une **connexion** ; sinon redirection vers
  `/admin/login`.
- **Un seul mot de passe**, choisi par le propriétaire, stocké **haché**
  dans `deploy/.env` (`ADMIN_PASSWORD_HASH`, scrypt via `hashlib`, sel
  aléatoire). Une commande `python -m web.admin_password` demande le mot de
  passe (`getpass`, sans écho) et affiche la ligne à copier dans `.env` ;
  c'est **le propriétaire qui la lance** — le mot de passe n'est jamais saisi
  par quelqu'un d'autre. Sans `ADMIN_PASSWORD_HASH`, `/admin` répond 404.
- Formulaire POST avec jeton CSRF ; comparaison en temps constant ;
  **5 tentatives par 15 minutes** par client ; message d'échec générique.
- Connexion valable 12 h (drapeau `admin` + horodatage dans la session
  signée), bouton de déconnexion.
- **Ne pas compter le propriétaire** **[choix de conception]** : les
  événements reçus d'un navigateur connecté en admin sont ignorés ; et la
  page admin propose un interrupteur « Ne pas compter ce navigateur » qui
  pose un drapeau local (`localStorage`) lu par le script de mesure — utile
  sur le téléphone ou quand la connexion admin a expiré. Le même
  interrupteur est proposé aux visiteurs sur la page Help.
- Pages admin : `noindex`, `Cache-Control: no-store`.

## 8. La page admin (organisation B) [décidé]

Barre du haut : nom + « Admin », les quatre vues, à droite le sélecteur de
période (24 h / 7 j / 30 j / 90 j, conservé dans l'URL) et « mis à jour il y
a … ». Style du site (clair, Inter, chiffres en IBM Plex Mono, accent
`#0f766e`), principes de design : période toujours visible, chaque
chiffre accompagné de sa preuve, une phrase sous chaque bloc, pas de rangée
de cartes décoratives, pas de pastilles.

1. **Vue d'ensemble** (= maquette A) : ligne d'état (« tout fonctionne » ou
   l'alerte ouverte la plus grave) ; quatre relevés avec leur évolution vs
   période précédente (visites, durée médiane, recherches lancées dont
   bloquées, questions posées dont sans réponse) ; **visites par jour avec
   les incidents placés sur la même ligne du temps** ; incidents récents ;
   « Où passe le temps » (temps moyen et abandon par fonctionnalité) ;
   pages les plus vues et provenance.
2. **Visites** : visites par jour ; durée des visites (répartition) ;
   pages d'arrivée ; pages les plus vues ; provenance ; appareils ;
   la liste des 50 dernières visites (heure, page d'arrivée, appareil,
   provenance, durée, pages vues).
3. **Fonctionnalités** (= maquette B) : tableau de toutes les
   fonctionnalités (visiteurs, temps moyen, abandon, évolution) ; un clic
   sur une ligne affiche son **entonnoir** (§5.1) et son évolution.
4. **Incidents et journal** : incidents regroupés par empreinte (ouverts =
   survenus dans les dernières 24 h ; sinon résolus), gravité, nombre,
   première et dernière occurrence ; filtres gravité / type ; en dessous le
   **journal brut** des 200 derniers événements serveur.

Graphiques en ECharts (thème clair existant, `chart_context`). Données
calculées en SQL côté serveur ; rien de lourd côté navigateur.

**Vides et absences** : chaque bloc a un état vide explicite (« No visits in
this period yet »), et « aucune donnée » ne doit jamais se lire comme
« zéro » ni comme « tout va bien ».

## 9. Ce qui reste au constructeur

Schéma exact des tables et index ; découpage en modules (`web/analytics/` ou
équivalent) ; détail des requêtes SQL ; libellés anglais exacts ; liste des
agents de robots ; détails visuels non couverts par la maquette ; tests.

## 10. Tests attendus

- Mesure : schéma validé, `Origin` exigé, limites, DNT/GPC mesurés, aucune
  IP ni texte saisi en base, robots rejetés.
- Notifications : une par visite, regroupement au-delà de 10/h, dédoublonnage
  des incidents sur 15 min, panne ntfy sans effet sur le site, contenu des
  messages sans donnée personnelle (ntfy simulé).
- Admin : 404 sans hash configuré, redirection sans connexion, mot de passe
  faux / juste, limite de tentatives, CSRF, expiration à 12 h, `no-store`.
- Calculs : relevés, évolution vs période précédente, entonnoirs, médiane,
  états vides, purge à 90 jours.
- Vérification visuelle avec un outil de capture sur plusieurs largeurs et dans un vrai
  navigateur avant mise en ligne ; `Caddyfile` inchangé (sinon le valider
  avec le vrai Caddy).
