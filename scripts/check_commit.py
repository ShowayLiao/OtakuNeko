#!/usr/bin/env python3
"""轻量提交前检查入口（不自动安装 Git 钩子）。

默认只读取当前 Git 暂存区与可选提交信息，不修改工作区、索引或 Git 配置：
- 任务分支与基线：拒绝 main/master、detached HEAD 和不符合 `<area>/<issue>-<slug>`
  的分支；要求当前基线（默认 origin/main，缺失时回退 main）是 HEAD 的祖先且未落后；
- 显式暂存范围：只检查 `git diff --cached` 中显式暂存的文件，可用 `--scope` 限定范围；
- 保护已有修改：不会 `git add -A`、暂存、重置或清理未暂存/未跟踪改动，只报告其存在；
- Conventional Commits 中文：`<type>(<scope>)?: 中文摘要`，允许 `revert`，摘要须含中文；
- 敏感信息与大文件：仅在暂存内容中匹配，不读取被禁止的真实环境/凭据/数据库文件内容，
  输出只给路径、行号与规则名，不输出匹配到的秘密值；默认超过 1 MiB 视为大文件；
- 输出按模块验证建议与阶段 SHA 恢复说明（不写入对象库）。

退出码：0 通过；1 检查不通过；2 用法或 Git 环境错误。本入口不会自动安装或修改钩子。
"""

from __future__ import annotations

import argparse
import fnmatch
import hashlib
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

EXIT_OK = 0
EXIT_VIOLATION = 1
EXIT_ERROR = 2

DEFAULT_MAX_FILE_BYTES = 1_048_576
ALLOWED_TYPES = ("feat", "fix", "docs", "test", "chore", "refactor", "ci", "revert")
TITLE_RE = re.compile(
    r"^(?P<type>feat|fix|docs|test|chore|refactor|ci|revert)"
    r"(?:\((?P<scope>[a-z0-9][a-z0-9._/-]*)\))?"
    r"(?P<breaking>!)?: (?P<summary>\S.*)$"
)
CJK_RE = re.compile(r"[\u4e00-\u9fff]")
BRANCH_RE = re.compile(r"^[a-z0-9][a-z0-9._-]*/[a-z0-9][a-z0-9._-]*$")
ALLOWED_ENV_TEMPLATES = {".env.example", ".env.local.example"}
FORBIDDEN_SUFFIXES = (".sqlite3", ".db", ".db-journal", ".pem", ".key", ".p12", ".pfx")
FORBIDDEN_BASENAMES = {"id_rsa", "id_ed25519", ".netrc", "credentials.json", "cookies.txt"}
SECRET_PATTERNS: tuple[tuple[str, re.Pattern[bytes]], ...] = (
    (
        "private-key",
        re.compile(rb"-----BEGIN (?:RSA |EC |DSA |OPENSSH |ENCRYPTED )?PRIVATE KEY-----"),
    ),
    ("github-token", re.compile(rb"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{36,}\b")),
    ("github-fine-grained-pat", re.compile(rb"\bgithub_pat_[A-Za-z0-9_]{40,}\b")),
    ("aws-access-key", re.compile(rb"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("openai-like-key", re.compile(rb"\bsk-[A-Za-z0-9_-]{20,}\b")),
    ("slack-token", re.compile(rb"\bxox[baprs]-[A-Za-z0-9-]{10,}\b")),
    ("google-api-key", re.compile(rb"\bAIza[0-9A-Za-z_-]{35}\b")),
)
GENERIC_ASSIGNMENT = re.compile(
    rb"(?i)\b(?:api[_-]?key|secret|token|password|passwd)\b\s*[:=]\s*"
    rb"['\"]?([A-Za-z0-9/_+=.-]{16,})['\"]?"
)
PLACEHOLDER_MARKERS = (
    "example",
    "placeholder",
    "your-",
    "change-me",
    "changeme",
    "dummy",
    "replace",
    "fake",
    "test-only",
    "xxx",
)


class CheckError(RuntimeError):
    """Usage or Git environment error (exit 2)."""


@dataclass(frozen=True)
class SecretFinding:
    path: str
    line: int
    rule: str


@dataclass(frozen=True)
class Context:
    root: Path
    branch: str
    base_ref: str
    base_sha: str
    head_sha: str
    staged: tuple[str, ...]
    unstaged: tuple[str, ...]
    untracked: tuple[str, ...]
    staged_digest: str


def _env() -> dict[str, str]:
    env = dict(os.environ)
    env["GIT_OPTIONAL_LOCKS"] = "0"
    env["GIT_PAGER"] = "cat"
    env["GIT_TERMINAL_PROMPT"] = "0"
    return env


def _git(root: Path, *args: str) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        ["git", *args],
        cwd=root,
        capture_output=True,
        check=False,
        env=_env(),
    )


def _git_text(root: Path, *args: str) -> str:
    result = _git(root, *args)
    if result.returncode != 0:
        detail = result.stderr.decode("utf-8", errors="replace").strip()
        raise CheckError(f"git {' '.join(args)} 失败：{detail or result.returncode}")
    return result.stdout.decode("utf-8", errors="replace").strip()


def _git_nul_paths(root: Path, *args: str) -> tuple[str, ...]:
    result = _git(root, *args)
    if result.returncode != 0:
        return ()
    parts = result.stdout.split(b"\0")
    return tuple(part.decode("utf-8", errors="replace") for part in parts if part)


def _resolve_repo_root() -> Path:
    result = subprocess.run(
        ["git", "rev-parse", "--show-toplevel"],
        capture_output=True,
        check=False,
        env=_env(),
    )
    if result.returncode != 0:
        raise CheckError("当前目录不是 Git 仓库")
    return Path(result.stdout.decode("utf-8", errors="replace").strip())


def _resolve_base_ref(root: Path, requested: str | None) -> str:
    if requested:
        _git_text(root, "rev-parse", "--verify", f"{requested}^{{commit}}")
        return requested
    for candidate, full in (
        ("origin/main", "refs/remotes/origin/main"),
        ("main", "refs/heads/main"),
    ):
        check = _git(root, "show-ref", "--verify", "--quiet", full)
        if check.returncode == 0:
            return candidate
    raise CheckError("无法解析基线：需要 origin/main 或 main，或显式传入 --base-ref")


def _normalize_scope(raw: str) -> str:
    value = raw.replace("\\", "/").strip()
    if not value:
        raise CheckError("--scope 不能为空")
    if value.startswith("/") or re.match(r"^[A-Za-z]:/", value):
        raise CheckError(f"--scope 必须是仓库内相对路径：{raw}")
    normalized = PurePosixPath(value).as_posix().rstrip("/")
    if normalized in {"", "."} or normalized.startswith("../") or "/../" in normalized:
        raise CheckError(f"--scope 不能包含仓库外路径：{raw}")
    return normalized.removeprefix("./")


def _matches_scope(path: str, scope: str) -> bool:
    if any(char in scope for char in "*?["):
        return fnmatch.fnmatchcase(path, scope)
    return path == scope or path.startswith(scope + "/")


def _clean_message(text: str, from_file: bool) -> str:
    lines: list[str] = []
    for line in text.splitlines():
        if from_file:
            if line.startswith("#"):
                continue
            if line.strip() == "------------------------ >8 ------------------------":
                break
        lines.append(line)
    return "\n".join(lines).strip("\n")


def _validate_message(text: str, from_file: bool) -> list[str]:
    cleaned = _clean_message(text, from_file)
    if not cleaned.strip():
        return ["提交信息为空"]
    title = cleaned.splitlines()[0].strip()
    problems: list[str] = []
    match = TITLE_RE.match(title)
    if not match:
        problems.append(
            "第 1 行不符合 Conventional Commits 中文格式："
            "<type>(<scope>)?: 中文摘要（type 可用 feat/fix/docs/test/chore/refactor/ci/revert）"
        )
        return problems
    summary = match.group("summary").strip()
    if len(title) > 100:
        problems.append("标题超过 100 字符")
    if not CJK_RE.search(summary):
        problems.append("摘要必须包含中文（不允许纯英文摘要）")
    if summary.rstrip().endswith((".", "。")):
        problems.append("摘要末尾不应使用句号")
    return problems


def _forbidden_path_reason(path: str) -> str | None:
    basename = PurePosixPath(path).name
    if basename in ALLOWED_ENV_TEMPLATES:
        return None
    if basename == ".env" or basename.startswith(".env.") or basename.endswith(".env"):
        return "真实环境文件禁止提交（仅允许无密钥 .env.example/.env.local.example）"
    if basename in FORBIDDEN_BASENAMES:
        return "凭据/密钥/Cookie 文件名禁止提交"
    if basename.endswith(FORBIDDEN_SUFFIXES):
        return "数据库/证书/密钥文件禁止提交"
    return None


def _is_placeholder(value: bytes) -> bool:
    lowered = value.decode("ascii", errors="ignore").lower()
    return any(marker in lowered for marker in PLACEHOLDER_MARKERS)


def _scan_secret_text(path: str, content: bytes, *, skip_generic: bool) -> list[SecretFinding]:
    findings: list[SecretFinding] = []
    seen: set[tuple[int, str]] = set()
    basename = PurePosixPath(path).name
    allow_generic = not skip_generic and basename not in ALLOWED_ENV_TEMPLATES
    for line_number, line in enumerate(content.splitlines(), start=1):
        for rule, pattern in SECRET_PATTERNS:
            if pattern.search(line) and (line_number, rule) not in seen:
                findings.append(SecretFinding(path, line_number, rule))
                seen.add((line_number, rule))
        if allow_generic:
            match = GENERIC_ASSIGNMENT.search(line)
            if (
                match
                and not _is_placeholder(match.group(1))
                and (line_number, "assignment-secret") not in seen
            ):
                findings.append(SecretFinding(path, line_number, "assignment-secret"))
                seen.add((line_number, "assignment-secret"))
    return findings


def _module_suggestions(paths: tuple[str, ...]) -> list[str]:
    suggestions: list[str] = []
    harness_paths = ("backend/src/harness_", "backend/tests/harness/")
    if any(path.startswith(harness_paths) for path in paths):
        suggestions.append(
            "Harness 门禁：cd backend && uv run --locked python scripts/check.py --batch CCO-R1.2"
        )
    business_paths = (
        "backend/src/otakuneko_",
        "backend/business/",
        "backend/migrations/",
    )
    if any(path.startswith(business_paths) for path in paths):
        suggestions.append(
            "业务后端门禁：cd backend && uv run --locked python scripts/check_backend.py "
            "--work-package Batch11-B --require-postgres（无 PostgreSQL 时如实记录 NOT RUN）"
        )
    if any(path.startswith("frontend/") for path in paths):
        suggestions.append(
            "前端检查：cd frontend && pnpm lint && pnpm typecheck && pnpm test && pnpm build"
        )
    if any(path.startswith("run-inspector/") for path in paths):
        suggestions.append(
            "Inspector 检查：cd run-inspector && pnpm build && pnpm typecheck && pnpm test"
        )
    governance_paths = (
        "docs/",
        ".agents/",
        ".github/",
        "scripts/",
        "AGENTS.md",
        "CLAUDE.md",
        "CONTRIBUTING.md",
        "backend/tests/harness/governance/",
    )
    if any(path.startswith(governance_paths) for path in paths):
        suggestions.append(
            "治理/文档静态检查：cd backend && uv run --locked python -m pytest "
            "tests/harness/governance -q"
        )
    if not suggestions:
        suggestions.append(
            "按变更范围与 $verification 选择检查；文档/治理变更至少运行 "
            "cd backend && uv run --locked python -m pytest tests/harness/governance -q"
        )
    return suggestions


def _collect_context(
    scope_raw: list[str], base_ref_arg: str | None, max_file_bytes: int
) -> tuple[Context, list[str], list[SecretFinding], list[str]]:
    root = _resolve_repo_root()
    branch_result = _git(root, "symbolic-ref", "--short", "-q", "HEAD")
    if branch_result.returncode != 0:
        raise CheckError("detached HEAD：请在获授权的任务分支提交")
    branch = branch_result.stdout.decode("utf-8", errors="replace").strip()
    violations: list[str] = []
    if branch in {"main", "master"}:
        violations.append(f"禁止直接在 {branch} 上提交；请在任务分支提交")
    elif not BRANCH_RE.match(branch):
        violations.append(
            f"分支名 {branch!r} 不符合任务分支格式 <area>/<issue>-<slug>（小写字母/数字/._-）"
        )
    base_ref = _resolve_base_ref(root, base_ref_arg)
    base_ref_sha = _git_text(root, "rev-parse", "--verify", f"{base_ref}^{{commit}}")
    head_sha = _git_text(root, "rev-parse", "--verify", "HEAD")
    merge_base_result = _git(root, "merge-base", "HEAD", base_ref)
    if merge_base_result.returncode != 0:
        raise CheckError(f"无法计算 HEAD 与 {base_ref} 的 merge-base")
    base_sha = merge_base_result.stdout.decode("utf-8", errors="replace").strip()
    if base_sha != base_ref_sha:
        violations.append(
            f"任务分支基线落后于 {base_ref}：merge-base={base_sha}，当前基线={base_ref_sha}；"
            "请先同步最新主线并重新验证"
        )
    staged = _git_nul_paths(root, "diff", "--cached", "--name-only", "-z")
    if not staged:
        violations.append("暂存区为空：请用显式 git add <paths> 暂存本次范围")
    unstaged = _git_nul_paths(root, "diff", "--name-only", "-z")
    untracked = _git_nul_paths(root, "ls-files", "--others", "--exclude-standard", "-z")
    scopes = [_normalize_scope(raw) for raw in scope_raw]
    if scopes:
        outside = [p for p in staged if not any(_matches_scope(p, scope) for scope in scopes)]
        if outside:
            violations.append("暂存范围外文件（--scope 拒绝）：" + ", ".join(outside))
    diff_result = _git(root, "diff", "--cached", "--binary")
    if diff_result.returncode != 0:
        raise CheckError("无法读取暂存 diff")
    staged_digest = hashlib.sha256(diff_result.stdout).hexdigest()
    context = Context(
        root=root,
        branch=branch,
        base_ref=base_ref,
        base_sha=base_sha,
        head_sha=head_sha,
        staged=staged,
        unstaged=unstaged,
        untracked=untracked,
        staged_digest=staged_digest,
    )
    secret_findings: list[SecretFinding] = []
    large_files: list[str] = []
    for path in staged:
        reason = _forbidden_path_reason(path)
        if reason:
            violations.append(f"{path}: {reason}")
            continue
        size_result = _git(root, "cat-file", "-s", f":{path}")
        if size_result.returncode != 0:
            continue  # deleted staged file
        size = int(size_result.stdout.decode("ascii", errors="replace").strip() or "0")
        if size > max_file_bytes:
            large_files.append(f"{path}（{size} 字节，超过限制 {max_file_bytes} 字节）")
            continue
        content_result = _git(root, "show", f":{path}")
        if content_result.returncode != 0:
            continue
        secret_findings.extend(_scan_secret_text(path, content_result.stdout, skip_generic=False))
    return context, violations, secret_findings, large_files


def _print_report(
    context: Context,
    violations: list[str],
    secret_findings: list[SecretFinding],
    large_files: list[str],
    message_problems: list[str] | None,
    message_provided: bool,
) -> int:
    failed = bool(violations or secret_findings or large_files or (message_problems or []))
    print("== 轻量提交前检查（staged-only，不自动安装钩子）==")
    print(f"分支：{context.branch}")
    print(f"基线：{context.base_ref} @ {context.base_sha}")
    print(f"HEAD：{context.head_sha}")
    print(f"暂存范围（{len(context.staged)} 个文件）：")
    for path in context.staged:
        print(f"  - {path}")
    if context.unstaged:
        print("未暂存修改（不会包含在提交中，已保持原样）：")
        for path in context.unstaged:
            print(f"  - {path}")
    if context.untracked:
        print("未跟踪文件（不会自动暂存，已保持原样）：")
        for path in context.untracked:
            print(f"  - {path}")
    partial = sorted(set(context.staged) & set(context.unstaged))
    if partial:
        print(
            "注意：以下文件同时存在未暂存修改，未暂存部分不会被包含且保持原样："
            + ", ".join(partial)
        )
    if message_provided:
        if message_problems:
            print("提交信息：FAIL（" + "；".join(message_problems) + "）")
        else:
            print("提交信息：PASS（Conventional Commits 中文）")
    else:
        print("提交信息：未提供（仅检查暂存内容；提交时请遵循 Conventional Commits 中文）")
    if violations:
        print("范围/分支/基线与文件策略：FAIL")
        for item in violations:
            print(f"  - {item}")
    else:
        print("范围/分支/基线与文件策略：PASS")
    if secret_findings:
        print("敏感信息检测：FAIL（内容已隐去，不输出匹配值）")
        for finding in secret_findings:
            print(f"  - {finding.path}:{finding.line} 规则={finding.rule}（内容已隐去）")
    else:
        print("敏感信息检测：PASS")
    if large_files:
        print("大文件检测：FAIL")
        for item in large_files:
            print(f"  - {item}")
    else:
        print("大文件检测：PASS")
    print("按模块验证建议：")
    for suggestion in _module_suggestions(context.staged):
        print(f"  - {suggestion}")
    print("阶段 SHA 恢复说明：")
    print(f"  - 暂存区 diff SHA256：{context.staged_digest}（只读计算，未写入 Git 对象）")
    print("  - 本检查只读暂存区与提交信息，不修改 index/工作区，也不安装或修改 Git 钩子。")
    print("  - 仅撤回暂存并保留工作区修改：git restore --staged -- <paths>")
    print("  - 如需回退已提交阶段：优先 git revert <commit_sha>（保留历史，勿强推/改写共享历史）；")
    print(
        "    查看阶段文件：git show <commit_sha>:<path>；恢复文件前先另建工作树或确认无未提交修改。"
    )
    print(
        f"  - 基线 {context.base_ref} @ {context.base_sha}；HEAD {context.head_sha}；"
        f"阶段提交后用 git log --oneline {context.base_sha}..HEAD 核对。"
    )
    if failed:
        print("结果：FAIL（暂存区与工作区均未被修改）")
        return EXIT_VIOLATION
    print("结果：PASS")
    return EXIT_OK


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="轻量提交前检查入口（只读 staged 内容，不自动安装钩子）"
    )
    parser.add_argument(
        "--scope",
        action="append",
        default=[],
        metavar="PATH",
        help="显式暂存范围（可重复）：文件、目录前缀或 glob；暂存范围外文件会被拒绝",
    )
    parser.add_argument(
        "--base-ref",
        default=None,
        help="任务分支基线引用（默认 origin/main，缺失时回退 main）",
    )
    parser.add_argument("--message", help="待校验的提交信息（Conventional Commits 中文）")
    parser.add_argument(
        "--message-file",
        type=Path,
        help="从文件读取提交信息（如 commit-msg 钩子手动传入；会忽略 # 注释行）",
    )
    parser.add_argument(
        "--max-file-bytes",
        type=int,
        default=DEFAULT_MAX_FILE_BYTES,
        help=f"大文件阈值（字节，默认 {DEFAULT_MAX_FILE_BYTES}）",
    )
    args = parser.parse_args(argv)
    if args.message is not None and args.message_file is not None:
        parser.error("--message 与 --message-file 只能二选一")
    if args.max_file_bytes <= 0:
        parser.error("--max-file-bytes 必须为正整数")
    return args


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    try:
        message_problems: list[str] | None = None
        message_provided = args.message is not None or args.message_file is not None
        if args.message is not None:
            message_problems = _validate_message(args.message, from_file=False)
        elif args.message_file is not None:
            try:
                raw = args.message_file.read_text(encoding="utf-8")
            except OSError as error:
                raise CheckError(f"无法读取提交信息文件：{error}") from error
            message_problems = _validate_message(raw, from_file=True)
        context, violations, secret_findings, large_files = _collect_context(
            args.scope, args.base_ref, args.max_file_bytes
        )
        return _print_report(
            context,
            violations,
            secret_findings,
            large_files,
            message_problems,
            message_provided,
        )
    except CheckError as error:
        print(f"[ERROR] {error}", file=sys.stderr)
        return EXIT_ERROR


if __name__ == "__main__":
    raise SystemExit(main())
