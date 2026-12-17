"""Durable local spill for opt-in Debug Capture payloads.

The runtime-facing capture store is intentionally in-process: payloads are
redacted, size bounded and short lived. That means a backend restart wipes the
inspectable bodies even though the Journal keeps the Run. This module lets the
host composition persist every accepted capture fact under the local data
directory and rehydrate it at startup.

Trust rules do not change: the spill only stores facts the Runtime already
redacted and truncated, files are byte-budgeted and TTL pruned, and Inspector
reads are still authorized by the in-memory store (tenant/principal/run), never
by the file layout. The spill is a diagnostic aid, so any filesystem failure is
swallowed instead of failing a Run.
"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

from harness_core.contracts.debug_capture import DebugCaptureFact
from harness_host.debug_capture import DebugCaptureStore, SafeDebugCapturePort

SPILL_DIR_NAME = "debug-captures"
DEFAULT_TTL = timedelta(hours=24)
DEFAULT_MAX_TOTAL_BYTES = 512 * 1024 * 1024


class DebugCaptureSpill:
    """Append-only per-run capture journal under the local data directory."""

    def __init__(
        self,
        directory: Path,
        *,
        ttl: timedelta = DEFAULT_TTL,
        max_total_bytes: int = DEFAULT_MAX_TOTAL_BYTES,
    ) -> None:
        self._dir = directory
        self._ttl = ttl
        self._max_total_bytes = max(0, max_total_bytes)
        self._available = True
        try:
            self._dir.mkdir(parents=True, exist_ok=True)
        except OSError:
            self._available = False
            return
        self._prune()

    @property
    def directory(self) -> Path:
        return self._dir

    def save(self, fact: DebugCaptureFact, *, expires_at: datetime) -> None:
        """Persist one accepted capture fact; failures are silent (diagnostic aid)."""

        if not self._available:
            return
        record = {
            "expires_at": _iso(expires_at),
            "fact": fact.to_dict(),
        }
        try:
            with self._path(fact.run_id).open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(record, ensure_ascii=False, sort_keys=True))
                handle.write("\n")
        except OSError:
            return
        self._enforce_budget()

    def load(self) -> list[DebugCaptureFact]:
        """Return non-expired, structurally valid facts stored by an earlier process."""

        if not self._available:
            return []
        now = datetime.now(UTC)
        facts: list[DebugCaptureFact] = []
        for path in self._files():
            try:
                lines = path.read_text(encoding="utf-8").splitlines()
            except OSError:
                continue
            for line in lines:
                try:
                    record = json.loads(line)
                    expires_at = datetime.fromisoformat(str(record["expires_at"]))
                    if expires_at.tzinfo is None:
                        expires_at = expires_at.replace(tzinfo=UTC)
                    if expires_at <= now:
                        continue
                    facts.append(DebugCaptureFact.from_dict(record["fact"]))
                except Exception:  # noqa: BLE001 - a corrupt diagnostic file must never fail startup
                    continue
        return facts

    def _path(self, run_id: str) -> Path:
        digest = hashlib.sha256(run_id.encode("utf-8")).hexdigest()[:20]
        return self._dir / f"captures-{digest}.jsonl"

    def _files(self) -> list[Path]:
        try:
            return sorted(
                (path for path in self._dir.glob("*.jsonl") if path.is_file()),
                key=lambda path: path.stat().st_mtime,
            )
        except OSError:
            return []

    def _prune(self) -> None:
        cutoff = datetime.now(UTC) - self._ttl
        for path in self._files():
            try:
                if datetime.fromtimestamp(path.stat().st_mtime, UTC) <= cutoff:
                    path.unlink()
            except OSError:
                continue
        self._enforce_budget()

    def _enforce_budget(self) -> None:
        try:
            files = self._files()
            total = sum(path.stat().st_size for path in files)
        except OSError:
            return
        while total > self._max_total_bytes and len(files) > 1:
            oldest = files.pop(0)
            try:
                total -= oldest.stat().st_size
                oldest.unlink()
            except OSError:
                continue


class SpillingDebugCapturePort(SafeDebugCapturePort):
    """Capture port that keeps the in-memory store and mirrors accepted facts to disk."""

    def __init__(self, store: DebugCaptureStore, spill: DebugCaptureSpill) -> None:
        super().__init__(store)
        self._spill = spill

    async def capture(self, fact: DebugCaptureFact) -> None:
        await super().capture(fact)
        self._spill.save(fact, expires_at=self._store.expiry_for(fact))


def restore_spilled_captures(store: DebugCaptureStore, spill: DebugCaptureSpill) -> int:
    """Rehydrate persisted capture facts into the in-memory store; returns the count."""

    restored = 0
    for fact in spill.load():
        store.restore(fact)
        restored += 1
    return restored


def _iso(value: datetime) -> str:
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


__all__ = [
    "DEFAULT_MAX_TOTAL_BYTES",
    "DEFAULT_TTL",
    "DebugCaptureSpill",
    "SPILL_DIR_NAME",
    "SpillingDebugCapturePort",
    "restore_spilled_captures",
]
