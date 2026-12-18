"""Versioned SQLite migrations for the Harness Journal."""

from __future__ import annotations

import json
import sqlite3

from .schema import (
    SCHEMA_V1,
    SCHEMA_V2,
    SCHEMA_V3,
    SCHEMA_V4,
    SCHEMA_V5,
    SCHEMA_V6,
    SCHEMA_V7,
    SCHEMA_V8,
    SCHEMA_V9,
    SCHEMA_V10,
    SCHEMA_V11,
    SCHEMA_V12,
    SCHEMA_V13,
    SCHEMA_V14,
    SCHEMA_V15,
    SCHEMA_V16,
    SCHEMA_V17,
    SCHEMA_V18,
    SCHEMA_VERSION,
)


class UnsupportedJournalSchema(ValueError):
    """The database was created by a schema version this adapter cannot read."""


def apply_migrations(connection: sqlite3.Connection) -> None:
    version = int(connection.execute("PRAGMA user_version").fetchone()[0])
    if version > SCHEMA_VERSION:
        raise UnsupportedJournalSchema(
            f"Journal schema version {version} is newer than supported {SCHEMA_VERSION}"
        )
    if version == SCHEMA_VERSION:
        return
    # Every released version below the current one has a stepwise migration
    # below; deriving the set from SCHEMA_VERSION keeps the two in sync.
    if version not in range(SCHEMA_VERSION):
        raise UnsupportedJournalSchema(f"Journal schema version {version} has no migration")

    if version == 0:
        connection.execute("BEGIN IMMEDIATE")
        try:
            for statement in SCHEMA_V1:
                connection.execute(statement)
            connection.execute("PRAGMA user_version = 1")
            connection.commit()
        except BaseException:
            connection.rollback()
            raise

        version = 1

    if version == 1:
        connection.execute("BEGIN IMMEDIATE")
        try:
            for statement in SCHEMA_V2:
                connection.execute(statement)
            connection.execute("PRAGMA user_version = 2")
            connection.commit()
        except BaseException:
            connection.rollback()
            raise
        version = 2

    if version == 2:
        connection.execute("BEGIN IMMEDIATE")
        try:
            for statement in SCHEMA_V3:
                connection.execute(statement)
            connection.execute("PRAGMA user_version = 3")
            connection.commit()
        except BaseException:
            connection.rollback()
            raise
        version = 3

    if version == 3:
        connection.execute("BEGIN IMMEDIATE")
        try:
            for statement in SCHEMA_V4:
                connection.execute(statement)
            connection.execute("PRAGMA user_version = 4")
            connection.commit()
        except BaseException:
            connection.rollback()
            raise

        version = 4

    if version == 4:
        connection.execute("BEGIN IMMEDIATE")
        try:
            for statement in SCHEMA_V5:
                connection.execute(statement)
            connection.execute("PRAGMA user_version = 5")
            connection.commit()
        except BaseException:
            connection.rollback()
            raise

        version = 5

    if version == 5:
        connection.execute("BEGIN IMMEDIATE")
        try:
            for statement in SCHEMA_V6:
                connection.execute(statement)
            connection.execute("PRAGMA user_version = 6")
            connection.commit()
        except BaseException:
            connection.rollback()
            raise

        version = 6

    if version == 6:
        connection.execute("BEGIN IMMEDIATE")
        try:
            for statement in SCHEMA_V7:
                connection.execute(statement)
            connection.execute("PRAGMA user_version = 7")
            connection.commit()
        except BaseException:
            connection.rollback()
            raise

        version = 7

    if version == 7:
        connection.execute("BEGIN IMMEDIATE")
        try:
            for statement in SCHEMA_V8:
                connection.execute(statement)
            connection.execute("PRAGMA user_version = 8")
            connection.commit()
        except BaseException:
            connection.rollback()
            raise

        version = 8

    if version == 8:
        connection.execute("BEGIN IMMEDIATE")
        try:
            for statement in SCHEMA_V9:
                connection.execute(statement)
            connection.execute("PRAGMA user_version = 9")
            connection.commit()
        except BaseException:
            connection.rollback()
            raise

        version = 9

    if version == 9:
        connection.execute("BEGIN IMMEDIATE")
        try:
            for statement in SCHEMA_V10:
                connection.execute(statement)
            connection.execute("PRAGMA user_version = 10")
            connection.commit()
        except BaseException:
            connection.rollback()
            raise

        version = 10

    if version == 10:
        connection.execute("BEGIN IMMEDIATE")
        try:
            for statement in SCHEMA_V11:
                connection.execute(statement)
            connection.execute("PRAGMA user_version = 11")
            connection.commit()
        except BaseException:
            connection.rollback()
            raise

        version = 11

    if version == 11:
        connection.execute("BEGIN IMMEDIATE")
        try:
            for statement in SCHEMA_V12:
                connection.execute(statement)
            connection.execute("PRAGMA user_version = 12")
            connection.commit()
        except BaseException:
            connection.rollback()
            raise

        version = 12

    if version == 12:
        connection.execute("BEGIN IMMEDIATE")
        try:
            for statement in SCHEMA_V13:
                connection.execute(statement)
            connection.execute("PRAGMA user_version = 13")
            connection.commit()
        except BaseException:
            connection.rollback()
            raise

        version = 13

    if version == 13:
        connection.execute("BEGIN IMMEDIATE")
        try:
            for statement in SCHEMA_V14:
                connection.execute(statement)
            connection.execute("PRAGMA user_version = 14")
            connection.commit()
        except BaseException:
            connection.rollback()
            raise

        version = 14

    if version == 14:
        connection.execute("BEGIN IMMEDIATE")
        try:
            for statement in SCHEMA_V15:
                connection.execute(statement)
            connection.execute("PRAGMA user_version = 15")
            connection.commit()
        except BaseException:
            connection.rollback()
            raise

        version = 15

    if version == 15:
        connection.execute("BEGIN IMMEDIATE")
        try:
            for statement in SCHEMA_V16:
                connection.execute(statement)
            _backfill_run_updated_at(connection)
            connection.execute("PRAGMA user_version = 16")
            connection.commit()
        except BaseException:
            connection.rollback()
            raise

        version = 16

    if version == 16:
        connection.execute("BEGIN IMMEDIATE")
        try:
            for statement in SCHEMA_V17:
                connection.execute(statement)
            connection.execute("PRAGMA user_version = 17")
            connection.commit()
        except BaseException:
            connection.rollback()
            raise

        version = 17

    if version == 17:
        connection.execute("BEGIN IMMEDIATE")
        try:
            for statement in SCHEMA_V18:
                connection.execute(statement)
            connection.execute("PRAGMA user_version = 18")
            connection.commit()
        except BaseException:
            connection.rollback()
            raise


def _backfill_run_updated_at(connection: sqlite3.Connection) -> None:
    """Populate ``runs.updated_at`` from the existing RunState projection.

    The column is added by SCHEMA_V16; historical rows keep their last known
    activity time so global ordering is meaningful immediately after upgrade.
    """
    rows = connection.execute(
        "SELECT run_id, state_json FROM runs WHERE updated_at IS NULL"
    ).fetchall()
    for run_id, state_json in rows:
        updated_at: str | None = None
        try:
            payload = json.loads(state_json)
        except (TypeError, ValueError):
            payload = None
        if isinstance(payload, dict):
            candidate = payload.get("updated_at")
            if isinstance(candidate, str) and candidate:
                updated_at = candidate
        connection.execute("UPDATE runs SET updated_at = ? WHERE run_id = ?", (updated_at, run_id))


__all__ = ["UnsupportedJournalSchema", "apply_migrations"]
