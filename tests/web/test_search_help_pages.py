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
	assert "How a search runs" in html and html.count('class="mark"') >= 1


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


def test_help_does_not_promise_offers_are_never_set_aside(client):
	picks = client.get("/help").text
	picks = picks[picks.index('id="picks"') : picks.index('id="data"')]
	assert "rather than being hidden" not in picks
	assert "lets you show them" in picks
	assert "If no offer is rated, the cheapest gets it." in picks


def test_search_steps_do_not_reuse_the_quantity_squares(client):
	html = client.get("/search").text
	how = html[html.index('class="sx-how"') : html.index("</aside>")]
	assert '#mark-closed' not in how and '#mark-open' not in how
	assert how.count('class="hx-n"') == 2


def test_search_errors_do_not_look_like_the_key_tip():
	css = CSS.read_text(encoding="utf-8")
	assert '.sx .callout[role="alert"]' in css


def test_pages_css_loads_after_site_css(client):
	for path in ("/search", "/help"):
		html = client.get(path).text
		assert html.index("css/site.css") < html.index("css/pages.css"), path


def test_phone_fixes_receipt_table_and_contents():
	css = CSS.read_text(encoding="utf-8")
	assert "white-space: nowrap" in css[css.index(".sx-receipt dd {") :].split("}")[0]
	phone = css[css.index("@media (max-width: 480px)") :]
	assert ".sx-receipt dd" in phone
	# The job table shows it scrolls: a border and a shadow on the side that hides columns.
	wrap = css[css.index(".sx .table-wrap {") :].split("}")[0]
	assert "border: 1px solid" in wrap and "background-attachment: local, local, scroll, scroll" in wrap
	toc = css[css.index(".hx-toc a {") :].split("}")[0]
	assert "text-decoration: underline" in toc
