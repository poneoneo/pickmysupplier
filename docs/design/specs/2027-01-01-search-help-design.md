# Search et Help en « Signal rouge » — conception courte

Date : 2027-01-01. Suite d'Explore (PR #58) : mettre les deux pages restantes au même niveau.

## Intention

Search et Help avaient gardé l'ancien habillage (petits textes de 14–18 px, formulaire étroit).
Elles doivent parler la même langue qu'Explore et l'accueil : texte de 20 px minimum (18 px au
téléphone), bleu nuit pour les actions, rouge réservé au Best buy, jaune réservé au surligneur,
carrés `_marks.html`, rien d'animé sans geste.

## Ce qui change

**Search**
- Un grand champ « What do you source? » comme une barre de recherche.
- « Pages to read » : champ nombre entouré de boutons − et + (`pages.js`, cachés sans JavaScript :
  le champ seul suffit). Chaque clic relance l'estimation comme une saisie.
- L'estimation devient un reçu : trois cases Products / Time / Credits, puis « N / max credits used
  after this search ». La phrase d'origine reste pour les lecteurs d'écran (`visually-hidden`), le
  reçu est `aria-hidden` : une seule lecture.
- À droite, « How a search runs » en trois carrés : les pages arrivent une à une, chaque offre est
  vérifiée (captcha = arrêt), puis comparaison dans Explore.
- Relevé en cours : barre de progression pleine largeur, tableau à 20 px.

**Help**
- Sommaire numéroté collant à gauche (ordinateur), ancres `#key`, `#cost`, `#fields`, `#picks`,
  `#data`, `#privacy` ; « Where to find one » de Search pointe vers `/help#key`.
- La clé en trois étapes numérotées ; le coût avec le même reçu que Search ; les champs en liste de
  définitions.
- « Reading the picks » réécrit pour Explore : les quatre carrés (Best buy, Cheapest / Best rated,
  Takes your quantity, Needs a bigger order) et le surligneur montré en vrai.

## Choix de conception

- [choix de conception] Une seule feuille `pages.css` pour les deux pages : mêmes titres, même reçu.
- [choix de conception] Le surligneur passe dans `site.css` (Explore et Help) et devient un fond
  SVG avec `box-decoration-break: clone` au lieu d'un pseudo-élément : un nom long sur deux lignes
  reçoit un trait par ligne au lieu d'un seul bloc.
- [choix de conception] Bouton « Start the search » bleu nuit : le rouge reste au Best buy.

## Hors champ

Textes des messages d'erreur et de la file de relevés (`_search_message.html`, `_job_progress.html`)
inchangés, seulement agrandis.
