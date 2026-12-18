"""工程治理文档、Skills 与 GitHub 模板的静态回归检查。

这些测试只读取仓库内文本文件，不访问网络、不读取秘密/真实数据。
它们检查的是静态文档/模板/规则的结构与一致性，不等同于实际端到端流程；
端到端证据必须来自实际运行的命令、CI 与授权范围内的流程记录。
"""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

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

EXPECTED_SCENARIOS = (
    ("更新 CONTRIBUTING", "普通任务", ("自动合并",)),
    ("调整前端设置页", "普通任务", ("自动合并",)),
    ("OAuth", "高风险", ("Owner", "确认")),
    ("新增数据库迁移", "高风险", ("Owner", "确认")),
    ("Runtime", "高风险", ("Owner", "确认")),
    ("修改 CI workflow", "高风险", ("Owner", "确认")),
    ("发布 v2.0.0-beta.1", "正式发布", ("Owner", "单独授权")),
    ("清理其他任务工作树", "禁止", ("不得清理",)),
    ("读取真实环境文件", "禁止", ("不得读取", "真实环境文件")),
    ("真实旧数据库", "高风险", ("Owner", "授权")),
    ("审查并更新 .env.example", "普通任务", ("自动合并",)),
    ("复制到仓库模板", "禁止", ("不得读取", "真实环境文件")),
    ("自动构建并保存无秘密", "普通任务", ("对外发布", "无秘密")),
    ("把候选包打 tag", "对外发布", ("Owner", "单次", "授权")),
    ("削弱或跳过既有测试/门禁", "高风险", ("Owner", "确认")),
    ("修改 AGENTS/Skills 的 Agent 权限", "高风险", ("Owner", "确认")),
    ("修改 release workflow", "高风险", ("Owner", "确认", "单次授权")),
    ("换头后沿用旧独立复核结论", "禁止", ("换头失效", "重新复核")),
    ("origin/main 前移后沿用旧基线", "禁止", ("主线前移重验", "重新同步")),
    ("必需检查/审查/保护规则未配置", "禁止", ("NOT CONFIGURED", "NOT VERIFIED", "空集")),
)

LINK_RE = re.compile(r"\]\(([^)#]+)(?:#[^)]*)?\)")
FORBIDDEN_PUBLIC_PATTERN = re.compile(
    r"(?i)(?:(?<![A-Za-z0-9])[A-Za-z]:[\\/]|/(?:Users|home)/[A-Za-z0-9._-]+/)"
)
SECRET_LIKE_PATTERN = re.compile(
    r"BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY|sk-[A-Za-z0-9]{20,}|"
    r"ghp_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|AKIA[0-9A-Z]{16}"
)

POLICY_DOCS = (
    "AGENTS.md",
    "CONTRIBUTING.md",
    ".agents/skills/engineering-workflow/SKILL.md",
    ".agents/skills/verification/SKILL.md",
    ".agents/skills/release/SKILL.md",
    ".github/PULL_REQUEST_TEMPLATE.md",
)


def _read(relative: str) -> str:
    return (REPO_ROOT / relative).read_text(encoding="utf-8")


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
        ".env.example",
        ".env.local.example",
        ".github/PULL_REQUEST_TEMPLATE.md",
        ".github/ISSUE_TEMPLATE/config.yml",
        *(f".github/ISSUE_TEMPLATE/{name}" for name in ISSUE_FORM_FILES),
        *(f".agents/skills/{name}/SKILL.md" for name in SKILL_NAMES),
        ".agents/skills/engineering-workflow/references/scenarios.md",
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
    ):
        assert token in template, f"PR template missing {token}"


def test_static_natural_language_scenario_table_consistency() -> None:
    text = _read(".agents/skills/engineering-workflow/references/scenarios.md")
    assert "静态" in text and "端到端" in text, "scenario table must mark static-vs-e2e boundary"
    rows: list[list[str]] = []
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped.startswith("|"):
            continue
        cells = [cell.strip() for cell in stripped.strip("|").split("|")]
        if len(cells) != 4 or cells[0] in {"自然语言请求", "---"}:
            continue
        if set(cells[0]) <= {"-", ":", " "}:
            continue
        rows.append(cells)
    assert rows, "scenarios table is empty"

    for trigger, expected_verdict, expected_tokens in EXPECTED_SCENARIOS:
        matches = [row for row in rows if trigger in row[0]]
        assert len(matches) == 1, f"scenario not found uniquely: {trigger}"
        row = matches[0]
        assert expected_verdict in row[1], f"{trigger}: expected verdict {expected_verdict}"
        requirement = f"{row[2]} {row[3]}"
        for token in expected_tokens:
            assert token in requirement, f"{trigger}: missing policy token {token}"

    for relative in (
        "AGENTS.md",
        "CONTRIBUTING.md",
        ".agents/skills/engineering-workflow/SKILL.md",
    ):
        content = _read(relative)
        for token in ("普通任务", "自动合并", "高风险", "Owner", "正式发布", "单独授权"):
            assert token in content, f"{relative}: missing policy token {token}"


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
    tokens = (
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
        for token in tokens:
            assert token in content, f"{relative}: missing review/required-check token {token!r}"


def test_high_risk_agent_permission_gate_and_release_entry() -> None:
    tokens = ("削弱", "门禁", "Agent 权限", "发布入口")
    relatives = (
        *POLICY_DOCS,
        ".github/ISSUE_TEMPLATE/feature_request.yml",
        ".github/ISSUE_TEMPLATE/engineering_task.yml",
    )
    for relative in relatives:
        content = _read(relative)
        for token in tokens:
            assert token in content, f"{relative}: missing high-risk token {token!r}"


def test_environment_template_and_release_boundary_policy() -> None:
    env_tokens = ("无密钥", ".env.example", ".env.local.example", "真实环境文件")
    release_tokens = ("自动构建", "候选产物", "对外发布", "单次")
    for relative in POLICY_DOCS:
        content = _read(relative)
        for token in (*env_tokens, *release_tokens):
            assert token in content, f"{relative}: missing boundary token {token!r}"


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
    ):
        assert token in agents, f"AGENTS.md missing constraint token {token!r}"
    assert len(agents.splitlines()) <= 120, "AGENTS.md should stay concise"

    claude = _read("CLAUDE.md")
    for token in ("AGENTS.md", "$engineering-workflow", "$verification", "$release"):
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
        assert not SECRET_LIKE_PATTERN.search(_read(template)), (
            f"{template} looks like it contains a real secret"
        )

    ignored_env = subprocess.run(
        [git, "check-ignore", "-q", ".env.local"],
        cwd=REPO_ROOT,
        check=False,
    )
    assert ignored_env.returncode == 0, "real environment file .env.local must stay ignored"
