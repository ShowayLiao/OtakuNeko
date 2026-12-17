"""Run a local-only Host, persistence, approval, and synthetic effect smoke."""

from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path
from uuid import uuid4

from harness_adapters.fakes.models import (
    FakeModelA,
    ScriptedModel,
    ScriptedTurn,
    fake_model_capabilities,
)
from harness_core.contracts.approval import ApprovalDecision
from harness_core.contracts.execution import RunStatus
from harness_core.contracts.models import (
    DecisionKind,
    Disposition,
    FinalAnswer,
    FinishReason,
    ModelDecision,
    ToolProposal,
)
from harness_host.composition import HostConfig, build_host


def _write_model(*, final_only: bool = False) -> ScriptedModel:
    final = ScriptedTurn(
        decision=ModelDecision(
            kind=DecisionKind.FINAL,
            final=FinalAnswer(
                disposition=Disposition.ANSWERED,
                content="synthetic smoke write completed",
            ),
        ),
        finish_reason=FinishReason.STOP,
    )
    turns = (final,)
    if not final_only:
        turns = (
            ScriptedTurn(
                decision=ModelDecision(
                    kind=DecisionKind.INVOKE,
                    proposals=(
                        ToolProposal(
                            proposal_id="smoke-write-proposal",
                            capability_id="synthetic",
                            capability_version="1.0.0",
                            action_id="write",
                            arguments={"resource_id": "core-smoke"},
                        ),
                    ),
                ),
                finish_reason=FinishReason.TOOL_PROPOSALS,
            ),
            final,
        )
    return ScriptedModel(
        provider_id="offline-smoke",
        model_id="scripted-smoke",
        turns=turns,
        capabilities=fake_model_capabilities(),
    )


async def _run(workdir: Path) -> dict[str, object]:
    run_dir = workdir / f"scenario-{uuid4().hex}"
    config = HostConfig(data_dir=run_dir, control_token="core-smoke-token-0123456789abcdef")
    host = build_host(config, model=FakeModelA())
    try:
        created = await host.control_api.dispatch("POST", "/v1/sessions", {})
        read_session_id = str(created.body["session_id"])
        read = await host.control_api.dispatch(
            "POST",
            "/v1/runs",
            {
                "session_id": read_session_id,
                "client_request_id": "core-smoke-read",
                "input": "Find one offline science fiction recommendation.",
            },
        )
        if read.body["status"] != RunStatus.SUCCEEDED.value:
            raise RuntimeError("read-only Fake run did not succeed")
        read_run_id = str(read.body["run_id"])
    finally:
        host.close()

    host = build_host(config, model=_write_model())
    try:
        recovered_read = await host.control_api.dispatch(
            "GET", f"/v1/sessions/{read_session_id}/runs"
        )
        if not any(
            item["run_id"] == read_run_id and item["status"] == RunStatus.SUCCEEDED.value
            for item in recovered_read.body["runs"]
        ):
            raise RuntimeError("completed Run was not recovered from SQLite")
        session = await host.control_api.dispatch("POST", "/v1/sessions", {})
        write_session_id = str(session.body["session_id"])
        pending = await host.control_api.dispatch(
            "POST",
            "/v1/runs",
            {
                "session_id": write_session_id,
                "client_request_id": "core-smoke-write",
                "input": "Write a synthetic record after approval.",
            },
        )
        if pending.body["status"] != RunStatus.WAITING_APPROVAL.value:
            raise RuntimeError("synthetic write did not wait for approval")
        pending_run_id = str(pending.body["run_id"])
    finally:
        host.close()

    host = build_host(config, model=_write_model(final_only=True))
    try:
        status = await host.control_api.dispatch("GET", f"/v1/sessions/{write_session_id}/runs")
        if not any(item["run_id"] == pending_run_id for item in status.body["runs"]):
            raise RuntimeError("pending Run was not recovered from SQLite")
        approved = await host.control_api.dispatch(
            "POST",
            f"/v1/runs/{pending_run_id}/approve",
            {
                "session_id": write_session_id,
                "approval_id": pending.body["pending_approval_ref"],
                "command_id": "core-smoke-approval",
                "expected_state_version": pending.body["state_version"],
                "decision": ApprovalDecision.APPROVE.value,
            },
        )
        if approved.status_code != 200:
            raise RuntimeError("approval command was rejected")
        resumed = await host.control_api.dispatch(
            "POST",
            f"/v1/runs/{pending_run_id}/resume",
            {
                "session_id": write_session_id,
                "client_request_id": "core-smoke-write",
                "input": "Write a synthetic record after approval.",
            },
        )
        effect_count = host.write_tool.ledger.effect_count
        if resumed.body["status"] != RunStatus.SUCCEEDED.value or effect_count != 1:
            raise RuntimeError("approved synthetic write did not complete exactly one ledger entry")
        return {
            "status": "PASS",
            "read_run_id": read_run_id,
            "write_run_id": pending_run_id,
            "recovered_after_host_restart": True,
            "synthetic_effect_count": effect_count,
            "workdir": str(run_dir),
        }
    finally:
        host.close()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scenario", choices=("full",), default="full")
    parser.add_argument("--workdir", type=Path, required=True)
    args = parser.parse_args()
    args.workdir.mkdir(parents=True, exist_ok=True)
    result = asyncio.run(_run(args.workdir.resolve()))
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
