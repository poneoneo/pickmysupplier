import dataclasses
from html import unescape

from sourcing_intel_cli.nl_search import apply_query_spec
from sourcing_intel_cli.proxies_providers import SCRAPE_MODES
from sourcing_intel_cli.query_summary import describe_query_spec
from web.routes import pages


def test_home_is_complete_at_twenty_units(client):
	html = client.get("/").text
	assert "Somewhere, someone sells it for less." in html
	assert "6 of 8 offers" in html and "Order 50 and 1 more opens up." in html
	assert "You save on 20 units" in html and "$953" in html
	assert "Supplier 04 at $111.38 each. The middle price is $159.02." in html
	assert html.count("<tr data-offer=") == 8 and 'id="home-demo"' in html
	assert 'href="/explore?dataset=example"' in html


def test_live_search_figures_come_from_the_mode(client, monkeypatch):
	mode = dataclasses.replace(SCRAPE_MODES["html"], credits_per_page=10, products_per_page=40, seconds_per_page=60)
	monkeypatch.setitem(SCRAPE_MODES, "html", mode)
	html = client.get("/").text
	assert "<b>30</b>" in html and "<b>≈ 120</b>" in html and "<b>≈ 3 min</b>" in html
	assert "at 10 a page" in html and "Page 1: 40 offers" in html


def test_home_says_what_a_live_search_cannot_see(client):
	text = client.get("/").text
	only = text.split("In the example only", 1)[1]
	for field in ("Certifications", "Product rating", "Shipping rating", "Supplier service rating"):
		assert field in only


def test_home_does_not_promise_fields_that_can_be_missing(client):
	always, sometimes = client.get("/").text.split("In every live search", 1)[1].split("Sometimes empty", 1)
	for field in ("Minimum order", "Units sold"):
		assert field not in always and field in sometimes


def test_question_example_is_what_explore_answers(client):
	"""The written example must stay true to the dataset and to Explore's own wording."""
	html = unescape(client.get("/").text)
	df = pages._load_demo_df()
	spec = {
		"filters": [
			{"column": "product_name", "op": "contains", "value": "phone case"},
			{"column": "min_price", "op": "<", "value": 120},
			{"column": "review_score", "op": ">=", "value": 4},
		],
		"sort_by": "min_price",
		"ascending": True,
		"limit": None,
		"columns": ["supplier_name", "min_price", "review_score", "minimum_to_order"],
	}
	answer = html.split("Your question", 1)[1].split("Know what’s missing", 1)[0]
	for phrase in describe_query_spec(df, spec):
		assert f">{phrase}<" in answer
	assert "limit" not in answer
	rows = apply_query_spec(df, spec)
	assert f"{len(rows)} offers match" in answer
	for _, row in rows.iterrows():
		cells = (
			row["supplier_name"].removeprefix("demo ").capitalize(),
			f"${row['min_price']:.2f}",
			f"{row['review_score']:.1f}",
			f"{row['minimum_to_order']:.0f}",
		)
		assert f"<td>{cells[0]}</td>" + "".join(f'<td class="n">{c}</td>' for c in cells[1:]) in answer


def test_slider_is_hidden_without_javascript(client):
	assert '<div class="slide" id="slide" hidden>' in client.get("/").text


def test_home_does_not_load_echarts(client):
	assert "echarts" not in client.get("/").text
	assert "echarts" in client.get("/explore?dataset=example").text


def test_chart_payload_cannot_close_script_tag(client_with_evil_demo):
	html = client_with_evil_demo.get("/").text
	assert "</script><img" not in html
	assert "<img src=x" not in html


def test_no_brand_name_in_pages(client):
	for path in ("/", "/help"):
		assert "alibaba" not in client.get(path).text.lower()


def test_help_explains_missing_data(client):
	html = client.get("/help").text
	assert "No reviews yet" in html and "MOQ unknown" in html and "pieces" in html


def test_world_json_is_cacheable(client):
	r = client.get("/world.json")
	assert r.status_code == 200
	assert r.headers["cache-control"] == "public, max-age=86400"
	assert r.json()["type"] == "FeatureCollection"


def test_home_survives_demo_failure(app, monkeypatch):
	from fastapi.testclient import TestClient

	def boom():
		raise RuntimeError("demo build failed")

	monkeypatch.setattr(pages, "_load_demo_df", boom)
	pages.home_demo.cache_clear()
	r = TestClient(app).get("/")
	assert r.status_code == 200
	assert "Try it on the example" in r.text
	assert 'id="home-demo"' not in r.text and 'class="tile' not in r.text


def test_lifespan_does_not_wait_for_slow_warmup(app, monkeypatch):
	import time

	from fastapi.testclient import TestClient

	from web import main

	monkeypatch.setattr(main, "warm_home_demo", lambda: time.sleep(1.5))
	start = time.monotonic()
	with TestClient(app):
		assert time.monotonic() - start < 1.0
