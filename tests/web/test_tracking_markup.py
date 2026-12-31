"""The measurement script is included and the instrumented elements match ``FEATURES``."""

import re

import pytest

from web.analytics.events import FEATURES, SERVER_STEPS
from web.rendering import BASE_DIR

TEMPLATES = BASE_DIR / "templates"
SCRIPT = (BASE_DIR / "static" / "js" / "track.js").read_text(encoding="utf-8")

CLIENT_STEPS = {
	(feature, step)
	for feature, steps in FEATURES.items()
	for step in steps
	if (feature, step) not in SERVER_STEPS
}


def _template_text() -> str:
	return "\n".join(p.read_text(encoding="utf-8") for p in sorted(TEMPLATES.glob("*.html")))


def _used_pairs() -> set[tuple[str, str]]:
	"""Every (feature, step) pair written in the templates, clicked or shown."""
	text = _template_text()
	pairs: set[tuple[str, str]] = set()
	for tag in re.findall(r"<[^<>]*\bdata-feature=[^<>]*>", text):
		feature = re.search(r'data-feature="([^"]+)"', tag)
		step = re.search(r'data-step="([^"]+)"', tag)
		assert feature and step, tag
		pairs.add((feature.group(1), step.group(1)))
	for value in re.findall(r'data-feature-shown="([^"]+)"', text):
		for token in re.sub(r"\{%.*?%\}", " ", value).split():
			feature, _, step = token.partition(":")
			pairs.add((feature, step))
	return pairs


@pytest.mark.parametrize("path", ["/", "/explore?dataset=example", "/search", "/help"])
def test_pages_include_the_script(client, path) -> None:
	assert "js/track.js?v=" in client.get(path).text


def test_every_used_pair_is_a_valid_client_step() -> None:
	assert _used_pairs() <= CLIENT_STEPS


def test_every_client_step_is_instrumented() -> None:
	assert CLIENT_STEPS <= _used_pairs()


def test_explore_page_carries_its_features(client) -> None:
	html = client.get("/explore?dataset=example").text
	assert 'data-feature="csv_export"' in html
	assert 'data-feature="nl_question"' in html
	assert "best_picks:shown" in html


def test_help_has_the_privacy_paragraph(client) -> None:
	html = client.get("/help").text
	assert "90 days" in html
	assert "never sells or shares" in html
	# The page no longer promises that DNT / GPC stop the measurement: everyone is measured.
	assert "Do Not Track" not in html
	assert "Global Privacy Control" not in html


def test_help_offers_the_dont_count_switch(client) -> None:
	html = client.get("/help").text
	assert "data-no-track-wrap hidden" in html
	assert "Don't count my visits" in html
	assert re.search(r'src="/static/js/count_switch\.js\?v=[0-9a-f]{10}"', html)


def test_script_contract() -> None:
	for needle in ("X-Visit-Id", "pms_no_track", "sendBeacon"):
		assert needle in SCRIPT, needle
	assert "doNotTrack" not in SCRIPT and "globalPrivacyControl" not in SCRIPT


def test_script_stores_nothing_but_the_visit_keys() -> None:
	assert "document.cookie" not in SCRIPT
	assert "localStorage.setItem" not in SCRIPT
	assert "localStorage.removeItem" not in SCRIPT
	assert "localStorage.getItem('pms_no_track')" in SCRIPT
	assert set(re.findall(r"writeStore\('([a-z_]+)'", SCRIPT)) == {"pms_visit", "pms_started"}
	assert "sessionStorage.setItem(key" in SCRIPT
	assert not re.search(r"sessionStorage\.setItem\('", SCRIPT)


def test_cards_shown_only_in_partial_filter_responses(client) -> None:
	full = client.get("/explore?dataset=example").text
	assert "explore_filters:cards_shown" not in full
	assert "best_picks:shown" in full
	partial = client.get("/explore?dataset=example&quantity=1", headers={"HX-Request": "true"}).text
	assert "explore_filters:cards_shown" in partial


def test_dataset_select_is_not_a_filter_step(client) -> None:
	html = client.get("/explore?dataset=example").text
	select = re.search(r"<select name=\"dataset\"[^>]*>", html).group(0)
	assert "data-step" not in select
	assert "data-feature" not in select
	form = re.search(r"<form class=\"explore-form\"[^>]*>", html).group(0)
	assert "data-step" not in form
	assert html.count('data-step="changed"') == 2


def test_admin_pages_can_skip_the_script() -> None:
	assert "{% if not no_tracking %}" in (TEMPLATES / "base.html").read_text(encoding="utf-8")
