"""Static files are referenced with a content-hash version (cache busting)."""

import hashlib
import re

from web.rendering import BASE_DIR, static_url


def test_static_url_carries_the_content_hash() -> None:
	digest = hashlib.sha256((BASE_DIR / "static" / "css" / "site.css").read_bytes()).hexdigest()[:10]
	assert static_url("css/site.css") == f"/static/css/site.css?v={digest}"


def test_pages_never_link_unversioned_static_files(client) -> None:
	for path in ("/", "/help", "/explore?dataset=example"):
		html = client.get(path).text
		unversioned = re.findall(r'(?:href|src)="(/static/[^"?]+)"', html)
		assert unversioned == [], (path, unversioned)
		assert "site.css?v=" in html


def test_versioned_url_is_served(client) -> None:
	assert client.get(static_url("js/charts.js")).status_code == 200


def test_old_identity_is_gone() -> None:
	files = [
		*BASE_DIR.glob("static/css/*.css"),
		*BASE_DIR.glob("static/js/*.js"),
		*BASE_DIR.glob("templates/*.html"),
		*BASE_DIR.rglob("*.py"),
	]
	for path in files:
		text = path.read_text(encoding="utf-8").lower()
		for old in ("0f766e", "14b8a6", "ccfbf1", "f0fdfa", "99d5cf", "0f172a", "ibm plex", "--font-mono"):
			assert old not in text, (path.name, old)
