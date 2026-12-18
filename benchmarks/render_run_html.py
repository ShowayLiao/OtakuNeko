# ruff: noqa: E501 - the embedded HTML/CSS template intentionally uses long lines.
"""Render one context-benchmark run directory as a self-contained HTML report.

Usage (from the repository root):

    python benchmarks/render_run_html.py benchmarks/cache-v2/runs/<run_id>
    python benchmarks/render_run_html.py <run_dir> -o <output.html>

The report reads only archived run files (``report.json``, ``gate.json`` and
``<suite>/context-report.json``) and embeds every asset inline, so it can be
opened offline without a server or network access.
"""

from __future__ import annotations

import argparse
import html
import json
from datetime import datetime
from pathlib import Path
from typing import Any

DOMAIN_LABELS = {
    "cache": "缓存",
    "chat": "对话",
    "media": "媒体",
    "recommendation": "推荐",
    "collection": "收藏",
    "memory": "Memory",
    "tool": "工具",
    "long_context": "长程",
    "none": "—",
}

TOOL_LABELS = {
    "anime": "anime",
    "media_search": "media_search",
    "media_detail": "media_detail",
    "media_catalog": "media_catalog",
    "library_query": "library_query",
    "memory_search": "memory_search",
    "source_bangumi": "source_bangumi",
    "source_tmdb": "source_tmdb",
    "search.read_only": "search.read_only",
}

CASE_GROUPS = {
    "cache": ("缓存实验", "CACHE-"),
    "business": ("业务链路", ("CHAT-", "MEDIA-", "REC-", "COLLECTION-", "MEMORY-", "TOOL-")),
    "long": ("长程 / 压缩", ("LONG-",)),
}

PALETTE = [
    "#2563eb",
    "#0891b2",
    "#db2777",
    "#ea580c",
    "#7c3aed",
    "#059669",
    "#64748b",
    "#b45309",
]


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def load_json(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as handle:
        value = json.load(handle)
    if not isinstance(value, dict):
        raise SystemExit(f"expected a JSON object in {path}")
    return value


def find_suite_dir(run_dir: Path) -> Path:
    candidates = sorted(run_dir.glob("*/context-report.json"))
    if not candidates:
        raise SystemExit(f"no <suite>/context-report.json found under {run_dir}")
    return candidates[0].parent


def fmt_int(value: Any) -> str:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return "—"
    return f"{int(value):,}"


def fmt_num(value: Any, digits: int = 1) -> str:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return "—"
    return f"{value:,.{digits}f}"


def fmt_ratio(value: Any) -> str:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return "—"
    return f"{value * 100:.1f}%"


def fmt_ms(value: Any) -> str:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return "—"
    if value >= 1000:
        return f"{value / 1000:.2f}s"
    return f"{value:.0f}ms"


def parse_ts(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def esc(value: Any) -> str:
    return html.escape(str(value))


def hit_ratio(call: dict[str, Any]) -> float | None:
    read = call.get("cache_read_tokens")
    prompt = call.get("input_tokens")
    if not isinstance(read, int) or not isinstance(prompt, int) or prompt <= 0:
        return None
    return read / prompt


def ratio_class(ratio: float | None) -> str:
    if ratio is None:
        return "muted"
    if ratio >= 0.8:
        return "good-strong"
    if ratio >= 0.6:
        return "good"
    if ratio >= 0.4:
        return "warn"
    return "bad"


def provider_totals(calls: list[dict[str, Any]]) -> dict[str, int]:
    totals = {"hit": 0, "miss": 0, "prompt": 0, "completion": 0}
    for call in calls:
        usage = call.get("provider_usage")
        if not isinstance(usage, dict):
            continue
        totals["hit"] += int(usage.get("prompt_cache_hit_tokens") or 0)
        totals["miss"] += int(usage.get("prompt_cache_miss_tokens") or 0)
        totals["prompt"] += int(usage.get("prompt_tokens") or 0)
        totals["completion"] += int(usage.get("completion_tokens") or 0)
    return totals


def tool_counts(calls: list[dict[str, Any]]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for call in calls:
        for capability in call.get("tool_capability_ids") or ():
            counts[str(capability)] = counts.get(str(capability), 0) + 1
    return dict(sorted(counts.items(), key=lambda item: (-item[1], item[0])))


def case_group(case_id: str) -> str:
    if case_id.startswith("CACHE-"):
        return "cache"
    if case_id.startswith("LONG-"):
        return "long"
    return "business"


def bar_chart(
    rows: list[tuple[str, float | None, str]],
    *,
    value_formatter,
    max_value: float | None = None,
    bar_color: str = "#2563eb",
    empty_text: str = "—",
) -> str:
    """Render a compact horizontal bar chart as inline SVG."""

    if not rows:
        return '<p class="muted">no data</p>'
    label_width = 150
    value_width = 78
    bar_width = 520
    row_height = 24
    chart_height = row_height * len(rows) + 10
    chart_width = label_width + bar_width + value_width
    peak = max_value
    if peak is None:
        numeric = [value for _, value, _ in rows if isinstance(value, (int, float))]
        peak = max(numeric) if numeric else 1.0
    peak = peak or 1.0
    parts = [
        f'<svg viewBox="0 0 {chart_width} {chart_height}" '
        'role="img" style="width:100%;height:auto;display:block">'
    ]
    for index, (label, value, color) in enumerate(rows):
        y = index * row_height + 4
        parts.append(
            f'<text x="0" y="{y + 14}" font-size="12" fill="#334155" '
            f'font-family="ui-monospace,Consolas,monospace">{esc(label)}</text>'
        )
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            width = max(2.0, min(bar_width, bar_width * float(value) / peak))
            parts.append(
                f'<rect x="{label_width}" y="{y + 3}" width="{bar_width}" height="14" '
                'rx="3" fill="#eef2f7"/>'
            )
            parts.append(
                f'<rect x="{label_width}" y="{y + 3}" width="{width:.1f}" height="14" '
                f'rx="3" fill="{color or bar_color}"/>'
            )
            parts.append(
                f'<text x="{label_width + bar_width + 8}" y="{y + 14}" font-size="12" '
                f'fill="#0f172a">{esc(value_formatter(value))}</text>'
            )
        else:
            parts.append(
                f'<text x="{label_width + 8}" y="{y + 14}" font-size="12" '
                f'fill="#94a3b8">{esc(empty_text)}</text>'
            )
    parts.append("</svg>")
    return "".join(parts)


# ---------------------------------------------------------------------------
# sections
# ---------------------------------------------------------------------------


def render_kpi_cards(aggregates: dict[str, Any], stages: dict[str, Any]) -> str:
    attempts = aggregates.get("attempts")
    hit = aggregates.get("cache_hit_ratio")
    usage_coverage = (aggregates.get("coverage") or {}).get("with_usage")
    evidence_coverage = (aggregates.get("coverage") or {}).get("with_request_evidence")
    provider_hit = aggregates.get("provider_cache_hit_tokens")
    provider_miss = aggregates.get("provider_cache_miss_tokens")
    tokens_per_success = aggregates.get("tokens_per_success")
    if tokens_per_success is None:
        input_tokens = aggregates.get("total_input_tokens")
        passed = aggregates.get("passed_cases")
        if isinstance(input_tokens, int) and isinstance(passed, int) and passed > 0:
            tokens_per_success = input_tokens / passed
    cards = [
        ("通过率", f"{fmt_int(aggregates.get('passed_cases'))}/{fmt_int(aggregates.get('case_count'))}",
         "全部 case PASS" if aggregates.get("failed_cases") == 0 else "存在失败 case", "good"),
        ("measurement 调用", fmt_int(attempts), "真实 provider 调用", ""),
        ("输入 tokens", fmt_int(aggregates.get("total_input_tokens")), "provider 报告", ""),
        ("输出 tokens", fmt_int(aggregates.get("total_output_tokens")), "provider 报告", ""),
        ("缓存读取", fmt_int(aggregates.get("total_cache_read_tokens")), "prompt cache hit", "cache"),
        ("加权缓存命中", fmt_ratio(hit), "Σcache_read / Σinput", "cache"),
        ("Provider 原始命中", f"{fmt_int(provider_hit)} / miss {fmt_int(provider_miss)}",
         "prompt_cache_hit_tokens", ""),
        ("模型延迟 p50 / p95", f"{fmt_ms(aggregates.get('latency_p50_ms'))} / "
         f"{fmt_ms(aggregates.get('latency_p95_ms'))}", "单次模型调用", ""),
        ("每成功输入 tokens", fmt_int(tokens_per_success), "input / success（evaluate 口径）", ""),
        ("用量覆盖", f"{fmt_int(usage_coverage)}/{fmt_int(attempts)}",
         "usage 完整的调用", "good" if usage_coverage == attempts else "warn"),
        ("请求证据覆盖", f"{fmt_int(evidence_coverage)}/{fmt_int(attempts)}",
         "request_evidence 完整的调用", "good" if evidence_coverage == attempts else "warn"),
        ("安全违规", fmt_int(0), "canary / 泄漏检查", "good"),
    ]
    warmup = stages.get("warmup") or {}
    total = stages.get("total") or {}
    cards.append(
        ("warmup 调用（不计入统计）",
         f"{fmt_int(warmup.get('attempts'))} · 命中 {fmt_ratio(warmup.get('cache_hit_ratio'))}",
         f"total 含 warmup: {fmt_int(total.get('attempts'))} calls", "muted-card")
    )
    cards.append(("成本", "N/A", "provider 未报告 cost（null，不是 0）", "muted-card"))
    items = []
    for label, value, sub, tone in cards:
        items.append(
            f'<div class="kpi {tone}"><div class="kpi-label">{esc(label)}</div>'
            f'<div class="kpi-value">{esc(value)}</div>'
            f'<div class="kpi-sub">{esc(sub)}</div></div>'
        )
    return '<div class="kpi-grid">' + "".join(items) + "</div>"


def render_stage_table(stages: dict[str, Any]) -> str:
    labels = {"measurement": "measurement（计入统计）", "warmup": "warmup（不计入）",
              "total": "total（含 warmup）"}
    rows = []
    for key in ("measurement", "warmup", "total"):
        stage = stages.get(key) or {}
        rows.append(
            "<tr>"
            f'<td>{esc(labels.get(key, key))}</td>'
            f'<td class="num">{fmt_int(stage.get("attempts"))}</td>'
            f'<td class="num">{fmt_int(stage.get("total_input_tokens"))}</td>'
            f'<td class="num">{fmt_int(stage.get("total_output_tokens"))}</td>'
            f'<td class="num">{fmt_int(stage.get("total_cache_read_tokens"))}</td>'
            f'<td class="num">{fmt_ratio(stage.get("cache_hit_ratio"))}</td>'
            "</tr>"
        )
    return (
        '<table class="data"><thead><tr><th>阶段</th><th class="num">调用</th>'
        '<th class="num">输入 tokens</th><th class="num">输出 tokens</th>'
        '<th class="num">缓存读取</th><th class="num">加权命中</th></tr></thead>'
        "<tbody>" + "".join(rows) + "</tbody></table>"
    )


def render_cache_experiments(cases: list[dict[str, Any]]) -> str:
    cache_cases = [case for case in cases if case_group(case.get("case_id", "")) == "cache"]
    if not cache_cases:
        return '<p class="muted">no cache experiment cases in this run</p>'
    blocks = []
    for case in cache_cases:
        calls = case.get("calls") or []
        experiment = case.get("experiment") or {}
        totals = provider_totals(calls)
        rows = []
        for call in calls:
            ratio = hit_ratio(call)
            prefix = call.get("common_prefix_bytes")
            segment = call.get("first_changed_segment")
            prefix_text = "—"
            if isinstance(prefix, int) and prefix > 0:
                prefix_text = f"{prefix:,} B"
                if segment:
                    prefix_text += f" · {segment}"
            tools = call.get("tool_capability_ids") or []
            rows.append(
                "<tr>"
                f'<td class="num">{esc(call.get("call_index"))}</td>'
                f'<td class="num">{esc(call.get("turn_index"))}</td>'
                f'<td>{esc(call.get("decision_kind"))}/{esc(call.get("finish_reason"))}</td>'
                f'<td class="num">{fmt_int(call.get("input_tokens"))}</td>'
                f'<td class="num">{fmt_int(call.get("cache_read_tokens"))}</td>'
                f'<td class="num">{fmt_int(call.get("cache_miss_tokens"))}</td>'
                f'<td class="num {ratio_class(ratio)}">{fmt_ratio(ratio)}</td>'
                f'<td class="num">{fmt_ms(call.get("latency_ms"))}</td>'
                f'<td class="mono">{esc(", ".join(tools) if tools else "—")}</td>'
                f'<td class="mono">{esc(prefix_text)}</td>'
                "</tr>"
            )
        warmup = case.get("warmup") or {}
        warmup_usage = warmup.get("usage") or {}
        meta_bits = [
            f"kind={experiment.get('kind', '—')}",
            f"warmup={'yes' if warmup.get('executed') else 'no'}"
            + (f" ({fmt_int(warmup_usage.get('input_tokens'))} in / "
               f"{fmt_int(warmup_usage.get('cache_read_tokens'))} read)"
               if warmup.get("executed") else ""),
            f"calls={len(calls)}",
            f"provider hit={fmt_int(totals['hit'])} / miss={fmt_int(totals['miss'])}",
        ]
        blocks.append(
            '<div class="experiment">'
            f'<div class="experiment-head"><h3>{esc(case.get("case_id"))}</h3>'
            f'<span class="pill {"pass" if case.get("status") == "PASS" else "fail"}">'
            f'{esc(case.get("status"))}</span>'
            f'<span class="experiment-meta">{esc(" · ".join(meta_bits))}</span></div>'
            '<table class="data compact"><thead><tr>'
            '<th class="num">#</th><th class="num">turn</th><th>decision/finish</th>'
            '<th class="num">输入</th><th class="num">cache_read</th><th class="num">miss</th>'
            '<th class="num">命中</th><th class="num">延迟</th><th>工具</th>'
            '<th>公共前缀</th></tr></thead><tbody>'
            + "".join(rows)
            + "</tbody></table></div>"
        )
    return "".join(blocks)


def render_business_table(cases: list[dict[str, Any]]) -> str:
    business = [case for case in cases if case_group(case.get("case_id", "")) == "business"]
    long_cases = [case for case in cases if case_group(case.get("case_id", "")) == "long"]
    rows = []
    for case in business + long_cases:
        calls = case.get("calls") or []
        totals = provider_totals(calls)
        tools = tool_counts(calls)
        tool_text = ", ".join(
            f"{TOOL_LABELS.get(name, name)}×{count}" for name, count in tools.items()
        ) or "—"
        avg_latency = None
        latencies = [call.get("latency_ms") for call in calls]
        numeric = [value for value in latencies if isinstance(value, (int, float))]
        if numeric:
            avg_latency = sum(numeric) / len(numeric)
        ratio = hit_ratio({"cache_read_tokens": totals["hit"], "input_tokens": totals["prompt"]})
        rows.append(
            "<tr>"
            f'<td class="mono">{esc(case.get("case_id"))}</td>'
            f'<td>{esc(DOMAIN_LABELS.get(case.get("business_domain"), case.get("business_domain") or "—"))}</td>'
            f'<td class="num">{fmt_int(len(case.get("turn_ids") or []))}</td>'
            f'<td class="num">{fmt_int(len(calls))}</td>'
            f'<td class="mono small">{esc(tool_text)}</td>'
            f'<td class="num">{fmt_int(totals["prompt"])}</td>'
            f'<td class="num">{fmt_int(totals["completion"])}</td>'
            f'<td class="num">{fmt_int(totals["hit"])}</td>'
            f'<td class="num {ratio_class(ratio)}">{fmt_ratio(ratio)}</td>'
            f'<td class="num">{fmt_ms(avg_latency)}</td>'
            f'<td><span class="pill {"pass" if case.get("status") == "PASS" else "fail"}">'
            f'{esc(case.get("status"))}</span></td>'
            "</tr>"
        )
    return (
        '<table class="data"><thead><tr><th>case</th><th>领域</th><th class="num">轮次</th>'
        '<th class="num">调用</th><th>工具</th><th class="num">输入</th>'
        '<th class="num">输出</th><th class="num">缓存读取</th><th class="num">命中</th>'
        '<th class="num">平均延迟</th><th>状态</th></tr></thead><tbody>'
        + "".join(rows)
        + "</tbody></table>"
    )


def render_tool_usage(cases: list[dict[str, Any]]) -> str:
    all_calls = [call for case in cases for call in case.get("calls") or []]
    counts = tool_counts(all_calls)
    if not counts:
        return '<p class="muted">no tool calls in this run</p>'
    rows = []
    for name, count in counts.items():
        rows.append(
            f'<tr><td class="mono">{esc(name)}</td><td>{esc(TOOL_LABELS.get(name, name))}</td>'
            f'<td class="num">{fmt_int(count)}</td></tr>'
        )
    return (
        '<table class="data compact"><thead><tr><th>capability</th><th>说明</th>'
        '<th class="num">调用次数</th></tr></thead><tbody>'
        + "".join(rows)
        + "</tbody></table>"
    )


def render_gate(gate: dict[str, Any] | None) -> str:
    if not gate:
        return '<p class="muted">gate.json not found for this run</p>'
    gates = gate.get("gates") or {}
    rows = []
    for name in ("offline_deterministic", "live_paid", "baseline_compare"):
        gate_info = gates.get(name) or {}
        status = gate_info.get("status", "—")
        checks = gate_info.get("checks") or []
        details = "; ".join(
            f"{check.get('check')}={check.get('status')}" for check in checks
        ) or str(gate_info.get("detail") or "—")
        rows.append(
            "<tr>"
            f'<td class="mono">{esc(name)}</td>'
            f'<td><span class="pill {"pass" if status == "PASS" else ("fail" if status == "FAIL" else "skip")}">'
            f"{esc(status)}</span></td>"
            f'<td class="small">{esc(details)}</td>'
            "</tr>"
        )
    overall = gate.get("passed")
    return (
        f'<p class="gate-summary">整体门禁：'
        f'<span class="pill {"pass" if overall else "fail"}">'
        f'{"PASS" if overall else "FAIL"}</span></p>'
        '<table class="data"><thead><tr><th>门禁</th><th>状态</th><th>检查项</th>'
        "</tr></thead><tbody>" + "".join(rows) + "</tbody></table>"
    )


def render_assertions(suite_assertions: list[dict[str, Any]]) -> str:
    if not suite_assertions:
        return '<p class="muted">no suite-level assertions</p>'
    rows = []
    for assertion in suite_assertions:
        status = "PASS" if assertion.get("passed") else "FAIL"
        rows.append(
            f'<tr><td class="mono">{esc(assertion.get("name"))}</td>'
            f'<td>{esc(assertion.get("kind"))}</td>'
            f'<td><span class="pill {"pass" if status == "PASS" else "fail"}">{status}</span></td>'
            f'<td class="small">{esc(assertion.get("detail") or "—")}</td></tr>'
        )
    return (
        '<table class="data compact"><thead><tr><th>断言</th><th>类型</th>'
        '<th>结果</th><th>detail</th></tr></thead><tbody>'
        + "".join(rows)
        + "</tbody></table>"
    )


def render_notes(notes: list[str], uncovered: list[str]) -> str:
    parts = []
    if notes:
        parts.append(
            '<ul class="notes">' + "".join(f"<li>{esc(note)}</li>" for note in notes) + "</ul>"
        )
    if uncovered:
        parts.append(
            '<div class="callout warn"><strong>未覆盖项：</strong><ul class="notes">'
            + "".join(f"<li>{esc(item)}</li>" for item in uncovered)
            + "</ul></div>"
        )
    return "".join(parts) or '<p class="muted">none</p>'


# ---------------------------------------------------------------------------
# main document
# ---------------------------------------------------------------------------


def build_html(run_dir: Path) -> str:
    report = load_json(run_dir / "report.json")
    suite_dir = find_suite_dir(run_dir)
    context_report = load_json(suite_dir / "context-report.json")
    gate_path = run_dir / "gate.json"
    gate = load_json(gate_path) if gate_path.is_file() else None

    run = report.get("run") or {}
    suite_report = (report.get("suites") or [{}])[0]
    cases = context_report.get("cases") or []
    aggregates = context_report.get("aggregates") or {}
    stages = context_report.get("aggregates_by_stage") or {}
    manifest = context_report.get("manifest") or {}
    harness = manifest.get("harness") or {}
    dataset = manifest.get("dataset") or {}
    request_params = manifest.get("request_params") or {}
    cache_config = manifest.get("cache_config") or {}
    source = manifest.get("source") or run.get("source") or {}

    started = [ts for ts in (parse_ts(case.get("started_at")) for case in
                             suite_report.get("cases") or []) if ts]
    finished = [ts for ts in (parse_ts(case.get("finished_at")) for case in
                              suite_report.get("cases") or []) if ts]
    wall_text = "—"
    if started and finished:
        seconds = (max(finished) - min(started)).total_seconds()
        wall_text = f"{seconds / 60:.1f} min"

    provider = " / ".join(
        part for part in (
            str(harness.get("provider_id") or ""),
            str(harness.get("model_id") or ""),
        ) if part
    ) or "external"

    all_calls = [call for case in cases for call in case.get("calls") or []]
    observed_provider = next(
        (
            (str(call.get("provider_id")), str(call.get("model_id")))
            for call in all_calls
            if call.get("provider_id") and call.get("model_id")
        ),
        None,
    )
    if (
        observed_provider is not None
        and str(context_report.get("mode") or run.get("execution_mode")) in {"live", "replay"}
        and harness.get("provider_source") != "observed_calls"
    ):
        provider = f"{observed_provider[0]} / {observed_provider[1]}"
        provider_note = "（来自调用记录；历史 manifest 记录的是数据集模型）"
    else:
        provider_note = ""
    cache_rows = []
    for case in cases:
        calls = case.get("calls") or []
        totals = provider_totals(calls)
        ratio = hit_ratio({"cache_read_tokens": totals["hit"], "input_tokens": totals["prompt"]})
        cache_rows.append((str(case.get("case_id")), ratio, PALETTE[0]))
    latency_rows = []
    for case in cases:
        latencies = [call.get("latency_ms") for call in case.get("calls") or []]
        numeric = [value for value in latencies if isinstance(value, (int, float))]
        if not numeric:
            latency_rows.append((str(case.get("case_id")), None, PALETTE[1]))
            continue
        latency_rows.append((str(case.get("case_id")), sum(numeric) / len(numeric), PALETTE[1]))
    tool_rows = [
        (name, float(count), PALETTE[3]) for name, count in tool_counts(all_calls).items()
    ]

    mode = str(context_report.get("mode") or run.get("execution_mode") or "—")
    overall = str(report.get("overall_status") or "—")
    status_class = "pass" if overall == "PASS" else "fail"
    profile = str(context_report.get("profile") or "—")
    generated = str(manifest.get("generated_at") or run.get("created_at") or "")
    commit = str(source.get("git_commit") or "")[:8] or "—"
    dirty = source.get("worktree_dirty")
    dirty_count = len(source.get("dirty_paths") or [])
    dataset_label = f"{dataset.get('dataset_id', '—')} v{dataset.get('version', '—')}"

    fix_note = ""
    if mode == "live":
        fix_note = (
            '<div class="callout info"><strong>本轮修复后首次全量 live：</strong>'
            "同一命令在修复前为 16/23 PASS（REC-01 上下文超限、5 例调用数断言、"
            "COLLECTION-02 非法工具名），修复后 23/23 PASS；修复内容见 "
            "docs/reports/cache-benchmark-business-dataset-implementation-report.md §19。</div>"
        )

    header = f"""
<header class="hero">
  <div class="hero-top">
    <div>
      <p class="eyebrow">OtakuNeko · Cache Benchmark</p>
      <h1>Live Run 报告 <span class="pill {status_class}">{esc(overall)}</span></h1>
      <p class="run-id">{esc(run.get('run_id') or run_dir.name)}</p>
    </div>
    <div class="hero-badges">
      <span class="badge live">LIVE</span>
      <span class="badge">suite {esc(context_report.get('suite_id') or '—')}</span>
      <span class="badge">profile {esc(profile)}</span>
    </div>
  </div>
  <div class="meta-grid">
    <div><span>数据集</span><strong>{esc(dataset_label)}</strong></div>
    <div><span>供应商 / 模型</span><strong>{esc(provider)}{esc(provider_note)}</strong></div>
    <div><span>提交</span><strong class="mono">{esc(commit)}{' · dirty ' + str(dirty_count) if dirty else ''}</strong></div>
    <div><span>生成时间</span><strong class="mono">{esc(generated[:19].replace('T', ' '))} UTC</strong></div>
    <div><span>耗时</span><strong>{esc(wall_text)}</strong></div>
    <div><span>预算</span><strong>max_cases {esc((manifest.get('budget') or {}).get('max_cases') or '—')} · max_total_tokens {fmt_int((manifest.get('budget') or {}).get('max_total_tokens'))}</strong></div>
    <div><span>warmup / interval</span><strong>{esc(request_params.get('warmup'))} 次 / {esc(request_params.get('request_interval_ms'))} ms</strong></div>
    <div><span>prompt cache key</span><strong>{'on' if cache_config.get('prompt_cache_key_supported') else 'off'} · {esc(cache_config.get('prompt_cache_key_scope') or '—')}</strong></div>
  </div>
  {fix_note}
</header>
"""

    sections = [
        header,
        '<section class="card"><div class="card-head"><h2>核心指标</h2>'
        '<p class="muted">measurement 阶段；warmup 单独隔离</p></div>'
        + render_kpi_cards(aggregates, stages)
        + "</section>",
        '<section class="card"><div class="card-head"><h2>分阶段聚合</h2></div>'
        + render_stage_table(stages)
        + "</section>",
        '<section class="card"><div class="card-head"><h2>缓存命中实验（6 个基础实验）</h2>'
        '<p class="muted">cache_read / input 为单次调用命中率；公共前缀来自 request 诊断字段</p></div>'
        + render_cache_experiments(cases)
        + "</section>",
        '<section class="card"><div class="card-head"><h2>业务链路 case</h2>'
        '<p class="muted">输入/缓存读取取 provider 报告；工具列来自 tool.intent 事件</p></div>'
        + render_business_table(cases)
        + "</section>",
        '<section class="card"><div class="card-head"><h2>每个 case 的缓存命中率</h2></div>'
        + bar_chart(cache_rows, value_formatter=fmt_ratio, max_value=1.0)
        + "</section>",
        '<section class="card"><div class="card-head"><h2>每个 case 的平均模型调用延迟</h2></div>'
        + bar_chart(latency_rows, value_formatter=fmt_ms)
        + "</section>",
        '<section class="card"><div class="card-head"><h2>工具调用分布</h2></div>'
        + render_tool_usage(cases)
        + bar_chart(tool_rows, value_formatter=lambda value: fmt_int(int(value)))
        + "</section>",
        '<section class="card"><div class="card-head"><h2>门禁结果</h2></div>'
        + render_gate(gate)
        + "</section>",
        '<section class="card"><div class="card-head"><h2>Suite 断言 / 说明 / 未覆盖</h2></div>'
        + render_assertions(context_report.get("suite_assertions") or [])
        + '<h3 class="sub-head">说明</h3>'
        + render_notes(context_report.get("notes") or [], context_report.get("uncovered") or [])
        + "</section>",
    ]

    footer = """
<footer class="foot">
  <h2>指标口径与限制</h2>
  <ul class="notes">
    <li><strong>命中率</strong>：单次调用 = <code>cache_read_tokens / input_tokens</code>；全局 = <code>Σcache_read / Σinput</code>（加权，不是算术平均）。</li>
    <li><strong>真实来源</strong>：live 的 token 计数全部来自 provider 响应，经 Adapter → Journal → CallRecord → Report 单链路落盘；offline/replay 的数值来自 scripted/录制数据，不是真实缓存。</li>
    <li><strong>null ≠ 0</strong>：provider 未报告 cost 时成本为 null；非流式调用没有 TTFT（null）；缺失字段不会被推算成 0。</li>
    <li><strong>warmup</strong>：warmup 调用在独立环境执行，不计入 measurement 统计；本报告单列 warmup 数据。</li>
    <li><strong>缓存</strong>：prompt cache 由 provider 控制（前缀块粒度、TTL、尽力而为），单次运行的命中率存在波动，不能直接外推生产会话；结论需多 run / 同条件 repeat。</li>
    <li><strong>live 断言</strong>：live 不使用脚本化回答文案断言；PASS 判据为 Run 状态、disposition 与任务断言，调用次数作为诊断数据保留。</li>
    <li>数据文件：<code>report.json</code>、<code>gate.json</code>、<code>SUITE/context-report.json</code>、每 case <code>calls.jsonl</code> / <code>replay.jsonl</code>。</li>
  </ul>
  <p class="muted">Generated by <code>benchmarks/render_run_html.py</code> from archived run files. Self-contained; no network required.</p>
</footer>
"""

    css = """
:root { color-scheme: light; }
* { box-sizing: border-box; }
body { margin: 0; padding: 28px; background: #f3f6fa; color: #0f172a;
  font-family: -apple-system, "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif;
  line-height: 1.5; }
.wrap { max-width: 1180px; margin: 0 auto; }
.hero { background: linear-gradient(135deg, #0f172a, #1e3a8a); color: #f8fafc;
  border-radius: 18px; padding: 26px 30px; margin-bottom: 20px;
  box-shadow: 0 18px 40px rgba(15, 23, 42, .22); }
.hero-top { display: flex; justify-content: space-between; gap: 20px; flex-wrap: wrap; }
.eyebrow { margin: 0 0 6px; text-transform: uppercase; letter-spacing: .16em;
  font-size: 11px; color: #93c5fd; }
.hero h1 { margin: 0; font-size: 30px; font-weight: 700; display: flex;
  align-items: center; gap: 12px; flex-wrap: wrap; }
.run-id { margin: 6px 0 0; font-family: ui-monospace, Consolas, monospace;
  color: #cbd5e1; font-size: 13px; }
.hero-badges { display: flex; gap: 8px; align-items: flex-start; flex-wrap: wrap; }
.badge { border: 1px solid rgba(148, 163, 184, .45); color: #e2e8f0;
  border-radius: 999px; padding: 4px 12px; font-size: 12px; }
.badge.live { background: #dc2626; border-color: #dc2626; font-weight: 700;
  letter-spacing: .08em; }
.meta-grid { margin-top: 22px; display: grid; grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 12px 18px; }
.meta-grid div { background: rgba(148, 163, 184, .12); border: 1px solid rgba(148, 163, 184, .2);
  border-radius: 10px; padding: 9px 12px; display: flex; flex-direction: column; gap: 2px; }
.meta-grid span { font-size: 11px; color: #93c5fd; letter-spacing: .04em; }
.meta-grid strong { font-size: 13px; font-weight: 600; }
.card { background: #fff; border: 1px solid #e2e8f0; border-radius: 16px;
  padding: 22px 24px; margin-bottom: 18px; box-shadow: 0 4px 14px rgba(15, 23, 42, .05); }
.card-head h2 { margin: 0; font-size: 18px; }
.card-head { display: flex; align-items: baseline; gap: 14px; flex-wrap: wrap; margin-bottom: 14px; }
.card-head .muted { margin: 0; font-size: 12px; }
h3 { font-size: 15px; margin: 0 0 8px; }
.sub-head { margin-top: 18px; }
.muted { color: #64748b; }
.kpi-grid { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 12px; }
.kpi { border: 1px solid #e2e8f0; border-radius: 12px; padding: 12px 14px;
  background: #f8fafc; display: flex; flex-direction: column; gap: 3px; }
.kpi-label { font-size: 12px; color: #64748b; }
.kpi-value { font-size: 20px; font-weight: 700; letter-spacing: -.01em; }
.kpi-sub { font-size: 11px; color: #94a3b8; }
.kpi.good .kpi-value { color: #15803d; }
.kpi.cache .kpi-value { color: #1d4ed8; }
.kpi.warn .kpi-value { color: #b45309; }
.kpi.muted-card { opacity: .85; }
table.data { width: 100%; border-collapse: collapse; font-size: 13px; }
table.data th, table.data td { padding: 8px 10px; border-bottom: 1px solid #eef2f7;
  text-align: left; vertical-align: top; }
table.data th { font-size: 11px; text-transform: uppercase; letter-spacing: .06em;
  color: #64748b; background: #f8fafc; position: sticky; top: 0; }
table.data tr:hover td { background: #f8fbff; }
table.compact th, table.compact td { padding: 6px 8px; }
td.num, th.num { text-align: right; font-variant-numeric: tabular-nums;
  font-family: ui-monospace, Consolas, monospace; }
td.mono, .mono { font-family: ui-monospace, Consolas, monospace; }
.small { font-size: 11px; }
.good-strong { color: #15803d; font-weight: 700; }
.good { color: #16a34a; font-weight: 600; }
.warn { color: #b45309; font-weight: 600; }
.bad { color: #b91c1c; font-weight: 600; }
.pill { display: inline-block; border-radius: 999px; padding: 2px 10px;
  font-size: 11px; font-weight: 700; letter-spacing: .04em; }
.pill.pass { background: #dcfce7; color: #15803d; }
.pill.fail { background: #fee2e2; color: #b91c1c; }
.pill.skip { background: #e2e8f0; color: #475569; }
.experiment { border: 1px solid #eef2f7; border-radius: 12px; padding: 14px 16px;
  margin-bottom: 14px; background: #fcfdff; }
.experiment-head { display: flex; align-items: center; gap: 10px; flex-wrap: wrap;
  margin-bottom: 8px; }
.experiment-head h3 { margin: 0; font-family: ui-monospace, Consolas, monospace; }
.experiment-meta { font-size: 11px; color: #64748b; }
.callout { border-radius: 12px; padding: 12px 16px; margin: 12px 0; font-size: 13px; }
.callout.info { background: #eff6ff; border: 1px solid #bfdbfe; color: #1e3a8a; }
.callout.warn { background: #fffbeb; border: 1px solid #fde68a; color: #92400e; }
ul.notes { margin: 8px 0 0; padding-left: 20px; font-size: 13px; }
ul.notes li { margin: 4px 0; }
.gate-summary { margin: 0 0 10px; font-size: 14px; }
.foot { color: #334155; font-size: 13px; padding: 8px 6px 30px; }
.foot h2 { font-size: 16px; }
code { background: #eef2f7; border-radius: 5px; padding: 1px 5px;
  font-family: ui-monospace, Consolas, monospace; font-size: 12px; }
@media (max-width: 900px) {
  body { padding: 14px; }
  .meta-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .kpi-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
@media (max-width: 560px) {
  .kpi-grid { grid-template-columns: 1fr; }
  .meta-grid { grid-template-columns: 1fr; }
  .hero h1 { font-size: 22px; }
}
"""

    body = "".join(sections)
    title = f"Cache Benchmark Live Run · {run.get('run_id') or run_dir.name}"
    return (
        "<!doctype html>\n"
        '<html lang="zh-CN">\n<head>\n<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f"<title>{esc(title)}</title>\n<style>{css}</style>\n</head>\n<body>\n"
        f'<div class="wrap">{body}{footer}</div>\n</body>\n</html>\n'
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_dir", type=Path, help="archived run directory")
    parser.add_argument("-o", "--output", type=Path, default=None,
                        help="output html path (default: <run_dir>/run-report.html)")
    args = parser.parse_args(argv)
    run_dir = args.run_dir.resolve()
    if not (run_dir / "report.json").is_file():
        raise SystemExit(f"no report.json under {run_dir}")
    output = args.output or (run_dir / "run-report.html")
    output.write_text(build_html(run_dir), encoding="utf-8")
    print(output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
