"""Static contract tests for the RFC-06 Cloud container stack.

These tests need neither a Docker daemon nor running containers. Compose
semantics are checked through `docker compose config` (offline; skipped only
when the Compose CLI itself is unavailable), while Nginx/entrypoint/Certbot/
Dockerfile invariants are checked directly from the committed text.
"""

from __future__ import annotations

import base64
import contextlib
import ipaddress
import json
import os
import queue
import re
import shutil
import socket
import ssl
import subprocess
import threading
import time
import urllib.request
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
COMPOSE_PROD = REPO_ROOT / "compose.cloud.yml"
COMPOSE_PREVIEW = REPO_ROOT / "compose.cloud-preview.yml"
ENV_EXAMPLE = REPO_ROOT / ".env.cloud.example"
NGINX_DIR = REPO_ROOT / "deploy" / "nginx"
NGINX_TEMPLATE = NGINX_DIR / "templates" / "default.conf.template"
NGINX_BOOTSTRAP_TEMPLATE = NGINX_DIR / "templates" / "bootstrap-http.conf.template"
NGINX_ENTRYPOINT = NGINX_DIR / "entrypoint.sh"
NGINX_PROXY_HEADERS = NGINX_DIR / "snippets" / "proxy_headers.conf"
NGINX_SSE = NGINX_DIR / "snippets" / "sse_proxy.conf"
CERTBOT_DIR = REPO_ROOT / "deploy" / "certbot"
ISSUE_SCRIPT = CERTBOT_DIR / "issue-initial.sh"
RENEW_SCRIPT = CERTBOT_DIR / "renew-loop.sh"

PROD_SERVICES = {
    "postgres",
    "backend",
    "frontend",
    "mcp-media",
    "mcp-bangumi",
    "mcp-personal",
    "mcp-tmdb",
    "nginx",
    "certbot",
}
MCP_SIDECARS = ("mcp-media", "mcp-bangumi", "mcp-tmdb", "mcp-personal")
REMOTE_MCP_SIDECARS = ("mcp-media", "mcp-bangumi", "mcp-tmdb")
REQUIRED_BACKEND_SECRETS = (
    "OTAKUNEKO_POSTGRES_DSN",
    "OTAKUNEKO_HTTP_CURSOR_SECRET",
    "OTAKUNEKO_REVERSE_PROXY_SECRET",
    "OTAKUNEKO_MCP_INTERNAL_SECRET",
    "OTAKUNEKO_ACCOUNT_CREDENTIAL_KEY",
    "OTAKUNEKO_WEB_RETRIEVAL_KEY",
    "OTAKUNEKO_INVITE_TOKEN_SECRET",
    "OTAKUNEKO_TRIAL_MODEL_API_KEY",
)
SECRET_PLACEHOLDERS = (
    "OTAKUNEKO_POSTGRES_PASSWORD",
    "OTAKUNEKO_POSTGRES_DSN",
    "OTAKUNEKO_HTTP_CURSOR_SECRET",
    "OTAKUNEKO_REVERSE_PROXY_SECRET",
    "OTAKUNEKO_MCP_INTERNAL_SECRET",
    "OTAKUNEKO_ACCOUNT_CREDENTIAL_KEY",
    "OTAKUNEKO_INVITE_TOKEN_SECRET",
    "OTAKUNEKO_TRIAL_MODEL_API_KEY",
)
REQUIRED_EXAMPLE_KEYS = {
    "OTAKUNEKO_BACKEND_IMAGE",
    "OTAKUNEKO_FRONTEND_IMAGE",
    "OTAKUNEKO_PUBLIC_ORIGIN",
    "OTAKUNEKO_ALLOW_REMOTE_REGISTRATION",
    "OTAKUNEKO_CERTBOT_EMAIL",
    "OTAKUNEKO_CERT_NAME",
    "OTAKUNEKO_NGINX_HTTP_BIND",
    "OTAKUNEKO_NGINX_HTTP_PORT",
    "OTAKUNEKO_NGINX_HTTPS_BIND",
    "OTAKUNEKO_NGINX_HTTPS_PORT",
    "OTAKUNEKO_PGDATA_DIR",
    "OTAKUNEKO_ATTACHMENTS_DIR",
    "OTAKUNEKO_POSTGRES_USER",
    "OTAKUNEKO_POSTGRES_DB",
    "OTAKUNEKO_POSTGRES_PASSWORD",
    "OTAKUNEKO_POSTGRES_DSN",
    "OTAKUNEKO_HTTP_CURSOR_SECRET",
    "OTAKUNEKO_REVERSE_PROXY_SECRET",
    "OTAKUNEKO_MCP_INTERNAL_SECRET",
    "OTAKUNEKO_INVITE_TOKEN_SECRET",
    "OTAKUNEKO_ACCOUNT_CREDENTIAL_KEY",
    "OTAKUNEKO_WEB_RETRIEVAL_KEY",
    "OTAKUNEKO_TRIAL_MODEL_API_KEY",
    "OTAKUNEKO_TRIAL_PROFILES_JSON",
    "OTAKUNEKO_ALLOW_INTERNAL_MCP_HTTP",
    "OTAKUNEKO_MCP_INTERNAL_URL",
    "OTAKUNEKO_MCP_BANGUMI_URL",
    "OTAKUNEKO_MCP_PERSONAL_URL",
    "OTAKUNEKO_MCP_TMDB_URL",
}


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _parse_env_file(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    for raw_line in _read(path).splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        key, separator, value = line.partition("=")
        assert separator, f"malformed env line: {key!r}"
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
            value = value[1:-1]
        values[key.strip()] = value
    return values


def _synthetic_env() -> dict[str, str]:
    values = _parse_env_file(ENV_EXAMPLE)
    url_key = base64.urlsafe_b64encode(b"k" * 32).decode("ascii")
    values.update(
        {
            "OTAKUNEKO_BACKEND_IMAGE": "ghcr.io/synthetic-owner/otakuneko-backend:sha-" + "1" * 40,
            "OTAKUNEKO_FRONTEND_IMAGE": "ghcr.io/synthetic-owner/otakuneko-frontend:sha-"
            + "2" * 40,
            "OTAKUNEKO_PUBLIC_ORIGIN": "https://cloud.example.test",
            "OTAKUNEKO_CERTBOT_EMAIL": "ops@example.test",
            "OTAKUNEKO_POSTGRES_PASSWORD": "synthetic-postgres-password",
            "OTAKUNEKO_POSTGRES_DSN": (
                "postgresql://otakuneko:synthetic-postgres-password@postgres:5432/otakuneko"
            ),
            "OTAKUNEKO_HTTP_CURSOR_SECRET": "c" * 64,
            "OTAKUNEKO_REVERSE_PROXY_SECRET": "p" * 64,
            "OTAKUNEKO_MCP_INTERNAL_SECRET": "m" * 64,
            "OTAKUNEKO_INVITE_TOKEN_SECRET": "i" * 64,
            "OTAKUNEKO_ACCOUNT_CREDENTIAL_KEY": url_key,
            "OTAKUNEKO_WEB_RETRIEVAL_KEY": url_key,
            "OTAKUNEKO_SOURCE_CREDENTIAL_KEY": url_key,
            "OTAKUNEKO_TRIAL_MODEL_API_KEY": "synthetic-trial-subkey",
        }
    )
    profiles = json.loads(values["OTAKUNEKO_TRIAL_PROFILES_JSON"])
    values["OTAKUNEKO_TRIAL_PROFILES_JSON"] = json.dumps(profiles, separators=(",", ":"))
    return values


def _write_env_file(path: Path, values: dict[str, str]) -> Path:
    lines = [f"{key}='{value}'" for key, value in values.items()]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def _compose_cli_available() -> bool:
    try:
        completed = subprocess.run(
            ["docker", "compose", "version"],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            timeout=30,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return completed.returncode == 0


def _compose_config(env_file: Path, files: list[Path]) -> dict[str, Any]:
    command = ["docker", "compose", "--env-file", str(env_file)]
    for compose_file in files:
        command += ["-f", str(compose_file)]
    command += ["config", "--format", "json"]
    completed = subprocess.run(
        command,
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
    )
    if completed.returncode != 0:
        pytest.fail(
            f"docker compose config failed (exit {completed.returncode}): "
            + completed.stderr.strip()[-1500:]
        )
    return json.loads(completed.stdout)


def _env(config: dict[str, Any], service: str) -> dict[str, str]:
    environment = config["services"][service].get("environment") or {}
    return {key: str(value) for key, value in environment.items() if value is not None}


@pytest.fixture(scope="session")
def compose_cli() -> None:
    if not _compose_cli_available():
        pytest.skip("docker compose CLI is not available; static checks still ran")


@pytest.fixture(scope="session")
def synthetic_env() -> dict[str, str]:
    return _synthetic_env()


@pytest.fixture(scope="session")
def synthetic_env_file(
    tmp_path_factory: pytest.TempPathFactory, synthetic_env: dict[str, str]
) -> Path:
    return _write_env_file(tmp_path_factory.mktemp("cloud-env") / "cloud.env", synthetic_env)


@pytest.fixture(scope="session")
def prod_config(compose_cli: None, synthetic_env_file: Path) -> dict[str, Any]:
    return _compose_config(synthetic_env_file, [COMPOSE_PROD])


@pytest.fixture(scope="session")
def preview_config(compose_cli: None, synthetic_env_file: Path) -> dict[str, Any]:
    return _compose_config(synthetic_env_file, [COMPOSE_PROD, COMPOSE_PREVIEW])


# ---------------------------------------------------------------------------
# Environment example
# ---------------------------------------------------------------------------


def test_env_example_lists_all_contract_values_with_placeholders_only() -> None:
    example = _parse_env_file(ENV_EXAMPLE)
    assert set(example) >= REQUIRED_EXAMPLE_KEYS
    assert example["OTAKUNEKO_WEB_RETRIEVAL_KEY"] == ""
    assert example["OTAKUNEKO_TRIAL_ENABLED"] == "true"
    for key in REQUIRED_EXAMPLE_KEYS - {"OTAKUNEKO_WEB_RETRIEVAL_KEY"}:
        assert example[key].strip(), f"{key} must have a placeholder/default value"
    for key in SECRET_PLACEHOLDERS:
        assert "REPLACE_WITH" in example[key], f"{key} must be an explicit placeholder"
    assert "replace-with-git-sha" in example["OTAKUNEKO_BACKEND_IMAGE"]
    assert "replace-with-git-sha" in example["OTAKUNEKO_FRONTEND_IMAGE"]
    assert "OTAKUNEKO_SOURCE_CREDENTIAL_KEY" in example
    assert example["OTAKUNEKO_SOURCE_CREDENTIAL_KEY"] == (
        "REPLACE_WITH_URLSAFE_BASE64_32_BYTE_KEY"
    )
    assert example["OTAKUNEKO_ALLOW_INTERNAL_MCP_HTTP"] == "false"
    assert example["OTAKUNEKO_ALLOW_REMOTE_REGISTRATION"] == "true"
    assert "OTAKUNEKO_ALLOW_LOCAL_AUTH_VIA_PROXY" not in example
    assert "OTAKUNEKO_CLOUD_PREVIEW" not in example
    profiles = json.loads(example["OTAKUNEKO_TRIAL_PROFILES_JSON"])
    assert profiles["deepseek_chat"]["model_name"]
    assert all("upstream_api_key" not in profile for profile in profiles.values())
    assert "OTAKUNEKO_TRIAL_MODEL_API_KEY" in example


def test_repo_ignores_runtime_cloud_env_files() -> None:
    gitignore = _read(REPO_ROOT / ".gitignore")
    lines = {line.strip() for line in gitignore.splitlines()}
    assert ".env.cloud" in lines
    assert ".env.cloud-*" in lines
    assert ".dockerignore" not in lines


# ---------------------------------------------------------------------------
# Production compose topology
# ---------------------------------------------------------------------------


def test_production_compose_name_and_only_nginx_publishes_ports(
    prod_config: dict[str, Any],
) -> None:
    assert prod_config["name"] == "otakuneko-cloud"
    services = prod_config["services"]
    assert set(services) == PROD_SERVICES
    for name, service in services.items():
        ports = service.get("ports") or []
        if name != "nginx":
            assert not ports, f"{name} must stay on the private compose network"
            continue
        published = {
            (port["host_ip"], str(port["published"]), int(port["target"])) for port in ports
        }
        assert published == {
            ("0.0.0.0", "80", 80),
            ("0.0.0.0", "443", 443),
        }
    assert "expose" not in json.dumps(services["postgres"])


def test_production_images_are_traceable_and_sidecars_reuse_backend_image(
    prod_config: dict[str, Any], synthetic_env: dict[str, str]
) -> None:
    services = prod_config["services"]
    backend_image = synthetic_env["OTAKUNEKO_BACKEND_IMAGE"]
    frontend_image = synthetic_env["OTAKUNEKO_FRONTEND_IMAGE"]
    assert services["backend"]["image"] == backend_image
    assert services["frontend"]["image"] == frontend_image
    for image in (backend_image, frontend_image):
        assert image.startswith("ghcr.io/")
        assert ":sha-" in image
    assert services["postgres"]["image"] == "postgres:16-alpine"
    assert services["nginx"]["image"].startswith("nginx:")
    assert services["certbot"]["image"].startswith("certbot/certbot:")
    for name in MCP_SIDECARS:
        service = services[name]
        assert service["image"] == backend_image, name
        assert service["command"] == ["otakuneko-mcp"], name
        assert "build" not in service
    for name in ("backend", "frontend"):
        assert "build" not in services[name], "production must pull immutable CI images"


def test_backend_environment_matches_cloud_contract(
    prod_config: dict[str, Any], synthetic_env: dict[str, str]
) -> None:
    env = _env(prod_config, "backend")
    assert env["OTAKUNEKO_DB_BACKEND"] == "postgresql"
    assert env["OTAKUNEKO_HARNESS_DB_BACKEND"] == "postgresql"
    assert env["OTAKUNEKO_DEPLOYMENT_MODE"] == "server_multi_user"
    assert env["OTAKUNEKO_WEB_RETRIEVAL_ALLOWED"] == "false"
    assert env["OTAKUNEKO_ALLOW_REMOTE_REGISTRATION"] == "true"
    assert "OTAKUNEKO_ALLOW_LOCAL_AUTH_VIA_PROXY" not in env
    assert env["OTAKUNEKO_PUBLIC_ORIGIN"] == synthetic_env["OTAKUNEKO_PUBLIC_ORIGIN"]
    assert env["OTAKUNEKO_HTTP_HOST"] == "0.0.0.0"
    assert env["OTAKUNEKO_HTTP_PORT"] == "8000"
    assert env["OTAKUNEKO_ATTACHMENT_DATA_DIR"] == "/data/attachments"
    assert env["OTAKUNEKO_ALLOW_INTERNAL_MCP_HTTP"] == "false"
    assert env["OTAKUNEKO_SHUTDOWN_DRAIN_SECONDS"] == "20"
    assert "OTAKUNEKO_CLOUD_PREVIEW" not in env
    for key in REQUIRED_BACKEND_SECRETS:
        assert env[key] == synthetic_env[key], key
    assert (
        env["OTAKUNEKO_SOURCE_CREDENTIAL_KEY"] == synthetic_env["OTAKUNEKO_SOURCE_CREDENTIAL_KEY"]
    )
    assert env["OTAKUNEKO_MCP_INTERNAL_URL"] == "http://127.0.0.1:8001/mcp"
    assert env["OTAKUNEKO_MCP_BANGUMI_URL"] == "http://127.0.0.1:8002/mcp"
    assert env["OTAKUNEKO_MCP_PERSONAL_URL"] == "http://127.0.0.1:8004/mcp"
    assert env["OTAKUNEKO_MCP_TMDB_URL"] == "http://127.0.0.1:8003/mcp"
    assert env["OTAKUNEKO_TMDB_READ_ALLOWED"] == "true"
    assert env["OTAKUNEKO_TMDB_AGENT_ALLOWED"] == "true"
    profiles = json.loads(env["OTAKUNEKO_TRIAL_PROFILES_JSON"])
    assert set(profiles) == {"deepseek_chat"}
    assert all("upstream_api_key" not in profile for profile in profiles.values())
    # The single external trial key is injected by the deployment, not encoded in JSON.
    assert env["OTAKUNEKO_TRIAL_MODEL_API_KEY"] == synthetic_env["OTAKUNEKO_TRIAL_MODEL_API_KEY"]


def test_backend_healthcheck_drain_and_volume(prod_config: dict[str, Any]) -> None:
    backend = prod_config["services"]["backend"]
    assert backend["stop_grace_period"] == "50s"
    assert backend["depends_on"]["postgres"]["condition"] == "service_healthy"
    healthcheck = backend["healthcheck"]
    health_command = " ".join(str(part) for part in healthcheck["test"])
    assert "/readyz" in health_command
    assert "OTAKUNEKO_PUBLIC_ORIGIN" in health_command
    assert "Host" in health_command
    assert not backend.get("ports")
    volumes = {mount["target"]: mount for mount in backend["volumes"]}
    assert volumes["/data/attachments"]["source"] == "attachments"
    assert volumes["/data/attachments"]["type"] == "volume"


def test_sidecars_are_internal_and_use_expected_catalogs(
    prod_config: dict[str, Any], synthetic_env: dict[str, str]
) -> None:
    services = prod_config["services"]
    expected = {
        "mcp-media": ("business", "8001", "http://127.0.0.1:8001/mcp"),
        "mcp-bangumi": ("bangumi", "8002", "http://127.0.0.1:8002/mcp"),
        "mcp-tmdb": ("tmdb", "8003", "http://127.0.0.1:8003/mcp"),
        "mcp-personal": ("personal", "8004", "http://127.0.0.1:8004/mcp"),
    }
    for name, (catalog, port, resource_url) in expected.items():
        service = services[name]
        env = _env(prod_config, name)
        assert env["OTAKUNEKO_MCP_CATALOG"] == catalog, name
        assert service["network_mode"] == "service:backend", name
        assert env["OTAKUNEKO_MCP_HOST"] == "127.0.0.1", name
        assert env["OTAKUNEKO_MCP_PORT"] == port, name
        assert env["OTAKUNEKO_MCP_RESOURCE_URL"] == resource_url, name
        assert env["OTAKUNEKO_DEPLOYMENT_MODE"] == "server_multi_user", name
        assert env["OTAKUNEKO_ALLOW_INTERNAL_MCP_HTTP"] == "false", name
        if name != "mcp-personal":
            # Media/Bangumi/TMDB call the business internal API via shared loopback.
            assert env["OTAKUNEKO_HTTP_HOST"] == "127.0.0.1", name
            assert env["OTAKUNEKO_HTTP_PORT"] == "8000", name
        assert not service.get("ports"), name
        assert "OTAKUNEKO_CLOUD_PREVIEW" not in env, name
        assert service["depends_on"]["backend"]["condition"] == "service_healthy", name
        assert (
            service["depends_on"]["postgres"]["condition"] == "service_healthy"
            if name == "mcp-personal"
            else True
        )
    for name in REMOTE_MCP_SIDECARS:
        env = _env(prod_config, name)
        assert (
            env["OTAKUNEKO_MCP_INTERNAL_SECRET"] == synthetic_env["OTAKUNEKO_MCP_INTERNAL_SECRET"]
        )
        assert env["OTAKUNEKO_MCP_ISSUER_URL"] == synthetic_env["OTAKUNEKO_PUBLIC_ORIGIN"]
        for secret_key in (
            "OTAKUNEKO_POSTGRES_DSN",
            "OTAKUNEKO_ACCOUNT_CREDENTIAL_KEY",
            "OTAKUNEKO_TRIAL_MODEL_API_KEY",
        ):
            assert secret_key not in env, f"{name} must not receive {secret_key}"
    personal = _env(prod_config, "mcp-personal")
    assert personal["OTAKUNEKO_ATTACHMENT_DATA_DIR"] == ""
    assert personal["OTAKUNEKO_MCP_ISSUER_URL"] == synthetic_env["OTAKUNEKO_PUBLIC_ORIGIN"]
    for key in REQUIRED_BACKEND_SECRETS:
        if key in {"OTAKUNEKO_POSTGRES_DSN", "OTAKUNEKO_ACCOUNT_CREDENTIAL_KEY", "OTAKUNEKO_MCP_INTERNAL_SECRET"}:
            assert personal[key] == synthetic_env[key], key
        else:
            assert key not in personal
    assert "OTAKUNEKO_BANGUMI_CLIENT_SECRET" not in personal


def test_frontend_runs_private_plain_http_only(prod_config: dict[str, Any]) -> None:
    frontend = prod_config["services"]["frontend"]
    env = _env(prod_config, "frontend")
    assert env == {
        "API_PROXY_URL": "http://backend:8000",
        "HOSTNAME": "0.0.0.0",
        "NODE_ENV": "production",
        "OTAKUNEKO_FRONTEND_PLAIN_HTTP_BEHIND_PROXY": "true",
        "PORT": "3000",
    }
    assert frontend["depends_on"]["backend"]["condition"] == "service_healthy"
    assert not frontend.get("ports")
    assert not frontend.get("volumes")


def test_postgres_and_certbot_service_contract(
    prod_config: dict[str, Any], synthetic_env: dict[str, str]
) -> None:
    services = prod_config["services"]
    postgres = services["postgres"]
    assert postgres["image"] == "postgres:16-alpine"
    assert not postgres.get("ports")
    postgres_env = _env(prod_config, "postgres")
    assert postgres_env["POSTGRES_USER"] == synthetic_env["OTAKUNEKO_POSTGRES_USER"]
    assert postgres_env["POSTGRES_DB"] == synthetic_env["OTAKUNEKO_POSTGRES_DB"]
    assert postgres_env["POSTGRES_PASSWORD"] == synthetic_env["OTAKUNEKO_POSTGRES_PASSWORD"]
    assert "pg_isready" in " ".join(str(part) for part in postgres["healthcheck"]["test"])
    postgres_mounts = {mount["target"]: mount for mount in postgres["volumes"]}
    assert postgres_mounts["/var/lib/postgresql/data"]["source"] == "pgdata"

    certbot = services["certbot"]
    assert not certbot.get("ports")
    certbot_mounts = {mount["target"]: mount for mount in certbot["volumes"]}
    assert certbot_mounts["/etc/letsencrypt"]["source"] == "certbot-letsencrypt"
    assert certbot_mounts["/var/www/certbot"]["source"] == "certbot-webroot"
    assert certbot_mounts["/etc/letsencrypt"].get("read_only", False) is False
    assert Path(certbot_mounts["/opt/certbot/renew-loop.sh"]["source"]).name == "renew-loop.sh"
    assert certbot["entrypoint"] == ["/bin/sh", "/opt/certbot/renew-loop.sh"]
    runtime = json.dumps(prod_config)
    assert "/var/run/docker.sock" not in runtime

    volumes = prod_config["volumes"]
    assert volumes["pgdata"]["driver_opts"]["device"] == "/srv/otakuneko/pgdata"
    assert volumes["pgdata"]["driver_opts"]["o"] == "bind"
    assert volumes["attachments"]["driver_opts"]["device"] == "/srv/otakuneko/attachments"
    assert "certbot-letsencrypt" in volumes and "certbot-webroot" in volumes


def test_nginx_edge_service_wiring(
    prod_config: dict[str, Any], synthetic_env: dict[str, str]
) -> None:
    nginx = prod_config["services"]["nginx"]
    env = _env(prod_config, "nginx")
    assert set(env) == {
        "OTAKUNEKO_CERT_NAME",
        "OTAKUNEKO_PUBLIC_ORIGIN",
        "OTAKUNEKO_REVERSE_PROXY_SECRET",
    }
    assert env["OTAKUNEKO_REVERSE_PROXY_SECRET"] == synthetic_env["OTAKUNEKO_REVERSE_PROXY_SECRET"]
    assert env["OTAKUNEKO_PUBLIC_ORIGIN"] == synthetic_env["OTAKUNEKO_PUBLIC_ORIGIN"]
    assert env["OTAKUNEKO_CERT_NAME"] == synthetic_env["OTAKUNEKO_CERT_NAME"]
    assert nginx["depends_on"]["backend"]["condition"] == "service_healthy"
    assert nginx["depends_on"]["frontend"]["condition"] == "service_started"
    mounts = {mount["target"]: mount for mount in nginx["volumes"]}
    for target, name in (
        ("/etc/nginx/cloud/entrypoint.sh", "entrypoint.sh"),
        ("/etc/nginx/cloud/templates", "templates"),
        ("/etc/nginx/snippets", "snippets"),
    ):
        mount = mounts[target]
        assert mount["type"] == "bind" and mount["read_only"] is True
        assert Path(mount["source"]).name == name
        assert Path(mount["source"]).parent.name == "nginx"
    assert mounts["/etc/letsencrypt"]["source"] == "certbot-letsencrypt"
    assert mounts["/etc/letsencrypt"]["read_only"] is True
    assert mounts["/var/www/certbot"]["source"] == "certbot-webroot"
    assert mounts["/var/www/certbot"]["read_only"] is True
    assert nginx["entrypoint"] == ["/bin/sh", "/etc/nginx/cloud/entrypoint.sh"]


@pytest.mark.parametrize(
    "missing",
    [
        "OTAKUNEKO_REVERSE_PROXY_SECRET",
        "OTAKUNEKO_POSTGRES_DSN",
        "OTAKUNEKO_BACKEND_IMAGE",
        "OTAKUNEKO_PUBLIC_ORIGIN",
    ],
)
def test_production_compose_fails_closed_without_required_values(
    compose_cli: None,
    synthetic_env: dict[str, str],
    tmp_path: Path,
    missing: str,
) -> None:
    values = dict(synthetic_env)
    values.pop(missing)
    env_file = _write_env_file(tmp_path / "missing.env", values)
    completed = subprocess.run(
        [
            "docker",
            "compose",
            "--env-file",
            str(env_file),
            "-f",
            str(COMPOSE_PROD),
            "config",
            "--format",
            "json",
        ],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
    )
    assert completed.returncode != 0
    assert missing in completed.stderr


# ---------------------------------------------------------------------------
# Preview override
# ---------------------------------------------------------------------------


def test_preview_is_isolated_loopback_and_never_touches_production_state(
    preview_config: dict[str, Any], synthetic_env: dict[str, str]
) -> None:
    assert preview_config["name"] == "otakuneko-cloud-preview"
    services = preview_config["services"]
    assert set(services) == PROD_SERVICES
    for name, service in services.items():
        ports = service.get("ports") or []
        if name != "nginx":
            assert not ports, f"{name} must not publish ports in preview"
            continue
        assert {
            (port["host_ip"], str(port["published"]), int(port["target"])) for port in ports
        } == {("127.0.0.1", "8080", 80), ("127.0.0.1", "8443", 443)}

    assert services["backend"]["image"] == "otakuneko-cloud-preview-backend:local"
    assert services["frontend"]["image"] == "otakuneko-cloud-preview-frontend:local"
    assert Path(services["backend"]["build"]["context"]).name == "backend"
    assert services["backend"]["build"]["dockerfile"] == "business/Dockerfile"
    assert Path(services["frontend"]["build"]["context"]).name == "frontend"
    assert services["frontend"]["build"]["dockerfile"] == "dockerfile"
    for name in MCP_SIDECARS:
        assert services[name]["image"] == "otakuneko-cloud-preview-backend:local", name
        assert services[name]["command"] == ["otakuneko-mcp"]

    preview_origin = "https://localhost:8443"
    backend_env = _env(preview_config, "backend")
    assert backend_env["OTAKUNEKO_CLOUD_PREVIEW"] == "true"
    assert backend_env["OTAKUNEKO_PUBLIC_ORIGIN"] == preview_origin
    assert backend_env["OTAKUNEKO_DB_BACKEND"] == "postgresql"
    for key in REQUIRED_BACKEND_SECRETS:
        assert backend_env[key] == synthetic_env[key], key

    personal_env = _env(preview_config, "mcp-personal")
    assert personal_env["OTAKUNEKO_CLOUD_PREVIEW"] == "true"
    assert personal_env["OTAKUNEKO_PUBLIC_ORIGIN"] == preview_origin
    for name in MCP_SIDECARS:
        assert _env(preview_config, name)["OTAKUNEKO_MCP_ISSUER_URL"] == preview_origin, name

    nginx_env = _env(preview_config, "nginx")
    assert nginx_env["OTAKUNEKO_PUBLIC_ORIGIN"] == preview_origin
    assert (
        nginx_env["OTAKUNEKO_REVERSE_PROXY_SECRET"]
        == synthetic_env["OTAKUNEKO_REVERSE_PROXY_SECRET"]
    )
    assert nginx_env["OTAKUNEKO_TLS_CERTFILE"] == "/run/preview-tls/localhost.pem"
    assert nginx_env["OTAKUNEKO_TLS_KEYFILE"] == "/run/preview-tls/localhost-key.pem"
    assert "OTAKUNEKO_CLOUD_PREVIEW" not in nginx_env

    nginx_mounts = {mount["target"]: mount for mount in services["nginx"]["volumes"]}
    for target, filename in (
        ("/run/preview-tls/localhost.pem", "localhost.pem"),
        ("/run/preview-tls/localhost-key.pem", "localhost-key.pem"),
    ):
        mount = nginx_mounts[target]
        assert mount["type"] == "bind" and mount["read_only"] is True
        assert str(mount["source"]).replace("\\", "/").endswith(".local/tls/" + filename)
    # The production bind mounts are still present alongside the preview mkcert files.
    assert "/etc/nginx/cloud/entrypoint.sh" in nginx_mounts
    assert "/etc/letsencrypt" in nginx_mounts

    postgres_mounts = {mount["target"]: mount for mount in services["postgres"]["volumes"]}
    assert postgres_mounts["/var/lib/postgresql/data"]["source"] == "cloud-preview-pgdata"
    backend_mounts = {mount["target"]: mount for mount in services["backend"]["volumes"]}
    assert backend_mounts["/data/attachments"]["source"] == "cloud-preview-attachments"
    volumes = preview_config["volumes"]
    assert "cloud-preview-pgdata" in volumes and "cloud-preview-attachments" in volumes
    assert "pgdata" not in volumes and "attachments" not in volumes
    serialized = json.dumps(preview_config)
    assert "/srv/otakuneko" not in serialized
    assert "otakuneko-cloud_pgdata" not in serialized


def test_preview_port_override_updates_listeners_and_origin(
    compose_cli: None, synthetic_env: dict[str, str], tmp_path: Path
) -> None:
    values = dict(synthetic_env)
    # Production-style values must not leak into preview listeners or origin.
    values["OTAKUNEKO_NGINX_HTTP_PORT"] = "80"
    values["OTAKUNEKO_NGINX_HTTPS_PORT"] = "443"
    values["OTAKUNEKO_PREVIEW_HTTP_PORT"] = "18080"
    values["OTAKUNEKO_PREVIEW_HTTPS_PORT"] = "18443"
    env_file = _write_env_file(tmp_path / "preview-ports.env", values)
    config = _compose_config(env_file, [COMPOSE_PROD, COMPOSE_PREVIEW])
    ports = config["services"]["nginx"]["ports"]
    assert {(port["host_ip"], str(port["published"]), int(port["target"])) for port in ports} == {
        ("127.0.0.1", "18080", 80),
        ("127.0.0.1", "18443", 443),
    }
    origin = "https://localhost:18443"
    for service in ("backend", "mcp-personal", "nginx"):
        assert _env(config, service)["OTAKUNEKO_PUBLIC_ORIGIN"] == origin, service
    for name in MCP_SIDECARS:
        assert _env(config, name)["OTAKUNEKO_MCP_ISSUER_URL"] == origin, name


# ---------------------------------------------------------------------------
# Nginx template / snippets / entrypoint / Certbot (static text checks)
# ---------------------------------------------------------------------------


def _locations(template: str) -> dict[tuple[str, str], str]:
    pattern = re.compile(r"location\s+((?:=|~|\^~)\s+)?(\S+)\s*\{([^}]*)\}", re.DOTALL)
    return {
        ((match.group(1) or "").strip(), match.group(2)): match.group(3)
        for match in pattern.finditer(template)
    }


def test_nginx_rate_limit_zones_and_route_split() -> None:
    template = _read(NGINX_TEMPLATE)
    zones = dict(
        re.findall(
            r"limit_req_zone\s+\$binary_remote_addr\s+zone=(\w+):\d+m\s+rate=([^;]+);",
            template,
        )
    )
    assert zones["auth_zone"] == "5r/m"
    assert zones["trial_redeem_zone"] == "5r/m"
    assert zones["probe_zone"] == "2r/s"
    assert re.fullmatch(r"\d+r/s", zones["api_zone"])
    assert "limit_req_status 429;" in template
    locations = _locations(template)
    for path in (
        "/api/v2/auth/register",
        "/api/v2/auth/login",
        "/api/v2/auth/password/recover",
    ):
        body = locations[("=", path)]
        assert "limit_req zone=auth_zone burst=5 nodelay;" in body, path
        assert "include /etc/nginx/snippets/proxy_headers.conf;" in body, path
        assert "proxy_pass $otakuneko_backend;" in body, path
    redeem = locations[("=", "/api/v2/trial/redeem")]
    assert "limit_req zone=trial_redeem_zone burst=3 nodelay;" in redeem
    assert "proxy_pass $otakuneko_backend;" in redeem
    assert "proxy_pass $otakuneko_backend;" in redeem
    api = locations[("", "/api/v2/")]
    assert "limit_req zone=api_zone burst=60 nodelay;" in api
    assert "proxy_pass $otakuneko_backend;" in api
    for path in ("/healthz", "/readyz"):
        body = locations[("=", path)]
        assert "limit_req zone=probe_zone burst=4 nodelay;" in body
        assert "proxy_pass $otakuneko_backend;" in body, path
        assert "proxy_headers.conf" in body, path
    frontend = locations[("", "/")]
    assert "proxy_pass $otakuneko_frontend;" in frontend
    assert "otakuneko_backend" not in frontend
    # Only the documented API, probe and SSE locations may reach the backend.
    backend_locations = {
        key for key, body in locations.items() if "proxy_pass $otakuneko_backend;" in body
    }
    assert backend_locations == {
        ("=", "/api/v2/auth/register"),
        ("=", "/api/v2/auth/login"),
        ("=", "/api/v2/auth/password/recover"),
        ("=", "/api/v2/trial/redeem"),
        ("=", "/api/v2/agent/events"),
        ("=", "/healthz"),
        ("=", "/readyz"),
        ("~", "^/api/v2/agent/sessions/[^/]+/runs/[^/]+/events$"),
        ("~", "^/api/v2/agent/sessions/[^/]+/runs/[^/]+/inspector/events$"),
        ("", "/api/v2/"),
    }


def test_nginx_overwrites_trusted_headers_and_clears_forwarding_headers() -> None:
    template = _read(NGINX_TEMPLATE)
    snippet = _read(NGINX_PROXY_HEADERS)
    headers = {
        name: value.strip()
        for name, value in re.findall(r"proxy_set_header\s+(\S+)\s+([^;]+);", snippet)
    }
    assert headers["Host"] == "$otakuneko_upstream_host"
    assert headers["X-Otakuneko-Proxy-Secret"] == "$otakuneko_proxy_secret"
    assert headers["X-Otakuneko-Client-Ip"] == "$remote_addr"
    for name in (
        "X-Real-IP",
        "X-Client-IP",
        "X-Forwarded-For",
        "X-Forwarded-Host",
        "X-Forwarded-Port",
        "X-Forwarded-Proto",
        "X-Forwarded-Server",
        "Forwarded",
        "X-Otakuneko-Client-Address",
        "X-Otakuneko-Frontend-Proxy-Secret",
        "X-Otakuneko-Forwarded-By",
        "Proxy",
    ):
        assert headers[name] == '""', f"{name} must be cleared"
    assert "proxy_http_version 1.1;" in snippet
    assert 'proxy_set_header Connection "";' in snippet
    assert 'set $otakuneko_upstream_host "${OTAKUNEKO_UPSTREAM_HOST}";' in template
    assert 'set $otakuneko_proxy_secret "${OTAKUNEKO_REVERSE_PROXY_SECRET}";' in template
    assert "return 301 https://${OTAKUNEKO_UPSTREAM_HOST}$request_uri;" in template
    combined = template + "\n" + snippet
    assert "$proxy_add_x_forwarded_for" not in combined
    assert "$http_x_forwarded" not in combined
    assert "$http_x_real_ip" not in combined


def test_nginx_gzip_and_hashed_static_cache_preserve_sse_and_trust_boundaries() -> None:
    template = _read(NGINX_TEMPLATE)
    locations = _locations(template)
    static = locations[("^~", "/_next/static/")]
    assert "proxy_pass $otakuneko_frontend;" in static
    assert 'add_header Cache-Control "public, max-age=31536000, immutable";' in static
    assert "otakuneko_backend" not in static
    for cleared in ("X-Otakuneko-Proxy-Secret", "X-Otakuneko-Client-Ip", "X-Otakuneko-Frontend-Proxy-Secret", "Forwarded"):
        assert re.search(r'proxy_set_header\s+' + re.escape(cleared) + r'\s+"";', static), cleared
    assert "proxy_cache " not in template or "proxy_cache off;" in template
    assert "gzip on;" in template
    for content_type in ("application/json", "text/css", "application/javascript", "image/svg+xml"):
        assert content_type in template
    # The long-lived SSE snippet explicitly opts out of the server-level gzip.
    assert "gzip off;" in _read(NGINX_SSE)
    # Logout/cookie scope: the immutable location is only a GET/HEAD static tree,
    # never an /api path and never the Next.js HTML/RSC shell.
    assert "/_next/static/" in template and "immutable" in static
    assert "_next/static" not in locations[("", "/")]


def test_nginx_sse_locations_disable_buffering_and_cache() -> None:
    template = _read(NGINX_TEMPLATE)
    sse = _read(NGINX_SSE)
    assert "include /etc/nginx/snippets/proxy_headers.conf;" in sse
    assert "proxy_buffering off;" in sse
    assert "proxy_cache off;" in sse
    assert "add_header X-Accel-Buffering no always;" in sse
    assert "proxy_read_timeout 3600s;" in sse
    locations = _locations(template)
    sse_keys = (
        ("=", "/api/v2/agent/events"),
        ("~", "^/api/v2/agent/sessions/[^/]+/runs/[^/]+/events$"),
        ("~", "^/api/v2/agent/sessions/[^/]+/runs/[^/]+/inspector/events$"),
    )
    for key in sse_keys:
        body = locations[key]
        assert "include /etc/nginx/snippets/sse_proxy.conf;" in body, key
        assert "proxy_pass $otakuneko_backend;" in body, key
    # SSE locations must not inherit the general API burst limit.
    for key in sse_keys:
        assert "limit_req" not in locations[key], key


def test_nginx_entrypoint_tls_bootstrap_and_validation_static_contract() -> None:
    entrypoint = _read(NGINX_ENTRYPOINT)
    bootstrap = _read(NGINX_BOOTSTRAP_TEMPLATE)
    assert "set -eu" in entrypoint
    assert "envsubst" in entrypoint
    assert "OTAKUNEKO_UPSTREAM_HOST" in entrypoint
    assert "${OTAKUNEKO_UPSTREAM_HOST} ${OTAKUNEKO_REVERSE_PROXY_SECRET}" in entrypoint
    assert "bootstrap-http.conf.template" in entrypoint
    assert "default.conf.template" in entrypoint
    assert "/etc/letsencrypt/live/$CERT_NAME/fullchain.pem" in entrypoint
    assert "OTAKUNEKO_TLS_CERTFILE" in entrypoint and "OTAKUNEKO_TLS_KEYFILE" in entrypoint
    assert "https://*) AUTHORITY=" in entrypoint
    assert "URL-safe/hex characters only" in entrypoint
    assert "openssl" not in entrypoint.lower()
    assert "nginx -s reload" in entrypoint
    assert "exec /docker-entrypoint.sh nginx -g 'daemon off;'" in entrypoint
    assert "listen 80 default_server;" in bootstrap
    assert "root /var/www/certbot;" in bootstrap
    assert "return 503" in bootstrap
    assert "ssl_certificate" not in bootstrap
    assert "listen 443 ssl default_server;" in _read(NGINX_TEMPLATE)
    assert "ssl_certificate /etc/nginx/tls/fullchain.pem;" in _read(NGINX_TEMPLATE)
    assert "/.well-known/acme-challenge/" in _read(NGINX_TEMPLATE)


def test_certbot_renewal_and_initial_issuance_helpers() -> None:
    renew = _read(RENEW_SCRIPT)
    issue = _read(ISSUE_SCRIPT)
    assert "certbot renew --webroot --webroot-path /var/www/certbot" in renew
    assert "sleep 43200" in renew
    assert "trap 'exit 0' TERM INT" in renew
    assert "certonly" in issue
    assert "--webroot --webroot-path /var/www/certbot" in issue
    assert "--cert-name" in issue and "--domain" in issue
    assert "--agree-tos" in issue and "--non-interactive" in issue
    assert "compose up -d --no-deps nginx" in issue
    assert "--entrypoint certbot certbot certonly" in issue
    assert "compose restart nginx" in issue
    assert "OTAKUNEKO_CERTBOT_EMAIL" in issue and "OTAKUNEKO_PUBLIC_ORIGIN" in issue
    scan = issue + renew + _read(RENEW_SCRIPT) + _read(COMPOSE_PROD)
    assert "docker.sock" not in scan
    assert "/etc/letsencrypt" in scan


# ---------------------------------------------------------------------------
# Dockerfiles, .dockerignore, and server.mjs guard
# ---------------------------------------------------------------------------


def test_backend_dockerfile_installs_locked_cloud_extras_and_runs_as_non_root() -> None:
    dockerfile = _read(REPO_ROOT / "backend" / "business" / "Dockerfile")
    assert "uv sync --locked --no-dev" in dockerfile
    assert "--no-editable" in dockerfile
    assert "--extra postgresql" in dockerfile
    assert "--extra mcp" in dockerfile
    assert "COPY business/pyproject.toml business/uv.lock ./" in dockerfile
    assert "COPY src /app/src" in dockerfile
    assert "COPY migrations /app/migrations" in dockerfile
    assert "useradd --system --uid 10001" in dockerfile
    assert "USER appuser" in dockerfile
    assert "mkdir -p /data/attachments" in dockerfile
    assert 'CMD ["otakuneko-backend"]' in dockerfile
    # Both console scripts must come from the same built backend wheel.
    pyproject = _read(REPO_ROOT / "backend" / "business" / "pyproject.toml")
    assert 'otakuneko-backend = "otakuneko_backend.http_api:main"' in pyproject
    assert 'otakuneko-mcp = "otakuneko_backend.mcp.server:main"' in pyproject
    assert "argon2-cffi" in pyproject
    assert "mcp = [" in pyproject and "postgresql = [" in pyproject


def test_frontend_dockerfile_and_server_keep_https_local_and_gate_plain_http() -> None:
    dockerfile = _read(REPO_ROOT / "frontend" / "dockerfile")
    server = _read(REPO_ROOT / "frontend" / "server.mjs")
    assert "OTAKUNEKO_FRONTEND_PLAIN_HTTP_BEHIND_PROXY=false" in dockerfile
    assert "OTAKUNEKO_FRONTEND_PLAIN_HTTP_BEHIND_PROXY=true" not in dockerfile
    assert 'CMD ["node", "server.mjs", "--hostname", "0.0.0.0", "--port", "3000"]' in dockerfile
    assert "OTAKUNEKO_FRONTEND_PLAIN_HTTP_BEHIND_PROXY" in server
    assert "cannot be combined with OTAKUNEKO_FRONTEND_TLS_* files" in server
    assert "Refusing plain HTTP on a non-loopback hostname" in server
    assert (
        "OTAKUNEKO_FRONTEND_TLS_CERTFILE" in server and "OTAKUNEKO_FRONTEND_TLS_KEYFILE" in server
    )
    assert "https.createServer(" in server and "http.createServer(handleRequest)" in server


def test_dockerignores_exclude_local_artifacts_and_keep_build_inputs() -> None:
    backend_ignore = _read(REPO_ROOT / "backend" / ".dockerignore")
    frontend_ignore = _read(REPO_ROOT / "frontend" / ".dockerignore")
    backend_lines = {
        line.strip()
        for line in backend_ignore.splitlines()
        if line.strip() and not line.startswith("#")
    }
    frontend_lines = {
        line.strip()
        for line in frontend_ignore.splitlines()
        if line.strip() and not line.startswith("#")
    }
    assert {".venv", "tests", "benchmarks", "scripts", ".git", ".artifacts"} <= backend_lines
    assert {"node_modules", ".next", ".git"} <= frontend_lines
    for keep in ("business/uv.lock", "src", "migrations", "business/pyproject.toml"):
        assert keep not in backend_lines, keep
    for keep in ("src", "package.json", "pnpm-lock.yaml", "server.mjs", "next.config.ts"):
        assert keep not in frontend_lines, keep


def _usable_posix_shell() -> str | None:
    candidates = [shutil.which("sh"), shutil.which("bash")]
    if os.name == "nt":
        # The system32 bash.exe is a WSL launcher; use Git Bash when present.
        candidates += [
            r"C:\Program Files\Git\bin\bash.exe",
            r"C:\Program Files\Git\usr\bin\sh.exe",
        ]
    for candidate in candidates:
        if not candidate or not Path(candidate).is_file():
            continue
        try:
            probe = subprocess.run(
                [candidate, "-c", "exit 0"],
                capture_output=True,
                text=True,
                timeout=20,
            )
        except (OSError, subprocess.SubprocessError):
            continue
        if probe.returncode == 0:
            return candidate
    return None


def test_shell_and_node_scripts_parse_when_runtimes_are_available() -> None:
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is unavailable")
    completed = subprocess.run(
        [node, "--check", (REPO_ROOT / "frontend" / "server.mjs").as_posix()],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert completed.returncode == 0, completed.stderr
    shell = _usable_posix_shell()
    if shell is None:
        pytest.skip("no POSIX shell is available for sh -n")
    for script in (NGINX_ENTRYPOINT, ISSUE_SCRIPT, RENEW_SCRIPT):
        checked = subprocess.run(
            [shell, "-n", script.as_posix()],
            capture_output=True,
            text=True,
            timeout=30,
        )
        assert checked.returncode == 0, f"{script.name}: {checked.stderr}"


def _free_tcp_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _node_stub_server_tree(tmp_path: Path) -> Path:
    """Copy server.mjs beside a tiny `next` stub so its HTTP guard can run offline."""
    stub_package = tmp_path / "node_modules" / "next"
    stub_package.mkdir(parents=True)
    (stub_package / "package.json").write_text(
        '{"name":"next","version":"0.0.0-stub","type":"module","main":"index.js"}',
        encoding="utf-8",
    )
    (stub_package / "index.js").write_text(
        "export default function next() {\n"
        "  return {\n"
        "    async prepare() {},\n"
        "    getRequestHandler() {\n"
        "      return (request, response) => {\n"
        "        response.statusCode = 200;\n"
        "        response.setHeader('content-type', 'text/plain');\n"
        "        response.end('stub-next-ok');\n"
        "      };\n"
        "    },\n"
        "    getUpgradeHandler() { return () => {}; },\n"
        "  };\n"
        "}\n",
        encoding="utf-8",
    )
    script = tmp_path / "server.mjs"
    shutil.copyfile(REPO_ROOT / "frontend" / "server.mjs", script)
    return script


def _stop_process(process: subprocess.Popen[str]) -> None:
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=10)
    for stream in (process.stdout, process.stderr):
        if stream is not None:
            with contextlib.suppress(OSError):
                stream.close()


def _drain_stream(stream: Any, lines: queue.Queue[str]) -> None:
    try:
        for line in iter(stream.readline, ""):
            lines.put(line)
    except (OSError, ValueError):
        pass


def _spawn_node_server(
    script: Path, args: list[str], extra_env: dict[str, str], ready_marker: str
) -> tuple[subprocess.Popen[str], str]:
    node = shutil.which("node")
    assert node is not None
    env = {
        key: value for key, value in os.environ.items() if not key.startswith("OTAKUNEKO_FRONTEND_")
    }
    env["NODE_ENV"] = "production"
    env.update(extra_env)
    process = subprocess.Popen(
        [node, str(script), *args],
        cwd=str(script.parent),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    lines: queue.Queue[str] = queue.Queue()
    assert process.stdout is not None and process.stderr is not None
    for stream in (process.stdout, process.stderr):
        threading.Thread(target=_drain_stream, args=(stream, lines), daemon=True).start()
    seen: list[str] = []
    deadline = time.monotonic() + 20
    try:
        while time.monotonic() < deadline:
            if process.poll() is not None:
                time.sleep(0.1)
                while not lines.empty():
                    seen.append(lines.get_nowait())
                raise AssertionError(
                    f"frontend server exited early ({process.returncode}): {''.join(seen)}"
                )
            try:
                line = lines.get(timeout=0.2)
            except queue.Empty:
                continue
            seen.append(line)
            if ready_marker in line:
                return process, "".join(seen)
        raise AssertionError(f"frontend server did not become ready: {''.join(seen)}")
    except Exception:
        _stop_process(process)
        raise


def _http_get_text(port: int, *, tls: bool = False) -> str:
    handlers: list[Any] = [urllib.request.ProxyHandler({})]
    if tls:
        handlers.append(urllib.request.HTTPSHandler(context=ssl._create_unverified_context()))
    opener = urllib.request.build_opener(*handlers)
    scheme = "https" if tls else "http"
    with opener.open(f"{scheme}://127.0.0.1:{port}/", timeout=10) as response:
        return str(response.read().decode("utf-8"))


def _write_self_signed_cert(cert_path: Path, key_path: Path) -> None:
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import NameOID

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")])
    now = datetime.now(UTC)
    certificate = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=5))
        .not_valid_after(now + timedelta(days=1))
        .add_extension(
            x509.SubjectAlternativeName(
                [x509.DNSName("localhost"), x509.IPAddress(ipaddress.IPv4Address("127.0.0.1"))]
            ),
            critical=False,
        )
        .sign(key, hashes.SHA256())
    )
    key_path.write_bytes(
        key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.TraditionalOpenSSL,
            encryption_algorithm=serialization.NoEncryption(),
        )
    )
    cert_path.write_bytes(certificate.public_bytes(serialization.Encoding.PEM))


def test_server_mjs_plain_http_flag_guard_and_local_https_preservation(tmp_path: Path) -> None:
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is unavailable")
    script = _node_stub_server_tree(tmp_path)
    base_env = {
        key: value for key, value in os.environ.items() if not key.startswith("OTAKUNEKO_FRONTEND_")
    }
    base_env["NODE_ENV"] = "production"

    def run_guard(extra_env: dict[str, str]) -> subprocess.CompletedProcess[str]:
        env = dict(base_env)
        env.update(extra_env)
        return subprocess.run(
            [node, str(script), "--hostname", "0.0.0.0", "--port", str(_free_tcp_port())],
            cwd=str(script.parent),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=20,
        )

    # Fail closed: plain HTTP on a non-loopback bind requires the explicit flag.
    for value in ("", "false"):
        extra = {"OTAKUNEKO_FRONTEND_PLAIN_HTTP_BEHIND_PROXY": value} if value else {}
        failed = run_guard(extra)
        assert failed.returncode != 0
        assert "Refusing plain HTTP on a non-loopback hostname" in failed.stderr
    invalid = run_guard({"OTAKUNEKO_FRONTEND_PLAIN_HTTP_BEHIND_PROXY": "yes"})
    assert invalid.returncode != 0
    assert "must be true or false" in invalid.stderr

    # Explicit cloud-internal mode: plain HTTP binds 0.0.0.0 and serves behind the proxy.
    port = _free_tcp_port()
    process, _ = _spawn_node_server(
        script,
        ["--hostname", "0.0.0.0", "--port", str(port)],
        {"OTAKUNEKO_FRONTEND_PLAIN_HTTP_BEHIND_PROXY": "true"},
        f"ready at http://0.0.0.0:{port} (plain HTTP behind trusted proxy)",
    )
    try:
        assert _http_get_text(port) == "stub-next-ok"
    finally:
        _stop_process(process)

    try:
        cert_path = tmp_path / "localhost.pem"
        key_path = tmp_path / "localhost-key.pem"
        _write_self_signed_cert(cert_path, key_path)
    except ImportError:
        pytest.skip("cryptography is unavailable to generate the test TLS pair")
    conflict = run_guard(
        {
            "OTAKUNEKO_FRONTEND_PLAIN_HTTP_BEHIND_PROXY": "true",
            "OTAKUNEKO_FRONTEND_TLS_CERTFILE": str(cert_path),
            "OTAKUNEKO_FRONTEND_TLS_KEYFILE": str(key_path),
        }
    )
    assert conflict.returncode != 0
    assert "cannot be combined with OTAKUNEKO_FRONTEND_TLS_* files" in conflict.stderr

    # Local TLS behaviour is preserved: explicit cert/key still serves HTTPS.
    tls_port = _free_tcp_port()
    tls_process, _ = _spawn_node_server(
        script,
        ["--hostname", "127.0.0.1", "--port", str(tls_port)],
        {
            "OTAKUNEKO_FRONTEND_TLS_CERTFILE": str(cert_path),
            "OTAKUNEKO_FRONTEND_TLS_KEYFILE": str(key_path),
        },
        f"ready at https://localhost:{tls_port}",
    )
    try:
        assert _http_get_text(tls_port, tls=True) == "stub-next-ok"
    finally:
        _stop_process(tls_process)
