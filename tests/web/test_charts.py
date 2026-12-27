from web.charts import LIGHT_SERIES_COLORS, chart_context, light_option


def test_light_option_recolors_without_mutating():
	opt = {"color": ["#5b8ff9"], "series": [{"type": "bar"}]}
	out = light_option(opt)
	assert out["color"][0] == "#0f766e" and opt["color"] == ["#5b8ff9"]
	assert out["textStyle"]["color"] == "#0f172a"
	assert "textStyle" not in opt


def test_light_option_recolors_map_scale():
	out = light_option({"visualMap": {"inRange": {"color": ["#151822", "#5b8ff9"]}}})
	assert out["visualMap"]["inRange"]["color"] == ["#e2e8f0", "#0f766e"]


def test_chart_context_shape():
	ctx = chart_context({"series": []}, height=300, map_name="world")
	assert ctx["height"] == 300 and ctx["map_name"] == "world"
	assert ctx["option"]["color"] == LIGHT_SERIES_COLORS
