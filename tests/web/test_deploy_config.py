"""Vérifie la configuration de déploiement (lecture texte des fichiers)."""

import json
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _read(relative: str) -> str:
	"""Lit un fichier du dépôt.

	:param relative: chemin relatif à la racine du projet
	:type relative: str
	:return: contenu du fichier
	:rtype: str
	"""
	return (ROOT / relative).read_text(encoding="utf-8")


def test_caddy_redirects_classic_to_home_then_serves_web() -> None:
	c = _read("deploy/caddy/Caddyfile")
	assert "redir /classic/* / permanent" in c
	assert "redir /classic / permanent" in c
	assert "classic:8501" not in c and "@classic" not in c
	assert c.index("redir /classic") < c.index("reverse_proxy web:8000")
	assert "Strict-Transport-Security" in c


def test_caddy_redirects_old_scraper_page_to_search() -> None:
	c = _read("deploy/caddy/Caddyfile")
	assert "\tredir /scraper /search permanent\n" in c.replace("\r\n", "\n")
	assert c.index("redir /scraper") < c.index("reverse_proxy web:8000")


def test_caddy_caps_request_bodies_inside_the_site_block() -> None:
	c = _read("deploy/caddy/Caddyfile").replace("\r\n", "\n")
	site = c[c.index("{$DOMAIN} {"):c.index("www.{$DOMAIN} {")]
	assert re.search(r"\n\trequest_body \{\n\t\tmax_size 1MB\n\t\}\n", site)


def test_caddyfile_has_no_typed_escape_sequences() -> None:
	c = _read("deploy/caddy/Caddyfile")
	assert not any(chr(92) + ch in c for ch in "nt")


def test_compose_has_only_web_with_healthcheck() -> None:
	y = _read("deploy/docker-compose.yml")
	assert "  classic:" not in y
	assert "streamlit" not in y.lower()
	assert "8501" not in y
	assert "localhost:8000/health" in y
	assert y.count("sessions:/app/sessions") == 1
	assert y.count("logs:/app/logs") == 1


def test_dockerfile_defaults_to_uvicorn_with_health_check() -> None:
	raw = _read("Dockerfile").replace("\r\n", "\n")
	assert "EXPOSE 8000" in raw and "8501" not in raw
	assert "web.main:app" in raw and "--forwarded-allow-ips=*" in raw
	# Aucun backslash suivi de n/t (séquence d'échappement tapée par erreur).
	assert not any(chr(92) + c in line for line in raw.splitlines() for c in "nt")
	joined = raw.replace(chr(92) + "\n", " ")
	instr = next(line for line in joined.splitlines() if line.startswith("HEALTHCHECK "))
	tokens = instr[len("HEALTHCHECK "):].split()
	while tokens[0].startswith("--"):
		tokens.pop(0)
	assert tokens[0] == "CMD"
	args = json.loads(re.split(r"\sCMD\s", instr, maxsplit=1)[1])
	assert args[:2] == ["python", "-c"]
	assert "http://localhost:8000/health" in args[2]


def test_env_example_never_lists_scrapingbee_key() -> None:
	e = _read("deploy/.env.example")
	assert "SCRAPINGBEE_API_KEY=" not in e
	assert "WEB_SECRET_KEY=" in e
	assert "WEB_HTTPS_ONLY=1" in e


def test_app_py_is_only_the_moved_page() -> None:
	a = _read("app.py")
	assert "st.navigation" not in a and "st.Page" not in a
	assert "normalize_moved_to_url" in a and "pickmysupplier.com" in a
	imported = {
		line.split()[1].split(".")[0] if line.startswith(("import ", "from ")) else ""
		for line in a.splitlines()
	}
	assert "web" not in imported
	modules = {
		line.split()[1] for line in a.splitlines() if line.startswith("from sourcing_intel_cli")
	}
	assert modules <= {"sourcing_intel_cli", "sourcing_intel_cli.site_move"}
	assert len(a.splitlines()) < 80


def test_web_package_never_imports_streamlit() -> None:
	for path in (ROOT / "web").rglob("*.py"):
		assert "streamlit" not in path.read_text(encoding="utf-8"), path


def test_streamlit_kept_only_for_the_moved_page() -> None:
	assert "streamlit==" in _read("requirements.txt")


def test_deploy_script_switches_without_downtime() -> None:
	lines = [
		line for line in _read("deploy/deploy.sh").splitlines()
		if line.lstrip().startswith("docker compose") or "caddy reload" in line
	]
	build = next(i for i, line in enumerate(lines) if "--build" in line)
	reload_ = next(i for i, line in enumerate(lines) if "caddy reload" in line)
	cleanup = next(i for i, line in enumerate(lines) if "--remove-orphans" in line)
	assert "--remove-orphans" not in lines[build]
	assert "--wait" in lines[build]
	assert build < reload_ < cleanup
	assert "--build" not in lines[cleanup]


def test_dockerfile_cmd_is_valid_exec_form_json() -> None:
	text = _read("Dockerfile").replace(chr(92) + chr(10), " ")
	cmd = next(line for line in text.splitlines() if line.startswith("CMD "))
	args = json.loads(cmd[len("CMD "):])
	assert args[:4] == ["python", "-m", "uvicorn", "web.main:app"]
	assert "--proxy-headers" in args
	assert "--no-access-log" in args, "the access log would write visitor IPs and query strings"


def test_caddy_waits_for_healthy_web() -> None:
	y = _read("deploy/docker-compose.yml")
	caddy = y[y.index("  caddy:"):]
	assert caddy.count("condition: service_healthy") == 1


def test_analytics_volume_is_mounted_and_declared() -> None:
	y = _read("deploy/docker-compose.yml").replace("\r\n", "\n")
	assert y.count("analytics:/app/analytics") == 1
	web = y[y.index("  web:"):y.index("  caddy:")]
	assert "analytics:/app/analytics" in web
	volumes = y[y.index("\nvolumes:"):]
	assert "\n  analytics:" in volumes


def test_dockerfile_creates_analytics_dir_owned_by_app() -> None:
	raw = _read("Dockerfile").replace("\r\n", "\n")
	run = next(line for line in raw.splitlines() if "mkdir -p" in line)
	assert "analytics" in run
	assert "chown app:app sessions logs analytics" in run


def test_env_example_lists_admin_and_ntfy_variables() -> None:
	e = _read("deploy/.env.example")
	for name in ("NTFY_URL=https://ntfy.sh", "NTFY_TOPIC=", "ADMIN_PASSWORD_HASH=", "ADMIN_TIMEZONE=America/Toronto"):
		assert any(line.startswith(name) for line in e.splitlines()), name
	assert "SCRAPINGBEE_API_KEY=" not in e


def test_compose_and_dockerfile_have_no_typed_escape_sequences() -> None:
	for name in ("Dockerfile", "deploy/docker-compose.yml", "deploy/.env.example"):
		text = _read(name).replace(chr(92) + "\r\n", "").replace(chr(92) + "\n", "")
		assert not any(chr(92) + ch in text for ch in "nt"), name


def test_analytics_directory_is_ignored() -> None:
	assert "/analytics/" in _read(".gitignore").splitlines()
	assert "/analytics/" in _read(".dockerignore").splitlines()


def test_ignore_rule_does_not_hide_the_source_package() -> None:
	import shutil
	import subprocess

	import pytest

	if shutil.which("git") is None:
		pytest.skip("git indisponible")

	def ignored(path: str) -> bool:
		return subprocess.run(
			["git", "check-ignore", "-q", path], cwd=ROOT, check=False
		).returncode == 0

	assert ignored("analytics/analytics.sqlite")
	assert not ignored("web/analytics/x.py")



def test_importing_the_site_keeps_the_access_log_off() -> None:
	"""Le site ne charge jamais Streamlit, qui rallumait le journal d'accès."""
	code = (
		"import logging, sys\n"
		"import web.main\n"
		"print('streamlit' in sys.modules, len(logging.getLogger('uvicorn.access').handlers))\n"
	)
	env = {k: v for k, v in os.environ.items() if k not in ("SCRAPINGBEE_API_KEY", "MOVED_TO_URL")}
	out = subprocess.run(
		[sys.executable, "-c", code], cwd=ROOT, env=env, capture_output=True, text=True, check=True,
	).stdout.split()
	assert out[-2:] == ["False", "0"]
