"""Static validation helpers for engineering governance policy docs.

Static checks only: they validate natural-language policy text and scenario
tables; they do not execute autonomous merges, releases or destructive actions.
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

REQUIRED_POLICY_TOKENS = (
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
)

REQUIRED_BATCH_TOKENS = (
    "功能、契约（合同）、安全测试及架构依赖审查",
    "docs/reports/",
    "不自动进入下一 Batch",
    "Batch11–13",
    "backend-work-package-rules.md",
    "PASS/FAIL/NOT RUN",
)

REQUIRED_ARCH_TOKENS = (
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

SENTENCE_SPLIT = re.compile(r"[。；;\n|]")

CONTRADICTION_PATTERNS = (
    re.compile(r"OAuth.*(?:普通任务|可自动合并|自动合并|无需审批|无需.*Owner|无需.*确认)"),
    re.compile(r"高风险.*(?:可自动合并|自动合并|无需审批|无需.*Owner|合并后.*确认|事后确认)"),
    re.compile(r"普通任务.*(?:须.*Owner|需要.*Owner|Owner.*确认)"),
    re.compile(r"对外发布.*(?:可自动合并|无需.*Owner|无需审批|可自动发布|自动发布(?!前|不))"),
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
        for token in (*REQUIRED_POLICY_TOKENS, *REQUIRED_BATCH_TOKENS):
            if token not in text:
                raise PolicyViolation(f"{relative}: missing required token {token!r}")
        for segment in SENTENCE_SPLIT.split(text):
            for pattern in CONTRADICTION_PATTERNS:
                match = pattern.search(segment)
                if match:
                    raise PolicyViolation(
                        f"{relative}: contradiction pattern matched {match.group(0)!r}"
                    )
    agents = docs["AGENTS.md"]
    for token in REQUIRED_ARCH_TOKENS:
        if token not in agents:
            raise PolicyViolation(
                f"AGENTS.md: missing legacy architecture/workspace constraint {token!r}"
            )
    for token in ("Batch14", "旧实现参考"):
        if token not in agents:
            raise PolicyViolation(f"AGENTS.md: missing restored batch constraint {token!r}")


def validate_policy_bundle(docs: Mapping[str, str], scenarios_text: str) -> None:
    validate_policy_docs(docs)
    validate_scenarios(parse_scenario_table(scenarios_text))
