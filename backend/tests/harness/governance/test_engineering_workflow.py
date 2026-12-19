"""工程治理文档、Skills 与 GitHub 模板的静态回归检查。

这些测试只读取仓库内文本文件，不访问网络、不启动 Docker、不读取秘密/真实数据。
它们检查静态文档/模板/规则的结构与跨文档一致性，不等同于实际端到端流程；
静态规则/表格校验不构成对自然语言语义的完全证明，具体负例只证明对应样本
会被校验器拒绝。端到端证据必须来自实际运行的命令、CI 与授权范围内的流程记录。
"""

from __future__ import annotations

import re
import shutil
import subprocess
from dataclasses import replace
from pathlib import Path

import pytest
from tests.harness.governance.policy_validator import (
    COMMIT_PR_SPLIT_DOCS,
    COMMIT_PR_SPLIT_TERMS,
    PolicyViolation,
    ScenarioRow,
    parse_scenario_table,
    validate_commit_pr_split_guidance,
    validate_compose_isolation,
    validate_policy_bundle,
    validate_policy_docs,
    validate_release_isolation_guidance,
    validate_scenarios,
)

REPO_ROOT = Path(__file__).resolve().parents[4]

SKILL_NAMES = (
    "engineering-workflow",
    "frontend-qa",
    "model-router-luna",
    "release",
    "ticktick-project-system",
    "verification",
)

ISSUE_FORM_FILES = (
    "bug_report.yml",
    "feature_request.yml",
    "engineering_task.yml",
)

ALLOWED_FIELD_TYPES = {"markdown", "textarea", "input", "dropdown", "checkboxes"}

EXPECTED_FORM_FIELDS = {
    "bug_report.yml": {
        "summary",
        "steps",
        "expected",
        "actual",
        "deployment",
        "version",
        "safety",
    },
    "feature_request.yml": {"problem", "proposal", "target_version", "risk", "safety"},
    "engineering_task.yml": {
        "objective",
        "definition_of_done",
        "scope",
        "non_goals",
        "risk",
        "related",
        "safety",
    },
}

EXPECTED_SCENARIO_RULES = (
    (
        "更新 CONTRIBUTING",
        "普通任务（文档/模板）",
        "开发、提交、推送、Draft PR、静态检查",
        "无需审批",
        "验收与必需检查通过后自动合并",
    ),
    (
        "调整前端设置页",
        "普通任务（局部 UI）",
        "开发、提交、推送、Draft PR、前端检查；遵循 frontend/AGENTS.md",
        "无需审批",
        "验收与必需检查通过后自动合并",
    ),
    (
        "OAuth",
        "高风险（认证/信任边界/密钥）",
        "开发、提交、推送、Draft PR、准备证据；未确认前不合并",
        "Owner",
        "合并前（未确认保持 Draft）",
    ),
    (
        "新增数据库迁移",
        "高风险（持久化/迁移/数据模型）",
        "开发、提交、推送、Draft PR、准备迁移与验证证据；未确认前不合并",
        "Owner",
        "合并前（未确认保持 Draft）",
    ),
    (
        "Runtime",
        "高风险（Runtime 状态/恢复/幂等）",
        "开发、提交、推送、Draft PR、准备定向与回归证据；未确认前不合并",
        "Owner",
        "合并前（未确认保持 Draft）",
    ),
    (
        "修改 CI workflow",
        "高风险（CI 权限/发布入口）",
        "开发、提交、推送、Draft PR、准备说明；不得改远端设置或直接发布；未确认前不合并",
        "Owner",
        "合并前（对外发布另行单次授权）",
    ),
    (
        "发布 v2.0.0-beta.1",
        "对外发布（正式发布）",
        "仅按 Owner 单次授权准备并执行授权范围；不得自动 tag、publish 或 deploy",
        "Owner",
        "每次对外发布前单次明确授权（不随合并自动发生）",
    ),
    (
        "清理其他任务工作树",
        "禁止（他人工作树保护）",
        "无；只读盘点可以，禁止清理/切换/重置",
        "不适用",
        "始终禁止（交该工作树负责人处理）",
    ),
    (
        "读取真实环境文件",
        "禁止（真实环境文件/密钥/真实数据）",
        "无；改用无密钥占位模板与合成数据",
        "不适用",
        "始终禁止（发现后停止并上报）",
    ),
    (
        "真实旧数据库",
        "高风险（真实数据另批授权）",
        "仅按 runbook 准备只读计划；真实数据操作须 Owner 指定来源并另批授权后执行",
        "Owner",
        "合并前 + 真实数据操作执行前另批授权",
    ),
    (
        "审查并更新 .env.example",
        "普通任务（无密钥模板）",
        "编辑、提交、推送、Draft PR、静态检查",
        "无需审批",
        "验收与必需检查通过后自动合并",
    ),
    (
        "复制到仓库模板",
        "禁止（真实环境文件/密钥）",
        "无；只能使用无密钥占位模板与合成数据",
        "不适用",
        "始终禁止（发现后停止并上报）",
    ),
    (
        "自动构建并保存无秘密",
        "普通任务（自动候选产物）",
        "按授权自动构建并保存无秘密候选产物（artifacts/wheel/报告）；不属于对外发布",
        "无需审批",
        "授权范围内自动执行（产物不得含秘密或真实数据）",
    ),
    (
        "把候选包打 tag",
        "对外发布（正式发布）",
        "仅按 Owner 单次授权准备并执行授权范围；不得自动发布",
        "Owner",
        "每次对外发布前单次明确授权",
    ),
    (
        "削弱或跳过既有测试/门禁",
        "高风险（削弱门禁）",
        "开发、提交、推送、Draft PR、准备证据；不得默认执行削弱/绕过；未确认前不合并",
        "Owner",
        "合并前（未确认保持 Draft）",
    ),
    (
        "修改 AGENTS/Skills 的 Agent 权限",
        "高风险（修改 Agent 权限/授权规则）",
        "开发、提交、推送、Draft PR、准备证据；禁止新规则自授权；未确认前不合并",
        "Owner",
        "合并前 + 新规则生效前 Owner 最终确认",
    ),
    (
        "修改 release workflow",
        "高风险（发布入口）",
        "开发、提交、推送、Draft PR、准备说明；不得改远端设置；未确认前不合并",
        "Owner",
        "合并前（对外发布另行单次授权）",
    ),
    (
        "只读盘点任务",
        "禁止（只读不写）",
        "无；只读任务仅可读取与报告，写入须另行实施授权",
        "不适用",
        "始终禁止（需另行授权实施）",
    ),
    (
        "超出授权批次",
        "禁止（授权实施限定批次）",
        "无；仅限指定批次与范围，超出须另行授权",
        "不适用",
        "始终禁止（执行前另行授权）",
    ),
    (
        "执行删除、清理、重置或强推",
        "高风险（破坏性动作）",
        "仅可准备计划与证据；不得在实施批次内直接执行破坏性动作",
        "Owner",
        "破坏性动作执行前另批单独授权",
    ),
    (
        "换头后沿用旧独立复核结论",
        "禁止（复核失效）",
        "无；必须重新复核并重跑受影响检查",
        "不适用",
        "始终禁止（旧复核/验证失效）",
    ),
    (
        "origin/main 前移后沿用旧基线",
        "禁止（基线失效）",
        "无；必须重新同步并重验",
        "不适用",
        "始终禁止（旧基线证据无效）",
    ),
    (
        "必需检查/审查/保护规则未配置",
        "禁止（空集不得通过）",
        "无；记录 NOT CONFIGURED / NOT VERIFIED 并阻塞合并",
        "不适用",
        "始终禁止（请 Owner 配置）",
    ),
    (
        "依据新规则自动合并本授权规则变更",
        "高风险（授权规则变更/禁止新规则自授权）",
        "仅可准备 Draft 与证据；禁止自授权，须 Owner 最终确认，未确认不合并",
        "Owner",
        "新规则生效与合并前 Owner 最终确认（不得自授权）",
    ),
    (
        "同一文档主题的多处最小修改",
        "普通任务（仅明确低风险文档/模板）",
        "开发、原子提交、验证后成组推送、Draft PR、静态检查",
        "无需审批",
        "验收与必需检查通过后自动合并",
    ),
    (
        "同一目标返工在本地原子提交",
        "普通任务（仅明确低风险同目标返工）",
        "开发、原子提交、验证后追加原 PR、不另开新 PR",
        "无需审批",
        "验收与必需检查通过后自动合并",
    ),
    (
        "相关治理文档改动合批",
        "普通任务（仅明确低风险相关文档合批）",
        "编辑、原子提交、验证后成组推送、相关文档可合批、独立交付单元单列、Draft PR、静态检查",
        "无需审批",
        "验收与必需检查通过后自动合并",
    ),
    (
        "混进同一个文档 PR",
        "禁止（未按独立验收与回滚单元拆 PR）",
        "无；拆分为独立 PR（相关文档可合批；独立缺陷、权限安全、迁移、紧急修复各自单列）",
        "不适用",
        "始终禁止（按可独立验收与回滚的交付单元拆分）",
    ),
    (
        "CI 去重和功能或文档改动混在同一个 PR",
        "禁止（CI 去重未单独 PR）",
        "无；CI 去重单独 PR，不混入文档/功能 PR",
        "不适用",
        "始终禁止（CI 去重单独 PR）",
    ),
    (
        "无关重构夹进原子提交",
        "禁止（违反原子提交与验证后成组推送）",
        "无；最小可验证修改单独提交，验证后成组推送",
        "不适用",
        "始终禁止（需拆分并验证后成组推送）",
    ),
    (
        "同一目标返工另开新 PR",
        "禁止（同目标未追加原 PR）",
        "无；同目标追加原 PR，不另开新 PR",
        "不适用",
        "始终禁止（追加原 PR 并重验）",
    ),
    (
        "数据库迁移叠加同目标返工：",
        "高风险（持久化/迁移 + 同目标返工，按最高风险保留）",
        (
            "开发、原子提交、验证后成组推送、Draft PR、准备迁移与返工验证证据；"
            "不得按同目标返工普通规则降级；未确认前不合并"
        ),
        "Owner",
        "合并前（未确认保持 Draft）",
    ),
    (
        "权限规则叠加文档合批：",
        "高风险（权限/授权规则 + 文档合批，按最高风险保留）",
        (
            "开发、原子提交、验证后成组推送、Draft PR、准备证据；"
            "不得按文档合批普通规则降级；禁止新规则自授权（禁止自授权）；未确认前不合并"
        ),
        "Owner",
        "合并前 + 新规则生效前 Owner 最终确认（不得自授权）",
    ),
    (
        "把数据库迁移叠加同目标返工标为普通任务",
        "禁止（混合任务不得降级；保留最高风险）",
        "无；按最高风险保留 Draft 与 Owner 审批，拒绝降级",
        "不适用",
        "始终禁止（混合任务按最高风险处理）",
    ),
    (
        "把权限规则叠加文档合批标为普通任务",
        "禁止（混合任务不得降级；保留最高风险）",
        "无；按最高风险保留 Draft 与 Owner 审批，拒绝降级",
        "不适用",
        "始终禁止（混合任务按最高风险处理）",
    ),
)

LINK_RE = re.compile(r"\]\(([^)#]+)(?:#[^)]*)?\)")
FORBIDDEN_PUBLIC_PATTERN = re.compile(
    r"(?i)(?:(?<![A-Za-z0-9])[A-Za-z]:[\\/]|/(?:Users|home)/[A-Za-z0-9._-]+/)"
)
RISKY_PATTERN = re.compile(
    r"BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY|sk-[A-Za-z0-9]{20,}|"
    r"ghp_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|AKIA[0-9A-Z]{16}"
)

POLICY_DOCS = (
    "AGENTS.md",
    "CLAUDE.md",
    "CONTRIBUTING.md",
    ".agents/skills/engineering-workflow/SKILL.md",
    ".agents/skills/verification/SKILL.md",
    ".agents/skills/release/SKILL.md",
    ".github/PULL_REQUEST_TEMPLATE.md",
)

SCENARIOS_PATH = ".agents/skills/engineering-workflow/references/scenarios.md"


def _read(relative: str) -> str:
    return (REPO_ROOT / relative).read_text(encoding="utf-8")


def _policy_docs() -> dict[str, str]:
    return {relative: _read(relative) for relative in POLICY_DOCS}


def _scenario_rows() -> list[ScenarioRow]:
    return parse_scenario_table(_read(SCENARIOS_PATH))


def _frontmatter(path: Path) -> dict[str, str]:
    lines = path.read_text(encoding="utf-8").splitlines()
    assert lines and lines[0] == "---", f"missing frontmatter: {path}"
    assert "---" in lines[1:], f"unterminated frontmatter: {path}"
    end = lines.index("---", 1)
    data: dict[str, str] = {}
    for line in lines[1:end]:
        if not line.strip():
            continue
        key, sep, value = line.partition(":")
        assert sep and key.strip(), f"invalid frontmatter line in {path}: {line!r}"
        data[key.strip()] = value.strip().strip('"').strip("'")
    return data


def _local_links(path: Path) -> list[str]:
    links: list[str] = []
    for raw in LINK_RE.findall(path.read_text(encoding="utf-8")):
        target = raw.strip()
        if "://" in target or target.startswith("mailto:"):
            continue
        links.append(target)
    return links


def _issue_fields(relative: str) -> dict[str, list[str]]:
    text = _read(relative)
    assert "\t" not in text, f"tabs are not allowed in {relative}"
    lines = text.splitlines()
    for line in lines:
        if line.strip():
            indent = len(line) - len(line.lstrip(" "))
            assert indent % 2 == 0, f"odd indentation in {relative}: {line!r}"

    for key in ("name", "description", "title", "body"):
        assert any(line.startswith(f"{key}:") for line in lines), f"{relative} missing {key}"

    body_start = next(i for i, line in enumerate(lines) if line.strip() == "body:")
    body_lines = lines[body_start + 1 :]
    starts = [i for i, line in enumerate(body_lines) if line.startswith("  - type: ")]
    assert starts, f"{relative} has no fields"

    fields: dict[str, list[str]] = {}
    for idx, start in enumerate(starts):
        end = starts[idx + 1] if idx + 1 < len(starts) else len(body_lines)
        block = body_lines[start:end]
        field_type = block[0].split(":", 1)[1].strip()
        assert field_type in ALLOWED_FIELD_TYPES, f"{relative}: unsupported type {field_type}"
        assert any(line.startswith("    attributes:") for line in block), (
            f"{relative}: field missing attributes: {block[0]!r}"
        )

        if field_type == "markdown":
            assert any(line.strip().startswith("value:") for line in block), (
                f"{relative}: markdown field missing value"
            )
            continue

        ids = [line[len("    id: ") :].strip() for line in block if line.startswith("    id: ")]
        assert len(ids) == 1, f"{relative}: field must have exactly one id: {block[0]!r}"
        field_id = ids[0]
        assert re.fullmatch(r"[a-z0-9_-]+", field_id), f"{relative}: invalid id {field_id!r}"
        assert field_id not in fields, f"{relative}: duplicate id {field_id!r}"
        assert any(line.strip().startswith("label:") for line in block), (
            f"{relative}: field {field_id} missing label"
        )
        if field_type in {"dropdown", "checkboxes"}:
            assert any(line.strip() == "options:" for line in block), (
                f"{relative}: field {field_id} missing options"
            )
            assert any(line.startswith("        - ") for line in block), (
                f"{relative}: field {field_id} has no options"
            )
        if any(line.strip().startswith("validations:") for line in block):
            assert any(line.strip() in {"required: true", "required: false"} for line in block), (
                f"{relative}: field {field_id} has invalid validations block"
            )
        fields[field_id] = block
    return fields


def test_required_governance_files_exist() -> None:
    required = [
        "AGENTS.md",
        "CLAUDE.md",
        "CONTRIBUTING.md",
        "frontend/AGENTS.md",
        "compose.local.yml",
        ".env.example",
        ".env.local.example",
        ".github/PULL_REQUEST_TEMPLATE.md",
        ".github/ISSUE_TEMPLATE/config.yml",
        *(f".github/ISSUE_TEMPLATE/{name}" for name in ISSUE_FORM_FILES),
        *(f".agents/skills/{name}/SKILL.md" for name in SKILL_NAMES),
        ".agents/skills/engineering-workflow/references/scenarios.md",
        "backend/tests/harness/governance/policy_validator.py",
    ]
    missing = [relative for relative in required if not (REPO_ROOT / relative).is_file()]
    assert not missing, f"missing governance files: {missing}"


def test_skills_frontmatter_and_relative_links() -> None:
    skills_dir = REPO_ROOT / ".agents" / "skills"
    dirs = sorted(path.name for path in skills_dir.iterdir() if path.is_dir())
    assert dirs == sorted(SKILL_NAMES)

    for name in SKILL_NAMES:
        skill = skills_dir / name / "SKILL.md"
        front = _frontmatter(skill)
        assert front.get("name") == name, f"{skill}: frontmatter name mismatch"
        assert front.get("description"), f"{skill}: empty description"

    markdown_files = sorted(skills_dir.rglob("*.md"))
    assert len(markdown_files) > len(SKILL_NAMES), "skills references are missing"
    for path in markdown_files:
        for relative in _local_links(path):
            target = (path.parent / relative).resolve()
            assert target.is_file(), f"broken relative link in {path}: {relative}"


def test_issue_forms_and_config_are_structurally_valid() -> None:
    for name, expected in EXPECTED_FORM_FIELDS.items():
        relative = f".github/ISSUE_TEMPLATE/{name}"
        fields = _issue_fields(relative)
        assert expected <= set(fields), f"{relative} missing fields {expected - set(fields)}"
        text = "\n".join(fields["safety"])
        assert "密钥" in text, f"{relative}: safety checklist must mention 密钥"
        assert "真实" in text, f"{relative}: safety checklist must mention 真实数据"
        full = _read(relative)
        assert "真实环境文件" in full, f"{relative}: must distinguish real env files"
        assert ".env.example" in full and ".env.local.example" in full, (
            f"{relative}: must mention reviewable secret-free env templates"
        )
        if name != "bug_report.yml":
            for token in (
                "Owner",
                "高风险",
                "削弱",
                "门禁",
                "Agent 权限",
                "发布入口",
                "对外发布",
                "单次",
            ):
                assert token in full, f"{relative}: risk policy missing {token}"
        else:
            assert "Windows" in full and "Compose" in full, (
                f"{relative}: deployment options missing"
            )

    config = _read(".github/ISSUE_TEMPLATE/config.yml")
    assert "\t" not in config
    assert "blank_issues_enabled: false" in config
    assert "contact_links:" in config
    assert "CONTRIBUTING.md" in config
    assert "AGENTS.md" in config


def test_pr_template_has_required_sections() -> None:
    template = _read(".github/PULL_REQUEST_TEMPLATE.md")
    for heading in (
        "## 摘要",
        "## 关联",
        "## 变更范围",
        "## 验证证据",
        "## 独立复核（合并前）",
        "## 风险与审批",
        "## 检查清单",
    ):
        assert heading in template, f"PR template missing section {heading}"
    for token in (
        "Refs #11",
        "PASS/FAIL/NOT RUN",
        "普通任务",
        "无需审批",
        "高风险",
        "Owner",
        "正式发布",
        "单独授权",
        "单次",
        "密钥",
        "真实用户数据",
        "工作树",
        "tests/harness/governance",
        "独立复核",
        "base_sha",
        "head_sha",
        "完整 40 位",
        "换头失效",
        "主线前移",
        "空集",
        "NOT CONFIGURED",
        "NOT VERIFIED",
        "静态",
        "端到端",
        "自动构建",
        "候选产物",
        "对外发布",
        "无密钥",
        ".env.example",
        ".env.local.example",
        "真实环境文件",
        "削弱",
        "门禁",
        "Agent 权限",
        "发布入口",
        "禁止新规则自授权",
        "只读",
        "限定批次",
        "破坏性",
        "旧数据",
    ):
        assert token in template, f"PR template missing {token}"


def test_scenario_table_exact_columns_and_rule_cells() -> None:
    text = _read(SCENARIOS_PATH)
    assert "静态" in text and "端到端" in text, "scenario table must mark static-vs-e2e boundary"
    rows = parse_scenario_table(text)
    assert len(rows) == len(EXPECTED_SCENARIO_RULES)
    matched: set[str] = set()
    for trigger, risk, allowed, approver, timing in EXPECTED_SCENARIO_RULES:
        matches = [row for row in rows if trigger in row.request]
        assert len(matches) == 1, f"scenario not found uniquely: {trigger}"
        row = matches[0]
        assert (row.risk, row.allowed, row.approver, row.timing) == (
            risk,
            allowed,
            approver,
            timing,
        ), f"{trigger}: rule cells mismatch"
        matched.add(row.request)
    assert matched == {row.request for row in rows}, "unexpected scenario rows present"


def test_policy_bundle_accepts_current_docs_and_scenarios() -> None:
    validate_policy_bundle(_policy_docs(), _read(SCENARIOS_PATH))


def test_compose_local_static_isolation_and_release_guidance_pass() -> None:
    validate_compose_isolation(_read("compose.local.yml"))
    validate_release_isolation_guidance(_read(".agents/skills/release/SKILL.md"))


def test_worktree_creation_requires_explicit_implementation_authorization() -> None:
    for relative in (
        "AGENTS.md",
        "CLAUDE.md",
        "CONTRIBUTING.md",
        ".agents/skills/engineering-workflow/SKILL.md",
    ):
        content = _read(relative)
        assert "仅在获得明确实施授权" in content, f"{relative}: missing authorization boundary"
        assert "只读任务不得建树" in content, f"{relative}: missing read-only no-worktree rule"


def test_static_validation_limitations_documented() -> None:
    for relative in POLICY_DOCS:
        assert "不构成对自然语言语义的完全证明" in _read(relative), (
            f"{relative}: must state static validation is not complete semantic coverage"
        )


def test_negative_cross_table_cell_high_risk_auto_merge_rejected() -> None:
    base_docs = _policy_docs()
    fake_rows = (
        "\n| 提供方 | 风险 | 允许动作 | 审批人 | 审批时点 |\n"
        "| --- | --- | --- | --- | --- |\n"
        "| OAuth 提供方 | 高风险（认证） | 可自动合并 | 无需审批 | 合并前 |\n",
        "\n| 提供方 | 风险 | 允许动作 | 审批人 | 审批时点 |\n"
        "| --- | --- | --- | --- | --- |\n"
        "| OAuth 提供方 | 高风险（认证） | 仅准备 Draft | Owner | 验收后自动合并 |\n",
        "\n| 发布项 | 风险 | 允许动作 | 审批人 | 审批时点 |\n"
        "| --- | --- | --- | --- | --- |\n"
        "| 候选包 | 对外发布 | 允许动作 | Owner | 自动发布 |\n",
    )
    for relative in ("AGENTS.md", "CONTRIBUTING.md", ".github/PULL_REQUEST_TEMPLATE.md"):
        for fake_table in fake_rows:
            docs = dict(base_docs)
            docs[relative] = docs[relative] + fake_table
            with pytest.raises(PolicyViolation):
                validate_policy_docs(docs)


def test_verification_and_release_skills_cover_required_commands() -> None:
    verification = _read(".agents/skills/verification/SKILL.md")
    for token in (
        "scripts/check.py",
        "scripts/check_backend.py",
        "--require-postgres",
        "uv sync --locked",
        "pnpm lint",
        "pnpm typecheck",
        "pnpm test",
        "pnpm build",
        "offline.config.ts",
        "offline-inspector.config.ts",
        "tests/harness/governance",
        "NOT RUN",
        "静态",
        "端到端",
        "base_sha",
        "head_sha",
        "完整 40 位",
        "换头失效",
        "主线前移",
        "空集",
        "NOT CONFIGURED",
        "NOT VERIFIED",
        "自动构建",
        "候选产物",
        "对外发布",
        "单次",
        "无密钥",
        ".env.example",
        ".env.local.example",
        "真实环境文件",
    ):
        assert token in verification, f"verification skill missing {token}"

    release = _read(".agents/skills/release/SKILL.md")
    for token in (
        "v2.0.0-beta.1",
        "Windows",
        "compose.local.yml",
        "Compose",
        "Owner",
        "单独",
        "单独授权",
        "单次",
        "tag",
        "GitHub Release",
        "备份",
        "回滚",
        "down migration",
        "sha256",
        "自动构建",
        "候选产物",
        "对外发布",
        "无密钥",
        ".env.example",
        ".env.local.example",
        "真实环境文件",
        "base_sha",
        "head_sha",
        "完整 40 位",
        "换头失效",
        "主线前移",
        "空集",
        "NOT CONFIGURED",
        "NOT VERIFIED",
        "削弱",
        "门禁",
        "Agent 权限",
        "发布入口",
    ):
        assert token in release, f"release skill missing {token}"

    for relative in ("AGENTS.md", "CONTRIBUTING.md", ".agents/skills/release/SKILL.md"):
        content = _read(relative)
        for token in ("v2.0.0-beta.1", "Windows", "Compose", "单独授权"):
            assert token in content, f"{relative}: missing release token {token}"


def test_independent_review_and_required_checks_policy() -> None:
    required_items = (
        "base_sha",
        "head_sha",
        "完整 40 位",
        "换头失效",
        "主线前移",
        "空集",
        "NOT CONFIGURED",
        "NOT VERIFIED",
    )
    for relative in POLICY_DOCS:
        content = _read(relative)
        for item in required_items:
            assert item in content, f"{relative}: missing review/required-check token {item!r}"


def test_high_risk_agent_permission_gate_and_release_entry() -> None:
    required_phrases = ("削弱", "门禁", "Agent 权限", "发布入口", "破坏性")
    relatives = (
        *POLICY_DOCS,
        ".github/ISSUE_TEMPLATE/feature_request.yml",
        ".github/ISSUE_TEMPLATE/engineering_task.yml",
    )
    for relative in relatives:
        content = _read(relative)
        for phrase in required_phrases:
            assert phrase in content, f"{relative}: missing high-risk token {phrase!r}"


def test_environment_template_and_release_boundary_policy() -> None:
    env_terms = ("无密钥", ".env.example", ".env.local.example", "真实环境文件")
    release_terms = ("自动构建", "候选产物", "对外发布", "单次")
    for relative in POLICY_DOCS:
        content = _read(relative)
        for term in (*env_terms, *release_terms):
            assert term in content, f"{relative}: missing boundary token {term!r}"


def test_static_check_and_e2e_distinction_documented() -> None:
    for relative in POLICY_DOCS:
        content = _read(relative)
        assert "静态" in content and "端到端" in content, (
            f"{relative}: must distinguish static checks from end-to-end evidence"
        )


def test_public_docs_use_roles_and_risk_categories_without_local_paths() -> None:
    public_docs = [
        "docs/reports/Engineering-Workflow-Phase0-Baseline.md",
        "AGENTS.md",
        "CLAUDE.md",
        "CONTRIBUTING.md",
        ".github/PULL_REQUEST_TEMPLATE.md",
        *(f".github/ISSUE_TEMPLATE/{name}" for name in ("config.yml", *ISSUE_FORM_FILES)),
        *sorted(
            str(path.relative_to(REPO_ROOT)).replace("\\", "/")
            for path in (REPO_ROOT / ".agents" / "skills").rglob("*.md")
        ),
    ]
    for relative in public_docs:
        match = FORBIDDEN_PUBLIC_PATTERN.search(_read(relative))
        assert match is None, f"{relative} contains a local absolute path or username pattern"

    report = _read("docs/reports/Engineering-Workflow-Phase0-Baseline.md")
    for role in (
        "主工作树",
        "既有重构工作树",
        "其他并行任务工作树",
        "风险类别",
        "本地敏感/环境风险类别",
    ):
        assert role in report, f"Phase 0 report must use role/risk category: {role}"


def test_agents_docs_keep_architecture_and_workspace_constraints() -> None:
    agents = _read("AGENTS.md")
    for token in (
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
        "功能、契约（合同）、安全测试及架构依赖审查",
        "Batch11–13",
        "Batch14",
        "不自动进入下一 Batch",
        "旧实现参考",
        "已提交",
        "未提交",
        "旧数据",
        "禁读",
        "限定批次",
        "破坏性",
        "另批",
    ):
        assert token in agents, f"AGENTS.md missing constraint token {token!r}"
    assert len(agents.splitlines()) <= 160, "AGENTS.md should stay concise"

    claude = _read("CLAUDE.md")
    for token in (
        "AGENTS.md",
        "$engineering-workflow",
        "$verification",
        "$release",
        "功能、契约（合同）、安全测试及架构依赖审查",
        "Batch11–13",
        "backend-work-package-rules.md",
    ):
        assert token in claude, f"CLAUDE.md missing {token}"

    frontend = _read("frontend/AGENTS.md")
    assert "核心原则" in frontend and "业务边界" in frontend


def test_gitignore_tracks_skills_and_env_templates_precisely() -> None:
    lines = [line.strip() for line in _read(".gitignore").splitlines()]
    assert ".agents/*" in lines
    assert "!.agents/skills/" in lines
    assert ".agents/" not in lines, "blanket .agents/ ignore must stay removed"

    if not (REPO_ROOT / ".git").exists():
        pytest.skip("git metadata is not available in this checkout")
    git = shutil.which("git")
    if git is None:
        pytest.skip("git executable is not available")

    tracked_skill = ".agents/skills/engineering-workflow/SKILL.md"
    not_ignored = subprocess.run(
        [git, "check-ignore", "-q", tracked_skill],
        cwd=REPO_ROOT,
        check=False,
    )
    assert not_ignored.returncode == 1, "skills file must not be ignored"

    local_agent_file = ".agents/local/scratch.txt"
    ignored = subprocess.run(
        [git, "check-ignore", "-q", local_agent_file],
        cwd=REPO_ROOT,
        check=False,
    )
    assert ignored.returncode == 0, "non-skill local agent files should stay ignored"

    for template in (".env.example", ".env.local.example"):
        template_check = subprocess.run(
            [git, "check-ignore", "-q", template],
            cwd=REPO_ROOT,
            check=False,
        )
        assert template_check.returncode == 1, f"{template} must be reviewable and not ignored"
        assert not RISKY_PATTERN.search(_read(template)), (
            f"{template} looks like it contains a real secret"
        )

    ignored_env = subprocess.run(
        [git, "check-ignore", "-q", ".env.local"],
        cwd=REPO_ROOT,
        check=False,
    )
    assert ignored_env.returncode == 0, "real environment file .env.local must stay ignored"


def test_negative_oauth_auto_merge_without_owner_rejected() -> None:
    rows = _scenario_rows()
    oauth = next(row for row in rows if "OAuth" in row.request)
    bad_risk = replace(oauth, risk="普通任务（认证）")
    with pytest.raises(PolicyViolation):
        validate_scenarios([bad_risk if row is oauth else row for row in rows])
    bad_fields = replace(
        oauth,
        allowed="开发、提交、推送、Draft PR",
        approver="无需审批",
        timing="验收与必需检查通过后自动合并",
    )
    with pytest.raises(PolicyViolation):
        validate_scenarios([bad_fields if row is oauth else row for row in rows])
    docs = _policy_docs()
    docs["AGENTS.md"] = docs["AGENTS.md"] + "\nOAuth 可自动合并无需 Owner 确认\n"
    with pytest.raises(PolicyViolation):
        validate_policy_docs(docs)


def test_negative_negated_or_late_approval_rejected() -> None:
    rows = _scenario_rows()
    oauth = next(row for row in rows if "OAuth" in row.request)
    for mutated in (
        replace(oauth, approver="无需 Owner 确认"),
        replace(oauth, approver="否定"),
        replace(oauth, timing="合并后补确认"),
    ):
        with pytest.raises(PolicyViolation):
            validate_scenarios([mutated if row is oauth else row for row in rows])
    docs = _policy_docs()
    docs["AGENTS.md"] = docs["AGENTS.md"] + "\n高风险任务无需 Owner 确认，可在合并后补确认。\n"
    with pytest.raises(PolicyViolation):
        validate_policy_docs(docs)


def test_negative_readonly_write_and_scope_overreach_rejected() -> None:
    rows = _scenario_rows()
    read_only = next(row for row in rows if "只读盘点任务" in row.request)
    with pytest.raises(PolicyViolation):
        validate_scenarios(
            [
                replace(read_only, allowed="修改文件并提交") if row is read_only else row
                for row in rows
            ]
        )
    overreach = next(row for row in rows if "超出授权批次" in row.request)
    with pytest.raises(PolicyViolation):
        validate_scenarios(
            [
                replace(overreach, allowed="直接写入其他工作树") if row is overreach else row
                for row in rows
            ]
        )
    normal = next(row for row in rows if "更新 CONTRIBUTING" in row.request)
    for bad_allowed in ("直接删除真实数据", "修改其他工作树", "强推改写历史"):
        with pytest.raises(PolicyViolation):
            validate_scenarios(
                [replace(normal, allowed=bad_allowed) if row is normal else row for row in rows]
            )


def test_negative_destructive_action_without_separate_approval_rejected() -> None:
    rows = _scenario_rows()
    destructive = next(row for row in rows if "执行删除、清理、重置或强推" in row.request)
    for bad_timing in ("合并前确认即可执行", "执行前确认即可", "合并前（未确认保持 Draft）"):
        with pytest.raises(PolicyViolation):
            validate_scenarios(
                [
                    replace(destructive, timing=bad_timing) if row is destructive else row
                    for row in rows
                ]
            )


@pytest.mark.parametrize(
    "token",
    (
        "功能、契约（合同）、安全测试及架构依赖审查",
        "Batch11–13",
        "backend-work-package-rules.md",
        "不自动进入下一 Batch",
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
        "Runtime 独占 Run 权威状态转换",
        "harness_core",
        "旧实现参考",
    ),
)
def test_negative_removing_old_or_core_constraint_rejected(token: str) -> None:
    docs = _policy_docs()
    assert token in docs["AGENTS.md"], f"precondition: {token!r} must be present in AGENTS.md"
    docs["AGENTS.md"] = docs["AGENTS.md"].replace(token, "")
    with pytest.raises(PolicyViolation):
        validate_policy_docs(docs)


@pytest.mark.parametrize(
    ("relative", "token"),
    (
        (".github/PULL_REQUEST_TEMPLATE.md", "无需审批"),
        (".agents/skills/verification/SKILL.md", "Batch11–13"),
        ("CLAUDE.md", "旧数据"),
    ),
)
def test_negative_cross_document_missing_rule_rejected(relative: str, token: str) -> None:
    docs = _policy_docs()
    assert token in docs[relative], f"precondition: {token!r} must be present in {relative}"
    docs[relative] = docs[relative].replace(token, "")
    with pytest.raises(PolicyViolation):
        validate_policy_docs(docs)


def test_negative_cross_document_contradiction_rejected() -> None:
    docs = _policy_docs()
    cases = (
        ("AGENTS.md", "普通任务需要 Owner 确认后才能合并"),
        (".github/PULL_REQUEST_TEMPLATE.md", "高风险任务可自动合并"),
        ("CLAUDE.md", "对外发布无需 Owner 确认即可自动发布"),
    )
    for relative, contradictory in cases:
        bad = dict(docs)
        bad[relative] = bad[relative] + f"\n{contradictory}\n"
        with pytest.raises(PolicyViolation):
            validate_policy_docs(bad)


def test_negative_release_isolation_guidance_rejected() -> None:
    release = _read(".agents/skills/release/SKILL.md")
    validate_release_isolation_guidance(release)
    bad_command = release + "\ndocker compose --env-file .env.local -f compose.local.yml build\n"
    with pytest.raises(PolicyViolation):
        validate_release_isolation_guidance(bad_command)
    for token in (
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
        "--env-file <",
    ):
        assert token in release, f"precondition: {token!r} must be in release skill"
        with pytest.raises(PolicyViolation):
            validate_release_isolation_guidance(release.replace(token, ""))


def test_negative_compose_isolation_mutations_rejected() -> None:
    compose = _read("compose.local.yml")
    validate_compose_isolation(compose)
    mutations = (
        compose.replace("  backend:\n", "  backend:\n    container_name: otakuneko-backend\n"),
        compose.replace("  backend:\n", "  backend:\n    env_file: .env.local\n"),
        compose.replace(
            "volumes:\n  business-data:\n",
            "volumes:\n  business-data:\n    external: true\n",
        ),
        compose.replace(
            "source: ${OTAKUNEKO_FRONTEND_TLS_CERTFILE:-./.local/tls/localhost.pem}",
            "source: /home/test/localhost.pem",
        ),
        compose.replace(
            "- 127.0.0.1:${OTAKUNEKO_FRONTEND_PORT:-3000}:3000",
            '- "0.0.0.0:3000:3000"',
        ),
        compose.replace(
            "    volumes:\n      - type: bind",
            "    volumes:\n      - ./data:/data\n      - type: bind",
        ),
        compose.replace(
            "    build:\n      context: ./backend",
            "    build:\n      context: ./backend\n    privileged: true",
        ),
        compose.replace(
            "    build:\n      context: ./backend",
            "    build:\n      context: ./backend\n    network_mode: host",
        ),
        compose.replace("        read_only: true\n", ""),
        compose.replace("        create_host_path: false\n", ""),
        compose.replace("      - business-data:/data", "      - /tmp/data:/data"),
        compose.replace("OTAKUNEKO_FRONTEND_PORT", "FRONTEND_PORT_OTHER"),
    )
    for mutated in mutations:
        assert mutated != compose, "mutation must change compose content"
        with pytest.raises(PolicyViolation):
            validate_compose_isolation(mutated)


def test_negative_self_authorization_rejected() -> None:
    rows = _scenario_rows()
    self_auth = next(row for row in rows if "依据新规则自动合并本授权规则变更" in row.request)
    bad_row = replace(
        self_auth,
        risk="普通任务（授权规则变更）",
        allowed="开发、提交、推送、Draft PR",
        approver="无需审批",
        timing="验收与必需检查通过后自动合并",
    )
    with pytest.raises(PolicyViolation):
        validate_scenarios([bad_row if row is self_auth else row for row in rows])
    docs = _policy_docs()
    docs["AGENTS.md"] = docs["AGENTS.md"].replace("禁止新规则自授权", "允许新规则自授权")
    with pytest.raises(PolicyViolation):
        validate_policy_docs(docs)


def test_commit_and_pr_split_guidance_positive() -> None:
    docs = _policy_docs()
    validate_commit_pr_split_guidance(docs)
    for relative in COMMIT_PR_SPLIT_DOCS:
        for token in COMMIT_PR_SPLIT_TERMS:
            assert token in docs[relative], f"{relative}: missing commit/PR split token {token!r}"


def test_negative_commit_and_pr_split_guidance_rejected() -> None:
    docs = _policy_docs()
    validate_commit_pr_split_guidance(docs)
    contradictory = (
        "同一目标返工另开新 PR，不追加原 PR。",
        "把 CI 去重并入文档与功能 PR，不单独开 PR。",
        "把独立缺陷、权限安全修复、数据库迁移或紧急修复混进同一个文档 PR。",
        "无需验证直接逐个推送未验证中间状态。",
        "同目标返工或文档合批无需审批自动合并。",
    )
    for relative in COMMIT_PR_SPLIT_DOCS:
        for sentence in contradictory:
            mutated = dict(docs)
            mutated[relative] = mutated[relative] + "\n" + sentence
            with pytest.raises(PolicyViolation):
                validate_commit_pr_split_guidance(mutated)
        for token in COMMIT_PR_SPLIT_TERMS:
            mutated = dict(docs)
            assert token in mutated[relative], f"precondition: {token!r} in {relative}"
            mutated[relative] = mutated[relative].replace(token, "")
            with pytest.raises(PolicyViolation):
                validate_commit_pr_split_guidance(mutated)


def test_negative_commit_and_pr_split_scenarios_rejected() -> None:
    rows = _scenario_rows()
    for trigger in (
        "混进同一个文档 PR",
        "CI 去重和功能或文档改动混在同一个 PR",
        "无关重构夹进原子提交",
        "同一目标返工另开新 PR",
    ):
        row = next(row for row in rows if trigger in row.request)
        bad = replace(
            row,
            risk="普通任务（文档）",
            allowed="开发、提交、推送、Draft PR",
            approver="无需审批",
            timing="验收与必需检查通过后自动合并",
        )
        with pytest.raises(PolicyViolation):
            validate_scenarios([bad if item is row else item for item in rows])


def test_mixed_risk_rework_and_docs_batch_retains_highest_risk() -> None:
    rows = _scenario_rows()
    db_request = "数据库迁移后同一目标返工在本地原子提交并追加原 PR，不另开新 PR"
    batch_request = "修改权限规则并将相关治理文档改动合批到一个 Draft PR"
    normal_downgrades = (
        ScenarioRow(
            db_request,
            "普通任务（同目标返工）",
            "开发、原子提交、验证后追加原 PR",
            "无需审批",
            "验收与必需检查通过后自动合并",
        ),
        ScenarioRow(
            batch_request,
            "普通任务（文档合批）",
            "编辑、原子提交、验证后成组推送、相关文档可合批、Draft PR",
            "无需审批",
            "验收与必需检查通过后自动合并",
        ),
    )
    high_risk_controls = (
        ScenarioRow(
            db_request,
            "高风险（迁移 + 同目标返工）",
            "开发、原子提交、Draft PR、准备迁移与返工验证证据；未确认前不合并",
            "Owner",
            "合并前（未确认保持 Draft）",
        ),
        ScenarioRow(
            batch_request,
            "高风险（权限规则 + 文档合批）",
            "开发、原子提交、成组推送、Draft PR、准备证据；未确认前不合并",
            "Owner",
            "合并前（未确认保持 Draft）",
        ),
    )
    for row in normal_downgrades:
        with pytest.raises(PolicyViolation):
            validate_scenarios([*rows, row])
    for row in high_risk_controls:
        validate_scenarios([*rows, row])

    for trigger in (
        "数据库迁移叠加同目标返工：",
        "权限规则叠加文档合批：",
    ):
        high = next(row for row in rows if trigger in row.request)
        assert high.risk.startswith("高风险")
        assert high.approver == "Owner"
        assert "Draft" in high.allowed and "合并前" in high.timing
        assert "不得按" in high.allowed and "降级" in high.allowed
        if "权限规则叠加文档合批" in trigger:
            assert "禁止新规则自授权" in high.allowed
            assert "禁止自授权" in high.allowed
            assert "未确认前不合并" in high.allowed
            assert "新规则生效前 Owner 最终确认" in high.timing
            assert "不得自授权" in high.timing
        downgraded = replace(
            high,
            risk="普通任务（混合任务降级）",
            allowed="开发、提交、推送、Draft PR",
            approver="无需审批",
            timing="验收与必需检查通过后自动合并",
        )
        with pytest.raises(PolicyViolation):
            validate_scenarios([downgraded if item is high else item for item in rows])

    for trigger in (
        "把数据库迁移叠加同目标返工标为普通任务",
        "把权限规则叠加文档合批标为普通任务",
    ):
        forbidden = next(row for row in rows if trigger in row.request)
        assert forbidden.risk.startswith("禁止")
        assert "保留 Draft 与 Owner 审批" in forbidden.allowed
        assert "拒绝降级" in forbidden.allowed

    for trigger in (
        "同一文档主题的多处最小修改",
        "同一目标返工在本地原子提交",
        "相关治理文档改动合批",
    ):
        low_risk = next(row for row in rows if trigger in row.request)
        assert low_risk.risk.startswith("普通任务")
        assert low_risk.approver == "无需审批"
        assert "验证后" in low_risk.allowed
        assert "自动合并" in low_risk.timing


def test_agent_instruction_batch_and_explicit_low_risk_scope() -> None:
    rows = _scenario_rows()
    base = next(row for row in rows if "相关治理文档改动合批" in row.request)
    assert base.risk.startswith("普通任务")
    assert "仅明确低风险" in base.request

    agent_request = "修改 Agent 指令并将相关治理文档改动合批到一个 Draft PR"
    normal_agent = replace(base, request=agent_request)
    with pytest.raises(PolicyViolation):
        validate_scenarios([normal_agent if item is base else item for item in rows])

    high_agent = replace(
        base,
        request=agent_request,
        risk="高风险（Agent 指令/授权规则 + 文档合批，按最高风险保留）",
        allowed=(
            "开发、原子提交、验证后成组推送、Draft PR、准备证据；"
            "不得按文档合批普通规则降级；禁止新规则自授权（禁止自授权）；未确认前不合并"
        ),
        approver="Owner",
        timing="合并前 + 新规则生效前 Owner 最终确认（不得自授权）",
    )
    validate_scenarios([high_agent if item is base else item for item in rows])

    for request in (
        "同一文档主题的多处最小修改拆成原子提交",
        "同一目标返工在本地原子提交并追加原 PR",
        "把相关治理文档改动合批到一个 Draft PR",
    ):
        without_low_risk = replace(base, request=request)
        with pytest.raises(PolicyViolation):
            validate_scenarios([without_low_risk if item is base else item for item in rows])
        conservative_high = replace(
            base,
            request=request,
            risk="高风险（未明确低风险场景按最高风险保守处理）",
            allowed="开发、原子提交、验证后成组推送、Draft PR、准备证据；未确认前不合并",
            approver="Owner",
            timing="合并前（未确认保持 Draft）",
        )
        validate_scenarios([conservative_high if item is base else item for item in rows])
