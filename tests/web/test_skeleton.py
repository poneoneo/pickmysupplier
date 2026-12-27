def test_health(client):
	assert client.get("/health").json() == {"status": "ok"}


def test_session_cookie_is_httponly_lax(client):
	# The fixture already visited /help; start a new session to see Set-Cookie again.
	client.cookies.clear()
	r = client.get("/help")
	cookie = r.headers["set-cookie"]
	assert "pms_session=" in cookie
	assert "httponly" in cookie.lower()
	assert "samesite=lax" in cookie.lower()


def test_csrf_rejected_without_token(client):
	assert client.post("/_csrf-probe").status_code == 403


def test_csrf_rejected_with_wrong_token(client):
	assert client.post("/_csrf-probe", headers={"X-CSRF-Token": "nope"}).status_code == 403


def test_csrf_accepted_via_header_and_form(client):
	assert client.post("/_csrf-probe", headers={"X-CSRF-Token": client.csrf}).status_code == 200
	assert client.post("/_csrf-probe", data={"csrf_token": client.csrf}).status_code == 200


def test_csrf_token_is_per_session(client_a, client_b):
	assert client_a.csrf != client_b.csrf
	assert client_a.post("/_csrf-probe", headers={"X-CSRF-Token": client_b.csrf}).status_code == 403


def test_footer_and_lang(client):
	html = client.get("/help").text
	assert '<html lang="en">' in html
	assert "Portfolio project — not affiliated with any marketplace." in html


def test_nav_and_vendored_assets(client):
	html = client.get("/help").text
	assert 'href="/classic/explore"' in html
	assert 'href="/classic/scraper"' in html
	assert """hx-headers='{"X-CSRF-Token": "%s"}'""" % client.csrf in html
	assert client.get("/static/vendor/htmx-2.0.4.min.js").status_code == 200
	assert client.get("/static/vendor/echarts-5.6.0.min.js").status_code == 200
	assert client.get("/static/css/site.css").status_code == 200


def test_csrf_non_ascii_token_is_403_not_500(client):
	assert client.post("/_csrf-probe", headers={"X-CSRF-Token": "é".encode("utf-8")}).status_code == 403
	assert client.post("/_csrf-probe", data={"csrf_token": "tokén€"}).status_code == 403
