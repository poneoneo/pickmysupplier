"""Natural-language questions on the Explore page.

Groq only returns a small JSON query spec; the core applies it with pandas.
No generated code runs and the database is never touched by a question.
"""

from collections.abc import Callable

import pandas as pd
from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse
from loguru import logger
from markupsafe import Markup

from sourcing_intel_cli.chart_builder import build_chart, chart_data_table, country_display_name, suggest_chart_type
from sourcing_intel_cli.data_coverage import FIELD_LABELS, unavailable_columns, unavailable_fields_mentioned
from sourcing_intel_cli.nl_search import applied_filters, apply_query_spec, build_query_spec
from sourcing_intel_cli.query_summary import describe_query_spec
from sourcing_intel_cli.rankings import ranking_chart, with_ranking_metric
from web.analytics.service import get_analytics, visit_id_of
from web.charts import chart_context
from web.rate_limit import SlidingWindowLimiter, acquire_all, client_key
from web.rendering import render
from web.routes.explore import _load
from web.sessions import require_csrf, session_id

router = APIRouter()

nl_limiter = SlidingWindowLimiter(limit=30, window_seconds=3600)
# A client can discard its session cookie, so also cap per IP and across all visitors.
ip_limiter = SlidingWindowLimiter(limit=60, window_seconds=3600)
global_limiter = SlidingWindowLimiter(limit=500, window_seconds=86400)
_GLOBAL_KEY = "all"
_LIMIT_MESSAGES = (
	"Too many questions from your network in the last hour — try again later.",
	"The question service is busy today — try again tomorrow.",
	"You've asked a lot of questions in the last hour — try again later.",
)

CHART_CHOICES = ("auto", "none", "histogram", "bar", "box", "scatter", "map")
MAX_QUESTION_LENGTH = 500
MAX_TABLE_ROWS = 200
_RENAMED_HEADERS = {"alibaba_guranteed": "marketplace_guaranteed"}


def _plain(text: str) -> Markup:
	"""Mark a fixed message (no visitor input in it) as safe, so apostrophes stay literal.

	:param text: message written in this file (labels come from ``FIELD_LABELS``)
	:type text: str
	:return: text safe to render as is
	:rtype: Markup
	"""
	return Markup(text)  # noqa: S704


def _cell(value: object) -> str:
	"""Display text of one table cell.

	:param value: raw cell
	:type value: object
	:return: text, empty for missing values
	:rtype: str
	"""
	if value is None or (not isinstance(value, str) and pd.isna(value)):
		return ""
	if isinstance(value, float):
		return f"{int(value):,}" if value.is_integer() and abs(value) < 1e15 else f"{value:,.2f}"
	return str(value)


def table_view(df: pd.DataFrame, max_rows: int = MAX_TABLE_ROWS) -> dict:
	"""Display-ready table: renamed headers and readable country names.

	Display only; the DataFrame is left untouched (the question search relies on
	the stored values, e.g. ``chine``).

	:param df: result or chart data
	:type df: pd.DataFrame
	:param max_rows: rows shown at most
	:type max_rows: int
	:return: ``columns``, ``rows`` (lists of strings), ``total`` and ``truncated``
	:rtype: dict
	"""
	shown = df.head(max_rows)
	columns = [_RENAMED_HEADERS.get(c, c) for c in shown.columns]
	rows = []
	for _, row in shown.iterrows():
		cells = []
		for column, value in row.items():
			if column == "country_name" and isinstance(value, str):
				value = country_display_name(value)
			cells.append(_cell(value))
		rows.append(cells)
	return {"columns": columns, "rows": rows, "total": len(df), "truncated": len(df) > max_rows}


@router.post("/explore/ask", response_class=HTMLResponse, dependencies=[Depends(require_csrf)])
def ask(
	request: Request,
	dataset: str = Form("example"),
	question: str = Form(""),
	chart: str = Form("auto"),
	sid: str = Depends(session_id),
) -> HTMLResponse:
	"""Answer a natural-language question about a dataset with an HTML fragment.

	:param request: current request
	:type request: Request
	:param dataset: dataset key
	:type dataset: str
	:param question: the visitor's question
	:type question: str
	:param chart: chart choice, one of ``CHART_CHOICES``
	:type chart: str
	:param sid: session id
	:type sid: str
	:return: the ``_nl_result.html`` fragment (429 when a rate limit is hit)
	:rtype: HTMLResponse
	"""
	df = _load(sid, dataset)
	query = question.strip()
	ctx: dict = {"query": query}

	def reply(status_code: int = 200, **extra: object) -> HTMLResponse:
		"""Render the result fragment.

		:param status_code: HTTP status
		:type status_code: int
		:param extra: template variables
		:type extra: object
		:return: the fragment
		:rtype: HTMLResponse
		"""
		response = render(request, "_nl_result.html", nav_active="explore", **ctx, **extra)
		response.status_code = status_code
		return response

	if not query:
		return reply(message="Type a question first.", message_kind="info")
	if len(query) > MAX_QUESTION_LENGTH:
		return reply(message=f"Questions are limited to {MAX_QUESTION_LENGTH} characters.", message_kind="info")
	client_ip = client_key(request.client.host if request.client else None)
	# Cheapest-to-flood last: a flood of fresh sessions from one IP is refused before the session dict.
	denied = acquire_all([(ip_limiter, client_ip), (global_limiter, _GLOBAL_KEY), (nl_limiter, sid)])
	if denied is not None:
		get_analytics().incident("rate_limited", "info", request.url.path, "Question limit reached")
		return reply(429, message=_plain(_LIMIT_MESSAGES[denied]), message_kind="warning")

	try:
		return _answer(reply, ctx, df, query, chart, visit_id_of(request))
	except Exception as error:  # noqa: BLE001
		# Type only: an exception message (or its traceback) can quote the typed question.
		logger.warning("Natural-language search failed: {}", type(error).__name__)
		get_analytics().incident("nl_failed", "error", "nl_question", f"A question failed ({type(error).__name__})")
		return reply(
			message="The search failed. Try rephrasing your question, or try again later if the problem persists.",
			message_kind="error",
		)


def _fields_used(spec: dict) -> list[object]:
	"""Columns a spec filters or sorts on.

	:param spec: query spec
	:type spec: dict
	:return: raw column values, unchecked
	:rtype: list[object]
	"""
	filters = spec.get("filters")
	used = [f.get("column") for f in filters if isinstance(f, dict)] if isinstance(filters, list) else []
	return [*used, spec.get("sort_by")]


def _without_fields(spec: dict, columns: list[str]) -> dict:
	"""Drop the filters and the sort on fields the dataset does not have.

	:param spec: query spec
	:type spec: dict
	:param columns: columns to ignore
	:type columns: list[str]
	:return: a copy of the spec without them
	:rtype: dict
	"""
	filters = spec.get("filters")
	kept = [f for f in filters if not (isinstance(f, dict) and f.get("column") in columns)] if isinstance(filters, list) else []
	return {**spec, "filters": kept, "sort_by": None if spec.get("sort_by") in columns else spec.get("sort_by")}


def _answer(
	reply: Callable[..., HTMLResponse], ctx: dict, df: pd.DataFrame, query: str, chart: str, visit_id: str | None = None
) -> HTMLResponse:
	"""Run the question and build the answer fragment.

	:param reply: fragment renderer of ``ask``
	:type reply: Callable[..., HTMLResponse]
	:param ctx: template variables shared by every answer (a warning may be added)
	:type ctx: dict
	:param df: dataset, missing values marked
	:type df: pd.DataFrame
	:param query: the question
	:type query: str
	:param chart: chart choice
	:type chart: str
	:param visit_id: audience-measurement visit id of the request, if any
	:type visit_id: str | None
	:return: the fragment
	:rtype: HTMLResponse
	"""
	spec = build_query_spec(query, df)
	unavailable = unavailable_columns(df)
	mentioned = unavailable_fields_mentioned(query, unavailable)
	# "The best suppliers" names no field: what the spec uses counts as much as the words.
	ignored = [col for col in unavailable if col in mentioned or col in _fields_used(spec)]
	labels = ", ".join(FIELD_LABELS[col] for col in ignored)
	if ignored:
		ctx["warning"] = _plain(f"This dataset has no {labels} — that part of your question can't be applied, so the results below ignore it.")
		spec = _without_fields(spec, ignored)
	spec = with_ranking_metric(spec, df)
	result = apply_query_spec(df, spec)

	# The search drops filters it can't apply, so an off-topic question comes
	# back as the whole dataset rather than as an empty result.
	if not applied_filters(df, spec) and not spec.get("columns") and spec.get("sort_by") not in df.columns:
		if ignored:
			ctx.pop("warning")
			return reply(
				message=_plain(f"This dataset has no {labels}, so this question can't be answered here — try price, country or supplier."),
				message_kind="info",
			)
		return reply(
			message=_plain("I didn't understand that question — try mentioning a specific criterion (price, score, country, supplier...)."),
			message_kind="info",
		)
	ctx["understood"] = describe_query_spec(df, spec)
	if result.empty:
		return reply(message="No results for this question.", message_kind="warning")

	chart_type = chart if chart in CHART_CHOICES else "auto"
	resolved = suggest_chart_type(query) if chart_type == "auto" else chart_type
	table = table_view(result)
	if resolved != "map" and "country_name" in result.columns:
		# Charts label countries in English; the map looks stored names up itself.
		result = result.assign(country_name=result["country_name"].map(country_display_name))
	metric = spec.get("sort_by")
	option = ranking_chart(result, metric) if resolved == "bar" else None
	if option is None and resolved != "none":
		option = build_chart(result, resolved, title=query, metric_col=metric)
	if option is None:
		response = reply(table=table, no_chart=resolved != "none", resolved=resolved)
		get_analytics().server_step(visit_id, "nl_question", "answered")
		return response

	plotted = chart_data_table(result, resolved, metric_col=metric)
	response = reply(
		chart=chart_context(option, height=460, map_name="world" if resolved == "map" else None),
		plotted=table_view(plotted) if plotted is not None else None,
		table=table,
		resolved=resolved,
	)
	get_analytics().server_step(visit_id, "nl_question", "answered")
	return response
