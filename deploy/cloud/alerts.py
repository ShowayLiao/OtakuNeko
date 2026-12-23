#!/usr/bin/env python3
"""OtakuNeko Cloud guardrail alert evaluator and webhook notifier (RFC-06 5.1).

The module is intentionally dependency-free (stdlib only, Python 3.8+) so the
single host can run it from cron/systemd without installing the backend
environment.  The rule engine is pure: evaluate(build)_report never touches the
network or the clock unless the caller asks for it.  Only the CLI path with
--notify / --notify-always performs an outbound HTTPS POST.

Snapshot input (one JSON object on stdin; every section is optional):

    {
      "generated_at": "2026-12-22T03:30:00Z",
      "trial": {
        "total_budget_micro": 100000000, "total_spent_micro": 65000000,
        "total_reserved_micro": 5000000,
        "daily_budget_micro": 10000000, "daily_spent_micro": 9200000,
        "daily_reserved_micro": 100000,
        "hourly_spend_micro": 3500000, "hourly_baseline_micro": 1000000
      },
      "pg": {
        "pools": {
          "business": {"requests_waiting": 0, "wait_timeouts": 0},
          "harness": {"requests_waiting": 4, "wait_timeouts": 1}
        },
        "slow_queries": 0,
        "max_query_seconds": 0.42
      },
      "traffic": {
        "active_runs": 24, "active_sse": 18,
        "max_concurrent_runs_global": 30, "max_active_sse": 30,
        "requests_total": 1000, "status_429": 180, "status_5xx": 25
      },
      "disk": {
        "filesystems": [{"mount": "/", "used_percent": 82.5}],
        "attachments_bytes": 4500000000,
        "attachments_limit_bytes": 5368709120
      },
      "jobs": {
        "backup": {"status": "failed", "message": "pg_dump exited 1"},
        "restore_verify": {"status": "passed", "last_success_at": "2026-12-20T04:30:00Z"}
      }
    }

Semantics worth knowing:

* Budget usage is (spent + reserved) / budget, evaluated for the global total
  and for the current UTC day.  A zero/missing budget disables that scope (the
  ledger starts with zero budgets until an operator sets one).  Only the
  highest crossed threshold (70 / 90 / 100) is reported per scope.
* Hourly spike uses trial.hourly_spike_ratio when supplied, otherwise
  hourly_spend_micro / hourly_baseline_micro when the baseline is positive.
* pg.pools.<name>.requests_waiting is a gauge; wait_timeouts and
  pg.slow_queries are deltas/counts for the collector's reporting window, so a
  stateless evaluation does not re-alert on a historical counter forever.
* max_active_sse falls back to max_concurrent_runs_global when omitted.
* Disk filesystem alerts fire strictly above 80% (warning) / 90% (critical);
  attachments warn at 80% and go critical at 95% of the 5 GiB global quota.
* backup/restore_verify jobs alert on failed=true or a failed status, and when
  last_success_at is older than 26 hours (daily backup) / 192 hours (weekly
  restore drill).  "now" resolves from --now, then snapshot.generated_at, then
  the wall clock, so captured snapshots replay deterministically.

CLI exit codes: 0 evaluation/notification succeeded (alerts may exist), 2 bad
input/usage, 3 webhook configuration or delivery failure.  Webhook URLs and
user-supplied messages are never written to stderr/stdout; embedded URLs and
known secrets are redacted from alert text before it is printed or posted.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys
import urllib.error
import urllib.request
from dataclasses import dataclass, fields
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple
from urllib.parse import urlsplit

SCHEMA = "otakuneko.cloud.alerts/v1"
DEFAULT_ATTACHMENTS_LIMIT_BYTES = 5 * 1024 * 1024 * 1024  # 5 GiB global quota (RFC-03/06)
DEFAULT_WEBHOOK_TIMEOUT_SECONDS = 5.0
WEBHOOK_ENV = "OTAKUNEKO_ALERT_WEBHOOK_URL"
WEBHOOK_TIMEOUT_ENV = "OTAKUNEKO_ALERT_WEBHOOK_TIMEOUT_SECONDS"
REDACT_ENV = "OTAKUNEKO_ALERT_REDACT"

_FAILED_JOB_STATUSES = frozenset({"failed", "failure", "error", "errored", "timeout", "timed_out"})

_URL_PATTERN = re.compile(r"https?://[^\s\"'<>]+")


@dataclass(frozen=True)
class Thresholds:
    """Operator-tunable defaults for all five alert families."""

    trial_warn_ratio: float = 0.70
    trial_critical_ratio: float = 0.90
    trial_exhausted_ratio: float = 1.00
    trial_hourly_spike_ratio: float = 3.0

    pg_waiting_warn: float = 3
    pg_waiting_critical: float = 10
    pg_wait_timeouts: float = 1
    pg_slow_query_count: float = 1
    pg_slow_query_seconds: float = 5.0

    traffic_concurrency_warn_ratio: float = 0.80
    traffic_concurrency_critical_ratio: float = 1.00
    traffic_429_warn_ratio: float = 0.15
    traffic_429_critical_ratio: float = 0.30
    traffic_5xx_warn_ratio: float = 0.02
    traffic_5xx_critical_ratio: float = 0.05

    disk_usage_warn_percent: float = 80.0
    disk_usage_critical_percent: float = 90.0
    attachments_warn_ratio: float = 0.80
    attachments_critical_ratio: float = 0.95

    backup_max_age_hours: float = 26.0
    restore_max_age_hours: float = 192.0

    @classmethod
    def from_mapping(cls, values: Mapping[str, Any]) -> "Thresholds":
        if not isinstance(values, Mapping):
            raise ValueError("thresholds must be a JSON object")
        allowed = {item.name for item in fields(cls)}
        unknown = sorted(str(key) for key in values if key not in allowed)
        if unknown:
            raise ValueError("unknown threshold field(s): " + ", ".join(unknown))
        parsed: Dict[str, float] = {}
        for name, value in values.items():
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ValueError("threshold %s must be a number" % name)
            numeric = float(value)
            if not math.isfinite(numeric) or numeric < 0:
                raise ValueError("threshold %s must be a finite non-negative number" % name)
            parsed[str(name)] = numeric
        return cls(**parsed)


DEFAULT_THRESHOLDS = Thresholds()


@dataclass(frozen=True)
class Alert:
    family: str
    code: str
    severity: str
    title: str
    message: str
    details: Mapping[str, Any]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "family": self.family,
            "code": self.code,
            "severity": self.severity,
            "title": self.title,
            "message": self.message,
            "details": dict(self.details),
        }


class WebhookError(RuntimeError):
    """Safe webhook failure; the message never contains the target URL or body."""


# ---------------------------------------------------------------------------
# Parsing / validation helpers.  Error messages name fields, never values.
# ---------------------------------------------------------------------------


def _section(parent: Mapping[str, Any], key: str, name: str) -> Mapping[str, Any]:
    value = parent.get(key)
    if value is None:
        return {}
    if not isinstance(value, Mapping):
        raise ValueError("%s must be a JSON object" % name)
    return value


def _number(value: Any, name: str, *, minimum: Optional[float] = None) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("%s must be a number" % name)
    numeric = float(value)
    if not math.isfinite(numeric):
        raise ValueError("%s must be finite" % name)
    if minimum is not None and numeric < minimum:
        raise ValueError("%s must be >= %s" % (name, minimum))
    return numeric


def _optional_number(
    parent: Mapping[str, Any], key: str, name: str, *, minimum: Optional[float] = None
) -> Optional[float]:
    if key not in parent or parent[key] is None:
        return None
    return _number(parent[key], name, minimum=minimum)


def _integer(value: Any, name: str, *, minimum: Optional[float] = None) -> int:
    numeric = _number(value, name, minimum=minimum)
    if numeric != int(numeric):
        raise ValueError("%s must be an integer" % name)
    return int(numeric)


def _parse_iso(value: Any, name: str) -> datetime:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("%s must be an ISO-8601 timestamp string" % name)
    text = value.strip()
    if text.endswith("Z") or text.endswith("z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        raise ValueError("%s must be an ISO-8601 timestamp string" % name) from None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _iso(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _resolve_now(snapshot: Mapping[str, Any], now: Any) -> datetime:
    if now is not None:
        if isinstance(now, datetime):
            moment = now
            if moment.tzinfo is None:
                moment = moment.replace(tzinfo=timezone.utc)
            return moment.astimezone(timezone.utc)
        if isinstance(now, str):
            return _parse_iso(now, "now")
        raise ValueError("now must be a datetime or ISO-8601 string")
    for key in ("generated_at", "now"):
        raw = snapshot.get(key)
        if raw is not None:
            return _parse_iso(raw, key)
    return datetime.now(timezone.utc)


def _safe_text(value: Any, name: str, secrets: Sequence[str] = (), limit: int = 500) -> str:
    if not isinstance(value, str):
        raise ValueError("%s must be a string" % name)
    text = " ".join(value.split())
    for secret in secrets:
        if secret and len(secret) >= 4:
            text = text.replace(secret, "<redacted>")
    text = _URL_PATTERN.sub("<redacted-url>", text)
    if len(text) > limit:
        text = text[: limit - 3] + "..."
    return text


def _alert(
    family: str,
    code: str,
    severity: str,
    title: str,
    message: str,
    details: Optional[Mapping[str, Any]] = None,
) -> Alert:
    return Alert(
        family=family,
        code=code,
        severity=severity,
        title=title,
        message=message,
        details=dict(details or {}),
    )


# ---------------------------------------------------------------------------
# Rule families
# ---------------------------------------------------------------------------


def _trial_alerts(trial: Mapping[str, Any], thresholds: Thresholds) -> List[Alert]:
    alerts: List[Alert] = []

    def budget_alert(scope: str, budget_key: str, spent_key: str, reserved_key: str) -> None:
        budget = _optional_number(trial, budget_key, "trial." + budget_key, minimum=0)
        if budget is None or budget <= 0:
            return
        spent = _number(trial.get(spent_key, 0), "trial." + spent_key, minimum=0)
        reserved = _number(trial.get(reserved_key, 0), "trial." + reserved_key, minimum=0)
        usage = spent + reserved
        ratio = usage / budget
        level = 0
        if ratio >= thresholds.trial_exhausted_ratio:
            level = 100
        elif ratio >= thresholds.trial_critical_ratio:
            level = 90
        elif ratio >= thresholds.trial_warn_ratio:
            level = 70
        if not level:
            return
        severity = "warning" if level == 70 else "critical"
        alerts.append(
            _alert(
                "trial_budget",
                "trial.budget." + scope,
                severity,
                "Trial %s budget at %d%% threshold" % (scope, level),
                "Trial %s budget usage is %.1f%% (threshold %d%%): spent=%s reserved=%s budget=%s micro."
                % (scope, ratio * 100, level, _fmt(spent), _fmt(reserved), _fmt(budget)),
                {
                    "scope": scope,
                    "threshold_percent": level,
                    "usage_ratio": round(ratio, 6),
                    "spent_micro": _fmt_num(spent),
                    "reserved_micro": _fmt_num(reserved),
                    "usage_micro": _fmt_num(usage),
                    "budget_micro": _fmt_num(budget),
                },
            )
        )

    budget_alert("total", "total_budget_micro", "total_spent_micro", "total_reserved_micro")
    budget_alert("daily", "daily_budget_micro", "daily_spent_micro", "daily_reserved_micro")

    spend = _optional_number(trial, "hourly_spend_micro", "trial.hourly_spend_micro", minimum=0)
    baseline = _optional_number(
        trial, "hourly_baseline_micro", "trial.hourly_baseline_micro", minimum=0
    )
    explicit_ratio = _optional_number(
        trial, "hourly_spike_ratio", "trial.hourly_spike_ratio", minimum=0
    )
    ratio: Optional[float] = None
    if explicit_ratio is not None:
        ratio = explicit_ratio
    elif spend is not None and baseline is not None and baseline > 0:
        ratio = spend / baseline
    if ratio is not None and ratio >= thresholds.trial_hourly_spike_ratio:
        if spend is None or spend > 0:
            alerts.append(
                _alert(
                    "trial_budget",
                    "trial.hourly_spike",
                    "warning",
                    "Trial hourly spend spike",
                    "Trial hourly spend is %.2fx the baseline (threshold %.2fx); hourly spend=%s micro."
                    % (ratio, thresholds.trial_hourly_spike_ratio, _fmt(spend)),
                    {
                        "ratio": round(ratio, 6),
                        "threshold_ratio": thresholds.trial_hourly_spike_ratio,
                        "hourly_spend_micro": None if spend is None else _fmt_num(spend),
                        "hourly_baseline_micro": None if baseline is None else _fmt_num(baseline),
                    },
                )
            )
    return alerts


def _pg_alerts(pg: Mapping[str, Any], thresholds: Thresholds) -> List[Alert]:
    alerts: List[Alert] = []
    pools = _section(pg, "pools", "pg.pools")
    for pool_name in sorted(pools):
        name = str(pool_name)
        metrics = pools[pool_name]
        if not isinstance(metrics, Mapping):
            raise ValueError("pg.pools.%s must be a JSON object" % name)
        waiting = _optional_number(
            metrics, "requests_waiting", "pg.pools.%s.requests_waiting" % name, minimum=0
        )
        if waiting is not None:
            severity = ""
            if waiting >= thresholds.pg_waiting_critical:
                severity = "critical"
            elif waiting >= thresholds.pg_waiting_warn:
                severity = "warning"
            if severity:
                alerts.append(
                    _alert(
                        "pg_health",
                        "pg.pool_waiting",
                        severity,
                        "PostgreSQL pool wait queue backlog (%s)" % name,
                        "Pool %s has %s requests waiting (warn at %s, critical at %s)."
                        % (
                            name,
                            _fmt(waiting),
                            _fmt(thresholds.pg_waiting_warn),
                            _fmt(thresholds.pg_waiting_critical),
                        ),
                        {
                            "pool": name,
                            "requests_waiting": _fmt_num(waiting),
                            "warn_threshold": thresholds.pg_waiting_warn,
                            "critical_threshold": thresholds.pg_waiting_critical,
                        },
                    )
                )
        timeouts = _optional_number(
            metrics, "wait_timeouts", "pg.pools.%s.wait_timeouts" % name, minimum=0
        )
        if timeouts is not None and timeouts >= thresholds.pg_wait_timeouts:
            alerts.append(
                _alert(
                    "pg_health",
                    "pg.pool_wait_timeouts",
                    "critical",
                    "PostgreSQL pool connection acquisition timeouts (%s)" % name,
                    "Pool %s observed %s connection wait timeout(s) in the reporting window."
                    % (name, _fmt(timeouts)),
                    {
                        "pool": name,
                        "wait_timeouts": _fmt_num(timeouts),
                        "threshold": thresholds.pg_wait_timeouts,
                    },
                )
            )

    slow_queries = _optional_number(pg, "slow_queries", "pg.slow_queries", minimum=0)
    max_query_seconds = _optional_number(pg, "max_query_seconds", "pg.max_query_seconds", minimum=0)
    count_breached = slow_queries is not None and slow_queries >= thresholds.pg_slow_query_count
    duration_breached = (
        max_query_seconds is not None and max_query_seconds >= thresholds.pg_slow_query_seconds
    )
    if count_breached or duration_breached:
        alerts.append(
            _alert(
                "pg_health",
                "pg.slow_queries",
                "warning",
                "Slow PostgreSQL queries detected",
                "Observed %s slow query(ies); max duration %s seconds (thresholds: count %s, seconds %s)."
                % (
                    _fmt(slow_queries or 0),
                    _fmt(max_query_seconds or 0),
                    _fmt(thresholds.pg_slow_query_count),
                    _fmt(thresholds.pg_slow_query_seconds),
                ),
                {
                    "slow_queries": None if slow_queries is None else _fmt_num(slow_queries),
                    "max_query_seconds": max_query_seconds,
                    "count_threshold": thresholds.pg_slow_query_count,
                    "seconds_threshold": thresholds.pg_slow_query_seconds,
                },
            )
        )
    return alerts


def _concurrency_alert(
    code: str,
    label: str,
    active: float,
    limit: float,
    thresholds: Thresholds,
) -> Optional[Alert]:
    if limit <= 0:
        return None
    ratio = active / limit
    severity = ""
    if ratio >= thresholds.traffic_concurrency_critical_ratio:
        severity = "critical"
    elif ratio >= thresholds.traffic_concurrency_warn_ratio:
        severity = "warning"
    if not severity:
        return None
    return _alert(
        "traffic_errors",
        code,
        severity,
        "%s concurrency near capacity" % label,
        "%s concurrency is %s/%s (%.1f%% of capacity; warn at %.0f%%, critical at %.0f%%)."
        % (
            label,
            _fmt(active),
            _fmt(limit),
            ratio * 100,
            thresholds.traffic_concurrency_warn_ratio * 100,
            thresholds.traffic_concurrency_critical_ratio * 100,
        ),
        {
            "active": _fmt_num(active),
            "limit": _fmt_num(limit),
            "usage_ratio": round(ratio, 6),
            "warn_ratio": thresholds.traffic_concurrency_warn_ratio,
            "critical_ratio": thresholds.traffic_concurrency_critical_ratio,
        },
    )


def _traffic_alerts(traffic: Mapping[str, Any], thresholds: Thresholds) -> List[Alert]:
    alerts: List[Alert] = []
    max_global = _optional_number(
        traffic, "max_concurrent_runs_global", "traffic.max_concurrent_runs_global", minimum=0
    )
    max_sse = _optional_number(traffic, "max_active_sse", "traffic.max_active_sse", minimum=0)
    if max_sse is None:
        max_sse = max_global
    active_runs = _optional_number(traffic, "active_runs", "traffic.active_runs", minimum=0)
    if active_runs is not None and max_global is not None:
        alert = _concurrency_alert(
            "traffic.active_runs", "Active Run", active_runs, max_global, thresholds
        )
        if alert:
            alerts.append(alert)
    active_sse = _optional_number(traffic, "active_sse", "traffic.active_sse", minimum=0)
    if active_sse is not None and max_sse is not None:
        alert = _concurrency_alert(
            "traffic.active_sse", "Active SSE", active_sse, max_sse, thresholds
        )
        if alert:
            alerts.append(alert)

    requests_total = _optional_number(
        traffic, "requests_total", "traffic.requests_total", minimum=0
    )
    if requests_total is not None and requests_total > 0:
        for key, code, label, warn_ratio, critical_ratio in (
            ("status_429", "traffic.429_ratio", "HTTP 429", thresholds.traffic_429_warn_ratio, thresholds.traffic_429_critical_ratio),
            ("status_5xx", "traffic.5xx_ratio", "HTTP 5xx", thresholds.traffic_5xx_warn_ratio, thresholds.traffic_5xx_critical_ratio),
        ):
            count = _optional_number(traffic, key, "traffic." + key, minimum=0)
            if count is None:
                continue
            if count > requests_total:
                raise ValueError("traffic.%s cannot exceed traffic.requests_total" % key)
            ratio = count / requests_total
            severity = ""
            if ratio >= critical_ratio:
                severity = "critical"
            elif ratio >= warn_ratio:
                severity = "warning"
            if not severity:
                continue
            alerts.append(
                _alert(
                    "traffic_errors",
                    code,
                    severity,
                    "%s ratio is elevated" % label,
                    "%s ratio is %.2f%% (%s of %s requests; warn at %.1f%%, critical at %.1f%%)."
                    % (
                        label,
                        ratio * 100,
                        _fmt(count),
                        _fmt(requests_total),
                        warn_ratio * 100,
                        critical_ratio * 100,
                    ),
                    {
                        "count": _fmt_num(count),
                        "requests_total": _fmt_num(requests_total),
                        "ratio": round(ratio, 6),
                        "warn_ratio": warn_ratio,
                        "critical_ratio": critical_ratio,
                    },
                )
            )
    return alerts


def _disk_alerts(disk: Mapping[str, Any], thresholds: Thresholds) -> List[Alert]:
    alerts: List[Alert] = []
    filesystems = disk.get("filesystems")
    if filesystems is not None:
        if not isinstance(filesystems, list):
            raise ValueError("disk.filesystems must be a JSON array")
        for index, entry in enumerate(filesystems):
            if not isinstance(entry, Mapping):
                raise ValueError("disk.filesystems[%d] must be a JSON object" % index)
            used = _number(
                entry.get("used_percent"),
                "disk.filesystems[%d].used_percent" % index,
                minimum=0,
            )
            mount = entry.get("mount") or entry.get("path") or entry.get("name") or "fs-%d" % index
            if not isinstance(mount, str):
                raise ValueError("disk.filesystems[%d].mount must be a string" % index)
            severity = ""
            if used >= thresholds.disk_usage_critical_percent:
                severity = "critical"
            elif used > thresholds.disk_usage_warn_percent:
                severity = "warning"
            if not severity:
                continue
            alerts.append(
                _alert(
                    "disk_capacity",
                    "disk.filesystem",
                    severity,
                    "Disk usage above %.0f%% on %s" % (thresholds.disk_usage_warn_percent, mount),
                    "Filesystem %s is %.1f%% used (alert above %.0f%%, critical at %.0f%%)."
                    % (
                        mount,
                        used,
                        thresholds.disk_usage_warn_percent,
                        thresholds.disk_usage_critical_percent,
                    ),
                    {
                        "mount": mount,
                        "used_percent": used,
                        "warn_percent": thresholds.disk_usage_warn_percent,
                        "critical_percent": thresholds.disk_usage_critical_percent,
                    },
                )
            )

    attachments_bytes = _optional_number(
        disk, "attachments_bytes", "disk.attachments_bytes", minimum=0
    )
    if attachments_bytes is not None:
        limit = _optional_number(
            disk, "attachments_limit_bytes", "disk.attachments_limit_bytes", minimum=0
        )
        if limit is None:
            limit = float(DEFAULT_ATTACHMENTS_LIMIT_BYTES)
        if limit > 0:
            ratio = attachments_bytes / limit
            severity = ""
            if ratio >= thresholds.attachments_critical_ratio:
                severity = "critical"
            elif ratio >= thresholds.attachments_warn_ratio:
                severity = "warning"
            if severity:
                alerts.append(
                    _alert(
                        "disk_capacity",
                        "disk.attachments",
                        severity,
                        "Attachment storage approaching quota",
                        "Attachment storage is %.1f%% full (%s of %s bytes; warn at %.0f%%, critical at %.0f%%)."
                        % (
                            ratio * 100,
                            _fmt(attachments_bytes),
                            _fmt(limit),
                            thresholds.attachments_warn_ratio * 100,
                            thresholds.attachments_critical_ratio * 100,
                        ),
                        {
                            "attachments_bytes": _fmt_num(attachments_bytes),
                            "limit_bytes": _fmt_num(limit),
                            "usage_ratio": round(ratio, 6),
                            "warn_ratio": thresholds.attachments_warn_ratio,
                            "critical_ratio": thresholds.attachments_critical_ratio,
                        },
                    )
                )
    return alerts


def _job_alerts(
    jobs: Mapping[str, Any],
    now: datetime,
    thresholds: Thresholds,
    secrets: Sequence[str],
) -> List[Alert]:
    alerts: List[Alert] = []
    for job_name, max_age_hours in (
        ("backup", thresholds.backup_max_age_hours),
        ("restore_verify", thresholds.restore_max_age_hours),
    ):
        raw = jobs.get(job_name)
        if raw is None:
            continue
        if not isinstance(raw, Mapping):
            raise ValueError("jobs.%s must be a JSON object" % job_name)
        status = raw.get("status")
        if status is not None and not isinstance(status, str):
            raise ValueError("jobs.%s.status must be a string" % job_name)
        failed_flag = raw.get("failed")
        if failed_flag is not None and not isinstance(failed_flag, bool):
            raise ValueError("jobs.%s.failed must be a boolean" % job_name)
        normalized = (status or "").strip().lower()
        if failed_flag is True or normalized in _FAILED_JOB_STATUSES:
            raw_message = raw.get("message")
            if raw_message is None:
                raw_message = "%s reported status '%s'" % (job_name, status or "failed")
            message = _safe_text(raw_message, "jobs.%s.message" % job_name, secrets)
            alerts.append(
                _alert(
                    "backup_restore",
                    job_name + ".failed",
                    "critical",
                    "%s failed" % ("Backup job" if job_name == "backup" else "Restore verification"),
                    "%s failed: %s" % (job_name, message),
                    {"job": job_name, "status": normalized or "failed", "message": message},
                )
            )
        last_raw = raw.get("last_success_at")
        if last_raw is not None:
            last_success = _parse_iso(last_raw, "jobs.%s.last_success_at" % job_name)
            age_hours = (now - last_success).total_seconds() / 3600.0
            if age_hours > max_age_hours:
                alerts.append(
                    _alert(
                        "backup_restore",
                        job_name + ".stale",
                        "critical",
                        "%s is stale" % ("Backup job" if job_name == "backup" else "Restore verification"),
                        "%s last succeeded at %s (%.1f hours ago; limit %.1f hours)."
                        % (job_name, _iso(last_success), age_hours, max_age_hours),
                        {
                            "job": job_name,
                            "last_success_at": _iso(last_success),
                            "age_hours": round(age_hours, 3),
                            "max_age_hours": max_age_hours,
                        },
                    )
                )
    return alerts


def _fmt(value: Optional[float]) -> str:
    """Human-friendly number formatting without float noise."""

    if value is None:
        return "n/a"
    if float(value).is_integer():
        return str(int(value))
    return ("%.4f" % float(value)).rstrip("0").rstrip(".")


def _fmt_num(value: float) -> Any:
    return int(value) if float(value).is_integer() else round(float(value), 6)


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def evaluate(
    snapshot: Mapping[str, Any],
    *,
    thresholds: Thresholds = DEFAULT_THRESHOLDS,
    now: Optional[Any] = None,
    secrets: Sequence[str] = (),
) -> List[Alert]:
    """Evaluate every guardrail family for one snapshot; pure (no I/O)."""

    if not isinstance(snapshot, Mapping):
        raise ValueError("snapshot must be a JSON object")
    if not isinstance(thresholds, Thresholds):
        raise ValueError("thresholds must be a Thresholds instance")
    moment = _resolve_now(snapshot, now)
    alerts: List[Alert] = []
    alerts.extend(
        _trial_alerts(_section(snapshot, "trial", "trial"), thresholds)
    )
    alerts.extend(_pg_alerts(_section(snapshot, "pg", "pg"), thresholds))
    alerts.extend(_traffic_alerts(_section(snapshot, "traffic", "traffic"), thresholds))
    alerts.extend(_disk_alerts(_section(snapshot, "disk", "disk"), thresholds))
    alerts.extend(
        _job_alerts(
            _section(snapshot, "jobs", "jobs"),
            moment,
            thresholds,
            tuple(item for item in secrets if isinstance(item, str)),
        )
    )
    return alerts


def build_report(
    snapshot: Mapping[str, Any],
    *,
    thresholds: Thresholds = DEFAULT_THRESHOLDS,
    now: Optional[Any] = None,
    secrets: Sequence[str] = (),
) -> Dict[str, Any]:
    """Evaluate a snapshot and wrap the alerts into the JSON report envelope."""

    moment = _resolve_now(snapshot, now) if isinstance(snapshot, Mapping) else None
    alerts = evaluate(snapshot, thresholds=thresholds, now=moment, secrets=secrets)
    if any(alert.severity == "critical" for alert in alerts):
        max_severity = "critical"
    elif alerts:
        max_severity = "warning"
    else:
        max_severity = "none"
    report: Dict[str, Any] = {
        "schema": SCHEMA,
        "generated_at": _iso(moment) if moment is not None else None,
        "alert_count": len(alerts),
        "max_severity": max_severity,
        "alerts": [alert.to_dict() for alert in alerts],
    }
    # Optional sanitized job summary so a zero-alert "restore passed" webhook
    # report is self-describing rather than an empty alert list.
    jobs = snapshot.get("jobs") if isinstance(snapshot, Mapping) else None
    if isinstance(jobs, Mapping):
        job_status: Dict[str, Any] = {}
        for job_name in ("backup", "restore_verify"):
            raw = jobs.get(job_name)
            if not isinstance(raw, Mapping):
                continue
            status_raw = raw.get("status")
            if isinstance(status_raw, str) and status_raw.strip():
                normalized = status_raw.strip().lower()
            elif raw.get("failed") is True:
                normalized = "failed"
            else:
                normalized = "unknown"
            entry: Dict[str, Any] = {"status": normalized}
            if raw.get("failed") is True:
                entry["failed"] = True
            last_raw = raw.get("last_success_at")
            if isinstance(last_raw, str) and last_raw.strip():
                entry["last_success_at"] = _iso(_parse_iso(last_raw, "jobs.%s.last_success_at" % job_name))
            raw_message = raw.get("message")
            if isinstance(raw_message, str):
                entry["message"] = _safe_text(
                    raw_message,
                    "jobs.%s.message" % job_name,
                    tuple(item for item in secrets if isinstance(item, str)),
                )
            job_status[job_name] = entry
        if job_status:
            report["job_status"] = job_status
    return report


# ---------------------------------------------------------------------------
# Webhook delivery
# ---------------------------------------------------------------------------


def _validate_webhook_url(url: Any) -> str:
    if not isinstance(url, str) or not url.strip():
        raise WebhookError("webhook URL is not configured (set %s)" % WEBHOOK_ENV)
    candidate = url.strip()
    try:
        parsed = urlsplit(candidate)
        hostname = parsed.hostname
    except ValueError:
        raise WebhookError("webhook URL is invalid") from None
    if parsed.scheme not in {"http", "https"} or not hostname:
        raise WebhookError("webhook URL must be an http(s) URL")
    return candidate


def deliver_webhook(
    url: str,
    report: Mapping[str, Any],
    *,
    timeout: float = DEFAULT_WEBHOOK_TIMEOUT_SECONDS,
    opener: Optional[Callable[..., Any]] = None,
) -> None:
    """POST the JSON report to the configured webhook with a hard timeout.

    The URL is only ever passed to the transport.  Errors raised by this
    function carry the exception type or HTTP status code, never the URL,
    request body, response body, or transport exception text.
    """

    target = _validate_webhook_url(url)
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)):
        raise ValueError("webhook timeout must be a positive number")
    timeout_value = float(timeout)
    if not math.isfinite(timeout_value) or timeout_value <= 0:
        raise ValueError("webhook timeout must be a positive number")
    payload = json.dumps(report, ensure_ascii=True, separators=(",", ":")).encode("utf-8")
    request = urllib.request.Request(
        target,
        data=payload,
        headers={
            "Content-Type": "application/json; charset=utf-8",
            "User-Agent": "otakuneko-cloud-alerts/1",
        },
        method="POST",
    )
    send = opener if opener is not None else urllib.request.urlopen
    response: Any = None
    try:
        response = send(request, timeout=timeout_value)
        status = getattr(response, "status", None)
        if status is None:
            getcode = getattr(response, "getcode", None)
            status = getcode() if callable(getcode) else None
    except urllib.error.HTTPError as exc:
        raise WebhookError("webhook returned HTTP %s" % exc.code) from None
    except Exception as exc:  # noqa: BLE001 - deliberately hides URL/exception text
        raise WebhookError("webhook delivery failed (%s)" % type(exc).__name__) from None
    finally:
        close = getattr(response, "close", None)
        if callable(close):
            try:
                close()
            except Exception:  # pragma: no cover - defensive close
                pass
    if status is None or not (200 <= int(status) < 300):
        raise WebhookError(
            "webhook returned HTTP %s" % (status if status is not None else "unknown")
        )


def _resolve_timeout(cli_value: Optional[float], environ: Mapping[str, str]) -> float:
    if cli_value is not None:
        timeout = float(cli_value)
    else:
        raw = environ.get(WEBHOOK_TIMEOUT_ENV, "").strip()
        if not raw:
            return DEFAULT_WEBHOOK_TIMEOUT_SECONDS
        try:
            timeout = float(raw)
        except ValueError:
            raise ValueError("%s must be a positive number" % WEBHOOK_TIMEOUT_ENV) from None
    if not math.isfinite(timeout) or timeout <= 0:
        raise ValueError("webhook timeout must be a positive number")
    return timeout


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _load_json_input(path: str, label: str = "snapshot") -> Any:
    if path == "-":
        raw = sys.stdin.read()
    else:
        try:
            with open(path, "r", encoding="utf-8") as handle:
                raw = handle.read()
        except OSError as exc:
            raise ValueError("cannot read %s (%s)" % (label, type(exc).__name__)) from None
    try:
        return json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError("%s is not valid JSON (line %d, column %d)" % (label, exc.lineno, exc.colno)) from None


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="alerts.py",
        description="Evaluate OtakuNeko Cloud guardrail alerts from a JSON snapshot on stdin.",
    )
    parser.add_argument("--input", default="-", help="snapshot JSON file (default: stdin; '-' = stdin)")
    parser.add_argument("--thresholds", default=None, help="JSON object overriding threshold defaults")
    parser.add_argument("--now", default=None, help="override evaluation time (ISO-8601, e.g. 2026-12-22T04:00:00Z)")
    parser.add_argument("--notify", action="store_true", help="POST the report when it contains at least one alert")
    parser.add_argument("--notify-always", action="store_true", help="POST the report even when there are no alerts")
    parser.add_argument("--webhook-url", default=None, help="override %s (prefer the env var to keep URLs out of argv)" % WEBHOOK_ENV)
    parser.add_argument("--timeout", type=float, default=None, help="webhook timeout seconds (default: env or 5)")
    parser.add_argument("--output", default=None, help="also write the JSON report to this file")
    return parser


def main(argv: Optional[Sequence[str]] = None, environ: Optional[Mapping[str, str]] = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    env = os.environ if environ is None else environ
    try:
        snapshot = _load_json_input(args.input, "snapshot")
        if not isinstance(snapshot, dict):
            raise ValueError("snapshot must be a JSON object")
        thresholds = DEFAULT_THRESHOLDS
        if args.thresholds:
            raw_thresholds = _load_json_input(args.thresholds, "thresholds")
            thresholds = Thresholds.from_mapping(raw_thresholds)
        secrets: List[str] = []
        for value in (env.get(WEBHOOK_ENV, ""), args.webhook_url or ""):
            if value:
                secrets.append(value)
        for extra in env.get(REDACT_ENV, "").split(","):
            if extra.strip():
                secrets.append(extra.strip())
        now = _parse_iso(args.now, "--now") if args.now else None
        report = build_report(snapshot, thresholds=thresholds, now=now, secrets=secrets)
    except ValueError as exc:
        sys.stderr.write("alerts.py: error: %s\n" % exc)
        return 2

    rendered = json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True)
    if args.output:
        try:
            with open(args.output, "w", encoding="utf-8") as handle:
                handle.write(rendered)
                handle.write("\n")
        except OSError as exc:
            sys.stderr.write("alerts.py: error: cannot write report (%s)\n" % type(exc).__name__)
            return 2
    sys.stdout.write(rendered + "\n")

    wants_notification = args.notify_always or (args.notify and bool(report["alerts"]))
    if not wants_notification:
        return 0
    try:
        timeout = _resolve_timeout(args.timeout, env)
        url = args.webhook_url if args.webhook_url is not None else env.get(WEBHOOK_ENV, "")
        deliver_webhook(url, report, timeout=timeout)
    except WebhookError as exc:
        sys.stderr.write("alerts.py: error: %s\n" % exc)
        return 3
    except ValueError as exc:
        sys.stderr.write("alerts.py: error: %s\n" % exc)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
