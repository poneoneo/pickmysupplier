import base64
import json
import sqlite3
from pathlib import Path

import pytest

from sourcing_intel_cli.ingest import ingest_page
from web.datasets_web import list_datasets, resolve_dataset

FIXTURE = Path(__file__).parent.parent / "fixtures" / "scraped_pages_cards" / "page_1.html"


def _sid(client) -> str:
	"""Read the session id out of the signed session cookie."""
	raw = client.cookies.get("pms_session").split(".")[0]
	raw += "=" * (-len(raw) % 4)
	return json.loads(base64.urlsafe_b64decode(raw))["sid"]


def _make_dataset(client, name: str = "mine") -> None:
	"""Create a search dataset in the client's session folder, one offer with unknown MOQ."""
	db = Path("sessions") / _sid(client) / "db" / f"sourcing_intel_{name}"
	ingest_page(FIXTURE.read_text(encoding="utf-8"), 1, db.parent.parent / "pages", str(db))
	with sqlite3.connect(f"{db}.sqlite") as con:
		con.execute("UPDATE Product SET minimum_to_order = 0 WHERE id = (SELECT MIN(id) FROM Product)")
		con.execute("UPDATE Product SET minimum_to_order = 50 WHERE id != (SELECT MIN(id) FROM Product)")


@pytest.fixture
def client_with_dataset(client):
	_make_dataset(client)
	return client


@pytest.fixture
def client_b_with_dataset(client_b):
	_make_dataset(client_b)
	return client_b


def test_example_dataset_opens_with_cards(client):
	html = client.get("/explore?dataset=example").text
	assert "Best buy" in html and "Best balance" not in html
	assert "Cheapest" in html and "Ratings for" in html


def test_quantity_filter_and_hidden_unknown_moq(client_with_dataset):
	html = client_with_dataset.get("/explore?dataset=mine&quantity=200").text
	assert "offers with unknown MOQ hidden" in html or "offer with unknown MOQ hidden" in html
	assert "MOQ unknown" not in html


def test_show_unknown_moq_displays_them(client_with_dataset):
	html = client_with_dataset.get("/explore?dataset=mine&quantity=200&show_unknown_moq=1").text
	assert "MOQ unknown" in html


@pytest.mark.parametrize("raw", ["abc", "-5", "0", "1e12"])
def test_invalid_quantity_never_500(client, raw):
	r = client.get(f"/explore?dataset=example&quantity={raw}")
	assert r.status_code == 200 and "Enter a whole number of units" in r.text


def test_invalid_rating_never_500(client):
	r = client.get("/explore?dataset=example&min_rating=9")
	assert r.status_code == 200 and "Enter a rating between 0 and 5" in r.text


def test_empty_after_filters(client_with_dataset):
	html = client_with_dataset.get("/explore?dataset=mine&quantity=1").text
	assert "No offer matches these filters" in html and "a bigger order" in html
	assert "ex-wall" not in html and "ex-ranked" not in html


def test_other_session_dataset_is_not_reachable(client_a, client_b_with_dataset):
	assert client_a.get("/explore?dataset=mine").status_code == 404


@pytest.mark.parametrize("key", ["../x", "..", "mine/../../etc", "nope"])
def test_unknown_dataset_is_404(client, key):
	assert client.get("/explore", params={"dataset": key}).status_code == 404


def test_own_dataset_listed_in_selector(client_with_dataset):
	html = client_with_dataset.get("/explore?dataset=example").text
	assert 'value="mine"' in html and 'value="example"' in html


def test_htmx_request_returns_fragment_only(client):
	r = client.get("/explore?dataset=example", headers={"HX-Request": "true"})
	assert "<html" not in r.text and "Cheapest" in r.text


def test_csv_download(client):
	r = client.get("/explore/download?dataset=example")
	assert r.headers["content-type"].startswith("text/csv") and "supplier_name" in r.text
	assert 'filename="example.csv"' in r.headers["content-disposition"]
	assert "alibaba" not in r.text.lower() and "marketplace_guaranteed" in r.text


def test_page_never_mentions_old_brand(client):
	assert "alibaba" not in client.get("/explore?dataset=example").text.lower()


def test_default_dataset_is_example(client):
	assert "Cheapest" in client.get("/explore").text


def test_list_datasets_collision_and_resolve(tmp_path, monkeypatch):
	monkeypatch.chdir(tmp_path)
	Path("sourcing_intel_demo.sqlite").write_bytes(b"")
	db = tmp_path / "sessions" / "abc123abc123" / "db"
	db.mkdir(parents=True)
	(db / "sourcing_intel_example.sqlite").write_bytes(b"")
	found = list_datasets("abc123abc123")
	assert "example (your search)" in found
	assert resolve_dataset("abc123abc123", "example (your search)") == found["example (your search)"]
	assert resolve_dataset("abc123abc123", "../x") is None
	assert resolve_dataset("ffffffffffff", "example (your search)") is None


def test_dataset_change_triggers_a_single_request(client):
	html = client.get("/explore?dataset=example").text
	assert "change[target.name!='dataset']" in html and "keyup[target.name!='dataset']" in html
	assert html.count('hx-trigger="change"') == 1  # only the select itself


def test_country_column_is_english(client):
	html = client.get("/explore?dataset=example").text
	assert "Germany" in html and "allemagne" not in html


def test_csv_keeps_stored_country_values(client):
	assert "allemagne" in client.get("/explore/download?dataset=example").text


def test_sort_allow_list_and_desc_with_missing_last(client_with_dataset):
	assert client_with_dataset.get("/explore?dataset=mine&sort=__import__").status_code == 200
	assert client_with_dataset.get("/explore?dataset=mine&sort=product_name;drop").status_code == 200
	html = client_with_dataset.get("/explore?dataset=mine&sort=moq&dir=desc&show_unknown_moq=1").text
	rows = html.split("<tbody>")[1]
	assert rows.index(">50<") < rows.index("MOQ unknown")


def test_csv_neutralises_formulas(client_with_dataset):
	db = next((Path("sessions") / _sid(client_with_dataset) / "db").glob("*.sqlite"))
	with sqlite3.connect(db) as con:
		con.execute("UPDATE Supplier SET name = '=HYPERLINK(' || id || ')'")
	text = client_with_dataset.get("/explore/download?dataset=mine").text
	assert "'=HYPERLINK(" in text and ",=HYPERLINK" not in text


def _example(client, query: str = "", headers: dict | None = None) -> str:
	return client.get(f"/explore?dataset=example{query}", headers=headers or {}).text


def test_quantity_control_server_rendered(client):
	html = _example(client)
	assert "Any quantity" in html and 'id="quantity" name="quantity"' in html
	slider = html[html.index("data-quantity-slider") - 200 : html.index("data-quantity-slider") + 300]
	assert "hidden" in slider
	assert "<noscript><button class=\"button primary\" type=\"submit\">Apply</button></noscript>" in html


def test_results_show_wall_and_ranked_list(client):
	html = _example(client, "&quantity=50")
	assert "Cheapest that can ship" in html and "for 50 units" in html
	assert html.count(">BEST BUY<") == 1
	assert "offers</strong> can take 50 units." in html and "a bigger order" in html
	assert html.count('class="sq-') == 80


def test_no_quantity_lists_cheapest_offers(client):
	html = _example(client)
	assert "Cheapest offers" in html and "sq-closed" not in html


def test_best_buy_highlighted_in_list_and_table(client):
	html = _example(client, "&quantity=50")
	ranked = html[html.index("ex-ranked") : html.index('id="offers"')]
	table = html[html.index('id="offers"') :]
	assert ranked.count('class="hl') == 2
	best_row = table[table.index('<tr class="best') : table.index("</tr>", table.index('<tr class="best'))]
	assert best_row.count('class="hl') == 2 and "Best buy" in best_row


def test_table_keeps_closed_rows_greyed_at_the_end(client):
	html = _example(client, "&quantity=10")
	table = html[html.index('id="offers"') :]
	rows = table.split("<tr")[2:]
	closed = [i for i, r in enumerate(rows) if r.startswith(' class=" closed"') or ' closed"' in r[:40]]
	assert closed and closed == list(range(len(rows) - len(closed), len(rows)))
	assert "needs 20+" in table or "needs 50+" in table or "needs 100+" in table


def test_table_shows_all_rows_in_html(client):
	html = _example(client)
	table = html[html.index('id="offers"') :]
	assert table.count("<tr") == 81 and table.count("data-extra") == 60
	assert "Show all 80 offers" in table


def test_htmx_swap_sends_table_out_of_band(client):
	html = _example(client, "&quantity=20", {"HX-Request": "true"})
	assert 'id="offers" class="ex-offers" hx-swap-oob="true"' in html and "ask-form" not in html


def test_question_sits_between_results_and_table(client):
	html = _example(client)
	assert html.index('id="results"') < html.index("ask-form") < html.index('id="offers"')


def test_slider_counts_as_a_filter_change(client):
	html = _example(client)
	field = html[html.index('id="quantity"') - 40 : html.index('id="quantity"') + 300]
	assert 'data-feature="explore_filters" data-step="changed"' in field


def _big_dataset(client, n: int, supplier: str = "s") -> None:
	"""A session dataset of n offers from distinct suppliers."""
	from sourcing_intel_cli.engine_and_database import add_products_to_db, add_suppliers_to_db, create_db_engine, save_all_changes

	db = Path("sessions") / _sid(client) / "db"
	db.mkdir(parents=True, exist_ok=True)
	engine = create_db_engine(db_url=f"sqlite:///{db / 'sourcing_intel_big.sqlite'}")
	suppliers = [
		{"name": f"{supplier}{i}", "verified_type": "unknown", "sopi_level": 1, "country_name": "chine",
		 "gold_supplier_year": "2", "supplier_service_score": 4.0}
		for i in range(n)
	]
	from sourcing_intel_cli.demo_data import generate_demo_data

	template = generate_demo_data()[1][0]
	products = [
		{**template, "name": f"item {i}", "supplied_by": f"{supplier}{i}", "minimum_to_order": 1.0,
		 "min_price": float(i + 1), "max_price": float(i + 2), "review_score": 4.0, "review_count": 10.0}
		for i in range(n)
	]
	from sqlmodel import SQLModel

	save_all_changes(engine, SQLModel)
	add_suppliers_to_db(suppliers, engine)
	add_products_to_db(products, engine)


def test_wall_cap_is_said(client):
	_big_dataset(client, 300)
	html = client.get("/explore?dataset=big").text
	assert "First 240 of 300 offers." in html and html.count('class="sq-') == 240


def test_supplier_name_is_escaped(client):
	_big_dataset(client, 3, supplier="<b>x</b>")
	html = client.get("/explore?dataset=big").text
	assert "<b>x</b>" not in html and "&lt;b&gt;x&lt;/b&gt;" in html


def _css() -> str:
	return (Path(__file__).resolve().parents[2] / "web" / "static" / "css" / "explore.css").read_text(encoding="utf-8")


def _sizes_px(css: str) -> list[float]:
	import re

	return [float(v) * (16 if unit == "rem" else 1) for v, unit in re.findall(r"font-size:\s*([\d.]+)(rem|px)", css)]


def test_explore_css_and_sizes(client):
	import re

	html = _example(client)
	assert re.search(r'href="/static/css/explore\.css\?v=[0-9a-f]{10}"', html)
	css = _css()
	phone = css[css.index("@media (max-width: 960px)") :]
	computer = css[: css.index("@media (max-width: 960px)")]
	assert min(_sizes_px(computer)) >= 20
	assert min(_sizes_px(phone)) >= 18


def test_highlighter_is_css_only(client):
	css = (Path(__file__).resolve().parents[2] / "web" / "static" / "css" / "site.css").read_text(encoding="utf-8")
	rule = css[css.index(".hl {") : css.index(".hl.b {")]
	assert "data:image/svg+xml" in rule
	assert ">Best buy<" in _example(client, "&quantity=50")


# --- Final review fixes -------------------------------------------------------------


def test_chart_text_is_readable():
	from web.charts import light_option

	out = light_option({"xAxis": {"type": "value"}, "yAxis": [{"type": "category"}], "legend": {}, "series": []})
	assert out["textStyle"]["fontSize"] == 20
	assert out["xAxis"]["axisLabel"]["fontSize"] == 18 and out["yAxis"][0]["axisLabel"]["fontSize"] == 18
	assert out["legend"]["textStyle"]["fontSize"] == 20 and out["tooltip"]["textStyle"]["fontSize"] == 20


def test_best_buy_tag_stays_on_phones_and_long_names_wrap():
	css = _css()
	phone = css[css.index("@media (max-width: 960px)") :]
	assert ".ex-tag" not in phone.split("display: none")[0].split("}")[-1]
	assert ".ex-rrow .ex-tag, .ex-rrow > span:empty { display: none; }" not in phone
	site = (Path(__file__).resolve().parents[2] / "web" / "static" / "css" / "site.css").read_text(encoding="utf-8")
	hl = site[site.index(".hl {") : site.index("}", site.index(".hl {"))]
	assert "nowrap" not in hl and "box-decoration-break: clone" in hl and "::before" not in site[site.index(".hl {") :]
	assert ".hl.b { white-space: nowrap;" in site


def test_results_announce_the_sentence_not_the_wall(client):
	html = _example(client, "&quantity=20")
	assert '<div id="results">' in html
	assert '<p class="ex-left" role="status">' in html


def test_quantity_field_is_text_so_bad_input_reaches_the_server(client):
	html = _example(client)
	assert 'type="text" id="quantity" name="quantity"' in html and 'inputmode="numeric"' in html
	r = client.get("/explore?dataset=example&quantity=1,000")
	assert "Enter a whole number of units" in r.text


def test_head_names_the_example_and_holds_the_csv_link(client):
	html = _example(client)
	head = html[html.index('class="ex-head"') : html.index('class="qty"')]
	assert "Example · 80 offers, made up" in head and "Download CSV" in head


def test_script_survives_history_restore():
	js = (Path(__file__).resolve().parents[2] / "web" / "static" / "js" / "explore.js").read_text(encoding="utf-8")
	assert "htmx:historyRestore" in js and "WeakSet" in js and "dataset.ready" not in js


def test_back_button_gets_the_whole_page(client):
	# htmx asks the server again when the page is not in its history cache (Back button):
	# that request must get the full page, not the results fragment that replaces the body.
	r = client.get("/explore?dataset=example&quantity=10", headers={"HX-Request": "true", "HX-History-Restore-Request": "true"})
	assert 'class="site-header"' in r.text and 'class="qty"' in r.text and 'id="results"' in r.text
