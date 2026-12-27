"""Tests for the Streamlit-free read helpers."""

from sourcing_intel_cli.explore_data import load_products_with_suppliers, load_world_geojson


def test_missing_db_gives_empty_frame(tmp_path):
	assert load_products_with_suppliers(tmp_path / "nope.sqlite").empty


def test_world_geojson_loads_independently_of_cwd(tmp_path, monkeypatch):
	monkeypatch.chdir(tmp_path)
	geo = load_world_geojson()
	assert geo["type"] == "FeatureCollection"
	assert geo["features"]
