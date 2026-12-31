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
	assert "No offer matches these filters" in html and "need more than your quantity" in html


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
