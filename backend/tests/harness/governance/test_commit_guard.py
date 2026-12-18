"""轻量提交前检查入口的正负例测试（临时仓库，不读真实环境数据、不装钩子）。

这些测试只在 pytest 的临时目录创建一次性 Git 仓库，使用合成内容与假密钥；
不会读取真实环境文件、不修改当前任务工作树、不自动安装或修改任何 Git 钩子。
"""

from __future__ import annotations

import hashlib
import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[4]
CHECKER = REPO_ROOT / "scripts" / "check_commit.py"
SECRET_VALUE = "ghp_" + "A" * 36
GENERIC_VALUE = "-".join(("s3cr3t", "value", "1234567890"))
PRIVATE_HEADER = "-----BEGIN " + "PRIVATE KEY-----"
INVALID_TITLES = (
    "update files",
    "feat: add english only",
    "feat(scope) 中文标题",
    "feat(scope): 中文标题。",
    "unknown(scope): 中文标题",
    "feat(): 中文标题",
)


def _clean_env(tmp_path: Path) -> dict[str, str]:
    home = tmp_path / "home"
    home.mkdir(parents=True, exist_ok=True)
    gitconfig = home / "gitconfig"
    gitconfig.write_text("", encoding="utf-8")
    blocked_prefixes = (
        "GIT_",
        "OTAKUNEKO_",
        "OPENAI_",
        "DEEPSEEK_",
        "ANTHROPIC_",
        "AWS_",
        "GH_",
        "GITHUB_",
    )
    env = {key: value for key, value in os.environ.items() if not key.startswith(blocked_prefixes)}
    env.update(
        {
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": str(gitconfig),
            "GIT_AUTHOR_NAME": "Test User",
            "GIT_COMMITTER_NAME": "Test User",
            "GIT_AUTHOR_EMAIL": "test@example.invalid",
            "GIT_COMMITTER_EMAIL": "test@example.invalid",
            "HOME": str(home),
            "USERPROFILE": str(home),
            "PYTHONUTF8": "1",
        }
    )
    return env


def _git(
    repo: Path, env: dict[str, str], *args: str, check: bool = True
) -> subprocess.CompletedProcess[str]:
    command = [
        "git",
        "-c",
        "commit.gpgsign=false",
        "-c",
        "core.autocrlf=false",
        "-c",
        "user.name=Test User",
        "-c",
        "user.email=test@example.invalid",
        *args,
    ]
    result = subprocess.run(
        command,
        cwd=repo,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if check and result.returncode != 0:
        raise AssertionError(
            f"git {' '.join(args)} failed ({result.returncode}): {result.stdout}\n{result.stderr}"
        )
    return result


def _init_repo(
    tmp_path: Path, branch: str = "feat/123-commit-guard"
) -> tuple[Path, str, dict[str, str]]:
    repo = tmp_path / "repo"
    repo.mkdir(parents=True, exist_ok=True)
    env = _clean_env(tmp_path)
    _git(repo, env, "init", "-b", "main")
    (repo / "README.md").write_text("临时测试仓库\n", encoding="utf-8")
    _git(repo, env, "add", "README.md")
    _git(repo, env, "commit", "-m", "chore(init): 初始化临时仓库")
    if branch != "main":
        _git(repo, env, "switch", "-c", branch)
    base_sha = _git(repo, env, "rev-parse", "HEAD").stdout.strip()
    return repo, base_sha, env


def _run_checker(repo: Path, env: dict[str, str], *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(CHECKER), *args],
        cwd=repo,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )


def _snapshot(repo: Path, env: dict[str, str]) -> tuple[str, str, str, str]:
    status = _git(repo, env, "status", "--porcelain=v1").stdout
    diff_sha = hashlib.sha256(
        _git(repo, env, "diff", "--cached", "--binary").stdout.encode("utf-8")
    ).hexdigest()
    hooks_path = _git(repo, env, "config", "--get", "core.hooksPath", check=False)
    hooks_dir = repo / ".git" / "hooks"
    hooks = (
        sorted(
            (path.name, hashlib.sha256(path.read_bytes()).hexdigest())
            for path in hooks_dir.iterdir()
            if path.is_file()
        )
        if hooks_dir.is_dir()
        else []
    )
    return status, diff_sha, str(hooks), f"{hooks_path.returncode}:{hooks_path.stdout}"


def _stage_file(repo: Path, env: dict[str, str], relative: str, content: str | bytes) -> Path:
    path = repo / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(content, bytes):
        path.write_bytes(content)
    else:
        path.write_text(content, encoding="utf-8")
    _git(repo, env, "add", relative)
    return path


def test_positive_staged_scope_message_and_no_hook_install(tmp_path: Path) -> None:
    repo, base_sha, env = _init_repo(tmp_path)
    _stage_file(repo, env, "docs/guide.md", "提交前检查示例。\n")
    before = _snapshot(repo, env)
    result = _run_checker(
        repo,
        env,
        "--scope",
        "docs",
        "--message",
        "docs(governance): 添加提交检查示例",
    )
    output = result.stdout + result.stderr
    assert result.returncode == 0, output
    assert "分支：feat/123-commit-guard" in output
    assert f"基线：main @ {base_sha}" in output
    assert "提交信息：PASS" in output
    assert "docs/guide.md" in output
    assert "按模块验证建议" in output
    assert "tests/harness/governance" in output
    assert "阶段 SHA 恢复说明" in output
    assert "暂存区 diff SHA256：" in output
    assert "git restore --staged" in output
    assert "git revert" in output
    assert "结果：PASS" in output
    assert _snapshot(repo, env) == before


def test_positive_unrelated_changes_preserved_and_no_real_env_read(tmp_path: Path) -> None:
    repo, _base_sha, env = _init_repo(tmp_path, branch="infra/11-phase2-demo")
    app = repo / "src" / "app.py"
    app.parent.mkdir(parents=True, exist_ok=True)
    app.write_text("alpha\n", encoding="utf-8")
    _git(repo, env, "add", "src/app.py")
    _git(repo, env, "commit", "-m", "chore(init): 添加示例源文件")
    _stage_file(repo, env, "docs/note.md", "暂存文档\n")
    app.write_text("alpha\nlocal-unstaged-edit\n", encoding="utf-8")
    scratch = repo / "scratch.txt"
    scratch.write_text("untracked\n", encoding="utf-8")
    env_local = repo / ".env.local"
    env_local.write_text(f"TOKEN={SECRET_VALUE}\n", encoding="utf-8")
    message_file = tmp_path / "commit-msg.txt"
    message_file.write_text(
        "# comment line\n\ndocs(governance): 处理暂存文档\n# another comment\nRefs #11\n",
        encoding="utf-8",
    )
    before = _snapshot(repo, env)
    result = _run_checker(
        repo,
        env,
        "--scope",
        "docs",
        "--message-file",
        str(message_file),
    )
    output = result.stdout + result.stderr
    assert result.returncode == 0, output
    assert "提交信息：PASS" in output
    assert "未暂存修改" in output
    assert "未跟踪文件" in output
    assert "docs/note.md" in output
    assert SECRET_VALUE not in output
    assert app.read_text(encoding="utf-8") == "alpha\nlocal-unstaged-edit\n"
    assert scratch.read_text(encoding="utf-8") == "untracked\n"
    assert env_local.read_text(encoding="utf-8") == f"TOKEN={SECRET_VALUE}\n"
    assert _snapshot(repo, env) == before


def test_positive_module_suggestions(tmp_path: Path) -> None:
    repo, _base_sha, env = _init_repo(tmp_path)
    _stage_file(repo, env, "backend/src/harness_core/example.py", "VALUE = 1\n")
    _stage_file(repo, env, "frontend/src/example.ts", "export const value = 1;\n")
    _stage_file(
        repo,
        env,
        "backend/tests/harness/governance/example_test.py",
        "def test_example() -> None:\n    assert True\n",
    )
    result = _run_checker(repo, env, "--message", "test(governance): 添加示例模块文件")
    output = result.stdout + result.stderr
    assert result.returncode == 0, output
    assert "scripts/check.py" in output
    assert "pnpm lint" in output
    assert "tests/harness/governance" in output


def test_positive_env_template_allowed(tmp_path: Path) -> None:
    repo, _base_sha, env = _init_repo(tmp_path)
    _stage_file(
        repo,
        env,
        ".env.example",
        "OPENAI_API_KEY=your-openai-api-key\n# placeholder only\n",
    )
    result = _run_checker(
        repo,
        env,
        "--scope",
        ".env.example",
        "--message",
        "docs: 更新无密钥环境模板",
    )
    output = result.stdout + result.stderr
    assert result.returncode == 0, output
    assert "敏感信息检测：PASS" in output


@pytest.mark.parametrize("title", INVALID_TITLES)
def test_negative_invalid_commit_titles_rejected(tmp_path: Path, title: str) -> None:
    repo, _base_sha, env = _init_repo(tmp_path)
    _stage_file(repo, env, "docs/note.md", "内容\n")
    before = _snapshot(repo, env)
    result = _run_checker(repo, env, "--scope", "docs", "--message", title)
    output = result.stdout + result.stderr
    assert result.returncode == 1, output
    assert "提交信息：FAIL" in output
    assert "结果：FAIL" in output
    assert _snapshot(repo, env) == before


def test_negative_fake_secrets_and_real_env_file_not_printed(tmp_path: Path) -> None:
    repo, _base_sha, env = _init_repo(tmp_path)
    _stage_file(repo, env, "config/github.txt", f"TOKEN={SECRET_VALUE}\n")
    _stage_file(repo, env, "config/private.txt", f"{PRIVATE_HEADER}\nfake-body\n")
    _stage_file(
        repo,
        env,
        "config/generic.txt",
        "pass" + "word = " + GENERIC_VALUE + "\n",
    )
    before = _snapshot(repo, env)
    result = _run_checker(
        repo,
        env,
        "--scope",
        "config",
        "--message",
        "fix(security): 添加配置示例",
    )
    output = result.stdout + result.stderr
    assert result.returncode == 1, output
    assert "敏感信息检测：FAIL" in output
    assert "config/github.txt:1" in output
    assert "config/private.txt:1" in output
    assert "config/generic.txt:1" in output
    assert "内容已隐去" in output
    assert SECRET_VALUE not in output
    assert GENERIC_VALUE not in output
    assert PRIVATE_HEADER not in output
    assert _snapshot(repo, env) == before

    _git(
        repo,
        env,
        "restore",
        "--staged",
        "config/github.txt",
        "config/private.txt",
        "config/generic.txt",
    )
    _stage_file(repo, env, ".env.local", f"TOKEN={SECRET_VALUE}\n")
    before_env = _snapshot(repo, env)
    env_result = _run_checker(
        repo,
        env,
        "--scope",
        ".env.local",
        "--message",
        "fix(security): 更新真实环境文件",
    )
    env_output = env_result.stdout + env_result.stderr
    assert env_result.returncode == 1, env_output
    assert ".env.local" in env_output
    assert "真实环境文件禁止提交" in env_output
    assert SECRET_VALUE not in env_output
    assert _snapshot(repo, env) == before_env


def test_negative_large_file_rejected(tmp_path: Path) -> None:
    repo, _base_sha, env = _init_repo(tmp_path)
    _stage_file(repo, env, "assets/large.bin", b"\0" * (1_048_576 + 1))
    before = _snapshot(repo, env)
    result = _run_checker(repo, env, "--message", "chore(assets): 添加大文件")
    output = result.stdout + result.stderr
    assert result.returncode == 1, output
    assert "大文件检测：FAIL" in output
    assert "assets/large.bin" in output
    assert "字节" in output
    assert _snapshot(repo, env) == before


def test_negative_unrelated_staged_outside_scope_rejected(tmp_path: Path) -> None:
    repo, _base_sha, env = _init_repo(tmp_path)
    _stage_file(repo, env, "docs/note.md", "文档\n")
    _stage_file(repo, env, "src/unrelated.py", "UNRELATED = 1\n")
    before = _snapshot(repo, env)
    result = _run_checker(
        repo,
        env,
        "--scope",
        "docs",
        "--message",
        "docs: 仅在范围提交文档",
    )
    output = result.stdout + result.stderr
    assert result.returncode == 1, output
    assert "暂存范围外文件" in output
    assert "src/unrelated.py" in output
    assert _snapshot(repo, env) == before


def test_negative_main_and_bad_branch_rejected(tmp_path: Path) -> None:
    repo, _base_sha, env = _init_repo(tmp_path, branch="main")
    _stage_file(repo, env, "docs/note.md", "主分支暂存\n")
    main_result = _run_checker(repo, env, "--message", "docs: 主分支示例")
    main_output = main_result.stdout + main_result.stderr
    assert main_result.returncode == 1, main_output
    assert "禁止直接在 main" in main_output
    _git(repo, env, "switch", "-c", "badbranch")
    bad_result = _run_checker(repo, env, "--message", "docs: 非任务分支示例")
    bad_output = bad_result.stdout + bad_result.stderr
    assert bad_result.returncode == 1, bad_output
    assert "任务分支格式" in bad_output


def test_negative_detached_head_and_stale_baseline_rejected(tmp_path: Path) -> None:
    repo, _base_sha, env = _init_repo(tmp_path)
    _stage_file(repo, env, "docs/note.md", "暂存文档\n")
    _git(repo, env, "checkout", "--detach")
    detached_result = _run_checker(repo, env, "--message", "docs: 分离头指针示例")
    detached_output = detached_result.stdout + detached_result.stderr
    assert detached_result.returncode == 2, detached_output
    assert "detached HEAD" in detached_output
    assert (repo / "docs" / "note.md").read_text(encoding="utf-8") == "暂存文档\n"

    repo2, _base_sha2, env2 = _init_repo(tmp_path / "second")
    _git(repo2, env2, "switch", "main")
    (repo2 / "README.md").write_text("主线前移\n", encoding="utf-8")
    _git(repo2, env2, "add", "README.md")
    _git(repo2, env2, "commit", "-m", "docs: 主线前移示例")
    _git(repo2, env2, "switch", "feat/123-commit-guard")
    _stage_file(repo2, env2, "docs/note.md", "基于旧基线\n")
    stale_result = _run_checker(repo2, env2, "--message", "docs: 旧基线示例")
    stale_output = stale_result.stdout + stale_result.stderr
    assert stale_result.returncode == 1, stale_output
    assert "基线落后" in stale_output


def test_negative_no_staged_changes_rejected(tmp_path: Path) -> None:
    repo, _base_sha, env = _init_repo(tmp_path)
    before = _snapshot(repo, env)
    result = _run_checker(repo, env, "--message", "docs: 空暂存区示例")
    output = result.stdout + result.stderr
    assert result.returncode == 1, output
    assert "暂存区为空" in output
    assert _snapshot(repo, env) == before


def test_rollback_recovery_and_revert(tmp_path: Path) -> None:
    repo, _base_sha, env = _init_repo(tmp_path, branch="feat/123-rollback")
    _stage_file(repo, env, "docs/note.md", "第一阶段文档\n")
    first = _run_checker(
        repo, env, "--scope", "docs", "--message", "docs(governance): 添加回退示例"
    )
    assert first.returncode == 0, first.stdout + first.stderr
    assert "阶段 SHA 恢复说明" in first.stdout
    _git(repo, env, "commit", "-m", "docs(governance): 添加回退示例")
    commit_sha = _git(repo, env, "rev-parse", "HEAD").stdout.strip()

    next_file = _stage_file(repo, env, "docs/next.md", "第二阶段文档\n")
    fail = _run_checker(repo, env, "--scope", "docs", "--message", "bad title")
    fail_output = fail.stdout + fail.stderr
    assert fail.returncode == 1, fail_output
    assert commit_sha in fail_output
    assert "git restore --staged" in fail_output
    assert "git revert" in fail_output
    assert next_file.read_text(encoding="utf-8") == "第二阶段文档\n"
    _git(repo, env, "restore", "--staged", "docs/next.md")
    assert next_file.read_text(encoding="utf-8") == "第二阶段文档\n"
    next_file.unlink()

    _git(repo, env, "revert", "--no-commit", commit_sha)
    revert_check = _run_checker(
        repo,
        env,
        "--scope",
        "docs",
        "--message",
        "revert(docs): 回退提交检查示例",
    )
    assert revert_check.returncode == 0, revert_check.stdout + revert_check.stderr
    _git(repo, env, "commit", "-m", "revert(docs): 回退提交检查示例")
    subjects = _git(repo, env, "log", "-2", "--format=%s").stdout
    assert "revert(docs): 回退提交检查示例" in subjects


def test_docs_document_commit_entry_and_manual_hook_only() -> None:
    assert CHECKER.is_file()
    help_result = subprocess.run(
        [sys.executable, "-X", "utf8", str(CHECKER), "--help"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    assert help_result.returncode == 0
    assert "不自动安装钩子" in help_result.stdout
    for relative in (
        ".agents/skills/engineering-workflow/SKILL.md",
        "CONTRIBUTING.md",
        ".agents/skills/verification/SKILL.md",
        "AGENTS.md",
        "CLAUDE.md",
        ".github/PULL_REQUEST_TEMPLATE.md",
    ):
        content = (REPO_ROOT / relative).read_text(encoding="utf-8")
        for token in (
            "scripts/check_commit.py",
            "Conventional Commits 中文",
            "显式暂存",
            "保护已有修改",
            "不输出秘密",
            "大文件",
            "按模块验证",
            "阶段 SHA 恢复",
            "不自动安装钩子",
        ):
            assert token in content, f"{relative}: missing commit-check token {token}"
