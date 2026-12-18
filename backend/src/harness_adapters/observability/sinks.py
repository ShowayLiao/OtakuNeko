"""把安全投影追加到 JSON Lines 文件或已打开的文本流。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import TextIO

from harness_core.observability.metrics import RunMetrics
from harness_core.observability.projection import SafeRunTrace


class JSONLTraceSink:
    def __init__(self, target: str | Path | TextIO) -> None:
        self._target: Path | TextIO = Path(target) if isinstance(target, (str, Path)) else target

    def write(self, trace: SafeRunTrace, metrics: RunMetrics) -> None:
        records = (
            {"record_type": "trace", "trace": trace.to_dict()},
            {"record_type": "metrics", "metrics": metrics.to_dict()},
        )
        payload = "".join(
            json.dumps(record, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n"
            for record in records
        )
        if isinstance(self._target, Path):
            self._target.parent.mkdir(parents=True, exist_ok=True)
            with self._target.open("a", encoding="utf-8", newline="\n") as stream:
                stream.write(payload)
            return
        self._target.write(payload)
        self._target.flush()


__all__ = ["JSONLTraceSink"]
