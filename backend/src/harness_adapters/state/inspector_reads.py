"""受界只读聚合切面：Host Run Inspector 的唯一 Journal 读路径。

这些函数只接收已打开只读连接的 ``sqlite3.Connection``，在单个
``BEGIN DEFERRED`` 事务内完成 owner 校验、Run 状态、Step 与事件读取，因此
同一快照不会跨越并发提交撕裂。切面不做任何写入、不调用 Runtime、不读取原始
provider 数据；它只暴露已提交的耐久事实。
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass

from harness_core.contracts.events import EventEnvelope
from harness_core.contracts.execution import RunState, StepRecord

_OWNER_COLUMNS = (
    "o.run_id AS run_id, o.tenant_id AS tenant_id, o.principal_id AS principal_id, "
    "o.session_id AS session_id, o.principal_kind AS principal_kind, "
    "o.authorization_subject_ref AS authorization_subject_ref, "
    "o.delegation_ref AS delegation_ref"
)

# Runs 没有独立 created_at 列；不可变创建时间保存在 RunState JSON 内。
# 缺失时退回 updated_at，保证 keyset 排序键非空且稳定。
_RUN_SORT_KEY = "COALESCE(json_extract(r.state_json, '$.created_at'), r.updated_at, '')"


@dataclass(frozen=True, slots=True)
class InspectorOwner:
    run_id: str
    tenant_id: str
    principal_id: str
    session_id: str
    principal_kind: str
    authorization_subject_ref: str | None
    delegation_ref: str | None


@dataclass(frozen=True, slots=True)
class InspectorRunSlice:
    """一个 Run 在单一读事务内的有界切面。"""

    owner: InspectorOwner
    state: RunState
    steps: tuple[StepRecord, ...]
    events: tuple[EventEnvelope, ...]
    earliest_sequence: int
    completed_through: int
    has_more: bool


@dataclass(frozen=True, slots=True)
class InspectorRunRow:
    run_id: str
    session_id: str
    state: RunState
    sort_key: str


def _decode_object(raw: object) -> dict[str, object]:
    if not isinstance(raw, str):
        raise ValueError("stored contract JSON must be text")
    decoded = json.loads(raw)
    if not isinstance(decoded, dict):
        raise ValueError("stored contract JSON must be an object")
    return decoded


def _run_state(raw: object) -> RunState:
    return RunState.from_dict(_decode_object(raw))


def _owner_from_row(row: sqlite3.Row) -> InspectorOwner:
    return InspectorOwner(
        run_id=str(row["run_id"]),
        tenant_id=str(row["tenant_id"]),
        principal_id=str(row["principal_id"]),
        session_id=str(row["session_id"]),
        principal_kind=str(row["principal_kind"]),
        authorization_subject_ref=row["authorization_subject_ref"],
        delegation_ref=row["delegation_ref"],
    )


def read_run_slice(
    connection: sqlite3.Connection,
    *,
    tenant_id: str,
    owner_ref: str,
    session_id: str,
    run_id: str,
    after_sequence: int = 0,
    event_limit: int,
    through_sequence: int | None = None,
) -> InspectorRunSlice | None:
    """在一个读事务内读取 owner、状态、Step 与至多 ``event_limit`` 条事件。

    返回 ``None`` 表示 Run 对给定身份/会话不可见（与不存在同样处理）。
    """

    if event_limit < 0:
        raise ValueError("event_limit must be non-negative")
    if after_sequence < 0:
        raise ValueError("after_sequence must be non-negative")
    connection.execute("BEGIN DEFERRED")
    try:
        slice_ = _read_committed(
            connection,
            tenant_id=tenant_id,
            owner_ref=owner_ref,
            session_id=session_id,
            run_id=run_id,
            after_sequence=after_sequence,
            event_limit=event_limit,
            through_sequence=through_sequence,
        )
    except BaseException:
        connection.execute("ROLLBACK")
        raise
    connection.execute("COMMIT")
    return slice_


def _read_committed(
    connection: sqlite3.Connection,
    *,
    tenant_id: str,
    owner_ref: str,
    session_id: str,
    run_id: str,
    after_sequence: int,
    event_limit: int,
    through_sequence: int | None,
) -> InspectorRunSlice | None:
    owner_row = connection.execute(
        f"""SELECT {_OWNER_COLUMNS} FROM run_owners AS o
            WHERE o.run_id = ? AND o.tenant_id = ?
              AND COALESCE(o.authorization_subject_ref, o.principal_id) = ?
              AND o.session_id = ?""",
        (run_id, tenant_id, owner_ref, session_id),
    ).fetchone()
    if owner_row is None:
        return None
    owner = _owner_from_row(owner_row)
    state_row = connection.execute(
        "SELECT state_json FROM runs WHERE run_id = ?", (run_id,)
    ).fetchone()
    if state_row is None:
        return None
    state = _run_state(state_row["state_json"])
    steps = tuple(
        StepRecord.from_dict(_decode_object(row["step_json"]))
        for row in connection.execute(
            "SELECT step_json FROM steps WHERE run_id = ? ORDER BY rowid", (run_id,)
        ).fetchall()
    )
    bounds = connection.execute(
        """SELECT MIN(sequence) AS earliest, MAX(sequence) AS latest
           FROM runtime_events WHERE run_id = ?""",
        (run_id,),
    ).fetchone()
    earliest = 0 if bounds["earliest"] is None else int(bounds["earliest"])
    completed_through = 0 if bounds["latest"] is None else int(bounds["latest"])
    if completed_through == 0:
        return InspectorRunSlice(
            owner=owner,
            state=state,
            steps=steps,
            events=(),
            earliest_sequence=0,
            completed_through=0,
            has_more=False,
        )
    upper = completed_through
    if through_sequence is not None:
        upper = min(upper, through_sequence)
    rows = connection.execute(
        """SELECT event_json FROM runtime_events
           WHERE run_id = ? AND sequence > ? AND sequence <= ?
           ORDER BY sequence LIMIT ?""",
        (run_id, after_sequence, upper, event_limit + 1),
    ).fetchall()
    events = tuple(
        EventEnvelope.from_dict(_decode_object(row["event_json"])) for row in rows[:event_limit]
    )
    return InspectorRunSlice(
        owner=owner,
        state=state,
        steps=steps,
        events=events,
        earliest_sequence=earliest,
        completed_through=completed_through,
        has_more=len(rows) > event_limit,
    )


def list_owner_runs(
    connection: sqlite3.Connection,
    *,
    tenant_id: str,
    owner_ref: str,
    limit: int,
    after_sort_key: str | None = None,
    after_run_id: str | None = None,
    statuses: Sequence[str] | None = None,
    query: str | None = None,
    since: str | None = None,
    until: str | None = None,
) -> tuple[InspectorRunRow, ...]:
    """按不可变 ``(created_at, run_id)`` 倒序读取身份可见的 Run 摘要行。

    Optional normalized filters are applied in the same owner-scoped statement so
    a page can never contain a row that another filter excludes. Date bounds are
    inclusive and compared at second granularity on the sort key prefix.
    """

    if limit < 1:
        raise ValueError("limit must be positive")
    if (after_sort_key is None) != (after_run_id is None):
        raise ValueError("keyset components must be provided together")
    sql = f"""SELECT {_OWNER_COLUMNS}, r.state_json AS state_json,
                     {_RUN_SORT_KEY} AS sort_key
              FROM run_owners AS o JOIN runs AS r ON r.run_id = o.run_id
              WHERE o.tenant_id = ?
                AND COALESCE(o.authorization_subject_ref, o.principal_id) = ?
                AND o.session_id IS NOT NULL AND o.session_id != ''"""
    parameters: list[object] = [tenant_id, owner_ref]
    if statuses:
        placeholders = ", ".join("?" for _ in statuses)
        sql += f" AND json_extract(r.state_json, '$.status') IN ({placeholders})"
        parameters.extend(statuses)
    if query:
        sql += " AND (instr(o.run_id, ?) > 0 OR instr(o.session_id, ?) > 0)"
        parameters.extend((query, query))
    if since is not None:
        sql += f" AND substr({_RUN_SORT_KEY}, 1, 19) >= ?"
        parameters.append(since)
    if until is not None:
        sql += f" AND substr({_RUN_SORT_KEY}, 1, 19) <= ?"
        parameters.append(until)
    if after_sort_key is not None:
        # '~' sorts after every character a timestamp/run id can contain, so the
        # dense keyset behaves exactly like Python's string ordering.
        sql += f" AND (({_RUN_SORT_KEY} || '~'), o.run_id) < ((?) || '~', ?)"
        parameters.extend((after_sort_key, after_run_id))
    sql += " ORDER BY sort_key DESC, o.run_id DESC LIMIT ?"
    parameters.append(limit)
    connection.execute("BEGIN DEFERRED")
    try:
        rows = connection.execute(sql, parameters).fetchall()
    except BaseException:
        connection.execute("ROLLBACK")
        raise
    connection.execute("COMMIT")
    return tuple(
        InspectorRunRow(
            run_id=str(row["run_id"]),
            session_id=str(row["session_id"]),
            state=_run_state(row["state_json"]),
            sort_key=str(row["sort_key"]),
        )
        for row in rows
    )
