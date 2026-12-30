"""Quality checks, short names and DB insertion, with no Streamlit dependency."""

from __future__ import annotations

import threading
from dataclasses import dataclass
from pathlib import Path

from loguru import logger
from sqlmodel import SQLModel

from sourcing_intel_cli.data_quality import QualityIssue, run_quality_checks, write_quality_report
from sourcing_intel_cli.datasets import DB_PREFIX
from sourcing_intel_cli.demo_data import generate_demo_data
from sourcing_intel_cli.engine_and_database import (
	add_products_to_db,
	add_suppliers_to_db,
	create_db_engine,
	save_all_changes,
)
from sourcing_intel_cli.explore_data import load_products_with_suppliers
from sourcing_intel_cli.html_to_disk import write_to_disk
from sourcing_intel_cli.product_naming import summarize_product_names
from sourcing_intel_cli.scrape_from_disk import PageParser
from sourcing_intel_cli.typed_datas import ProductDict, SupplierDict

DEMO_DB_NAME = f"{DB_PREFIX}_demo"
DEMO_DB = Path(f"{DEMO_DB_NAME}.sqlite")

_demo_lock = threading.Lock()


@dataclass(frozen=True)
class IngestResult:
	"""Outcome of one ingestion: rows kept and rows rejected by the quality agent."""

	suppliers: int
	products: int
	issues: list[QualityIssue]


def ingest_batch(
	raw_suppliers: list[SupplierDict],
	raw_products: list[ProductDict],
	db_name: str,
	report_path: Path | None = None,
) -> IngestResult:
	"""Validate rows, shorten product names and write the clean rows to the DB.

	:param raw_suppliers: Suppliers straight from the source (scraper or demo data).
	:type raw_suppliers: list[SupplierDict]
	:param raw_products: Products straight from the source.
	:type raw_products: list[ProductDict]
	:param db_name: Database name (without `.sqlite`), one per search.
	:type db_name: str
	:param report_path: Where to write the quality report JSON; `None` keeps
		`write_quality_report`'s default path.
	:type report_path: Path | None
	:return: Counts of kept rows and the quality issues found.
	:rtype: IngestResult
	:raises Exception: Whatever the database write raises; the caller decides what to show.
	"""
	suppliers, products, issues = run_quality_checks(raw_suppliers, raw_products)
	if report_path is not None:
		Path(report_path).parent.mkdir(parents=True, exist_ok=True)
		write_quality_report(issues, path=str(report_path))
	else:
		write_quality_report(issues)

	if not suppliers and not products:
		logger.warning("Everything was rejected by the quality agent, nothing to insert.")
		return IngestResult(0, 0, issues)

	if products:
		short_names = summarize_product_names([p["name"] for p in products])
		for product in products:
			product["short_name"] = short_names[product["name"]]

	engine = create_db_engine(db_name=db_name)
	try:
		save_all_changes(engine_db=engine, sql_model=SQLModel)
		add_suppliers_to_db(suppliers=suppliers, engine_db=engine)
		add_products_to_db(products=products, engine_db=engine)
	finally:
		# Close the pooled connections now: a background scrape ingests page
		# after page, and an open file handle stops the next search with the
		# same keywords from deleting the database (Windows refuses it).
		engine.dispose()
	return IngestResult(len(suppliers), len(products), issues)


def ingest_page(
	content: str,
	page_number: int,
	save_in: Path,
	db_name: str,
	report_path: Path | None = None,
) -> IngestResult:
	"""Save one scraped page to disk, parse it and ingest what it contains.

	:param content: Raw page content (HTML or search API JSON).
	:type content: str
	:param page_number: 1-based page number, used for the sub-folder name.
	:type page_number: int
	:param save_in: Folder holding the scraped pages of this search.
	:type save_in: Path
	:param db_name: Database name (without `.sqlite`).
	:type db_name: str
	:param report_path: Where to write the quality report JSON, or `None`.
	:type report_path: Path | None
	:return: Counts of kept rows and the quality issues found.
	:rtype: IngestResult
	"""
	folder = Path(save_in) / f"page_{page_number}"
	write_to_disk(str(folder), [content])
	parser = PageParser(targeted_folder=str(folder))
	return ingest_batch(
		parser.detected_suppliers(), parser.detected_products(), db_name, report_path
	)


def ensure_demo_db() -> Path:
	"""Create the shared example database once (thread-safe) and return its path.

	:return: Path of the example database file.
	:rtype: Path
	"""
	with _demo_lock:
		if not DEMO_DB.exists() or load_products_with_suppliers(DEMO_DB).empty:
			suppliers, products = generate_demo_data()
			ingest_batch(suppliers, products, db_name=DEMO_DB_NAME)
	return DEMO_DB
