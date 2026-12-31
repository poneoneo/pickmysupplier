from sourcing_intel_cli.proxies_providers import SCRAPE_MODES


def test_home_shows_modes_and_example_links(client):
	html = client.get("/").text
	assert "See an example (free)" in html and "Start a search" in html
	assert f'{SCRAPE_MODES["html"].credits_per_page} credits' in html
	assert "~40 s / page" in html and "Search API" not in html and "(default)" not in html
	assert html.count('class="chart-data"') == 3
	assert "example dataset only" in html and "depends on mode" not in html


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

	from web.routes import pages

	def boom():
		raise RuntimeError("demo build failed")

	monkeypatch.setattr(pages, "_load_demo_df", boom)
	pages.demo_charts.cache_clear()
	r = TestClient(app).get("/")
	assert r.status_code == 200
	assert "See an example (free)" in r.text
	assert 'class="chart-data"' not in r.text
	assert "Charts you get" not in r.text


def test_lifespan_does_not_wait_for_slow_warmup(app, monkeypatch):
	import time

	from fastapi.testclient import TestClient

	from web import main

	monkeypatch.setattr(main, "warm_demo_charts", lambda: time.sleep(1.5))
	start = time.monotonic()
	with TestClient(app):
		assert time.monotonic() - start < 1.0
