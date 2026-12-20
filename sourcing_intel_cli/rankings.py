"""Presentation helpers for product and supplier rankings."""

import pandas as pd

from .chart_builder import build_bar_option

_NAMES = {"short_name", "product_name", "supplier_name"}
_LABELS = {
	"ordered_or_sold": "Units ordered or sold",
	"min_price": "Minimum price (USD)",
	"max_price": "Maximum price (USD)",
	"minimum_to_order": "Minimum order quantity",
	"review_count": "Reviews",
	"product_score": "Product rating",
	"supplier_service_score": "Supplier service rating",
}


def with_ranking_metric(spec: dict, df: pd.DataFrame) -> dict:
	"""Preserve the measure when a ranking requests only names."""
	cols, metric = spec.get("columns"), spec.get("sort_by")
	if (
		isinstance(cols, list)
		and any(c in _NAMES for c in cols)
		and isinstance(metric, str)
		and metric in df.columns
		and metric not in cols
		and pd.api.types.is_numeric_dtype(df[metric])
		and not any(c in df and pd.api.types.is_numeric_dtype(df[c]) for c in cols)
	):
		return {**spec, "columns": [*cols, metric]}
	return spec


def ranking_chart(result: pd.DataFrame, metric: str | None) -> dict | None:
	"""Use horizontal bars for named rankings. Keep the original table intact."""
	if metric not in result or not pd.api.types.is_numeric_dtype(result[metric]):
		return None
	names = result.select_dtypes(exclude="number").columns
	if not len(names) or names[0] not in _NAMES or result.empty:
		return None
	name = names[0]
	label = _LABELS.get(metric, metric.replace("_", " ").capitalize())
	option = build_bar_option(result, name, metric, label, horizontal=True)
	if not option["yAxis"]["data"]:
		return None
	if option["xAxis"]["name"].endswith("(average)"):
		option["title"]["text"] = f"{label} (average)"
	option["xAxis"]["name"] = ""
	option["yAxis"].update(
		name="", inverse=True,
		axisLabel={"width": 125, "overflow": "truncate", "interval": 0},
	)
	option["grid"].update(left=4, right=56, top=64, bottom=36)
	option["series"][0].update(
		barMaxWidth=22, label={"show": True, "position": "right", "color": "#cbd5e1"}
	)
	option["tooltip"] = {"trigger": "axis", "renderMode": "richText"}
	option["toolbox"].update(top=24)
	option["dataZoom"] = []
	if len(option["yAxis"]["data"]) > 10:
		option["dataZoom"] = [
			{"type": "slider", "yAxisIndex": 0, "startValue": 0, "endValue": 9, "width": 10}
		]
		option["grid"]["right"] = 82
	return option
