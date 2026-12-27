from pathlib import Path

import pytest
from fastapi import Request

from sourcing_intel_cli.proxies_providers import ScrapingBeeKeyError
from sourcing_intel_cli.scrapingbee_usage import CreditBalance
from web.keys import KeyStore


@pytest.fixture
def fake_balance_590(monkeypatch):
	"""The credits route sees a 590 / 1,000 balance; the network is never touched."""
	monkeypatch.setattr(
		"web.routes.credits.fetch_credit_balance",
		lambda key: CreditBalance(max_credits=1000, used_credits=410),
	)


def _raising(exc: Exception):
	def fetch(key):
		raise exc

	return fetch


def test_key_is_stripped_and_masked():
	ks = KeyStore()
	ks.set("s", "  ABCD1234XYZ9\n")
	assert ks.get("s") == "ABCD1234XYZ9" and ks.masked("s") == "•••• XYZ9"


def test_empty_key_refused():
	with pytest.raises(ValueError):
		KeyStore().set("s", " \n ")


def test_clear_and_unknown_session():
	ks = KeyStore()
	ks.set("s", "ABCD1234")
	ks.clear("s")
	assert ks.get("s") is None and ks.masked("s") is None and ks.masked("other") is None


def test_entries_expire_after_48h_without_use():
	now = [1000.0]
	ks = KeyStore(clock=lambda: now[0])
	ks.set("s", "ABCD1234")
	now[0] += 47 * 3600
	assert ks.get("s") == "ABCD1234"  # use refreshes the timer
	now[0] += 47 * 3600
	assert ks.get("s") == "ABCD1234"
	now[0] += 49 * 3600
	assert ks.get("s") is None and ks.masked("s") is None


def test_store_is_bounded_evicting_oldest():
	ks = KeyStore(max_entries=3)
	for i in range(5):
		ks.set(f"s{i}", f"KEYKEY{i}")
	assert ks.get("s0") is None and ks.get("s1") is None
	assert ks.get("s4") == "KEYKEY4"


def test_pill_without_key(client):
	assert "Add my key" in client.get("/credits").text


def test_pill_shows_remaining(client, fake_balance_590):
	response = client.post("/key", data={"api_key": "KEY123456", "csrf_token": client.csrf})
	assert response.headers["HX-Trigger"] == "credits-changed"
	text = client.get("/credits").text
	assert "590" in text and "1,000" in text


def test_post_key_requires_csrf(client):
	assert client.post("/key", data={"api_key": "KEY123456"}).status_code == 403
	assert client.post("/key/clear").status_code == 403


def test_blank_key_rejected_with_swappable_response(client):
	response = client.post("/key", data={"api_key": "  ", "csrf_token": client.csrf})
	assert response.status_code == 200
	assert response.headers["HX-Retarget"] == "#key-form-slot" and response.headers["HX-Reswap"] == "innerHTML"
	assert "Paste your ScrapingBee key first." in response.text
	assert "Add my key" in client.get("/credits").text


@pytest.mark.parametrize(
	("get_url", "slot"),
	[("/key", "key-form-slot"), ("/key?slot=search-key-slot", "search-key-slot")],
	ids=["nav", "search-page"],
)
def test_blank_key_error_goes_back_to_the_slot_the_form_was_opened_in(client, get_url, slot):
	form = client.get(get_url).text
	assert f'name="slot" value="{slot}"' in form
	response = client.post("/key", data={"api_key": " ", "slot": slot, "csrf_token": client.csrf})
	assert response.headers["HX-Retarget"] == f"#{slot}"
	# The re-rendered form keeps aiming at the same slot.
	assert f'name="slot" value="{slot}"' in response.text


@pytest.mark.parametrize("slot", ["credits-pill", "job-area", "#x", "a" * 200, ""])
def test_unknown_key_form_slot_falls_back_to_the_nav_slot(client, slot):
	assert 'name="slot" value="key-form-slot"' in client.get("/key", params={"slot": slot}).text
	response = client.post("/key", data={"api_key": " ", "slot": slot, "csrf_token": client.csrf})
	assert response.headers["HX-Retarget"] == "#key-form-slot"


def test_search_page_opens_the_key_form_for_its_own_slot(client):
	assert 'hx-get="/key?slot=search-key-slot"' in client.get("/search").text


def test_clear_key(client, fake_balance_590):
	client.post("/key", data={"api_key": "KEY123456", "csrf_token": client.csrf})
	response = client.post("/key/clear", data={"csrf_token": client.csrf})
	assert response.headers["HX-Trigger"] == "credits-changed"
	assert "Add my key" in client.get("/credits").text


def test_key_form_shows_mask_not_key(client, fake_balance_590):
	client.post("/key", data={"api_key": "SECRETKEY987", "csrf_token": client.csrf})
	text = client.get("/key").text
	assert "•••• Y987" in text and "SECRETKEY987" not in text


def _assert_reason_visible(html: str) -> None:
	"""The reason is real text in the pill, and no CSS rule hides its class."""
	import re

	assert re.search(r'<span class="credits-reason">[^<]{20,}</span>', html)
	css = (Path(__file__).resolve().parents[2] / "web" / "static" / "css" / "site.css").read_text(encoding="utf8")
	rule = re.search(r"\.credits-reason\s*\{([^}]*)\}", css).group(1)
	assert "display: none" not in rule and "visibility: hidden" not in rule


def test_quota_message(client, monkeypatch):
	monkeypatch.setattr(
		"web.routes.credits.fetch_credit_balance", _raising(ScrapingBeeKeyError("x", reason="quota"))
	)
	client.post("/key", data={"api_key": "KEY123456", "csrf_token": client.csrf})
	text = client.get("/credits").text
	assert "Key not working" in text and "no credits left" in text
	_assert_reason_visible(text)


def test_invalid_message(client, monkeypatch):
	monkeypatch.setattr(
		"web.routes.credits.fetch_credit_balance", _raising(ScrapingBeeKeyError("x", reason="invalid"))
	)
	client.post("/key", data={"api_key": "KEY123456", "csrf_token": client.csrf})
	text = client.get("/credits").text
	assert "Key not working" in text and "refused" in text
	_assert_reason_visible(text)


def test_unreachable_message(client, monkeypatch):
	monkeypatch.setattr("web.routes.credits.fetch_credit_balance", _raising(RuntimeError("Could not reach ScrapingBee")))
	client.post("/key", data={"api_key": "KEY123456", "csrf_token": client.csrf})
	assert "Credits unavailable" in client.get("/credits").text


def test_key_never_echoed_in_any_page(client, fake_balance_590):
	client.post("/key", data={"api_key": "SECRETKEY987", "csrf_token": client.csrf})
	for path in ("/", "/help", "/explore?dataset=example", "/credits", "/key", "/search"):
		assert "SECRETKEY987" not in client.get(path).text


def test_session_holds_only_the_sid(app, client, fake_balance_590):
	import base64
	import json

	@app.get("/_session-probe")
	def _probe(request: Request) -> dict:
		return {"keys": sorted(request.session.keys())}

	client.post("/key", data={"api_key": "SECRETKEY987", "csrf_token": client.csrf})
	assert client.get("/_session-probe").json() == {"keys": ["sid"]}
	cookie = client.cookies.get("pms_session")
	payload = json.loads(base64.b64decode(cookie.split(".")[0] + "=="))
	assert set(payload) == {"sid"}


def test_key_not_written_to_disk(client, tmp_path, fake_balance_590):
	client.post("/key", data={"api_key": "SECRETKEY987", "csrf_token": client.csrf})
	client.get("/credits")
	assert not any(
		"SECRETKEY987" in p.read_text(errors="ignore") for p in Path(tmp_path).rglob("*") if p.is_file()
	)


def test_sessions_do_not_share_keys(client_a, client_b, fake_balance_590):
	client_a.post("/key", data={"api_key": "AAAA1111", "csrf_token": client_a.csrf})
	assert "Add my key" in client_b.get("/credits").text


def test_nav_has_lazy_credits_pill(client):
	text = client.get("/help").text
	assert 'hx-get="/credits"' in text and "credits-changed from:body" in text


def test_mask_hides_short_keys_entirely():
	ks = KeyStore()
	ks.set("s", "12345678")
	assert ks.masked("s") == "••••"
	ks.set("s", "123456789")
	assert ks.masked("s") == "•••• 6789"


def test_key_form_posts_without_htmx(client):
	text = client.get("/key").text
	assert 'method="post"' in text and 'action="/key"' in text and client.csrf in text


def test_save_key_does_not_call_scrapingbee(client, monkeypatch):
	calls = []
	monkeypatch.setattr("web.routes.credits.fetch_credit_balance", lambda key: calls.append(1))
	response = client.post("/key", data={"api_key": "KEY123456", "csrf_token": client.csrf})
	assert calls == [] and "Checking" in response.text
	assert response.headers["HX-Trigger"] == "credits-changed"


def test_credits_rate_limited_per_ip(client, monkeypatch, fake_balance_590):
	from web.rate_limit import SlidingWindowLimiter
	from web.routes import credits

	monkeypatch.setattr(credits, "credits_limiter", SlidingWindowLimiter(limit=2, window_seconds=3600))
	client.post("/key", data={"api_key": "KEY123456", "csrf_token": client.csrf})
	assert "590" in client.get("/credits").text
	assert "590" in client.get("/credits").text
	response = client.get("/credits")
	assert response.status_code == 200 and "Credits unavailable" in response.text
