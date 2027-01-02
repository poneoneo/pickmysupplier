"""Search and Help in the Signal rouge style: structure and text sizes."""

import re
from pathlib import Path

CSS = Path(__file__).resolve().parents[2] / "web" / "static" / "css" / "pages.css"


def _sizes_px(css: str) -> list[float]:
	return [float(v) * (16 if unit == "rem" else 1) for v, unit in re.findall(r"font-size:\s*([\d.]+)(rem|px)", css)]


def test_pages_css_is_served_and_readable(client):
	for path in ("/search", "/help"):
		assert re.search(r'href="/static/css/pages\.css\?v=[0-9a-f]{10}"', client.get(path).text), path
	css = CSS.read_text(encoding="utf-8")
	cut = css.index("@media (max-width: 960px)")
	assert min(_sizes_px(css[:cut])) >= 20
	assert min(_sizes_px(css[cut:])) >= 18


def test_search_form_is_large_and_shows_the_receipt(client):
	html = client.get("/search").text
	assert "What do you source?" in html
	assert 'data-pages-step="-1"' in html and 'data-pages-step="1"' in html
	receipt = html[html.index('class="sx-receipt"') :]
	assert "Products" in receipt and "Time" in receipt and "Credits" in receipt
	assert "How a search runs" in html and html.count('class="mark"') >= 3


def test_receipt_keeps_the_sentence_for_screen_readers(client):
	html = client.get("/search/estimate?pages=2").text
	assert '<p class="visually-hidden">≈ 120 products · ≈ 2 min · 150 credits' in html
	assert '<dl class="sx-receipt" aria-hidden="true">' in html


def test_help_has_a_contents_list_and_anchors(client):
	html = client.get("/help").text
	nav = html[html.index('aria-label="On this page"') :]
	for anchor in ("key", "cost", "fields", "picks", "data", "privacy"):
		assert f'href="#{anchor}"' in nav and f'id="{anchor}"' in html


def test_help_shows_steps_fields_and_the_squares(client):
	html = client.get("/help").text
	steps = html[html.index('class="hx-steps"') : html.index("</ol>", html.index('class="hx-steps"'))]
	assert steps.count("<li") == 3
	assert html.count("<dt") >= 8
	picks = html[html.index('id="picks"') : html.index('id="data"')]
	assert picks.count('class="mark"') == 4 and 'class="hl' in picks
