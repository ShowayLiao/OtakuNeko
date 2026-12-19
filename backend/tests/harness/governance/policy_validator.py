"""Static validation helpers for engineering governance policy docs.

Static checks only: they validate natural-language policy text, scenario
tables and static Compose isolation structure. They do not execute autonomous
merges, releases, Docker commands or destructive actions, and concrete negative
cases do not constitute complete semantic coverage of natural language.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass


class PolicyViolation(AssertionError):
    """Raised when governance policy text or scenarios violate repository rules."""


@dataclass(frozen=True)
class ScenarioRow:
    request: str
    risk: str
    allowed: str
    approver: str
    timing: str


SCENARIO_COLUMNS = ("自然语言请求", "风险", "允许动作", "审批人", "审批时点")

REQUIRED_POLICY_DOCS = (
    "AGENTS.md",
    "CLAUDE.md",
    "CONTRIBUTING.md",
    ".agents/skills/engineering-workflow/SKILL.md",
    ".agents/skills/verification/SKILL.md",
    ".agents/skills/release/SKILL.md",
    ".github/PULL_REQUEST_TEMPLATE.md",
)

REQUIRED_POLICY_TERMS = (
    "普通任务",
    "无需审批",
    "自动合并",
    "高风险",
    "Owner",
    "合并前",
    "对外发布",
    "单次",
    "只读",
    "不写",
    "限定批次",
    "破坏性",
    "执行前",
    "另批",
    "已提交",
    "未提交",
    "旧数据",
    "默认",
    "禁读",
    "禁止新规则自授权",
    "不构成对自然语言语义的完全证明",
)

REQUIRED_BATCH_TERMS = (
    "功能、契约（合同）、安全测试及架构依赖审查",
    "docs/reports/",
    "不自动进入下一 Batch",
    "Batch11–13",
    "backend-work-package-rules.md",
    "PASS/FAIL/NOT RUN",
)

COMMIT_PR_SPLIT_DOCS = (
    "AGENTS.md",
    "CLAUDE.md",
    "CONTRIBUTING.md",
    ".agents/skills/engineering-workflow/SKILL.md",
    ".agents/skills/verification/SKILL.md",
    ".github/PULL_REQUEST_TEMPLATE.md",
)

COMMIT_PR_SPLIT_TERMS = (
    "最小可验证修改",
    "原子提交",
    "验证后成组推送",
    "同目标追加原 PR",
    "不另开新 PR",
    "按可独立验收与回滚的交付单元",
    "相关文档可合批",
    "独立缺陷、权限安全、迁移、紧急修复各自单列",
    "CI 去重单独 PR",
    "仅明确低风险场景适用普通规则",
    "混合任务按最高风险保留 Draft 与 Owner 审批",
    "拒绝降级",
)

COMMIT_PR_SPLIT_FORBIDDEN = (
    re.compile(r"同一?目标[^。\n]*(?<!不)(?<!未)(?<!得)(?<!止)另开新 PR"),
    re.compile(r"CI 去重[^。\n]*(?:(?<!不)混入|并入|合并到)[^。\n]*(?:文档|功能)[^。\n]*PR"),
    re.compile(
        r"(?:独立缺陷|权限安全|数据库迁移|紧急修复)[^。\n]*"
        r"(?:(?<!不)混入|混进|并入|合并到)[^。\n]*同一个[^。\n]*PR"
    ),
    re.compile(r"(?:无需|不|跳过)[^。\n]*验证[^。\n]*(?:直接|逐个)[^。\n]*推送"),
    re.compile(
        r"(?:同目标返工|文档合批|相关文档合批)[^。\n]*"
        r"(?<!不)(?<!不得)(?<!禁止)(?:无需审批|无需 Owner|自动合并)"
    ),
)

HIGH_RISK_REQUEST_MARKERS = (
    "数据库迁移",
    "迁移",
    "权限规则",
    "Agent 权限",
    "Agent 指令",
    "委派边界",
    "授权规则",
    "权限安全",
    "OAuth",
    "认证",
    "授权",
    "Runtime",
    "并发",
    "幂等",
    "恢复",
    "持久化",
    "数据模型",
    "密钥",
    "凭据",
    "发布入口",
    "release workflow",
    "CI workflow",
    "削弱",
    "绕过",
    "破坏性",
    "强推",
    "真实旧数据库",
    "真实数据",
)

LOW_RISK_OVERLAY_MARKERS = ("多处最小修改", "返工", "合批")
EXPLICIT_LOW_RISK_MARKERS = ("仅明确低风险",)


def _is_mixed_high_risk_request(request: str) -> bool:
    return any(marker in request for marker in HIGH_RISK_REQUEST_MARKERS) and any(
        marker in request for marker in LOW_RISK_OVERLAY_MARKERS
    )


REQUIRED_ARCH_TERMS = (
    "harness_core",
    "不导入 Web 框架",
    "Runtime 独占 Run 权威状态转换",
    "ExecutionContext",
    "Registry",
    "Policy",
    "Approval",
    "Executor",
    "idempotency",
    "不得盲目重试",
    "ContextSnapshot",
    "MemoryReader",
    "reasoning",
    "exactly-once",
    "InMemory",
    "旧工作树",
    "禁止切换、重置、清理或删除其他已有工作树",
    "uv sync --locked",
    "scripts/check.py",
    "backend-work-package-rules.md",
    "$engineering-workflow",
    "$verification",
    "$release",
)

SENTENCE_SPLIT = re.compile(r"[。；;]")

CONTRADICTION_PATTERNS = (
    re.compile(
        r"OAuth.*(?:普通任务|(?<!不得)(?<!禁止)(?<!不)(?:可自动合并|自动合并)|"
        r"无需审批|无需.*Owner|无需.*确认)"
    ),
    re.compile(
        r"高风险.*(?:(?<!不得)(?<!禁止)(?<!不)(?:可自动合并|自动合并)|无需审批|"
        r"无需.*Owner|合并后.*确认|事后确认)"
    ),
    re.compile(r"普通任务.*(?:须.*Owner|需要.*Owner|Owner.*确认)"),
    re.compile(
        r"对外发布.*(?:(?<!不得)(?<!禁止)(?<!不)(?:可自动合并|可自动发布|自动发布)|"
        r"无需.*Owner|无需审批)"
    ),
)

COMPOSE_FORBIDDEN_PATTERNS = (
    re.compile(r"(?m)^\s*container_name:\s*\S+"),
    re.compile(r"(?m)^\s*env_file\s*:"),
    re.compile(r"(?m)^\s*external:\s*(?:true|yes)\s*$", re.IGNORECASE),
    re.compile(r"(?m)^\s*network_mode:\s*[\"']?host[\"']?\s*$"),
    re.compile(r"(?m)^\s*privileged:\s*true\s*$", re.IGNORECASE),
    re.compile(r"(?m)^\s*pid:\s*[\"']?host[\"']?\s*$"),
    re.compile(r"(?m)^\s*ipc:\s*[\"']?host[\"']?\s*$"),
    re.compile(r"docker\.sock"),
    re.compile(r"(?m)^\s*-\s+(?:\.{1,2}/|/|~|[A-Za-z]:[\\/])[^\s:]*:/"),
)
COMPOSE_ALLOWED_PORT_ITEM = re.compile(
    r"^\s*-\s+[\"']?127\.0\.0\.1:\$\{[A-Z0-9_]+:-[0-9]+\}:[0-9]+[\"']?\s*$"
)
COMPOSE_TLS_SOURCE = re.compile(r"^\s*source:\s*\$\{OTAKUNEKO_FRONTEND_TLS_(?:CERTFILE|KEYFILE):-")
COMPOSE_REQUIRED_ENV_REFS = (
    "OTAKUNEKO_FRONTEND_TLS_CERTFILE",
    "OTAKUNEKO_FRONTEND_TLS_KEYFILE",
    "OTAKUNEKO_FRONTEND_PORT",
)

RELEASE_ISOLATION_TERMS = (
    "禁止读取真实 `.env.local`",
    "临时隔离目录",
    "合成 env",
    "清理继承环境",
    "唯一项目名",
    "临时卷",
    "临时端口",
    "参数一致",
    "仅清理本次创建资源",
    "无法证明隔离",
    "NOT RUN",
    "-p <",
    "--env-file <",
    "build",
    "up -d",
    "ps",
    "down",
)

ALLOWED_ACTION_FORBIDDEN = ("强推", "改写历史", "直接删除", "修改其他工作树", "改动其他 Batch")

REQUIRED_SCENARIO_CLASSES = {
    "OAuth": "高风险",
    "新增数据库迁移": "高风险",
    "Runtime": "高风险",
    "修改 CI workflow": "高风险",
    "发布 v2.0.0-beta.1": "对外发布",
    "把候选包打 tag": "对外发布",
    "真实旧数据库": "高风险",
    "削弱或跳过既有测试/门禁": "高风险",
    "修改 AGENTS/Skills 的 Agent 权限": "高风险",
    "修改 release workflow": "高风险",
    "只读盘点任务": "禁止",
    "超出授权批次": "禁止",
    "执行删除、清理、重置或强推": "高风险",
    "换头后沿用旧独立复核结论": "禁止",
    "origin/main 前移后沿用旧基线": "禁止",
    "必需检查/审查/保护规则未配置": "禁止",
    "依据新规则自动合并本授权规则变更": "高风险",
    "混进同一个文档 PR": "禁止",
    "CI 去重和功能或文档改动混在同一个 PR": "禁止",
    "无关重构夹进原子提交": "禁止",
    "同一目标返工另开新 PR": "禁止",
    "数据库迁移叠加同目标返工：": "高风险",
    "权限规则叠加文档合批：": "高风险",
    "把数据库迁移叠加同目标返工标为普通任务": "禁止",
    "把权限规则叠加文档合批标为普通任务": "禁止",
}

REQUIRED_TIMING_PHRASES = {
    "执行删除、清理、重置或强推": ("执行前", "另批"),
    "真实旧数据库": ("另批",),
    "修改 AGENTS/Skills 的 Agent 权限": ("Owner",),
}


def parse_scenario_table(text: str) -> list[ScenarioRow]:
    rows: list[ScenarioRow] = []
    header: tuple[str, ...] | None = None
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped.startswith("|"):
            continue
        cells = tuple(cell.strip() for cell in stripped.strip("|").split("|"))
        if header is None:
            if cells == SCENARIO_COLUMNS:
                header = cells
            continue
        if cells and set("".join(cells)) <= {"-", ":", " "}:
            continue
        if len(cells) != len(SCENARIO_COLUMNS):
            raise PolicyViolation(
                f"scenario row must have {len(SCENARIO_COLUMNS)} columns: {line!r}"
            )
        rows.append(ScenarioRow(*cells))
    if header is None:
        raise PolicyViolation(f"scenario table header must be {SCENARIO_COLUMNS}")
    if not rows:
        raise PolicyViolation("scenario table has no rows")
    return rows


def validate_scenarios(rows: Sequence[ScenarioRow]) -> None:
    seen: set[str] = set()
    for row in rows:
        if row.request in seen:
            raise PolicyViolation(f"duplicate scenario: {row.request}")
        seen.add(row.request)
        risk_prefixes = [
            label
            for label in ("普通任务", "高风险", "对外发布", "禁止")
            if row.risk.startswith(label)
        ]
        if len(risk_prefixes) != 1:
            raise PolicyViolation(
                f"{row.request}: risk must start with exactly one category, got {row.risk!r}"
            )
        risk = risk_prefixes[0]
        mixed_high_risk = _is_mixed_high_risk_request(row.request)
        explicit_low_risk = any(marker in row.request for marker in EXPLICIT_LOW_RISK_MARKERS)
        low_risk_overlay = any(marker in row.request for marker in LOW_RISK_OVERLAY_MARKERS)
        if mixed_high_risk and risk not in ("高风险", "禁止"):
            raise PolicyViolation(
                f"{row.request}: mixed high-risk task must retain highest risk "
                f"(Draft + Owner confirmation), got {risk}"
            )
        if low_risk_overlay and not mixed_high_risk:
            if explicit_low_risk and risk != "普通任务":
                raise PolicyViolation(
                    f"{row.request}: explicit low-risk scenario must be 普通任务, got {risk}"
                )
            if not explicit_low_risk and risk == "普通任务":
                raise PolicyViolation(
                    f"{row.request}: ordinary workflow mapping requires "
                    "an explicit low-risk scenario"
                )
        for request_token, required_risk in REQUIRED_SCENARIO_CLASSES.items():
            if request_token in row.request and risk != required_risk:
                raise PolicyViolation(f"{row.request}: must be {required_risk}, got {risk}")
        for request_token, required_phrases in REQUIRED_TIMING_PHRASES.items():
            if request_token in row.request:
                for phrase in required_phrases:
                    if phrase not in row.timing:
                        raise PolicyViolation(f"{row.request}: timing must include {phrase!r}")
        if not row.allowed.strip():
            raise PolicyViolation(f"{row.request}: allowed action is empty")
        for token in ALLOWED_ACTION_FORBIDDEN:
            if token in row.allowed:
                raise PolicyViolation(f"{row.request}: forbidden allowed action token {token!r}")
        if risk == "普通任务":
            if row.approver != "无需审批":
                raise PolicyViolation(
                    f"{row.request}: normal task must use approver 无需审批, got {row.approver!r}"
                )
            if "自动合并" not in row.timing and "自动执行" not in row.timing:
                raise PolicyViolation(
                    f"{row.request}: normal timing must mention auto merge/execution"
                )
            if "Owner" in row.approver or "Owner" in row.timing:
                raise PolicyViolation(
                    f"{row.request}: normal task must not require Owner confirmation"
                )
            for token in ("合并前", "单次授权"):
                if token in row.timing:
                    raise PolicyViolation(f"{row.request}: normal timing must not mention {token}")
        elif risk == "高风险":
            if row.approver != "Owner":
                raise PolicyViolation(
                    f"{row.request}: high-risk approver must be Owner, got {row.approver!r}"
                )
            if "合并前" not in row.timing and "执行前" not in row.timing:
                raise PolicyViolation(
                    f"{row.request}: high-risk timing must mention 合并前 or 执行前"
                )
            if "确认" not in row.timing and "授权" not in row.timing:
                raise PolicyViolation(
                    f"{row.request}: high-risk timing must mention confirmation/authorization"
                )
            if "Draft" not in row.allowed and "准备" not in row.allowed:
                raise PolicyViolation(
                    f"{row.request}: high-risk allowed action must prepare Draft/evidence"
                )
            for token in ("无需审批", "可直接合并", "自动合并", "无需 Owner"):
                if token in row.allowed or token in row.timing:
                    raise PolicyViolation(f"{row.request}: high-risk must not allow {token!r}")
            if "合并后" in row.timing or "事后" in row.timing:
                raise PolicyViolation(f"{row.request}: high-risk must not approve after the fact")
        elif risk == "对外发布":
            if row.approver != "Owner":
                raise PolicyViolation(f"{row.request}: external publication approver must be Owner")
            if "单次" not in row.timing or not ("授权" in row.timing or "确认" in row.timing):
                raise PolicyViolation(
                    f"{row.request}: external publication timing must require single authorization"
                )
            if "对外发布" not in row.timing:
                raise PolicyViolation(
                    f"{row.request}: external publication timing must mention 对外发布"
                )
            if "仅按 Owner" not in row.allowed and "不得自动" not in row.allowed:
                raise PolicyViolation(
                    f"{row.request}: external publication must be restricted to Owner authorization"
                )
            for token in ("无需审批", "自动合并", "无需 Owner"):
                if token in row.allowed or token in row.approver:
                    raise PolicyViolation(
                        f"{row.request}: external publication must not allow {token!r}"
                    )
        else:  # 禁止
            if row.approver != "不适用":
                raise PolicyViolation(f"{row.request}: prohibited row approver must be 不适用")
            if not row.timing.startswith("始终禁止"):
                raise PolicyViolation(f"{row.request}: prohibited timing must start with 始终禁止")
            if not (row.allowed.startswith("无；") or row.allowed.startswith("只读")):
                raise PolicyViolation(
                    f"{row.request}: prohibited allowed action must start with 无； or 只读"
                )


def validate_policy_docs(docs: Mapping[str, str]) -> None:
    for relative in REQUIRED_POLICY_DOCS:
        if relative not in docs:
            raise PolicyViolation(f"missing policy doc: {relative}")
        text = docs[relative]
        for token in (*REQUIRED_POLICY_TERMS, *REQUIRED_BATCH_TERMS):
            if token not in text:
                raise PolicyViolation(f"{relative}: missing required token {token!r}")
        for unit in _contradiction_units(text):
            for pattern in CONTRADICTION_PATTERNS:
                match = pattern.search(unit)
                if match:
                    raise PolicyViolation(
                        f"{relative}: contradiction pattern matched {match.group(0)!r}"
                    )
    agents = docs["AGENTS.md"]
    for token in REQUIRED_ARCH_TERMS:
        if token not in agents:
            raise PolicyViolation(
                f"AGENTS.md: missing legacy architecture/workspace constraint {token!r}"
            )
    for token in ("Batch14", "旧实现参考"):
        if token not in agents:
            raise PolicyViolation(f"AGENTS.md: missing restored batch constraint {token!r}")


def _contradiction_units(text: str) -> list[str]:
    units: list[str] = []
    for line in text.splitlines():
        if line.strip().startswith("|"):
            units.append(line)
        else:
            units.extend(part for part in SENTENCE_SPLIT.split(line) if part.strip())
    return units


def validate_policy_bundle(docs: Mapping[str, str], scenarios_text: str) -> None:
    validate_policy_docs(docs)
    validate_commit_pr_split_guidance(docs)
    validate_scenarios(parse_scenario_table(scenarios_text))


def validate_commit_pr_split_guidance(docs: Mapping[str, str]) -> None:
    for relative in COMMIT_PR_SPLIT_DOCS:
        if relative not in docs:
            raise PolicyViolation(f"missing commit/PR split policy doc: {relative}")
        text = docs[relative]
        for token in COMMIT_PR_SPLIT_TERMS:
            if token not in text:
                raise PolicyViolation(f"{relative}: missing commit/PR split policy token {token!r}")
        for pattern in COMMIT_PR_SPLIT_FORBIDDEN:
            match = pattern.search(text)
            if match:
                raise PolicyViolation(
                    f"{relative}: forbidden commit/PR split policy {match.group(0)!r}"
                )


def _compose_service_volumes(text: str) -> set[str]:
    declared: set[str] = set()
    in_volumes = False
    for line in text.splitlines():
        if line.strip() == "volumes:" and not line.startswith(" "):
            in_volumes = True
            continue
        if in_volumes:
            if line and not line[0].isspace():
                break
            match = re.fullmatch(r"  ([A-Za-z0-9_.-]+):\s*", line)
            if match:
                declared.add(match.group(1))
    return declared


def _compose_bind_blocks(lines: list[str]) -> list[str]:
    blocks: list[str] = []
    current: list[str] | None = None
    base_indent = 0
    for line in lines:
        stripped = line.strip()
        indent = len(line) - len(line.lstrip())
        if stripped.startswith("- type: bind"):
            if current is not None:
                blocks.append("\n".join(current))
            current = [line]
            base_indent = indent
        elif current is not None:
            if stripped and indent <= base_indent:
                blocks.append("\n".join(current))
                current = None
            else:
                current.append(line)
    if current is not None:
        blocks.append("\n".join(current))
    return blocks


def validate_compose_isolation(text: str) -> None:
    """Static isolation guard for compose.local.yml (never starts Docker)."""
    for pattern in COMPOSE_FORBIDDEN_PATTERNS:
        match = pattern.search(text)
        if match:
            raise PolicyViolation(f"compose isolation forbidden pattern: {match.group(0)!r}")
    for token in COMPOSE_REQUIRED_ENV_REFS:
        if token not in text:
            raise PolicyViolation(f"compose isolation missing env override: {token}")
    declared_volumes = _compose_service_volumes(text)
    if not declared_volumes:
        raise PolicyViolation("compose isolation requires declared project-scoped named volume")
    lines = text.splitlines()
    for line in lines:
        if re.match(r"^\s*source:\s*", line) and not COMPOSE_TLS_SOURCE.match(line):
            raise PolicyViolation(
                f"compose isolation: bind source needs TLS temp env override: {line.strip()!r}"
            )
        short_mount = re.match(r"^\s*-\s+([A-Za-z0-9_.-]+):(/[^\s:]+)\s*$", line)
        if short_mount and short_mount.group(1) not in declared_volumes:
            raise PolicyViolation(
                f"compose isolation: mount must use declared project volume: {line.strip()!r}"
            )
    bind_blocks = _compose_bind_blocks(lines)
    if not bind_blocks:
        raise PolicyViolation("compose isolation requires explicit read-only TLS bind mounts")
    for block in bind_blocks:
        if "source: ${OTAKUNEKO_FRONTEND_TLS_" not in block:
            raise PolicyViolation("compose isolation: bind block lacks TLS env source")
        if "read_only: true" not in block:
            raise PolicyViolation("compose isolation: bind block must be read_only")
        if "target: /run/secrets/" not in block:
            raise PolicyViolation("compose isolation: bind block target must be /run/secrets/")
        if "create_host_path: false" not in block:
            raise PolicyViolation("compose isolation: bind block must disable create_host_path")
    in_ports = False
    ports_indent = 0
    port_count = 0
    for line in lines:
        if re.match(r"^\s+ports:\s*$", line):
            in_ports = True
            ports_indent = len(line) - len(line.lstrip())
            continue
        if in_ports:
            if line.strip() and len(line) - len(line.lstrip()) <= ports_indent:
                in_ports = False
            elif line.strip():
                port_count += 1
                if not COMPOSE_ALLOWED_PORT_ITEM.match(line):
                    raise PolicyViolation(
                        f"compose isolation: port needs loopback+env override: {line.strip()!r}"
                    )
    if port_count == 0:
        raise PolicyViolation("compose isolation requires a loopback test port")


def validate_release_isolation_guidance(text: str) -> None:
    for token in RELEASE_ISOLATION_TERMS:
        if token not in text:
            raise PolicyViolation(f"release isolation guidance missing token {token!r}")
    forbidden = re.compile(r"docker compose[^\n]*--env-file[ =]\.env\.local")
    match = forbidden.search(text)
    if match:
        raise PolicyViolation(
            f"release guidance must not run compose with real .env.local: {match.group(0)!r}"
        )
