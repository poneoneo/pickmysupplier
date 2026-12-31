"""Natural-language search over the products/suppliers DataFrame via Groq.

Originally built on `datahorse` (asks an LLM to write and `exec()` arbitrary
pandas code). Dropped after live testing showed it unreliable with the small
model this project can afford (`llama-3.1-8b-instant`): the same question
produced a different, sometimes broken, result on every call — see
`project_nl_search_value_hints` / the chart-axis bug it caused.

Instead, the LLM is asked for a small structured JSON *query spec*
(filter/sort/limit/columns) via Groq's JSON mode, which `apply_query_spec`
then executes deterministically with plain pandas — no generated code is
ever run.
"""

from __future__ import annotations

import json
import re

import pandas as pd
from groq import Groq

from . import GROQ_API_KEY

# llama-3.1-8b-instant was decommissioned by Groq (404 model_not_found);
# openai/gpt-oss-20b is their suggested replacement for small/cheap chat
# workloads and, unlike most other current Groq models, explicitly supports
# JSON mode.
GROQ_MODEL = "openai/gpt-oss-20b"

_QUERY_SPEC_SYSTEM_PROMPT = """\
You translate a natural-language question about a pandas dataframe into a \
JSON query spec. Never write code, never answer the question yourself — \
output ONLY a JSON object with this exact shape:

{{"filters": [{{"column": "<col>", "op": "==|!=|>|>=|<|<=|in|contains", "value": <value>}}], \
"sort_by": "<col>|null", "ascending": true|false, "keep": "highest|lowest|null", \
"limit": <int>|null, "columns": ["<col>", ...]}}

Rules:
- Only use column names from the list below — never invent a column.
- "value" for a filter must be one of the exact values listed for that \
column below, when a list is given for it.
- "sort_by" should be the column the question is actually ranking/scoring by.
- "ascending" is ONLY the final display order the user asked for \
("croissant"/"ascending" -> true, "décroissant"/"descending" -> false), \
nothing else.
- "keep" is ONLY about which extreme of "sort_by" the question wants when \
"limit" narrows the results down: "highest" for top/best/most/greatest/ \
plus grand/meilleur-style questions, "lowest" for bottom/worst/least/ \
smallest/plus petit/pire-style questions, null if the question has no such \
notion (e.g. just "show 5 suppliers" with no best/worst framing).
- "ascending" and "keep" are independent — a question can ask for the \
HIGHEST values shown in ASCENDING order at the same time (e.g. "top 5 \
suppliers by score, ascending" -> sort_by="supplier_service_score", \
ascending=true, keep="highest", limit=5).
- "columns" lists the fields relevant to answering the question, in display \
order, with the field the question is really about listed first. When a \
product is being displayed by name, prefer "short_name" over \
"product_name" (short_name is a shorter, equally identifying version made \
for display) — use "product_name" itself only if the question needs exact \
text matching against it.
- "limit" is the number of rows requested (e.g. "top 5" -> 5), or null if \
the question doesn't ask for a specific count.
- Filters are combined with AND. To match several values of the same \
column (e.g. several countries), use ONE filter with op "in" and a list \
value — never add one "==" filter per value, that would require a single \
cell to equal several different values at once and match nothing.
- A kind of product named in the question ("phone cases", "mugs") is a filter \
too, next to the others: \
{{"column": "product_name", "op": "contains", "value": "phone case"}}, in the \
singular. For several kinds, use ONE filter with a list value. The words \
"products", "offers", "deals" and "suppliers" alone name no kind.
- "certifications" can hold several names per product: for products having \
ANY of several, use one "in" filter; for products having ALL of them, use \
one "==" filter per name (the only column where that is allowed).
- Omit a filter entirely rather than giving it a null/placeholder value.

Available columns (name: dtype):
{schema}

{hints}"""


# Holds a comma-separated list ("FDA,CE"): a filter value is compared with each
# entry, or a search for "CE" would miss every product certified CE and FDA.
CERTIFICATIONS = "certifications"

# Searched word by word, singular or plural: "phone cases" finds "Case for iPhone".
PRODUCT_NAMES = ("product_name", "short_name")


def split_certifications(value: object) -> list[str]:
	"""Split a certifications cell or filter value into its entries.

	:param value: Comma-separated text; anything that isn't text gives none.
	:return: The entries, stripped, without the empty ones.
	"""
	return [entry.strip() for entry in value.split(",") if entry.strip()] if isinstance(value, str) else []


def build_value_hints(df: pd.DataFrame, max_unique: int = 30) -> str:
	"""Build a hint string listing the real values of low-cardinality text columns.

	The model never sees actual cell values otherwise — only column names/
	dtypes — so without this it guesses a plausible-looking filter value
	(e.g. `"China"`) instead of matching what's really stored (e.g.
	`"chine"`, lowercase French — see `utils_scrapping.country_name`).

	:param df: The dataframe about to be queried.
	:param max_unique: Skip columns with more unique values than this — free
		text columns (product/supplier names) aren't useful to enumerate.
	:return: A hint string, or `""` if no column qualifies.
	"""
	hints = []
	for col in df.select_dtypes(exclude="number").columns:
		uniques = df[col].dropna().unique()
		if col == CERTIFICATIONS:
			uniques = {entry for cell in uniques for entry in (split_certifications(cell) or [""])}
		if 0 < len(uniques) <= max_unique:
			values = ", ".join(repr(v) for v in sorted(uniques))
			hints.append(f"- {col}: {values}")
	if not hints:
		return ""
	return (
		"Exact values present in these columns (only use these as filter "
		"values for their own column, never for another column):\n" + "\n".join(hints)
	)


def build_query_spec(question: str, df: pd.DataFrame) -> dict:
	"""Ask Groq for a structured filter/sort/select spec answering `question`.

	:param question: The user's natural-language question.
	:param df: The dataframe the spec will later be applied to.
	:raises RuntimeError: If `GROQ_API_KEY` isn't set, or the model's
		response isn't valid JSON.
	:return: A dict with keys `filters`, `sort_by`, `ascending`, `limit`,
		`limit_from`, `columns` (see `apply_query_spec`).
	"""
	if not GROQ_API_KEY:
		raise RuntimeError(
			"GROQ_API_KEY is not set — natural-language search is unavailable."
		)
	schema = "\n".join(f"- {col}: {dtype}" for col, dtype in df.dtypes.items())
	system_prompt = _QUERY_SPEC_SYSTEM_PROMPT.format(schema=schema, hints=build_value_hints(df))

	client = Groq(api_key=GROQ_API_KEY)
	completion = client.chat.completions.create(
		messages=[
			{"role": "system", "content": system_prompt},
			{"role": "user", "content": question},
		],
		model=GROQ_MODEL,
		response_format={"type": "json_object"},
		temperature=0,
		# gpt-oss-20b is a reasoning model: with temperature=0 + JSON mode and
		# the default effort it often returns an EMPTY generation, which Groq
		# rejects as 400 json_validate_failed (measured on real calls: 6/8
		# failures for "suppliers in China"; 17/17 valid, stable specs with
		# "low" across the app's example questions).
		reasoning_effort="low",
	)
	content = completion.choices[0].message.content
	try:
		return json.loads(content)
	except (json.JSONDecodeError, TypeError) as e:
		raise RuntimeError(f"Unusable response from the model: {e}") from e


def _contains_any(series: pd.Series, values: list) -> pd.Series:
	"""Match the rows whose text contains at least one of the values.

	:param series: The column to search.
	:param values: Literal substrings, case-insensitive; nulls are skipped.
	:return: A boolean mask.
	"""
	text = series.astype(str).str
	mask = pd.Series(False, index=series.index)
	for value in values:
		if value is not None:
			mask |= text.contains(str(value), case=False, regex=False, na=False)
	return mask


def _singular(word: str) -> str:
	"""Cut an English plural ending so the word matches both forms.

	:param word: One lowercase word.
	:return: The part shared by the singular and the plural.
	"""
	if len(word) <= 3 or word.endswith("ss"):
		return word
	if word.endswith("ies"):
		return word[:-3]
	if word.endswith(("sses", "ches", "shes", "xes")):
		return word[:-2]
	return word.removesuffix("s")


def _names_product(series: pd.Series, values: list) -> pd.Series:
	"""Match the product names holding all the words of at least one value.

	:param series: A product name column.
	:param values: Kinds of product; nulls are skipped, and a value without
		any word is searched as it is.
	:return: A boolean mask.
	"""
	names = series.fillna("").astype(str).str.casefold()
	mask = pd.Series(False, index=series.index)
	for value in values:
		if value is None:
			continue
		text = str(value).casefold()
		found = pd.Series(True, index=series.index)
		for word in [_singular(w) for w in re.findall(r"\w+", text)] or [text]:
			found &= names.str.contains(word, regex=False)
		mask |= found
	return mask


def _has_certifications(series: pd.Series, values: list) -> pd.Series:
	"""Match the rows holding at least one of the values.

	:param series: The certifications column.
	:param values: Names; a combined one ("CE,RoHS") needs all its entries,
		an empty one means "no certification".
	:return: A boolean mask.
	"""
	wanted = [{entry.casefold() for entry in split_certifications(value)} for value in values if value is not None]

	def matches(cell: object) -> bool:
		"""Compare one cell with the wanted names.

		:param cell: Raw cell.
		:return: Whether it holds one of them.
		"""
		held = {entry.casefold() for entry in split_certifications(cell)}
		return any(names <= held if names else not held for names in wanted)

	return series.map(matches).astype(bool)


_CERTIFICATION_OPS = {
	"==": lambda series, value: _has_certifications(series, [value]),
	"!=": lambda series, value: ~_has_certifications(series, [value]),
	"in": lambda series, value: _has_certifications(series, value if isinstance(value, list) else [value]),
}

_PRODUCT_NAME_OPS = {
	"contains": lambda series, value: _names_product(series, value if isinstance(value, list) else [value]),
	"!=": lambda series, value: ~_names_product(series, value if isinstance(value, list) else [value]),
}

_FILTER_OPS = {
	"==": lambda series, value: series == value,
	"!=": lambda series, value: series != value,
	">": lambda series, value: series > value,
	">=": lambda series, value: series >= value,
	"<": lambda series, value: series < value,
	"<=": lambda series, value: series <= value,
	"in": lambda series, value: series.isin(value if isinstance(value, list) else [value]),
	# A literal substring, never a regex: the pattern comes from the model and
	# is influenced by the visitor's question (catastrophic backtracking).
	"contains": lambda series, value: _contains_any(series, value if isinstance(value, list) else [value]),
}


def _merge_same_column_equality_filters(filters: list[dict]) -> list[dict]:
	"""Merge multiple `==` filters on the same column into one `in` filter.

	A cell can never equal two different values at once, so ANDing several
	`==` filters on the same column sequentially always yields zero rows.
	The model sometimes emits exactly that (e.g. one filter per country
	instead of a single `in` filter) when the real intent is "any of
	these" — OR, not AND. Certifications are left alone: a product can hold
	several, so two of them really mean both. Product names are merged for
	any of `==`, `in` and `contains`: a listing is one kind of product, and
	nobody types a full title, so these all mean "contains".

	:param filters: The spec's raw `filters` list (already dict-filtered).
	:return: An equivalent filter list with same-column `==` filters merged.
	"""
	from collections import defaultdict

	equality_values_by_column: dict[str, list] = defaultdict(list)
	other_filters = []
	kinds: list = []
	for f in filters:
		if f.get("column") in PRODUCT_NAMES and f.get("op") in ("==", "in", "contains"):
			kinds += f["value"] if isinstance(f["value"], list) else [f["value"]]
		elif f.get("op") == "==" and f.get("column") != CERTIFICATIONS:
			equality_values_by_column[f.get("column")].append(f.get("value"))
		else:
			other_filters.append(f)

	merged = [
		{"column": col, "op": "==", "value": values[0]}
		if len(values) == 1
		else {"column": col, "op": "in", "value": values}
		for col, values in equality_values_by_column.items()
	]
	if kinds:
		merged.insert(0, {"column": PRODUCT_NAMES[0], "op": "contains", "value": kinds if len(kinds) > 1 else kinds[0]})
	return merged + other_filters


def _run_filters(df: pd.DataFrame, spec: dict) -> tuple[pd.DataFrame, list[dict]]:
	"""Apply the spec's filters, skipping those that can't be applied.

	:param df: The dataframe to filter.
	:param spec: A query spec; a malformed one filters nothing.
	:return: The filtered dataframe and the filters really applied.
	"""
	raw = spec.get("filters") if isinstance(spec, dict) else None
	# A null value (the model sometimes emits a redundant/empty filter)
	# isn't meaningful for any of our ops — comparing a numeric column
	# to None doesn't raise, it silently matches nothing, so this must
	# be checked explicitly rather than relying on try/except below.
	usable = [
		f for f in (raw if isinstance(raw, list) else [])
		if isinstance(f, dict)
		and isinstance(f.get("column"), str) and f["column"] in df.columns
		and isinstance(f.get("op"), str) and f["op"] in _FILTER_OPS
		and f.get("value") is not None
	]
	applied = []
	for f in _merge_same_column_equality_filters(usable):
		ops = _FILTER_OPS
		if f["column"] == CERTIFICATIONS:
			ops = {**_FILTER_OPS, **_CERTIFICATION_OPS}
		elif f["column"] in PRODUCT_NAMES:
			ops = {**_FILTER_OPS, **_PRODUCT_NAME_OPS}
			# The full title first: the shortened one lacks words.
			f = {**f, "column": next(name for name in PRODUCT_NAMES if name in df.columns)}
		try:
			df = df[ops[f["op"]](df[f["column"]], f["value"])]
		except (TypeError, ValueError):
			continue
		applied.append(f)
	return df, applied


def applied_filters(df: pd.DataFrame, spec: dict) -> list[dict]:
	"""List the filters of a spec that `apply_query_spec` really applies.

	:param df: The dataframe the spec is applied to.
	:param spec: A dict as produced by `build_query_spec`, possibly malformed.
	:return: The merged filters, without the ignored ones.
	"""
	return _run_filters(df, spec)[1]


def apply_query_spec(df: pd.DataFrame, spec: dict) -> pd.DataFrame:
	"""Deterministically apply a query spec (filter/sort/limit/columns) to `df`.

	Never raises on a malformed spec — unknown columns, ops, or a spec that
	isn't even a dict are skipped/ignored rather than blowing up, since the
	spec comes from an LLM and partial results are better than a crash.

	:param df: The dataframe to query.
	:param spec: A dict as produced by `build_query_spec`.
	:return: The filtered/sorted/limited/column-selected dataframe.
	"""
	result = df
	if not isinstance(spec, dict):
		return result

	result, _ = _run_filters(result, spec)

	# `df` is a Product<->Supplier join (one row per product), so any
	# supplier-level answer naturally repeats a supplier once per product it
	# sells. Once narrowed to just the columns being displayed, those
	# repeats become fully identical rows — showing the same supplier twice
	# adds no information, and Plotly's bar charts stack repeated
	# x-categories within one trace, silently inflating that supplier's bar
	# height. Deduped here (subset = the eventual display columns, computed
	# before actually trimming to them) rather than at the end, so "top 5"
	# below counts 5 *unique* rows, not 5 rows that might collapse to fewer.
	columns = spec.get("columns")
	valid_columns = [c for c in columns if c in result.columns] if isinstance(columns, list) else []
	result = result.drop_duplicates(subset=valid_columns or None)

	sort_by = spec.get("sort_by")
	ascending = bool(spec.get("ascending", True))
	if isinstance(sort_by, str) and sort_by in result.columns:
		result = result.sort_values(by=sort_by, ascending=ascending)

	limit = spec.get("limit")
	if isinstance(limit, int) and not isinstance(limit, bool) and limit > 0:
		# "ascending" (display order) and "keep" (which extreme to narrow
		# down to) are independent — e.g. "top 5, ascending" wants the 5
		# HIGHEST values displayed lowest-to-highest. Working that out from
		# a single derived direction was unreliable with this small model
		# (it kept conflating the two), so each is asked for literally and
		# we compute which end of the sort to take from ourselves.
		keep = spec.get("keep")
		if keep in ("highest", "lowest"):
			take_from_end = (keep == "highest") == ascending
		else:
			take_from_end = False
		result = result.tail(limit) if take_from_end else result.head(limit)

	if valid_columns:
		result = result[valid_columns]

	return result.reset_index(drop=True)
