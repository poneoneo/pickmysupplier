"""Light-theme helpers for the ECharts options built by ``chart_builder``."""

import copy

LIGHT_SERIES_COLORS = ["#15296b", "#4a66b8", "#0d1836", "#485370"]
_TEXT_COLOR = "#0d1836"
_FONT = "Inter, sans-serif"
_MAP_RANGE = ["#d3dae8", "#15296b"]


def light_option(option: dict) -> dict:
	"""Return a deep copy of an ECharts option recolored for the light site theme.

	:param option: option built by ``chart_builder`` (dark palette)
	:type option: dict
	:return: recolored copy; the input is left untouched
	:rtype: dict
	"""
	out = copy.deepcopy(option)
	out["color"] = list(LIGHT_SERIES_COLORS)
	out["backgroundColor"] = "transparent"
	out.setdefault("textStyle", {}).update(color=_TEXT_COLOR, fontFamily=_FONT)
	for series in out.get("series") or []:
		if "color" in series.get("label", {}):
			series["label"]["color"] = _TEXT_COLOR
	visual_map = out.get("visualMap")
	if isinstance(visual_map, dict):
		visual_map.setdefault("inRange", {})["color"] = list(_MAP_RANGE)
		if "text" in visual_map:
			visual_map["text"] = ["High", "Low"]
	return out


def chart_context(
	option: dict, *, height: int = 420, map_name: str | None = None, compact: bool = False
) -> dict:
	"""Build the context of ``_chart.html``.

	:param option: option built by ``chart_builder``
	:type option: dict
	:param height: chart height in pixels
	:type height: int
	:param map_name: registered map name when the chart is a map
	:type map_name: str | None
	:param compact: drop the title, toolbox and zoom controls (for thumbnails)
	:type compact: bool
	:return: template context
	:rtype: dict
	"""
	light = light_option(option)
	if compact:
		for key in ("title", "toolbox", "dataZoom"):
			light.pop(key, None)
		light["grid"] = {"containLabel": True, "top": 12, "right": 12, "bottom": 8, "left": 8}
	return {"option": light, "height": height, "map_name": map_name}
