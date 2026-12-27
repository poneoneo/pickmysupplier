import base64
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
