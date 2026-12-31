"""La démo de l'accueil dans un vrai navigateur. Ignoré si Chromium n'est pas installé (CI)."""

import re
import socket
import threading
import time

import pytest
import uvicorn
from playwright.sync_api import Browser, Error, Page, sync_playwright

from web.main import create_app

SMALL_TEXTS = """(minimum) => {
	const small = [];
	const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
	while (walker.nextNode()) {
		const text = walker.currentNode.data.trim(), node = walker.currentNode.parentElement;
		if (!text || node.closest('script, style, svg, .brand, .visually-hidden') || !node.checkVisibility()) continue;
		const size = parseFloat(getComputedStyle(node).fontSize);
		if (size < minimum) small.push(`${size} px: ${text}`);
	}
	return small;
}"""


@pytest.fixture(scope="module")
def browser():
	with sync_playwright() as p:
		try:
			chromium = p.chromium.launch()
		except Error as error:
			if "Executable doesn't exist" not in str(error):
				raise
			pytest.skip("Chromium is not installed")
		yield chromium
		chromium.close()


@pytest.fixture(scope="module")
def site(browser, tmp_path_factory):
	"""Site lancé par Uvicorn dans un fil, sur un port libre ; donne son adresse."""
	with pytest.MonkeyPatch.context() as patch:
		patch.chdir(tmp_path_factory.mktemp("site"))
		patch.setattr("sourcing_intel_cli.ingest.summarize_product_names", lambda names: {n: n for n in names})
		with socket.socket() as probe:
			probe.bind(("127.0.0.1", 0))
			port = probe.getsockname()[1]
		server = uvicorn.Server(uvicorn.Config(create_app(secret_key="test"), port=port, log_level="critical"))
		thread = threading.Thread(target=server.run, daemon=True)
		thread.start()
		deadline = time.time() + 20
		while not server.started and time.time() < deadline:
			time.sleep(0.05)
		assert server.started
		yield f"http://127.0.0.1:{port}/"
		server.should_exit = True
		thread.join(timeout=10)


def open_home(browser: Browser, site: str, **context: object) -> Page:
	"""Ouvre l'accueil sans dépendre du réseau (polices bloquées).

	:param browser: navigateur
	:type browser: Browser
	:param site: adresse du site
	:type site: str
	:param context: options du contexte Playwright
	:type context: object
	:return: page chargée ; ses erreurs de console sont dans ``page.problems``
	:rtype: Page
	"""
	page = browser.new_context(**context).new_page()
	page.route(re.compile("fonts\\.(googleapis|gstatic)\\.com"), lambda route: route.fulfill(body="", content_type="text/css"))
	page.set_default_timeout(5000)
	page.problems = []
	page.on("pageerror", lambda error: page.problems.append(str(error)))
	page.on("console", lambda message: message.type == "error" and page.problems.append(message.text))
	page.goto(site)
	return page


@pytest.fixture
def page(browser, site):
	page = open_home(browser, site)
	yield page
	page.context.close()


def set_quantity(page: Page, quantity: int) -> None:
	page.eval_on_selector(
		"#q",
		"(q, n) => { q.value = n; q.dispatchEvent(new Event('input', {bubbles: true})); }",
		quantity,
	)


@pytest.mark.parametrize("quantity, offers, amount", [
	(1, "3 of 8", "No saving yet"), (10, "4 of 8", "$17"), (20, "6 of 8", "$953"),
	(50, "7 of 8", "$6,052"), (100, "8 of 8", "$6,198"),
])
def test_slider_matches_the_python_rules(page, quantity, offers, amount):
	set_quantity(page, quantity)
	assert offers in page.inner_text("#fit")
	assert page.inner_text("#pick-saving .v") == amount


def test_script_draws_exactly_what_the_server_drew(page):
	"""Same markup at 20 units, whether it comes from the server or from the script."""
	parts = "() => ['#fit', '#pick-saving', '#pick-cheapest', '#pick-rated', '#rows', '.band', '.plot']" \
		".map(s => document.querySelector(s).outerHTML.replace(/\\s+/g, ' ').replace(/> | </g, m => m.trim()))"
	page.route(re.compile("home\\.js"), lambda route: route.fulfill(body="", content_type="text/javascript"))
	page.reload()
	assert not page.is_visible("#q")
	served = page.evaluate(parts)
	page.unroute(re.compile("home\\.js"))
	page.reload()
	set_quantity(page, 120)
	set_quantity(page, 20)
	assert page.evaluate(parts) == served


def test_everything_follows_the_quantity(page):
	set_quantity(page, 100)
	assert page.inner_text("#fit") == "8 of 8 offers accept this order. Every supplier is open to you."
	assert page.inner_text("#pick-saving .why") == "Supplier 04 at $72.01 each. The middle price is $133.99."
	assert page.inner_text("#pick-cheapest b") == "Supplier 06"
	assert page.get_attribute(".tile[data-offer='1'] use", "href") == "#mark-best"
	assert page.get_attribute("circle[data-offer='1']", "class") == "best"
	assert page.text_content("tr[data-offer='1'] .meaning") == "Your best buy"
	assert page.eval_on_selector_all("#rows tr", "rows => rows.map(r => +r.dataset.offer)") == list(range(8))
	set_quantity(page, 1)
	assert page.inner_text("#qv") == "1 unit" and page.get_attribute("#q", "aria-valuetext") == "1 unit"
	assert page.inner_text("#pick-saving small") == "At 1 unit"
	assert page.inner_text("#pick-saving .why") == "More offers open from 10 units."
	assert page.eval_on_selector_all("#rows tr", "rows => rows.map(r => +r.dataset.offer)") == [0, 5, 6, 1, 2, 3, 4, 7]


def test_restored_quantity_is_rendered(page):
	page.add_init_script("document.addEventListener('DOMContentLoaded', () => { document.querySelector('#q').value = 100 })")
	page.reload()
	assert "8 of 8" in page.inner_text("#fit") and page.inner_text("#qv") == "100 units"


def test_tick_and_keyboard(page):
	page.click(".tick[data-quantity='50']")
	assert page.inner_text("#qv") == "50 units"
	page.focus("#q")
	page.keyboard.press("ArrowRight")
	assert page.inner_text("#qv") == "51 units"


def test_sentence_is_announced_on_release_only(page):
	set_quantity(page, 50)
	assert page.text_content("#fit-live") == ""
	page.dispatch_event("#q", "change")
	assert page.text_content("#fit-live") == page.inner_text("#fit")


def test_red_wins_when_the_best_buy_is_also_the_cheapest(page):
	set_quantity(page, 50)
	assert page.get_attribute("tr[data-offer='0'] use", "href") == "#mark-best"


def test_nothing_moves_on_its_own(page):
	assert page.evaluate("document.getAnimations().length") == 0


def test_rows_slide_after_a_gesture(page):
	page.click(".tick[data-quantity='100']")
	assert page.evaluate("[...document.querySelectorAll('#rows tr')].some(r => r.getAnimations().length)")


def test_reduced_motion_moves_nothing(browser, site):
	page = open_home(browser, site, reduced_motion="reduce")
	page.click(".tick[data-quantity='100']")
	assert page.evaluate("document.getAnimations().length") == 0
	page.context.close()


def test_page_is_complete_without_javascript(browser, site):
	page = open_home(browser, site, java_script_enabled=False)
	assert not page.is_visible("#q") and not page.is_visible(".tick >> nth=0")
	assert page.inner_text("#pick-saving .v") == "$953" and page.locator("#rows tr").count() == 8
	page.context.close()


@pytest.mark.parametrize("width", [320, 360, 390, 768, 1024, 1440, 1920])
def test_no_overflow_and_no_small_text(page, width):
	page.set_viewport_size({"width": width, "height": 900})
	for quantity in (1, 100):
		set_quantity(page, quantity)
		assert page.evaluate("document.documentElement.scrollWidth") <= width
		cut = "[...document.querySelectorAll('.sheet, .demo, .band')].filter(e => e.scrollWidth > e.clientWidth + 1).map(e => e.className)"
		assert page.evaluate(cut) == []
	assert page.evaluate(SMALL_TEXTS, 18 if width <= 960 else 20) == []


def test_no_console_error(page):
	set_quantity(page, 50)
	page.wait_for_load_state("networkidle")
	assert page.problems == []


def test_demo_is_measured_once_per_page(browser, site):
	page = open_home(browser, site)
	page.add_init_script(
		"window.sent = []; navigator.sendBeacon = (url, body) => { new Response(body).text().then(t => sent.push(t)); return true; }"
	)
	page.reload()
	set_quantity(page, 50)
	set_quantity(page, 60)
	page.evaluate("window.dispatchEvent(new Event('pagehide'))")
	page.wait_for_function("sent.length > 0")
	sent = "".join(page.evaluate("sent"))
	assert sent.count('"home_demo"') == 2 and '"shown"' in sent and '"changed"' in sent
	page.context.close()


def test_slider_stays_hidden_if_the_script_fails(browser, site):
	page = open_home(browser, site)
	page.add_init_script("Number.prototype.toLocaleString = () => { throw new Error('broken'); }")
	page.reload()
	assert not page.is_visible("#q") and page.inner_text("#qv") == "20 units"
	page.context.close()


def test_slider_works_in_older_browsers(browser, site):
	page = open_home(browser, site)
	page.add_init_script("delete Array.prototype.findLast; delete Array.prototype.at;")
	page.reload()
	set_quantity(page, 100)
	assert page.inner_text("#pick-saving .v") == "$6,198"
	page.context.close()


def test_slider_is_drawn_in_high_contrast_mode(browser, site):
	"""Windows removes backgrounds there, and the slider is made of nothing else."""
	page = open_home(browser, site, forced_colors="active")
	assert page.eval_on_selector("#q", "q => getComputedStyle(q).forcedColorAdjust") == "none"
	page.context.close()


def test_cheapest_card_turns_red_when_it_is_the_best_buy(page):
	square = "#pick-cheapest use"
	assert page.get_attribute(square, "href") == "#mark-pick"
	set_quantity(page, 50)
	assert page.get_attribute(square, "href") == "#mark-best"
	assert page.get_attribute("#pick-rated use", "href") == "#mark-pick"
