"""Offline review probes. Run from backend with uv run --locked python.

Uses the existing scripted model, MockTransport and temporary SQLite stores.
No production imports are patched. A nonzero exit flags unmet review checks.
"""

import asyncio
import json
import os
import sys
import tempfile
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

BACKEND = Path(__file__).resolve().parents[3] / "backend"
if Path.cwd() != BACKEND or not Path(sys.executable).is_relative_to(BACKEND / ".venv"):
    raise SystemExit("Run in backend/ with the locked backend virtual environment")
sys.path.insert(0, str(BACKEND))

from benchmark import web_external_v1 as web  # noqa: E402
from harness_adapters.web_retrieval import web_retrieval_billing_status  # noqa: E402
from otakuneko_backend.browser_agent import browser_agent_tool_grants  # noqa: E402


async def probe(root: Path, case: str) -> tuple[bool, dict]:
    config = web.make_config(root, max_calls=1 if case == "quota" else 5)
    caps, scopes = browser_agent_tool_grants(config)
    actor = replace(web.make_identity(), capability_allowlist=caps, scopes=scopes)
    revoked = replace(
        actor,
        capability_allowlist=caps - {"web-retrieval"},
        scopes=scopes - {"web.execute", "web.confirm"},
    )
    provider = web.MockWebProvider(
        default_fetch_body="" if case == "empty" else web.LONG_BODY,
        search_payload={"results": [{"url": "invalid", "title": "ignored"}]}
        if case == "filtered"
        else None,
    )
    if case == "connect":

        def offline_failure(request):
            raise web.httpx.ConnectError("synthetic pre-send failure", request=request)

        provider.handler = offline_failure

    def script(request, turn, transcript):
        if turn == 1 and case in {"empty", "reread", "quota"}:
            target = "bad-target" if case == "quota" else "https://example.org/page"
            return web._invoke_turn(web._fetch_proposal(target))
        if turn == 1 or (case == "quota" and turn == 2):
            return web._invoke_turn(web._search_proposal())
        return web._final_turn("Done " + " ".join(web._observed_tokens(transcript)))

    host = web.build_composition(config, provider, web.EvalModel(script))
    await host.startup()
    try:
        sid = host.sessions.create_session(actor).session_id
        request = web.make_run_request(
            sid,
            permission_mode=web.PermissionMode.FULL_ACCESS
            if case == "confirm"
            else web.PermissionMode.MANUAL,
            run_options={
                "web_retrieval": {"enabled": True, "confirm_each_call": case != "confirm"}
            },
        )
        waiting = await host.sessions.run(actor, request)
        rid = waiting.state.run_id
        if case == "confirm":
            return (
                waiting.state.status is web.RunStatus.WAITING_APPROVAL and provider.count() == 0,
                {"before_human": waiting.state.status.value, "requests": provider.count()},
            )
        if case == "revoke":
            aid = waiting.state.pending_approval_ref
            await host.sessions.approve_run(
                actor,
                rid,
                approval_id=aid,
                command_id="review-approve",
                expected_state_version=waiting.state.state_version,
                decision=web.ApprovalDecision.APPROVE,
            )
            error = None
            try:
                await host.sessions.resume_run(revoked, rid, request)
            except web.RecoveryError as exc:
                error = str(exc)
            state = await host.journal.load_run(rid)
            approval = await host.journal.load_approval(aid)
            stale = (
                state.status is web.RunStatus.WAITING_APPROVAL
                and approval.status.value == "approved"
            )
            before = provider.count()
            if stale:
                await host.sessions.resume_run(actor, rid, request)
            return provider.count() == 0 and not stale, {
                "error": error,
                "after_revoke": state.status.value,
                "approval": approval.status.value,
                "requests_revoked": before,
                "requests_after_restore": provider.count(),
            }
        try:
            await web._settle(host, actor, request, waiting, prefix=case)
        except web.RecoveryError:
            if case != "connect":
                raise
        state = await host.journal.load_run(rid)
        results = await web._web_results(host, rid)
        facts = {
            "run": state.status.value,
            "requests": provider.count(),
            "results": [(item.status.value, item.error_code) for item in results],
        }
        if case == "connect":
            return (
                results[0].error_code == "web_provider_unavailable"
                and state.status is not web.RunStatus.WAITING_RECONCILIATION,
                facts,
            )
        if case == "quota":
            return provider.count() == 1 and results[-1].status is web.ToolStatus.SUCCEEDED, facts
        if case == "filtered":
            facts["billing"] = web_retrieval_billing_status(results[0])
            return facts["billing"] != "not_billed", facts
        if case == "empty":
            projection = await web._project(host, rid)
            facts["read"] = [item.read for item in projection.citations]
            return not any(facts["read"]), facts
        assert case == "reread"
        for label, identity in (("authorized", actor), ("web_revoked", revoked)):
            context = identity.execution_context(run_id=rid, session_id=sid, trace_id="review")
            try:
                page = await host.sessions.read_tool_result(
                    context, invocation_id=results[0].invocation_id, offset=20000, limit=100
                )
            except PermissionError:
                page = None
            facts[label] = len(page["text"]) if page else 0
        return facts["authorized"] == 100 and facts["web_revoked"] == 0, facts
    finally:
        await host.aclose()


def main() -> int:
    failures = 0
    with patch.dict(os.environ, {web.WEB_ENV: web.WEB_API_KEY}):
        for case in ("confirm", "revoke", "quota", "connect", "empty", "filtered", "reread"):
            with tempfile.TemporaryDirectory(dir=".artifacts") as tmp:
                passed, facts = asyncio.run(probe(Path(tmp), case))
                print("PASS" if passed else "FAIL", case, json.dumps(facts))
                failures += int(not passed)
    print(f"{failures}/7 review checks failed")
    return int(failures > 0)


if __name__ == "__main__":
    raise SystemExit(main())
