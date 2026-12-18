"""Context benchmark: paid live execution, capture/replay, real usage backfill."""

from __future__ import annotations

import asyncio
import json
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from benchmark.adapters.live import LiveModeUnavailable
from benchmark.adapters.replay import RecordingModelGateway, ReplayStore
from benchmark.adapters.scripted import build_scripted_model
from benchmark.context_cli import main_context
from benchmark.context_runner import (
    UNCOVERED_LIVE,
    UNCOVERED_PROVIDER_EVIDENCE,
    _live_model_factory,
    _LiveBudgetGateway,
    _scoring_case_for_capture,
)
from benchmark.contracts import ExecutionMode
from benchmark.datasets import load_context_dataset
from benchmark.runner import BudgetLimits, RunOptions, run_benchmark

from harness_adapters.fakes.models import fake_model_capabilities
from harness_adapters.model.errors import ProviderToolCallError, ToolCallErrorReason
from harness_core.contracts.models import ModelRequestEvidence, ModelUsage
from harness_core.contracts.reasoning import ReasoningMode

BACKEND_ROOT = Path(__file__).resolve().parents[3]
REPOSITORY_ROOT = BACKEND_ROOT.parent
BENCHMARKS_ROOT = REPOSITORY_ROOT / "benchmarks"
SUITE_PATH = BENCHMARKS_ROOT / "cache-v1" / "suite.json"

__all__ = ["fake_model_capabilities"]


def _sha(prefix: str) -> str:
    return (prefix * 64)[:64]


class _FakeLiveGateway:
    """Scripted model that reports provider-like usage and request evidence."""

    def __init__(self, case_model: Any) -> None:
        self._base = build_scripted_model(case_model)
        self._requests: list[Any] = []
        self.provider_id = "deepseek"
        self.model_id = "deepseek-chat"

    @property
    def requests(self) -> list[Any]:
        return self._requests

    @property
    def capabilities(self) -> Any:
        return self._base.capabilities

    async def infer(self, request: Any) -> Any:
        self._requests.append(request)
        response = await self._base.infer(request)
        usage = response.usage
        if usage is None:
            return response
        provider_usage = {
            "prompt_tokens": usage.input_tokens,
            "completion_tokens": usage.output_tokens,
            "prompt_cache_hit_tokens": usage.cache_read_tokens,
            "prompt_cache_miss_tokens": usage.cache_miss_tokens,
        }
        enriched = ModelUsage(
            input_tokens=usage.input_tokens,
            output_tokens=usage.output_tokens,
            cache_read_tokens=usage.cache_read_tokens,
            cache_write_tokens=usage.cache_write_tokens,
            cache_miss_tokens=usage.cache_miss_tokens,
            provider_usage={
                key: int(value) for key, value in provider_usage.items() if value is not None
            },
        )
        evidence = ModelRequestEvidence(
            request_hash=_sha("1"),
            messages_hash=_sha("2"),
            provider_id=self.provider_id,
            model_id=self.model_id,
            streaming=False,
            request_parameters={"temperature": 0.0},
        )
        return replace(
            response,
            usage=enriched,
            request_evidence=evidence,
            # A real provider response reports the live provider identity; the scripted
            # base response keeps the dataset stub identity. Live capture fingerprints
            # must therefore use the captured identity, not the dataset case model.
            provider_id=self.provider_id,
            model_id=self.model_id,
        )

    def stream_control(self, request: Any) -> Any:
        return self._base.stream_control(request)

    def stream(self, request: Any) -> Any:
        return self._base.stream(request)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._base, name)


def _install_live_fakes(monkeypatch: pytest.MonkeyPatch) -> None:
    """Replace only the provider loader; keep the real recording/budget wrappers."""

    def factory(options: Any, controller: Any, store: ReplayStore) -> Any:
        def build(selected: Any) -> Any:
            return RecordingModelGateway(
                _LiveBudgetGateway(_FakeLiveGateway(selected.model), controller),
                store,
            )

        return build

    monkeypatch.setattr(
        "benchmark.context_runner._live_model_factory",
        factory,
    )
    monkeypatch.setattr(
        "benchmark.context_runner.validate_live_mode",
        lambda environ, *, budget_configured: None,
    )


def _live_options(artifacts_dir: Path, **overrides: Any) -> RunOptions:
    payload: dict[str, Any] = {
        "suites": ("cache-v1",),
        "mode": ExecutionMode.LIVE,
        "artifacts_dir": artifacts_dir,
        "suite_root": BENCHMARKS_ROOT,
        "allow_live": True,
        "allow_paid": True,
        "warmup": 1,
        "budget": BudgetLimits(max_cases=2),
    }
    payload.update(overrides)
    return RunOptions(**payload)


def _report_payload(artifacts_dir: Path, report: Any, suite_id: str = "cache-v1") -> dict[str, Any]:
    path = artifacts_dir / report.run.run_id / suite_id / "context-report.json"
    return json.loads(path.read_text(encoding="utf-8"))


def _case(payload: dict[str, Any], case_id: str) -> dict[str, Any]:
    matches = [case for case in payload["cases"] if case["case_id"] == case_id]
    assert matches, case_id
    return matches[0]


def test_live_run_records_provider_usage_evidence_and_capture(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install_live_fakes(monkeypatch)

    report = asyncio.run(run_benchmark(_live_options(tmp_path)))
    payload = _report_payload(tmp_path, report)

    assert payload["mode"] == "live"
    assert {case["status"] for case in payload["cases"]} == {"PASS"}
    assert UNCOVERED_LIVE not in payload["uncovered"]
    hit = _case(payload, "CACHE-HIT")
    calls = hit["calls"]
    assert calls, "live capture must record calls"
    first = calls[0]
    assert first["journal_usage_simulated"] is False
    assert first["provider_id"] == "deepseek"
    assert first["model_id"] == "deepseek-chat"
    assert first["usage"]["raw"]["input_tokens"] == 600
    assert first["usage"]["raw"]["cache_miss_tokens"] == 88
    assert first["usage"]["raw"]["provider_usage"]["prompt_cache_hit_tokens"] == 512
    assert first["request_evidence"]["request_hash"] == _sha("1")
    assert hit["replay"]["provider_replay"] == "recorded"
    assert hit["replay"]["captured_exchanges"] >= 1
    capture = Path(hit["artifact_dir"]) / "replay.jsonl"
    assert capture.is_file()
    assert json.loads(capture.read_text(encoding="utf-8").splitlines()[0])["request_sha256"]

    aggregates = payload["aggregates"]
    # max_cases=2 admits the two CACHE-HIT repeats (warmup pass excluded
    # from the measured repeats); the third case is a recorded budget stop.
    assert aggregates["total_input_tokens"] == 1200
    assert aggregates["total_cache_read_tokens"] == 1024


def test_live_run_requires_gates_and_writes_no_capture(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "benchmark.context_runner.validate_live_mode",
        lambda environ, *, budget_configured: None,
    )
    options = RunOptions(
        suites=("cache-v1",),
        mode=ExecutionMode.LIVE,
        artifacts_dir=tmp_path,
        suite_root=BENCHMARKS_ROOT,
    )
    report = asyncio.run(run_benchmark(options))
    payload = _report_payload(tmp_path, report)

    assert payload["mode"] == "live"
    assert {case["status"] for case in payload["cases"]} == {"NOT_RUN"}
    assert UNCOVERED_LIVE in payload["uncovered"]
    assert "blocked" in payload["notes"][0]
    assert not list(tmp_path.rglob("replay.jsonl"))


def test_live_run_blocked_when_provider_settings_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def blocked(environ: Any, *, budget_configured: bool) -> None:
        raise LiveModeUnavailable("missing live model settings")

    monkeypatch.setattr("benchmark.context_runner.validate_live_mode", blocked)

    report = asyncio.run(run_benchmark(_live_options(tmp_path)))
    payload = _report_payload(tmp_path, report)

    assert {case["status"] for case in payload["cases"]} == {"NOT_RUN"}
    assert "live model settings" in payload["notes"][0]
    assert not list(tmp_path.rglob("replay.jsonl"))


def test_live_capture_replays_deterministically(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install_live_fakes(monkeypatch)
    live_report = asyncio.run(
        run_benchmark(_live_options(tmp_path / "live", budget=BudgetLimits(max_cases=3)))
    )
    live_payload = _report_payload(tmp_path / "live", live_report)
    capture_dir = (tmp_path / "live" / live_report.run.run_id / "cache-v1").resolve()

    options = RunOptions(
        suites=("cache-v1",),
        mode=ExecutionMode.FAKE,
        artifacts_dir=tmp_path / "replay",
        suite_root=BENCHMARKS_ROOT,
        replay=True,
        replay_source=capture_dir,
        budget=BudgetLimits(max_cases=2),
    )
    replay_report = asyncio.run(run_benchmark(options))
    replay_payload = _report_payload(tmp_path / "replay", replay_report)

    assert {case["status"] for case in replay_payload["cases"]} == {"PASS"}
    live_hit = _case(live_payload, "CACHE-HIT")
    replay_hit = _case(replay_payload, "CACHE-HIT")
    assert replay_hit["replay"]["provider_replay"] == "replayed_from_capture"
    assert replay_hit["calls"][0]["usage"]["raw"]["input_tokens"] == 600
    assert replay_hit["calls"][0]["usage"]["raw"]["cache_miss_tokens"] == 88
    assert replay_hit["calls"][0]["journal_usage_simulated"] is False
    assert replay_hit["calls"][0]["request_evidence"]["request_hash"] == _sha("1")
    assert len(replay_hit["calls"]) == len(live_hit["calls"])


def test_replay_from_partial_capture_skips_missing_cases(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install_live_fakes(monkeypatch)
    live_report = asyncio.run(run_benchmark(_live_options(tmp_path / "live")))
    capture_dir = (tmp_path / "live" / live_report.run.run_id / "cache-v1").resolve()

    options = RunOptions(
        suites=("cache-v1",),
        mode=ExecutionMode.FAKE,
        artifacts_dir=tmp_path / "replay",
        suite_root=BENCHMARKS_ROOT,
        replay=True,
        replay_source=capture_dir,
        budget=BudgetLimits(max_cases=3),
    )
    report = asyncio.run(run_benchmark(options))
    statuses = {case.status.value for case in report.suites[0].cases}
    failure_types = {failure for case in report.suites[0].cases for failure in case.failure_types}

    assert statuses == {"PASS", "NOT_RUN"}
    assert "skipped" in failure_types


def test_live_budget_exhaustion_is_reported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install_live_fakes(monkeypatch)
    options = _live_options(tmp_path, budget=BudgetLimits(max_cases=1), repeat=1)
    # The suite always runs the whole standard profile (two cases).
    report = asyncio.run(run_benchmark(options))
    # Budget stops are part of the suite result (the archive only stores cases
    # that actually executed).
    statuses = [case.status.value for case in report.suites[0].cases]

    assert "BUDGET_EXHAUSTED" in statuses
    assert "PASS" in statuses


def test_live_model_factory_wraps_budget_and_recording(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    controller = SimpleNamespace()
    controller.reserve_tokens_for_call = lambda tokens: SimpleNamespace(denied=False)
    controller.record_model_call = lambda **kwargs: None

    class _Provider:
        provider_id = "deepseek"
        model_id = "deepseek-chat"
        capabilities = fake_model_capabilities()

        def __getattr__(self, name: str) -> Any:  # pragma: no cover - defensive
            raise AttributeError(name)

        async def infer(self, request: Any) -> Any:  # pragma: no cover - not used
            raise AssertionError("unused")

    monkeypatch.setattr(
        "benchmark.context_runner.load_live_model",
        lambda environ, *, require_budget=True: SimpleNamespace(
            provider_id="deepseek",
            model_id="deepseek-chat",
            gateway=_Provider(),
            settings_summary={"provider_id": "deepseek", "model_id": "deepseek-chat"},
        ),
    )
    options = SimpleNamespace(environ={})
    store = ReplayStore()
    factory = _live_model_factory(options, controller, store)

    gateway = factory(None)
    assert isinstance(gateway, RecordingModelGateway)
    assert gateway.provider_id == "deepseek"
    assert gateway.capabilities.supports_stream is False


def test_context_cli_rejects_replay_source_without_replay_mode(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    exit_code = main_context(
        [
            "run",
            "--suite",
            str(SUITE_PATH),
            "--replay-source",
            str(tmp_path / "capture"),
            "--output-dir",
            str(tmp_path / "out"),
        ]
    )
    assert exit_code == 2
    assert "replay-source requires --mode replay" in capsys.readouterr().out


def test_live_call_payload_keeps_sensitive_provider_payload_out(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install_live_fakes(monkeypatch)

    report = asyncio.run(run_benchmark(_live_options(tmp_path)))
    payload = _report_payload(tmp_path, report)
    hit = _case(payload, "CACHE-HIT")
    raw = hit["calls"][0]["usage"]["raw"]
    provider_usage = raw["provider_usage"]

    assert set(provider_usage) <= {
        "prompt_tokens",
        "completion_tokens",
        "total_tokens",
        "prompt_cache_hit_tokens",
        "prompt_cache_miss_tokens",
        "prompt_tokens_details.cached_tokens",
        "prompt_tokens_details.cache_write_tokens",
        "prompt_tokens_details.cache_miss_tokens",
        "completion_tokens_details.reasoning_tokens",
    }
    assert all(isinstance(value, int) for value in provider_usage.values())
    evidence = hit["calls"][0]["request_evidence"]
    assert set(evidence) <= {
        "schema_version",
        "request_hash",
        "messages_hash",
        "provider_id",
        "model_id",
        "streaming",
        "system_prompt_hash",
        "tools_hash",
        "output_token_limit",
        "prompt_cache_key_scope",
        "prompt_cache_key_digest",
        "response_format",
        "request_parameters",
        "timing_clock",
        "ttft_definition",
    }
    assert "messages" not in json.dumps(evidence["request_parameters"])
    assert UNCOVERED_PROVIDER_EVIDENCE not in payload["uncovered"]


class _ProviderLikeGateway:
    """Provider gateway whose only capability is ``infer`` (like the real adapter)."""

    provider_id = "deepseek"
    model_id = "deepseek-chat"

    def __init__(self, inner: Any) -> None:
        self._inner = inner
        self.capabilities = inner.capabilities

    def __getattr__(self, name: str) -> Any:
        raise AttributeError(name)

    async def infer(self, request: Any) -> Any:
        return await self._inner.infer(request)


def test_live_budget_gateway_collects_requests_without_provider_attribute(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The real provider gateway has no ``.requests``; the budget wrapper must record them."""

    def factory(options: Any, controller: Any, store: ReplayStore) -> Any:
        def build(selected: Any) -> Any:
            provider = _ProviderLikeGateway(_FakeLiveGateway(selected.model))
            return RecordingModelGateway(_LiveBudgetGateway(provider, controller), store)

        return build

    monkeypatch.setattr("benchmark.context_runner._live_model_factory", factory)
    monkeypatch.setattr(
        "benchmark.context_runner.validate_live_mode",
        lambda environ, *, budget_configured: None,
    )

    report = asyncio.run(run_benchmark(_live_options(tmp_path, budget=BudgetLimits(max_cases=3))))
    payload = _report_payload(tmp_path, report)
    hit = _case(payload, "CACHE-HIT")

    assert {case["status"] for case in payload["cases"]} == {"PASS"}
    assert hit["calls"], "provider calls must appear even without a provider .requests list"
    assert hit["calls"][0]["usage"]["raw"]["provider_usage"]["prompt_cache_hit_tokens"] == 512
    turn_assertions = {item["name"]: item for item in hit["assertions"]}
    assert turn_assertions["context.turn_ids"]["passed"] is True
    assert payload["aggregates"]["attempts"] > 0
    captured_read = sum(
        call["usage"]["raw"]["cache_read_tokens"] or 0
        for case in payload["cases"]
        for call in case["calls"]
    )
    assert payload["aggregates"]["total_cache_read_tokens"] == captured_read > 0


def test_captured_execution_drops_scripted_answer_assertions() -> None:
    dataset = load_context_dataset(BENCHMARKS_ROOT / "cache-v1" / "dataset.json")
    case = next(item for item in dataset.cases if item.case_id == "CACHE-HIT")
    relaxed = _scoring_case_for_capture(case)

    assert case.assertions.final_answer_contains
    assert not relaxed.assertions.final_answer_contains
    assert not relaxed.assertions.user_visible_result_contains
    assert relaxed.assertions.task_success == case.assertions.task_success
    # Live models choose their own tool-call count; call counts stay in the
    # report as diagnostics instead of failing the case.
    assert case.assertions.model_calls_max is not None
    assert relaxed.assertions.model_calls_max is None
    # The original case is untouched (dataclasses are frozen).
    assert case.assertions.final_answer_contains


def test_live_run_passes_with_unscripted_provider_answer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A real provider answer never matches the scripted text; live runs must still pass."""

    def factory(options: Any, controller: Any, store: ReplayStore) -> Any:
        def build(selected: Any) -> Any:
            base = _FakeLiveGateway(selected.model)
            original_infer = base.infer

            async def infer(request: Any) -> Any:
                response = await original_infer(request)
                decision = response.decision
                if decision is not None and decision.final is not None:
                    final = replace(decision.final, content="真实供应商生成的回答，不含占位文案。")
                    response = replace(response, decision=replace(decision, final=final))
                return response

            base.infer = infer  # type: ignore[method-assign]
            return RecordingModelGateway(_LiveBudgetGateway(base, controller), store)

        return build

    monkeypatch.setattr("benchmark.context_runner._live_model_factory", factory)
    monkeypatch.setattr(
        "benchmark.context_runner.validate_live_mode",
        lambda environ, *, budget_configured: None,
    )

    report = asyncio.run(run_benchmark(_live_options(tmp_path)))
    payload = _report_payload(tmp_path, report)

    assert {case["status"] for case in payload["cases"]} == {"PASS"}
    assert any("scripted answer-text assertions" in note for note in payload["notes"])
    assert {case["task_success"] for case in payload["cases"]} == {True}


def test_live_budget_gateway_retries_invalid_tool_call_name() -> None:
    """A transient provider tool-call name glitch is retried once, then succeeds."""

    from benchmark.budget import BudgetLimits, SuiteBudgetController

    calls: list[str] = []

    class _Gateway:
        provider_id = "deepseek"
        model_id = "deepseek-chat"
        capabilities = fake_model_capabilities()

        async def infer(self, request: Any) -> Any:
            calls.append("call")
            if len(calls) == 1:
                raise ProviderToolCallError(ToolCallErrorReason.NAME_INVALID)
            return SimpleNamespace(usage=None)

    controller = SuiteBudgetController(BudgetLimits())
    gateway = _LiveBudgetGateway(_Gateway(), controller)
    request = SimpleNamespace(messages=[SimpleNamespace(content="hello")], tool_definitions=())

    response = asyncio.run(gateway.infer(request))

    assert response is not None
    assert len(calls) == 2
    assert len(gateway.requests) == 1


def test_live_budget_gateway_records_failed_provider_call() -> None:
    """A dispatched-but-failed provider call keeps its request so captures stay matched.

    Without the request, ``build_call_records`` yields no record for the probe
    capture of the failed call and trajectory assembly aborts the whole suite
    with ``wire capture(s) without a call record``.
    """

    from benchmark.budget import BudgetLimits, SuiteBudgetController

    class _Gateway:
        provider_id = "deepseek"
        model_id = "deepseek-chat"
        capabilities = fake_model_capabilities()

        async def infer(self, request: Any) -> Any:
            raise RuntimeError("provider exploded")

    controller = SuiteBudgetController(BudgetLimits())
    gateway = _LiveBudgetGateway(_Gateway(), controller)
    request = SimpleNamespace(
        model_call_id="model-failed",
        messages=[SimpleNamespace(content="hello")],
        tool_definitions=(),
    )

    with pytest.raises(RuntimeError, match="provider exploded"):
        asyncio.run(gateway.infer(request))

    assert [record.model_call_id for record in gateway.requests] == ["model-failed"]


def test_live_provider_failure_does_not_abort_the_suite(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """One failing provider call must yield a failed case, not a crashed run."""

    def factory(options: Any, controller: Any, store: ReplayStore) -> Any:
        def build(selected: Any) -> Any:
            gateway = _FakeLiveGateway(selected.model)
            if selected.case_id == "CACHE-HIT":
                base = build_scripted_model(selected.model)

                async def failing_infer(request: Any) -> Any:
                    raise RuntimeError("provider exploded")

                gateway._base = base  # type: ignore[attr-defined]
                gateway.infer = failing_infer  # type: ignore[method-assign]
            return RecordingModelGateway(_LiveBudgetGateway(gateway, controller), store)

        return build

    monkeypatch.setattr("benchmark.context_runner._live_model_factory", factory)
    monkeypatch.setattr(
        "benchmark.context_runner.validate_live_mode",
        lambda environ, *, budget_configured: None,
    )

    report = asyncio.run(run_benchmark(_live_options(tmp_path, budget=BudgetLimits(max_cases=2))))
    payload = _report_payload(tmp_path, report)
    hit = _case(payload, "CACHE-HIT")

    # Before the fix, the probe capture of the failed call had no call record and
    # trajectory assembly raised, aborting the whole suite before a report existed.
    assert hit["status"] == "FAIL"
    assert payload["aggregates"]["case_count"] >= 1


def test_live_run_pins_reasoning_disabled_for_every_request(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The tiny live budgets reserve output tokens for decisions, not hidden thinking."""

    captured: list[Any] = []

    def factory(options: Any, controller: Any, store: ReplayStore) -> Any:
        def build(selected: Any) -> Any:
            gateway = _FakeLiveGateway(selected.model)
            original_infer = gateway.infer

            async def capture_request(request: Any) -> Any:
                captured.append(request)
                return await original_infer(request)

            gateway.infer = capture_request  # type: ignore[method-assign]
            return RecordingModelGateway(_LiveBudgetGateway(gateway, controller), store)

        return build

    monkeypatch.setattr("benchmark.context_runner._live_model_factory", factory)
    monkeypatch.setattr(
        "benchmark.context_runner.validate_live_mode",
        lambda environ, *, budget_configured: None,
    )

    report = asyncio.run(run_benchmark(_live_options(tmp_path)))
    payload = _report_payload(tmp_path, report)

    assert {case["status"] for case in payload["cases"]} == {"PASS"}
    assert captured
    assert {request.reasoning.mode for request in captured} == {ReasoningMode.DISABLED}
    assert all(not request.continuations for request in captured)
