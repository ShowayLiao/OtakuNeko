"""Static contract assertions for the RFC-06 delivery slice.

These tests read repository files only. They do NOT run Docker, Compose, k6,
curl, backup/restore, or any release/rollback script, and they do not claim
runtime verification. Every assertion is a static configuration/contract check.
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github" / "workflows" / "cloud-release.yml"
RELEASE = ROOT / "deploy" / "cloud" / "release.sh"
ROLLBACK = ROOT / "deploy" / "cloud" / "rollback.sh"
SMOKE = ROOT / "deploy" / "cloud" / "smoke.sh"
LOADTEST = ROOT / "deploy" / "cloud" / "loadtest.js"
RUNBOOK = ROOT / "docs" / "runbooks" / "cloud-operations.md"
REPORT = ROOT / "docs" / "reports" / "Cloud-RFC06-Implementation-2026-12-22.md"
COMPOSE = ROOT / "compose.cloud.yml"
ENV_EXAMPLE = ROOT / ".env.cloud.example"
NGINX_TEMPLATE = ROOT / "deploy" / "nginx" / "templates" / "default.conf.template"
CERTBOT_README = ROOT / "deploy" / "certbot" / "README.md"
CERTBOT_ISSUE = ROOT / "deploy" / "certbot" / "issue-initial.sh"
BACKUP = ROOT / "deploy" / "cloud" / "backup.sh"
VERIFY_RESTORE = ROOT / "deploy" / "cloud" / "verify-restore.sh"
DB_CHECKS = ROOT / "deploy" / "cloud" / "lib" / "db_checks.sh"


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def job_block(workflow: str, job_id: str) -> str:
    """Return the YAML text for one top-level job under jobs:."""
    marker = "\n  " + job_id + ":\n"
    start = workflow.index(marker)
    tail = workflow[start + 1 :]
    match = re.search(r"\n  [a-z][a-z0-9-]*:\n", tail)
    return tail if match is None else tail[: match.start() + 1]


def test_release_workflow_is_gated_and_immutable() -> None:
    text = read(WORKFLOW)
    assert "name: cloud-release" in text
    assert "pull_request:" in text
    assert "workflow_dispatch:" in text
    assert re.search(r"push:\n\s+branches:\n\s+- main", text)
    assert "&cloud-release-paths" not in text and "*cloud-release-paths" not in text

    harness = job_block(text, "harness-offline")
    assert "uv sync --locked" in harness
    assert "scripts/check.py --batch Batch10" in harness
    assert "scripts/core_smoke.py --scenario full" in harness
    assert "scripts/evaluate.py --suite offline" in harness
    assert "--fail-on-regression" in harness

    business = job_block(text, "business-offline")
    assert "image: postgres:16" in business
    assert "POSTGRES_DB: otakuneko_test" in business
    assert "uv sync --locked --extra postgresql" in business
    assert "OTAKUNEKO_TEST_POSTGRES_DSN" in business
    assert "scripts/check_backend.py" in business
    assert "--work-package Batch11-B" in business
    assert "--require-postgres" in business

    frontend = job_block(text, "frontend-quality")
    for command in ("pnpm install --frozen-lockfile", "pnpm lint", "pnpm typecheck", "pnpm test", "pnpm build"):
        assert command in frontend
    assert frontend.index("pnpm typecheck") < frontend.index("pnpm test") < frontend.index("pnpm build")

    deploy = job_block(text, "deploy-config")
    assert "../deploy/tests" in deploy

    publish = job_block(text, "publish-images")
    assert "github.event_name == 'workflow_dispatch'" in publish
    assert "github.ref == 'refs/heads/main'" in publish
    assert "github.ref_protected == true" in publish
    assert "github.event_name == 'push'" in publish
    assert "packages: write" in publish
    assert "contents: read" in publish
    assert "name: cloud-release" in publish
    assert "docker/login-action@v3" in publish
    assert "registry: ghcr.io" in publish
    assert "docker/build-push-action@v6" in publish
    assert publish.count("provenance: mode=max") == 2
    assert "vars.CLOUD_RELEASE_ENABLED == 'true' &&" in publish
    assert "github.ref_protected == true &&" in publish
    assert "cloud-images.json" in publish
    assert publish.count("push: true") == 2
    assert publish.count("sbom: true") == 2
    assert 'tag="sha-${GITHUB_SHA}"' in publish
    assert "ghcr.io/${owner}/otakuneko-backend:${tag}" in publish
    assert "ghcr.io/${owner}/otakuneko-frontend:${tag}" in publish
    for gate in (
        "harness-offline",
        "harness-benchmark",
        "harness-context-benchmark",
        "business-offline",
        "frontend-quality",
        "deploy-config",
    ):
        assert "- " + gate in publish
    assert ":latest" not in text
    assert "release.sh" not in text and "rollback.sh" not in text
    assert "docker compose" not in text and "up -d" not in text

    validate = job_block(text, "validate-images")
    assert "github.event_name == 'pull_request'" in validate
    assert validate.count("load: true") == 2
    assert "docker run --rm --network none" in validate
    assert validate.count("push: false") == 2
    assert "docker/login-action" not in validate
    assert "packages: write" not in validate
    assert "contents: read" in validate


def test_release_script_contract() -> None:
    text = read(RELEASE)
    assert text.startswith("#!/usr/bin/env bash")
    assert "set -Eeuo pipefail" in text and "umask 077" in text
    assert "bash -x" in text and "set -x" not in text.replace("set -x is not used", "")
    assert "deploy" in text and "full lowercase 40-hex" in text
    for needle in (
        'stat -c \'%a\' "$ENV_FILE"',
        '[ "$mode" = "600" ]',
        "OTAKUNEKO_CLOUD_PREVIEW must not be enabled",
        '"server_multi_user"',
        "OTAKUNEKO_HARNESS_DB_BACKEND",
        "must not publish host ports",
        "config --format json",
        "ghcr\\.io",
        "OTAKUNEKO_SOURCE_CREDENTIAL_KEY",
        "OTAKUNEKO_ACCOUNT_CREDENTIAL_KEY",
        "OTAKUNEKO_WEB_RETRIEVAL_KEY",
        "OTAKUNEKO_INVITE_TOKEN_SECRET",
        "OTAKUNEKO_TRIAL_MODEL_API_KEY",
    ):
        assert needle in text, needle
    assert 'source "$ENV_FILE"' not in text and '. "$ENV_FILE"' not in text
    assert "compose-rendered.json" in text and '>"$rendered"' in text
    assert 'bash "$SCRIPT_DIR/backup.sh"' in text
    assert "pre-upgrade backup failed" in text and "BEFORE changing images" in text
    assert "manifest" in text and '"complete"' in text
    backup_pos = text.index("\nrun_backup\n")
    pull_pos = text.index("\npull_images\n")
    env_update_call = text.index('update_env_images "$NEW_BACKEND_REF"')
    up_call = text.index("up -d --no-deps backend mcp-media")
    assert backup_pos < pull_pos < env_update_call < up_call
    assert "pull backend frontend" in text
    assert "ensure_previous_image" in text
    guard_call = text.index('validate_migrations_expand_only "$PREV_BACKEND_REF"')
    assert guard_call < env_update_call
    for needle in ("DROP", "TRUNCATE", "DELETE", "RENAME", "Expand"):
        assert needle in text
    ready_call = text.index("if ! wait_readyz; then")
    smoke_call = text.index("run_smoke\n\nsay \"step 7/7")
    state_call = text.index('write_state "$NEW_SHA"')
    assert up_call < ready_call < smoke_call < state_call
    assert "run_live_db_checks" in text and "db_checks.sh" in text
    assert "smoke.sh" in text
    assert "CURRENT_SHA" in text and "PREVIOUS_SHA" in text
    assert "flock -n 9" in text and "mktemp" in text and "chmod 600" in text
    for secret in ("OTAKUNEKO_POSTGRES_PASSWORD", "OTAKUNEKO_REVERSE_PROXY_SECRET", "OTAKUNEKO_TRIAL_MODEL_API_KEY"):
        usages = [line for line in text.splitlines() if secret in line and not line.strip().startswith("#")]
        assert all("read_env_value" not in line and "printf" not in line for line in usages), secret


def test_rollback_script_contract() -> None:
    text = read(ROLLBACK)
    assert text.startswith("#!/usr/bin/env bash")
    assert "set -Eeuo pipefail" in text and "umask 077" in text
    assert "full lowercase 40-hex git sha" in text
    assert "OTAKUNEKO_CLOUD_VERIFY_FILE" in text and "/etc/otakuneko/cloud-verify.env" in text
    assert 'stat -c \'%a\' "$VERIFY_FILE"' in text
    assert '[ "$mode" = "600" ]' in text
    for line in text.splitlines():
        if "VERIFY_PASSWORD" in line and not line.strip().startswith("#"):
            assert "printf" not in line and "echo" not in line and "say " not in line
    assert 'http_request POST /api/v2/auth/login' in text
    assert 'expect_header login set-cookie httponly' in text
    assert 'expect_header login set-cookie secure' in text
    assert 'http_request GET /api/v2/me me "$jar"' in text
    assert 'http_request GET /api/v2/trial/status trial_status "$jar"' in text
    assert "d['spent_micro'] + d['reserved_micro'] <= d['granted_micro']" in text
    assert "d['available_micro'] == max(0, d['granted_micro'] - d['spent_micro'] - d['reserved_micro'])" in text
    assert "FROM public.trial_accounts" in text and "FROM public.password_credentials" in text
    assert "FROM public.library_items" in text
    assert "/api/v2/library/items?limit=100" in text
    assert "rollback canary has no seeded library item" in text
    assert "does not match PostgreSQL trial_accounts" in text
    assert "capture_table_counts" in text and "lost rows" in text and "after < before" in text
    assert 'db_checks.sh" "${args[@]}"' in text
    assert 'run_live_db_checks "pre"' in text and 'run_live_db_checks "post"' in text
    assert "migration table" in text and "regressed after rollback" in text
    assert 'http_request DELETE /api/v2/auth/session logout' in text
    assert 'expect_status me_after_logout 401' in text
    assert "SMOKE_MODE=health" in text
    assert "assert_running_image backend" in text and "assert_running_image frontend" in text
    assert "wait_readyz" in text
    state_call = text.index('write_state "$TARGET_SHA"')
    verify_call = text.index("verify_login_data_and_trial\n")
    assert verify_call < state_call
    assert "PASS rollback sha=$TARGET_SHA verified (login, data, trial balance)" in text


def test_smoke_script_static_safety() -> None:
    text = read(SMOKE)
    assert text.startswith("#!/usr/bin/env bash")
    assert "set -Eeuo pipefail" in text and "umask 077" in text
    assert "SMOKE_MODE" in text and "health|synthetic" in text
    for path in ("/healthz", "/readyz", "/api/v2/auth/bootstrap", "/api/v2/me"):
        assert path in text
    assert "d.get('status') == 'ok'" in text
    assert "d == {'status': 'ok'}" in text
    assert "d.get('mode') == 'server_multi_user'" in text
    assert "expect_status unauth_me 401" in text
    assert '[ "${SMOKE_ALLOW_SYNTHETIC:-}" = "1" ]' in text
    assert "synthetic mode requires SMOKE_ALLOW_SYNTHETIC=1" in text
    assert "synthetic mode requires open registration" in text
    assert "isolated" in text.lower()
    for needle in (
        "POST /api/v2/auth/register",
        "POST /api/v2/library/media",
        "POST /api/v2/library/items",
        'PUT "/api/v2/progress/$media_id"',
        "POST /api/v2/plans",
        "POST /api/v2/trial/redeem",
        "/api/v2/agent/models/check",
        "{'schema_version': '1.0', 'model': {'mode': 'managed_trial'}}",
        "DELETE /api/v2/auth/session",
        "POST /api/v2/auth/login",
        "text/event-stream",
        "X-Accel-Buffering",
    ):
        assert needle in text, needle
    assert "X-Model-Credential" not in text and "x-model-credential" not in text
    assert "/runs" not in text and "/chat/completions" not in text and "api.deepseek.com" not in text
    assert "never sends a BYOK credential" in text
    assert "SMOKE_TRIAL_CODE" in text
    assert "--proto '=https'" in text and "--tlsv1.2" in text
    for bad in ("--insecure", " -k ", "curl -k", "--ciphers"):
        assert bad not in text
    assert "CURL_CA_BUNDLE" in text
    assert "trap cleanup EXIT" in text and "chmod 700" in text
    assert "recovery code" in text.lower()


def test_loadtest_static_contract() -> None:
    text = read(LOADTEST)
    assert "NOT executed" in text
    assert "NOT measured results" in text
    assert "isolated pre-release" in text.lower()
    assert "envString('K6_LEVELS', '10,25,50')" in text
    assert "stream_' + level" in text and "reads_' + level" in text
    assert "executor: 'constant-vus'" in text
    assert "K6_SSE_FIXTURE_URL" in text
    assert "K6_SSE_MODE" in text and "fixture" in text and "app" in text
    assert "text/event-stream" in text and "timings.waiting" in text and "timings.duration" in text
    assert "event: run.event" in text
    assert "managed_trial" in text and "offline mock model" in text
    assert "K6_BUSINESS_READ_PATHS_JSON" in text
    assert "'/api/v2/me'" in text and "'/api/v2/library/items?limit=20'" in text
    assert "'/api/v2/trial/status'" in text
    assert "K6_TRIAL_REDEEM_PATH" in text and "'/api/v2/trial/redeem'" in text
    assert "K6_REDEEM_USERS_JSON" in text and "K6_TRIAL_CODES_JSON" in text
    assert "K6_TRIAL_DEDUCT_MODE" in text and "K6_TRIAL_DEDUCT_FIXTURE_URL" in text
    assert "fixture: 'trial_deduct'" in text
    assert "trial_redeem" in text and "trial_deduct" in text
    assert "reserved_micro" in text and "spent_micro" in text and "granted_micro" in text
    assert "spent + reserved <= granted" in text
    for metric in ("sse_ttfb_ms", "sse_stream_ms", "business_read_ms", "trial_op_ms", "cloud_errors", "trial_errors", "sse_stream_errors", "business_read_errors"):
        assert metric in text, metric
    assert "summaryTrendStats" in text and "p(95)" in text and "p(99)" in text and "med" in text
    assert "THRESHOLDS.sse_ttfb_ms" in text and "p(95)<" in text and "p(99)<" in text
    assert "api.deepseek.com" not in text
    assert "X-Model-Credential" not in text
    assert "production" in text.lower()


def test_runbook_covers_rfc06_operations() -> None:
    text = read(RUNBOOK)
    for needle in (
        "/srv/otakuneko/pgdata",
        "/srv/otakuneko/attachments",
        ".env.cloud",
        "0600",
        "chmod 600",
        "OTAKUNEKO_SOURCE_CREDENTIAL_KEY",
        "OTAKUNEKO_ACCOUNT_CREDENTIAL_KEY",
        "OTAKUNEKO_WEB_RETRIEVAL_KEY",
        "OTAKUNEKO_INVITE_TOKEN_SECRET",
        "OTAKUNEKO_TRIAL_MODEL_API_KEY",
        "OTAKUNEKO_TMDB_READ_ACCESS_TOKEN",
        "OTAKUNEKO_BANGUMI_CLIENT_SECRET",
        "DNS",
        "issue-initial.sh",
        "deploy/certbot/README.md",
        "renew",
        "release.sh deploy",
        "rollback.sh",
        "backup.sh",
        "verify-restore.sh",
        "spent_micro + reserved_micro <= total_granted_micro",
        "otakuneko-backup.timer",
        "otakuneko-restore-verify.timer",
        "alerts.py",
        "cloud-verify.env",
        "loadtest.js",
        "10 / 25 / 50",
        "P50",
        "P95",
        "P99",
        "Owner",
        "授权",
        "NOT RUN",
    ):
        assert needle in text, needle
    for phrase in ("体验", "PG", "429", "5xx", "80%", "5 GB", "备份", "恢复"):
        assert phrase in text, phrase
    assert "未对生产" in text or "没有对生产" in text or "no production" in text.lower()


def test_assets_match_stack_and_ops_interfaces() -> None:
    compose = read(COMPOSE)
    env_example = read(ENV_EXAMPLE)
    nginx = read(NGINX_TEMPLATE)
    backup = read(BACKUP)
    db_checks = read(DB_CHECKS)
    release = read(RELEASE)
    rollback = read(ROLLBACK)
    workflow = read(WORKFLOW)

    keys = set()
    for line in env_example.splitlines():
        if line and not line.startswith("#") and "=" in line:
            keys.add(line.split("=", 1)[0].strip())
    for key in (
        "OTAKUNEKO_BACKEND_IMAGE",
        "OTAKUNEKO_FRONTEND_IMAGE",
        "OTAKUNEKO_PUBLIC_ORIGIN",
        "OTAKUNEKO_CERTBOT_EMAIL",
        "OTAKUNEKO_CERT_NAME",
        "OTAKUNEKO_POSTGRES_USER",
        "OTAKUNEKO_POSTGRES_DB",
        "OTAKUNEKO_POSTGRES_PASSWORD",
        "OTAKUNEKO_POSTGRES_DSN",
        "OTAKUNEKO_REVERSE_PROXY_SECRET",
        "OTAKUNEKO_HTTP_CURSOR_SECRET",
        "OTAKUNEKO_MCP_INTERNAL_SECRET",
        "OTAKUNEKO_ACCOUNT_CREDENTIAL_KEY",
        "OTAKUNEKO_SOURCE_CREDENTIAL_KEY",
        "OTAKUNEKO_WEB_RETRIEVAL_KEY",
        "OTAKUNEKO_INVITE_TOKEN_SECRET",
        "OTAKUNEKO_TRIAL_MODEL_API_KEY",
        "OTAKUNEKO_TRIAL_PROFILES_JSON",
    ):
        assert key in keys, key
        assert key in release

    for service in ("backend", "frontend", "postgres", "nginx", "certbot", "mcp-media", "mcp-bangumi", "mcp-tmdb", "mcp-personal"):
        assert re.search(r"^  " + re.escape(service) + r":$", compose, flags=re.M), service
    assert "OTAKUNEKO_BACKEND_IMAGE:?" in compose
    assert "OTAKUNEKO_FRONTEND_IMAGE:?" in compose
    assert "OTAKUNEKO_DEPLOYMENT_MODE: server_multi_user" in compose
    assert "OTAKUNEKO_HARNESS_DB_BACKEND: postgresql" in compose
    assert "OTAKUNEKO_DB_BACKEND: postgresql" in compose
    assert "name: otakuneko-cloud" in compose
    assert "ghcr.io/showayliao/otakuneko-backend:sha-replace-with-git-sha" in env_example
    assert "ghcr.io/showayliao/otakuneko-frontend:sha-replace-with-git-sha" in env_example
    assert "otakuneko-backend:" in workflow and "otakuneko-frontend:" in workflow
    assert "otakuneko-backend" in release and "otakuneko-frontend" in release
    assert "location = /healthz {" in nginx and "location = /readyz {" in nginx
    assert "proxy_pass $otakuneko_backend;" in nginx
    assert "--compose-file" in backup and "--env-file" in backup and "--postgres-service" in backup
    assert "collect-facts" in db_checks and "validate-facts" in db_checks and "live" in db_checks
    assert "sub.add_parser(" in db_checks and '"--compose-file"' in db_checks
    assert "--postgres-service" in db_checks and "--output" in db_checks
    assert 'db_checks.sh" "${args[@]}"' in release
    assert 'db_checks.sh" "${args[@]}"' in rollback
    assert "spent_micro + reserved_micro > total_granted_micro" in db_checks
    assert "wait_readyz" in release
    assert CERTBOT_ISSUE.is_file() and CERTBOT_README.is_file()
    certbot_readme = read(CERTBOT_README)
    assert "certbot" in certbot_readme.lower() and "webroot" in certbot_readme.lower()
    assert "compose" in read(CERTBOT_ISSUE)
    for path in (RELEASE, ROLLBACK, SMOKE, LOADTEST, BACKUP, VERIFY_RESTORE, DB_CHECKS, RUNBOOK):
        assert path.is_file() and path.stat().st_size > 500, path

def test_cloud_scripts_respect_python_bin():
    for name in ("release.sh", "rollback.sh"):
        script = (Path(__file__).parents[1] / "cloud" / name).read_text(encoding="utf-8")
        assert "python3 - " not in script
        assert '"$PYTHON_BIN" - ' in script


def test_cloud_provider_proxy_is_explicit_optional_backend_only_setting():
    compose = read(ROOT / "compose.cloud.yml")
    assert "OTAKUNEKO_PROVIDER_PROXY: ${OTAKUNEKO_PROVIDER_PROXY:-}" in compose
    assert "provider clients (TMDB/Bangumi)" in compose
    backend_block = compose.split("x-backend-cloud-env:", 1)[1].split("x-mcp-sidecar-env:", 1)[0]
    sidecar_block = compose.split("x-mcp-sidecar-env:", 1)[1].split("services:", 1)[0]
    assert "OTAKUNEKO_PROVIDER_PROXY:" in backend_block
    assert "OTAKUNEKO_PROVIDER_PROXY" not in sidecar_block
    assert "HTTPS_PROXY:" not in compose and "HTTP_PROXY:" not in compose
    env_example = read(ROOT / ".env.cloud.example")
    assert "\nOTAKUNEKO_PROVIDER_PROXY=\n" in env_example
    assert "never logged or forwarded to sidecars" in env_example
    ps1 = (ROOT / "start_all.ps1").read_bytes().decode("utf-8-sig")
    sh = read(ROOT / "start_all.sh")
    assert "'OTAKUNEKO_PROVIDER_PROXY='" in ps1
    assert "\nOTAKUNEKO_PROVIDER_PROXY=\n" in sh


def test_cloud_tmdb_templates_are_personal_byok_only():
    compose = read(ROOT / "compose.cloud.yml")
    assert "Cloud server_multi_user IGNORES" in compose
    assert "OTAKUNEKO_TMDB_READ_ACCESS_TOKEN: ${OTAKUNEKO_TMDB_READ_ACCESS_TOKEN:-}" in compose
    env_example = read(ROOT / ".env.cloud.example")
    active = [
        line.strip()
        for line in env_example.splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]
    assert not any(line.startswith("OTAKUNEKO_TMDB_READ_ACCESS_TOKEN=") for line in active)
    assert "Cloud TMDB credentials are per-account BYOK only" in env_example
    ps1 = (ROOT / "start_all.ps1").read_bytes().decode("utf-8-sig")
    sh = read(ROOT / "start_all.sh")
    assert "'OTAKUNEKO_TMDB_READ_ACCESS_TOKEN='" not in ps1
    assert "\nOTAKUNEKO_TMDB_READ_ACCESS_TOKEN=" not in sh
    assert "部署级 OTAKUNEKO_TMDB_READ_ACCESS_TOKEN 在 server_multi_user 下不生效" in ps1
    assert "OTAKUNEKO_TMDB_READ_ACCESS_TOKEN is ignored in server_multi_user" in sh
    cloud_runbook = read(ROOT / "docs" / "runbooks" / "cloud-operations.md")
    assert "Cloud TMDB 仅支持每账号个人 BYOK" in cloud_runbook
    assert "启动日志仅按变量名告警" in cloud_runbook

