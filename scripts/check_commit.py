#!/usr/bin/env python3
"""轻量提交前检查入口（不自动安装 Git 钩子，离线边界明确）。

默认只读取当前 Git 暂存区与提交信息，不修改工作区、索引或 Git 配置：
- 任务分支与基线：拒绝 main/master、detached HEAD 和不符合 `<area>/<slug>` 的分支
  （可含 Issue 编号；获准免 Issue 的轻量任务可用无编号 slug）；始终独立固定本地
  `refs/remotes/origin/main` 并末检；显式全限定 refs/remotes/... / 完整提交 SHA 基线仍
  需通过固定主线祖先检查（旧祖先如旧 SHA/旧远端不得掩盖落后于固定主线；缺失或中途
  漂移均拒绝），不静默降级 main、不接受同名 tag/HEAD 伪造；离线检查不查询远端，仅以
  本地已拉取基线为准；
- 强制显式暂存范围：必须显式传入至少一个 `--scope`（缺省拒绝）；`*` 不跨目录，
  递归通配必须显式使用 `**`；目录前缀表示该目录递归范围；
- 重命名与删除：使用 `--no-renames` 把重命名拆成源删除 + 目标新增，源/目标和删除都
  逐路径校验作用域；
- 元数据固定与闭锁：固定 HEAD 与 index 的 `raw -z --no-abbrev --no-renames` 元数据，
  以路径/模式/OID/状态生成不读取内容的暂存元数据清单 SHA256；按 OID 读取暂存 blob；
  路径/大小检查通过前不读取暂存内容，禁止全量补丁 diff 与外部 diff/textconv；不主动
  比较未暂存业务内容（不执行工作区 git diff 内容比较），未暂存/未跟踪内容仅作准确提示
  并保持原样；枚举/大小/内容读取失败均退出 2 并闭锁，不输出 PASS 或敏感 stderr；末尾
  重核 HEAD、固定主线与暂存元数据未变化；
  拒绝冲突、gitlink、未知状态及有损路径，仅明确 D 状态可无新 blob；
- 保护已有修改：不会 `git add -A`、暂存、重置或清理未暂存/未跟踪改动，未暂存/未跟踪
  内容仅作准确提示（未跟踪仅路径名），保持原样且不作为暂存校验输入；
- Conventional Commits 中文：`<type>(<scope>)?: 中文摘要`，允许 `revert`，摘要须含中文；
  必须提供 `--message` 或 `--message-file`（无消息不得完整 PASS）；消息文件仅接受可信
  普通文件，拒绝链接与环境文件；
- 敏感信息与大文件：按模块规范大小写不敏感拦截真实环境/凭据/数据库（含 WAL/SHM）路径；
  模板同样检查赋值（含 `SERVICE_API_KEY` 等），逐行遍历全部匹配，仅精确占位值放行
  （Python 引号内字符串字面量占位可直接放行；同名裸名称须按绑定证明校验）；
  TS/Python 纯类型声明与注解按语法排除泛化赋值误报；TS 仅掩蔽实际类型段，跟踪嵌套
  括号并忽略字符串/注释内括号，类型段闭合或分号后继续扫描同行其余语句（非完整编译
  器）；Python 按完整暂存源码额外区分比较运算与赋值，仅已核实预算字段的整数关键字
  实参放行，敏感引用仅在同一暂存文件可证明唯一绑定、无重绑定、作用域可见且绑定为
  合规占位时放行，无法证明即拒绝；Python 引号内精确占位字面量与同名裸名称分别校验；
  Python/带类型注解赋值逐项校验实际右值；带值配置、
  全文件、模板与高置信规则仍检查，同行后续赋值继续扫描；
  被禁止/超阈值/删除/范围外内容不读取；发现仅给路径、行号与规则名，不输出秘密值；
- 输出按模块验证建议与阶段 SHA 恢复说明（不写入对象库）。

退出码：0 通过；1 检查不通过；2 用法或 Git 环境/读取故障（失败闭锁）。
本入口不会自动安装或修改钩子。
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import io
import os
import re
import stat
import subprocess
import sys
import tokenize
from dataclasses import dataclass
from fnmatch import fnmatchcase
from pathlib import Path, PurePosixPath

EXIT_OK = 0
EXIT_VIOLATION = 1
EXIT_ERROR = 2

DEFAULT_BASE_REF = "refs/remotes/origin/main"
DEFAULT_MAX_FILE_BYTES = 1_048_576
TITLE_RE = re.compile(
    r"^(?P<type>feat|fix|docs|test|chore|refactor|ci|revert)"
    r"(?:\((?P<scope>[a-z0-9][a-z0-9._/-]*)\))?"
    r"(?P<breaking>!)?: (?P<summary>\S.*)$"
)
CJK_RE = re.compile(r"[\u4e00-\u9fff]")
BRANCH_RE = re.compile(r"^[a-z0-9][a-z0-9._-]*/[a-z0-9][a-z0-9._-]*$")
HEX_COMMIT_RE = re.compile(r"^(?:[0-9a-f]{40}|[0-9a-f]{64})$")
REMOTE_REF_RE = re.compile(r"^refs/remotes/[A-Za-z0-9][A-Za-z0-9._/-]*$")
OID_RE = re.compile(r"^(?:[0-9a-f]{40}|[0-9a-f]{64})$")
ALLOWED_ENV_TEMPLATES = {".env.example", ".env.local.example"}
PYTHON_BUDGET_INT_ARG_FIELDS = frozenset({"max_context_tokens", "max_output_tokens"})
PYTHON_SIMPLE_IDENTIFIER_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
FORBIDDEN_SUFFIXES = (
    ".sqlite",
    ".sqlite3",
    ".db",
    ".db-journal",
    ".db-wal",
    ".db-shm",
    ".sqlite-journal",
    ".sqlite-wal",
    ".sqlite-shm",
    ".sqlite3-journal",
    ".sqlite3-wal",
    ".sqlite3-shm",
    ".pem",
    ".key",
    ".p12",
    ".pfx",
)
FORBIDDEN_BASENAMES = {"id_rsa", "id_ed25519", ".netrc", "credentials.json", "cookies.txt"}
ALLOWED_RAW_STATUSES = {"A", "M", "D", "T"}
ALLOWED_MODES = {"100644", "100755", "120000", "000000"}
GITLINK_MODE = "160000"
KNOWN_PATTERNS: tuple[tuple[str, re.Pattern[bytes]], ...] = (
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
    rb"(?i)(?<![A-Za-z0-9_-])"
    rb"[A-Za-z0-9_-]*"
    rb"(?:API[_-]?KEY|SECRET|TOKEN|PASSWORD|PASSWD|ACCESS[_-]?KEY|PRIVATE[_-]?KEY|CLIENT[_-]?SECRET)"
    rb"[A-Za-z0-9_-]*"
    rb"\s*[:=]\s*"
)
SENSITIVE_KEYWORD_RE = re.compile(
    r"(?i)(?:API[_-]?KEY|SECRET|TOKEN|PASSWORD|PASSWD|ACCESS[_-]?KEY|PRIVATE[_-]?KEY|CLIENT[_-]?SECRET)"
)
EXACT_PLACEHOLDERS = frozenset(
    {
        "",
        "your-openai-api-key",
        "your-api-key",
        "your-service-api-key",
        "your-secret",
        "your-token",
        "your-password",
        "your_password",
        "password",
        "dev-jwt-secret-change-in-production",
        "changeme",
        "change-me",
        "example",
        "placeholder",
        "dummy",
        "fake",
    }
)
EXACT_PLACEHOLDER_PATTERNS = (
    re.compile(rb"^<[^<>\s]+>$"),
    re.compile(rb"^\$\{[A-Za-z_][A-Za-z0-9_]*\}$"),
    re.compile(rb"^\{[A-Za-z_][A-Za-z0-9_]*\}$"),
    re.compile(rb"^\{\{[A-Za-z0-9_.-]+\}\}$"),
)


class CheckError(RuntimeError):
    """Usage or Git environment/read error (exit 2, fail closed)."""


@dataclass(frozen=True)
class SecretFinding:
    path: str
    line: int
    rule: str


@dataclass(frozen=True)
class PythonSecretSites:
    comparison_equals_sites: frozenset[tuple[int, int]] = frozenset()
    budget_arg_sites: frozenset[tuple[int, int]] = frozenset()
    allowed_reference_sites: frozenset[tuple[int, int]] = frozenset()


@dataclass(frozen=True)
class StagedEntry:
    path: str
    status: str
    old_mode: str
    new_mode: str
    old_oid: str
    new_oid: str


@dataclass(frozen=True)
class Context:
    root: Path
    branch: str
    base_ref: str
    base_sha: str
    head_sha: str
    staged: tuple[str, ...]
    untracked: tuple[str, ...]
    staged_manifest_digest: str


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
        # 不转发 git 的原始 stderr，避免故障注入/异常输出携带敏感内容。
        raise CheckError(
            f"git {args[0] if args else 'command'} 失败（退出码 {result.returncode}；失败闭锁）"
        )
    return result.stdout.decode("utf-8", errors="replace").strip()


def _git_raw_fields(root: Path, *args: str) -> tuple[bytes, ...]:
    result = _git(root, *args)
    if result.returncode != 0:
        raise CheckError(
            f"git {args[0] if args else 'command'} 失败（退出码 {result.returncode}；失败闭锁）"
        )
    parts = result.stdout.split(b"\0")
    if parts and parts[-1] == b"":
        parts = parts[:-1]
    return tuple(parts)


def _decode_git_path(raw: bytes) -> str:
    try:
        path = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise CheckError("暂存路径不是有效 UTF-8（有损路径，失败闭锁）") from None
    if not path:
        raise CheckError("暂存路径为空（有损路径，失败闭锁）")
    if any(ord(char) < 32 or ord(char) == 127 for char in path):
        raise CheckError("暂存路径包含控制字符（有损路径，失败闭锁）")
    parts = path.split("/")
    if path.startswith("/") or any(part in {"", ".", ".."} for part in parts):
        raise CheckError("暂存路径不是规范仓库相对路径（有损路径，失败闭锁）")
    return path


def _git_nul_paths(root: Path, *args: str) -> tuple[str, ...]:
    return tuple(_decode_git_path(field) for field in _git_raw_fields(root, *args))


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


def _resolve_head_ref(root: Path) -> tuple[str, str]:
    """读取完整 refs/heads/ 引用并精确去前缀，避免同名标签下的歧义短名。"""

    result = _git(root, "symbolic-ref", "-q", "HEAD")
    if result.returncode != 0:
        raise CheckError("detached HEAD：请在获授权的任务分支提交")
    head_ref = result.stdout.decode("utf-8", errors="replace").strip()
    prefix = "refs/heads/"
    if not head_ref.startswith(prefix) or head_ref == prefix:
        raise CheckError("HEAD 未指向完整 refs/heads/ 任务分支（失败闭锁）")
    branch = head_ref.removeprefix(prefix)
    return head_ref, branch


def _resolve_fixed_main(root: Path) -> tuple[str, str]:
    """独立固定本地 refs/remotes/origin/main，显式 --base-ref 也必须校验其存在。"""

    ref = DEFAULT_BASE_REF
    check = _git(root, "show-ref", "--verify", "--quiet", ref)
    if check.returncode != 0:
        raise CheckError(
            "缺少固定主线 refs/remotes/origin/main；请先 git fetch origin 并确保本地主线存在"
            "（显式 --base-ref 也需独立固定主线；不查询远端，离线边界；失败闭锁）"
        )
    sha = _git_text(root, "rev-parse", "--verify", "--end-of-options", f"{ref}^{{commit}}")
    if not HEX_COMMIT_RE.fullmatch(sha):
        raise CheckError("固定主线 refs/remotes/origin/main 解析异常（失败闭锁）")
    return ref, sha


def _resolve_base_ref(root: Path, requested: str | None) -> tuple[str, str]:
    if requested is None:
        return _resolve_fixed_main(root)
    ref = requested.strip()
    if not ref:
        raise CheckError("--base-ref 不能为空")
    if (
        ref in {"HEAD", "@"}
        or ref.startswith("HEAD")
        or ref.startswith("-")
        or any(token in ref for token in ("~", "^", "@{", "..", ":"))
    ):
        raise CheckError(
            "--base-ref 禁止 HEAD/相对修订/含混参数伪造基线（离线边界）；"
            "请使用固定 refs/remotes/... 或完整提交 SHA"
        )
    if HEX_COMMIT_RE.fullmatch(ref):
        if set(ref) == {"0"}:
            raise CheckError("--base-ref 不能使用全零 SHA（失败闭锁）")
        resolved = _git_text(root, "rev-parse", "--verify", "--end-of-options", f"{ref}^{{commit}}")
        if resolved != ref:
            raise CheckError("--base-ref 完整 SHA 无法精确解析为提交（失败闭锁）")
        return ref, ref
    if not REMOTE_REF_RE.fullmatch(ref):
        raise CheckError(
            "--base-ref 只接受固定 refs/remotes/... 全限定引用或完整提交 SHA；"
            "拒绝 main/同名 tag/本地分支/短名伪造主线（离线边界）"
        )
    check = _git(root, "show-ref", "--verify", "--quiet", ref)
    if check.returncode != 0:
        raise CheckError(f"固定基线引用 {ref} 不存在（失败闭锁）")
    sha = _git_text(root, "rev-parse", "--verify", "--end-of-options", f"{ref}^{{commit}}")
    return ref, sha


def _staged_manifest(root: Path, head_sha: str) -> tuple[tuple[StagedEntry, ...], str]:
    """固定 HEAD 与 index 的 raw -z --no-abbrev --no-renames 元数据；不读取 blob 内容。"""

    result = _git(
        root,
        "diff-index",
        "--cached",
        "--raw",
        "-z",
        "--no-abbrev",
        "--no-renames",
        "--no-ext-diff",
        "--no-textconv",
        head_sha,
    )
    if result.returncode != 0:
        raise CheckError("无法枚举固定 HEAD 与暂存区元数据（失败闭锁）")
    manifest_digest = hashlib.sha256(result.stdout).hexdigest()
    fields = result.stdout.split(b"\0")
    if fields and fields[-1] == b"":
        fields = fields[:-1]
    if len(fields) % 2 != 0:
        raise CheckError("暂存元数据清单格式异常（失败闭锁）")
    entries: list[StagedEntry] = []
    for index in range(0, len(fields), 2):
        try:
            header = fields[index].decode("ascii")
        except UnicodeDecodeError:
            raise CheckError("暂存元数据清单头部格式异常（失败闭锁）") from None
        path = _decode_git_path(fields[index + 1])
        if not header.startswith(":"):
            raise CheckError(f"{path}: 暂存元数据清单头部格式异常（失败闭锁）")
        parts = header[1:].split(" ")
        if len(parts) != 5:
            raise CheckError(f"{path}: 暂存元数据清单字段数异常（失败闭锁）")
        old_mode, new_mode, old_oid, new_oid, status = parts
        if GITLINK_MODE in {old_mode, new_mode}:
            raise CheckError(f"{path}: 禁止 gitlink 暂存条目（失败闭锁）")
        if status == "U":
            raise CheckError(f"{path}: 暂存区存在未解决冲突 unmerged（失败闭锁）")
        if status not in ALLOWED_RAW_STATUSES:
            raise CheckError(f"{path}: 暂存条目包含未知状态 {status!r}（失败闭锁）")
        if old_mode not in ALLOWED_MODES or new_mode not in ALLOWED_MODES:
            raise CheckError(f"{path}: 暂存条目包含未知文件模式（失败闭锁）")
        if not OID_RE.fullmatch(old_oid) or not OID_RE.fullmatch(new_oid):
            raise CheckError(f"{path}: 暂存 OID 格式异常（失败闭锁）")
        old_zero = set(old_oid) == {"0"}
        new_zero = set(new_oid) == {"0"}
        if status == "A":
            if not old_zero or new_zero or old_mode != "000000" or new_mode == "000000":
                raise CheckError(f"{path}: 新增条目元数据不一致（失败闭锁）")
        elif status == "D":
            if old_zero or not new_zero or old_mode == "000000" or new_mode != "000000":
                raise CheckError(f"{path}: 删除条目元数据不一致（失败闭锁）")
        else:
            if old_zero or new_zero or old_mode == "000000" or new_mode == "000000":
                raise CheckError(f"{path}: 修改/类型变更条目元数据不一致（失败闭锁）")
        entries.append(
            StagedEntry(
                path=path,
                status=status,
                old_mode=old_mode,
                new_mode=new_mode,
                old_oid=old_oid,
                new_oid=new_oid,
            )
        )
    return tuple(entries), manifest_digest


def _normalize_scope(raw: str) -> str:
    value = raw.replace("\\", "/").strip()
    if not value:
        raise CheckError("--scope 不能为空")
    if value.startswith("/") or re.match(r"^[A-Za-z]:/", value):
        raise CheckError(f"--scope 必须是仓库内相对路径：{raw}")
    if any(ord(char) < 32 or ord(char) == 127 for char in value):
        raise CheckError("--scope 不能包含控制字符")
    normalized = PurePosixPath(value).as_posix().rstrip("/")
    if normalized in {"", "."} or normalized.startswith("../") or "/../" in normalized:
        raise CheckError(f"--scope 不能包含仓库外路径：{raw}")
    return normalized.removeprefix("./")


def _match_scope_pattern(path: str, pattern: str) -> bool:
    path_parts = path.split("/")
    pattern_parts = pattern.split("/")
    memo: dict[tuple[int, int], bool] = {}

    def match(path_index: int, pattern_index: int) -> bool:
        key = (path_index, pattern_index)
        if key in memo:
            return memo[key]
        if pattern_index == len(pattern_parts):
            result = path_index == len(path_parts)
        elif pattern_parts[pattern_index] == "**":
            result = match(path_index, pattern_index + 1) or (
                path_index < len(path_parts) and match(path_index + 1, pattern_index)
            )
        elif path_index < len(path_parts):
            result = fnmatchcase(path_parts[path_index], pattern_parts[pattern_index]) and match(
                path_index + 1, pattern_index + 1
            )
        else:
            result = False
        memo[key] = result
        return result

    return match(0, 0)


def _matches_scope(path: str, scope: str) -> bool:
    if any(char in scope for char in "*?["):
        return _match_scope_pattern(path, scope)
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


def _read_message_file(path: Path) -> str:
    try:
        info = path.lstat()
    except OSError:
        raise CheckError("无法读取提交信息文件（失败闭锁）") from None
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode):
        raise CheckError("提交信息文件必须是可信普通文件（拒绝链接/目录/特殊文件）")
    if info.st_nlink != 1:
        raise CheckError("提交信息文件不得是链接文件（可信普通文件要求）")
    sensitive_reason = _forbidden_path_reason(path.name)
    if sensitive_reason:
        raise CheckError(f"提交信息文件被拒绝：{sensitive_reason}（读取前路径规则，失败闭锁）")
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        raise CheckError("无法读取提交信息文件（失败闭锁）") from None


def _is_environment_name(name: str) -> bool:
    lowered = name.casefold()
    return lowered == ".env" or lowered.startswith(".env.") or lowered.endswith(".env")


def _forbidden_path_reason(path: str) -> str | None:
    name = PurePosixPath(path).name
    lowered = name.casefold()
    if name in ALLOWED_ENV_TEMPLATES:
        return None
    if _is_environment_name(name):
        return "真实环境文件禁止提交（仅允许无密钥 .env.example/.env.local.example）"
    if lowered in FORBIDDEN_BASENAMES:
        return "凭据/密钥/Cookie 文件名禁止提交"
    if lowered.endswith(FORBIDDEN_SUFFIXES):
        return "数据库/证书/密钥文件（含 WAL/SHM）禁止提交"
    return None


def _is_exact_placeholder(value: bytes) -> bool:
    if value == b"":
        return True
    try:
        lowered = value.decode("ascii").lower()
    except UnicodeDecodeError:
        return False
    if lowered in EXACT_PLACEHOLDERS:
        return True
    return any(pattern.fullmatch(value) for pattern in EXACT_PLACEHOLDER_PATTERNS)


def _is_typed_default_placeholder(value: bytes) -> bool:
    stripped = value.strip()
    if _is_exact_placeholder(stripped):
        return True
    return stripped.lower() in {b"none", b"null", b"undefined"}


def _assignment_value_at(
    line: bytes, start: int, *, structural: bool = False
) -> tuple[bytes, int, bool]:
    """解析 start 处的一个完整赋值值；返回（值，新位置，是否继续扫描同行下一赋值）。"""

    length = len(line)
    pos = start
    if pos >= length or line[pos] == 35:  # 空值或尾注释
        if pos < length:
            return b"", length, False
        return b"", pos, False
    if line[pos] in (34, 39):  # ASCII 双引号/单引号包裹完整值
        quote = line[pos]
        pos += 1
        buf = bytearray()
        closed = False
        while pos < length:
            byte = line[pos]
            if byte == 92 and pos + 1 < length:
                buf.extend(line[pos : pos + 2])
                pos += 2
                continue
            if byte == quote:
                closed = True
                pos += 1
                break
            buf.append(byte)
            pos += 1
        if not closed:
            return b'"' + bytes(buf), pos, False
        while pos < length and line[pos] in (32, 9):
            pos += 1
        if structural:
            separator_consumed = False
            while pos < length and line[pos] in (44, 59, 125, 41, 93):
                separator_consumed = True
                pos += 1
                while pos < length and line[pos] in (32, 9):
                    pos += 1
            if separator_consumed:
                if pos >= length:
                    return bytes(buf), pos, False
                if line[pos] == 35:
                    return bytes(buf), length, False
                return bytes(buf), pos, True
        if pos >= length:
            return bytes(buf), pos, False
        if line[pos] == 35:
            return bytes(buf), length, False
        if GENERIC_ASSIGNMENT.match(line, pos) is not None:
            return bytes(buf), pos, True
        if structural and all(byte in b" \t,;})]" for byte in line[pos:]):
            return bytes(buf), length, False
        return bytes(buf) + b" " + line[pos:].strip(), length, False
    parts: list[bytes] = []
    while pos < length:
        while pos < length and line[pos] in (32, 9):
            pos += 1
        if structural:
            while pos < length and line[pos] in (44, 59, 125, 41, 93):
                pos += 1
                while pos < length and line[pos] in (32, 9):
                    pos += 1
        if pos >= length:
            break
        if line[pos] == 35:
            pos = length
            break
        if GENERIC_ASSIGNMENT.match(line, pos) is not None:
            break
        part_start = pos
        while (
            pos < length
            and line[pos] not in (32, 9)
            and (not structural or line[pos] not in (44, 59, 125, 41, 93))
        ):
            pos += 1
        parts.append(line[part_start:pos])
        if structural and pos < length and line[pos] in (44, 59, 125, 41, 93):
            return b" ".join(parts), pos, True
    return b" ".join(parts), pos, pos < length


def _generic_assignment_values(line: bytes, *, structural: bool = False) -> list[bytes]:
    """按完整赋值提取泛化敏感键的值（支持引号、尾注释与同行多赋值）。"""

    values: list[bytes] = []
    pos = 0
    while True:
        match = GENERIC_ASSIGNMENT.search(line, pos)
        if match is None:
            break
        value, pos, keep_going = _assignment_value_at(line, match.end(), structural=structural)
        values.append(value)
        if not keep_going:
            break
    return values


class _PythonSecretContextBuilder(ast.NodeVisitor):
    """从完整暂存 Python 源码收集预算实参与可证明的合规占位引用。"""

    def __init__(self) -> None:
        self._scope_parents: list[int | None] = [None]
        self._scope_is_class: list[bool] = [False]
        self._scope = 0
        self._unconditional = True
        self._wildcard_scopes: set[int] = set()
        self._bindings: dict[str, list[tuple[int, bool, tuple[int, int] | None]]] = {}
        self._loads: list[tuple[str, int, int, int]] = []
        self._budget_sites: set[tuple[int, int]] = set()

    def _push_scope(self, *, is_class: bool = False) -> int:
        previous = self._scope
        scope_id = len(self._scope_parents)
        self._scope_parents.append(previous)
        self._scope_is_class.append(is_class)
        self._scope = scope_id
        return previous

    def _pop_scope(self, previous: int) -> None:
        self._scope = previous

    def _bind(
        self,
        name: str,
        *,
        compliant: bool = False,
        position: tuple[int, int] | None = None,
    ) -> None:
        effective = bool(compliant and self._unconditional)
        self._bindings.setdefault(name, []).append((self._scope, effective, position))

    def _constant_placeholder(self, node: ast.expr) -> bool:
        if not isinstance(node, ast.Constant) or not isinstance(node.value, str):
            return False
        try:
            return _is_exact_placeholder(node.value.encode("utf-8"))
        except UnicodeEncodeError:
            return False

    def _bind_target(self, target: ast.expr) -> None:
        if isinstance(target, ast.Name):
            self._bind(target.id)
        elif isinstance(target, (ast.Tuple, ast.List)):
            for element in target.elts:
                self._bind_target(element)
        elif isinstance(target, ast.Starred):
            self._bind_target(target.value)
        else:
            self.visit(target)

    def _visit_defaults_and_annotations(self, args: ast.arguments) -> None:
        all_args = [*args.posonlyargs, *args.args, *args.kwonlyargs]
        if args.vararg is not None:
            all_args.append(args.vararg)
        if args.kwarg is not None:
            all_args.append(args.kwarg)
        for arg in all_args:
            if arg.annotation is not None:
                self.visit(arg.annotation)
        for default in (*args.defaults, *args.kw_defaults):
            if default is not None:
                self.visit(default)

    def _bind_arguments(self, args: ast.arguments) -> None:
        for arg in [*args.posonlyargs, *args.args, *args.kwonlyargs]:
            self._bind(arg.arg)
        if args.vararg is not None:
            self._bind(args.vararg.arg)
        if args.kwarg is not None:
            self._bind(args.kwarg.arg)

    def visit_Name(self, node: ast.Name) -> None:
        if isinstance(node.ctx, ast.Load):
            self._loads.append((node.id, node.lineno, node.col_offset, self._scope))
        else:
            self._bind(node.id)

    def visit_Assign(self, node: ast.Assign) -> None:
        if len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            target = node.targets[0]
            self._bind(
                target.id,
                compliant=self._constant_placeholder(node.value),
                position=(target.lineno, target.col_offset),
            )
        else:
            for target in node.targets:
                self._bind_target(target)
        self.visit(node.value)

    def visit_AnnAssign(self, node: ast.AnnAssign) -> None:
        if isinstance(node.target, ast.Name):
            target = node.target
            self._bind(
                target.id,
                compliant=node.value is not None and self._constant_placeholder(node.value),
                position=(target.lineno, target.col_offset),
            )
        else:
            self._bind_target(node.target)
        self.visit(node.annotation)
        if node.value is not None:
            self.visit(node.value)

    def visit_AugAssign(self, node: ast.AugAssign) -> None:
        self._bind_target(node.target)
        self.visit(node.value)

    def visit_NamedExpr(self, node: ast.NamedExpr) -> None:
        self._bind_target(node.target)
        self.visit(node.value)

    def visit_Import(self, node: ast.Import) -> None:
        for alias in node.names:
            self._bind(alias.asname or alias.name.split(".")[0])

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        for alias in node.names:
            if alias.name == "*":
                self._wildcard_scopes.add(self._scope)
            else:
                self._bind(alias.asname or alias.name)

    def visit_ExceptHandler(self, node: ast.ExceptHandler) -> None:
        if isinstance(node.name, str):
            self._bind(node.name)
        elif isinstance(node.name, ast.Name):
            self._bind(node.name.id)
        if node.type is not None:
            self.visit(node.type)
        for statement in node.body:
            self.visit(statement)

    def visit_Global(self, node: ast.Global) -> None:
        for name in node.names:
            self._bind(name)

    def visit_Nonlocal(self, node: ast.Nonlocal) -> None:
        for name in node.names:
            self._bind(name)

    def _visit_function(
        self,
        node: ast.FunctionDef | ast.AsyncFunctionDef,
    ) -> None:
        self._bind(node.name)
        for decorator in node.decorator_list:
            self.visit(decorator)
        self._visit_defaults_and_annotations(node.args)
        if node.returns is not None:
            self.visit(node.returns)
        previous = self._push_scope()
        previous_unconditional = self._unconditional
        self._unconditional = True
        try:
            self._bind_arguments(node.args)
            for statement in node.body:
                self.visit(statement)
        finally:
            self._unconditional = previous_unconditional
            self._pop_scope(previous)

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self._visit_function(node)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self._visit_function(node)

    def visit_Lambda(self, node: ast.Lambda) -> None:
        self._visit_defaults_and_annotations(node.args)
        previous = self._push_scope()
        previous_unconditional = self._unconditional
        self._unconditional = True
        try:
            self._bind_arguments(node.args)
            self.visit(node.body)
        finally:
            self._unconditional = previous_unconditional
            self._pop_scope(previous)

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        self._bind(node.name)
        for decorator in node.decorator_list:
            self.visit(decorator)
        for base in node.bases:
            self.visit(base)
        for keyword in node.keywords:
            self.visit(keyword.value)
        previous = self._push_scope(is_class=True)
        previous_unconditional = self._unconditional
        self._unconditional = True
        try:
            for statement in node.body:
                self.visit(statement)
        finally:
            self._unconditional = previous_unconditional
            self._pop_scope(previous)

    def visit_Call(self, node: ast.Call) -> None:
        for keyword in node.keywords:
            if (
                keyword.arg in PYTHON_BUDGET_INT_ARG_FIELDS
                and isinstance(keyword.value, ast.Constant)
                and type(keyword.value.value) is int
            ):
                self._budget_sites.add((keyword.lineno, keyword.col_offset))
        self.visit(node.func)
        for arg in node.args:
            self.visit(arg)
        for keyword in node.keywords:
            self.visit(keyword.value)

    def _visit_comprehension(
        self,
        node: ast.ListComp | ast.SetComp | ast.DictComp | ast.GeneratorExp,
    ) -> None:
        generators = node.generators
        if generators:
            self.visit(generators[0].iter)
        previous = self._push_scope()
        try:
            for index, generator in enumerate(generators):
                if index > 0:
                    self.visit(generator.iter)
                self._bind_target(generator.target)
                for condition in generator.ifs:
                    self.visit(condition)
            if isinstance(node, ast.DictComp):
                self.visit(node.key)
                self.visit(node.value)
            else:
                self.visit(node.elt)
        finally:
            self._pop_scope(previous)

    def visit_ListComp(self, node: ast.ListComp) -> None:
        self._visit_comprehension(node)

    def visit_SetComp(self, node: ast.SetComp) -> None:
        self._visit_comprehension(node)

    def visit_DictComp(self, node: ast.DictComp) -> None:
        self._visit_comprehension(node)

    def visit_GeneratorExp(self, node: ast.GeneratorExp) -> None:
        self._visit_comprehension(node)

    def _visit_conditional(self, node: ast.AST) -> None:
        previous = self._unconditional
        self._unconditional = False
        try:
            self.generic_visit(node)
        finally:
            self._unconditional = previous

    def visit_If(self, node: ast.If) -> None:
        self._visit_conditional(node)

    def visit_For(self, node: ast.For) -> None:
        self._visit_conditional(node)

    def visit_AsyncFor(self, node: ast.AsyncFor) -> None:
        self._visit_conditional(node)

    def visit_While(self, node: ast.While) -> None:
        self._visit_conditional(node)

    def visit_Try(self, node: ast.Try) -> None:
        self._visit_conditional(node)

    def visit_TryStar(self, node: ast.AST) -> None:
        self._visit_conditional(node)

    def visit_With(self, node: ast.With) -> None:
        self._visit_conditional(node)

    def visit_AsyncWith(self, node: ast.AsyncWith) -> None:
        self._visit_conditional(node)

    def visit_Match(self, node: ast.AST) -> None:
        self._visit_conditional(node)

    def visit_MatchAs(self, node: ast.MatchAs) -> None:
        if node.name is not None:
            self._bind(node.name)
        self.generic_visit(node)

    def visit_MatchStar(self, node: ast.MatchStar) -> None:
        if node.name is not None:
            self._bind(node.name)
        self.generic_visit(node)

    def visit_MatchMapping(self, node: ast.MatchMapping) -> None:
        if node.rest is not None:
            self._bind(node.rest)
        self.generic_visit(node)

    def build(self) -> PythonSecretSites:
        allowed_references: set[tuple[int, int]] = set()
        for name, lineno, col_offset, load_scope in self._loads:
            bindings = self._bindings.get(name, [])
            if len(bindings) != 1:
                continue
            binding_scope, compliant, binding_position = bindings[0]
            if not compliant or binding_position is None:
                continue
            if binding_scope in self._wildcard_scopes:
                continue
            if binding_position >= (lineno, col_offset):
                continue
            scope: int | None = load_scope
            visible = False
            while scope is not None:
                if scope == binding_scope:
                    if not self._scope_is_class[scope] or scope == load_scope:
                        visible = True
                    break
                scope = self._scope_parents[scope]
            if visible:
                allowed_references.add((lineno, col_offset))
        return PythonSecretSites(
            budget_arg_sites=frozenset(self._budget_sites),
            allowed_reference_sites=frozenset(allowed_references),
        )


def _python_comparison_equals_sites(source: str) -> frozenset[tuple[int, int]]:
    sites: set[tuple[int, int]] = set()
    source_lines = source.splitlines(keepends=True)
    try:
        lexemes = tokenize.generate_tokens(io.StringIO(source).readline)
        for item in lexemes:
            if item.type != tokenize.OP or item.string != "==":
                continue
            row, column = item.start
            line_text = source_lines[row - 1] if 0 < row <= len(source_lines) else ""
            byte_column = len(line_text[:column].encode("utf-8"))
            sites.add((row, byte_column))
    except (IndentationError, SyntaxError, UnicodeError, ValueError, tokenize.TokenError):
        return frozenset()
    return frozenset(sites)


def _python_secret_sites(content: bytes) -> PythonSecretSites:
    try:
        source = content.decode("utf-8")
        tree = ast.parse(source)
    except (SyntaxError, UnicodeError, ValueError, RecursionError):
        return PythonSecretSites()
    comparison_sites = _python_comparison_equals_sites(source)
    builder = _PythonSecretContextBuilder()
    try:
        builder.visit(tree)
    except (RecursionError, ValueError, TypeError, AttributeError):
        return PythonSecretSites()
    sites = builder.build()
    return PythonSecretSites(
        comparison_equals_sites=comparison_sites,
        budget_arg_sites=sites.budget_arg_sites,
        allowed_reference_sites=sites.allowed_reference_sites,
    )


def _python_comparison_equals_position(line: bytes, match: re.Match[bytes]) -> int | None:
    matched = line[match.start() : match.end()]
    if b":" in matched:
        return None
    eq_offset = matched.rfind(b"=")
    if eq_offset < 0:
        return None
    eq_position = match.start() + eq_offset
    if line[eq_position + 1 : eq_position + 2] != b"=":
        return None
    return eq_position


PYTHON_STRING_PREFIXES = ("r", "u", "b", "br", "rb")


def _is_python_placeholder_literal(
    line: bytes,
    value_position: int,
    value: bytes,
) -> bool:
    """仅将引号内精确占位字符串视为字面量放行；同名裸名称不得走字面量捷径。"""

    if value == b"":
        return True
    if value_position < 0 or value_position >= len(line):
        return False
    if line[value_position] in (34, 39):
        return _is_exact_placeholder(value)
    prefix_end = value_position
    while (
        prefix_end < len(line) and prefix_end - value_position < 2 and line[prefix_end] in b"rRuUbB"
    ):
        prefix_end += 1
    prefix = line[value_position:prefix_end].lower()
    if prefix.decode("ascii", errors="ignore") not in PYTHON_STRING_PREFIXES:
        return False
    if prefix_end >= len(line) or line[prefix_end] not in (34, 39):
        return False
    quote = line[prefix_end]
    pos = prefix_end + 1
    closed = False
    while pos < len(line):
        byte = line[pos]
        if byte == 92 and pos + 1 < len(line):
            pos += 2
            continue
        if byte == quote:
            closed = True
            pos += 1
            break
        pos += 1
    if not closed:
        return False
    raw = line[value_position:pos]
    if value != raw:
        return False
    try:
        parsed = ast.literal_eval(raw.decode("utf-8"))
    except (SyntaxError, ValueError, UnicodeDecodeError):
        return False
    if isinstance(parsed, bytes):
        return _is_exact_placeholder(parsed)
    if isinstance(parsed, str):
        try:
            return _is_exact_placeholder(parsed.encode("utf-8"))
        except UnicodeEncodeError:
            return False
    return False


def _is_python_typed_default_literal(
    line: bytes,
    value_position: int,
    value: bytes,
) -> bool:
    if _is_python_placeholder_literal(line, value_position, value):
        return True
    return (
        value.strip() == b"None"
        and value_position >= 0
        and line[value_position : value_position + 4] == b"None"
    )


def _is_python_placeholder_reference(
    value: bytes,
    value_position: int,
    line_number: int | None,
    python_sites: PythonSecretSites | None,
) -> bool:
    if line_number is None or python_sites is None:
        return False
    try:
        identifier = value.decode("ascii")
    except UnicodeDecodeError:
        return False
    if not PYTHON_SIMPLE_IDENTIFIER_RE.fullmatch(identifier):
        return False
    return (line_number, value_position) in python_sites.allowed_reference_sites


PYTHON_TYPE_SUFFIXES = (".py", ".pyi")
TS_TYPE_SUFFIXES = (".ts", ".tsx", ".mts", ".cts")


def _is_ts_class_start(text: str) -> bool:
    return bool(
        re.match(
            r"^(?:export\s+)?(?:declare\s+)?(?:default\s+)?(?:abstract\s+)?class\s+"
            r"[A-Za-z_$][\w$]*",
            text,
        )
    )


def _ts_code_brace_delta(line: bytes) -> int:
    delta = 0
    pos = 0
    length = len(line)
    while pos < length:
        byte = line[pos]
        if byte in (34, 39, 96):
            pos = _skip_quoted_bytes(line, pos)
            continue
        if byte == 123:
            delta += 1
        elif byte == 125:
            delta -= 1
        pos += 1
    return delta


def _skip_quoted_bytes(line: bytes, pos: int) -> int:
    quote = line[pos]
    pos += 1
    length = len(line)
    while pos < length:
        byte = line[pos]
        if byte == 92 and pos + 1 < length:
            pos += 2
            continue
        if byte == quote:
            return pos + 1
        pos += 1
    return pos


def _scan_annotation(line: bytes, start: int, language: str) -> tuple[int | None, int]:
    """定位类型注解段的顶层赋值等号（若有）并返回段定界位置。"""

    length = len(line)
    pos = start
    depth = 0
    angle = 0
    is_ts = language == "ts"
    while pos < length:
        byte = line[pos]
        if byte in (34, 39) or (is_ts and byte == 96):
            pos = _skip_quoted_bytes(line, pos)
            continue
        if byte == 35:
            return None, pos
        if byte in (40, 91, 123):
            depth += 1
            pos += 1
            continue
        if byte in (41, 93, 125):
            if depth == 0:
                return None, pos
            depth -= 1
            pos += 1
            continue
        if is_ts and byte == 47 and line[pos : pos + 2] == b"//":
            return None, pos
        if is_ts and byte == 60 and depth == 0:
            angle += 1
            pos += 1
            continue
        if is_ts and byte == 62 and depth == 0 and angle > 0:
            angle -= 1
            pos += 1
            continue
        if byte in (59, 44) and depth == 0 and angle == 0:
            return None, pos
        if byte == 61 and depth == 0 and angle == 0:
            prev_byte = line[pos - 1 : pos] if pos > start else b""
            next_byte = line[pos + 1 : pos + 2]
            if next_byte not in (b"=", b">") and prev_byte not in (b"=", b"<", b">", b"!"):
                return pos, pos
        pos += 1
    return None, pos


TS_TYPE_SEGMENT_RE = re.compile(
    r"^[A-Za-z_$][\w$]*(?:\s*<[^;{}]+>)?(?:\s*\[\])?"
    r"(?:\s*[|&]\s*[A-Za-z_$][\w$]*(?:\s*<[^;{}]+>)?(?:\s*\[\])?)*$"
)


def _is_ts_type_segment(segment: bytes) -> bool:
    try:
        text = segment.decode("ascii").strip()
    except UnicodeDecodeError:
        return False
    return bool(text and TS_TYPE_SEGMENT_RE.fullmatch(text))


def _is_ts_decl_annotation_context(line: bytes, key_start: int) -> bool:
    prefix = line[:key_start].decode("utf-8", errors="replace").strip()
    if re.match(
        r"^(?:export\s+)?(?:declare\s+)?(?:readonly\s+)?(?:const|let|var)$",
        prefix,
    ):
        return True
    if re.match(
        r"^(?:export\s+)?(?:declare\s+)?(?:async\s+)?function\s+"
        r"[A-Za-z_$][\w$]*\s*\([^)]*$",
        prefix,
    ):
        return True
    return _is_ts_method_parameter_context(line, key_start)


def _is_ts_method_parameter_context(line: bytes, key_start: int) -> bool:
    """判断 key 是否位于对象/类方法或函数参数列表的顶层类型注解位置。"""

    prefix = line[:key_start].decode("utf-8", errors="replace")
    parens: list[int] = []
    braces = 0
    brackets = 0
    pos = 0
    length = len(prefix)
    while pos < length:
        char = prefix[pos]
        if char in "'\"`":
            quote = char
            pos += 1
            while pos < length:
                if prefix[pos] == "\\":
                    pos += 2
                    continue
                if prefix[pos] == quote:
                    pos += 1
                    break
                pos += 1
            continue
        if char == "/" and prefix[pos : pos + 2] == "//":
            break
        if char == "(":
            parens.append(pos)
        elif char == ")":
            if parens:
                parens.pop()
        elif char == "{":
            braces += 1
        elif char == "}":
            if braces:
                braces -= 1
        elif char == "[":
            brackets += 1
        elif char == "]" and brackets:
            brackets -= 1
        pos += 1
    if len(parens) != 1 or braces != 0 or brackets != 0:
        return False
    before_open = prefix[: parens[0]].rstrip()
    return bool(
        re.search(
            r"(?:(?:export|default|declare|async|public|private|protected|"
            r"static|readonly|override)\s+)*(?:function\s+)?"
            r"[A-Za-z_$][\w$]*\s*(?:<[^<>()]*>)?$",
            before_open,
        )
    )


def _skip_leading_spaces(line: bytes, pos: int) -> int:
    length = len(line)
    while pos < length and line[pos] in (32, 9):
        pos += 1
    return pos


def _is_ts_ident_byte(byte: int) -> bool:
    return byte in (36, 95) or 48 <= byte <= 57 or 65 <= byte <= 90 or 97 <= byte <= 122


def _ts_type_decl_start(line: bytes, pos: int) -> str | None:
    if pos > 0 and _is_ts_ident_byte(line[pos - 1]):
        return None
    if line.startswith(b"interface", pos):
        after = pos + 9
        if after < len(line) and _is_ts_ident_byte(line[after]):
            return None
        cursor = after
        while cursor < len(line) and line[cursor] in (32, 9):
            cursor += 1
        if cursor >= len(line) or not _is_ts_ident_byte(line[cursor]):
            return None
        if 48 <= line[cursor] <= 57:
            return None
        return "interface"
    if line.startswith(b"type", pos):
        after = pos + 4
        if after < len(line) and _is_ts_ident_byte(line[after]):
            return None
        cursor = after
        while cursor < len(line) and line[cursor] in (32, 9):
            cursor += 1
        if cursor >= len(line) or not _is_ts_ident_byte(line[cursor]):
            return None
        if 48 <= line[cursor] <= 57:
            return None
        while cursor < len(line) and _is_ts_ident_byte(line[cursor]):
            cursor += 1
        angle = 0
        while cursor < len(line):
            byte = line[cursor]
            if byte in (34, 39, 96):
                cursor = _skip_quoted_bytes(line, cursor)
                continue
            if byte == 60:
                angle += 1
            elif byte == 62 and angle > 0:
                angle -= 1
            elif (
                byte == 61
                and angle == 0
                and line[cursor + 1 : cursor + 2] != b">"
                and line[cursor - 1 : cursor] not in (b"=", b"<", b">", b"!")
            ):
                return "type"
            elif angle == 0 and (byte in (59, 123, 125) or byte == 44):
                return None
            cursor += 1
        return None
    return None


def _ts_runtime_declaration_start(line: bytes) -> bool:
    return bool(
        re.match(
            rb"^(?:export\s+)?(?:declare\s+)?(?:default\s+)?(?:async\s+)?"
            rb"(?:const|let|var|function|class)\s+[A-Za-z_$][\w$]*",
            line.lstrip(),
        )
    )


def _mask_ts_comments(line: bytes, state: dict[str, object]) -> bytes:
    out = bytearray(line)
    length = len(line)
    pos = 0
    quote = state.get("quote")
    while pos < length:
        if state.get("comment"):
            end = line.find(b"*/", pos)
            if end < 0:
                out[pos:] = b" " * (length - pos)
                return bytes(out)
            out[pos : end + 2] = b" " * (end + 2 - pos)
            state["comment"] = False
            pos = end + 2
            continue
        if quote is not None:
            byte = line[pos]
            if byte == 92 and pos + 1 < length:
                pos += 2
                continue
            if byte == quote:
                quote = None
                state["quote"] = None
                pos += 1
                continue
            pos += 1
            continue
        byte = line[pos]
        if byte in (34, 39, 96):
            quote = byte
            state["quote"] = quote
            pos += 1
            continue
        if byte == 47 and line[pos : pos + 2] == b"//":
            out[pos:] = b" " * (length - pos)
            break
        if byte == 47 and line[pos : pos + 2] == b"/*":
            out[pos : pos + 2] = b"  "
            state["comment"] = True
            pos += 2
            continue
        pos += 1
    if quote is not None and quote != 96:
        state["quote"] = None
    return bytes(out)


def _reset_ts_type_state(state: dict[str, object], mode: str | None = None) -> None:
    state.update(
        {
            "mode": mode,
            "brace": 0,
            "paren": 0,
            "bracket": 0,
            "angle": 0,
            "seen_brace": False,
        }
    )


def _mask_ts_type_segments(line: bytes, state: dict[str, object]) -> bytes:
    """仅掩蔽实际 TS 类型声明段；闭合或分号后继续保留同行其余代码。"""

    length = len(line)
    out = bytearray(line)
    if state.get("mode") is not None and _ts_runtime_declaration_start(line):
        _reset_ts_type_state(state)

    def blank(start: int, end: int) -> None:
        if end > start:
            out[start:end] = b" " * (end - start)

    pos = 0
    while pos < length:
        mode = state.get("mode")
        if mode is not None:
            byte = line[pos]
            if byte in (34, 39, 96):
                end_pos = _skip_quoted_bytes(line, pos)
                blank(pos, end_pos)
                pos = end_pos
                continue
            out[pos] = 32
            if mode == "interface":
                if byte == 123:
                    state["seen_brace"] = True
                    state["brace"] = int(state["brace"]) + 1
                elif byte == 125 and state.get("seen_brace"):
                    state["brace"] = int(state["brace"]) - 1
                    if int(state["brace"]) == 0:
                        _reset_ts_type_state(state)
                        pos += 1
                        continue
            else:
                if byte == 123:
                    state["brace"] = int(state["brace"]) + 1
                elif byte == 125:
                    state["brace"] = max(0, int(state["brace"]) - 1)
                elif byte == 40:
                    state["paren"] = int(state["paren"]) + 1
                elif byte == 41:
                    state["paren"] = max(0, int(state["paren"]) - 1)
                elif byte == 91:
                    state["bracket"] = int(state["bracket"]) + 1
                elif byte == 93:
                    state["bracket"] = max(0, int(state["bracket"]) - 1)
                elif byte == 60:
                    state["angle"] = int(state["angle"]) + 1
                elif byte == 62:
                    state["angle"] = max(0, int(state["angle"]) - 1)
                elif (
                    byte == 59
                    and int(state["brace"]) == 0
                    and int(state["paren"]) == 0
                    and int(state["bracket"]) == 0
                    and int(state["angle"]) == 0
                ):
                    _reset_ts_type_state(state)
                    pos += 1
                    continue
            pos += 1
            continue
        byte = line[pos]
        if byte in (34, 39, 96):
            pos = _skip_quoted_bytes(line, pos)
            continue
        decl_kind = _ts_type_decl_start(line, pos)
        if decl_kind is not None:
            _reset_ts_type_state(state, decl_kind)
            continue
        pos += 1
    if (
        state.get("mode") == "type"
        and int(state["brace"]) == 0
        and int(state["paren"]) == 0
        and int(state["bracket"]) == 0
        and int(state["angle"]) == 0
    ):
        trailing = line.rstrip()
        if not trailing or trailing[-1:] not in (b"|", b"&", b"=", b",", b"(", b"[", b"<"):
            _reset_ts_type_state(state)
    return bytes(out)


def _scan_structural_line(
    line: bytes,
    language: str,
    *,
    ts_class_context: bool = False,
    line_number: int | None = None,
    python_sites: PythonSecretSites | None = None,
) -> bool:
    """逐项校验一行内的所有语法敏感赋值，不因占位或纯类型跳过其余赋值。"""

    length = len(line)
    pos = 0
    while pos < length:
        match = GENERIC_ASSIGNMENT.search(line, pos)
        if match is None:
            return False
        matched = line[match.start() : match.end()]
        sep = b":" if b":" in matched else b"="
        if language == "py" and sep == b"=":
            comparison_position = _python_comparison_equals_position(line, match)
            if (
                comparison_position is not None
                and line_number is not None
                and python_sites is not None
                and (line_number, comparison_position) in python_sites.comparison_equals_sites
            ):
                pos = match.end() if match.end() > match.start() else match.start() + 1
                continue
        if (
            language == "py"
            and sep == b"="
            and line_number is not None
            and python_sites is not None
            and (line_number, match.start()) in python_sites.budget_arg_sites
        ):
            _value, new_pos, keep_going = _assignment_value_at(line, match.end(), structural=True)
            if not keep_going:
                return False
            pos = new_pos if new_pos > match.start() else match.end()
            continue
        if sep == b":":
            eq, seg_end = _scan_annotation(line, match.end(), language)
            if eq is not None:
                rhs_pos = _skip_leading_spaces(line, eq + 1)
                value, new_pos, keep_going = _assignment_value_at(line, rhs_pos, structural=True)
                if language == "py":
                    typed_default = _is_python_typed_default_literal(line, rhs_pos, value)
                else:
                    typed_default = _is_typed_default_placeholder(value)
                if not typed_default and not (
                    language == "py"
                    and _is_python_placeholder_reference(value, rhs_pos, line_number, python_sites)
                ):
                    return True
                if not keep_going:
                    return False
                pos = new_pos if new_pos > match.start() else match.end()
                continue
            if language == "ts":
                segment = line[match.end() : seg_end]
                pure_allowed = _is_ts_decl_annotation_context(line, match.start())
                if ts_class_context and b"=" not in line[: match.start()]:
                    prefix_bytes = line[: match.start()]
                    if b"return" not in prefix_bytes and (
                        not prefix_bytes.rstrip().endswith(b"{") or b"class" in prefix_bytes
                    ):
                        pure_allowed = True
                if pure_allowed and _is_ts_type_segment(segment):
                    pos = seg_end
                    if pos < length and line[pos : pos + 1] in (
                        b";",
                        b",",
                        b")",
                        b"]",
                        b"}",
                    ):
                        pos += 1
                    if pos <= match.start():
                        pos = match.end()
                    continue
                value, new_pos, keep_going = _assignment_value_at(
                    line, match.end(), structural=True
                )
                if not _is_typed_default_placeholder(value):
                    return True
            else:
                pos = seg_end
                if pos < length and line[pos : pos + 1] in (b";", b",", b")", b"]", b"}"):
                    pos += 1
                elif pos < length and line[pos : pos + 1] == b"#":
                    return False
                if pos <= match.start():
                    pos = match.end()
                continue
            if not keep_going:
                return False
            pos = new_pos if new_pos > match.start() else match.end()
            continue
        rhs_pos = _skip_leading_spaces(line, match.end())
        value, new_pos, keep_going = _assignment_value_at(line, rhs_pos, structural=True)
        if language == "py":
            placeholder_literal = _is_python_placeholder_literal(line, rhs_pos, value)
            if not placeholder_literal and not _is_python_placeholder_reference(
                value, rhs_pos, line_number, python_sites
            ):
                return True
        elif not _is_exact_placeholder(value):
            return True
        if not keep_going:
            return False
        pos = new_pos if new_pos > match.start() else match.end()
    return False


def _scan_secret_text(path: str, content: bytes) -> list[SecretFinding]:
    findings: list[SecretFinding] = []
    seen: set[tuple[int, str]] = set()
    lowered_path = path.lower()
    is_python = lowered_path.endswith(PYTHON_TYPE_SUFFIXES)
    is_ts = lowered_path.endswith(TS_TYPE_SUFFIXES)
    python_sites = _python_secret_sites(content) if is_python else None
    ts_block_kind: str | None = None
    ts_block_depth = 0
    ts_comment_state: dict[str, object] = {"comment": False, "quote": None}
    ts_type_state: dict[str, object] = {}
    _reset_ts_type_state(ts_type_state)
    for line_number, line in enumerate(content.splitlines(), start=1):
        for rule, pattern in KNOWN_PATTERNS:
            for _match in pattern.finditer(line):
                if (line_number, rule) not in seen:
                    findings.append(SecretFinding(path, line_number, rule))
                    seen.add((line_number, rule))
        if line.lstrip().startswith(b"#"):
            continue
        structural_hit = False
        if is_python:
            structural_hit = _scan_structural_line(
                line,
                "py",
                line_number=line_number,
                python_sites=python_sites,
            )
        elif is_ts:
            masked = _mask_ts_type_segments(
                _mask_ts_comments(line, ts_comment_state), ts_type_state
            )
            masked_text = masked.decode("utf-8", errors="replace").strip()
            class_start = _is_ts_class_start(masked_text)
            class_context = ts_block_kind == "class" or class_start
            header_line = False
            if ts_block_kind is None and class_start:
                ts_block_kind = "class"
                ts_block_depth = max(0, _ts_code_brace_delta(masked))
                header_line = True
            structural_hit = _scan_structural_line(masked, "ts", ts_class_context=class_context)
            if ts_block_kind == "class":
                if not header_line:
                    ts_block_depth += _ts_code_brace_delta(masked)
                if ts_block_depth <= 0:
                    ts_block_kind = None
                    ts_block_depth = 0
        else:
            for value in _generic_assignment_values(line):
                if not _is_exact_placeholder(value):
                    structural_hit = True
                    break
        if structural_hit and (line_number, "assignment-secret") not in seen:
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


def _verify_unchanged(
    root: Path,
    *,
    head_ref: str,
    head_sha: str,
    base_ref: str,
    base_ref_sha: str,
    main_ref: str,
    main_sha: str,
    manifest_digest: str,
) -> None:
    current_ref_result = _git(root, "symbolic-ref", "-q", "HEAD")
    if current_ref_result.returncode != 0:
        raise CheckError("检查期间 HEAD 不再指向任务分支（失败闭锁）")
    current_ref = current_ref_result.stdout.decode("utf-8", errors="replace").strip()
    if current_ref != head_ref:
        raise CheckError("检查期间 HEAD 分支引用发生变化（失败闭锁）")
    current_head = _git_text(root, "rev-parse", "--verify", "HEAD")
    if current_head != head_sha:
        raise CheckError("检查期间 HEAD 提交发生变化（失败闭锁）")
    main_check = _git(root, "show-ref", "--verify", "--quiet", main_ref)
    if main_check.returncode != 0:
        raise CheckError("检查期间固定本地主线引用消失（失败闭锁）")
    current_main = _git_text(
        root, "rev-parse", "--verify", "--end-of-options", f"{main_ref}^{{commit}}"
    )
    if current_main != main_sha:
        raise CheckError("检查期间固定本地主线引用发生变化（失败闭锁）")
    _, current_digest = _staged_manifest(root, head_sha)
    if current_digest != manifest_digest:
        raise CheckError("检查期间暂存区发生变化（失败闭锁）")
    if not HEX_COMMIT_RE.fullmatch(base_ref):
        check = _git(root, "show-ref", "--verify", "--quiet", base_ref)
        if check.returncode != 0:
            raise CheckError("检查期间基线引用消失（失败闭锁）")
        current_base = _git_text(
            root, "rev-parse", "--verify", "--end-of-options", f"{base_ref}^{{commit}}"
        )
        if current_base != base_ref_sha:
            raise CheckError("检查期间基线引用发生变化（失败闭锁）")


def _collect_context(
    scope_raw: list[str], base_ref_arg: str | None, max_file_bytes: int
) -> tuple[Context, list[str], list[SecretFinding], list[str]]:
    root = _resolve_repo_root()
    head_ref, branch = _resolve_head_ref(root)
    violations: list[str] = []
    if branch in {"main", "master"}:
        violations.append(f"禁止直接在 {branch} 上提交；请在任务分支提交")
    elif not BRANCH_RE.match(branch):
        violations.append(
            f"分支名 {branch!r} 不符合任务分支格式 <area>/<slug>（可含 Issue 编号；"
            "获准免 Issue 的轻量任务可用无编号 slug；小写字母/数字/._-）"
        )
    main_ref, main_sha = _resolve_fixed_main(root)
    if base_ref_arg is None:
        base_ref, base_ref_sha = main_ref, main_sha
    else:
        base_ref, base_ref_sha = _resolve_base_ref(root, base_ref_arg)
    head_sha = _git_text(root, "rev-parse", "--verify", "HEAD")
    main_merge_result = _git(root, "merge-base", head_sha, main_sha)
    if main_merge_result.returncode != 0:
        raise CheckError(f"无法计算固定 HEAD 与固定本地主线 {main_ref} 的 merge-base（失败闭锁）")
    main_merge_base = main_merge_result.stdout.decode("utf-8", errors="replace").strip()
    if main_merge_base != main_sha:
        violations.append(
            f"任务分支基线落后于固定本地主线 {main_ref}：merge-base={main_merge_base}，"
            f"当前主线={main_sha}；显式 --base-ref 不能绕过主线祖先检查，请先同步最新主线并重新验证"
        )
    if base_ref == main_ref and base_ref_sha == main_sha:
        base_sha = main_merge_base
    else:
        merge_base_result = _git(root, "merge-base", head_sha, base_ref_sha)
        if merge_base_result.returncode != 0:
            raise CheckError(f"无法计算固定 HEAD 与基线 {base_ref} 的 merge-base（失败闭锁）")
        base_sha = merge_base_result.stdout.decode("utf-8", errors="replace").strip()
        if base_sha != base_ref_sha:
            violations.append(
                f"任务分支基线落后于 {base_ref}：merge-base={base_sha}，"
                f"当前基线={base_ref_sha}；请先同步最新主线并重新验证"
            )
    unmerged = _git_raw_fields(root, "ls-files", "-u", "-z")
    if unmerged:
        raise CheckError("暂存区存在未解决冲突 unmerged（失败闭锁）")
    entries, staged_manifest_digest = _staged_manifest(root, head_sha)
    staged = tuple(entry.path for entry in entries)
    if not staged:
        violations.append("暂存区为空：请用显式 git add <paths> 暂存本次范围")
    untracked = _git_nul_paths(root, "ls-files", "--others", "--exclude-standard", "-z")
    scopes = [_normalize_scope(raw) for raw in scope_raw]
    in_scope: set[str] = set()
    if not scopes:
        violations.append("未显式指定 --scope：显式范围不可缺省，禁止缺省放行全部暂存内容")
    else:
        outside: list[str] = []
        for entry in entries:
            if any(_matches_scope(entry.path, scope) for scope in scopes):
                in_scope.add(entry.path)
            else:
                outside.append(entry.path)
        if outside:
            violations.append("暂存范围外文件（--scope 拒绝）：" + ", ".join(outside))
    context = Context(
        root=root,
        branch=branch,
        base_ref=base_ref,
        base_sha=base_sha,
        head_sha=head_sha,
        staged=staged,
        untracked=untracked,
        staged_manifest_digest=staged_manifest_digest,
    )
    sensitive_findings: list[SecretFinding] = []
    large_files: list[str] = []
    for entry in entries:
        # 范围外条目完全不读取大小/内容；缺省 scope 时全部不读取，只报告缺省错误。
        if entry.path not in in_scope:
            continue
        reason = _forbidden_path_reason(entry.path)
        if reason:
            violations.append(f"{entry.path}: {reason}")
            continue
        if entry.status == "D":
            continue  # 仅明确 D 可无新 blob；删除旧内容不读取
        size_result = _git(root, "cat-file", "-s", entry.new_oid)
        if size_result.returncode != 0:
            raise CheckError(f"{entry.path}: 无法读取暂存对象大小（失败闭锁）")
        try:
            size = int(size_result.stdout.decode("ascii", errors="replace").strip() or "0")
        except ValueError:
            raise CheckError(f"{entry.path}: 暂存对象大小元数据异常（失败闭锁）") from None
        if size > max_file_bytes:
            large_files.append(f"{entry.path}（{size} 字节，超过限制 {max_file_bytes} 字节）")
            continue
        content_result = _git(root, "cat-file", "blob", entry.new_oid)
        if content_result.returncode != 0:
            raise CheckError(f"{entry.path}: 无法读取暂存内容（失败闭锁）")
        sensitive_findings.extend(_scan_secret_text(entry.path, content_result.stdout))
    _verify_unchanged(
        root,
        head_ref=head_ref,
        head_sha=head_sha,
        base_ref=base_ref,
        base_ref_sha=base_ref_sha,
        main_ref=main_ref,
        main_sha=main_sha,
        manifest_digest=staged_manifest_digest,
    )
    return context, violations, sensitive_findings, large_files


def _print_report(
    context: Context,
    violations: list[str],
    sensitive_findings: list[SecretFinding],
    large_files: list[str],
    message_problems: list[str],
) -> int:
    failed = bool(violations or sensitive_findings or large_files or message_problems)
    print("== 轻量提交前检查（staged-only，不自动安装钩子）==")
    print(f"分支：{context.branch}")
    print(f"基线：{context.base_ref} @ {context.base_sha}")
    print(f"HEAD：{context.head_sha}")
    print(f"暂存范围（{len(context.staged)} 个文件）：")
    for path in context.staged:
        print(f"  - {path}")
    if context.untracked:
        print("未跟踪文件（仅路径名，不作为暂存校验输入；不会自动暂存，已保持原样）：")
        for path in context.untracked:
            print(f"  - {path}")
    print(
        "未暂存修改/未跟踪文件：不主动比较未暂存业务内容（不执行工作区 git diff 内容比较），"
        "未暂存/未跟踪内容仅提示并保持原样、不作为暂存校验输入（不会包含在提交中，"
        "也不会被暂存、重置或清理）。"
    )
    if message_problems:
        print("提交信息：FAIL（" + "；".join(message_problems) + "）")
    else:
        print("提交信息：PASS（Conventional Commits 中文）")
    if violations:
        print("范围/分支/基线与文件策略：FAIL")
        for item in violations:
            print(f"  - {item}")
    else:
        print("范围/分支/基线与文件策略：PASS")
    if sensitive_findings:
        print("敏感信息检测：FAIL（内容已隐去，不输出匹配值）")
        for finding in sensitive_findings:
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
    print(
        f"  - 暂存元数据清单 SHA256：{context.staged_manifest_digest}"
        "（固定 HEAD 与 index 的 raw -z --no-abbrev --no-renames 路径/模式/OID/状态元数据；"
        "不读取暂存内容，也不写入 Git 对象）"
    )
    print(
        "  - 离线边界：独立固定本地 refs/remotes/origin/main 并末检；显式全限定 ref/完整 SHA "
        "基线仍需通过固定主线祖先检查；"
        "不查询远端，禁止静默回退 main、同名 tag 或 HEAD 伪造。"
    )
    print(
        "  - 路径与大小检查前只生成元数据清单，不对被拒内容做全量二进制补丁 diff，"
        "也不执行工作区未暂存内容 diff 比较；"
        "拒绝冲突/gitlink/未知状态/有损路径，仅明确 D 可无新 blob；"
        "枚举/大小/内容读取失败均退出 2 闭锁。"
    )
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
        help=(
            "显式暂存范围（必填，可重复）：文件、目录前缀或单段 glob；缺省拒绝，"
            "`*` 不跨目录，递归需显式 `**`"
        ),
    )
    parser.add_argument(
        "--base-ref",
        default=None,
        help=(
            "可选固定基线：refs/remotes/...（默认 refs/remotes/origin/main，不降级）或完整提交 SHA"
        ),
    )
    parser.add_argument(
        "--message", help="提交信息（Conventional Commits 中文；无消息不得完整 PASS）"
    )
    parser.add_argument(
        "--message-file",
        type=Path,
        help="从可信普通文件读取提交信息（忽略 # 注释行；拒绝链接及环境文件）",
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
        message_problems: list[str]
        if args.message is not None:
            message_problems = _validate_message(args.message, from_file=False)
        elif args.message_file is not None:
            raw = _read_message_file(args.message_file)
            message_problems = _validate_message(raw, from_file=True)
        else:
            message_problems = [
                "未提供提交信息：不能完整 PASS（请使用 --message 或 --message-file）"
            ]
        context, violations, sensitive_findings, large_files = _collect_context(
            args.scope, args.base_ref, args.max_file_bytes
        )
        return _print_report(context, violations, sensitive_findings, large_files, message_problems)
    except CheckError as error:
        print(f"[ERROR] {error}", file=sys.stderr)
        return EXIT_ERROR


if __name__ == "__main__":
    raise SystemExit(main())
