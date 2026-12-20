"""轻量提交前检查入口的正负例测试（临时仓库，不读真实环境数据、不装钩子）。

这些测试只在 pytest 的临时目录创建一次性 Git 仓库，使用合成内容与假密钥；
不会读取真实环境文件、不修改当前任务工作树、不自动安装或修改任何 Git 钩子。
"""

from __future__ import annotations

import hashlib
import json
import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[4]
CHECKER = REPO_ROOT / "scripts" / "check_commit.py"
SYNTHETIC_SAMPLE = "ghp_" + "A" * 36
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
    tmp_path: Path,
    branch: str = "feat/123-commit-guard",
    *,
    origin_main: bool = True,
) -> tuple[Path, str, dict[str, str]]:
    repo = tmp_path / "repo"
    repo.mkdir(parents=True, exist_ok=True)
    env = _clean_env(tmp_path)
    _git(repo, env, "init", "-b", "main")
    (repo / "README.md").write_text("临时测试仓库\n", encoding="utf-8")
    _git(repo, env, "add", "README.md")
    _git(repo, env, "commit", "-m", "chore(init): 初始化临时仓库")
    base_sha = _git(repo, env, "rev-parse", "HEAD").stdout.strip()
    if origin_main:
        _git(repo, env, "update-ref", "refs/remotes/origin/main", base_sha)
    if branch != "main":
        _git(repo, env, "switch", "-c", branch)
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
        _git(
            repo,
            env,
            "diff",
            "--cached",
            "--raw",
            "-z",
            "--no-abbrev",
            "--no-renames",
        ).stdout.encode("utf-8")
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


def _run_checker_traced(
    repo: Path, env: dict[str, str], trace_path: Path, *args: str
) -> subprocess.CompletedProcess[str]:
    trace_path.unlink(missing_ok=True)
    run_env = dict(env)
    run_env["GIT_TRACE2_EVENT"] = str(trace_path)
    return _run_checker(repo, run_env, *args)


def _git_calls(trace_path: Path) -> list[tuple[str, ...]]:
    if not trace_path.exists():
        return []
    calls: list[tuple[str, ...]] = []
    for line in trace_path.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if event.get("event") == "start" and isinstance(event.get("argv"), list):
            argv = tuple(str(part) for part in event["argv"])
            if argv:
                calls.append(argv[1:])
    return calls


def _is_content_read_call(call: tuple[str, ...]) -> bool:
    if not call:
        return False
    if call[0] == "show":
        return True
    if call[0] == "cat-file":
        args = call[1:]
        if "blob" in args or "-p" in args:
            return True
        return not any(flag in args for flag in ("-s", "-e", "-t"))
    return False


def _fs_snapshot(repo: Path) -> tuple[str, dict[str, str], str]:
    def digest(path: Path) -> str:
        return hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else "MISSING"

    index = repo / ".git" / "index"
    files: dict[str, str] = {}
    for path in sorted(repo.rglob("*")):
        if not path.is_file():
            continue
        relative = path.relative_to(repo).as_posix()
        if relative.startswith(".git/"):
            continue
        files[relative] = digest(path)
    hooks = repo / ".git" / "hooks"
    hooks_state = "|".join(
        f"{path.name}:{digest(path)}" for path in sorted(hooks.iterdir()) if path.is_file()
    )
    return digest(index), files, hooks_state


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
    assert f"基线：refs/remotes/origin/main @ {base_sha}" in output
    assert "离线边界" in output
    assert "--no-abbrev" in output
    assert "--no-renames" in output
    assert "提交信息：PASS" in output
    assert "docs/guide.md" in output
    assert "按模块验证建议" in output
    assert "tests/harness/governance" in output
    assert "阶段 SHA 恢复说明" in output
    assert "暂存元数据清单 SHA256：" in output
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
    env_local.write_text(_env_line("TOKEN", SYNTHETIC_SAMPLE, "\n"), encoding="utf-8")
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
    assert "不执行工作区 git diff 内容比较" in output
    assert "不主动比较未暂存业务内容" in output
    assert "不作为暂存校验输入" in output
    assert "docs/note.md" in output
    assert SYNTHETIC_SAMPLE not in output
    assert app.read_text(encoding="utf-8") == "alpha\nlocal-unstaged-edit\n"
    assert scratch.read_text(encoding="utf-8") == "untracked\n"
    assert env_local.read_text(encoding="utf-8") == _env_line("TOKEN", SYNTHETIC_SAMPLE, "\n")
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
    result = _run_checker(
        repo,
        env,
        "--scope",
        "backend",
        "--scope",
        "frontend",
        "--message",
        "test(governance): 添加示例模块文件",
    )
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
        _env_line("OPENAI_API_KEY", "your-openai-api-key", "\n")
        + _env_line("SERVICE_API_KEY", "your-service-api-key", "\n")
        + _env_line("JWT_SECRET_KEY", "dev-jwt-secret-change-in-production", "\n")
        + _env_line("POSTGRES_PASSWORD", "password", "\n")
        + _env_line("OTAKUNEKO_LOCAL_SETUP_SECRET", "", "\n")
        + "# placeholder only\n",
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
    _stage_file(repo, env, "config/github.txt", _env_line("TOKEN", SYNTHETIC_SAMPLE, "\n"))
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
    assert SYNTHETIC_SAMPLE not in output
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
    _stage_file(repo, env, ".env.local", _env_line("TOKEN", SYNTHETIC_SAMPLE, "\n"))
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
    assert SYNTHETIC_SAMPLE not in env_output
    assert _snapshot(repo, env) == before_env


def test_negative_large_file_rejected(tmp_path: Path) -> None:
    repo, _base_sha, env = _init_repo(tmp_path)
    _stage_file(repo, env, "assets/large.bin", b"\0" * (1_048_576 + 1))
    before = _snapshot(repo, env)
    result = _run_checker(repo, env, "--scope", "assets", "--message", "chore(assets): 添加大文件")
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
    main_result = _run_checker(repo, env, "--scope", "docs", "--message", "docs: 主分支示例")
    main_output = main_result.stdout + main_result.stderr
    assert main_result.returncode == 1, main_output
    assert "禁止直接在 main" in main_output
    _git(repo, env, "switch", "-c", "badbranch")
    bad_result = _run_checker(repo, env, "--scope", "docs", "--message", "docs: 非任务分支示例")
    bad_output = bad_result.stdout + bad_result.stderr
    assert bad_result.returncode == 1, bad_output
    assert "任务分支格式" in bad_output


def test_negative_main_master_tag_ambiguity_and_normal_task_branch(tmp_path: Path) -> None:
    repo, _base_sha, env = _init_repo(tmp_path, branch="main")
    _stage_file(repo, env, "docs/note.md", "主分支同名标签暂存\n")
    _git(repo, env, "tag", "main")
    main_result = _run_checker(
        repo, env, "--scope", "docs", "--message", "docs: 主分支同名标签拒绝示例"
    )
    main_output = main_result.stdout + main_result.stderr
    assert main_result.returncode == 1, main_output
    assert "禁止直接在 main" in main_output
    assert "结果：PASS" not in main_output

    _git(repo, env, "switch", "-c", "feat/123-tag-safe")
    _git(repo, env, "tag", "feat/123-tag-safe")
    task_result = _run_checker(
        repo,
        env,
        "--scope",
        "docs",
        "--message",
        "docs: 正常任务分支同名标签保留示例",
    )
    task_output = task_result.stdout + task_result.stderr
    assert task_result.returncode == 0, task_output
    assert "结果：PASS" in task_output
    assert "feat/123-tag-safe" in task_output

    _git(repo, env, "branch", "master", "HEAD")
    _git(repo, env, "switch", "master")
    _git(repo, env, "tag", "master")
    master_result = _run_checker(
        repo,
        env,
        "--scope",
        "docs",
        "--message",
        "docs: master 同名标签拒绝示例",
    )
    master_output = master_result.stdout + master_result.stderr
    assert master_result.returncode == 1, master_output
    assert "禁止直接在 master" in master_output
    assert "结果：PASS" not in master_output


def test_negative_detached_head_and_stale_baseline_rejected(tmp_path: Path) -> None:
    repo, _base_sha, env = _init_repo(tmp_path)
    _stage_file(repo, env, "docs/note.md", "暂存文档\n")
    _git(repo, env, "checkout", "--detach")
    detached_result = _run_checker(
        repo, env, "--scope", "docs", "--message", "docs: 分离头指针示例"
    )
    detached_output = detached_result.stdout + detached_result.stderr
    assert detached_result.returncode == 2, detached_output
    assert "detached HEAD" in detached_output
    assert (repo / "docs" / "note.md").read_text(encoding="utf-8") == "暂存文档\n"

    repo2, _base_sha2, env2 = _init_repo(tmp_path / "second")
    _git(repo2, env2, "switch", "main")
    (repo2 / "README.md").write_text("主线前移\n", encoding="utf-8")
    _git(repo2, env2, "add", "README.md")
    _git(repo2, env2, "commit", "-m", "docs: 主线前移示例")
    advanced_sha = _git(repo2, env2, "rev-parse", "HEAD").stdout.strip()
    _git(repo2, env2, "update-ref", "refs/remotes/origin/main", advanced_sha)
    _git(repo2, env2, "switch", "feat/123-commit-guard")
    _stage_file(repo2, env2, "docs/note.md", "基于旧基线\n")
    stale_result = _run_checker(repo2, env2, "--scope", "docs", "--message", "docs: 旧基线示例")
    stale_output = stale_result.stdout + stale_result.stderr
    assert stale_result.returncode == 1, stale_output
    assert "基线落后" in stale_output


def test_negative_no_staged_changes_rejected(tmp_path: Path) -> None:
    repo, _base_sha, env = _init_repo(tmp_path)
    before = _snapshot(repo, env)
    result = _run_checker(repo, env, "--scope", "docs", "--message", "docs: 空暂存区示例")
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


def test_negative_missing_scope_rejected(tmp_path: Path) -> None:
    repo, _base_sha, env = _init_repo(tmp_path)
    _stage_file(repo, env, "docs/note.md", "内容\n")
    before = _snapshot(repo, env)
    result = _run_checker(repo, env, "--message", "docs: 缺少显式范围")
    output = result.stdout + result.stderr
    assert result.returncode == 1, output
    assert "未显式指定 --scope" in output
    assert "显式范围不可缺省" in output
    assert "结果：FAIL" in output
    assert _snapshot(repo, env) == before


@pytest.mark.parametrize("branch", ("docs/typo", "chore/typo-fix"))
def test_positive_issue_exempt_lightweight_branch(tmp_path: Path, branch: str) -> None:
    repo, _base_sha, env = _init_repo(tmp_path, branch=branch)
    _stage_file(repo, env, "docs/note.md", "轻量修订\n")
    result = _run_checker(repo, env, "--scope", "docs", "--message", "docs: 修订轻量文档错别字")
    output = result.stdout + result.stderr
    assert result.returncode == 0, output
    assert f"分支：{branch}" in output
    assert "结果：PASS" in output


def test_negative_rename_source_and_target_scope_checked(tmp_path: Path) -> None:
    repo, _base_sha, env = _init_repo(tmp_path)
    (repo / "src").mkdir()
    (repo / "docs").mkdir()
    (repo / "src" / "legacy.py").write_text("legacy\n", encoding="utf-8")
    (repo / "docs" / "keep.md").write_text("keep\n", encoding="utf-8")
    _git(repo, env, "add", "src/legacy.py", "docs/keep.md")
    _git(repo, env, "commit", "-m", "docs: 初始化重命名示例")
    _git(repo, env, "mv", "src/legacy.py", "docs/legacy.md")
    before = _snapshot(repo, env)
    result = _run_checker(repo, env, "--scope", "docs", "--message", "docs: 移动重命名示例")
    output = result.stdout + result.stderr
    assert result.returncode == 1, output
    assert "暂存范围外文件" in output
    assert "src/legacy.py" in output
    assert _snapshot(repo, env) == before

    repo2, _base2, env2 = _init_repo(tmp_path / "reverse")
    (repo2 / "src").mkdir()
    (repo2 / "docs").mkdir()
    (repo2 / "docs" / "legacy.md").write_text("legacy\n", encoding="utf-8")
    (repo2 / "src" / "keep.py").write_text("keep\n", encoding="utf-8")
    _git(repo2, env2, "add", "docs/legacy.md", "src/keep.py")
    _git(repo2, env2, "commit", "-m", "docs: 初始化反向重命名示例")
    _git(repo2, env2, "mv", "docs/legacy.md", "src/legacy.md")
    before2 = _snapshot(repo2, env2)
    result2 = _run_checker(repo2, env2, "--scope", "docs", "--message", "docs: 移出范围示例")
    output2 = result2.stdout + result2.stderr
    assert result2.returncode == 1, output2
    assert "暂存范围外文件" in output2
    assert "src/legacy.md" in output2
    assert _snapshot(repo2, env2) == before2


def test_positive_rename_and_deletion_within_scope(tmp_path: Path) -> None:
    repo, _base_sha, env = _init_repo(tmp_path)
    _stage_file(repo, env, "docs/old.md", "旧文档\n")
    _git(repo, env, "commit", "-m", "docs: 添加旧文档")
    _stage_file(repo, env, "docs/remove.md", "待删文档\n")
    _git(repo, env, "commit", "-m", "docs: 添加待删文档")
    _git(repo, env, "mv", "docs/old.md", "docs/new.md")
    _git(repo, env, "rm", "docs/remove.md")
    before = _snapshot(repo, env)
    result = _run_checker(repo, env, "--scope", "docs", "--message", "docs: 重命名并删除文档")
    output = result.stdout + result.stderr
    assert result.returncode == 0, output
    assert "docs/old.md" in output
    assert "docs/new.md" in output
    assert "docs/remove.md" in output
    assert "暂存元数据清单 SHA256：" in output
    assert _snapshot(repo, env) == before


def test_negative_deletion_outside_scope_rejected(tmp_path: Path) -> None:
    repo, _base_sha, env = _init_repo(tmp_path)
    _stage_file(repo, env, "src/old.py", "old\n")
    _git(repo, env, "commit", "-m", "docs: 添加范围外文件")
    _git(repo, env, "rm", "src/old.py")
    before = _snapshot(repo, env)
    result = _run_checker(repo, env, "--scope", "docs", "--message", "docs: 删除范围外文件")
    output = result.stdout + result.stderr
    assert result.returncode == 1, output
    assert "暂存范围外文件" in output
    assert "src/old.py" in output
    assert _snapshot(repo, env) == before


def test_negative_git_read_failure_fails_closed(tmp_path: Path) -> None:
    repo, _base_sha, env = _init_repo(tmp_path)
    _stage_file(repo, env, "docs/note.md", _assignment("TOKEN", SYNTHETIC_SAMPLE))
    blob_line = _git(repo, env, "ls-files", "-s", "--", "docs/note.md").stdout.strip()
    blob_sha = blob_line.split()[1]
    object_path = repo / ".git" / "objects" / blob_sha[:2] / blob_sha[2:]
    assert object_path.is_file()
    os.chmod(object_path, stat.S_IWRITE)
    object_path.unlink()
    before = _fs_snapshot(repo)
    result = _run_checker(repo, env, "--scope", "docs", "--message", "docs: 缺失对象闭锁测试")
    output = result.stdout + result.stderr
    assert result.returncode == 2, output
    assert "失败闭锁" in output
    assert "结果：PASS" not in output
    assert SYNTHETIC_SAMPLE not in output
    assert _fs_snapshot(repo) == before


def _assignment(key: str, value: str) -> str:
    return key + "=" + value + "\n"


def _env_line(key: str, value: str, tail: str = "") -> str:
    return key + "=" + value + tail


def _type_alias(name: str, rhs: str) -> str:
    return "type " + name + " = " + rhs + ";"


def _typed_line(name: str, typ: str, *, optional: bool = False, ts: bool = False) -> str:
    marker = "?" if optional else ""
    prefix = "const " if ts else ""
    return prefix + name + marker + ": " + typ


def _typed_assign(name: str, typ: str, value: str, *, ts: bool = False) -> str:
    prefix = "const " if ts else ""
    line = prefix + name + ": " + typ + " = " + value
    return line + (";" if ts else "")


def _field(name: str, value: str, tail: str = "") -> str:
    return name + ": " + value + tail


def _property_init(name: str, typ: str, value: str) -> str:
    return name + ": " + typ + " = " + value + ";"


def _sentinel(prefix: str) -> str:
    return prefix + "_" + "Z" * 32


def _blob_object(repo: Path, env: dict[str, str], relative: str) -> tuple[str, Path]:
    line = _git(repo, env, "ls-files", "-s", "--", relative).stdout.strip()
    blob_sha = line.split()[1]
    return blob_sha, repo / ".git" / "objects" / blob_sha[:2] / blob_sha[2:]


def _load_checker_module():
    import importlib.util

    spec = importlib.util.spec_from_file_location("check_commit_under_test", CHECKER)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_negative_missing_message_no_full_pass(tmp_path: Path) -> None:
    repo, _base_sha, env = _init_repo(tmp_path)
    _stage_file(repo, env, "docs/note.md", "内容\n")
    before = _snapshot(repo, env)
    result = _run_checker(repo, env, "--scope", "docs")
    output = result.stdout + result.stderr
    assert result.returncode == 1, output
    assert "未提供提交信息" in output
    assert "结果：PASS" not in output
    assert "结果：FAIL" in output
    assert _snapshot(repo, env) == before


def test_negative_message_file_rejects_env_directory_and_links(tmp_path: Path) -> None:
    repo, _base_sha, env = _init_repo(tmp_path)
    _stage_file(repo, env, "docs/note.md", "内容\n")
    before = _snapshot(repo, env)
    message = "docs: 合法提交信息\n"
    env_file = tmp_path / ".env.local"
    env_file.write_text("SENTINEL_MSG_" + "E" * 24, encoding="utf-8")
    env_result = _run_checker(repo, env, "--scope", "docs", "--message-file", str(env_file))
    env_output = env_result.stdout + env_result.stderr
    assert env_result.returncode == 2, env_output
    assert "环境文件" in env_output
    assert "结果：PASS" not in env_output
    assert "SENTINEL_MSG_" not in env_output
    assert _snapshot(repo, env) == before

    dir_result = _run_checker(repo, env, "--scope", "docs", "--message-file", str(tmp_path))
    dir_output = dir_result.stdout + dir_result.stderr
    assert dir_result.returncode == 2, dir_output
    assert "可信普通文件" in dir_output
    assert "结果：PASS" not in dir_output
    assert _snapshot(repo, env) == before

    target = tmp_path / "msg.txt"
    target.write_text(message, encoding="utf-8")
    hardlink = tmp_path / "msg-hardlink.txt"
    try:
        os.link(target, hardlink)
    except OSError:
        hardlink = None
    if hardlink is not None:
        hard_result = _run_checker(repo, env, "--scope", "docs", "--message-file", str(hardlink))
        hard_output = hard_result.stdout + hard_result.stderr
        assert hard_result.returncode == 2, hard_output
        assert "链接文件" in hard_output
        assert "结果：PASS" not in hard_output
        assert _snapshot(repo, env) == before
    symlink = tmp_path / "msg-link.txt"
    try:
        os.symlink(target, symlink)
    except (OSError, NotImplementedError):
        symlink = None
    if symlink is not None:
        link_result = _run_checker(repo, env, "--scope", "docs", "--message-file", str(symlink))
        link_output = link_result.stdout + link_result.stderr
        assert link_result.returncode == 2, link_output
        assert "可信普通文件" in link_output
        assert "结果：PASS" not in link_output
        assert _snapshot(repo, env) == before
    assert hardlink is not None or symlink is not None


@pytest.mark.parametrize(
    "name",
    (
        ".env",
        ".env.local",
        ".ENV",
        "credentials.json",
        "CREDENTIALS.JSON",
        "id_rsa",
        "server.key",
        "cert.pem",
        "cookies.txt",
        "app.sqlite3",
        "app.db-wal",
    ),
)
def test_negative_message_file_sensitive_paths_zero_content_read(
    tmp_path: Path, monkeypatch, capsys, name: str
) -> None:
    repo, _base_sha, env = _init_repo(tmp_path, branch="docs/123-msg-file-probe")
    _stage_file(repo, env, "docs/note.md", "消息文件敏感路径探针暂存\n")
    sentinel = _sentinel("MSGFILE")
    message_file = tmp_path / "sensitive-messages" / name
    message_file.parent.mkdir(parents=True, exist_ok=True)
    message_file.write_text(f"docs: 敏感文件不应读取\n{sentinel}\n", encoding="utf-8")
    module = _load_checker_module()
    monkeypatch.chdir(repo)
    target = message_file.resolve()
    read_cases: list[str] = []
    original_read_text = Path.read_text

    def guarded_read_text(self: Path, *args, **kwargs) -> str:
        if self.resolve() == target:
            read_cases.append(str(self))
        return original_read_text(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", guarded_read_text)
    result = module.main(["--scope", "docs", "--message-file", str(message_file)])
    captured = capsys.readouterr()
    output = captured.out + captured.err
    assert result == 2, output
    assert read_cases == []
    assert "提交信息文件被拒绝" in captured.err
    assert "结果：PASS" not in captured.out
    assert sentinel not in output


def test_positive_message_file_normal_path(tmp_path: Path) -> None:
    repo, _base_sha, env = _init_repo(tmp_path, branch="docs/123-msg-file-positive")
    _stage_file(repo, env, "docs/note.md", "正常消息文件暂存\n")
    message_file = tmp_path / "commit-msg.txt"
    message_file.write_text(
        "docs: 从正常消息文件读取示例\n# 忽略注释行\n",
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
    assert "结果：PASS" in output
    assert "docs: 从正常消息文件读取示例" not in output
    assert _snapshot(repo, env) == before


def test_scope_star_single_segment_and_double_star_recursive(tmp_path: Path) -> None:
    repo, _base_sha, env = _init_repo(tmp_path)
    _stage_file(repo, env, "docs/top.md", "top\n")
    _stage_file(repo, env, "docs/sub/deep.md", "deep\n")
    before = _snapshot(repo, env)
    star = _run_checker(repo, env, "--scope", "docs/*", "--message", "docs: 单段范围示例")
    star_output = star.stdout + star.stderr
    assert star.returncode == 1, star_output
    assert "暂存范围外文件" in star_output
    assert "docs/sub/deep.md" in star_output
    assert _snapshot(repo, env) == before

    recursive = _run_checker(repo, env, "--scope", "docs/**", "--message", "docs: 递归范围示例")
    assert recursive.returncode == 0, recursive.stdout + recursive.stderr
    assert "docs/top.md" in recursive.stdout
    assert "docs/sub/deep.md" in recursive.stdout
    dirscope = _run_checker(repo, env, "--scope", "docs", "--message", "docs: 目录范围示例")
    assert dirscope.returncode == 0, dirscope.stdout + dirscope.stderr
    globstar = _run_checker(repo, env, "--scope", "**/*.md", "--message", "docs: 全局递归通配示例")
    assert globstar.returncode == 0, globstar.stdout + globstar.stderr
    assert _snapshot(repo, env) == before


def test_negative_fixed_base_ref_no_fallback_or_forgery(tmp_path: Path) -> None:
    repo_no, _base_no, env_no = _init_repo(tmp_path / "no-origin", origin_main=False)
    _git(repo_no, env_no, "tag", "main")
    _git(repo_no, env_no, "tag", "origin/main")
    _stage_file(repo_no, env_no, "docs/note.md", "内容\n")
    before_no = _snapshot(repo_no, env_no)
    fallback = _run_checker(
        repo_no, env_no, "--scope", "docs", "--message", "docs: 缺少固定基线示例"
    )
    fallback_output = fallback.stdout + fallback.stderr
    assert fallback.returncode == 2, fallback_output
    assert "refs/remotes/origin/main" in fallback_output
    assert "离线边界" in fallback_output
    assert "结果：PASS" not in fallback_output
    assert _snapshot(repo_no, env_no) == before_no

    repo, base_sha, env = _init_repo(tmp_path / "normal")
    _stage_file(repo, env, "docs/note.md", "内容\n")
    before = _snapshot(repo, env)
    for forged in (
        "HEAD",
        "@",
        "main",
        "origin/main",
        "refs/tags/main",
        "refs/heads/main",
        base_sha[:-1],
    ):
        result = _run_checker(
            repo,
            env,
            "--scope",
            "docs",
            "--base-ref",
            forged,
            "--message",
            "docs: 伪造基线示例",
        )
        output = result.stdout + result.stderr
        assert result.returncode == 2, (forged, output)
        assert "base-ref" in output
        assert "结果：PASS" not in output
        assert _snapshot(repo, env) == before

    good_ref = _run_checker(
        repo,
        env,
        "--scope",
        "docs",
        "--base-ref",
        "refs/remotes/origin/main",
        "--message",
        "docs: 固定引用基线示例",
    )
    assert good_ref.returncode == 0, good_ref.stdout + good_ref.stderr
    good_sha = _run_checker(
        repo,
        env,
        "--scope",
        "docs",
        "--base-ref",
        base_sha,
        "--message",
        "docs: 完整SHA基线示例",
    )
    assert good_sha.returncode == 0, good_sha.stdout + good_sha.stderr
    assert f"基线：{base_sha} @ {base_sha}" in good_sha.stdout
    assert _snapshot(repo, env) == before


def test_negative_explicit_base_cannot_bypass_fixed_main(tmp_path: Path) -> None:
    repo, old_main, env = _init_repo(tmp_path / "stale", branch="main")
    _git(repo, env, "switch", "-c", "feat/123-old-main")
    _git(repo, env, "switch", "main")
    (repo / "README.md").write_text("主线前移\n", encoding="utf-8")
    _git(repo, env, "add", "README.md")
    _git(repo, env, "commit", "-m", "docs: 主线前移示例")
    new_main = _git(repo, env, "rev-parse", "HEAD").stdout.strip()
    _git(repo, env, "update-ref", "refs/remotes/origin/main", new_main)
    _git(repo, env, "update-ref", "refs/remotes/origin/old-main", old_main)
    _git(repo, env, "switch", "feat/123-old-main")
    _stage_file(repo, env, "docs/note.md", "基于旧主线暂存\n")

    default_result = _run_checker(
        repo, env, "--scope", "docs", "--message", "docs: 默认基线落后示例"
    )
    default_output = default_result.stdout + default_result.stderr
    assert default_result.returncode == 1, default_output
    assert "基线落后" in default_output
    assert "结果：PASS" not in default_output

    old_sha_result = _run_checker(
        repo,
        env,
        "--scope",
        "docs",
        "--base-ref",
        old_main,
        "--message",
        "docs: 显式旧SHA主线祖先示例",
    )
    old_sha_output = old_sha_result.stdout + old_sha_result.stderr
    assert old_sha_result.returncode == 1, old_sha_output
    assert "基线落后" in old_sha_output
    assert "固定本地主线" in old_sha_output
    assert "结果：PASS" not in old_sha_output

    old_remote_result = _run_checker(
        repo,
        env,
        "--scope",
        "docs",
        "--base-ref",
        "refs/remotes/origin/old-main",
        "--message",
        "docs: 显式旧远端主线祖先示例",
    )
    old_remote_output = old_remote_result.stdout + old_remote_result.stderr
    assert old_remote_result.returncode == 1, old_remote_output
    assert "基线落后" in old_remote_output
    assert "固定本地主线" in old_remote_output
    assert "结果：PASS" not in old_remote_output

    equal_repo, equal_base, equal_env = _init_repo(tmp_path / "equal")
    _stage_file(equal_repo, equal_env, "docs/note.md", "主线等值暂存\n")
    equal_result = _run_checker(
        equal_repo,
        equal_env,
        "--scope",
        "docs",
        "--base-ref",
        equal_base,
        "--message",
        "docs: 显式等值主线正例",
    )
    equal_output = equal_result.stdout + equal_result.stderr
    assert equal_result.returncode == 0, equal_output
    assert "结果：PASS" in equal_output

    missing_repo, missing_base, missing_env = _init_repo(tmp_path / "missing", origin_main=False)
    _stage_file(missing_repo, missing_env, "docs/note.md", "缺失主线暂存\n")
    missing_result = _run_checker(
        missing_repo,
        missing_env,
        "--scope",
        "docs",
        "--base-ref",
        missing_base,
        "--message",
        "docs: 缺失主线显式基线拒绝",
    )
    missing_output = missing_result.stdout + missing_result.stderr
    assert missing_result.returncode == 2, missing_output
    assert "缺少固定主线" in missing_output
    assert "refs/remotes/origin/main" in missing_output
    assert "离线边界" in missing_output
    assert "结果：PASS" not in missing_output


def test_end_recheck_detects_fixed_main_advance(tmp_path: Path) -> None:
    repo, base_sha, env = _init_repo(tmp_path, branch="feat/123-main-advance")
    _stage_file(repo, env, "docs/note.md", "主线中途前移暂存\n")
    module = _load_checker_module()
    head_ref = "refs/heads/feat/123-main-advance"
    head_sha = _git(repo, env, "rev-parse", "HEAD").stdout.strip()
    _, manifest_digest = module._staged_manifest(repo, head_sha)
    _git(repo, env, "switch", "main")
    (repo / "README.md").write_text("主线再次前移\n", encoding="utf-8")
    _git(repo, env, "add", "README.md")
    _git(repo, env, "commit", "-m", "docs: 主线中途前移示例")
    new_main = _git(repo, env, "rev-parse", "HEAD").stdout.strip()
    _git(repo, env, "switch", "feat/123-main-advance")
    _git(repo, env, "update-ref", "refs/remotes/origin/main", new_main)
    with pytest.raises(module.CheckError, match="固定本地主线"):
        module._verify_unchanged(
            repo,
            head_ref=head_ref,
            head_sha=head_sha,
            base_ref=base_sha,
            base_ref_sha=base_sha,
            main_ref="refs/remotes/origin/main",
            main_sha=base_sha,
            manifest_digest=manifest_digest,
        )


@pytest.mark.parametrize(
    "relative",
    (".ENV.LOCAL", "FOO.ENV", "DATA.SQLITE3", "DATA.SQLITE3-WAL", "DATA.DB-SHM", "CERT.PEM"),
)
def test_negative_case_insensitive_sensitive_paths(tmp_path: Path, relative: str) -> None:
    repo, _base_sha, env = _init_repo(tmp_path)
    _stage_file(repo, env, relative, "内容\n")
    before = _snapshot(repo, env)
    result = _run_checker(
        repo, env, "--scope", relative, "--message", "chore(security): 敏感路径大小写示例"
    )
    output = result.stdout + result.stderr
    assert result.returncode == 1, output
    assert relative in output
    assert "禁止提交" in output
    assert _snapshot(repo, env) == before


def test_negative_template_assignments_full_scan_and_exact_placeholder(
    tmp_path: Path,
) -> None:
    repo, _base_sha, env = _init_repo(tmp_path)
    sentinel_one = _sentinel("SENTINEL")
    sentinel_two = _sentinel("SECOND")
    line_three = (
        _assignment("SERVICE_API_KEY", "your-service-api-key").rstrip("\n")
        + " "
        + _assignment("OTHER_TOKEN", sentinel_two).rstrip("\n")
        + "\n"
    )
    content = (
        _assignment("SERVICE_API_KEY", "your-service-api-key")
        + _assignment("SERVICE_API_KEY", sentinel_one)
        + line_three
        + _assignment("OPENAI_API_KEY", "your-openai-api-key" + sentinel_one)
    )
    _stage_file(repo, env, ".env.example", content)
    before = _snapshot(repo, env)
    result = _run_checker(
        repo, env, "--scope", ".env.example", "--message", "docs: 模板赋值精确占位测试"
    )
    output = result.stdout + result.stderr
    assert result.returncode == 1, output
    for line_no in (2, 3, 4):
        assert f".env.example:{line_no}" in output
    assert ".env.example:1" not in output
    assert "内容已隐去" in output
    assert sentinel_one not in output
    assert sentinel_two not in output
    assert _snapshot(repo, env) == before


def test_positive_template_full_assignment_placeholders_empty_and_comments(
    tmp_path: Path,
) -> None:
    repo, _base_sha, env = _init_repo(tmp_path, branch="docs/123-template-positive")
    lines = [
        _env_line("SERVICE_API_KEY", "your-service-api-key"),
        _env_line("SERVICE_API_KEY", ""),
        _env_line("SERVICE_API_KEY", '""'),
        _env_line("SERVICE_API_KEY", "dummy", " # 尾注释"),
        _env_line("SERVICE_API_KEY", '"dummy"', " # 引号纯占位尾注释"),
        _env_line("OTHER_TOKEN", "your-token")
        + " "
        + _env_line("SERVICE_API_KEY", "dummy")
        + " # 多赋值",
        _env_line("SERVICE_API_KEY", "<your-token>"),
        _env_line("SERVICE_API_KEY", "${API_KEY}"),
        _env_line("SERVICE_API_KEY", '"{{API_KEY}}"'),
    ]
    _stage_file(repo, env, ".env.example", "\n".join(lines) + "\n")
    before = _snapshot(repo, env)
    result = _run_checker(
        repo,
        env,
        "--scope",
        ".env.example",
        "--message",
        "docs: 模板完整赋值正例",
    )
    output = result.stdout + result.stderr
    assert result.returncode == 0, output
    assert "结果：PASS" in output
    assert "your-service-api-key" not in output
    assert "{{API_KEY}}" not in output
    assert _snapshot(repo, env) == before


def test_negative_template_full_assignment_quoted_extra_and_multi_cases(
    tmp_path: Path,
) -> None:
    repo, _base_sha, env = _init_repo(tmp_path, branch="docs/123-template-negative")
    sentinel = _sentinel("MULTI")
    lines = [
        _env_line("SERVICE_API_KEY", "your-service-api-key"),
        _env_line("SERVICE_API_KEY", '"dummy extra"'),
        _env_line("SERVICE_API_KEY", ""),
        _env_line("SERVICE_API_KEY", '""'),
        _env_line("SERVICE_API_KEY", "dummy", " # 尾注释"),
        _env_line("SERVICE_API_KEY", '"dummy"', " # 尾注释"),
        _env_line("SERVICE_API_KEY", "dummy extra", " # 尾注释"),
        _env_line("SERVICE_API_KEY", '"dummy extra"', " # 尾注释"),
        _env_line("OTHER_TOKEN", "your-token") + " " + _env_line("SERVICE_API_KEY", "dummy"),
        _env_line("OTHER_TOKEN", "dummy") + " " + _env_line("SERVICE_API_KEY", ""),
        _env_line("OTHER_TOKEN", "dummy") + " " + _env_line("SERVICE_API_KEY", sentinel),
        _env_line("OTHER_TOKEN", '"dummy extra"') + " " + _env_line("SERVICE_API_KEY", "dummy"),
        _env_line("SERVICE_API_KEY", "'dummy extra'"),
    ]
    _stage_file(repo, env, ".env.example", "\n".join(lines) + "\n")
    before = _snapshot(repo, env)
    result = _run_checker(
        repo,
        env,
        "--scope",
        ".env.example",
        "--message",
        "docs: 模板完整赋值反例",
    )
    output = result.stdout + result.stderr
    assert result.returncode == 1, output
    for line_no in (2, 7, 8, 11, 12, 13):
        assert f".env.example:{line_no} " in output
    for line_no in (1, 3, 4, 5, 6, 9, 10):
        assert f".env.example:{line_no} " not in output
    assert "内容已隐去" in output
    assert "dummy extra" not in output
    assert sentinel not in output
    assert _snapshot(repo, env) == before


def test_type_declarations_excluded_but_values_config_templates_and_high_confidence_kept(
    tmp_path: Path,
) -> None:
    repo, _base_sha, env = _init_repo(tmp_path / "pure", branch="docs/123-type-pure")
    ts_pure = (
        "\n".join(
            [
                _type_alias("Token", "string"),
                "export interface Credentials {",
                "  " + _typed_line("token", "string") + ";",
                "  " + _typed_line("password", "string") + ";",
                "  " + _typed_line("apiKey", "string") + ";",
                "  " + _typed_line("clientSecret", "string") + ";",
                "  " + _typed_line("tokenOptional", "string", optional=True) + ";",
                "}",
                "export class CredentialsClass {",
                "  " + _typed_line("token", "string") + ";",
                "}",
                "declare " + _typed_line("token", "string", ts=True) + ";",
            ]
        )
        + "\n"
    )
    py_pure = (
        "\n".join(
            [
                "from typing import Optional",
                _typed_line("token", "str"),
                _typed_line("password", "str"),
                _typed_line("api_key", "str"),
                _typed_line("secret", "bytes"),
                _typed_line("client_secret", "str"),
                _typed_line("password_value", "Optional[str]"),
                "def authenticate(" + _typed_line("token", "str") + "):",
                "    pass",
            ]
        )
        + "\n"
    )
    _stage_file(repo, env, "types/pure.ts", ts_pure)
    _stage_file(repo, env, "types/pure.py", py_pure)
    pure_result = _run_checker(
        repo,
        env,
        "--scope",
        "types/pure.ts",
        "--scope",
        "types/pure.py",
        "--message",
        "docs: 纯类型声明不误报示例",
    )
    pure_output = pure_result.stdout + pure_result.stderr
    assert pure_result.returncode == 0, pure_output
    assert "敏感信息检测：PASS" in pure_output
    assert "assignment-secret" not in pure_output
    assert "结果：PASS" in pure_output

    config_ts = (
        "\n".join(
            [
                "export const config = {",
                "  " + _field("token", '"real-value"') + ",",
                "  " + _field("password", '"dummy"') + ",",
                "  " + _field("apiKey", '"real-key"') + ",",
                _typed_assign("token", "string", '"real-value"', ts=True),
                _typed_assign("password", "string", '"dummy"', ts=True),
                _type_alias("Leak", '"' + SYNTHETIC_SAMPLE + '"'),
                "};",
            ]
        )
        + "\n"
    )
    _stage_file(repo, env, "types/config.ts", config_ts)
    config_ts_result = _run_checker(
        repo,
        env,
        "--scope",
        "types/config.ts",
        "--message",
        "docs: 带值配置与高置信规则保持示例",
    )
    config_ts_output = config_ts_result.stdout + config_ts_result.stderr
    assert config_ts_result.returncode == 1, config_ts_output
    for line_no in (2, 4, 5, 7):
        assert f"types/config.ts:{line_no} " in config_ts_output
    for line_no in (3, 6):
        assert f"types/config.ts:{line_no} " not in config_ts_output
    assert "github-token" in config_ts_output
    assert "assignment-secret" in config_ts_output
    assert "内容已隐去" in config_ts_output
    assert "real-value" not in config_ts_output
    assert "real-key" not in config_ts_output
    assert SYNTHETIC_SAMPLE not in config_ts_output

    config_py = (
        "\n".join(
            [
                "from typing import Optional",
                _env_line("password", '"real-password"'),
                _typed_assign("token", "str", '"real-token"'),
                _typed_assign("token", "str", '"dummy"'),
                _typed_assign("password_value", "Optional[str]", "None"),
            ]
        )
        + "\n"
    )
    _stage_file(repo, env, "types/config.py", config_py)
    config_py_result = _run_checker(
        repo,
        env,
        "--scope",
        "types/config.py",
        "--message",
        "docs: Python 带值与默认占位保持示例",
    )
    config_py_output = config_py_result.stdout + config_py_result.stderr
    assert config_py_result.returncode == 1, config_py_output
    for line_no in (2, 3):
        assert f"types/config.py:{line_no} " in config_py_output
    for line_no in (4, 5):
        assert f"types/config.py:{line_no} " not in config_py_output
    assert "real-password" not in config_py_output
    assert "real-token" not in config_py_output


@pytest.mark.parametrize(
    ("name", "value", "expected_rc"),
    (
        ("password", '"dummy"', 0),
        ("token", '"dummy"', 0),
        ("password", '"fixture-only"', 1),
        ("token", '"fixture-only"', 1),
    ),
)
def test_ts_typed_assignment_four_cell_independent_validation(
    tmp_path: Path, name: str, value: str, expected_rc: int
) -> None:
    repo, _base_sha, env = _init_repo(tmp_path, branch="docs/123-ts-four-cell")
    line = "export " + _typed_assign(name, "string", value, ts=True)
    _stage_file(repo, env, "types/sample.ts", line + "\n")
    result = _run_checker(
        repo,
        env,
        "--scope",
        "types/sample.ts",
        "--message",
        "docs: 类型四格独立样例",
    )
    output = result.stdout + result.stderr
    if expected_rc == 0:
        assert result.returncode == 0, output
        assert "敏感信息检测：PASS" in output
        assert "结果：PASS" in output
    else:
        assert result.returncode == 1, output
        assert "敏感信息检测：FAIL" in output
        assert "types/sample.ts:1 " in output
        assert "assignment-secret" in output
    assert value.strip('"') not in output


def test_ts_single_line_class_initializers_checked_per_assignment(
    tmp_path: Path,
) -> None:
    cases = (
        (
            "class-dummy",
            "export class Config { " + _property_init("token", "string", '"dummy"') + " }",
            0,
        ),
        (
            "class-fixture-only",
            "export class Config { " + _property_init("token", "string", '"fixture-only"') + " }",
            1,
        ),
        (
            "class-two-fields",
            "export class Config { "
            + _property_init("token", "string", '"dummy"')
            + " "
            + _property_init("password", "string", '"fixture-only"')
            + " }",
            1,
        ),
        (
            "class-pure",
            "export class Config { " + _typed_line("token", "string") + "; }",
            0,
        ),
    )
    for label, line, expected_rc in cases:
        repo, _base_sha, env = _init_repo(tmp_path / label, branch="docs/123-ts-class-line")
        _stage_file(repo, env, "types/class-config.ts", line + "\n")
        result = _run_checker(
            repo,
            env,
            "--scope",
            "types/class-config.ts",
            "--message",
            "docs: 单行类初始化样例",
        )
        output = result.stdout + result.stderr
        if expected_rc == 0:
            assert result.returncode == 0, (label, output)
            assert "敏感信息检测：PASS" in output, (label, output)
            assert "结果：PASS" in output, (label, output)
        else:
            assert result.returncode == 1, (label, output)
            assert "敏感信息检测：FAIL" in output, (label, output)
            assert "types/class-config.ts:1 " in output, (label, output)
            assert "assignment-secret" in output, (label, output)
        assert "fixture-only" not in output, (label, output)
        assert '"dummy"' not in output, (label, output)


def test_python_same_line_placeholder_does_not_skip_later_assignment(
    tmp_path: Path,
) -> None:
    cases = (
        (
            "placeholder-then-assignment",
            _typed_assign("token", "str", '"dummy"')
            + "; "
            + _env_line("password", '"fixture-only"'),
            1,
        ),
        (
            "placeholder-then-annotated",
            _typed_assign("token", "str", '"dummy"')
            + "; "
            + _typed_assign("password", "str", '"fixture-only"'),
            1,
        ),
        (
            "reversed-assignment-then-placeholder",
            _env_line("password", '"fixture-only"')
            + "; "
            + _typed_assign("token", "str", '"dummy"'),
            1,
        ),
        (
            "reversed-annotated-then-placeholder",
            _typed_assign("password", "str", '"fixture-only"')
            + "; "
            + _typed_assign("token", "str", '"dummy"'),
            1,
        ),
        (
            "both-placeholders",
            _typed_assign("token", "str", '"dummy"')
            + "; "
            + _typed_assign("password", "str", '"dummy"'),
            0,
        ),
        (
            "pure-annotation-then-assignment",
            _typed_line("token", "str") + "; " + _env_line("password", '"fixture-only"'),
            1,
        ),
    )
    for label, line, expected_rc in cases:
        repo, _base_sha, env = _init_repo(tmp_path / label, branch="docs/123-py-same-line")
        _stage_file(repo, env, "types/sample.py", line + "\n")
        result = _run_checker(
            repo,
            env,
            "--scope",
            "types/sample.py",
            "--message",
            "docs: Python 同行多赋值样例",
        )
        output = result.stdout + result.stderr
        if expected_rc == 0:
            assert result.returncode == 0, (label, output)
            assert "敏感信息检测：PASS" in output, (label, output)
            assert "结果：PASS" in output, (label, output)
        else:
            assert result.returncode == 1, (label, output)
            assert "敏感信息检测：FAIL" in output, (label, output)
            assert "types/sample.py:1 " in output, (label, output)
            assert "assignment-secret" in output, (label, output)
        assert "fixture-only" not in output, (label, output)
        assert '"dummy"' not in output, (label, output)


def _py_call(name: str, *arguments: str) -> str:
    return name + "(" + ", ".join(arguments) + ")"


def _py_kwarg(name: str, value: str) -> str:
    return name + "=" + value


def _py_binary(left: str, operator: str, right: str) -> str:
    return left + " " + operator + " " + right


def _py_function(name: str, *body_lines: str) -> str:
    body = "\n".join("    " + line for line in body_lines)
    return "def " + name + "():\n" + body + "\n"


def _py_value(text: str) -> str:
    return '"' + text + '"'


def _run_python_gate_case(
    tmp_path: Path,
    name: str,
    content: str,
    *,
    compile_valid: bool = True,
) -> tuple[int, str]:
    if compile_valid:
        compile(content, "probe.py", "exec")
    repo, _base_sha, env = _init_repo(tmp_path / name, branch="fix/python-gate")
    _stage_file(repo, env, "probe.py", content)
    result = _run_checker(
        repo,
        env,
        "--scope",
        "probe.py",
        "--message",
        "test: Python 门禁正负例",
    )
    return result.returncode, result.stdout + result.stderr


def test_python_gate_issue18_core_positive_and_negative_cases(tmp_path: Path) -> None:
    exact_value = '"placeholder"'
    template_value = '"<synthetic-template-placeholder>"'
    bad_value = '"not-a-placeholder"'
    fixture = "_FIXTURE_VALUE"
    cases = (
        (
            "P1_python_comparison",
            _py_function("check", "return " + _py_binary("limit_tokens", "==", "16_384")),
            0,
            None,
            [],
        ),
        (
            "P2_budget_verified_int_args",
            _py_function("configure_limits", "pass")
            + "\n"
            + _py_call(
                "configure_limits",
                _py_kwarg("max_context_tokens", "131_072"),
                _py_kwarg("max_output_tokens", "32_768"),
            )
            + "\n",
            0,
            None,
            [],
        ),
        (
            "P3_reference_exact_placeholder",
            _assignment(fixture, exact_value)
            + "\n"
            + _py_function("configure", "pass")
            + "\n"
            + _py_call("configure", _py_kwarg("service_secret", fixture))
            + "\n",
            0,
            None,
            [],
        ),
        (
            "P4_reference_template_placeholder",
            _assignment(fixture, template_value)
            + "\n"
            + _py_function("configure", "pass")
            + "\n"
            + _py_call("configure", _py_kwarg("service_secret", fixture))
            + "\n",
            0,
            None,
            [],
        ),
        (
            "P5_direct_exact_placeholder_arg",
            _py_function("configure", "pass")
            + "\n"
            + _py_call("configure", _py_kwarg("service_secret", exact_value))
            + "\n",
            0,
            None,
            [],
        ),
        (
            "P6_direct_template_placeholder_arg",
            _py_function("configure", "pass")
            + "\n"
            + _py_call("configure", _py_kwarg("service_secret", template_value))
            + "\n",
            0,
            None,
            [],
        ),
        (
            "N1_non_placeholder_binding",
            _assignment(fixture, bad_value)
            + "\n"
            + _py_function("configure", "pass")
            + "\n"
            + _py_call("configure", _py_kwarg("service_secret", fixture))
            + "\n",
            1,
            "assignment-secret",
            [6],
        ),
        (
            "N2_unknown_source_reference",
            _py_function("configure", "pass")
            + "\n"
            + _py_call("configure", _py_kwarg("service_secret", "EXTERNAL_FIXTURE_VALUE"))
            + "\n",
            1,
            "assignment-secret",
            [4],
        ),
        (
            "N3_rebound_binding",
            _assignment(fixture, exact_value)
            + _assignment(fixture, '"fake"')
            + "\n"
            + _py_function("configure", "pass")
            + "\n"
            + _py_call("configure", _py_kwarg("service_secret", fixture))
            + "\n",
            1,
            "assignment-secret",
            [7],
        ),
        (
            "N4_nearby_budget_field",
            _py_function("configure_limits", "pass")
            + "\n"
            + _py_call(
                "configure_limits",
                _py_kwarg("max_context_tokens_nearby", "131_072"),
            )
            + "\n",
            1,
            "assignment-secret",
            [4],
        ),
        (
            "N5_budget_non_integer",
            _py_function("configure_limits", "pass")
            + "\n"
            + _py_call(
                "configure_limits",
                _py_kwarg("max_context_tokens", '"131072"'),
            )
            + "\n",
            1,
            "assignment-secret",
            [4],
        ),
        (
            "N6_same_line_subsequent_assignment",
            _py_function(
                "run",
                "assert "
                + _py_binary("max_context_tokens", "==", "131_072")
                + "; "
                + _env_line("service_secret", bad_value),
            ),
            1,
            "assignment-secret",
            [2],
        ),
        (
            "N7_high_confidence_secret",
            _py_function(
                "compare",
                "candidate = " + _py_value(SYNTHETIC_SAMPLE),
                "return " + _py_binary("candidate", "==", _py_value("synthetic")),
            ),
            1,
            "github-token",
            [2],
        ),
    )
    positive_count = 0
    negative_count = 0
    for name, content, expected_rc, expected_rule, expected_lines in cases:
        returncode, output = _run_python_gate_case(tmp_path, name, content)
        assert returncode == expected_rc, (name, output)
        if expected_rc == 0:
            positive_count += 1
            assert "敏感信息检测：PASS" in output, (name, output)
        else:
            negative_count += 1
            assert "敏感信息检测：FAIL" in output, (name, output)
            assert expected_rule in output, (name, output)
            for line_number in expected_lines:
                assert f"probe.py:{line_number} " in output, (name, output)
        assert SYNTHETIC_SAMPLE not in output, (name, output)
        assert bad_value.strip('"') not in output, (name, output)
    assert (positive_count, negative_count) == (6, 7)


def test_python_gate_issue18_boundary_positives(tmp_path: Path) -> None:
    exact_value = '"placeholder"'
    template_value = '"<synthetic-template-placeholder>"'
    fixture = "_FIXTURE_VALUE"
    second_fixture = "_SECOND_FIXTURE"
    cases = {
        "comparison_operators": _py_function(
            "check",
            "return " + _py_binary("reserved_output_tokens", ">=", "0"),
            "return " + _py_binary("limit_tokens", "!=", "0"),
            "return " + _py_binary("limit_tokens", "<=", "16_384"),
        ),
        "typed_reference": (
            _assignment(fixture, exact_value)
            + "\n"
            + _typed_assign("_audit_secret", "str", fixture)
            + "\n"
        ),
        "typed_binding_reference": (
            _typed_assign(fixture, "str", exact_value)
            + "\n"
            + _py_call("configure", _py_kwarg("service_secret", fixture))
            + "\n"
        ),
        "reference_inside_try_bare_except": (
            _assignment(fixture, exact_value)
            + "try:\n"
            + "    "
            + _py_call("configure", _py_kwarg("service_secret", fixture))
            + "\n"
            + "except:\n"
            + "    pass\n"
        ),
        "multiline_call_and_repeated_refs": (
            _assignment(fixture, exact_value)
            + _assignment(second_fixture, template_value)
            + "\n"
            + "configure(\n"
            + "    "
            + _py_kwarg("admin_secret", fixture)
            + ",\n"
            + "    "
            + _py_kwarg("max_context_tokens", "131_072")
            + ",\n"
            + "    "
            + _py_kwarg("password", second_fixture)
            + ",\n"
            + "    "
            + _py_kwarg("service_secret", fixture)
            + ",\n"
            + ")\n"
        ),
        "local_same_scope": (
            "def check_local():\n"
            + "    "
            + _assignment(fixture, exact_value).rstrip("\n")
            + "\n"
            + "    "
            + _py_call("configure", _py_kwarg("service_secret", fixture))
            + "\n"
        ),
        "spaced_keyword_reference": (
            _assignment(fixture, exact_value)
            + "\n"
            + "configure("
            + "service_secret"
            + " = "
            + fixture
            + ")\n"
        ),
        "same_line_repeated_refs": (
            _assignment(fixture, exact_value)
            + "\n"
            + _py_call("configure", _py_kwarg("service_secret", fixture))
            + "; "
            + _py_call("configure", _py_kwarg("service_secret", fixture))
            + "\n"
        ),
    }
    for name, content in cases.items():
        returncode, output = _run_python_gate_case(tmp_path, name, content)
        assert returncode == 0, (name, output)
        assert "敏感信息检测：PASS" in output, (name, output)
        assert "assignment-secret" not in output, (name, output)


def test_python_gate_issue18_boundary_negatives(tmp_path: Path) -> None:
    exact_value = '"placeholder"'
    bad_value = '"not-a-placeholder"'
    fixture = "_FIXTURE_VALUE"
    cases = {
        "budget_invalid_value_types": (
            _py_call("configure", _py_kwarg("max_context_tokens", "131_072.0"))
            + "\n"
            + _py_call("configure", _py_kwarg("max_output_tokens", "True"))
            + "\n"
            + _py_call("configure", _py_kwarg("max_context_tokens", "-1"))
            + "\n",
            [1, 2, 3],
        ),
        "budget_non_argument_contexts": (
            "def configure("
            + _py_kwarg("max_context_tokens", "131_072")
            + "):\n"
            + "    pass\n"
            + _assignment("max_context_tokens", "131_072"),
            [1, 3],
        ),
        "reference_sibling_scope": (
            "def first():\n"
            + "    "
            + _assignment(fixture, exact_value).rstrip("\n")
            + "\n"
            + "\n"
            + "def second():\n"
            + "    "
            + _py_call("configure", _py_kwarg("service_secret", fixture))
            + "\n",
            [5],
        ),
        "reference_non_simple_expression": (
            _assignment(fixture, exact_value)
            + "\n"
            + _py_call(
                "configure",
                _py_kwarg("service_secret", fixture + " + " + _py_value("")),
            )
            + "\n",
            [3],
        ),
        "reference_import_binding": (
            "from module import "
            + fixture
            + "\n"
            + _py_call("configure", _py_kwarg("service_secret", fixture))
            + "\n",
            [2],
        ),
        "reference_then_later_assignment_same_line": (
            _assignment(fixture, exact_value)
            + "\n"
            + _py_call("configure", _py_kwarg("service_secret", fixture))
            + "; "
            + _env_line("password", bad_value)
            + "\n",
            [3],
        ),
        "budget_then_later_assignment_same_line": (
            _py_call("configure_limits", _py_kwarg("max_context_tokens", "131_072"))
            + "; "
            + _env_line("password", bad_value)
            + "\n",
            [1],
        ),
        "reference_bad_template_binding": (
            _assignment(fixture, '"<not a placeholder>"')
            + "\n"
            + _py_call("configure", _py_kwarg("service_secret", fixture))
            + "\n",
            [3],
        ),
        "wildcard_import_override": (
            "from synthetic_module import *\n"
            + _assignment(fixture, exact_value)
            + _py_call("configure", _py_kwarg("service_secret", fixture))
            + "\n",
            [3],
        ),
        "wildcard_import_after_use": (
            _assignment(fixture, exact_value)
            + _py_call("configure", _py_kwarg("service_secret", fixture))
            + "\n"
            + "from synthetic_module import *\n",
            [2],
        ),
        "conditional_if_binding": (
            "if condition:\n"
            + "    "
            + _assignment(fixture, exact_value).rstrip("\n")
            + "\n"
            + _py_call("configure", _py_kwarg("service_secret", fixture))
            + "\n",
            [3],
        ),
        "conditional_try_binding": (
            "try:\n"
            + "    "
            + _assignment(fixture, exact_value).rstrip("\n")
            + "\n"
            + "except Exception:\n"
            + "    pass\n"
            + _py_call("configure", _py_kwarg("service_secret", fixture))
            + "\n",
            [5],
        ),
        "use_before_binding": (
            _py_call("configure", _py_kwarg("service_secret", fixture))
            + "\n"
            + _assignment(fixture, exact_value),
            [1],
        ),
        "local_use_before_binding": (
            "def check_order():\n"
            + "    "
            + _py_call("configure", _py_kwarg("service_secret", fixture))
            + "\n"
            + "    "
            + _assignment(fixture, exact_value).rstrip("\n")
            + "\n",
            [2],
        ),
    }
    for name, (content, expected_lines) in cases.items():
        returncode, output = _run_python_gate_case(tmp_path, name, content)
        assert returncode == 1, (name, output)
        assert "敏感信息检测：FAIL" in output, (name, output)
        assert "assignment-secret" in output, (name, output)
        for line_number in expected_lines:
            assert f"probe.py:{line_number} " in output, (name, output)
        assert bad_value.strip('"') not in output, (name, output)


def test_python_gate_issue18_comparison_requires_real_ast_sites(tmp_path: Path) -> None:
    bad_value = '"not-a-placeholder"'
    parse_failure_content = (
        _py_function(
            "check",
            "return " + _py_binary("reserved_output_tokens", "==", "16_384"),
        )
        + ")\n"
    )
    string_similar_content = (
        "label = " + _py_value(_py_binary("reserved_output_tokens", "==", "16_384")) + "\n"
    )
    valid_then_assignment_content = (
        "assert "
        + _py_binary("max_context_tokens", "==", "131_072")
        + "; "
        + _env_line("password", bad_value)
        + "\n"
    )
    cases = (
        ("parse_failure", parse_failure_content, False, 2),
        ("string_similar_text", string_similar_content, True, 1),
        ("valid_then_assignment", valid_then_assignment_content, True, 1),
    )
    for name, content, compile_valid, expected_line in cases:
        returncode, output = _run_python_gate_case(
            tmp_path,
            name,
            content,
            compile_valid=compile_valid,
        )
        assert returncode == 1, (name, output)
        assert "敏感信息检测：FAIL" in output, (name, output)
        assert "assignment-secret" in output, (name, output)
        assert f"probe.py:{expected_line} " in output, (name, output)
        assert bad_value.strip('"') not in output, (name, output)


def _typed_parameter(name: str, typ: str, default: str = "") -> str:
    rendered = name + ": " + typ
    if default:
        rendered += " = " + default
    return rendered


def _method_signature(inner: str) -> str:
    return (
        "  setup(displayName: string, "
        + inner
        + ", options: IdempotencyOptions = {}): Promise<LocalSetupResult> {"
    )


def test_ts_method_parameter_signature_allowed_and_literal_default_rejected(
    tmp_path: Path,
) -> None:
    cases = (
        (
            "original-signature",
            _method_signature(_typed_parameter("setupSecret", "string")),
            0,
        ),
        (
            "placeholder-default",
            _method_signature(_typed_parameter("setupSecret", "string", "'dummy'")),
            0,
        ),
        (
            "literal-default",
            _method_signature(_typed_parameter("setupSecret", "string", "'fixture-only'")),
            1,
        ),
    )
    for label, line, expected_rc in cases:
        repo, _base_sha, env = _init_repo(tmp_path / label, branch="docs/123-ts-method")
        _stage_file(
            repo,
            env,
            "frontend/src/services/v2/auth.ts",
            line + "\n",
        )
        result = _run_checker(
            repo,
            env,
            "--scope",
            "frontend/src/services/v2/auth.ts",
            "--message",
            "docs: 方法参数类型签名正反例",
        )
        output = result.stdout + result.stderr
        if expected_rc == 0:
            assert result.returncode == 0, (label, output)
            assert "敏感信息检测：PASS" in output, (label, output)
            assert "assignment-secret" not in output, (label, output)
            assert "结果：PASS" in output, (label, output)
        else:
            assert result.returncode == 1, (label, output)
            assert "敏感信息检测：FAIL" in output, (label, output)
            assert "frontend/src/services/v2/auth.ts:1 " in output, (label, output)
            assert "assignment-secret" in output, (label, output)
        assert "fixture-only" not in output, (label, output)
        assert "dummy" not in output, (label, output)


def test_ts_type_declaration_same_line_trailing_assignment_checked(
    tmp_path: Path,
) -> None:
    multiline = (
        "interface Info {\n"
        "  "
        + _typed_line("token", "string")
        + ";\n"
        + "} "
        + _typed_assign("password", "string", "'fixture-only'", ts=True)
        + "\n"
    )
    cases = (
        (
            "type-block-real",
            "type Info = { token: string }; "
            + _typed_assign("password", "string", "'fixture-only'", ts=True)
            + "\n",
            1,
            1,
        ),
        (
            "type-block-dummy",
            "type Info = { token: string }; "
            + _typed_assign("password", "string", "'dummy'", ts=True)
            + "\n",
            0,
            1,
        ),
        (
            "export-type-block-real",
            "export type Info = { token: string }; "
            + _typed_assign("password", "string", "'fixture-only'", ts=True)
            + "\n",
            1,
            1,
        ),
        (
            "interface-end-real",
            "interface Info { token: string } "
            + _typed_assign("password", "string", "'fixture-only'", ts=True)
            + "\n",
            1,
            1,
        ),
        (
            "interface-end-dummy",
            "interface Info { token: string } "
            + _typed_assign("password", "string", "'dummy'", ts=True)
            + "\n",
            0,
            1,
        ),
        (
            "export-interface-end-real",
            "export interface Info { token: string } "
            + _typed_assign("password", "string", "'fixture-only'", ts=True)
            + "\n",
            1,
            1,
        ),
        (
            "type-alias-real",
            "type Info = string; "
            + _typed_assign("password", "string", "'fixture-only'", ts=True)
            + "\n",
            1,
            1,
        ),
        (
            "type-alias-dummy",
            "type Info = string; " + _typed_assign("password", "string", "'dummy'", ts=True) + "\n",
            0,
            1,
        ),
        ("pure-type-block", "type Info = { token: string };\n", 0, 1),
        ("pure-interface", "interface Info { token: string }\n", 0, 1),
        ("pure-type-alias", "type Info = string;\n", 0, 1),
        ("multiline-type-end-real", multiline, 1, 3),
    )
    for label, content, expected_rc, expected_line in cases:
        repo, _base_sha, env = _init_repo(tmp_path / label, branch="docs/123-ts-block")
        _stage_file(repo, env, "types/same-line.ts", content)
        result = _run_checker(
            repo,
            env,
            "--scope",
            "types/same-line.ts",
            "--message",
            "docs: 类型声明同行余语句正反例",
        )
        output = result.stdout + result.stderr
        if expected_rc == 0:
            assert result.returncode == 0, (label, output)
            assert "敏感信息检测：PASS" in output, (label, output)
            assert "assignment-secret" not in output, (label, output)
            assert "结果：PASS" in output, (label, output)
        else:
            assert result.returncode == 1, (label, output)
            assert "敏感信息检测：FAIL" in output, (label, output)
            assert f"types/same-line.ts:{expected_line} " in output, (label, output)
            assert "assignment-secret" in output, (label, output)
        assert "fixture-only" not in output, (label, output)
        assert "dummy" not in output, (label, output)


def test_ts_type_segment_boundary_checks_same_and_following_assignments(
    tmp_path: Path,
) -> None:
    cases = (
        (
            "same-line-type-then-const",
            _type_alias("T", "string")
            + " "
            + _typed_assign("password", "T", "fixture-only", ts=True)
            + "\n",
            1,
        ),
        (
            "prompt-unclosed-type-then-const",
            "type T = { marker: { };\n"
            + _typed_assign("password", "string", "fixture-only", ts=True)
            + "\n",
            2,
        ),
        (
            "balanced-type-then-const",
            "type T = { marker: { } };\n"
            + _typed_assign("password", "string", "fixture-only", ts=True)
            + "\n",
            2,
        ),
        (
            "multiline-nested-type-then-const",
            "type T = {\n  marker: { };\n};\n"
            + _typed_assign("password", "string", "fixture-only", ts=True)
            + "\n",
            4,
        ),
        (
            "interface-same-line-close-then-const",
            "interface I { "
            + _typed_line("token", "string")
            + "; } "
            + _typed_assign("password", "string", "fixture-only", ts=True)
            + "\n",
            1,
        ),
        (
            "nested-interface-same-line-close-then-const",
            "interface I { nested: { "
            + _typed_line("token", "string")
            + "; }; } "
            + _typed_assign("password", "string", "fixture-only", ts=True)
            + "\n",
            1,
        ),
        (
            "multiline-nested-interface-then-const",
            "interface I {\n  nested: { "
            + _typed_line("token", "string")
            + "; };\n}\n"
            + _typed_assign("password", "string", "fixture-only", ts=True)
            + "\n",
            4,
        ),
        (
            "string-braces-in-type-then-const",
            'type T = { marker: "}{"; other: string; }; '
            + _typed_assign("password", "string", "fixture-only", ts=True)
            + "\n",
            1,
        ),
        (
            "line-comment-brace-in-type-then-const",
            "type T = { marker: string; // }\n  other: string;\n};\n"
            + _typed_assign("password", "string", "fixture-only", ts=True)
            + "\n",
            4,
        ),
        (
            "block-comment-brace-same-line-then-const",
            "type T = { marker: string; /* } */ }; "
            + _typed_assign("password", "string", "fixture-only", ts=True)
            + "\n",
            1,
        ),
        (
            "multiline-block-comment-brace-in-type-then-const",
            "type T = {\n  marker: string; /* } { */\n};\n"
            + _typed_assign("password", "string", "fixture-only", ts=True)
            + "\n",
            4,
        ),
    )
    for label, content, expected_line in cases:
        repo, _base_sha, env = _init_repo(tmp_path / label, branch="docs/123-ts-segment-boundary")
        _stage_file(repo, env, "types/sample.ts", content)
        result = _run_checker(
            repo,
            env,
            "--scope",
            "types/sample.ts",
            "--message",
            "docs: TS 类型段边界反例",
        )
        output = result.stdout + result.stderr
        assert result.returncode == 1, (label, output)
        assert "敏感信息检测：FAIL" in output, (label, output)
        assert f"types/sample.ts:{expected_line} " in output, (label, output)
        assert "assignment-secret" in output, (label, output)
        assert "fixture-only" not in output, (label, output)
        assert "dummy" not in output, (label, output)


def test_ts_type_segment_pure_and_placeholder_positive_controls(
    tmp_path: Path,
) -> None:
    cases = (
        (
            "pure-nested-interface-with-string-comment-braces",
            "interface I {\n  "
            + _typed_line("token", "string")
            + ';\n  nested: { marker: "{ }" /* } */ };\n}\n',
        ),
        (
            "pure-type-alias-nested-string-comment-braces",
            _type_alias("T", "string")
            + '\ntype U = { marker: "{"; nested: { '
            + _typed_line("token", "string")
            + "; }; /* } */ };\n",
        ),
        (
            "type-alias-then-placeholder",
            _type_alias("T", "string")
            + " "
            + _typed_assign("password", "T", '"dummy"', ts=True)
            + "\n",
        ),
        (
            "interface-same-line-close-then-placeholder",
            "interface I { "
            + _typed_line("token", "string")
            + "; } "
            + _typed_assign("password", "string", '"dummy"', ts=True)
            + "\n",
        ),
        (
            "pure-inline-nested-type",
            _type_alias("T", "{ marker: { " + _typed_line("token", "string") + "; } }") + "\n",
        ),
    )
    for label, content in cases:
        repo, _base_sha, env = _init_repo(tmp_path / label, branch="docs/123-ts-segment-positive")
        _stage_file(repo, env, "types/sample.ts", content)
        result = _run_checker(
            repo,
            env,
            "--scope",
            "types/sample.ts",
            "--message",
            "docs: TS 类型段正例",
        )
        output = result.stdout + result.stderr
        assert result.returncode == 0, (label, output)
        assert "敏感信息检测：PASS" in output, (label, output)
        assert "assignment-secret" not in output, (label, output)
        assert "fixture-only" not in output, (label, output)
        assert "dummy" not in output, (label, output)


def test_ts_type_segment_boundary_keeps_high_confidence_rules(tmp_path: Path) -> None:
    repo, _base_sha, env = _init_repo(tmp_path, branch="docs/123-ts-type-high-confidence")
    content = (
        _type_alias("T", "string")
        + " "
        + _typed_assign("password", "T", '"' + SYNTHETIC_SAMPLE + '"', ts=True)
        + "\n"
    )
    _stage_file(repo, env, "types/sample.ts", content)
    result = _run_checker(
        repo,
        env,
        "--scope",
        "types/sample.ts",
        "--message",
        "docs: TS 类型段后高置信规则",
    )
    output = result.stdout + result.stderr
    assert result.returncode == 1, output
    assert "敏感信息检测：FAIL" in output
    assert "github-token" in output
    assert "types/sample.ts:1 " in output
    assert SYNTHETIC_SAMPLE not in output


def test_trace_out_of_scope_and_sensitive_not_read(tmp_path: Path) -> None:
    sentinel = _sentinel("OUTSCOPE")
    repo, _base_sha, env = _init_repo(tmp_path / "scope")
    _stage_file(repo, env, "config/out.txt", sentinel + "\n")
    trace = tmp_path / "trace-scope.json"
    before = _snapshot(repo, env)
    result = _run_checker_traced(
        repo,
        env,
        trace,
        "--scope",
        "docs",
        "--message",
        "docs: 范围外内容未读示例",
    )
    output = result.stdout + result.stderr
    assert result.returncode == 1, output
    assert sentinel not in output
    calls = _git_calls(trace)
    assert calls
    assert all(not _is_content_read_call(call) for call in calls)
    assert _snapshot(repo, env) == before

    sentinel_sensitive = _sentinel("SENSITIVE")
    repo2, _base2, env2 = _init_repo(tmp_path / "sensitive")
    _stage_file(repo2, env2, ".env.local", sentinel_sensitive + "\n")
    trace2 = tmp_path / "trace-sensitive.json"
    before2 = _snapshot(repo2, env2)
    result2 = _run_checker_traced(
        repo2,
        env2,
        trace2,
        "--scope",
        ".env.local",
        "--message",
        "fix(security): 敏感路径内容未读示例",
    )
    output2 = result2.stdout + result2.stderr
    assert result2.returncode == 1, output2
    assert sentinel_sensitive not in output2
    calls2 = _git_calls(trace2)
    assert calls2
    assert all(not _is_content_read_call(call) for call in calls2)
    assert _snapshot(repo2, env2) == before2


def test_trace_oversized_content_not_read(tmp_path: Path) -> None:
    sentinel = _sentinel("OVERSIZED")
    repo, _base_sha, env = _init_repo(tmp_path)
    payload = sentinel.encode() + b"\0" * (1_048_576 + 1)
    _stage_file(repo, env, "assets/large.bin", payload)
    trace = tmp_path / "trace-large.json"
    before = _snapshot(repo, env)
    result = _run_checker_traced(
        repo,
        env,
        trace,
        "--scope",
        "assets/large.bin",
        "--message",
        "chore(assets): 超限文件内容未读示例",
    )
    output = result.stdout + result.stderr
    assert result.returncode == 1, output
    assert "大文件检测：FAIL" in output
    assert sentinel not in output
    calls = _git_calls(trace)
    assert any(call[:2] == ("cat-file", "-s") for call in calls)
    assert all(not _is_content_read_call(call) for call in calls)
    assert _snapshot(repo, env) == before


def test_trace_deleted_old_content_not_read(tmp_path: Path) -> None:
    sentinel = _sentinel("DELETED")
    repo, _base_sha, env = _init_repo(tmp_path)
    _stage_file(repo, env, "docs/old.md", sentinel + "\n")
    _git(repo, env, "commit", "-m", "docs: 添加待删除文档")
    _git(repo, env, "rm", "docs/old.md")
    trace = tmp_path / "trace-deleted.json"
    before = _snapshot(repo, env)
    result = _run_checker_traced(
        repo,
        env,
        trace,
        "--scope",
        "docs",
        "--message",
        "docs: 删除旧内容未读示例",
    )
    output = result.stdout + result.stderr
    assert result.returncode == 0, output
    assert sentinel not in output
    calls = _git_calls(trace)
    assert calls
    assert all(not _is_content_read_call(call) for call in calls)
    assert _snapshot(repo, env) == before


def test_trace_fixed_head_metadata_and_end_recheck(tmp_path: Path) -> None:
    repo, _base_sha, env = _init_repo(tmp_path)
    head_sha = _git(repo, env, "rev-parse", "HEAD").stdout.strip()
    _stage_file(repo, env, "docs/note.md", "内容\n")
    trace = tmp_path / "trace-normal.json"
    result = _run_checker_traced(
        repo,
        env,
        trace,
        "--scope",
        "docs",
        "--message",
        "docs: 固定元数据与末尾重核示例",
    )
    assert result.returncode == 0, result.stdout + result.stderr
    calls = _git_calls(trace)
    diff_index_calls = [call for call in calls if call and call[0] == "diff-index"]
    assert len(diff_index_calls) >= 2
    for call in diff_index_calls:
        assert "--cached" in call
        assert "--raw" in call
        assert "-z" in call
        assert "--no-abbrev" in call
        assert "--no-renames" in call
        assert "--no-ext-diff" in call
        assert "--no-textconv" in call
        assert head_sha in call
        assert "HEAD" not in call
    for call in calls:
        assert "--binary" not in call
        assert "--ext-diff" not in call
        assert "--textconv" not in call
        if call and call[0] == "diff":
            assert "--name-only" in call
            assert "--no-ext-diff" in call
            assert "--no-textconv" in call
            assert "--cached" not in call


def test_fault_injection_enumeration_exit2_and_unchanged(tmp_path: Path) -> None:
    sentinel = _sentinel("ENUM")
    repo, _base_sha, env = _init_repo(tmp_path)
    _stage_file(repo, env, "docs/note.md", sentinel + "\n")
    index = repo / ".git" / "index"
    index.write_bytes(b"corrupt-" + sentinel.encode())
    before = _fs_snapshot(repo)
    result = _run_checker(repo, env, "--scope", "docs", "--message", "docs: 枚举故障注入示例")
    output = result.stdout + result.stderr
    assert result.returncode == 2, output
    assert "结果：PASS" not in output
    assert "失败闭锁" in output
    assert sentinel not in output
    assert _fs_snapshot(repo) == before


def test_fault_injection_content_read_exit2_and_unchanged(tmp_path: Path) -> None:
    sentinel = _sentinel("CONTENT")
    repo, _base_sha, env = _init_repo(tmp_path)
    content = (sentinel + "\n") * 2000
    _stage_file(repo, env, "docs/note.md", content)
    blob_sha, object_path = _blob_object(repo, env, "docs/note.md")
    assert object_path.is_file()
    os.chmod(object_path, stat.S_IREAD | stat.S_IWRITE)
    raw = bytearray(object_path.read_bytes())
    assert len(raw) > 20
    raw[-10] ^= 0xFF
    object_path.write_bytes(bytes(raw))
    size_probe = _git(repo, env, "cat-file", "-s", blob_sha, check=False)
    assert size_probe.returncode == 0
    content_probe = _git(repo, env, "cat-file", "blob", blob_sha, check=False)
    assert content_probe.returncode != 0
    before = _fs_snapshot(repo)
    result = _run_checker(repo, env, "--scope", "docs", "--message", "docs: 内容读取故障注入示例")
    output = result.stdout + result.stderr
    assert result.returncode == 2, output
    assert "结果：PASS" not in output
    assert "失败闭锁" in output
    assert sentinel not in output
    assert _fs_snapshot(repo) == before


def test_negative_conflict_rejected(tmp_path: Path) -> None:
    repo, _base_sha, env = _init_repo(tmp_path)
    readme = repo / "README.md"
    readme.write_text("branch\n", encoding="utf-8")
    _git(repo, env, "add", "README.md")
    _git(repo, env, "commit", "-m", "docs: 分支冲突示例")
    _git(repo, env, "switch", "main")
    readme.write_text("main\n", encoding="utf-8")
    _git(repo, env, "add", "README.md")
    _git(repo, env, "commit", "-m", "docs: 主线冲突示例")
    _git(repo, env, "switch", "feat/123-commit-guard")
    merge = _git(repo, env, "merge", "main", check=False)
    assert merge.returncode != 0
    before = _fs_snapshot(repo)
    result = _run_checker(repo, env, "--scope", "README.md", "--message", "docs: 冲突拒绝示例")
    output = result.stdout + result.stderr
    assert result.returncode == 2, output
    assert "冲突" in output
    assert "结果：PASS" not in output
    assert _fs_snapshot(repo) == before


def test_negative_gitlink_rejected(tmp_path: Path) -> None:
    repo, base_sha, env = _init_repo(tmp_path)
    _git(
        repo,
        env,
        "update-index",
        "--add",
        "--cacheinfo",
        f"160000,{base_sha},vendor/submodule",
    )
    before = _fs_snapshot(repo)
    result = _run_checker(repo, env, "--scope", "vendor", "--message", "chore: gitlink 拒绝示例")
    output = result.stdout + result.stderr
    assert result.returncode == 2, output
    assert "gitlink" in output
    assert "结果：PASS" not in output
    assert _fs_snapshot(repo) == before


def test_parser_rejects_lossy_path_and_unknown_status(monkeypatch) -> None:
    module = _load_checker_module()
    with pytest.raises(module.CheckError, match="有损路径"):
        module._decode_git_path(b"\xffbad")
    with pytest.raises(module.CheckError, match="有损路径"):
        module._decode_git_path(b"bad\x01name")
    oid = "a" * 40
    zero = "0" * 40
    cases = (
        (f":100644 100644 {oid} {oid} X\0docs/a.md\0", "未知状态"),
        (f":100644 100644 {oid} {oid} U\0docs/a.md\0", "冲突"),
        (f":000000 160000 {zero} {oid} A\0vendor/sub\0", "gitlink"),
    )
    for stdout, expected in cases:
        payload = stdout.encode()

        def fake_git(*_args, _payload=payload, **_kwargs):
            return subprocess.CompletedProcess(args=[], returncode=0, stdout=_payload, stderr=b"")

        monkeypatch.setattr(module, "_git", fake_git)
        with pytest.raises(module.CheckError, match=expected):
            module._staged_manifest(Path("/unused"), oid)


def test_end_recheck_detects_index_change(monkeypatch) -> None:
    module = _load_checker_module()
    oid = "a" * 40
    zero = "0" * 40
    raw = f":000000 100644 {zero} {oid} A\0docs/a.md\0".encode()

    def fake_git(*args, **_kwargs):
        if len(args) > 1 and args[1] == "symbolic-ref":
            return subprocess.CompletedProcess(
                args=[], returncode=0, stdout=b"refs/heads/feat/123-test\n", stderr=b""
            )
        if len(args) > 1 and args[1] == "rev-parse":
            return subprocess.CompletedProcess(
                args=[], returncode=0, stdout=(oid + "\n").encode(), stderr=b""
            )
        return subprocess.CompletedProcess(args=[], returncode=0, stdout=raw, stderr=b"")

    monkeypatch.setattr(module, "_git", fake_git)
    with pytest.raises(module.CheckError, match="暂存区发生变化"):
        module._verify_unchanged(
            Path("/unused"),
            head_ref="refs/heads/feat/123-test",
            head_sha=oid,
            base_ref=oid,
            base_ref_sha=oid,
            main_ref="refs/remotes/origin/main",
            main_sha=oid,
            manifest_digest="0" * 64,
        )


def test_end_recheck_detects_branch_switch_at_same_sha(tmp_path: Path) -> None:
    repo, base_sha, env = _init_repo(tmp_path, branch="feat/123-switch-a")
    _stage_file(repo, env, "docs/note.md", "同 SHA 换分支暂存\n")
    _git(repo, env, "branch", "feat/123-switch-b", "HEAD")
    module = _load_checker_module()
    head_ref = "refs/heads/feat/123-switch-a"
    head_sha = _git(repo, env, "rev-parse", "HEAD").stdout.strip()
    _, manifest_digest = module._staged_manifest(repo, head_sha)
    _git(repo, env, "switch", "feat/123-switch-b")
    with pytest.raises(module.CheckError, match="分支引用发生变化"):
        module._verify_unchanged(
            repo,
            head_ref=head_ref,
            head_sha=head_sha,
            base_ref="refs/remotes/origin/main",
            base_ref_sha=base_sha,
            main_ref="refs/remotes/origin/main",
            main_sha=base_sha,
            manifest_digest=manifest_digest,
        )


def test_external_diff_textconv_and_unstaged_content_not_compared(tmp_path: Path) -> None:
    repo, _base_sha, env = _init_repo(tmp_path)
    marker = tmp_path / "external-diff-ran.txt"
    evil = tmp_path / "evil_diff.py"
    evil.write_text(
        f"from pathlib import Path\nPath({str(marker)!r}).write_text('ran')\n",
        encoding="utf-8",
    )
    command = f'"{sys.executable}" "{evil}"'
    _git(repo, env, "config", "diff.external", command)
    _git(repo, env, "config", "diff.evil.textconv", command)
    (repo / ".gitattributes").write_text("*.md diff=evil\n", encoding="utf-8")
    _git(repo, env, "add", ".gitattributes")
    _git(repo, env, "commit", "-m", "chore: 配置外部diff和textconv示例")
    tracked_sentinel = _sentinel("UNSTAGED")
    tracked = repo / "docs" / "tracked.md"
    tracked.parent.mkdir(parents=True, exist_ok=True)
    tracked.write_text("base\n", encoding="utf-8")
    _git(repo, env, "add", "docs/tracked.md")
    _git(repo, env, "commit", "-m", "docs: 添加未暂存内容示例")
    _stage_file(repo, env, "docs/note.md", "暂存文档\n")
    tracked.write_text(tracked_sentinel + "\n", encoding="utf-8")
    untracked = repo / ".env.local"
    untracked_sentinel = _sentinel("UNTRACKED")
    untracked.write_text(untracked_sentinel + "\n", encoding="utf-8")
    trace = tmp_path / "trace-extdiff.json"
    before = _snapshot(repo, env)
    result = _run_checker_traced(
        repo,
        env,
        trace,
        "--scope",
        "docs/note.md",
        "--message",
        "docs: 禁止外部diff与未暂存比较示例",
    )
    output = result.stdout + result.stderr
    assert result.returncode == 0, output
    assert not marker.exists()
    assert tracked_sentinel not in output
    assert untracked_sentinel not in output
    calls = _git_calls(trace)
    assert calls
    for call in calls:
        assert "--binary" not in call
        assert "--ext-diff" not in call
        assert "--textconv" not in call
        assert not (call and call[0] in {"diff", "show"})
    assert _snapshot(repo, env) == before


def test_same_size_unstaged_not_compared_with_positive_staged_control(
    tmp_path: Path,
) -> None:
    """同大小未暂存样本不主动比较；trace2 只核对命令集合/OID，不证明系统调用级零读取。"""

    repo, _base_sha, env = _init_repo(tmp_path, branch="docs/123-same-size-zero-read")
    tracked = repo / "docs" / "unstaged.bin"
    tracked.parent.mkdir(parents=True, exist_ok=True)
    base_payload = b"A" * 64
    tracked.write_bytes(base_payload)
    _git(repo, env, "add", "docs/unstaged.bin")
    _git(repo, env, "commit", "-m", "docs: 添加同大小未暂存样本")
    new_base = _git(repo, env, "rev-parse", "HEAD").stdout.strip()
    _git(repo, env, "update-ref", "refs/remotes/origin/main", new_base)
    _stage_file(repo, env, "docs/staged.md", "暂存文档\n")
    unstaged_payload = b"B" * len(base_payload)
    assert len(unstaged_payload) == len(base_payload)
    tracked.write_bytes(unstaged_payload)
    unstaged_oid = (
        _git(repo, env, "ls-files", "-s", "--", "docs/unstaged.bin").stdout.strip().split()[1]
    )
    staged_oid = _git(repo, env, "ls-files", "-s", "--", "docs/staged.md").stdout.strip().split()[1]
    before = _snapshot(repo, env)
    trace = tmp_path / "trace-same-size.json"
    result = _run_checker_traced(
        repo,
        env,
        trace,
        "--scope",
        "docs/staged.md",
        "--message",
        "docs: 同大小未暂存不主动比较样本",
    )
    output = result.stdout + result.stderr
    assert result.returncode == 0, output
    assert "结果：PASS" in output
    assert "不执行工作区 git diff 内容比较" in output
    assert "不主动比较未暂存业务内容" in output
    assert "不作为暂存校验输入" in output
    assert "未暂存修改" in output
    assert tracked.read_bytes() == unstaged_payload
    assert _snapshot(repo, env) == before
    calls = _git_calls(trace)
    assert calls
    assert not any(call and call[0] in {"diff", "show"} for call in calls)
    content_reads = [call for call in calls if _is_content_read_call(call)]
    assert content_reads
    assert any(staged_oid in call for call in content_reads)
    assert all(unstaged_oid not in call for call in content_reads)

    positive_sentinel = _sentinel("POSITIVE")
    _stage_file(repo, env, "docs/positive.txt", _assignment("POSITIVE_TOKEN", positive_sentinel))
    positive_oid = (
        _git(repo, env, "ls-files", "-s", "--", "docs/positive.txt").stdout.strip().split()[1]
    )
    positive_trace = tmp_path / "trace-positive-control.json"
    positive_result = _run_checker_traced(
        repo,
        env,
        positive_trace,
        "--scope",
        "docs/positive.txt",
        "--message",
        "docs: 阳性暂存读取对照",
    )
    positive_output = positive_result.stdout + positive_result.stderr
    assert positive_result.returncode == 1, positive_output
    assert "敏感信息检测：FAIL" in positive_output
    assert "docs/positive.txt:1" in positive_output
    assert "assignment-secret" in positive_output
    assert positive_sentinel not in positive_output
    positive_calls = _git_calls(positive_trace)
    assert not any(call and call[0] in {"diff", "show"} for call in positive_calls)
    positive_reads = [call for call in positive_calls if _is_content_read_call(call)]
    assert any(positive_oid in call for call in positive_reads)
    assert all(unstaged_oid not in call for call in positive_reads)


def test_docs_document_commit_entry_and_manual_hook_only() -> None:
    assert CHECKER.is_file()
    script = CHECKER.read_text(encoding="utf-8")
    assert "--binary" not in script
    assert "暂存元数据清单 SHA256" in script
    assert "失败闭锁" in script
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
            "显式范围不可缺省",
            "重命名",
            "删除",
            "暂存元数据清单",
            "失败时闭锁",
            "免 Issue",
            "refs/remotes/origin/main",
            "离线边界",
            "不跨目录",
            "递归显式",
            "可信普通文件",
            "拒绝链接",
            "无消息不得完整 PASS",
            "SERVICE_API_KEY",
            "精确占位",
            "独立固定本地",
            "固定主线",
            "旧祖先",
            "不主动比较未暂存业务内容",
            "不作为暂存校验输入",
            "工作区 git diff",
            "TS/Python",
            "实际类型段",
            "继续扫描同行",
            "保护已有修改",
            "不输出秘密",
            "大文件",
            "按模块验证",
            "阶段 SHA 恢复",
            "不自动安装钩子",
        ):
            assert token in content, f"{relative}: missing commit-check token {token}"


def test_python_gate_issue24_placeholder_literals_and_bare_names(tmp_path: Path) -> None:
    positives = {
        "quoted_literal_placeholders": (
            _assignment("service_secret", '"placeholder"')
            + _assignment("service_password", "'password'")
            + _assignment("service_token", '"dummy"')
            + _assignment("service_api_key", '"fake"')
            + _assignment("service_secret_prefixed", 'r"placeholder"')
            + _typed_assign("typed_secret", "str", '"example"')
            + "\n"
            + _py_call(
                "configure", _py_kwarg("service_secret", '"<synthetic-template-placeholder>"')
            )
            + "\n"
        ),
        "compliant_bare_bindings": (
            _assignment("placeholder", '"placeholder"')
            + _assignment("password", "'password'")
            + _assignment("service_secret", "placeholder")
            + _assignment("service_password", "password")
            + _py_call("configure", _py_kwarg("service_secret", "placeholder"))
            + "\n"
            + _typed_assign("typed_secret", "str", "placeholder")
            + "\n"
            + _typed_assign("service_token", "str", "None")
            + "\n"
        ),
    }
    for name, content in positives.items():
        returncode, output = _run_python_gate_case(tmp_path, name, content)
        assert returncode == 0, (name, output)
        assert "敏感信息检测：PASS" in output, (name, output)
        assert "assignment-secret" not in output, (name, output)

    bad_binding = '"not-a-synthetic-placeholder"'
    negatives: dict[str, tuple[str, int]] = {
        "unknown_bare_placeholder": (_assignment("service_secret", "placeholder"), 1),
        "unknown_bare_password": (_assignment("service_password", "password"), 1),
        "unknown_bare_fake": (_assignment("service_secret", "fake"), 1),
        "unknown_bare_example": (_assignment("service_secret", "example"), 1),
        "unknown_bare_keyword": (
            _py_call("configure", _py_kwarg("service_secret", "placeholder")) + "\n",
            1,
        ),
        "unknown_bare_typed": (
            _typed_assign("typed_secret", "str", "placeholder") + "\n",
            1,
        ),
        "nonplaceholder_binding": (
            _assignment("placeholder", bad_binding) + _assignment("service_secret", "placeholder"),
            2,
        ),
        "rebound_binding": (
            _assignment("placeholder", '"placeholder"')
            + _assignment("placeholder", bad_binding)
            + _assignment("service_secret", "placeholder"),
            3,
        ),
        "rebind_after_use": (
            _assignment("placeholder", '"placeholder"')
            + _assignment("service_secret", "placeholder")
            + _assignment("placeholder", bad_binding),
            2,
        ),
        "same_name_parameter_shadow": (
            _assignment("placeholder", '"placeholder"')
            + "def setup(placeholder):\n    "
            + _assignment("service_secret", "placeholder"),
            3,
        ),
        "quoted_then_later_assignment": (
            _env_line("service_secret", '"placeholder"')
            + "; "
            + _env_line("service_password", bad_binding)
            + "\n",
            1,
        ),
        "quoted_expression_not_exact": (
            _assignment("service_secret", '"placeholder" + "suffix"'),
            1,
        ),
    }
    for name, (content, expected_line) in negatives.items():
        returncode, output = _run_python_gate_case(tmp_path, name, content)
        assert returncode == 1, (name, output)
        assert "敏感信息检测：FAIL" in output, (name, output)
        assert "assignment-secret" in output, (name, output)
        assert f"probe.py:{expected_line} " in output, (name, output)
        assert "not-a-synthetic-placeholder" not in output, (name, output)
        assert "suffix" not in output, (name, output)
