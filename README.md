# PickMySupplier

<p align="center"><b>Scrape a B2B marketplace, validate the data, and query it in plain English.</b></p>
<p align="center">🚀 <a href="https://pickmysupplier.com">Live demo</a></p>

<div align="center">

[![CI](https://github.com/poneoneo/pickmysupplier/actions/workflows/ci.yml/badge.svg)](https://github.com/poneoneo/pickmysupplier/actions/workflows/ci.yml)
[![codecov](https://codecov.io/gh/poneoneo/pickmysupplier/branch/main/graph/badge.svg)](https://codecov.io/gh/poneoneo/pickmysupplier)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
![Python](https://img.shields.io/badge/python-3.12%2B-blue)
![FastAPI](https://img.shields.io/badge/FastAPI-HTMX-009688?logo=fastapi&logoColor=white)
[![Ko-fi](https://img.shields.io/badge/Ko--fi-support-FF5E5B?logo=kofi&logoColor=white)](https://ko-fi.com/poneoneo)

</div>

> **Personal portfolio project, not intended for commercialization.** The
> code is under the MIT license (see [License](#license)), but the intent
> stays educational — not a commercial product.

---

## Table of Contents

- [About](#about)
- [Features](#features)
- [What data gets collected?](#what-data-gets-collected)
- [Data pipeline](#data-pipeline)
- [Prerequisites](#prerequisites)
- [Installation](#installation)
- [Environment variables](#environment-variables)
- [Using the app](#using-the-app)
  - [🏠 Home](#-home)
  - [🔍 Explore](#-explore)
  - [🕷️ Search](#️-search)
  - [❓ Help](#-help)
- [Data quality agent](#data-quality-agent)
- [Development](#development)
- [Project status](#project-status)
  - [Next steps](#next-steps)
- [Contributing](#contributing)
- [Support the project](#support-the-project)
- [Acknowledgments](#acknowledgments)
- [License](#license)

## About

**PickMySupplier** is a web app (FastAPI + Jinja2 + HTMX) that scrapes a B2B marketplace
(products + suppliers), validates each row with a deterministic quality
agent, stores it in a SQLite database, then lets you explore it through
**natural-language search** and **charts** — like a buyer comparing
hundreds of suppliers without opening a single extra tab.

This project is the direct heir of [`Alibaba-CLI-Scraper`](https://github.com/poneoneo/Alibaba-CLI-Scraper)
(alias `aba_cli_scrapper` —
![GitHub Repo stars](https://img.shields.io/github/stars/poneoneo/Alibaba-CLI-Scraper?style=flat&label=%E2%98%85)),
rethought and improved on several fronts:

- a **single web interface** replaces the old CLI (Typer/Click)
  + MCP server + TUI trio — simpler to maintain, faster to pick up;
- natural-language search no longer runs code generated on the fly
  by an LLM (`datahorse`/`df.chat()`) — it produces a small structured
  spec (filters/sort/columns) executed ourselves with pandas,
  deterministically and with no risk of arbitrary execution;
- a **deterministic data quality agent** validates every row
  before insertion (no judgment left to an LLM);
- charts moved from Plotly to **ECharts**, rendered by a light,
  consistent site design;
- falls back to a demo dataset if live scraping breaks.

More improvements are planned (see [Project status](#project-status)).

The previous project taught me a lot, and I had a lot of fun building
it — this one is its logical continuation.

## Features

- **Scraping via ScrapingBee** (REST API, server-side JS rendering, free
  BYO key) — with a clear message if the quota/key is an issue.
- **Raw data export to CSV**, directly from the Explore page,
  for each dataset.
- **Natural-language search with no arbitrary code execution**: the
  question is turned by an LLM (Groq, JSON mode) into a small
  structured spec (`filters`, `sort`, `columns`), executed ourselves with pandas
  — never AI-generated code run blindly on the data.
- **ECharts charts**: histogram, bar, box plot, scatter plot,
  world map — automatic chart-type selection based on the question
  asked (or manual choice).
- **Deterministic data quality agent** (`data_quality.py`): no
  decision made by an LLM — a faulty row is rejected, the rest of the
  batch stays clean, page after page during a live search.
- **Automatic summarization of product names** that are too long (marketing
  titles) via Groq, with a deterministic offline fallback if the call fails.
- **Built-in demo dataset** (deterministic, fixed seed) that goes through
  exactly the same pipeline as a real scrape — to explore the app without
  depending on the target site's availability.
- **One database per search**: two different searches never
  mix their results, dataset selector in the interface.
- **Owner-only admin page** with anonymous, in-house audience measurement
  (no third-party tracker, no IP or typed text stored, 90-day retention) and
  push alerts when something breaks.
- **"Bring your own key" ScrapingBee key**: every visitor uses their own
  free key (no shared key on the site), kept in server memory only — with
  a step-by-step guide on the Help page to get one.

## What data gets collected?

Fields related to **suppliers** (`Supplier`):

| Field | Type | Description |
|---|---|---|
| `name` | `str` | Supplier name (unique) |
| `verification_mode` | `str` | Verification mode (e.g. `verified`/`unverified`) |
| `sopi_level` | `int` | Performance level |
| `country_name` | `str` | Supplier's country |
| `years_as_gold_supplier` | `int` | Years as a Gold Supplier |
| `supplier_service_score` | `float` | Service rating |

Fields related to **products** (`Product`):

| Field | Type | Description |
|---|---|---|
| `name` | `str` | Full product name (unique **per supplier**) |
| `short_name` | `str \| None` | Shortened version of the name, AI-generated |
| `alibaba_guranteed` | `bool` | Covered by Trade Assurance *(name kept as-is on purpose, to stay consistent with the model and the insertion code)* |
| `certifications` | `str` | Listed certifications |
| `minimum_to_order` | `int` | Minimum order quantity (MOQ) |
| `ordered_or_sold` | `int` | Number of orders/sales |
| `supplier_id` | `int` | Foreign key to the supplier |
| `min_price` / `max_price` | `float` | Price range |
| `product_score` | `float` | Product rating |
| `review_count` / `review_score` | `float` | Number of reviews and average rating |
| `shipping_time_score` | `float` | Shipping time rating |
| `is_full_promotion` | `bool` | On promotion |
| `is_customizable` | `bool` | Customizable |
| `is_instant_order` | `bool` | Instant order available |
| `trade_product` | `bool` | Covered by Trade Assurance |

Full models: [`sourcing_intel_cli/models.py`](sourcing_intel_cli/models.py).

## Data pipeline

Everything a live scrape produces is namespaced under
`sessions/<session_id>/` (one id per browser session) — the app is
publicly hosted with several visitors at once, so without this isolation
one visitor could see another's scraped data. See the design doc at
[`docs/design/specs/2026-09-05-session-scoped-data-isolation-design.md`](docs/design/specs/2026-09-05-session-scoped-data-isolation-design.md)
for the full rationale.

```
1. proxies_providers.py   → scrapes raw HTML pages (ScrapingBee)
2. html_to_disk.py        → saves them to disk (sessions/<session_id>/scraped_pages/<slug>/)
3. scrape_from_disk.py    → re-reads the HTML, extracts the embedded JSON → SupplierDict/ProductDict
4. data_quality.py        → validates each row (rejects the faulty row, keeps the rest)
5. engine_and_database.py → inserts the clean rows (sessions/<session_id>/db/sourcing_intel_<slug>.sqlite, rollback + skip on duplicate)
6. web/                   → read-only access for charts and NL search
```

## Prerequisites

- Python 3.12 or higher
- A [Groq](https://console.groq.com) API key (free) for natural-language
  search and product name summarization
- A [ScrapingBee](https://www.scrapingbee.com) API key (free plan
  available — see the app's **Help** page for a step-by-step guide) for
  scraping

## Installation

```bash
git clone https://github.com/poneoneo/pickmysupplier.git
cd pickmysupplier
pip install -r requirements.txt
python -m uvicorn web.main:app --port 8000
```

Then open <http://localhost:8000>.

The app isn't distributed as a package (no PyPI/pipx) — it's a
portfolio project meant to run locally, not a tool to install
globally.

## Environment variables

`.env` file at the project root, not committed (see `.gitignore`):

```
SCRAPINGBEE_API_KEY=
GROQ_API_KEY=
LOGURU_LEVEL=CRITICAL
```

On a hosting platform without a `.env` file, both API keys can also be
provided through the platform's own environment settings. The server
also reads `WEB_SECRET_KEY` (signs session cookies) and `WEB_HTTPS_ONLY`
(see [`deploy/.env.example`](deploy/.env.example)).

## Using the app

Run it locally with `python -m uvicorn web.main:app` (add `--port 8000` or
any free port), then open the address it prints. The site has four pages,
reachable from the top navigation.

### 🏠 Home

- **The promise**: somewhere, someone sells it for less. One button opens
  the example dataset, with no account.
- **A demo you can play with**: eight offers of the example dataset and one
  slider, *how many units do you need?* Moving it shows which offers accept
  the order, the cheapest, the best rated, the best buy, and how much that
  best buy saves against the middle price. Each square is one offer: a
  white cross on red is the best buy. The page is complete without
  JavaScript, and nothing moves until you move the slider.
- **Search live**: what a search of three result pages looks like, with its
  cost, number of offers and duration taken from the scraper's own settings
  (75 credits, about 60 offers and 40 s per page).
- **Ask in plain English**: a question, the filters the site understood, and
  the resulting table.
- **Know what's missing**: the fields every live search fills, the ones that
  can be empty (reviews, minimum order, units sold), and the ones only the example dataset has
  (certifications, product / shipping / supplier service ratings).

### 🔍 Explore

- **Datasets**: the free **example** dataset is always there, followed
  by one dataset per search you ran in this browser session. Datasets
  never mix.
- **Units you need**: a large slider (Any, 1, 10, 20, 50, 100… up to
  the largest minimum order of the dataset) and an exact-quantity field,
  plus a minimum rating. A sentence says how many offers can take that
  quantity and how many need a bigger order.
- **The best offer first**: a wall with one square per offer, cheapest
  first (red cross = best buy, blue cross = cheapest or best rated,
  framed square = needs a bigger order), next to the cheapest offers that
  can ship your quantity. The **Best buy** (the cheapest offer among the
  better-rated half, i.e. rated at or above the median) is always in that
  list, its name and price marked with a stroke of yellow highlighter.
  **Cheapest** (lowest price) and **Best rated** (highest rating, then
  most reviews) are tagged too; without any rating, the cheapest offer
  is highlighted and **Lowest MOQ** replaces Best rated.
- **All offers** below: sortable columns, the best buy marked, offers
  that need a bigger order greyed at the end; the first 20 rows, then
  "Show all".
- **Nothing is hidden silently**: offers without a rating or with an
  unknown minimum order are only set aside by the filters with a visible
  "N offers hidden — show" link that brings them back; each count is
  exactly what that link reveals.
- **Coverage line**: the share of offers that have a rating and a known
  minimum order, so a thin dataset is obvious at a glance.
- **Download CSV** of the dataset, as stored.
- **Ask a question** in plain English (e.g. *"cheapest suppliers in
  China with at least 4.5 stars"*). The question becomes a small
  structured query (filters, sort, columns) run with pandas — never
  generated code — and the answer is a table (up to 200 rows) with a
  chart when it helps (automatic choice, or histogram, bar, box plot,
  scatter, world map, or table only). Limits: a question about a field
  this dataset lacks gets a warning instead of silently ignored
  results, an off-topic question gets "I didn't understand that
  question", and questions are rate-limited per visitor and per network. Each answer lists
  what the site understood (filters, sort, limit), so a criterion it
  missed is easy to spot.
- **Charts**: price distribution, top suppliers by service score, price
  spread by supplier country, review score vs. number of reviews, a
  rating by country, and a world map of suppliers. A chart whose data
  the dataset lacks is replaced by a short note.

### 🕷️ Search

- **Your own key**: searching uses your free ScrapingBee key. There is
  no shared key on the site. The key is kept in server memory for your
  visit only (never written to disk, never logged) and shown back as
  `••••` plus its last 4 characters.
- **"Credits used" gauge** in the navigation: credits consumed this
  period, as ScrapingBee's dashboard counts them (e.g. `570 / 1,000`),
  turning amber from 80 % and red from 95 %.
- **Estimate before launching**: expected products, duration and
  credits for the number of pages, and the credits used
  once the search has run, with a warning when it may exceed your
  allowance (the search stops by itself when the credits run out).
- **Results page by page**: each page is validated and stored as soon as
  it arrives, and its offers appear at the bottom of the table without
  moving the rows already shown. If the marketplace blocks page 3,
  pages 1 and 2 are kept.
- **Stops early when blocked**: if the marketplace answers with a
  captcha or a page has no product, the search stops there to save
  credits, keeps the offers already collected, and points to the
  example.
- **Same keywords again**: re-running a search replaces its previous
  dataset only once the new run has stored offers of its own; a run that
  is blocked or fails before that leaves the old offers untouched.

### ❓ Help

How to get a free ScrapingBee key step by step, what a search costs
(credits, products and time per page), what each field means (MOQ,
unknown MOQ, reviews, missing fields), how to read the best-pick cards,
and how long your data is kept (your browser session, deleted from the
server after 48 hours).

## Data quality agent

**Deterministic** rules, no LLM judgment (`sourcing_intel_cli/data_quality.py`):

- **Suppliers**: non-empty and unique name within the batch; `sopi_level`
  a non-negative integer; `supplier_service_score` a non-negative number;
  `years_as_gold_supplier` convertible to a non-negative integer.
- **Products**: non-empty name, unique **per supplier**; `supplier_id`
  must match an already-validated supplier; `min_price <= max_price`,
  both non-negative; all boolean fields strictly `bool`; all
  numeric fields non-negative.

A faulty row is rejected, the rest of the batch is kept — a deliberate
policy, so a single malformed row never costs an entire scrape.

## Development

```bash
pip install -r requirements-dev.txt
python -m pytest --cov=sourcing_intel_cli   # tests + coverage
python -m ruff check .                       # lint
```

**Always `python -m pytest` / `python -m ruff check .`**, never bare
`pytest`/`ruff` — the package isn't installed (no `pip install -e .`),
so only `python -m` adds the current directory to `sys.path`.

CI ([`.github/workflows/ci.yml`](.github/workflows/ci.yml)) runs lint +
tests + coverage on every push/PR to `main`, and uploads coverage to
[Codecov](https://codecov.io/gh/poneoneo/pickmysupplier) (badge at the top
of this README).

## Project status

- **No formal versioning yet** (no tags/releases, no automated
  changelog) — Commitizen and pipx packaging were considered
  then explicitly deferred; the project is currently tracked
  only through Git history and Pull Requests.
- Live scraping and natural-language search have been validated with
  real calls; the rest (rendering charts with large real-world
  volumes, etc.) hasn't been tested under real conditions beyond
  everyday usage yet.

### Next steps

- Automated versioning/changelog (Commitizen), pipx packaging, and
  further iterations on data quality and charts as usage grows.

✅ Already done: raw data export to CSV, removal of BrightData
(ScrapingBee is now the only proxy provider), public hosting — live at
[pickmysupplier.com](https://pickmysupplier.com), on an always-on VPS
(Docker + Caddy, auto-deployed after every green CI run on `main` — see
[`deploy/README.md`](deploy/README.md)). The former
`pickmysupplier.streamlit.app` address now shows a "site has moved" page
(`app.py`) pointing visitors there.

**Got an idea to make this more useful?** Open an
[issue](https://github.com/poneoneo/pickmysupplier/issues/new) to
suggest what you'd like to see implemented.

## Contributing

See [`CONTRIBUTING.md`](CONTRIBUTING.md) for the commit (Gitmoji)
and branch naming convention used on this project — it applies to all
commits, including the primary author's.

## Support the project

If this tool has been useful to you or you appreciate the work,
[☕ a coffee on Ko-fi](https://ko-fi.com/poneoneo) is always appreciated.

## Acknowledgments

Thanks to [DataHorse](https://github.com/DeDolphins/DataHorse), used in
an earlier version of the natural-language search (see
[Features](#features)) and since replaced by a homegrown approach.
It's no longer in the code today, but it's what made this project
possible in the first place.

## License

This project is licensed under [MIT](LICENSE).
