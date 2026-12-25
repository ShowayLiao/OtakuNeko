"""Offline contract tests for RFC-06 ops slice: alerts, backups, verify-restore, timers, launcher.

Run from backend/ with the backend uv environment:
    uv run --locked python -m pytest ../deploy/tests/test_cloud_ops.py -q

Docker runtime validation is intentionally not required here; the live restore
path was exercised separately against postgres:16-alpine.  Pure validation is
covered through the db_checks.sh validate-facts subcommand.
"""

from __future__ import annotations

import base64
import copy
import hashlib
import importlib.util
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import threading
import time
import urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
CLOUD_DIR = REPO_ROOT / "deploy" / "cloud"
ALERTS_PATH = CLOUD_DIR / "alerts.py"
BACKUP_PATH = CLOUD_DIR / "backup.sh"
VERIFY_PATH = CLOUD_DIR / "verify-restore.sh"
DB_CHECKS_PATH = CLOUD_DIR / "lib" / "db_checks.sh"
COMMON_PATH = CLOUD_DIR / "lib" / "backup_common.sh"
SYSTEMD_DIR = REPO_ROOT / "deploy" / "systemd"
NOW = "2026-12-22T04:00:00Z"

_spec = importlib.util.spec_from_file_location("cloud_ops_alerts", ALERTS_PATH)
assert _spec is not None and _spec.loader is not None
alerts = importlib.util.module_from_spec(_spec)
sys.modules["cloud_ops_alerts"] = alerts
_spec.loader.exec_module(alerts)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


def clean_snapshot() -> dict[str, Any]:
    return {
        "generated_at": NOW,
        "trial": {
            "total_budget_micro": 100_000_000,
            "total_spent_micro": 10_000_000,
            "total_reserved_micro": 1_000_000,
            "daily_budget_micro": 10_000_000,
            "daily_spent_micro": 1_000_000,
            "daily_reserved_micro": 100_000,
            "hourly_spend_micro": 1_000_000,
            "hourly_baseline_micro": 1_000_000,
        },
        "pg": {
            "pools": {
                "business": {"requests_waiting": 0, "wait_timeouts": 0},
                "harness": {"requests_waiting": 1, "wait_timeouts": 0},
            },
            "slow_queries": 0,
            "max_query_seconds": 0.25,
        },
        "traffic": {
            "active_runs": 3,
            "active_sse": 2,
            "max_concurrent_runs_global": 30,
            "max_active_sse": 30,
            "requests_total": 1000,
            "status_429": 0,
            "status_5xx": 0,
        },
        "disk": {
            "filesystems": [{"mount": "/", "used_percent": 50.0}],
            "attachments_bytes": 100_000_000,
            "attachments_limit_bytes": 5 * 1024 * 1024 * 1024,
        },
        "jobs": {
            "backup": {"status": "passed", "last_success_at": "2026-12-22T03:30:00Z"},
            "restore_verify": {"status": "passed", "last_success_at": "2026-12-20T04:30:00Z"},
        },
    }


def evaluate_codes(snapshot: dict[str, Any], **kwargs: Any) -> list[tuple[str, str, str]]:
    return [(a.family, a.code, a.severity) for a in alerts.evaluate(snapshot, **kwargs)]


def run_alerts_cli(
    args: list[str], stdin_text: str, *, env_extra: dict[str, str] | None = None
) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    for key in list(env):
        if key.startswith("OTAKUNEKO_ALERT_") or key == "OTAKUNEKO_ALERT_WEBHOOK_URL":
            env.pop(key, None)
    if env_extra:
        env.update(env_extra)
    env["PYTHONIOENCODING"] = "utf-8"
    return subprocess.run(
        [sys.executable, str(ALERTS_PATH), *args],
        input=stdin_text,
        text=True,
        encoding="utf-8",
        capture_output=True,
        timeout=30,
        env=env,
    )


class _WebhookHandler(BaseHTTPRequestHandler):
    def do_POST(self) -> None:  # noqa: N802 - stdlib handler name
        length = int(self.headers.get("Content-Length", "0"))
        body = self.rfile.read(length)
        received = getattr(self.server, "received")
        received.append({"path": self.path, "headers": dict(self.headers), "body": body})
        status = getattr(self.server, "fail_status", 0)
        self.send_response(status or 200)
        self.end_headers()
        self.wfile.write(b"ok")

    def log_message(self, fmt: str, *args: Any) -> None:
        return


@pytest.fixture()
def webhook_server() -> Any:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _WebhookHandler)
    server.received = []  # type: ignore[attr-defined]
    server.fail_status = 0  # type: ignore[attr-defined]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server, "http://127.0.0.1:%d/hook/TOP_SECRET?token=SECRET" % server.server_address[1]
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)


# ---------------------------------------------------------------------------
# 1. Trial budget family
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("usage_ratio", "expected"),
    [
        (0.699, None),
        (0.70, 70),
        (0.899, 70),
        (0.90, 90),
        (0.999, 90),
        (1.00, 100),
        (1.25, 100),
    ],
)
def test_trial_total_budget_thresholds_70_90_100(usage_ratio: float, expected: int | None) -> None:
    snap = clean_snapshot()
    snap["trial"]["total_budget_micro"] = 1000
    snap["trial"]["total_spent_micro"] = 600
    snap["trial"]["total_reserved_micro"] = 0
    # usage_ratio * 1000 split between spent/reserved to also prove reserved counts.
    usage = round(usage_ratio * 1000)
    snap["trial"]["total_reserved_micro"] = usage - 600
    found = alerts.evaluate(snap, now=NOW)
    total = [a for a in found if a.code == "trial.budget.total"]
    if expected is None:
        assert total == []
    else:
        assert len(total) == 1
        alert = total[0]
        assert alert.family == "trial_budget"
        assert alert.details["threshold_percent"] == expected
        assert alert.severity == ("warning" if expected == 70 else "critical")
        assert alert.details["usage_micro"] == usage


def test_trial_daily_budget_and_scope_independence() -> None:
    snap = clean_snapshot()
    snap["trial"]["daily_budget_micro"] = 1000
    snap["trial"]["daily_spent_micro"] = 800
    snap["trial"]["daily_reserved_micro"] = 149  # 94.9%
    found = alerts.evaluate(snap, now=NOW)
    assert [(a.code, a.details["threshold_percent"]) for a in found] == [
        ("trial.budget.daily", 90)
    ]
    snap["trial"]["daily_budget_micro"] = 0  # zero budget disables the scope
    assert [a for a in alerts.evaluate(snap, now=NOW) if a.code.startswith("trial.budget")] == []
    snap = clean_snapshot()
    snap["trial"]["total_budget_micro"] = 0
    snap["trial"]["daily_budget_micro"] = 0
    assert evaluate_codes(snap, now=NOW) == []


def test_trial_hourly_spike_ratio_explicit_and_zero_baseline() -> None:
    snap = clean_snapshot()
    snap["trial"]["hourly_spend_micro"] = 2_999_999
    snap["trial"]["hourly_baseline_micro"] = 1_000_000
    assert [a for a in alerts.evaluate(snap, now=NOW) if a.code == "trial.hourly_spike"] == []
    snap["trial"]["hourly_spend_micro"] = 3_000_000
    spike = [a for a in alerts.evaluate(snap, now=NOW) if a.code == "trial.hourly_spike"]
    assert len(spike) == 1 and spike[0].family == "trial_budget"
    assert spike[0].details["ratio"] == 3.0
    # explicit ratio overrides the calculation
    snap["trial"]["hourly_spike_ratio"] = 4.5
    snap["trial"]["hourly_spend_micro"] = 10
    spike = [a for a in alerts.evaluate(snap, now=NOW) if a.code == "trial.hourly_spike"]
    assert spike[0].details["ratio"] == 4.5
    # zero baseline without explicit ratio cannot compute a ratio -> no alert
    snap["trial"].pop("hourly_spike_ratio")
    snap["trial"]["hourly_baseline_micro"] = 0
    snap["trial"]["hourly_spend_micro"] = 9_000_000
    assert [a for a in alerts.evaluate(snap, now=NOW) if a.code == "trial.hourly_spike"] == []


# ---------------------------------------------------------------------------
# 2. PostgreSQL pool / slow query family
# ---------------------------------------------------------------------------


def test_pg_pool_waiting_thresholds_and_per_pool() -> None:
    snap = clean_snapshot()
    snap["pg"]["pools"] = {"business": {"requests_waiting": 2}, "harness": {"requests_waiting": 3}}
    found = [a for a in alerts.evaluate(snap, now=NOW) if a.code == "pg.pool_waiting"]
    assert [(a.details["pool"], a.severity) for a in found] == [("harness", "warning")]
    snap["pg"]["pools"]["business"]["requests_waiting"] = 10
    found = [a for a in alerts.evaluate(snap, now=NOW) if a.code == "pg.pool_waiting"]
    assert {(a.details["pool"], a.severity) for a in found} == {
        ("harness", "warning"),
        ("business", "critical"),
    }
    snap["pg"]["pools"] = {"business": {"requests_waiting": 0}}
    assert [a for a in alerts.evaluate(snap, now=NOW) if a.family == "pg_health"] == []


def test_pg_wait_timeouts_and_slow_queries() -> None:
    snap = clean_snapshot()
    snap["pg"]["pools"]["business"]["wait_timeouts"] = 1
    timeout_alerts = [a for a in alerts.evaluate(snap, now=NOW) if a.code == "pg.pool_wait_timeouts"]
    assert len(timeout_alerts) == 1
    assert timeout_alerts[0].details == {"pool": "business", "wait_timeouts": 1, "threshold": 1}
    snap = clean_snapshot()
    snap["pg"]["slow_queries"] = 2
    slow = [a for a in alerts.evaluate(snap, now=NOW) if a.code == "pg.slow_queries"]
    assert len(slow) == 1 and slow[0].family == "pg_health"
    snap = clean_snapshot()
    snap["pg"]["max_query_seconds"] = 5.0
    assert [a.code for a in alerts.evaluate(snap, now=NOW) if a.family == "pg_health"] == [
        "pg.slow_queries"
    ]
    snap["pg"]["max_query_seconds"] = 4.99
    assert evaluate_codes(snap, now=NOW) == []


# ---------------------------------------------------------------------------
# 3. Traffic / errors family
# ---------------------------------------------------------------------------


def test_traffic_active_runs_and_sse_concurrency() -> None:
    snap = clean_snapshot()
    snap["traffic"].update({"active_runs": 23, "max_concurrent_runs_global": 30})
    assert [a for a in alerts.evaluate(snap, now=NOW) if a.family == "traffic_errors"] == []
    snap["traffic"].update({"active_runs": 24, "active_sse": 24, "max_active_sse": 30})
    found = {(a.code, a.severity) for a in alerts.evaluate(snap, now=NOW)}
    assert found == {("traffic.active_runs", "warning"), ("traffic.active_sse", "warning")}
    snap["traffic"].update({"active_runs": 30, "active_sse": 30})
    found = {(a.code, a.severity) for a in alerts.evaluate(snap, now=NOW)}
    assert ("traffic.active_runs", "critical") in found
    assert ("traffic.active_sse", "critical") in found
    # SSE falls back to the global Run cap when max_active_sse is absent.
    snap = clean_snapshot()
    snap["traffic"].pop("max_active_sse")
    snap["traffic"]["active_sse"] = 24
    assert {(a.code, a.severity) for a in alerts.evaluate(snap, now=NOW)} == {
        ("traffic.active_sse", "warning")
    }


def test_traffic_429_and_5xx_ratio_thresholds() -> None:
    snap = clean_snapshot()
    snap["traffic"].update({"requests_total": 1000, "status_429": 149, "status_5xx": 19})
    assert [a for a in alerts.evaluate(snap, now=NOW) if a.family == "traffic_errors"] == []
    snap["traffic"].update({"status_429": 150, "status_5xx": 20})
    found = {(a.code, a.severity) for a in alerts.evaluate(snap, now=NOW)}
    assert found == {("traffic.429_ratio", "warning"), ("traffic.5xx_ratio", "warning")}
    snap["traffic"].update({"status_429": 300, "status_5xx": 50})
    found = {(a.code, a.severity) for a in alerts.evaluate(snap, now=NOW)}
    assert found == {("traffic.429_ratio", "critical"), ("traffic.5xx_ratio", "critical")}
    snap["traffic"].update({"requests_total": 0, "status_429": 5, "status_5xx": 5})
    assert [a for a in alerts.evaluate(snap, now=NOW) if a.family == "traffic_errors"] == []
    snap["traffic"].update({"requests_total": 10, "status_429": 11})
    with pytest.raises(ValueError):
        alerts.evaluate(snap, now=NOW)


# ---------------------------------------------------------------------------
# 4. Disk / attachments family
# ---------------------------------------------------------------------------


def test_disk_filesystem_threshold_strictly_above_80_and_critical_90() -> None:
    snap = clean_snapshot()
    snap["disk"]["filesystems"] = [{"mount": "/", "used_percent": 80.0}, {"path": "/srv", "used_percent": 80.1}]
    found = [a for a in alerts.evaluate(snap, now=NOW) if a.code == "disk.filesystem"]
    assert [(a.details["mount"], a.severity) for a in found] == [("/srv", "warning")]
    snap["disk"]["filesystems"] = [{"mount": "/srv", "used_percent": 90.0}]
    found = [a for a in alerts.evaluate(snap, now=NOW) if a.code == "disk.filesystem"]
    assert found[0].severity == "critical"
    snap["disk"]["filesystems"] = [{"mount": "/srv", "used_percent": 79.9}, {"mount": "/data", "used_percent": 81.5}]
    found = [a for a in alerts.evaluate(snap, now=NOW) if a.code == "disk.filesystem"]
    assert [a.details["mount"] for a in found] == ["/data"]


def test_attachments_approaching_5gb_quota() -> None:
    limit = 5 * 1024 * 1024 * 1024
    snap = clean_snapshot()
    snap["disk"].pop("attachments_limit_bytes")  # default 5 GiB hard cap
    snap["disk"]["attachments_bytes"] = int(limit * 0.79)
    assert [a for a in alerts.evaluate(snap, now=NOW) if a.code == "disk.attachments"] == []
    snap["disk"]["attachments_bytes"] = int(limit * 0.80)
    found = [a for a in alerts.evaluate(snap, now=NOW) if a.code == "disk.attachments"]
    assert found[0].severity == "warning" and found[0].details["limit_bytes"] == limit
    snap["disk"]["attachments_bytes"] = int(limit * 0.95)
    found = [a for a in alerts.evaluate(snap, now=NOW) if a.code == "disk.attachments"]
    assert found[0].severity == "critical"
    snap["disk"].update({"attachments_bytes": 900, "attachments_limit_bytes": 1000})
    found = [a for a in alerts.evaluate(snap, now=NOW) if a.code == "disk.attachments"]
    assert [(a.severity, a.details["usage_ratio"]) for a in found] == [("warning", 0.9)]


# ---------------------------------------------------------------------------
# 5. Backup / restore status family
# ---------------------------------------------------------------------------


def test_backup_and_restore_failures_alert() -> None:
    snap = clean_snapshot()
    snap["jobs"]["backup"] = {"status": "failed", "message": "pg_dump exited 1"}
    snap["jobs"]["restore_verify"] = {"status": "passed", "last_success_at": "2026-12-22T03:00:00Z"}
    found = alerts.evaluate(snap, now=NOW)
    assert [(a.code, a.severity) for a in found] == [("backup.failed", "critical")]
    snap["jobs"]["backup"] = {"failed": True, "status": "ok"}
    snap["jobs"]["restore_verify"] = {"status": "error", "message": "pg_restore failed"}
    found = {(a.code, a.severity) for a in alerts.evaluate(snap, now=NOW)}
    assert found == {("backup.failed", "critical"), ("restore_verify.failed", "critical")}


def test_backup_and_restore_staleness_boundaries() -> None:
    snap = clean_snapshot()
    snap["jobs"]["backup"] = {"status": "passed", "last_success_at": "2026-12-21T01:59:59Z"}  # 26h0m1s
    found = alerts.evaluate(snap, now=NOW)
    assert [(a.code, a.severity) for a in found] == [("backup.stale", "critical")]
    assert found[0].details["age_hours"] == pytest.approx(26.0003, abs=0.001)
    snap["jobs"]["backup"] = {"status": "passed", "last_success_at": "2026-12-21T02:00:00Z"}  # exactly 26h
    assert alerts.evaluate(snap, now=NOW) == []
    snap = clean_snapshot()
    snap["jobs"]["restore_verify"] = {"status": "passed", "last_success_at": "2026-12-14T03:59:59Z"}  # >192h
    found = alerts.evaluate(snap, now=NOW)
    assert [(a.code, a.severity) for a in found] == [("restore_verify.stale", "critical")]
    snap["jobs"]["restore_verify"]["last_success_at"] = "2026-12-14T04:00:00Z"  # exactly 192h
    assert alerts.evaluate(snap, now=NOW) == []


def test_job_messages_are_redacted_and_now_falls_back_to_generated_at() -> None:
    snap = clean_snapshot()
    secret = "super-secret-token-value"
    snap["jobs"]["backup"] = {
        "status": "failed",
        "message": "upload to https://user:pass@example.invalid/hook?token=%s failed" % secret,
    }
    found = alerts.evaluate(snap, now=NOW, secrets=[secret])
    alert = found[0]
    assert alert.code == "backup.failed"
    assert "super-secret-token-value" not in alert.message
    assert "https://" not in alert.message
    assert "<redacted-url>" in alert.message
    assert alert.details["message"].startswith("upload to <redacted-url>")
    assert "super-secret-token-value" not in alert.details["message"]
    assert alert.message == "backup failed: " + alert.details["message"]
    # generated_at drives staleness when --now is not supplied.
    snap = clean_snapshot()
    snap["generated_at"] = "2026-12-24T04:00:00Z"
    codes = [a.code for a in alerts.evaluate(snap)]
    assert "backup.stale" in codes and "restore_verify.stale" not in codes


def test_report_envelope_job_status_and_clean_snapshot() -> None:
    snap = clean_snapshot()
    report = alerts.build_report(snap, now=NOW)
    assert report["schema"] == "otakuneko.cloud.alerts/v1"
    assert report["alert_count"] == 0 and report["alerts"] == []
    assert report["max_severity"] == "none"
    assert report["generated_at"] == NOW
    assert report["job_status"]["backup"]["status"] == "passed"
    assert report["job_status"]["restore_verify"]["last_success_at"] == "2026-12-20T04:30:00Z"
    snap["jobs"]["backup"] = {"status": "failed", "message": "boom"}
    report = alerts.build_report(snap, now=NOW)
    assert report["alert_count"] == 1 and report["max_severity"] == "critical"
    assert report["alerts"][0]["severity"] == "critical"
    assert report["job_status"]["backup"]["status"] == "failed"


def test_invalid_snapshot_and_threshold_validation() -> None:
    for bad in (None, [], "text", 3):
        with pytest.raises(ValueError):
            alerts.evaluate(bad)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        alerts.evaluate({"traffic": []})  # type: ignore[dict-item]
    snap = clean_snapshot()
    snap["trial"]["total_spent_micro"] = "lots"
    with pytest.raises(ValueError):
        alerts.evaluate(snap, now=NOW)
    snap = clean_snapshot()
    snap["jobs"]["backup"] = {"status": "failed", "last_success_at": "not-a-date"}
    with pytest.raises(ValueError):
        alerts.evaluate(snap, now=NOW)
    custom = alerts.Thresholds.from_mapping({"disk_usage_warn_percent": 60})
    snap = clean_snapshot()
    snap["disk"]["filesystems"] = [{"mount": "/", "used_percent": 61}]
    assert [a.code for a in alerts.evaluate(snap, thresholds=custom, now=NOW)] == ["disk.filesystem"]
    with pytest.raises(ValueError):
        alerts.Thresholds.from_mapping({"unknown_threshold": 1})
    with pytest.raises(ValueError):
        alerts.Thresholds.from_mapping({"disk_usage_warn_percent": -1})


# ---------------------------------------------------------------------------
# CLI + webhook
# ---------------------------------------------------------------------------


def test_cli_evaluates_stdin_and_returns_documented_exit_codes() -> None:
    snap = clean_snapshot()
    snap["disk"]["attachments_bytes"] = int(5 * 1024**3 * 0.99)
    result = run_alerts_cli(["--now", NOW], json.dumps(snap))
    assert result.returncode == 0, result.stderr
    report = json.loads(result.stdout)
    assert report["alert_count"] == 1
    assert report["alerts"][0]["code"] == "disk.attachments"
    invalid = run_alerts_cli([], "{not json")
    assert invalid.returncode == 2
    assert "not valid JSON" in invalid.stderr and result.stdout  # no traceback
    assert "Traceback" not in invalid.stderr


def test_cli_notifies_only_when_needed_and_never_logs_webhook_url(webhook_server: Any) -> None:
    server, url = webhook_server
    snap = clean_snapshot()
    snap["jobs"]["backup"] = {"status": "failed", "message": "pg_dump exited 1"}
    result = run_alerts_cli(["--notify", "--now", NOW, "--webhook-url", url], json.dumps(snap))
    assert result.returncode == 0, result.stderr
    assert "TOP_SECRET" not in result.stdout and "SECRET" not in result.stderr
    assert len(server.received) == 1
    delivered = json.loads(server.received[0]["body"].decode("utf-8"))
    assert delivered["alert_count"] == 1
    assert delivered["alerts"][0]["code"] == "backup.failed"
    assert delivered["job_status"]["backup"]["status"] == "failed"
    assert server.received[0]["headers"]["Content-Type"].startswith("application/json")

    # --notify with a clean snapshot performs no HTTP request.
    clean = run_alerts_cli(["--notify", "--now", NOW, "--webhook-url", url], json.dumps(clean_snapshot()))
    assert clean.returncode == 0 and len(server.received) == 1

    # --notify-always sends the zero-alert self-describing pass report.
    passed = run_alerts_cli(
        ["--notify-always", "--now", NOW, "--webhook-url", url], json.dumps(clean_snapshot())
    )
    assert passed.returncode == 0, passed.stderr
    assert len(server.received) == 2
    delivered = json.loads(server.received[1]["body"].decode("utf-8"))
    assert delivered["alert_count"] == 0 and delivered["max_severity"] == "none"
    assert delivered["job_status"]["restore_verify"]["status"] == "passed"


def test_cli_webhook_http_error_is_exit_3_without_url(webhook_server: Any) -> None:
    server, url = webhook_server
    server.fail_status = 503
    snap = clean_snapshot()
    snap["jobs"]["backup"] = {"status": "failed", "message": "boom"}
    result = run_alerts_cli(["--notify", "--now", NOW, "--webhook-url", url], json.dumps(snap))
    assert result.returncode == 3
    assert "HTTP 503" in result.stderr
    assert "TOP_SECRET" not in result.stderr and "TOP_SECRET" not in result.stdout
    assert "SECRET" not in result.stderr


def test_cli_missing_webhook_url_with_notify_is_exit_3() -> None:
    snap = clean_snapshot()
    snap["jobs"]["backup"] = {"status": "failed", "message": "boom"}
    result = run_alerts_cli(["--notify", "--now", NOW], json.dumps(snap))
    assert result.returncode == 3
    assert "OTAKUNEKO_ALERT_WEBHOOK_URL" in result.stderr


def test_deliver_webhook_timeout_and_error_messages_hide_url_and_exception_text() -> None:
    report = alerts.build_report(clean_snapshot(), now=NOW)
    seen: list[float] = []

    def timeout_opener(request: Any, timeout: float | None = None) -> Any:
        seen.append(float(timeout or 0))
        raise TimeoutError("timed out contacting https://user:pass@hooks.example/LEAK")

    with pytest.raises(alerts.WebhookError) as captured:
        alerts.deliver_webhook(
            "https://hooks.example/secret-token?x=LEAK", report, timeout=0.25, opener=timeout_opener
        )
    assert seen == [0.25]
    text = str(captured.value)
    assert "secret-token" not in text and "LEAK" not in text and "hooks.example" not in text
    assert "TimeoutError" in text

    def http_error_opener(request: Any, timeout: float | None = None) -> Any:
        raise urllib.error.HTTPError(request.full_url, 502, "bad gateway", None, None)

    with pytest.raises(alerts.WebhookError) as captured:
        alerts.deliver_webhook("https://hooks.example/tok", report, opener=http_error_opener)
    assert "HTTP 502" in str(captured.value)
    assert "hooks.example" not in str(captured.value)
    with pytest.raises(alerts.WebhookError):
        alerts.deliver_webhook("file:///etc/passwd", report)
    with pytest.raises(ValueError):
        alerts.deliver_webhook("https://hooks.example/tok", report, timeout=0)


def test_env_webhook_url_is_used_and_redacted_from_job_messages(webhook_server: Any) -> None:
    server, url = webhook_server
    snap = clean_snapshot()
    snap["jobs"]["restore_verify"] = {
        "status": "failed",
        "message": "hook %s failed with HTTP 500" % url,
    }
    result = run_alerts_cli(
        ["--notify", "--now", NOW], json.dumps(snap), env_extra={"OTAKUNEKO_ALERT_WEBHOOK_URL": url}
    )
    assert result.returncode == 0, result.stderr
    delivered = json.loads(server.received[0]["body"].decode("utf-8"))
    assert "TOP_SECRET" not in delivered["alerts"][0]["message"]
    assert "<redacted" in delivered["alerts"][0]["message"]
    assert "TOP_SECRET" not in result.stdout and "TOP_SECRET" not in result.stderr


# ---------------------------------------------------------------------------
# db_checks.sh validate-facts: manifest + trial invariants (pure, no Docker)
# ---------------------------------------------------------------------------


def _find_bash() -> str | None:
    if os.name == "nt":
        for candidate in (
            os.environ.get("OTAKUNEKO_TEST_BASH"),
            r"C:\Program Files\Git\bin\bash.exe",
            r"C:\Program Files\Git\usr\bin\bash.exe",
        ):
            if candidate and Path(candidate).is_file():
                return candidate
        return None
    return shutil.which("bash")


BASH = _find_bash()
requires_bash = pytest.mark.skipif(BASH is None, reason="bash is required for shell helper tests")


def _run_bash_script(script: str, args: list[str] | None = None, *, env_extra: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    assert BASH is not None
    tmp = TMP_ROOT / ("script-%d.sh" % time.time_ns())
    tmp.write_bytes(script.replace("\r\n", "\n").encode("utf-8"))
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHON_BIN"] = Path(sys.executable).as_posix()
    if env_extra:
        env.update(env_extra)
    return subprocess.run(
        [BASH, tmp.as_posix(), *(args or [])],
        text=True,
        encoding="utf-8",
        capture_output=True,
        timeout=60,
        env=env,
    )


@pytest.fixture(scope="module", autouse=True)
def _tmp_root() -> Any:
    global TMP_ROOT
    TMP_ROOT = REPO_ROOT / "deploy" / "tests" / (".tmp-cloud-ops-%d" % os.getpid())
    if TMP_ROOT.exists():
        shutil.rmtree(TMP_ROOT)
    TMP_ROOT.mkdir(parents=True)
    try:
        yield TMP_ROOT
    finally:
        shutil.rmtree(TMP_ROOT, ignore_errors=True)


def make_facts() -> dict[str, Any]:
    return {
        "schema": "otakuneko.cloud.db-facts/v1",
        "collected_at": "2026-12-22T04:00:00Z",
        "postgres_version": "16.15",
        "tables": {
            "harness_journal.runs": 1,
            "public.trial_accounts": 1,
            "public.trial_ledger_entries": 2,
            "public.users": 2,
        },
        "schema_migrations": {
            "harness_journal.schema_migrations": [{"version": 1, "checksum": "b" * 64}],
            "public.schema_migrations": [
                {"version": 1, "name": "0001_business_core.sql", "checksum": "a" * 64},
                {"version": 2, "name": "0002_catalog.sql", "checksum": "c" * 64},
            ],
        },
        "unvalidated_foreign_keys": 0,
        "trial": {
            "present": True,
            "accounts": 1,
            "accounts_bad_balance": 0,
            "accounts_reserved_mismatch": 0,
            "accounts_spent_mismatch": 0,
            "ledger_orphans": 0,
            "ledger_settled_invalid": 0,
            "ledger_non_settled_with_amount": 0,
            "outstanding_total_reserved_micro": 200,
            "settled_total_spent_micro": 300,
            "control_rows": 1,
            "control_total_reserved_micro": 200,
            "control_total_spent_micro": 300,
            "control_daily_date_utc": "2026-12-22",
            "control_daily_reserved_micro": 200,
            "outstanding_today_reserved_micro": 200,
            "ledger_status_counts": {"reserved": 1, "settled": 1},
        },
    }


def make_manifest(facts: dict[str, Any], *, dump_sha: str | None = None, dump_bytes: int = 12) -> dict[str, Any]:
    return {
        "schema": "otakuneko.cloud.backup/v1",
        "manifest_version": 1,
        "status": "complete",
        "timestamp": "20261222T033000Z",
        "created_at": "2026-12-22T03:30:00Z",
        "completed_at": "2026-12-22T03:30:05Z",
        "hostname": "test-host",
        "retention": {"local_days": 7, "remote_days": 30},
        "hooks": {"encrypt_configured": False, "upload_configured": False, "remote_dir_configured": False},
        "database": {
            "dump_file": "database.dump",
            "format": "pg_dump -Fc",
            "sha256": dump_sha or hashlib.sha256(b"PGDMPpayload").hexdigest(),
            "bytes": dump_bytes,
            "postgres_version": facts["postgres_version"],
            "unvalidated_foreign_keys": facts["unvalidated_foreign_keys"],
            "schema_migrations": facts["schema_migrations"],
            "tables": facts["tables"],
            "trial": facts["trial"],
        },
        "attachments": {
            "path": "attachments",
            "file_count": 0,
            "total_bytes": 0,
            "incremental": False,
            "link_dest": None,
        },
    }


def _validate_via_cli(facts: dict[str, Any], manifest: dict[str, Any] | None, *, mode: str = "restore", dump_path: Path | None = None) -> tuple[int, dict[str, Any] | None, str]:
    facts_path = TMP_ROOT / ("facts-%d.json" % time.time_ns())
    facts_path.write_text(json.dumps(facts), encoding="utf-8")
    args = ["validate-facts", "--facts", facts_path.as_posix(), "--mode", mode]
    if manifest is not None:
        manifest_path = TMP_ROOT / ("manifest-%d.json" % time.time_ns())
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        args += ["--manifest", manifest_path.as_posix()]
    if dump_path is not None:
        args += ["--dump", dump_path.as_posix()]
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHON_BIN"] = Path(sys.executable).as_posix()
    result = subprocess.run(
        [BASH or "bash", DB_CHECKS_PATH.as_posix(), *args],
        text=True,
        encoding="utf-8",
        capture_output=True,
        timeout=60,
        env=env,
    )
    parsed = None
    if result.stdout.strip():
        try:
            parsed = json.loads(result.stdout)
        except json.JSONDecodeError:
            parsed = None
    return result.returncode, parsed, result.stderr


@requires_bash
def test_db_checks_validate_facts_passes_for_consistent_restore() -> None:
    facts = make_facts()
    manifest = make_manifest(facts)
    code, report, stderr = _validate_via_cli(facts, manifest)
    assert code == 0, stderr
    assert report is not None and report["ok"] is True
    assert report["mode"] == "restore" and report["failed_checks"] == []
    ids = {c["id"] for c in report["checks"]}
    assert {
        "foreign_keys_validated",
        "schema_migrations_present",
        "migrations.public.schema_migrations",
        "trial_accounts_balance",
        "trial_account_reserved_consistency",
        "trial_account_spent_consistency",
        "trial_ledger_integrity",
        "trial_control_total_reserved",
        "trial_control_total_spent",
        "trial_control_daily_reserved",
        "manifest_status",
        "manifest_format",
        "table_counts_match_manifest",
        "schema_migrations_match_manifest",
        "trial_facts_match_manifest",
    } <= ids


@requires_bash
def test_db_checks_validate_facts_detects_mismatches_and_invariant_violations() -> None:
    base_facts = make_facts()
    base_manifest = make_manifest(base_facts)

    def failed_ids(mutator: Any) -> set[str]:
        facts = copy.deepcopy(base_facts)
        manifest = copy.deepcopy(base_manifest)
        mutator(facts, manifest)
        code, report, stderr = _validate_via_cli(facts, manifest)
        assert code == 1, stderr
        assert report is not None and report["ok"] is False
        return set(report["failed_checks"])

    assert "table_counts_match_manifest" in failed_ids(
        lambda f, m: f["tables"].__setitem__("public.users", 3)
    )
    assert "schema_migrations_match_manifest" in failed_ids(
        lambda f, m: f["schema_migrations"]["public.schema_migrations"].pop()
    )
    assert "foreign_keys_validated" in failed_ids(
        lambda f, m: f.__setitem__("unvalidated_foreign_keys", 1)
    )
    assert "trial_accounts_balance" in failed_ids(
        lambda f, m: f["trial"].__setitem__("accounts_bad_balance", 1)
    )
    assert "trial_account_reserved_consistency" in failed_ids(
        lambda f, m: f["trial"].__setitem__("accounts_reserved_mismatch", 1)
    )
    assert "trial_account_spent_consistency" in failed_ids(
        lambda f, m: f["trial"].__setitem__("accounts_spent_mismatch", 1)
    )
    assert "trial_ledger_integrity" in failed_ids(
        lambda f, m: f["trial"].__setitem__("ledger_orphans", 1)
    )
    assert "trial_control_total_reserved" in failed_ids(
        lambda f, m: f["trial"].__setitem__("control_total_reserved_micro", 1)
    )
    assert "trial_control_total_spent" in failed_ids(
        lambda f, m: f["trial"].__setitem__("control_total_spent_micro", 1)
    )
    assert "trial_control_daily_reserved" in failed_ids(
        lambda f, m: f["trial"].__setitem__("control_daily_reserved_micro", 1)
    )
    assert "trial_facts_match_manifest" in failed_ids(
        lambda f, m: f["trial"].__setitem__("accounts", 9)
    )
    assert "manifest_status" in failed_ids(lambda f, m: m.__setitem__("status", "incomplete"))
    assert "schema_migrations_present" in failed_ids(
        lambda f, m: f["schema_migrations"].pop("public.schema_migrations")
    )
    assert "migrations.public.schema_migrations" in failed_ids(
        lambda f, m: f["schema_migrations"]["public.schema_migrations"][1].__setitem__("checksum", "xyz")
    )


@requires_bash
def test_db_checks_validate_facts_checks_dump_checksum_and_live_mode() -> None:
    facts = make_facts()
    payload = b"PGDMPpayload"
    manifest = make_manifest(facts, dump_sha=hashlib.sha256(payload).hexdigest(), dump_bytes=len(payload))
    dump = TMP_ROOT / "database.dump"
    dump.write_bytes(payload)
    code, report, stderr = _validate_via_cli(facts, manifest, dump_path=dump)
    assert code == 0, stderr
    assert any(c["id"] == "dump_checksum" and c["ok"] for c in report["checks"])
    dump.write_bytes(payload + b"tampered")
    code, report, stderr = _validate_via_cli(facts, manifest, dump_path=dump)
    assert code == 1
    assert "dump_checksum" in report["failed_checks"]

    # live mode evaluates invariants only (no manifest comparison needed)
    code, report, stderr = _validate_via_cli(facts, None, mode="live")
    assert code == 0, stderr
    assert report["mode"] == "live" and report["ok"] is True
    bad = copy.deepcopy(facts)
    bad["trial"]["accounts_bad_balance"] = 2
    code, report, stderr = _validate_via_cli(bad, None, mode="live")
    assert code == 1 and "trial_accounts_balance" in report["failed_checks"]


# ---------------------------------------------------------------------------
# Retention / manifest helper shell library
# ---------------------------------------------------------------------------


@requires_bash
def test_backup_common_timestamp_cutoff_and_pg_dump_magic() -> None:
    script = r'''
set -euo pipefail
. "$1/deploy/cloud/lib/backup_common.sh"
echo "epoch=$(timestamp_to_epoch 20261222T050414Z)"
is_snapshot_timestamp 20261222T050414Z && echo "valid_ok=1"
if is_snapshot_timestamp 20261399T050414Z; then echo "invalid_bad=1"; else echo "invalid_ok=1"; fi
if is_snapshot_timestamp "20261222T050414Z"; then echo "quoted_ok=1"; fi
if is_snapshot_timestamp "../20261222T050414Z"; then echo "traversal_bad=1"; else echo "traversal_ok=1"; fi
echo "cutoff_iso=$(retention_cutoff_iso 30 1797915840)"
echo "cutoff_epoch=$(retention_cutoff_epoch 7 1797915840)"
printf 'PGDMPabc' > "$2/good.dump"
printf 'NOTDUMP' > "$2/bad.dump"
: > "$2/empty.dump"
if is_pg_dump_file "$2/good.dump"; then echo "magic_good=1"; fi
if is_pg_dump_file "$2/bad.dump"; then echo "magic_bad=0"; else echo "magic_bad_ok=1"; fi
if is_pg_dump_file "$2/empty.dump"; then echo "magic_empty=0"; else echo "magic_empty_ok=1"; fi
'''
    tmp = TMP_ROOT / ("common-%d" % time.time_ns())
    tmp.mkdir()
    result = _run_bash_script(script, [REPO_ROOT.as_posix(), tmp.as_posix()])
    assert result.returncode == 0, result.stderr
    out = dict(line.split("=", 1) for line in result.stdout.splitlines() if "=" in line)
    assert out["epoch"] == "1797915854"  # 2026-12-22T05:04:14Z
    assert out["valid_ok"] == "1" and out["invalid_ok"] == "1"
    assert out["quoted_ok"] == "1" and out["traversal_ok"] == "1"
    assert out["cutoff_epoch"] == str(1797915840 - 7 * 86400)
    assert out["cutoff_iso"] == "2026-11-22T05:04:00Z"  # 30 days before 2026-12-22T05:04:00Z
    assert out["magic_good"] == "1" and out["magic_bad_ok"] == "1" and out["magic_empty_ok"] == "1"


@requires_bash
def test_prune_snapshots_local_and_remote_retention_boundaries() -> None:
    script = r'''
set -euo pipefail
. "$1/deploy/cloud/lib/backup_common.sh"
prune_snapshots "$2" "$3" "$4"
'''
    root = TMP_ROOT / ("prune-%d" % time.time_ns())
    snapshots = root / "snapshots"
    snapshots.mkdir(parents=True)
    now_epoch = 1797915840  # 2026-12-22T05:04:00Z
    # local 7-day cutoff = 2026-12-15T05:04:00Z
    names = {
        "20261222T040000Z": True,    # fresh
        "20261216T040000Z": True,    # 6 days old
        "20261215T050400Z": True,    # exactly cutoff -> kept (strictly older removed)
        "20261215T050359Z": False,   # 1 second past cutoff -> removed
        "20260101T000000Z": False,   # very old -> removed
    }
    for name in names:
        d = snapshots / name
        d.mkdir()
        (d / "database.dump").write_bytes(b"PGDMP")
        (d / "manifest.json").write_text('{"status":"complete"}', encoding="utf-8")
    # non-snapshot entries must never be touched
    (snapshots / "keep.txt").write_text("x", encoding="utf-8")
    (snapshots / "random-dir").mkdir()
    symlink_created = False
    try:
        os.symlink(snapshots / "20261222T040000Z", snapshots / "20250101T000000Z")
        symlink_created = True
    except (OSError, NotImplementedError):
        pass  # Windows without symlink privilege; covered on Linux CI

    result = _run_bash_script(script, [REPO_ROOT.as_posix(), snapshots.as_posix(), "7", str(now_epoch)])
    assert result.returncode == 0, result.stderr
    removed = set(result.stdout.split())
    assert removed == {n for n, kept in names.items() if not kept}
    assert "20250101T000000Z" not in removed
    for name, kept in names.items():
        assert (snapshots / name).is_dir() == kept, name
    assert (snapshots / "keep.txt").read_text(encoding="utf-8") == "x"
    assert (snapshots / "random-dir").is_dir()
    if symlink_created:
        assert (snapshots / "20250101T000000Z").is_symlink()

    # remote 30-day retention uses the same helper with days=30
    remote = root / "remote"
    remote.mkdir()
    for name in ("20261222T040000Z", "20261122T050400Z", "20261122T050359Z"):
        (remote / name).mkdir()
    result = _run_bash_script(script, [REPO_ROOT.as_posix(), remote.as_posix(), "30", str(now_epoch)])
    assert result.returncode == 0, result.stderr
    assert set(result.stdout.split()) == {"20261122T050359Z"}
    assert (remote / "20261222T040000Z").is_dir()
    assert (remote / "20261122T050400Z").is_dir()
    # invalid retention days fails closed
    bad = _run_bash_script(script, [REPO_ROOT.as_posix(), remote.as_posix(), "0", str(now_epoch)])
    assert bad.returncode != 0


@requires_bash
def test_latest_complete_snapshot_skips_incomplete_and_unrelated() -> None:
    script = r'''
set -euo pipefail
. "$1/deploy/cloud/lib/backup_common.sh"
latest_complete_snapshot "$2"
'''
    root = TMP_ROOT / ("latest-%d" % time.time_ns())
    snaps = root / "snapshots"
    snaps.mkdir(parents=True)
    for name, status in (
        ("20261220T033000Z", "complete"),
        ("20261221T033000Z", "incomplete"),
        ("20261222T033000Z", "complete"),
    ):
        d = snaps / name
        d.mkdir()
        if status == "complete":
            (d / "database.dump").write_bytes(b"PGDMP")
            (d / "manifest.json").write_text(json.dumps({"status": status}), encoding="utf-8")
        else:
            (d / "database.dump").write_bytes(b"PGDMP")
            (d / "manifest.json").write_text(json.dumps({"status": status}), encoding="utf-8")
    (snaps / "20990101T000000Z").mkdir()  # no manifest/dump -> ignored
    result = _run_bash_script(script, [REPO_ROOT.as_posix(), snaps.as_posix()])
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip().endswith("20261222T033000Z")
    empty = root / "empty"
    empty.mkdir()
    result = _run_bash_script(script, [REPO_ROOT.as_posix(), empty.as_posix()])
    assert result.returncode == 0 and result.stdout.strip() == ""


# ---------------------------------------------------------------------------
# Static contract checks: scripts, systemd timers, launcher dual mode
# ---------------------------------------------------------------------------


def test_backup_script_contract() -> None:
    text = BACKUP_PATH.read_text(encoding="utf-8")
    for needle in (
        "pg_dump -Fc",
        "rsync",
        "--link-dest=",
        "--env-file",
        "compose.cloud.yml",
        "OTAKUNEKO_BACKUP_ROOT",
        "OTAKUNEKO_BACKUP_ATTACHMENTS_SOURCE",
        "OTAKUNEKO_BACKUP_LOCAL_RETENTION_DAYS:-7",
        "OTAKUNEKO_BACKUP_REMOTE_RETENTION_DAYS:-30",
        "OTAKUNEKO_BACKUP_REMOTE_DIR",
        "OTAKUNEKO_BACKUP_ENCRYPT_CMD",
        "OTAKUNEKO_BACKUP_UPLOAD_CMD",
        "OTAKUNEKO_BACKUP_STAGING_DIR",
        "OTAKUNEKO_BACKUP_REMOTE_CUTOFF_ISO",
        "prune_snapshots",
        "db_checks.sh\" collect-facts --dump",
        "alerts.py\" --notify",
        "trap on_exit EXIT",
        "flock -n 9",
    ):
        assert needle in text, needle
    assert "manifest.json" in text and "pg_restore" not in text  # restore is delegated to db_checks.sh
    assert "database.dump" in text
    # default must not target preview env or preview project
    assert "OTAKUNEKO_CLOUD_ENV_FILE:-$REPO_ROOT/.env.cloud" in text
    assert ".env.cloud-local" not in text
    assert "compose.cloud-preview.yml" not in text


def test_verify_restore_script_contract() -> None:
    text = VERIFY_PATH.read_text(encoding="utf-8")
    for needle in (
        "OTAKUNEKO_BACKUP_ROOT:-/srv/otakuneko/backups",
        "latest_complete_snapshot",
        "otakuneko.cloud.backup/v1",
        "manifest.json",
        "database.dump",
        "collect-facts --dump",
        "validate-facts --facts",
        "--mode restore",
        "--dump",
        "alerts.py\" --notify-always",
        "restore-verify-$RUN_TS.json",
        "RESULT: PASS",
        "RESULT: FAIL",
        "OTAKUNEKO_ALERT_WEBHOOK_URL",
    ):
        assert needle in text, needle
    assert "--network" not in text and "0.0.0.0" not in text


def test_db_checks_isolated_postgres_contract() -> None:
    text = DB_CHECKS_PATH.read_text(encoding="utf-8")
    for needle in (
        "postgres:16-alpine",
        '"--network"',
        '"none"',
        '"--tmpfs"',
        '"/var/lib/postgresql/data:rw"',
        "POSTGRES_HOST_AUTH_METHOD=trust",
        "pg_restore",
        "--no-owner",
        "--no-privileges",
        "--exit-on-error",
        "NOT convalidated",
        "pg_constraint",
        "schema_migrations",
        "catalog_schema_migrations",
        "assist_schema_migrations",
        "harness_journal",
        "harness_transcript",
        "spent_micro + reserved_micro > total_granted_micro",
        "trial_accounts",
        "trial_ledger_entries",
        "trial_global_control",
        "control_total_reserved_micro",
        "outstanding_total_reserved_micro",
        "control_daily_reserved_micro",
        "default_transaction_read_only=on",
    ):
        assert needle in text, needle
    lowered = text.lower()
    assert "insert into" not in lowered and "delete from" not in lowered and "update " not in lowered
    # the temporary postgres container must never publish a host port (compose "-p NAME" is a project flag)
    assert '"--publish"' not in text and "--publish-all" not in text and "0.0.0.0:" not in text


def test_systemd_units_daily_backup_and_weekly_restore_verify() -> None:
    backup_service = (SYSTEMD_DIR / "otakuneko-backup.service").read_text(encoding="utf-8")
    backup_timer = (SYSTEMD_DIR / "otakuneko-backup.timer").read_text(encoding="utf-8")
    verify_service = (SYSTEMD_DIR / "otakuneko-restore-verify.service").read_text(encoding="utf-8")
    verify_timer = (SYSTEMD_DIR / "otakuneko-restore-verify.timer").read_text(encoding="utf-8")
    assert "Type=oneshot" in backup_service
    assert "ExecStart=/usr/bin/env bash /opt/otakuneko/deploy/cloud/backup.sh" in backup_service
    assert "EnvironmentFile=-/etc/otakuneko/backup.env" in backup_service
    assert "Environment=OTAKUNEKO_BACKUP_ROOT=/srv/otakuneko/backups" in backup_service
    assert "Environment=OTAKUNEKO_BACKUP_ATTACHMENTS_SOURCE=/srv/otakuneko/attachments" in backup_service
    assert "UMask=0077" in backup_service
    assert "OnCalendar=*-*-* 03:30:00 UTC" in backup_timer
    assert "Persistent=true" in backup_timer
    assert "Unit=otakuneko-backup.service" in backup_timer
    assert "WantedBy=timers.target" in backup_timer
    assert "Type=oneshot" in verify_service
    assert "ExecStart=/usr/bin/env bash /opt/otakuneko/deploy/cloud/verify-restore.sh" in verify_service
    assert "EnvironmentFile=-/etc/otakuneko/backup.env" in verify_service
    assert "UMask=0077" in verify_service
    assert "OnCalendar=Sun *-*-* 04:30:00 UTC" in verify_timer
    assert "Persistent=true" in verify_timer
    assert "Unit=otakuneko-restore-verify.service" in verify_timer
    assert "WantedBy=timers.target" in verify_timer
    assert "Requires=docker.service" in backup_service or "Wants=network-online.target docker.service" in backup_service


def test_start_all_dual_mode_contract_in_both_shells() -> None:
    sh = (REPO_ROOT / "start_all.sh").read_text(encoding="utf-8")
    ps1_bytes = (REPO_ROOT / "start_all.ps1").read_bytes()
    assert ps1_bytes.startswith(b"\xef\xbb\xbf"), "start_all.ps1 must stay UTF-8 BOM for Windows PowerShell 5.1"
    ps1 = ps1_bytes.decode("utf-8-sig")
    bat = (REPO_ROOT / "start_all.bat").read_text(encoding="utf-8")

    for text, label in ((sh, "start_all.sh"), (ps1, "start_all.ps1")):
        for needle in (
            "cloud-preview",
            ".env.cloud-local",
            "OTAKUNEKO_CLOUD_PREVIEW=true",
            "OTAKUNEKO_SOURCE_CREDENTIAL_KEY",
            "OTAKUNEKO_ACCOUNT_CREDENTIAL_KEY",
            "OTAKUNEKO_WEB_RETRIEVAL_KEY",
            "OTAKUNEKO_MCP_INTERNAL_SECRET",
            "OTAKUNEKO_REVERSE_PROXY_SECRET",
            "OTAKUNEKO_HTTP_CURSOR_SECRET",
            "OTAKUNEKO_INVITE_TOKEN_SECRET",
            "OTAKUNEKO_TRIAL_MODEL_API_KEY",
            "OTAKUNEKO_TRIAL_PROFILES_JSON",
            "OTAKUNEKO_ALLOW_REMOTE_REGISTRATION=true",
            "OTAKUNEKO_ALLOW_INTERNAL_MCP_HTTP=false",
            "OTAKUNEKO_PREVIEW_HTTP_BIND=127.0.0.1",
            "OTAKUNEKO_PREVIEW_HTTPS_BIND=127.0.0.1",
            "OTAKUNEKO_PREVIEW_HTTP_PORT=8080",
            "OTAKUNEKO_PREVIEW_HTTPS_PORT=8443",
            "OTAKUNEKO_FRONTEND_TLS_CERTFILE=./.local/tls/localhost.pem",
            "OTAKUNEKO_FRONTEND_TLS_KEYFILE=./.local/tls/localhost-key.pem",
            "OTAKUNEKO_PUBLIC_ORIGIN=https://localhost:8443",
            "OTAKUNEKO_BACKEND_IMAGE=otakuneko-cloud-preview-backend:local",
            "OTAKUNEKO_FRONTEND_IMAGE=otakuneko-cloud-preview-frontend:local",
            "127.0.0.1:8001/mcp",
            "127.0.0.1:8004/mcp",
            "compose.cloud-preview.yml",
            "up -d --build",
            "Ensure-Tls" if label == "start_all.ps1" else "ensure_tls",
        ):
            assert needle in text, "%s missing %r" % (label, needle)
        # preview env generation must never enable local passwordless login or carry production host dirs
        preview_env_block = text.split("OTAKUNEKO_CLOUD_PREVIEW=true", 1)[1].split("OTAKUNEKO_TMDB_READ_ALLOWED", 1)[0]
        assert "OTAKUNEKO_ALLOW_LOCAL_AUTH_VIA_PROXY" not in preview_env_block
        assert "OTAKUNEKO_LOCAL_SETUP_SECRET" not in preview_env_block
        assert "/srv/otakuneko" not in preview_env_block
        # loopback refusal in both launchers
        assert "127.0.0.1|localhost|::1" in text or "@('127.0.0.1', 'localhost', '::1')" in text
        assert "loopback" in text
        # local modes kept (start_all.sh has no bare-metal restart mode; start_all.ps1 does)
        local_needles = ["local", "docker", "stop", "check", "compose.local.yml", "OTAKUNEKO_LOCAL_SETUP_SECRET"]
        if label == "start_all.ps1":
            local_needles.append("restart")
        for needle in local_needles:
            assert needle in text, "%s missing local contract %r" % (label, needle)
        # stop stops preview too
        assert "cloud-preview" in text.split("function Stop-Services" if label == "start_all.ps1" else "run_stop()", 1)[1].split("function Show-ToolStatus" if label == "start_all.ps1" else "run_check()", 1)[0]

    # usage / help text advertises starting and stopping cloud-preview
    sh_usage = sh.split("usage() {", 1)[1].split("}", 1)[0]
    ps1_usage = ps1.split("function Show-Usage {", 1)[1].split("function Show-Menu", 1)[0]
    for usage in (sh_usage, ps1_usage):
        assert "cloud-preview" in usage
        assert "stop" in usage.split("cloud-preview", 1)[1]
    # bat wrapper passes args through, pause behaviour for double-click unchanged
    assert "start_all.ps1\" %*" in bat
    assert "cloud-preview" in bat and "local|docker|cloud-preview" in bat
    # interactive menus expose the mode in both shells
    assert '3) MODE="cloud-preview"' in sh
    assert "'3' { $script:Mode = 'cloud-preview'; return }" in ps1
    assert "'11' { $script:Mode = 'cloud-dev'; return }" in ps1
    assert "('cloud-preview','cloud-update','cloud-frontend','cloud-backend','cloud-dev') } { Start-CloudPreview $_ }" in ps1
    assert "cloud-preview) run_cloud_preview ;;" in sh


def test_start_all_ps1_parses_under_windows_powershell_when_available() -> None:
    powershell = shutil.which("powershell.exe") if os.name == "nt" else None
    if not powershell:
        pytest.skip("Windows PowerShell 5.1 not available")
    cmd = (
        "$errors = $null; $tokens = $null; "
        "[System.Management.Automation.Language.Parser]::ParseFile('%s', [ref]$tokens, [ref]$errors) | Out-Null; "
        "if ($errors -and $errors.Count -gt 0) { $errors | ForEach-Object { Write-Output $_.Message }; exit 1 }"
        % str(REPO_ROOT / "start_all.ps1")
    )
    result = subprocess.run(
        [powershell, "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", cmd],
        text=True,
        encoding="utf-8",
        errors="replace",
        capture_output=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_windows_preview_project_scopes_start_update_and_stop() -> None:
    ps1 = (REPO_ROOT / "start_all.ps1").read_text(encoding="utf-8-sig")
    start = ps1.split("function Start-CloudPreview", 1)[1].split("function Start-Docker", 1)[0]
    stop = ps1.split("function Stop-Services", 1)[1].split("function Show-ToolStatus", 1)[0]
    assert "$project = Get-CloudPreviewProject" in start
    assert "'compose', '-p', $project, '--env-file', '.env.cloud-local'" in start
    assert "$project = Get-CloudPreviewProject" in stop
    assert "docker compose -p $project --env-file '.env.cloud-local' -f 'compose.cloud.yml' -f 'compose.cloud-preview.yml' down" in stop


@pytest.mark.skipif(os.name != "nt", reason="Windows PowerShell launcher")
def test_windows_preview_project_is_stable_per_linked_worktree(tmp_path: Path) -> None:
    (tmp_path / ".git").mkdir()
    for parent in ("a", "b"):
        tree = tmp_path / parent / "same-name"
        tree.mkdir(parents=True)
        (tree / ".git").touch()
    script = r"""
        . .\start_all.ps1 help *> $null
        $Root = $env:TEST_PREVIEW_ROOT
        Get-CloudPreviewProject
        $Root = Join-Path $env:TEST_PREVIEW_ROOT 'a\same-name'
        Get-CloudPreviewProject
        $Root = $Root.ToUpperInvariant()
        Get-CloudPreviewProject
        $Root = Join-Path $env:TEST_PREVIEW_ROOT 'b\same-name'
        Get-CloudPreviewProject
    """
    result = subprocess.run(
        ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script],
        cwd=REPO_ROOT,
        env={**os.environ, "TEST_PREVIEW_ROOT": str(tmp_path)},
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
        check=True,
    )
    main, first, repeated, second = result.stdout.splitlines()
    assert main == "otakuneko-cloud-preview"
    assert first == repeated and first != second
    for project in (first, second):
        assert re.fullmatch(r"otakuneko-cloud-preview-[0-9a-f]{12}", project)


def test_interactive_invite_manager_scripts_contract_and_powershell_parse() -> None:
    bat = (REPO_ROOT / "manage_invites.bat").read_text(encoding="utf-8")
    assert r"scripts\manage_invites.ps1" in bat and "%*" in bat

    ps1_bytes = (REPO_ROOT / "scripts" / "manage_invites.ps1").read_bytes()
    assert ps1_bytes.startswith(b"\xef\xbb\xbf"), (
        "scripts/manage_invites.ps1 must stay UTF-8 BOM for Windows PowerShell 5.1"
    )
    ps1 = ps1_bytes.decode("utf-8-sig")
    sh = (REPO_ROOT / "deploy" / "cloud" / "manage-invites.sh").read_text(encoding="utf-8")

    for text, label in ((ps1, "scripts/manage_invites.ps1"), (sh, "deploy/cloud/manage-invites.sh")):
        for needle in (
            "OTAKUNEKO_TRIAL_MODEL_API_KEY",
            "otakuneko-trial-admin",
            "mcp-media",
            "mcp-bangumi",
            "mcp-tmdb",
            "mcp-personal",
            "NEKO-XXXX-XXXX",
        ):
            assert needle in text, f"{label} missing {needle!r}"
    assert "-AsSecureString" in ps1
    assert "read -r -s" in sh

    powershell = shutil.which("powershell.exe") if os.name == "nt" else None
    if powershell:
        cmd = (
            "$errors = $null; $tokens = $null; "
            "[System.Management.Automation.Language.Parser]::ParseFile('%s', [ref]$tokens, [ref]$errors) | Out-Null; "
            "if ($errors -and $errors.Count -gt 0) { $errors | ForEach-Object { Write-Output $_.Message }; exit 1 }"
            % str(REPO_ROOT / "scripts" / "manage_invites.ps1")
        )
        result = subprocess.run(
            [powershell, "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", cmd],
            text=True,
            encoding="utf-8",
            errors="replace",
            capture_output=True,
            timeout=60,
        )
        assert result.returncode == 0, result.stdout + result.stderr
