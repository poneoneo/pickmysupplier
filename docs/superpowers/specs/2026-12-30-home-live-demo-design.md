# Accueil vivant : démo jouable et direction « bold »

Status: approuvé le 2026-12-30.

Légende : **[décidé]** = choisi par l'utilisateur ; **[proposé]** = proposé
en chat et accepté ; **[choix de l'assistant]** = tranché en rédigeant.

## Pourquoi

Le site « a l'air trop plat, sans vie, sans interactions » **[décidé]**.
On commence par l'accueil **[décidé]** : le visiteur doit voir le site
**travailler devant lui** et comprendre en quelques secondes à quoi il sert.

## Ce que voit le visiteur

Référence : direction **B · bold** du canevas 21st « PickMySupplier · Home
with a live demo » **[décidé]** (maquette jouable dans le dépôt :
`docs/superpowers/specs/2026-12-30-home-live-demo-mockup.html`).

1. **Haut de page sombre** (vert nuit, dégradé radial), titre « Find the
   supplier that fits *your quantity* » (le mot clé en menthe), sous-titre,
   boutons « Start a search » → `/search` et « See the example » →
   `/explore?dataset=example`.
2. **Démo vivante à droite** **[décidé : B — elle se joue, puis le visiteur
   prend la main]** :
   - données réelles du jeu d'exemple (une catégorie, ~9 offres), **aucun
     relevé réel** **[proposé]** ;
   - séquence à l'arrivée : les offres arrivent une à une, les cartes
     Cheapest / Best rated / **Best balance** se forment, la ligne gagnante
     s'éclaire ; **une seule lecture**, puis bouton « Replay » **[proposé]** ;
   - ensuite le **curseur de quantité** s'active (« Try it: drag the
     quantity ») : les lignes glissent à leur nouvelle place, les offres dont
     la commande minimum dépasse la quantité s'estompent, les cartes se
     mettent à jour, une phrase dit combien d'offres sont écartées ;
   - mêmes règles de classement qu'Explore (`best_picks` :
     moins cher, mieux noté, « Best balance » = le moins cher parmi la
     meilleure moitié notée) — calcul dans le navigateur à partir des données
     fournies par le serveur **[choix de l'assistant]** ;
   - « réduire les animations » → état final directement **[proposé]**.
3. **« How it works » en frise animée** (3 étapes reliées, progression qui
   se remplit, vraies durées : ≈ 40 s / page et crédits par mode depuis
   `SCRAPE_MODES`) **[proposé]**.
4. **« What we collect » interactif** : survoler ou focaliser un champ
   l'éclaire sur une vraie fiche d'offre d'exemple **[proposé]**.
5. Les graphiques d'exemple existants, dessinés à l'apparition, cliquables
   vers Explore **[proposé]** ; appel à l'action final ; pied de page
   portfolio.

## Choix de l'assistant à valider

- **Typographie du site entier** : la direction B utilise Space Grotesk pour
  les titres et Manrope pour le texte ; pour que l'accueil ne jure pas avec
  les autres pages, ces polices remplacent Inter **sur tout le site**
  (chiffres toujours en IBM Plex Mono). Les autres pages gardent leur fond
  clair ; seul le haut de l'accueil est sombre, en attendant leur propre
  refonte.
- **Données de la démo** : servies par le serveur dans la page (JSON dans un
  `<script type="application/json">`), calculées une fois au démarrage
  depuis le jeu d'exemple ; si l'exemple n'est pas prêt, la démo est
  remplacée par une image fixe et un lien vers l'exemple — jamais d'erreur.
- **Mesure d'audience** (projet admin en cours) : le curseur de la démo est
  une fonctionnalité mesurée (`home_demo` : « played », « slider_used »).
- Pas de nouvelle dépendance : HTML, CSS et JavaScript simples, comme le
  reste du site ; fichiers statiques via `static_url`.

## Non-objectifs

Refonte des autres pages (projet suivant), mode sombre global, vidéo.

## Ordre

Ce projet démarre **après** la page admin (en cours) : les deux touchent les
gabarits de base et l'accueil.

## Vérifications

Skill de design (`look.mjs`) sur 5 largeurs et `web-design-guidelines`,
vérification dans un vrai navigateur (démo, curseur, clavier, « réduire les
animations »), tests de rendu (données de la démo présentes, liens, pas de
fichier statique non versionné).
