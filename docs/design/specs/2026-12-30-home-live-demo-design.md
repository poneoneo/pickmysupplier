# Accueil « Signal rouge » : démo jouable et nouvelle identité

Status: approuvé le 2026-12-31 (maquette et spec).
Remplace la version du 2026-12-30 (direction « bold », vert nuit), abandonnée.

Légende : **[décidé]** = choisi ou confirmé par l'utilisateur ;
**[choix de conception]** = tranché en rédigeant.

Maquette jouable, qui fait foi pour l'apparence :
`docs/design/specs/2026-12-30-home-live-demo-mockup.html`.

## Pourquoi

L'accueil actuel est plat et explique le site avec des listes. Le visiteur doit
**voir** en quelques secondes qu'un fournisseur inconnu peut lui faire
économiser de l'argent, et avoir envie de rouvrir le site avant chaque commande
en gros **[décidé]**.

## Principes

1. **Montrer plutôt qu'expliquer** **[décidé]** : l'objet dit lui-même
   comment on s'en sert. Corollaire : rien n'a l'air cliquable s'il ne l'est pas.
2. **Aucune animation automatique** **[décidé]** : rien ne bouge sans un geste
   du visiteur. Pas de lecture au chargement, pas de bouton « Replay ».
3. **Lisible sans plisser les yeux** **[décidé]** : 20 px au minimum sur
   ordinateur, 18 px sur téléphone.
4. **Rien d'inventé** : chaque phrase de la page décrit ce que le site fait
   réellement, et les chiffres viennent du code ou du jeu d'exemple.

## Identité « Signal rouge » **[décidé]**

### Le carré

Un carré = une offre. Le même dessin sert partout : logo, bande, cartes,
tableau, légende, favicon.

| Carré | Sens |
|---|---|
| Croix blanche sur rouge | Le meilleur achat |
| Croix blanche sur bleu | La moins chère ou la mieux notée |
| Point blanc sur bleu | Accepte la quantité |
| Point bleu sur blanc | Demande une commande plus grosse |

Si une offre cumule les rôles, **le rouge l'emporte**. Le dessin est défini une
seule fois (macro Jinja `_marks.html`, SVG en ligne) **[choix de conception]**.
La forme (croix, point) porte déjà une partie du sens, et chaque carré qui
informe a un équivalent texte : la couleur n'est jamais seule.

### Couleurs

| Rôle | Valeur |
|---|---|
| Bleu nuit (marque, boutons, curseur) | `#15296b` |
| Rouge (le meilleur achat) | `#d1125a` |
| Jaune (l'économie) | `#ffd60a` |
| Encre (titres, chiffres) | `#0d1836` |
| Texte / texte discret | `#2c3752` / `#485370` |
| Fond / traits | `#f1f4f9` / `#d3dae8` |
| Seconde moitié des titres | `#4a66b8` |

Dans la démo et sur les autres pages, le rouge ne désigne que le meilleur achat
et le jaune que l'économie. Seules exceptions, sur l'accueil et comme dans la
maquette : « Find them. » et le bouton principal en rouge ; le bouton et « Start
here. » de la bande finale en jaune.

Contrastes mesurés : texte discret sur blanc 7,6:1 ; encre sur jaune 12,4:1 ;
bleu des titres sur le fond 4,9:1. Le rouge sur jaune (3,8:1) ne sert qu'à un
dessin, jamais à du texte.

### Polices

- **Archivo** (large) : nom du site et grands titres.
- **Inter** : tout le reste, chiffres compris (chiffres de même largeur).
- **IBM Plex Mono disparaît** : l'aspect « imprimante » est rejeté **[décidé]**.

Chargées par Google Fonts, comme aujourd'hui.

| Texte | Ordinateur | Téléphone |
|---|---|---|
| Titre principal | 79 px | 35 px |
| Titre de section | 42 px | 28 px |
| Montant économisé | 70 px | 60 px |
| Question du curseur | 29 px | 23 px |
| « 6 of 8 offers accept this order » | 25 px | 20 px |
| Paragraphe de section | 24 px | 20 px |
| Prix du tableau | 26 px | 22 px |
| Nom du fournisseur | 22 px | 20 px |
| **Minimum** (légendes, en-têtes, pied) | **20 px** | **18 px** |

Deux exceptions : le nom à côté du logo sur téléphone (17 px) et les nombres
des axes du graphique (18 et 16 px environ). La bascule ordinateur / téléphone
se fait à 960 px.

## La page, de haut en bas

Textes en anglais, repris de la maquette.

1. **Navigation** : logo aux trois carrés, Explore, Search, Help, **pastille des
   crédits conservée** (absente de la maquette ; placée entre les liens et le
   bouton, sur sa propre ligne au téléphone), bouton « Start a search » →
   `/search`.
2. **Haut de page** : « Somewhere, someone sells it for less. Find them. »,
   « Say how many you need. … », bouton « Try it on the example » →
   `/explore?dataset=example`, et « No account. Live searches use your own free
   ScrapingBee key. »
3. **La démo** (section suivante), surmontée d'une bande de 8 grands carrés.
4. « Open it before every bulk order. »
5. **Search live** : exemple figé d'un relevé de 3 pages. Crédits, offres et
   durée sont **calculés depuis `SCRAPE_MODES`** (aujourd'hui 225 crédits,
   ≈ 180 offres, ≈ 2 min), jamais écrits en dur.
6. **Ask in plain English** : une question, les filtres compris, le résultat.
7. **Know what's missing** : trois colonnes, « In every live search »,
   « Sometimes empty », « In the example only ».
8. **Appel final** sur bande bleue pleine largeur, puis pied de page.

Retirés : « How it works », « What we collect » et « Charts you get ». Leur
contenu utile est repris par les blocs 5 à 7 et par la démo.

## La démo

### Données

Les 8 offres « phone case » du jeu d'exemple, **aucun relevé réel**. Le pied de
page dit que les offres d'exemple sont fictives. Affichage : « demo supplier
04 » devient « Supplier 04 » ; pays en anglais par `country_display_name`.

### Ce qui réagit au curseur (1 à 120, départ à 20)

- la phrase « 6 of 8 offers accept this order. Order 50 and 1 more opens up. » ;
- la bande : un carré par offre, **toujours de la moins chère à la plus chère**,
  seul le dessin change ;
- les cartes Cheapest et Best rated, et la carte jaune de l'économie ;
- le tableau : offres possibles par prix croissant, puis celles qui demandent
  plus ; les lignes glissent à leur nouvelle place en 0,42 s ;
- le graphique prix / note : point rouge pour le meilleur achat, points creux
  pour les offres hors de portée, pointillé à la note médiane.

Repères cliquables sous le curseur : 1, 20, 50, 100. Le seuil 10 existe aussi,
mais son repère toucherait celui de 20.

### Règles de calcul

- Offre possible : commande minimum ≤ quantité.
- Meilleur achat = `best_balance` de `best_picks.py` : la moins chère parmi les
  offres notées au moins à la médiane.
- **Économie = (prix médian des offres possibles − prix du meilleur achat) ×
  quantité.** La carte affiche les deux prix, pour qu'on puisse refaire le
  calcul. Si elle n'est pas positive : « No saving yet » et « More offers open
  from N units. »

Valeurs attendues, vérifiées avec le code Python sur le jeu d'exemple :

| Quantité | Offres possibles | Meilleur achat | Économie |
|---|---|---|---|
| 1 | 3 | Supplier 13, $161.45 | aucune |
| 10 | 4 | Supplier 13, $161.45 | $17 |
| 20 | 6 | Supplier 04, $111.38 | $953 |
| 50 | 7 | Supplier 06, $35.55 | $6,052 |
| 100 | 8 | Supplier 04, $72.01 | $6,198 |

### Une seule source pour les règles **[choix de conception]**

La maquette recopie les règles en JavaScript ; **le site ne le fera pas**. Le
résultat ne change qu'à 5 seuils (1, 10, 20, 50, 100). Le serveur calcule donc
ces 5 états avec `filter_offers` et `best_picks`, et les place dans la page
(JSON dans un `<script type="application/json">`) : offres, puis pour chaque
seuil les trois choix, le prix médian et la note médiane. Le navigateur prend
l'état du plus grand seuil ≤ quantité et ne fait que la multiplication finale.

Calcul fait une fois par processus et préparé au démarrage, à la place des
graphiques actuels (`demo_charts` / `warm_demo_charts`).

### Cas particuliers

- **Sans JavaScript** : le serveur affiche l'état complet à 20 unités ; le
  curseur est masqué.
- **Exemple indisponible** : la bande et la démo sont omises, le reste de la
  page s'affiche, l'échec est journalisé. Jamais d'erreur.
- **« Réduire les animations »** : les lignes changent de place sans glisser.
- **Clavier et lecteurs d'écran** : curseur natif (`input type="range"`),
  valeur annoncée « 20 units », focus visible. La phrase des offres possibles
  est annoncée quand on relâche le curseur, pas à chaque pas.
- **Téléphone** : glisser le curseur ne fait pas défiler la page ; colonne
  « Minimum order » masquée, l'information restant dans le carré.
- **Encart « Ask in plain English »** de la démo : c'est un lien vers Explore,
  pas un faux champ de saisie.

## Effets sur le reste du site

1. **En-tête, pied de page et favicon** changent sur toutes les pages, sinon le
   logo sauterait d'une page à l'autre **[choix de conception]**.
2. **Couleurs et polices des autres pages** **[décidé]** : remplacer les
   valeurs communes de `site.css` et de `web/charts.py` (vert → bleu nuit, Plex
   Mono → Inter). La disposition et les tailles d'Explore, Search et Help ne
   bougent pas ; leur refonte est un projet suivant. La page admin reprend ces
   valeurs communes : la contrôler à l'œil aussi.
3. **« Best balance » devient « Best buy » dans Explore** **[décidé]** : un
   seul nom pour la même chose. La clé interne `best_balance` ne change pas.
4. **Afficher les filtres compris** sous chaque réponse en langage naturel
   **[décidé]**. L'accueil promet « You can always see exactly what was asked
   of the table », ce qu'Explore ne fait pas aujourd'hui. C'est donc à
   livrer avant l'accueil.
5. **Mesure d'audience** : fonctionnalité `home_demo`, étapes `shown` et
   `changed` (au plus une fois par chargement de page, sans la quantité
   choisie). À déclarer dans `FEATURES`, `SUCCESS_STEP` et les libellés de la
   page admin.
6. **ECharts n'est plus chargé sur l'accueil** : le graphique de la démo est un
   petit SVG. Les autres pages le gardent.
7. **README** : la partie sur l'accueil est à réécrire.

## Écarts voulus entre la maquette et le site

- Pastille des crédits ajoutée à la navigation.
- Règles calculées par le serveur, pas en JavaScript.
- L'encart « Ask in plain English » devient un lien.

## Non-objectifs

Refonte de la disposition d'Explore, Search et Help ; choix du produit dans la
démo ; mode sombre ; vidéo ; nouvelle dépendance ; évolution du logo (un avis de
l'utilisateur pourra suivre).

## Ordre de livraison

1. Identité commune : couleurs, polices, logo, favicon, en-tête, pied de page.
2. Explore : filtres compris affichés, « Best buy ».
3. Accueil : démo, sections, mesure d'audience, README.

Une PR par étape. La PR 52 (mesure de tous les visiteurs), encore ouverte,
touche aussi `base.html` et `site.css` : la fusionner ou la fermer avant
l'étape 1 évite des conflits.

## Vérifications

- **Tests** : les 5 lignes du tableau d'économies ; 8 offres complètes (prix,
  commande minimum, note) dans la catégorie ; page rendue quand l'exemple
  échoue ; chiffres du relevé issus de `SCRAPE_MODES` ; étapes `home_demo`
  acceptées par `POST /t`. Les tests actuels sur « Charts you get » et
  `demo_charts` sont remplacés.
- **Vrai navigateur** : souris, clavier, sans JavaScript, « réduire les
  animations », aucune erreur de console.
- **Largeurs** : 320, 360, 390, 768, 1024, 1440 et 1920 px, sans débordement
  ni tableau coupé, et aucun texte sous le minimum hors exceptions.
- **Comparaison** d'une capture du site avec la maquette, à 1440 et 390 px.
