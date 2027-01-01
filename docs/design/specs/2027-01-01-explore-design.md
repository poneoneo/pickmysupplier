# Explore « la meilleure offre d'abord »

Status: approuvé le 2027-01-01.

Légende : **[décidé]** = choisi ou confirmé par l'utilisateur ;
**[choix de conception]** = tranché en rédigeant.

Maquette jouable, qui fait foi pour l'apparence :
`docs/design/specs/2027-01-01-explore-mockup.html` (direction B, avec le
surligneur). Elle part de la spec de l'accueil
(`2026-12-30-home-live-demo-design.md`), dont l'identité, les carrés et les
principes s'appliquent ici sans changement.

## Pourquoi

Explore est la page où arrive le visiteur après « Try it on the example ». Elle
a pris les couleurs Signal rouge, mais pas le style de l'accueil : texte de 14 à
16 px, petit champ de quantité, trois cartes de même poids, puis un long
tableau. **Ce qui doit sauter aux yeux en premier, c'est la meilleure offre
pour la quantité voulue** **[décidé]**.

## Ce que voit le visiteur, de haut en bas

1. **En-tête de page** : « Explore » (Archivo), à droite le choix du jeu de
   données (« Example · 80 offers, made up » pour l'exemple) et « Download
   CSV ».
2. **Quantité** : le grand curseur de l'accueil (« Units you need », valeur en
   gros à droite, repères cliquables en dessous) **[décidé]**. Juste dessous,
   une phrase : « **73 offers** can take 50 units. 7 need a bigger order and are
   set aside. »
3. **La démo en grand (direction B)** **[décidé]** :
   - à gauche, **un mur de carrés, un par offre**, de la moins chère à la plus
     chère, avec la légende des quatre carrés et « One square = one offer,
     cheapest first. » ;
   - à droite, **« Cheapest that can ship · for N units »** : les 7 offres les
     moins chères qui acceptent la quantité, chacune avec son carré,
     fournisseur, produit, commande minimum, note, pays et prix ; le Best buy y
     figure toujours (il prend la 7e place s'il n'est pas dans les 7), avec
     l'étiquette rouge « BEST BUY » ; la moins chère et la mieux notée ont leur
     étiquette bleue.
4. **La question en langage naturel**, remontée juste sous la démo (elle est
   aujourd'hui sous le tableau) **[choix de conception]**.
5. **Le tableau « All offers »** : un carré devant chaque ligne, la ligne Best
   buy avec un liseré rouge à gauche, « Best buy » écrit en rouge en fin de
   ligne, et les offres qui demandent une plus grosse commande en gris avec
   « needs N+ ».
6. **Les graphiques fixes**, en bas comme aujourd'hui.

### Le surligneur **[décidé]**

Le nom du fournisseur Best buy et son prix sont surlignés en jaune, dans la
liste et dans le tableau, « comme si quelqu'un avait surligné sans bien tenir
le feutre » : trait penché, bouts irréguliers, qui déborde des mots. Pas une
étiquette nette. Chaque trait a un angle un peu différent. Le dessin est une
image SVG en CSS (aucune dépendance) ; il reste décoratif, le texte « Best
buy » porte le sens **[choix de conception]**. La ligne Best buy n'a plus de
fond rose, qui salissait le jaune **[décidé]**.

## Règles

- **Une seule source pour les choix** **[choix de conception]** : le serveur
  calcule tout avec `best_picks.py`, comme aujourd'hui. Le curseur ne calcule
  rien dans le navigateur : il change la quantité et recharge le bloc des
  résultats par HTMX (délai de 250 ms après le dernier mouvement). Sans
  JavaScript, la page reste complète et le curseur devient un champ nombre avec
  un bouton « Apply ».
- **Quantité** : le curseur va de 1 à la plus grande commande minimum du jeu,
  arrondie au-dessus sur un repère (exemple : 100 → 100 ; 2000 → 2000). Les
  repères : 1, 10, 20, 50, 100, 200, 500, 1000, … jusqu'à ce maximum. Un champ
  nombre à côté de la valeur accepte n'importe quelle quantité (règles actuelles
  de `parse_quantity`) **[choix de conception]**.
- **Sans quantité** (arrivée sur la page) : la valeur affichée est « Any
  quantity », le curseur est à gauche, aucune offre n'est grisée, et la liste
  s'intitule « Cheapest offers » **[choix de conception]**.
- **Mur de carrés** : au plus 240 carrés (les 240 moins chères) ; au-delà, une
  ligne dit « First 240 of N offers » **[choix de conception]**.
- **Tableau** : les 20 premières lignes, puis un bouton « Show all N offers »
  qui déplie le reste sans requête (le serveur envoie tout ; sans JavaScript
  tout est visible). Tri par colonne, notes « N offers hidden — show » et
  téléchargement CSV inchangés.
- **Jeu sans notes** (certaines recherches en direct) : pas de Best buy ; les
  cartes restent « Cheapest » et « Lowest MOQ » ; le surligneur va sur la moins
  chère, l'étiquette dit « CHEAPEST » **[choix de conception]**.
- **Note minimum** : le champ actuel reste, à côté du curseur, en plus petit
  (toujours 20 px) **[choix de conception]**.
- **Lisibilité** : 20 px au minimum sur ordinateur, 18 px sur téléphone, comme
  l'accueil **[décidé]**. Sur téléphone, le mur passe au-dessus de la liste, et
  le tableau garde fournisseur, prix, commande minimum et note ; pas de
  débordement horizontal de la page.
- **Mesure d'audience** : les étapes actuelles (`explore_filters:changed`,
  `best_picks:shown`, `csv_export:clicked`, questions) sont gardées ; le
  curseur déclenche `explore_filters:changed` **[choix de conception]**.
- Pas de nouvelle dépendance ; pas d'animation automatique (seul le geste du
  visiteur fait bouger quelque chose).

## Non-objectifs

Search et Help (projets suivants, même style) ; changer les règles des choix ;
la « Vue Canada » ; les graphiques fixes (seulement leurs tailles de texte).

## Vérifications

Tests de rendu (carrés et étiquettes selon la quantité, Best buy surligné,
« Any quantity », jeu sans notes, plus de 240 offres, 20 premières lignes),
test que le curseur envoie la quantité et que la réponse redessine le bloc,
vérification dans un vrai navigateur sur ordinateur et téléphone (curseur,
clavier, sans JavaScript, largeur 390 px), et contrôle visuel des tailles.
