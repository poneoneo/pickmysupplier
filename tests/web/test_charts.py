from web.charts import LIGHT_SERIES_COLORS, chart_context, light_option


def test_light_option_recolors_without_mutating():
	opt = {"color": ["#5b8ff9"], "series": [{"type": "bar"}]}
	out = light_option(opt)
	assert out["color"][0] == "#15296b" and opt["color"] == ["#5b8ff9"]
	assert out["textStyle"]["color"] == "#0d1836"
	assert "textStyle" not in opt


def test_light_option_recolors_map_scale():
	out = light_option({"visualMap": {"inRange": {"color": ["#151822", "#5b8ff9"]}}})
	assert out["visualMap"]["inRange"]["color"] == ["#d3dae8", "#15296b"]


def test_chart_context_shape():
	ctx = chart_context({"series": []}, height=300, map_name="world")
	assert ctx["height"] == 300 and ctx["map_name"] == "world"
	assert ctx["option"]["color"] == LIGHT_SERIES_COLORS


def test_compact_chart_context_strips_chrome_without_mutating():
	opt = {
		"title": {"text": "t", "subtext": "s"},
		"toolbox": {"feature": {}},
		"dataZoom": [{"type": "inside"}],
		"grid": {"containLabel": True},
		"series": [],
	}
	ctx = chart_context(opt, compact=True)
	for key in ("title", "toolbox", "dataZoom"):
		assert key not in ctx["option"]
		assert key in opt
	assert opt["grid"] == {"containLabel": True}
	assert "title" in chart_context(opt)["option"]


def test_light_option_uses_the_site_font():
	assert light_option({})["textStyle"]["fontFamily"].startswith("Inter")


def test_value_labels_are_readable_on_a_light_background():
	opt = {"series": [{"type": "bar", "label": {"show": True, "color": "#cbd5e1"}}, {"type": "line"}]}
	out = light_option(opt)
	assert out["series"][0]["label"] == {"show": True, "color": "#0d1836"}
	assert "label" not in out["series"][1] and opt["series"][0]["label"]["color"] == "#cbd5e1"
