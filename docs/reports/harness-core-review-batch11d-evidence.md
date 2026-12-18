# Batch11-D 累计架构审查：执行证据

日期：2026-11-04。对应[主报告](harness-core-review-batch11d.md)。

所有凭据、账户、文本、数据库均为合成数据；HTTP 使用 MockTransport，不联网。SQLite 只在 `backend/.artifacts` 下新建并由 TemporaryDirectory 清理。没有改动既有测试。以下脚本是本次实际内联执行代码的留档；删除了 E2 中没有使用的 import，其余逻辑与执行时相同。脚本退出 0 表示完成观察，**不表示所观察行为符合合同**。

执行入口均为授权非沙盒 PowerShell 进程，先运行：

```powershell
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath 'backend'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
```

各节 Python 放入 PowerShell 单引号 here-string，通过 `@' ... '@ | uv run --locked python -` 执行，并用 `exit $LASTEXITCODE` 保留原生退出码。

## 环境与累计门禁

`uv sync --locked` 实际退出 0：

```text
Resolved 34 packages in 2ms
Checked 32 packages in 2ms
SYNC_EXIT=0
backend/.venv/Scripts/python.exe
backend
PYTHON_EXIT=0
```

Harness 门禁 `uv run --locked python scripts/check.py --batch Batch10` 退出 0：

```text
All checks passed!
165 files already formatted
Success: no issues found in 96 source files
452 passed, 2 skipped in 32.65s
[PASS] required files
[PASS] ruff check (exit 0)
[PASS] ruff format --check (exit 0)
[PASS] mypy (exit 0)
[PASS] pytest (exit 0)
[PASS] required tests executed
[PASS] build wheel (exit 0)
[PASS] harness wheel excludes business packages
[PASS] create isolated venv (exit 0)
[PASS] install wheel without index (exit 0)
[PASS] import installed wheel outside repo (exit 0)
overall: PASS
```

业务命令前仅在当前子进程清除 DSN：

```powershell
if (Test-Path Env:OTAKUNEKO_TEST_POSTGRES_DSN) {
    Remove-Item Env:OTAKUNEKO_TEST_POSTGRES_DSN
}
uv run --locked python scripts/check_backend.py --work-package Batch11-D
```

退出 0，实际关键输出：

```text
All checks passed!
63 files already formatted
Success: no issues found in 37 source files
SKIPPED tests/backend/contracts/test_repository_contract.py:73: OTAKUNEKO_TEST_POSTGRES_DSN is not configured
SKIPPED tests/backend/integration/test_catalog_routing.py:135: OTAKUNEKO_TEST_POSTGRES_DSN is not configured
SKIPPED tests/backend/integration/test_repositories.py:140: OTAKUNEKO_TEST_POSTGRES_DSN is not configured
78 passed, 3 skipped, 1 warning in 7.24s
[backend-tests] PASS
[wheel-build] PASS
[wheel-content] PASS: business services and both migrations are packaged
Batch11-D independent gate: PASS
```

独立 Host smoke、离线 Eval、G1 报告汇总命令见主报告 §9，三者实际退出 0：

```text
status: PASS
recovered_after_host_restart: true
synthetic_effect_count: 1
HOST_SMOKE_EXIT=0
{"overall": "PASS", "passed": 10, "cases": 10, "diff": ".artifacts/cumulative-review-20261104/eval-diff.json"}
EVAL_EXIT=0
Phase 1: PASS
PHASE_EXIT=0
```

上面的 Eval 路径统一为正斜线展示，主报告保留完整命令。阶段汇总输出到新的审计临时目录，没有覆盖既有 PHASE1-ACCEPTANCE.md。门禁自身产生的 JUnit 分别位于 `.artifacts/junit/Batch10.xml` 与 `.artifacts/junit/Batch11-D.xml`；统计以实际执行输出和 XML 为准。

## E1：持久 Run 重启后接受取消，恢复仍执行工具

命令：`uv run --locked python -`，退出 **0**。关闭、重开 SQLite 模拟进程内对象丢失，不将 InMemory 状态冒充耐久恢复。故障注入发生在模型 Decision 已提交、工具尚未执行的位置。

```python
import asyncio, json, tempfile
from pathlib import Path
from tests.harness.batch02_support import make_runtime, make_run_request
from tests.harness.integration.test_batch04_session_restart import _identity
from harness_adapters.fakes.models import FakeModelA, FakeModelB
from harness_adapters.state.sqlite import SQLiteRunJournal
from harness_application.sessions.sqlite_transcript import SQLiteTranscript
from harness_application.sessions.service import SessionService

class Crash(BaseException): pass

class CrashJournal(SQLiteRunJournal):
    async def commit(self, commit):
        result = await super().commit(commit)
        if any(e.event_type == 'model.completed' for e in commit.events):
            raise Crash('after committed model decision')
        return result

async def scenario(folder):
    root=Path(folder); identity=_identity()
    first=CrashJournal(root/'journal.sqlite3')
    transcript=SQLiteTranscript(root/'transcript.sqlite3')
    harness=make_runtime(model=FakeModelA(), journal=first)
    service=SessionService(
        runtime=harness.runtime, journal=first, transcript=transcript,
        id_factory=lambda p: {
            'session':'session-1','run':'run-cancel','trace':'trace-1'
        }[p])
    service.create_session(identity)
    request=make_run_request()
    try: await service.run(identity, request)
    except Crash: pass
    first.close(); transcript.close()
    with SQLiteRunJournal(root/'journal.sqlite3') as journal, \
         SQLiteTranscript(root/'transcript.sqlite3') as transcript:
        harness=make_runtime(model=FakeModelB(), journal=journal)
        service=SessionService(
            runtime=harness.runtime, journal=journal, transcript=transcript)
        before=await journal.load_run('run-cancel')
        receipt=await service.cancel_run(
            identity,'run-cancel',command_id='cancel-after-restart',
            expected_state_version=before.state_version)
        after=await journal.load_run('run-cancel')
        outcome=await service.resume_run(identity,'run-cancel',request)
        print(json.dumps({
            'cancel_receipt_status':receipt.status.value,
            'status_after_cancel':after.status.value,
            'status_after_resume':outcome.state.status.value,
            'tool_calls_after_cancel':len(harness.tool.invocations),
            'cancel_receipt_persisted':(
                await journal.load_cancel_receipt('cancel-after-restart')) is not None
        }))

with tempfile.TemporaryDirectory(dir='.artifacts',prefix='audit-cancel-') as folder:
    asyncio.run(scenario(folder))
```

实际输出：

```json
{"cancel_receipt_status": "running", "status_after_cancel": "running", "status_after_resume": "succeeded", "tool_calls_after_cancel": 1, "cancel_receipt_persisted": true}
```

## E2：模型 FinalAnswer 触发事件载荷失败

命令：`uv run --locked python -`，退出 **0**。由入口/模型审查 agent 执行，主审核对代码与完整输出。HTTP 是 MockTransport，仍消费真实 ChatCompletionsModelGateway 与 Runtime/Projector。

```python
import asyncio, json, sys
import httpx
from tests.harness.batch02_support import make_runtime, make_run_request
from tests.harness.support import make_context
from harness_adapters.model.chat_completions import (
    ChatCompletionsConfig, ChatCompletionsFeatureProfile,
    ChatCompletionsModelGateway,
)

async def scenario(text, run_id):
    def handler(request):
        return httpx.Response(200, json={'choices':[{
            'message':{'role':'assistant','content':text},
            'finish_reason':'stop'}]})
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        model=ChatCompletionsModelGateway(
            config=ChatCompletionsConfig(
                endpoint_url='https://mock.invalid/chat/completions',
                model='fake',provider_id='mock',api_key='test'),
            feature_profile=ChatCompletionsFeatureProfile(supports_tools=True),
            client=client)
        harness=make_runtime(model=model)
        try:
            outcome=await harness.runtime.run(
                make_run_request(), make_context(run_id=run_id))
            print(json.dumps({
                'case':run_id,'status':outcome.state.status.value,
                'answer_length':len(outcome.final_answer.content)
                    if outcome.final_answer else None}))
        except Exception as exc:
            state=await harness.journal.load_run(run_id)
            print(json.dumps({
                'case':run_id,'exception':type(exc).__name__,'message':str(exc),
                'durable_status':None if state is None else state.status.value,
                'terminal_result_exists':(
                    await harness.journal.load_run_result(run_id)) is not None}))

print(sys.executable)
asyncio.run(scenario('x' * 300000, 'oversized-final'))
asyncio.run(scenario(chr(1) * 6000, 'escaped-final'))
```

实际输出：

```text
backend/.venv/Scripts/python.exe
{"case": "oversized-final", "status": "succeeded", "answer_length": 300000}
{"case": "escaped-final", "exception": "PayloadTooLargeError", "message": "event payload is 36040 bytes; limit is 32768", "durable_status": "running", "terminal_result_exists": false}
```

## E3：冲突/回写、跨媒体 pull、初始进度

命令：`uv run --locked python -`，退出 **0**。3 个场景分别使用新 SQLite；不存在真实账号或网络效果。

```python
import asyncio, json, tempfile
from pathlib import Path
from tests.backend.support.fake_account_sync import (
    FakeConnector, entry, setup_account_sync, maintain,
)
from otakuneko_infrastructure.database import SqliteDatabase
from otakuneko_infrastructure.repository_sets import SqliteRepositorySet
from otakuneko_services.identity import IdentityService
from otakuneko_services.account_sync import RemoteCollectionPage
from otakuneko_services.contracts import ServiceError

async def prepare(folder, count=1):
    repositories=SqliteRepositorySet(
        SqliteDatabase(Path(folder)/'business.sqlite3'))
    repositories.migrate()
    identity=IdentityService(repositories,local_setup_secret='audit-only')
    identity.initialize_local_owner('audit-only',display_name='Audit Owner')
    context=identity.context_from_session(identity.issue_local_session())
    connector=FakeConnector(pages=[RemoteCollectionPage(tuple(
        entry(f'subject-{i}',status='completed',rating=8,notes='note')
        for i in range(1,count+1)))])
    service,catalog=setup_account_sync(repositories,connector)
    for i in range(1,count+1):
        await catalog.import_public(maintain(context),f'subject-{i}')
    binding=await service.register_binding(
        context,provider='fake',credential='token')
    await service.import_collection(
        maintain(context),binding_id=binding.binding_id,credential='token',
        request_key='import-1',create_missing_library_items=True)
    return context,service,connector,binding

async def conflict_case(folder):
    context,service,connector,binding=await prepare(folder)
    item=(await service.library.list_items(context)).items[0]
    await service.library.update_item(
        context,item.library_item_id,{'rating':9},
        expected_revision=item.revision,request_key='local-change')
    connector.pages=[RemoteCollectionPage((
        entry('subject-1',status='completed',rating=7,notes='note'),))]
    await service.import_collection(
        maintain(context),binding_id=binding.binding_id,credential='token',
        request_key='import-2',create_missing_library_items=True)
    plan1=await service.plan_sync(context,binding.binding_id)
    plan2=await service.plan_sync(context,binding.binding_id)
    first=next(c for c in plan1.conflicts if c.field=='rating')
    second=next(c for c in plan2.conflicts if c.field=='rating')
    error=None
    try:
        await service.resolve_conflict(
            context,conflict_id=second.conflict_id,resolution='local',
            request_key='resolve-second')
    except ServiceError as exc: error=exc.code
    pushed=await service.push_fields(
        context,binding_id=binding.binding_id,credential='token',
        media_id=item.media_id,fields=('rating',),request_key='push-conflict')
    resolved=await service.resolve_conflict(
        context,conflict_id=first.conflict_id,resolution='remote',
        request_key='resolve-first')
    current=await service.library.get(context,item.media_id)
    print(json.dumps({
        'case':'conflict',
        'classification':next(d.classification for d in plan1.items
                              if d.field=='rating'),
        'repeated_plan_same_id':first.conflict_id==second.conflict_id,
        'resolve_second_error':error,'push_status':pushed.status,
        'push_count':len(connector.pushes),'resolution_status':resolved.status,
        'local_rating_after_remote_resolution':current.rating,'remote_rating':7}))

async def pull_case(folder):
    context,service,connector,binding=await prepare(folder,2)
    connector.pages=[RemoteCollectionPage(tuple(
        entry(f'subject-{i}',status='completed',rating=7,notes='note')
        for i in (1,2)))]
    await service.import_collection(
        maintain(context),binding_id=binding.binding_id,credential='token',
        request_key='import-2',create_missing_library_items=True)
    await service.update_preferences(
        context,binding_id=binding.binding_id,
        expected_revision=binding.revision,pull_fields=('rating',))
    error=None
    try:
        await service.apply_remote_changes(
            context,binding_id=binding.binding_id,request_key='pull')
    except ServiceError as exc: error=exc.code
    print(json.dumps({
        'case':'two-media-pull','error':error,'ratings_after_error':sorted(
            i.rating for i in (await service.library.list_items(context)).items)}))

async def progress_case(folder):
    context,service,connector,binding=await prepare(folder)
    item=(await service.library.list_items(context)).items[0]
    before=await service.progress.get_progress(context,item.media_id)
    connector.pages=[RemoteCollectionPage((entry(
        'subject-1',status='completed',rating=8,notes='note',episode_progress=3),))]
    result=await service.import_collection(
        maintain(context),binding_id=binding.binding_id,credential='token',
        request_key='import-2',create_missing_library_items=False,
        import_initial_progress=True)
    after=await service.progress.get_progress(context,item.media_id)
    print(json.dumps({
        'case':'existing-item-initial-progress',
        'created_library_items':result.created_library_items,
        'records_before':len(before.records),
        'watched_counts_after':[r.payload.watched_count for r in after.records]}))

for name,scenario in [
    ('conflict',conflict_case),('pull',pull_case),('progress',progress_case)
]:
    with tempfile.TemporaryDirectory(
        dir='.artifacts',prefix=f'audit-{name}-') as folder:
        asyncio.run(scenario(folder))
```

实际输出：

```json
{"case": "conflict", "classification": "both_changed", "repeated_plan_same_id": false, "resolve_second_error": "not_found", "push_status": "delivered", "push_count": 1, "resolution_status": "resolved_remote", "local_rating_after_remote_resolution": 9, "remote_rating": 7}
{"case": "two-media-pull", "error": "request_key_reused", "ratings_after_error": [7, 8]}
{"case": "existing-item-initial-progress", "created_library_items": 0, "records_before": 0, "watched_counts_after": [3]}
```

## E4：当次凭据与绑定账号错配仍发 PATCH

命令：`uv run --locked python -`，退出 **0**。Mock 定义 token-A/B 分别对应合成账号 A/B；此证据确认缺失复验和发出请求，不声称运行了真实 Bangumi。

```python
import asyncio,json,httpx
from otakuneko_infrastructure.providers.bangumi.account_connector import (
    BangumiAccountConnector,
)
from otakuneko_services.account_sync import AccountPushRequest
from otakuneko_services.provider_contracts import ProviderEntityRef

async def scenario():
    calls=[]
    def handler(request):
        actor=('account-B'
               if request.headers.get('Authorization')=='Bearer token-B'
               else 'account-A')
        calls.append({'method':request.method,'path':request.url.path,
                      'credential_account':actor})
        return httpx.Response(
            200,json={'id':actor} if request.method=='GET' else {})
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        connector=BangumiAccountConnector(
            base_url='https://mock.invalid',user_agent='audit-only',
            http_client=client)
        assert await connector.verify_credential('token-A')=='account-A'
        before=len(calls)
        ack=await connector.push_patch(AccountPushRequest(
            'binding-A','token-B','account-A',
            ProviderEntityRef('bangumi','subject','1'),
            {'rating':9},'audit-op',{'rating':8}))
        print(json.dumps({
            'case':'credential-account-mismatch','bound_account':'account-A',
            'accepted':ack.accepted,'calls_during_push':calls[before:],
            'unverified_volume_writable':
                'volume_progress' in connector.descriptor().writable_fields}))

asyncio.run(scenario())
```

实际输出：

```json
{"case": "credential-account-mismatch", "bound_account": "account-A", "accepted": true, "calls_during_push": [{"method": "PATCH", "path": "/v0/users/-/collections/1", "credential_account": "account-B"}], "unverified_volume_writable": true}
```

## E5：只读输出缺 required 字段仍作成功处理

命令：`uv run --locked python -`，退出 **0**。

```python
import asyncio,json
from tests.harness.batch02_support import make_runtime,make_run_request
from tests.harness.support import make_context
from harness_adapters.fakes.models import FakeModelA
from harness_core.contracts.tools import ToolResult,ToolStatus

class InvalidReadTool:
    async def invoke(self,invocation,context):
        return ToolResult(invocation_id=invocation.invocation_id,
                          status=ToolStatus.SUCCEEDED,output={'unexpected':True})

async def scenario():
    harness=make_runtime(model=FakeModelA(),tool=InvalidReadTool())
    outcome=await harness.runtime.run(make_run_request(),make_context())
    result=await harness.journal.load_result(outcome.observations[0].invocation_id)
    print(json.dumps({
        'case':'invalid-read-output','run_status':outcome.state.status.value,
        'observation_status':outcome.observations[0].status.value,
        'required_output_fields':['query','items'],
        'actual_output_keys':list(result.output.keys())}))

asyncio.run(scenario())
```

实际输出：

```json
{"case": "invalid-read-output", "run_status": "succeeded", "observation_status": "succeeded", "required_output_fields": ["query", "items"], "actual_output_keys": ["unexpected"]}
```

## 静态证据与留档边界

HCR-010 使用主报告中 Runtime→Builder→HTTP 消息投影的源码路径，未单独动态复现；没有将其写成已证明的权限绕过。HCR-005 的事务分离是源码强证据，实际复现了子键碰撞，没有额外假称测试了两次事务之间的崩溃。

所有定向脚本在内存 stdin 执行；临时数据库在各脚本结束时清理。独立 Host smoke 与 phase/eval 审计临时目录仅用于本轮验证，必要命令和结果已归档到这两份 Markdown；既有门禁自己的 `.artifacts` 产物由其原有机制管理。本次不清理用户已有 build-env、pytest 目录、旧 worktree 或数据库。

最终通过 `uv run --locked python -` 解析两份报告与本轮 JUnit，退出 0：

```json
{"gate": "Batch10", "passed": 452, "skipped": 2, "failures": 0, "errors": 0}
{"gate": "Batch11-D", "passed": 78, "skipped": 3, "failures": 0, "errors": 0}
{"report_sections": 11, "findings": 10, "severity": {"P0": 0, "P1": 5, "P2": 5, "P3": 0}, "evidence_python_blocks_parsed": 5, "broken_relative_links": []}
```

初次报告核验曾因 PowerShell stdin 的中文字标点匹配失配退出 1；改用 ASCII 标记后通过，未因此修改被审代码或测试。报告中复现脚本语法均以 `ast.parse` 验证；没有为最终文档检查重复执行已经通过的完整门禁。
