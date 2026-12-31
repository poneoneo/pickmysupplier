"""Tests for query_summary.py: what the site says it understood of a question."""

import pandas as pd
import pytest

from sourcing_intel_cli.nl_search import applied_filters, apply_query_spec
from sourcing_intel_cli.query_summary import describe_query_spec

DF = pd.DataFrame({
	"min_price": [72.01, 161.45], "review_score": [4.2, 4.1], "country_name": ["italie", "chine"],
	"trade_product": [1, 0], "minimum_to_order": [5.0, 1200.0], "supplier_name": ["a", "b"], "verification_mode": ["verified", "unverified"],
	"product_name": ["phone case", "mug"],
})


def _one(column: str, op: str, value: object) -> list[str]:
	return describe_query_spec(DF, {"filters": [{"column": column, "op": op, "value": value}]})


def test_describes_filters_sort_and_limit():
	spec = {
		"filters": [{"column": "min_price", "op": "<", "value": 120.0}, {"column": "review_score", "op": ">=", "value": 4}],
		"sort_by": "min_price", "ascending": True, "limit": 10,
	}
	assert describe_query_spec(DF, spec) == ["price < 120", "rating ≥ 4", "cheapest first", "limit 10"]


def test_countries_are_in_english_and_merged():
	spec = {"filters": [{"column": "country_name", "op": "==", "value": v} for v in ("chine", "italie")]}
	assert describe_query_spec(DF, spec) == ["country is China or Italy"]


def test_ignored_filters_are_not_claimed():
	spec = {"filters": [
		{"column": "color", "op": "==", "value": "red"},
		{"column": "min_price", "op": "<", "value": "cheap"},
		{"column": "min_price", "op": "<", "value": None},
		{"column": ["min_price"], "op": "<", "value": 5},
		{"column": "min_price", "op": ["<"], "value": 5},
	]}
	assert applied_filters(DF, spec) == [] and describe_query_spec(DF, spec) == []
	assert len(apply_query_spec(DF, spec)) == len(DF)


def test_a_null_value_is_not_merged_with_a_real_one():
	spec = {"filters": [{"column": "country_name", "op": "==", "value": v} for v in (None, "chine")]}
	assert describe_query_spec(DF, spec) == ["country is China"]


def test_keep_says_which_end():
	spec = {"sort_by": "review_score", "ascending": False, "limit": 5, "keep": "highest"}
	assert describe_query_spec(DF, spec) == ["rating, highest first", "5 highest"]


def test_keep_means_nothing_without_a_sort():
	assert describe_query_spec(DF, {"limit": 5, "keep": "highest"}) == ["limit 5"]


@pytest.mark.parametrize(("args", "text"), [
	(("verification_mode", "==", "verified"), "verification status is verified"),
	(("trade_product", "==", 1), "Trade Assurance is yes"),
	(("trade_product", "==", False), "Trade Assurance is no"),
	(("country_name", "!=", "chine"), "country is not China"),
	(("country_name", "in", ["chine", "italie", "japon"]), "country is China, Italy or Japan"),
	(("country_name", "in", "chine"), "country is China"),
	(("supplier_name", "contains", "acme"), "supplier contains acme"),
	(("product_name", "==", "phone case"), "product contains phone case"),
	(("minimum_to_order", "<=", 1200), "minimum order ≤ 1,200"),
	(("min_price", ">", 0.5), "price > 0.5"),
])
def test_wording(args: tuple, text: str):
	assert _one(*args) == [text]


def test_text_columns_are_not_called_highest_or_lowest():
	assert describe_query_spec(DF, {"sort_by": "country_name", "ascending": True}) == ["sorted by country"]


@pytest.mark.parametrize("spec", [None, [], {"filters": "x"}, {"filters": 3}, {"sort_by": 3, "limit": "5"}, {"sort_by": ["min_price"]}])
def test_malformed_spec_gives_nothing(spec: object):
	assert describe_query_spec(DF, spec) == []
	assert len(apply_query_spec(DF, spec)) == len(DF)


def test_contains_matches_any_value_of_a_list():
	df = pd.DataFrame({"certifications": ["CE,FDA", "RoHS", "FDA", None]})
	spec = {"filters": [{"column": "certifications", "op": "contains", "value": ["CE", "RoHS"]}]}
	assert describe_query_spec(df, spec) == ["certifications include CE or RoHS"]
	assert len(apply_query_spec(df, spec)) == 2


def test_repeated_values_are_said_once():
	spec = {"filters": [{"column": "country_name", "op": "==", "value": "chine"}] * 2}
	assert describe_query_spec(DF, spec) == ["country is China"]


def test_negated_flag_reads_naturally():
	assert _one("trade_product", "!=", False) == ["Trade Assurance is yes"]


def test_text_sort_never_says_highest():
	spec = {"sort_by": "country_name", "ascending": False, "limit": 5, "keep": "highest"}
	assert describe_query_spec(DF, spec) == ["sorted by country, Z to A", "limit 5"]


def test_a_boolean_limit_is_ignored():
	assert describe_query_spec(DF, {"limit": True}) == [] and len(apply_query_spec(DF, {"limit": True})) == 2


def test_certifications_read_as_a_list():
	df = pd.DataFrame({"certifications": ["CE,FDA", "RoHS"]})
	filters = [{"column": "certifications", "op": op, "value": v} for op, v in (("in", ["CE", "RoHS"]), ("!=", "FDA"))]
	assert describe_query_spec(df, {"filters": filters}) == ["certifications include CE or RoHS", "certifications do not include FDA"]
	both = [{"column": "certifications", "op": "==", "value": "CE,FDA"}]
	assert describe_query_spec(df, {"filters": both}) == ["certifications include CE and FDA"]
	for op, text in (("==", "no certifications"), ("!=", "at least one certification")):
		assert describe_query_spec(df, {"filters": [{"column": "certifications", "op": op, "value": ""}]}) == [text]
