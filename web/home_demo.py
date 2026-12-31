"""Données de la démo de l'accueil.

Le résultat ne change qu'aux quantités où de nouvelles offres s'ouvrent : on
calcule donc ici, avec les règles de ``best_picks``, un état par seuil. Le
navigateur choisit l'état et n'a aucune règle à connaître.
"""

import pandas as pd

from sourcing_intel_cli.best_picks import (
	MOQ_COLUMN,
	PRICE_COLUMN,
	RATING_COLUMN,
	OfferFilter,
	best_picks,
	filter_offers,
)
from sourcing_intel_cli.chart_builder import country_display_name

DEMO_CATEGORY = "phone case"
DEMO_MIN = 1
DEMO_MAX = 120
DEMO_START = 20
# 10 opens an offer too, but its mark would touch the one of 20.
DEMO_TICKS = (1, 20, 50, 100)

_ID = "demo_id"


def _display(text: str, prefix: str) -> str:
	"""Retire un préfixe du jeu d'exemple et met une majuscule.

	:param text: valeur stockée, ex. ``demo supplier 04``
	:type text: str
	:param prefix: préfixe à retirer, ex. ``demo ``
	:type prefix: str
	:return: texte affiché, ex. ``Supplier 04``
	:rtype: str
	"""
	short = text.removeprefix(prefix)
	return short[:1].upper() + short[1:]


def _state(offers: pd.DataFrame, threshold: int) -> dict:
	"""Choix et valeurs médianes à partir d'une quantité.

	:param offers: offres de la démo, avec leur identifiant
	:type offers: pd.DataFrame
	:param threshold: quantité à laquelle l'état commence
	:type threshold: int
	:return: état de la démo
	:rtype: dict
	"""
	open_offers = filter_offers(offers, OfferFilter(quantity=threshold)).offers
	picks = {pick.key: int(pick.row[_ID]) for pick in best_picks(open_offers)}
	return {
		"from": threshold,
		"cheapest": picks["cheapest"],
		"best_rated": picks["best_rated"],
		"best_buy": picks["best_balance"],
		"middle_price": float(open_offers[PRICE_COLUMN].median()),
		"middle_rating": float(open_offers[RATING_COLUMN].median()),
	}


def build_home_demo(df: pd.DataFrame) -> dict:
	"""Offres de la démo et un état par seuil de quantité.

	:param df: jeu d'exemple, après ``mark_missing_values``
	:type df: pd.DataFrame
	:return: ``{"offers": [...], "states": [...]}``, types Python natifs
	:rtype: dict
	:raises ValueError: catégorie vide, ou offre sans prix, commande minimum ou note
	"""
	mine = df[df["product_name"].str.startswith(f"{DEMO_CATEGORY} - ")]
	if mine.empty:
		raise ValueError(f"No {DEMO_CATEGORY!r} offers in the example dataset")
	if mine[[PRICE_COLUMN, MOQ_COLUMN, RATING_COLUMN]].isna().any(axis=None):
		raise ValueError(f"Some {DEMO_CATEGORY!r} offers have no price, minimum order or rating")
	mine = mine.sort_values(PRICE_COLUMN, kind="stable").reset_index(drop=True)
	mine[_ID] = mine.index
	offers = [
		{
			"id": int(row[_ID]),
			"supplier": _display(row["supplier_name"], "demo "),
			"country": country_display_name(row["country_name"]),
			"model": _display(row["product_name"], f"{DEMO_CATEGORY} - demo "),
			"price": float(row[PRICE_COLUMN]),
			"moq": int(row[MOQ_COLUMN]),
			"rating": float(row[RATING_COLUMN]),
		}
		for _, row in mine.iterrows()
	]
	return {"offers": offers, "states": [_state(mine, moq) for moq in sorted({o["moq"] for o in offers})]}


def state_at(demo: dict, quantity: int) -> dict:
	"""État en vigueur pour une quantité.

	:param demo: résultat de ``build_home_demo``
	:type demo: dict
	:param quantity: quantité voulue
	:type quantity: int
	:return: état du plus grand seuil inférieur ou égal à la quantité
	:rtype: dict
	"""
	return [s for s in demo["states"] if s["from"] <= quantity][-1]


def saving(demo: dict, quantity: int) -> float:
	"""Économie du meilleur achat face au prix médian des offres possibles.

	:param demo: résultat de ``build_home_demo``
	:type demo: dict
	:param quantity: quantité voulue
	:type quantity: int
	:return: économie en dollars, négative ou nulle si le meilleur achat ne fait rien gagner
	:rtype: float
	"""
	state = state_at(demo, quantity)
	return (state["middle_price"] - demo["offers"][state["best_buy"]]["price"]) * quantity


def demo_view(demo: dict, quantity: int) -> dict:
	"""Tout ce que la page affiche à une quantité, avant tout JavaScript.

	``home.js`` refait cette mise en forme à partir du même JSON ; les choix
	viennent des états, jamais d'un calcul ici ou là-bas.

	:param demo: résultat de ``build_home_demo``
	:type demo: dict
	:param quantity: quantité voulue
	:type quantity: int
	:return: offres choisies, carrés, lignes du tableau, seuil suivant, économie
	:rtype: dict
	"""
	offers, state = demo["offers"], state_at(demo, quantity)
	picks = (state["cheapest"], state["best_rated"])

	def kind(offer: dict) -> str:
		if offer["moq"] > quantity:
			return "closed"
		if offer["id"] == state["best_buy"]:
			return "best"
		return "pick" if offer["id"] in picks else "open"

	threshold = next((s["from"] for s in demo["states"] if s["from"] > quantity), None)
	return {
		"quantity": quantity,
		"cheapest": offers[state["cheapest"]],
		"best_rated": offers[state["best_rated"]],
		"best_buy": offers[state["best_buy"]],
		"middle_price": state["middle_price"],
		"middle_rating": state["middle_rating"],
		"saving": saving(demo, quantity),
		"tiles": [(o["id"], kind(o)) for o in offers],
		"rows": [(o, kind(o)) for o in sorted(offers, key=lambda o: (o["moq"] > quantity, o["id"]))],
		"open_count": sum(o["moq"] <= quantity for o in offers),
		"next": threshold and {"from": threshold, "count": sum(o["moq"] == threshold for o in offers)},
	}
