import pandas as pd

from sourcing_intel_cli.nl_search import apply_query_spec
from sourcing_intel_cli.rankings import ranking_chart, with_ranking_metric


def test_sales_ranking_includes_values_and_orders_bars_top_down():
	df = pd.DataFrame({"short_name": ["A", "B", "C"], "ordered_or_sold": [2, 9, 6]})
	spec = {"columns": ["short_name"], "sort_by": "ordered_or_sold", "ascending": False, "limit": 2}
	result = apply_query_spec(df, with_ranking_metric(spec, df))
	assert spec["columns"] == ["short_name"]
	assert result["ordered_or_sold"].tolist() == [9, 6]
	option = ranking_chart(result, "ordered_or_sold")
	assert option["yAxis"]["inverse"]
	assert option["yAxis"]["data"] == ["B", "C"]
	assert option["series"][0]["data"] == [9, 6]
	assert option["title"]["text"] == "Units ordered or sold"


def test_country_groups_and_unavailable_metrics_keep_standard_chart():
	df = pd.DataFrame({"country_name": ["Canada"], "min_price": [5]})
	assert ranking_chart(df, "min_price") is None
	assert ranking_chart(df, None) is None
	spec = {"columns": ["country_name"], "sort_by": "min_price"}
	assert with_ranking_metric(spec, df) == spec


def test_long_supplier_ranking_can_scroll():
	df = pd.DataFrame({"supplier_name": [str(i) for i in range(12)], "review_count": range(12)})
	option = ranking_chart(df, "review_count")
	assert option["dataZoom"][0]["endValue"] == 9
