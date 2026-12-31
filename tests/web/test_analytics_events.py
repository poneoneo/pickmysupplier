import json

import pytest

from web.analytics import events
from web.analytics.events import MAX_BEAT_MS, is_bot, parse_beacon

VID = "a" * 32


def _raw(events_list, v=VID) -> bytes:
	return json.dumps({"v": v, "e": events_list}).encode()


def test_valid_batch_is_normalised():
	raw = _raw(
		[
			{"t": "start", "path": "/", "ref": "google", "dev": "mobile"},
			{"t": "view", "path": "/explore"},
			{"t": "beat", "path": "/explore", "ms": 15000},
			{"t": "step", "f": "best_picks", "s": "opened"},
		]
	)
	beacon = parse_beacon(raw)
	assert beacon is not None
	assert beacon.visit_id == VID
	assert beacon.events[0] == {"t": "start", "path": "/", "ref": "google", "dev": "mobile"}
	assert beacon.events[3] == {"t": "step", "f": "best_picks", "s": "opened"}


@pytest.mark.parametrize("vid", ["z" * 32, "a" * 31, "A" * 32, "", 5, None])
def test_bad_visit_id(vid):
	assert parse_beacon(_raw([{"t": "view", "path": "/"}], v=vid)) is None


@pytest.mark.parametrize(
	"event",
	[
		{"t": "view", "path": "/admin"},
		{"t": "view", "path": "/explore?x=1"},
		{"t": "view", "path": "/", "extra": 1},
		{"t": "view"},
		{"t": "nope", "path": "/"},
		{"t": "start", "path": "/", "ref": "bing", "dev": "mobile"},
		{"t": "start", "path": "/", "ref": "google", "dev": "tv"},
		{"t": "step", "f": "bogus", "s": "opened"},
		{"t": "step", "f": "search", "s": "bogus"},
		{"t": "step", "f": "search", "s": "done"},
		{"t": "step", "f": "nl_question", "s": "answered"},
		{"t": "step", "f": "key", "s": "refused"},
		{"t": "beat", "path": "/", "ms": -1},
		{"t": "beat", "path": "/", "ms": 1.5},
		{"t": "beat", "path": "/", "ms": True},
		{"t": "beat", "path": "/", "ms": "5"},
		{"t": "beat", "path": "/"},
		"view",
		None,
	],
)
def test_invalid_event_rejects_whole_batch(event):
	good = {"t": "view", "path": "/"}
	assert parse_beacon(_raw([good, event])) is None


def test_ms_clamped():
	beacon = parse_beacon(_raw([{"t": "beat", "path": "/", "ms": 999999}]))
	assert beacon.events[0]["ms"] == MAX_BEAT_MS == 20000
	assert parse_beacon(_raw([{"t": "beat", "path": "/", "ms": 0}])).events[0]["ms"] == 0


def test_event_count_limit():
	one = {"t": "view", "path": "/"}
	assert parse_beacon(_raw([one] * 20)) is not None
	assert parse_beacon(_raw([one] * 21)) is None
	assert parse_beacon(_raw([])) is None


def test_start_must_be_first_and_unique():
	start = {"t": "start", "path": "/", "ref": "direct", "dev": "desktop"}
	view = {"t": "view", "path": "/"}
	assert parse_beacon(_raw([start, view])) is not None
	assert parse_beacon(_raw([view, start])) is None
	assert parse_beacon(_raw([start, start])) is None


def test_body_too_large():
	body = _raw([{"t": "view", "path": "/"}]) + b" " * events.MAX_BODY
	assert parse_beacon(body) is None


@pytest.mark.parametrize(
	"raw",
	[
		b"\xff\xfe",
		b"not json",
		b"[]",
		b'"x"',
		b"null",
		b'{"v": "%s", "e": "x"}' % VID.encode(),
		b'{"v": "%s", "e": [{"t":"beat","path":"/","ms":NaN}]}' % VID.encode(),
		b'{"v": "%s", "e": [{"t":"beat","path":"/","ms":Infinity}]}' % VID.encode(),
		b'{"v": "%s", "e": [], "x": 1}' % VID.encode(),
		b"",
	],
)
def test_malformed_never_raises(raw):
	assert parse_beacon(raw) is None


def test_every_feature_step_pairs_are_consistent():
	for feature, step in events.SERVER_STEPS:
		assert step in events.FEATURES[feature]
	for feature, step in events.SUCCESS_STEP.items():
		assert step in events.FEATURES[feature]


def test_is_bot():
	assert is_bot("Googlebot/2.1") is True
	assert is_bot("curl/8.0") is True
	assert is_bot("HeadlessChrome/120") is True
	assert is_bot("python-requests/2.31") is True
	assert is_bot(None) is True
	assert is_bot("") is True
	assert is_bot("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/140.0 Safari/537.36") is False


@pytest.mark.parametrize(
	"user_agent",
	[
		"Mozilla/5.0 (Linux; Android 10; CUBOT X30) AppleWebKit/537.36 Chrome/120.0 Mobile Safari/537.36",
		"Mozilla/5.0 (Linux; Android 12; CUBOT_KINGKONG_7) AppleWebKit/537.36 Chrome/120.0 Mobile Safari/537.36",
		"Mozilla/5.0 (Linux; Android 13; Cubot Note 30) AppleWebKit/537.36 Chrome/120.0 Mobile Safari/537.36",
	],
)
def test_cubot_phones_are_not_bots(user_agent):
	assert is_bot(user_agent) is False


@pytest.mark.parametrize(
	"user_agent",
	[
		"Mozilla/5.0 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)",
		"Mozilla/5.0 (compatible; bingbot/2.0; +http://www.bing.com/bingbot.htm)",
		"SomeBot/1.0",
		"Mozilla/5.0 (compatible; PetalBot; +https://webmaster.petalsearch.com/site/petalbot)",
		"a bot",
	],
)
def test_named_bots_are_bots(user_agent):
	assert is_bot(user_agent) is True


def test_home_demo_steps():
	assert parse_beacon(_raw([{"t": "step", "f": "home_demo", "s": s} for s in ("shown", "changed")])) is not None
	assert parse_beacon(_raw([{"t": "step", "f": "home_demo", "s": "played"}])) is None
