"""PickMySupplier — page « le site a déménagé » pour l'ancienne adresse Streamlit Cloud.

Le site réel est maintenant une application FastAPI + Jinja2 + HTMX (package
`web/`, servie sur le VPS). Ce fichier n'existe plus que parce que l'ancienne
adresse `pickmysupplier.streamlit.app` (sur le CV de l'auteur) exécute encore
`app.py` depuis `main` sur Streamlit Community Cloud : elle affiche un lien
vers le nouveau domaine, fourni par le secret `MOVED_TO_URL`
(voir `sourcing_intel_cli/site_move.py`), ou à défaut vers le domaine officiel.
Run with: streamlit run app.py
"""

from __future__ import annotations

import json
from urllib.parse import urlsplit

import streamlit as st
import streamlit.components.v1 as components

from sourcing_intel_cli import MOVED_TO_URL
from sourcing_intel_cli.site_move import normalize_moved_to_url

DEFAULT_URL = "https://pickmysupplier.com"


def _render_moved_page(url: str) -> None:
	"""Show the "site has moved" page used by the old Streamlit Cloud address.

	Streamlit Cloud offers no server-side redirect, so this tries a
	client-side one (likely blocked by Streamlit's sandboxed iframes, hence
	wrapped in try/catch) and always shows a button as the reliable path.

	:param url: Target URL, already validated by `normalize_moved_to_url`
		(https only, no quote/angle-bracket characters), so it is safe to
		embed in the link and the script below.
	:type url: str
	:return: None
	:rtype: None
	"""
	host = urlsplit(url).hostname
	st.title("PickMySupplier has moved")
	st.markdown(f"The site now lives at **{host}** — always on, no more waiting for it to wake up.")
	st.link_button(f"Go to {host} →", url, type="primary")
	components.html(
		f"<script>try {{ window.top.location.replace({json.dumps(url)}); }} catch (e) {{}}</script>",
		height=0,
	)


st.set_page_config(page_title="PickMySupplier", page_icon="🤏", layout="centered")
_render_moved_page(normalize_moved_to_url(MOVED_TO_URL) or DEFAULT_URL)
