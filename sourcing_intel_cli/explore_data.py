"""Read-only data access for the explore views, with no Streamlit dependency."""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from functools import lru_cache
from pathlib import Path

import pandas as pd


def load_products_with_suppliers(db_path: Path) -> pd.DataFrame:
	"""Read products joined with suppliers from the given SQLite DB.

	Read-only: a plain SELECT via pandas, never a write path. Rows come back
	in insertion order (`ORDER BY Product.id`), which progressive scraping
	relies on to tell which rows are new.

	:param db_path: Path to the database file to read from (one per search).
	:type db_path: Path
	:return: One row per product, joined to its supplier. Empty DataFrame if
		the database file doesn't exist.
	:rtype: pd.DataFrame
	"""
	if not db_path.exists():
		return pd.DataFrame()

	query = """
      SELECT Product.name as product_name,
      Product.short_name as short_name,
      Product.min_price as min_price,
      Product.max_price as max_price,
      Product.minimum_to_order as minimum_to_order,
      Product.product_score as product_score,
      Product.review_count as review_count,
      Product.review_score as review_score,
      Product.trade_product as trade_product,
      Product.alibaba_guranteed as alibaba_guranteed,
      Product.certifications as certifications,
      Product.ordered_or_sold as ordered_or_sold,
      Product.shipping_time_score as shipping_time_score,
      Product.is_full_promotion as is_full_promotion,
      Product.is_customizable as is_customizable,
      Product.is_instant_order as is_instant_order,
      Supplier.name as supplier_name,
      Supplier.country_name as country_name,
      Supplier.sopi_level as sopi_level,
      Supplier.years_as_gold_supplier as years_as_gold_supplier,
      Supplier.supplier_service_score as supplier_service_score,
      Supplier.verification_mode as verification_mode
      FROM Product
      JOIN Supplier ON Product.supplier_id = Supplier.id
      ORDER BY Product.id"""
	# closing(), not the connection's own context manager: that one only
	# commits, and the open file would stop a re-run of the same search from
	# replacing this database on Windows.
	with closing(sqlite3.connect(db_path)) as con:
		return pd.read_sql_query(query, con)


@lru_cache(maxsize=1)
def load_world_geojson() -> dict:
	"""Load the world map GeoJSON used by the "map" chart type, once per process.

	Resolved relative to this file, never the working directory.

	:return: The parsed GeoJSON `FeatureCollection`.
	:rtype: dict
	"""
	path = Path(__file__).parent / "world_map.json"
	with open(path, encoding="utf-8") as f:
		return json.load(f)
