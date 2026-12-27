"""Tests for the Streamlit-free ingestion pipeline."""

from pathlib import Path

import pytest

from sourcing_intel_cli.explore_data import load_products_with_suppliers
from sourcing_intel_cli.ingest import ensure_demo_db, ingest_page

FIXTURE = Path(__file__).parent / "fixtures" / "scraped_pages_cards" / "page_1.html"


@pytest.fixture(autouse=True)
def fake_groq(monkeypatch):
	monkeypatch.setattr(
		"sourcing_intel_cli.ingest.summarize_product_names",
		lambda names: {n: n for n in names},
	)


def _html() -> str:
	return FIXTURE.read_text(encoding="utf-8")


def test_ingest_page_from_cards_fixture(tmp_path):
	r = ingest_page(_html(), 1, tmp_path / "pages", str(tmp_path / "db" / "t"))
	assert r.products == 3 and r.suppliers == 2
	df = load_products_with_suppliers(tmp_path / "db" / "t.sqlite")
	assert len(df) == 3


def test_ingest_closes_its_database_connections(tmp_path, monkeypatch):
	"""A background scrape must be able to delete the DB right after ingesting (Windows locks open files)."""
	import sourcing_intel_cli.ingest as ingest

	engines = []
	real = ingest.create_db_engine

	def tracking(**kwargs):
		engine = real(**kwargs)
		engines.append(engine)
		return engine

	monkeypatch.setattr(ingest, "create_db_engine", tracking)
	ingest_page(_html(), 1, tmp_path / "pages", str(tmp_path / "db" / "t"))
	assert len(engines) == 1 and engines[0].pool.checkedin() == 0
	(tmp_path / "db" / "t.sqlite").unlink()


def test_two_pages_same_supplier_link_to_one_row(tmp_path):
	html = _html()
	ingest_page(html, 1, tmp_path / "p", str(tmp_path / "db" / "t"))
	ingest_page(html.replace("Pro X", "Pro Y"), 2, tmp_path / "p", str(tmp_path / "db" / "t"))
	df = load_products_with_suppliers(tmp_path / "db" / "t.sqlite")
	assert df["supplier_name"].nunique() == 2 and len(df) == 4


def test_rows_come_back_in_insertion_order(tmp_path):
	html = _html()
	db = str(tmp_path / "db" / "t")
	ingest_page(html, 1, tmp_path / "p", db)
	first = load_products_with_suppliers(tmp_path / "db" / "t.sqlite")["product_name"].tolist()
	ingest_page(html.replace("Pro X", "Pro Y"), 2, tmp_path / "p", db)
	df = load_products_with_suppliers(tmp_path / "db" / "t.sqlite")
	assert len(df) == 4
	assert df["product_name"].tolist()[:3] == first
	assert "pro y" in df["product_name"].iloc[3].lower()


def test_ensure_demo_db_is_idempotent(tmp_path, monkeypatch):
	monkeypatch.chdir(tmp_path)
	first = ensure_demo_db()
	n = len(load_products_with_suppliers(first))
	ensure_demo_db()
	assert len(load_products_with_suppliers(first)) == n > 0
