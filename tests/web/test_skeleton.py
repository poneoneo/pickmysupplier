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
	assert "Portfolio project, not affiliated with any marketplace." in html
	assert "Example offers are made up. Live searches show real ones." in html


def _header(html: str) -> str:
	return html.split("<header", 1)[1].split("</header>", 1)[0]


def test_header_has_the_logo_and_a_search_button(client):
	header = _header(client.get("/help").text)
	assert "<svg" in header and "PickMySupplier" in header
	assert 'href="/search"' in header and "Start a search" in header
	assert 'hx-get="/credits"' in header


def test_search_page_does_not_link_to_itself_as_a_button(client):
	assert "Start a search" not in _header(client.get("/search").text)


def test_favicon_and_fonts(client):
	html = client.get("/help").text
	assert 'rel="icon"' in html and "favicon.svg?v=" in html
	assert "family=Archivo" in html and "family=Inter" in html and "Plex" not in html
	assert client.get("/static/favicon.svg").status_code == 200


def test_every_mark_has_a_symbol():
	from web.rendering import templates

	marks = templates.env.get_template("_marks.html").module
	symbols = str(marks.mark_symbols())
	for kind in ("best", "pick", "open", "closed"):
		assert f'id="mark-{kind}"' in symbols
		assert f'href="#mark-{kind}"' in str(marks.mark(kind))


def test_nav_and_vendored_assets(client):
	html = client.get("/help").text
	assert 'href="/explore"' in html
	assert 'href="/search"' in html
	assert """hx-headers='{"X-CSRF-Token": "%s"}'""" % client.csrf in html
	assert client.get("/static/vendor/htmx-2.0.4.min.js").status_code == 200
	assert client.get("/static/vendor/echarts-5.6.0.min.js").status_code == 200
	assert client.get("/static/css/site.css").status_code == 200


def test_csrf_non_ascii_token_is_403_not_500(client):
	assert client.post("/_csrf-probe", headers={"X-CSRF-Token": "é".encode("utf-8")}).status_code == 403
	assert client.post("/_csrf-probe", data={"csrf_token": "tokén€"}).status_code == 403


def test_key_form_can_be_closed(client):
	form = client.get("/key").text
	assert ">Close</button>" in form and "replaceChildren()" in form


def test_search_page_key_form_is_not_filtered_out(client):
	"""htmx children inherit hx-select, which would drop the key form opened in the callout."""
	html = client.get("/search").text
	tag = html.split('<div id="search-submit"', 1)[1].split(">", 1)[0]
	assert 'hx-select="#search-submit"' in tag and 'hx-disinherit="hx-select"' in tag


def test_two_open_key_forms_do_not_share_an_id(client):
	for slot in ("key-form-slot", "search-key-slot"):
		form = client.get(f"/key?slot={slot}").text
		assert f'for="api_key-{slot}"' in form and f'id="api_key-{slot}"' in form
