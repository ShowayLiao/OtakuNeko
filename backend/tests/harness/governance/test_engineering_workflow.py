"""工程治理文档、Skills 与 GitHub 模板的离线回归检查。

这些测试只读取仓库内文本文件，不访问网络、不读取秘密/真实数据。
它们把 #11 的治理约定（精简 AGENTS、按需 Skills、Issue/PR 模板、
风险与授权自然语言流程、Skills 精确跟踪）固化为可重复验证的证据。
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
    ("CI workflow", "高风险", ("Owner", "确认")),
    ("发布 v2.0.0-beta.1", "正式发布", ("Owner", "单独授权")),
    ("清理 OtakuNeko-Rebuild", "禁止", ("不得清理",)),
    ("读取 .env.local", "禁止", ("不得读取",)),
    ("真实旧数据库", "高风险", ("Owner", "授权")),
)

LINK_RE = re.compile(r"\]\(([^)#]+)(?:#[^)]*)?\)")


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
        if name != "bug_report.yml":
            assert "Owner" in full and "高风险" in full, f"{relative}: risk policy missing"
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
        "密钥",
        "真实用户数据",
        "工作树",
        "tests/harness/governance",
    ):
        assert token in template, f"PR template missing {token}"


def test_natural_language_risk_scenarios_are_documented_consistently() -> None:
    text = _read(".agents/skills/engineering-workflow/references/scenarios.md")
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
        "tag",
        "GitHub Release",
        "备份",
        "回滚",
        "down migration",
        "sha256",
    ):
        assert token in release, f"release skill missing {token}"

    for relative in ("AGENTS.md", "CONTRIBUTING.md", ".agents/skills/release/SKILL.md"):
        content = _read(relative)
        for token in ("v2.0.0-beta.1", "Windows", "Compose", "单独授权"):
            assert token in content, f"{relative}: missing release token {token}"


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


def test_gitignore_tracks_skills_precisely() -> None:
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
