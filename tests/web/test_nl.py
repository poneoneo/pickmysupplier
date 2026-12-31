import base64
import re
import json
import sqlite3
from pathlib import Path

import pytest

from sourcing_intel_cli.ingest import ingest_page

from web import rate_limit
from web.routes import nl


FIXTURE = Path(__file__).parent.parent / "fixtures" / "scraped_pages_cards" / "page_1.html"


@pytest.fixture
def client_with_dataset(client):
	"""Client whose session owns a live-style dataset ("mine") without verification data."""
	raw = client.cookies.get("pms_session").split(".")[0]
	raw += "=" * (-len(raw) % 4)
	sid = json.loads(base64.urlsafe_b64decode(raw))["sid"]
	db = Path("sessions") / sid / "db" / "sourcing_intel_mine"
	ingest_page(FIXTURE.read_text(encoding="utf-8"), 1, db.parent.parent / "pages", str(db))
	with sqlite3.connect(f"{db}.sqlite") as con:
		con.execute("UPDATE Supplier SET verification_mode = 'unknown'")
	return client


def _spec(**kw):
	base = {
		"filters": [{"column": "country_name", "op": "==", "value": "chine"}],
		"sort_by": "min_price",
		"ascending": True,
		"limit": 5,
		"columns": ["supplier_name", "min_price"],
	}
	base.update(kw)
	return base


@pytest.fixture(autouse=True)
def fresh_limiters(monkeypatch):
	"""Each test starts with empty rate limiters (they live at module level)."""
	monkeypatch.setattr(nl, "nl_limiter", rate_limit.SlidingWindowLimiter(30, 3600))
	monkeypatch.setattr(nl, "ip_limiter", rate_limit.SlidingWindowLimiter(60, 3600))
	monkeypatch.setattr(nl, "global_limiter", rate_limit.SlidingWindowLimiter(500, 86400))


@pytest.fixture
def fake_spec(monkeypatch):
	monkeypatch.setattr(nl, "build_query_spec", lambda question, df: _spec())


@pytest.fixture
def failing_spec(monkeypatch):
	def boom(question, df):
		raise ValueError("secret internal detail")

	monkeypatch.setattr(nl, "build_query_spec", boom)


def _ask(client, question="cheapest suppliers in chine", chart="auto", dataset="example", **extra):
	return client.post(
		"/explore/ask",
		data={"dataset": dataset, "question": question, "chart": chart, "csrf_token": client.csrf, **extra},
	)


def test_ask_returns_table_and_chart(client, fake_spec):
	r = _ask(client)
	assert r.status_code == 200 and 'class="chart-data"' in r.text
	assert "View chart data" in r.text and "<table" in r.text


def test_ask_table_only_has_no_chart(client, fake_spec):
	r = _ask(client, chart="none")
	assert r.status_code == 200 and 'class="chart-data"' not in r.text and "<table" in r.text


def test_ask_warns_on_unavailable_field(client_with_dataset, fake_spec):
	r = _ask(client_with_dataset, "verified suppliers", chart="none", dataset="mine")
	assert "can't be applied" in r.text


def test_ask_requires_csrf(client):
	assert client.post("/explore/ask", data={"dataset": "example", "question": "x", "chart": "auto"}).status_code == 403


def test_groq_failure_is_generic(client, failing_spec):
	r = _ask(client, "x")
	assert "The search failed" in r.text and "Traceback" not in r.text and "secret internal" not in r.text


def test_failure_log_holds_no_question_text(client, monkeypatch):
	from loguru import logger

	question = "cheapest suppliers secretquestion42"

	def boom(q, df):
		raise ValueError(f"could not parse {q}")

	monkeypatch.setattr(nl, "build_query_spec", boom)
	lines: list[str] = []
	sink = logger.add(lines.append, level="DEBUG", format="{level}|{message}")
	try:
		r = _ask(client, question)
	finally:
		logger.remove(sink)
	assert "The search failed" in r.text
	assert lines, "the failure is still logged"
	assert not [line for line in lines if "secretquestion42" in line]
	assert any("ValueError" in line for line in lines)


def test_empty_spec_says_not_understood(client, monkeypatch):
	monkeypatch.setattr(nl, "build_query_spec", lambda q, df: {"filters": [], "columns": []})
	assert "I didn't understand that question" in _ask(client, "blah").text


def test_no_results(client, monkeypatch):
	spec = _spec(filters=[{"column": "country_name", "op": "==", "value": "atlantis"}])
	monkeypatch.setattr(nl, "build_query_spec", lambda q, df: spec)
	assert "No results for this question." in _ask(client).text


def test_header_and_countries_are_display_names(client, monkeypatch):
	spec = _spec(columns=["supplier_name", "country_name", "alibaba_guranteed"])
	monkeypatch.setattr(nl, "build_query_spec", lambda q, df: spec)
	r = _ask(client, chart="none")
	assert "alibaba" not in r.text.lower()
	assert "marketplace_guaranteed" in r.text
	assert ">chine<" not in r.text and ">China<" in r.text


def test_chart_data_table_hides_marketplace_header(client, monkeypatch):
	spec = _spec(columns=["supplier_name", "min_price", "alibaba_guranteed"], limit=None)
	monkeypatch.setattr(nl, "build_query_spec", lambda q, df: spec)
	assert "alibaba" not in _ask(client, chart="histogram").text.lower()


def test_map_chart_has_map_name(client, monkeypatch):
	monkeypatch.setattr(nl, "build_query_spec", lambda q, df: {"filters": [], "columns": ["supplier_name", "country_name"], "sort_by": None})
	r = _ask(client, chart="map")
	assert '"map_name": "world"' in r.text or '"map_name":"world"' in r.text


def test_rate_limit(client, fake_spec, monkeypatch):
	monkeypatch.setattr(nl, "nl_limiter", rate_limit.SlidingWindowLimiter(1, 3600))
	assert _ask(client).status_code == 200
	r = _ask(client)
	assert r.status_code == 429 and "You've asked a lot of questions in the last hour" in r.text


def test_blank_question_is_not_sent(client, monkeypatch):
	called = []
	monkeypatch.setattr(nl, "build_query_spec", lambda q, df: called.append(q) or _spec())
	r = _ask(client, "   ")
	assert r.status_code == 200 and not called and "Type a question" in r.text


def test_unknown_dataset_404(client, fake_spec):
	assert _ask(client, dataset="nope").status_code == 404


def test_explore_page_has_fixed_charts_and_examples(client):
	html = client.get("/explore?dataset=example").text
	assert html.count('class="chart-data"') >= 5
	assert 'class="example-q"' in html and 'hx-post="/explore/ask"' in html


def test_fixed_charts_replaced_when_columns_unavailable(client_with_dataset):
	html = client_with_dataset.get("/explore?dataset=mine").text
	assert "not available" in html.lower()


def test_nav_and_home_links_point_to_new_explore(client):
	home = client.get("/").text
	assert 'href="/explore"' in home and "/explore?dataset=example" in home
	assert "/classic/explore" not in home


def test_chart_block_is_json_right_after_chart_div(client, fake_spec):
	# charts.js pairs each script.chart-data with the .chart element just before it.
	r = _ask(client)
	assert re.search(r'<div class="chart"[^>]*></div>\s*<script type="application/json" class="chart-data">', r.text)


def test_charts_js_scans_the_document_on_swap():
	# htmx:load targets the fragment's top-level nodes (the .chart div, then the script):
	# the init must not look only inside event.target.
	js = (Path(__file__).parent.parent.parent / "web" / "static" / "js" / "charts.js").read_text(encoding="utf-8")
	assert "init(event.target)" not in js and "function init()" in js and "htmx:afterSwap" in js


def test_failure_after_the_query_is_generic(client, fake_spec, monkeypatch):
	def boom(*a, **k):
		raise ValueError("secret internal detail")

	monkeypatch.setattr(nl, "chart_data_table", boom)
	r = _ask(client, chart="histogram")
	assert r.status_code == 200 and "The search failed" in r.text and "secret internal" not in r.text


def test_ip_limit(client, fake_spec, monkeypatch):
	monkeypatch.setattr(nl, "ip_limiter", rate_limit.SlidingWindowLimiter(1, 3600))
	assert _ask(client).status_code == 200
	r = _ask(client)
	assert r.status_code == 429 and "your network" in r.text


def test_new_session_does_not_reset_ip_limit(client_a, client_b, fake_spec, monkeypatch):
	monkeypatch.setattr(nl, "ip_limiter", rate_limit.SlidingWindowLimiter(1, 3600))
	assert _ask(client_a).status_code == 200
	assert _ask(client_b).status_code == 429


def test_global_cap(client_a, client_b, fake_spec, monkeypatch):
	monkeypatch.setattr(nl, "global_limiter", rate_limit.SlidingWindowLimiter(1, 86400))
	assert _ask(client_a).status_code == 200
	r = _ask(client_b)
	assert r.status_code == 429 and "The question service is busy today — try again tomorrow." in r.text


def test_denied_call_does_not_consume_other_quotas(client, fake_spec, monkeypatch):
	glob = rate_limit.SlidingWindowLimiter(5, 86400)
	ip = rate_limit.SlidingWindowLimiter(5, 3600)
	monkeypatch.setattr(nl, "nl_limiter", rate_limit.SlidingWindowLimiter(1, 3600))
	monkeypatch.setattr(nl, "global_limiter", glob)
	monkeypatch.setattr(nl, "ip_limiter", ip)
	assert _ask(client).status_code == 200
	assert _ask(client).status_code == 429
	assert _ask(client).status_code == 429
	assert len(glob._hits["all"]) == 1 and len(next(iter(ip._hits.values()))) == 1


def test_example_questions_use_english_country(client):
	html = client.get("/explore?dataset=example").text
	assert 'data-question="List suppliers in ' in html
	assert " in inde " not in html and " in chine " not in html and " in allemagne " not in html


def test_ipv6_rotation_inside_a_64_shares_the_quota(app, fake_spec, monkeypatch):
	from fastapi.testclient import TestClient

	monkeypatch.setattr(nl, "ip_limiter", rate_limit.SlidingWindowLimiter(1, 3600))
	statuses = []
	for host in ("2001:db8:1:2::1", "2001:db8:1:2:ffff::9"):
		c = TestClient(app, client=(host, 50000))
		html = c.get("/help").text
		token = re.search(r'<meta name="csrf-token" content="([0-9a-f]+)"', html).group(1)
		statuses.append(
			c.post("/explore/ask", data={"dataset": "example", "question": "x", "chart": "auto", "csrf_token": token}).status_code
		)
	assert statuses == [200, 429]


def test_answer_shows_what_was_understood(client, fake_spec):
	html = _ask(client).text
	assert "What the site understood" in html
	assert "country is China" in html and "cheapest first" in html


def test_understood_values_are_escaped(client, monkeypatch):
	bad = [{"column": "supplier_name", "op": "!=", "value": "<img src=x>"}]
	monkeypatch.setattr(nl, "build_query_spec", lambda q, df: _spec(filters=bad))
	html = _ask(client).text
	assert "<img src=x>" not in html and "&lt;img src=x&gt;" in html


def test_no_match_still_shows_what_was_understood(client, monkeypatch):
	none = [{"column": "min_price", "op": "<", "value": 0}]
	monkeypatch.setattr(nl, "build_query_spec", lambda q, df: _spec(filters=none))
	html = _ask(client).text
	assert "No results for this question." in html and "price &lt; 0" in html


def test_only_ignored_filters_says_not_understood(client, monkeypatch):
	ignored = [{"column": "color", "op": "==", "value": "red"}]
	monkeypatch.setattr(nl, "build_query_spec", lambda q, df: {"filters": ignored, "columns": []})
	html = _ask(client, "red ones").text
	assert "I didn't understand that question" in html and "What the site understood" not in html


def test_a_field_said_to_be_ignored_is_ignored(client_with_dataset, monkeypatch):
	spec = _spec(filters=[{"column": "verification_mode", "op": "==", "value": "verified"}])
	monkeypatch.setattr(nl, "build_query_spec", lambda q, df: spec)
	html = _ask(client_with_dataset, "cheapest verified suppliers", chart="none", dataset="mine").text
	assert "can't be applied" in html and "<table" in html
	assert "cheapest first" in html and "verification status is" not in html


def test_a_field_the_dataset_lacks_is_never_claimed_even_if_not_named(client_with_dataset, monkeypatch):
	spec = _spec(filters=[], sort_by="supplier_service_score", ascending=False, keep="highest")
	monkeypatch.setattr(nl, "build_query_spec", lambda q, df: spec)
	html = _ask(client_with_dataset, "who are the 5 best suppliers?", chart="none", dataset="mine").text
	assert "This dataset has no supplier service rating" in html and "limit 5" in html
	assert "highest first" not in html and "5 highest" not in html


def test_a_question_only_about_a_missing_field_gets_one_clear_message(client_with_dataset, monkeypatch):
	only = {"filters": [{"column": "verification_mode", "op": "==", "value": "verified"}], "columns": [], "sort_by": None}
	monkeypatch.setattr(nl, "build_query_spec", lambda q, df: only)
	html = _ask(client_with_dataset, "trusted suppliers", dataset="mine").text
	assert "This dataset has no supplier verification status, so this question can't be answered here" in html
	assert "didn't understand" not in html and "results below" not in html
