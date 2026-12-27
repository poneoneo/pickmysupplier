"""Vérifie la configuration de déploiement (lecture texte des fichiers)."""

import json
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


def test_caddy_routes_classic_then_web() -> None:
	c = _read("deploy/caddy/Caddyfile")
	assert c.index("handle @classic") < c.index("reverse_proxy web:8000")
	assert "@classic path /classic /classic/*" in c
	assert "reverse_proxy classic:8501" in c
	assert "Strict-Transport-Security" in c


def test_compose_has_web_and_classic_with_healthchecks() -> None:
	y = _read("deploy/docker-compose.yml")
	assert "baseUrlPath=classic" in y
	assert "/classic/_stcore/health" in y
	assert "localhost:8000/health" in y
	assert y.count("sessions:/app/sessions") == 2
	assert y.count("logs:/app/logs") == 2


def test_dockerfile_defaults_to_uvicorn_without_global_healthcheck() -> None:
	d = _read("Dockerfile")
	assert "EXPOSE 8501 8000" in d
	assert "HEALTHCHECK" not in d
	assert "web.main:app" in d and "--forwarded-allow-ips=*" in d


def test_env_example_never_lists_scrapingbee_key() -> None:
	e = _read("deploy/.env.example")
	assert "SCRAPINGBEE_API_KEY=" not in e
	assert "WEB_SECRET_KEY=" in e
	assert "WEB_HTTPS_ONLY=1" in e


def test_streamlit_pages_have_stable_url_paths() -> None:
	a = _read("app.py")
	for path in ("explore", "scraper", "help"):
		assert f'url_path="{path}"' in a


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


def test_classic_never_pulls_the_shared_image() -> None:
	y = _read("deploy/docker-compose.yml")
	assert "pull_policy: never" in y


def test_dockerfile_cmd_is_valid_exec_form_json() -> None:
	text = _read("Dockerfile").replace(chr(92) + chr(10), " ")
	cmd = next(line for line in text.splitlines() if line.startswith("CMD "))
	args = json.loads(cmd[len("CMD "):])
	assert args[:4] == ["python", "-m", "uvicorn", "web.main:app"]
	assert "--proxy-headers" in args


def test_caddy_waits_for_healthy_backends() -> None:
	y = _read("deploy/docker-compose.yml")
	caddy = y[y.index("  caddy:"):]
	assert caddy.count("condition: service_healthy") == 2
