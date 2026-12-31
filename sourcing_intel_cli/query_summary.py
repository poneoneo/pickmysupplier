"""Says in short phrases what the search really applied of a question.

Works from the query spec, never from the question: a phrase appears only if
``apply_query_spec`` used that part of the spec.
"""

import pandas as pd

from .chart_builder import country_display_name
from .data_coverage import FIELD_LABELS, FLAG_COLUMNS
from .nl_search import CERTIFICATIONS, applied_filters, split_certifications

_LABELS = {
	**FIELD_LABELS,
	"min_price": "price",
	"max_price": "highest price",
	"review_score": "rating",
	"review_count": "reviews",
	"minimum_to_order": "minimum order",
	"ordered_or_sold": "units sold",
	"country_name": "country",
	"verification_mode": "verification status",
	"supplier_name": "supplier",
	"product_name": "product",
	"short_name": "product",
	"years_as_gold_supplier": "years as a supplier",
}
_OPS = {
	"==": "is", "!=": "is not", "in": "is", "contains": "contains",
	"<": "<", "<=": "≤", ">": ">", ">=": "≥",
}

_CERTIFICATION_OPS = {"==": "include", "in": "include", "contains": "include", "!=": "do not include"}


def _label(column: str) -> str:
	"""Readable name of a column.

	:param column: column name
	:type column: str
	:return: its label
	:rtype: str
	"""
	return _LABELS.get(column) or column.replace("_", " ")


def _value(column: str, op: str, value: object) -> str:
	"""Readable form of one filter value.

	:param column: filtered column
	:type column: str
	:param op: filter operator
	:type op: str
	:param value: raw value
	:type value: object
	:return: display text
	:rtype: str
	"""
	if isinstance(value, bool) or (column in FLAG_COLUMNS and value in (0, 1)):
		return "yes" if value else "no"
	if isinstance(value, float) and value.is_integer():
		value = int(value)
	if isinstance(value, (int, float)):
		return f"{value:,}"
	if column == "country_name" and op != "contains":
		return country_display_name(str(value))
	if column == CERTIFICATIONS and op != "contains":
		return " and ".join(split_certifications(value)) or "none"
	return str(value)


def _filter_phrase(item: dict) -> str:
	"""Phrase of one applied filter.

	:param item: filter with ``column``, ``op`` and ``value``
	:type item: dict
	:return: e.g. ``price < 120``
	:rtype: str
	"""
	column, op, raw = item["column"], item["op"], item["value"]
	if op == "!=" and column in FLAG_COLUMNS and raw in (0, 1):
		op, raw = "==", not raw
	values = [_value(column, op, v) for v in (raw if isinstance(raw, list) else [raw]) if v is not None]
	values = list(dict.fromkeys(values))
	text = " or ".join([", ".join(values[:-1]), values[-1]] if len(values) > 1 else values) or "(empty)"
	if column == CERTIFICATIONS and op in _CERTIFICATION_OPS:
		if text == "none":
			return "at least one certification" if op == "!=" else "no certifications"
		return f"certifications {_CERTIFICATION_OPS[op]} {text}"
	return f"{_label(column)} {_OPS[op]} {text}"


def describe_query_spec(df: pd.DataFrame, spec: dict) -> list[str]:
	"""Describe the filters, sort and limit that ``apply_query_spec`` applies.

	:param df: dataframe the spec is applied to
	:type df: pd.DataFrame
	:param spec: query spec, possibly malformed
	:type spec: dict
	:return: short English phrases, empty if nothing was understood
	:rtype: list[str]
	"""
	if not isinstance(spec, dict):
		return []
	phrases = [_filter_phrase(item) for item in applied_filters(df, spec)]

	sort_by = spec.get("sort_by")
	is_ranked = False
	if isinstance(sort_by, str) and sort_by in df.columns:
		ascending = bool(spec.get("ascending", True))
		is_ranked = pd.api.types.is_numeric_dtype(df[sort_by])
		if not is_ranked:
			phrases.append(f"sorted by {_label(sort_by)}{'' if ascending else ', Z to A'}")
		elif sort_by == "min_price" and ascending:
			phrases.append("cheapest first")
		else:
			phrases.append(f"{_label(sort_by)}, {'lowest' if ascending else 'highest'} first")

	limit = spec.get("limit")
	if isinstance(limit, int) and not isinstance(limit, bool) and limit > 0:
		keep = spec.get("keep")
		phrases.append(f"{limit} {keep}" if is_ranked and keep in ("highest", "lowest") else f"limit {limit}")
	return phrases
