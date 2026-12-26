"""Classement des offres selon la quantité voulue et la note minimale, et choix
« meilleurs choix ». Pandas pur : reçoit des tables déjà passées par
``data_coverage.mark_missing_values`` (MOQ inconnue = NaN, pas d'avis = NaN).
"""

import math
import re
from dataclasses import dataclass

import pandas as pd

RATING_COLUMN = "review_score"
MOQ_COLUMN = "minimum_to_order"
PRICE_COLUMN = "min_price"
REVIEW_COUNT_COLUMN = "review_count"

QUANTITY_ERROR = "Enter a whole number of units, e.g. 200."
RATING_ERROR = "Enter a rating between 0 and 5."
MAX_QUANTITY = 1_000_000_000


@dataclass(frozen=True)
class OfferFilter:
	"""Critères de l'acheteur.

	:param quantity: quantité voulue ; une MOQ supérieure exclut l'offre.
	:param min_rating: note minimale.
	:param show_unrated: garder les offres sans note malgré ``min_rating``.
	:param show_unknown_moq: garder les offres à MOQ inconnue malgré ``quantity``.
	"""

	quantity: int | None = None
	min_rating: float | None = None
	show_unrated: bool = False
	show_unknown_moq: bool = False


@dataclass(frozen=True)
class FilterResult:
	"""Offres retenues et compteurs de ce qui n'est pas affiché."""

	offers: pd.DataFrame
	hidden_unrated: int
	hidden_unknown_moq: int
	excluded_by_moq: int


@dataclass(frozen=True)
class Pick:
	"""Une carte « meilleur choix »."""

	key: str
	label: str
	rule: str
	row: pd.Series


def filter_offers(df: pd.DataFrame, flt: OfferFilter) -> FilterResult:
	"""Filtre les offres puis les trie par prix croissant (tri stable).

	Chaque compteur est calculé sur la table d'entrée complète, critère par
	critère : une offre qui échoue aux deux critères est comptée dans chacun.
	L'entrée n'est pas modifiée.

	:param df: offres (après ``mark_missing_values``).
	:type df: pd.DataFrame
	:param flt: critères.
	:type flt: OfferFilter
	:return: offres retenues et compteurs.
	:rtype: FilterResult
	"""
	keep = pd.Series(True, index=df.index)
	excluded_by_moq = hidden_unknown_moq = hidden_unrated = 0
	if flt.quantity is not None:
		moq = df[MOQ_COLUMN]
		too_high = moq > flt.quantity
		unknown = moq.isna()
		excluded_by_moq = int(too_high.sum())
		keep &= ~too_high
		if not flt.show_unknown_moq:
			hidden_unknown_moq = int(unknown.sum())
			keep &= ~unknown
	if flt.min_rating is not None:
		rating = df[RATING_COLUMN]
		too_low = rating < flt.min_rating
		unrated = rating.isna()
		keep &= ~too_low
		if not flt.show_unrated:
			hidden_unrated = int(unrated.sum())
			keep &= ~unrated
	offers = df[keep].sort_values(PRICE_COLUMN, kind="stable").reset_index(drop=True)
	return FilterResult(offers, hidden_unrated, hidden_unknown_moq, excluded_by_moq)


def best_picks(offers: pd.DataFrame) -> list[Pick]:
	"""Choisit les cartes « Cheapest / Best rated / Best balance / Lowest MOQ ».

	:param offers: offres déjà filtrées.
	:type offers: pd.DataFrame
	:return: cartes, vide si aucune offre.
	:rtype: list[Pick]
	"""
	if offers.empty:
		return []
	picks = [
		Pick(
			"cheapest",
			"Cheapest",
			"Lowest price",
			offers.sort_values(PRICE_COLUMN, kind="stable").iloc[0],
		)
	]
	rated = offers[offers[RATING_COLUMN].notna()]
	if not rated.empty:
		best = rated.sort_values(
			[RATING_COLUMN, REVIEW_COUNT_COLUMN, PRICE_COLUMN],
			ascending=[False, False, True],
			kind="stable",
		).iloc[0]
		picks.append(Pick("best_rated", "Best rated", "Highest rating, then most reviews", best))
		median = rated[RATING_COLUMN].median()
		balance = rated[rated[RATING_COLUMN] >= median].sort_values(
			[PRICE_COLUMN, RATING_COLUMN, REVIEW_COUNT_COLUMN],
			ascending=[True, False, False],
			kind="stable",
		).iloc[0]
		picks.append(
			Pick(
				"best_balance",
				"Best balance",
				"Cheapest among the better-rated half",
				balance,
			)
		)
	else:
		known = offers[offers[MOQ_COLUMN].notna()]
		if not known.empty:
			low = known.sort_values([MOQ_COLUMN, PRICE_COLUMN], kind="stable").iloc[0]
			picks.append(Pick("lowest_moq", "Lowest MOQ", "Lowest minimum order", low))
	return picks


def coverage(df: pd.DataFrame) -> dict[str, float]:
	"""Part des offres ayant une note, et une MOQ connue.

	:param df: offres.
	:type df: pd.DataFrame
	:return: ``{"ratings": part, "moq": part}`` (0.0 si table vide).
	:rtype: dict[str, float]
	"""
	if df.empty:
		return {"ratings": 0.0, "moq": 0.0}
	return {
		"ratings": float(df[RATING_COLUMN].notna().mean()),
		"moq": float(df[MOQ_COLUMN].notna().mean()),
	}


def parse_quantity(raw: str | None) -> tuple[int | None, str | None]:
	"""Lit la quantité saisie.

	:param raw: texte saisi.
	:type raw: str | None
	:return: (valeur, message d'erreur) ; vide -> (None, None).
	:rtype: tuple[int | None, str | None]
	"""
	text = (raw or "").strip()
	if not text:
		return None, None
	if not re.fullmatch(r"\d{1,12}", text):
		return None, QUANTITY_ERROR
	value = int(text)
	if not 1 <= value <= MAX_QUANTITY:
		return None, QUANTITY_ERROR
	return value, None


def parse_min_rating(raw: str | None) -> tuple[float | None, str | None]:
	"""Lit la note minimale saisie.

	:param raw: texte saisi.
	:type raw: str | None
	:return: (valeur, message d'erreur) ; vide -> (None, None).
	:rtype: tuple[float | None, str | None]
	"""
	text = (raw or "").strip()
	if not text:
		return None, None
	try:
		value = float(text)
	except ValueError:
		return None, RATING_ERROR
	if math.isnan(value) or not 0 <= value <= 5:
		return None, RATING_ERROR
	return value, None
