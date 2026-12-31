from urllib.parse import urlencode

# The marketplace's regular HTML results page. Its offers are only in the
# product cards (read by `utils_scrapping.card_to_offer`) and it needs the
# stealth proxy + JS rendering (75 credits/page) to get past the captcha.
# Measured with real calls. (Its internal search API, used from 2026-11-18,
# was removed on 2026-12-31: captcha-blocked since 2026-12-20, and calling a
# non-public endpoint was the project's biggest terms-of-use risk.)
RESULTS_PAGE_URL = "https://www.alibaba.com/trade/search"


def results_page_urls(words: str, stop_at: int):
	"""Yield one HTML results page URL per results page.

	:param words: The search keywords.
	:type words: str
	:param stop_at: The number of pages to fetch (1 to `stop_at`).
	:type stop_at: int
	:return: A generator of URLs, `page=` last so `url.split("page=")[1]` is
		the page number (used in log messages).
	:rtype: Iterator[str]
	"""
	for i in range(1, stop_at + 1):
		query = urlencode(
			{"fsb": "y", "IndexArea": "product_en", "keywords": words, "tab": "all", "page": i}
		)
		yield f"{RESULTS_PAGE_URL}?{query}"
