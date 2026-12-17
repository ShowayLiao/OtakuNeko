"""Explicit local .env loading for the Host CLI.

The file is loaded only by the CLI, never by the Core/Runtime. Existing process
environment variables win; values are never printed or included in errors.
"""

from __future__ import annotations

import os
import re
from collections.abc import MutableMapping
from pathlib import Path

_ENV_KEY = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")


class EnvFileError(ValueError):
    """The env file is unreadable or malformed; messages never include values."""


def load_env_file(
    path: str | Path,
    *,
    environ: MutableMapping[str, str] | None = None,
) -> bool:
    """Load KEY=VALUE lines into the process environment without overriding it.

    Returns False when the file does not exist (the default ``.env`` is optional).
    """

    env_path = Path(path)
    if not env_path.is_file():
        return False
    try:
        lines = env_path.read_text(encoding="utf-8").splitlines()
    except OSError as error:
        raise EnvFileError("env file cannot be read") from error
    target = os.environ if environ is None else environ
    for number, raw in enumerate(lines, start=1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export ") :].lstrip()
        name, separator, value = line.partition("=")
        name = name.strip()
        if not separator or not _ENV_KEY.fullmatch(name):
            raise EnvFileError(f"invalid env file line {number}")
        cleaned = value.strip()
        if len(cleaned) >= 2 and cleaned[0] == cleaned[-1] and cleaned[0] in {'"', "'"}:
            cleaned = cleaned[1:-1]
        if name not in target:
            target[name] = cleaned
    return True


__all__ = ["EnvFileError", "load_env_file"]
