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
