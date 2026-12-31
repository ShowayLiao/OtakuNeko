from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from otakuneko_infrastructure.database import SqlExecutor
from otakuneko_services.normalization import like_pattern, normalize_catalog_title


def _dict(row: Any | None) -> dict[str, Any] | None:
    if row is None:
        return None
    return dict(row)


def _timestamp_text(value: Any | None) -> str | None:
    if value is None:
        return None
    if isinstance(value, str):
        return value
    return str(value.isoformat())


def _json_result(value: Any | None, *, dialect: str = "sqlite") -> Any | None:
    if value is None:
        return None
    if dialect == "postgresql":
        return value
    if isinstance(value, str):
        return json.loads(value)
    return value


def _normalize_business_event(row: dict[str, Any], *, dialect: str = "sqlite") -> dict[str, Any]:
    row["sequence"] = int(row["sequence"])
    row["event_id"] = str(row["event_id"])
    for key in ("owner_id", "media_id", "entity_id", "operation_id"):
        value = row.get(key)
        row[key] = str(value) if value is not None else None
    row["occurred_at"] = _timestamp_text(row.get("occurred_at"))
    row["recorded_at"] = _timestamp_text(row.get("recorded_at")) or ""
    row["old_value"] = _json_result(row.pop("old_value_json", None), dialect=dialect)
    row["new_value"] = _json_result(row.pop("new_value_json", None), dialect=dialect)
    row["source_reference"] = _json_result(row.pop("source_reference_json", None), dialect=dialect)
    row["payload_version"] = int(row.get("payload_version") or 1)
    return row


class BusinessRepositories:
    """Transaction-scoped repository operations shared by both database dialects."""

    def __init__(self, executor: SqlExecutor) -> None:
        self.executor = executor
        self.dialect = executor.dialect

    def execute(self, sql: str, parameters: tuple[Any, ...] = ()) -> Any:
        return self.executor.execute(sql, parameters)

    def _id(self, value: str) -> Any:
        return self.executor.id_value(value)

    def _try_id(self, value: str) -> tuple[bool, Any]:
        """Parse an identifier for lookups without turning non-UUID input into 500."""
        try:
            return True, self.executor.id_value(value)
        except ValueError:
            return False, None

    def _date(self, value: str) -> Any:
        return self.executor.date_value(value)

    def _json(self, value: Any) -> Any:
        return self.executor.json_value(value)

    def create_user(self, user_id: str, tenant_id: str, display_name: str, now: str) -> None:
        self.execute(
            "INSERT INTO users(user_id, tenant_id, display_name, status, "
            "created_at, updated_at) VALUES(?, ?, ?, 'active', ?, ?)",
            (self._id(user_id), tenant_id, display_name, self._date(now), self._date(now)),
        )

    def get_user(self, tenant_id: str, user_id: str) -> dict[str, Any] | None:
        return _dict(
            self.execute(
                "SELECT * FROM users WHERE tenant_id=? AND user_id=?",
                (tenant_id, self._id(user_id)),
            ).fetchone()
        )

    def get_user_by_id(self, user_id: str) -> dict[str, Any] | None:
        return _dict(
            self.execute("SELECT * FROM users WHERE user_id=?", (self._id(user_id),)).fetchone()
        )

    def get_local_owner(self) -> dict[str, Any] | None:
        return _dict(
            self.execute(
                "SELECT u.* FROM local_owner_setup s JOIN users u ON "
                "u.tenant_id=s.tenant_id AND u.user_id=s.user_id WHERE "
                "s.singleton=1"
            ).fetchone()
        )

    def create_local_owner(self, user_id: str, tenant_id: str, display_name: str, now: str) -> None:
        self.create_user(user_id, tenant_id, display_name, now)
        self.execute(
            "INSERT INTO local_owner_setup(singleton, tenant_id, user_id, "
            "completed_at) VALUES(1, ?, ?, ?)",
            (tenant_id, self._id(user_id), self._date(now)),
        )

    def create_external_identity(
        self, identity_id: str, user_id: str, issuer: str, subject: str, now: str
    ) -> None:
        self.execute(
            "INSERT INTO external_identities(identity_id, user_id, issuer, "
            "stable_subject, created_at) VALUES(?, ?, ?, ?, ?)",
            (self._id(identity_id), self._id(user_id), issuer, subject, self._date(now)),
        )

    def get_identity(self, issuer: str, stable_subject: str) -> dict[str, Any] | None:
        row = _dict(
            self.execute(
                "SELECT e.*, u.tenant_id, u.status FROM external_identities e JOIN "
                "users u ON u.user_id=e.user_id WHERE e.issuer=? AND "
                "e.stable_subject=?",
                (issuer, stable_subject),
            ).fetchone()
        )
        if row:
            row["user_id"] = str(row["user_id"])
        return row

    def get_identity_by_id(self, identity_id: str) -> dict[str, Any] | None:
        row = _dict(
            self.execute(
                "SELECT * FROM external_identities WHERE identity_id=?", (self._id(identity_id),)
            ).fetchone()
        )
        if row:
            row["user_id"] = str(row["user_id"])
        return row

    def count_user_identities(self, user_id: str) -> int:
        row = self.execute(
            "SELECT count(*) AS count FROM external_identities WHERE user_id=?",
            (self._id(user_id),),
        ).fetchone()
        return int(row["count"])

    def lock_user_for_update(self, user_id: str) -> None:
        """Serialize account identity changes for one user on both supported databases."""
        if self.dialect == "postgresql":
            self.execute(
                "SELECT user_id FROM users WHERE user_id=? FOR UPDATE",
                (self._id(user_id),),
            ).fetchone()
        else:
            self.execute(
                "UPDATE users SET user_id=user_id WHERE user_id=?",
                (self._id(user_id),),
            )

    def delete_external_identity(self, identity_id: str) -> None:
        self.execute(
            "DELETE FROM external_identities WHERE identity_id=?", (self._id(identity_id),)
        )

    def create_password_credential(
        self,
        credential_id: str,
        user_id: str,
        username: str,
        normalized_username: str,
        password_hash: str,
        recovery_code_hash: str | None,
        now: str,
    ) -> None:
        self.execute(
            "INSERT INTO password_credentials(credential_id,user_id,username,"
            "normalized_username,password_hash,recovery_code_hash,failed_attempts,"
            "locked_until,created_at,updated_at) VALUES(?,?,?,?,?,?,0,NULL,?,?)",
            (
                self._id(credential_id),
                self._id(user_id),
                username,
                normalized_username,
                password_hash,
                recovery_code_hash,
                self._date(now),
                self._date(now),
            ),
        )

    def _password_credential_row(self, row: Any | None) -> dict[str, Any] | None:
        credential = _dict(row)
        if credential:
            credential["credential_id"] = str(credential["credential_id"])
            credential["user_id"] = str(credential["user_id"])
        return credential

    def get_password_credential_by_username(
        self, normalized_username: str
    ) -> dict[str, Any] | None:
        return self._password_credential_row(
            self.execute(
                "SELECT p.*,u.tenant_id,u.status AS user_status,u.display_name FROM "
                "password_credentials p JOIN users u ON u.user_id=p.user_id "
                "WHERE p.normalized_username=?",
                (normalized_username,),
            ).fetchone()
        )

    def get_password_credential_by_user_id(self, user_id: str) -> dict[str, Any] | None:
        return self._password_credential_row(
            self.execute(
                "SELECT p.*,u.tenant_id,u.status AS user_status,u.display_name FROM "
                "password_credentials p JOIN users u ON u.user_id=p.user_id "
                "WHERE p.user_id=?",
                (self._id(user_id),),
            ).fetchone()
        )

    def record_password_login_failure(
        self,
        credential_id: str,
        failed_attempts: int,
        locked_until: str | None,
        now: str,
    ) -> None:
        self.execute(
            "UPDATE password_credentials SET failed_attempts=?,locked_until=?,updated_at=? "
            "WHERE credential_id=?",
            (
                failed_attempts,
                self._date(locked_until) if locked_until is not None else None,
                self._date(now),
                self._id(credential_id),
            ),
        )

    def reset_password_login_failures(self, credential_id: str, now: str) -> None:
        self.execute(
            "UPDATE password_credentials SET failed_attempts=0,locked_until=NULL,updated_at=? "
            "WHERE credential_id=?",
            (self._date(now), self._id(credential_id)),
        )

    def update_password_hash(self, credential_id: str, password_hash: str, now: str) -> None:
        self.execute(
            "UPDATE password_credentials SET password_hash=?,failed_attempts=0,"
            "locked_until=NULL,updated_at=? WHERE credential_id=?",
            (password_hash, self._date(now), self._id(credential_id)),
        )

    def recover_password_credential(
        self,
        credential_id: str,
        expected_recovery_hash: str,
        password_hash: str,
        new_recovery_hash: str,
        now: str,
    ) -> bool:
        cursor = self.execute(
            "UPDATE password_credentials SET password_hash=?,recovery_code_hash=?,"
            "failed_attempts=0,locked_until=NULL,updated_at=? "
            "WHERE credential_id=? AND recovery_code_hash=?",
            (
                password_hash,
                new_recovery_hash,
                self._date(now),
                self._id(credential_id),
                expected_recovery_hash,
            ),
        )
        return int(cursor.rowcount) == 1

    def create_auth_session(
        self,
        session_id: str,
        user_id: str,
        digest: str,
        auth_method: str,
        issued_at: str,
        expires_at: str,
        *,
        absolute_expires_at: str | None = None,
        last_seen_at: str | None = None,
    ) -> None:
        absolute = absolute_expires_at if absolute_expires_at is not None else expires_at
        self.execute(
            "INSERT INTO auth_sessions(session_id,user_id,token_digest,auth_method,"
            "issued_at,expires_at,absolute_expires_at,last_seen_at) "
            "VALUES(?,?,?,?,?,?,?,?)",
            (
                self._id(session_id),
                self._id(user_id),
                digest,
                auth_method,
                self._date(issued_at),
                self._date(expires_at),
                self._date(absolute),
                self._date(last_seen_at) if last_seen_at is not None else None,
            ),
        )

    def get_auth_session_by_digest(self, digest: str) -> dict[str, Any] | None:
        row = _dict(
            self.execute(
                "SELECT s.*,u.tenant_id,u.status AS user_status FROM auth_sessions "
                "s JOIN users u ON u.user_id=s.user_id WHERE s.token_digest=?",
                (digest,),
            ).fetchone()
        )
        if row:
            row["user_id"] = str(row["user_id"])
            row["session_id"] = str(row["session_id"])
        return row

    def get_auth_session(self, session_id: str) -> dict[str, Any] | None:
        row = _dict(
            self.execute(
                "SELECT s.*,u.tenant_id,u.status AS user_status FROM auth_sessions "
                "s JOIN users u ON u.user_id=s.user_id WHERE s.session_id=?",
                (self._id(session_id),),
            ).fetchone()
        )
        if row:
            row["user_id"] = str(row["user_id"])
            row["session_id"] = str(row["session_id"])
        return row

    def revoke_session(self, session_id: str, now: str) -> None:
        self.execute(
            "UPDATE auth_sessions SET revoked_at=? WHERE session_id=? AND revoked_at IS NULL",
            (self._date(now), self._id(session_id)),
        )

    def revoke_user_sessions(self, user_id: str, now: str) -> None:
        self.execute(
            "UPDATE auth_sessions SET revoked_at=? WHERE user_id=? AND revoked_at IS NULL",
            (self._date(now), self._id(user_id)),
        )

    def revoke_other_user_sessions(self, user_id: str, keep_session_id: str, now: str) -> None:
        self.execute(
            "UPDATE auth_sessions SET revoked_at=? WHERE user_id=? AND session_id<>? "
            "AND revoked_at IS NULL",
            (self._date(now), self._id(user_id), self._id(keep_session_id)),
        )

    def touch_auth_session(self, session_id: str, last_seen_at: str, expires_at: str) -> None:
        self.execute(
            "UPDATE auth_sessions SET last_seen_at=?,expires_at=? WHERE session_id=? "
            "AND revoked_at IS NULL",
            (self._date(last_seen_at), self._date(expires_at), self._id(session_id)),
        )

    def record_legal_consent(
        self,
        consent_id: str,
        user_id: str,
        terms_version: str,
        privacy_version: str,
        accepted_at: str,
        scene: str,
    ) -> None:
        self.execute(
            "INSERT INTO legal_consents(consent_id,user_id,terms_version,"
            "privacy_version,accepted_at,scene) VALUES(?,?,?,?,?,?)",
            (
                self._id(consent_id),
                self._id(user_id),
                terms_version,
                privacy_version,
                self._date(accepted_at),
                scene,
            ),
        )

    def list_legal_consents(self, user_id: str) -> list[dict[str, Any]]:
        rows = self.execute(
            "SELECT consent_id,user_id,terms_version,privacy_version,accepted_at,scene "
            "FROM legal_consents WHERE user_id=? ORDER BY accepted_at DESC, consent_id DESC",
            (self._id(user_id),),
        ).fetchall()
        result: list[dict[str, Any]] = []
        for raw in rows:
            item = _dict(raw)
            if item is not None:
                item["consent_id"] = str(item["consent_id"])
                item["user_id"] = str(item["user_id"])
                result.append(item)
        return result

    def disable_user(self, tenant_id: str, user_id: str, now: str) -> int:
        cursor = self.execute(
            "UPDATE users SET status='disabled',updated_at=? WHERE tenant_id=? "
            "AND user_id=? AND status='active'",
            (self._date(now), tenant_id, self._id(user_id)),
        )
        return int(cursor.rowcount)

    def clear_user_data(self, tenant_id: str, user_id: str) -> None:
        """Erase one user's business data while preserving identity and retained preferences."""

        from otakuneko_infrastructure.account_deletion import clear_account_data_rows

        clear_account_data_rows(self.executor, tenant_id=tenant_id, user_id=user_id)

    def delete_user_account(self, tenant_id: str, user_id: str, now: str) -> bool:
        """Purge one user's business facts and remove the identity atomically.

        Called only after the account service has re-verified the current
        password and locked the user row inside the same transaction.
        """

        from otakuneko_infrastructure.account_deletion import purge_account_rows

        purge_account_rows(self.executor, tenant_id=tenant_id, user_id=user_id)
        # Sessions reference users without cascade; erase them in the same
        # transaction so deleted-account tokens cannot linger or block deletion.
        self.execute("DELETE FROM auth_sessions WHERE user_id=?", (self._id(user_id),))
        cursor = self.execute(
            "DELETE FROM users WHERE tenant_id=? AND user_id=?",
            (tenant_id, self._id(user_id)),
        )
        return bool(cursor.rowcount)

    def create_delegation(
        self,
        delegation_id: str,
        tenant_id: str,
        owner_id: str,
        delegate_id: str,
        scopes: set[str] | frozenset[str],
        authorization_source: str,
        audit_id: str,
        expires_at: str,
        created_at: str,
    ) -> None:
        self.execute(
            "INSERT INTO "
            "delegation_grants(delegation_id,tenant_id,owner_id,delegate_principal_id,"
            "scopes_json,authorization_source,audit_id,expires_at,created_at) "
            "VALUES(?,?,?,?,?,?,?,?,?)",
            (
                self._id(delegation_id),
                tenant_id,
                self._id(owner_id),
                delegate_id,
                self._json(sorted(scopes)),
                authorization_source,
                self._id(audit_id),
                self._date(expires_at),
                self._date(created_at),
            ),
        )

    def get_delegation(self, delegation_id: str) -> dict[str, Any] | None:
        row = _dict(
            self.execute(
                "SELECT * FROM delegation_grants WHERE delegation_id=?", (self._id(delegation_id),)
            ).fetchone()
        )
        if row:
            row["owner_id"] = str(row["owner_id"])
            row["audit_id"] = str(row["audit_id"])
            row["scopes"] = self.executor.json_result(row.pop("scopes_json"))
            row["revoked_at"] = row.get("revoked_at")
            expires = row["expires_at"]
            if isinstance(expires, str):
                expires = datetime.fromisoformat(expires.replace("Z", "+00:00"))
            row["expired"] = expires <= datetime.now(UTC)
        return row

    def revoke_delegation(self, delegation_id: str, now: str) -> None:
        self.execute(
            "UPDATE delegation_grants SET revoked_at=? WHERE delegation_id=? "
            "AND revoked_at IS NULL",
            (self._date(now), self._id(delegation_id)),
        )

    def get_local_media(
        self, tenant_id: str, owner_id: str, media_id: str
    ) -> dict[str, Any] | None:
        row = _dict(
            self.execute(
                "SELECT * FROM media_items WHERE media_id=? AND "
                "visibility='private' AND tenant_id=? AND owner_id=?",
                (self._id(media_id), tenant_id, self._id(owner_id)),
            ).fetchone()
        )
        if row:
            row["media_id"] = str(row["media_id"])
            row["owner_id"] = str(row["owner_id"])
        return row

    def get_visible_media(
        self, tenant_id: str, owner_id: str, media_id: str
    ) -> dict[str, Any] | None:
        ok_media, parsed_media_id = self._try_id(media_id)
        if not ok_media:
            return None
        row = _dict(
            self.execute(
                "SELECT * FROM media_items WHERE media_id=? AND lifecycle='active' AND "
                "(visibility='public' OR (visibility='private' AND tenant_id=? AND owner_id=?))",
                (parsed_media_id, tenant_id, self._id(owner_id)),
            ).fetchone()
        )
        if row:
            row["media_id"] = str(row["media_id"])
            if row["owner_id"] is not None:
                row["owner_id"] = str(row["owner_id"])
        return row

    def create_media_relation(
        self,
        relation_id: str,
        relation_type: str,
        source_media_id: str,
        target_media_id: str,
        source: str,
        now: str,
    ) -> None:
        allowed = self.execute(
            "SELECT 1 FROM relation_type_rules rule JOIN media_items source "
            "ON source.entity_kind=rule.source_kind JOIN media_items target "
            "ON target.entity_kind=rule.target_kind WHERE rule.relation_type=? "
            "AND source.media_id=? AND target.media_id=?",
            (relation_type, self._id(source_media_id), self._id(target_media_id)),
        ).fetchone()
        if allowed is None:
            raise ValueError("relation is not allowed for these media entity kinds")
        self.execute(
            "INSERT INTO media_relations(relation_id,relation_type,source_media_id,"
            "target_media_id,source,created_at,updated_at) VALUES(?,?,?,?,?,?,?)",
            (
                self._id(relation_id),
                relation_type,
                self._id(source_media_id),
                self._id(target_media_id),
                source,
                self._date(now),
                self._date(now),
            ),
        )

    def has_media_relation(
        self, relation_type: str, source_media_id: str, target_media_id: str
    ) -> bool:
        row = self.execute(
            "SELECT 1 FROM media_relations relation JOIN media_items source "
            "ON source.media_id=relation.source_media_id JOIN media_items target "
            "ON target.media_id=relation.target_media_id JOIN relation_type_rules rule "
            "ON rule.relation_type=relation.relation_type AND rule.source_kind=source.entity_kind "
            "AND rule.target_kind=target.entity_kind WHERE relation.relation_type=? "
            "AND relation.source_media_id=? AND relation.target_media_id=?",
            (relation_type, self._id(source_media_id), self._id(target_media_id)),
        ).fetchone()
        return row is not None

    def create_local_media(
        self,
        media_id: str,
        tenant_id: str,
        owner_id: str,
        title: str,
        media_type: str,
        entity_kind: str,
        now: str,
    ) -> None:
        self.execute(
            "INSERT INTO "
            "media_items(media_id,media_type,entity_kind,visibility,tenant_id,"
            "owner_id,canonical_title,canonical_title_source,lifecycle,revision,created_at,updated_at)"
            " "
            "VALUES(?,?,?,'private',?,?,?,'local','active',1,?,?)",
            (
                self._id(media_id),
                media_type,
                entity_kind,
                tenant_id,
                self._id(owner_id),
                title,
                self._date(now),
                self._date(now),
            ),
        )

    def create_library_item(
        self,
        item_id: str,
        tenant_id: str,
        owner_id: str,
        media_id: str,
        status: str,
        rating: int | None,
        notes: str | None,
        source: str,
        now: str,
    ) -> None:
        self.execute(
            "INSERT INTO "
            "library_items(library_item_id,tenant_id,owner_id,media_id,status,"
            "rating,notes,source,revision,created_at,updated_at) "
            "VALUES(?,?,?,?,?,?,?,?,1,?,?)",
            (
                self._id(item_id),
                tenant_id,
                self._id(owner_id),
                self._id(media_id),
                status,
                rating,
                notes,
                source,
                self._date(now),
                self._date(now),
            ),
        )

    def get_library_item(
        self, tenant_id: str, owner_id: str, media_id: str
    ) -> dict[str, Any] | None:
        ok_media, parsed_media_id = self._try_id(media_id)
        if not ok_media:
            return None
        row = _dict(
            self.execute(
                "SELECT li.*,COALESCE(li.custom_title,m.canonical_title) AS media_title,"
                "m.media_type,m.entity_kind,CASE WHEN li.custom_title IS NOT NULL THEN 'local' "
                "ELSE m.canonical_title_source END AS media_title_source "
                "FROM library_items li JOIN media_items m ON m.media_id=li.media_id "
                "WHERE li.tenant_id=? AND li.owner_id=? AND li.media_id=?",
                (tenant_id, self._id(owner_id), parsed_media_id),
            ).fetchone()
        )
        if row:
            for key in ("library_item_id", "owner_id", "media_id"):
                row[key] = str(row[key])
        return row

    def update_library_item(
        self,
        tenant_id: str,
        owner_id: str,
        media_id: str,
        status: str,
        rating: int | None,
        notes: str | None,
        custom_title: str | None,
        pinned: bool,
        expected_revision: int,
        now: str,
    ) -> int:
        cursor = self.execute(
            "UPDATE library_items SET "
            "status=?,rating=?,notes=?,custom_title=?,pinned=?,revision=revision+1,updated_at=? "
            "WHERE tenant_id=? AND owner_id=? AND media_id=? AND revision=?",
            (
                status,
                rating,
                notes,
                custom_title,
                pinned,
                self._date(now),
                tenant_id,
                self._id(owner_id),
                self._id(media_id),
                expected_revision,
            ),
        )
        return int(cursor.rowcount)

    def delete_library_item(
        self, tenant_id: str, owner_id: str, media_id: str, expected_revision: int
    ) -> int:
        cursor = self.execute(
            "DELETE FROM library_items WHERE tenant_id=? AND owner_id=? AND media_id=? "
            "AND revision=?",
            (tenant_id, self._id(owner_id), self._id(media_id), expected_revision),
        )
        return int(cursor.rowcount)

    def get_library_item_by_id(
        self, tenant_id: str, owner_id: str, item_id: str
    ) -> dict[str, Any] | None:
        ok_item, parsed_item_id = self._try_id(item_id)
        if not ok_item:
            return None
        row = _dict(
            self.execute(
                "SELECT li.*,COALESCE(li.custom_title,m.canonical_title) AS media_title,"
                "m.media_type,m.entity_kind,CASE WHEN li.custom_title IS NOT NULL THEN 'local' "
                "ELSE m.canonical_title_source END AS media_title_source "
                "FROM library_items li JOIN media_items m ON m.media_id=li.media_id "
                "WHERE li.tenant_id=? AND li.owner_id=? AND li.library_item_id=?",
                (tenant_id, self._id(owner_id), parsed_item_id),
            ).fetchone()
        )
        if row:
            for key in ("library_item_id", "owner_id", "media_id"):
                row[key] = str(row[key])
        return row

    def get_library_item_tags(self, tenant_id: str, owner_id: str, item_id: str) -> list[str]:
        rows = self.execute(
            "SELECT t.name FROM library_item_tags it JOIN library_tags t ON t.tag_id=it.tag_id "
            "WHERE it.library_item_id=? AND t.tenant_id=? AND t.owner_id=? ORDER BY it.ordinal",
            (self._id(item_id), tenant_id, self._id(owner_id)),
        ).fetchall()
        return [str(row["name"]) for row in rows]

    def replace_library_item_tags(
        self,
        tenant_id: str,
        owner_id: str,
        item_id: str,
        tags: list[tuple[str, str]],
        now: str,
    ) -> None:
        self.execute("DELETE FROM library_item_tags WHERE library_item_id=?", (self._id(item_id),))
        for ordinal, (name, normalized_name) in enumerate(tags):
            tag_id = str(uuid4())
            self.execute(
                "INSERT INTO library_tags(tag_id,tenant_id,owner_id,name,"
                "normalized_name,created_at) "
                "VALUES(?,?,?,?,?,?) ON CONFLICT(tenant_id,owner_id,normalized_name) DO NOTHING",
                (
                    self._id(tag_id),
                    tenant_id,
                    self._id(owner_id),
                    name,
                    normalized_name,
                    self._date(now),
                ),
            )
            row = self.execute(
                "SELECT tag_id FROM library_tags WHERE tenant_id=? AND owner_id=? "
                "AND normalized_name=?",
                (tenant_id, self._id(owner_id), normalized_name),
            ).fetchone()
            if row is None:
                raise RuntimeError("library tag insert failed")
            self.execute(
                "INSERT INTO library_item_tags(library_item_id,tag_id,ordinal) VALUES(?,?,?)",
                (self._id(item_id), row["tag_id"], ordinal),
            )

    def list_library_items_by_media_ids(
        self, tenant_id: str, owner_id: str, media_ids: tuple[str, ...]
    ) -> list[dict[str, Any]]:
        """Return collection state for the requested media ids (bounded batch)."""
        if not media_ids:
            return []
        placeholders = ",".join("?" for _ in media_ids)
        rows = self.execute(
            "SELECT li.library_item_id,li.media_id,li.status FROM library_items li "
            "WHERE li.tenant_id=? AND li.owner_id=? AND li.media_id IN (" + placeholders + ")",
            (tenant_id, self._id(owner_id), *(self._id(media_id) for media_id in media_ids)),
        ).fetchall()
        output = [dict(row) for row in rows]
        for row in output:
            for key in ("library_item_id", "media_id"):
                row[key] = str(row[key])
        return output

    def list_library_items(
        self,
        tenant_id: str,
        owner_id: str,
        *,
        status: str | None,
        tag: str | None,
        media_type: str | None,
        query: str | None,
        before: tuple[str, str] | None,
        limit: int,
    ) -> list[dict[str, Any]]:
        clauses = ["li.tenant_id=?", "li.owner_id=?"]
        parameters: list[Any] = [tenant_id, self._id(owner_id)]
        if status is not None:
            clauses.append("li.status=?")
            parameters.append(status)
        if tag is not None:
            clauses.append(
                "EXISTS (SELECT 1 FROM library_item_tags it JOIN library_tags t "
                "ON t.tag_id=it.tag_id WHERE it.library_item_id=li.library_item_id "
                "AND t.tenant_id=li.tenant_id AND t.owner_id=li.owner_id "
                "AND t.normalized_name=?)"
            )
            parameters.append(tag)
        if media_type is not None:
            clauses.append("m.media_type=?")
            parameters.append(media_type)
        if query is not None:
            pattern = like_pattern(normalize_catalog_title(query))
            clauses.append(
                "(LOWER(m.canonical_title) LIKE ? ESCAPE '\\' "
                "OR (li.custom_title IS NOT NULL AND LOWER(li.custom_title) LIKE ? ESCAPE '\\') "
                "OR EXISTS ("
                "SELECT 1 FROM media_titles t WHERE t.media_id=m.media_id "
                "AND t.normalized_title LIKE ? ESCAPE '\\'))"
            )
            parameters.extend((pattern, pattern, pattern))
        if before is not None:
            created_at, item_id = before
            clauses.append("(li.created_at < ? OR (li.created_at=? AND li.library_item_id < ?))")
            parameters.extend((self._date(created_at), self._date(created_at), self._id(item_id)))
        rows = self.execute(
            "SELECT li.*,COALESCE(li.custom_title,m.canonical_title) AS media_title,"
            "m.media_type,m.entity_kind,CASE WHEN li.custom_title IS NOT NULL THEN 'local' "
            "ELSE m.canonical_title_source END AS media_title_source "
            "FROM library_items li JOIN media_items m ON m.media_id=li.media_id WHERE "
            + " AND ".join(clauses)
            + " ORDER BY li.created_at DESC,li.library_item_id DESC LIMIT ?",
            (*parameters, limit),
        ).fetchall()
        output = [dict(row) for row in rows]
        for row in output:
            for key in ("library_item_id", "owner_id", "media_id"):
                row[key] = str(row[key])
        return output

    def query_library_items(
        self,
        tenant_id: str,
        owner_id: str,
        *,
        statuses: tuple[str, ...] = (),
        tags: tuple[str, ...] = (),
        min_rating: int | None = None,
        max_rating: int | None = None,
        media_types: tuple[str, ...] = (),
        created_from: str | None = None,
        created_to: str | None = None,
        updated_from: str | None = None,
        updated_to: str | None = None,
        after: tuple[str, str] | None = None,
        limit: int,
    ) -> list[dict[str, Any]]:
        """Bounded Library query used by analysis tooling (no N+1 lookups)."""
        clauses = ["li.tenant_id=?", "li.owner_id=?"]
        parameters: list[Any] = [tenant_id, self._id(owner_id)]
        if statuses:
            clauses.append("li.status IN (" + ",".join("?" for _ in statuses) + ")")
            parameters.extend(statuses)
        if media_types:
            clauses.append("m.media_type IN (" + ",".join("?" for _ in media_types) + ")")
            parameters.extend(media_types)
        if min_rating is not None:
            clauses.append("li.rating IS NOT NULL AND li.rating >= ?")
            parameters.append(min_rating)
        if max_rating is not None:
            clauses.append("li.rating IS NOT NULL AND li.rating <= ?")
            parameters.append(max_rating)
        if created_from is not None:
            clauses.append("li.created_at >= ?")
            parameters.append(self._date(created_from))
        if created_to is not None:
            clauses.append("li.created_at <= ?")
            parameters.append(self._date(created_to))
        if updated_from is not None:
            clauses.append("li.updated_at >= ?")
            parameters.append(self._date(updated_from))
        if updated_to is not None:
            clauses.append("li.updated_at <= ?")
            parameters.append(self._date(updated_to))
        for tag in tags:
            clauses.append(
                "EXISTS (SELECT 1 FROM library_item_tags it JOIN library_tags t "
                "ON t.tag_id=it.tag_id WHERE it.library_item_id=li.library_item_id "
                "AND t.tenant_id=li.tenant_id AND t.owner_id=li.owner_id "
                "AND t.normalized_name=?)"
            )
            parameters.append(tag)
        if after is not None:
            created_at, item_id = after
            clauses.append("(li.created_at < ? OR (li.created_at=? AND li.library_item_id < ?))")
            parameters.extend((self._date(created_at), self._date(created_at), self._id(item_id)))
        rows = self.execute(
            "SELECT li.*,COALESCE(li.custom_title,m.canonical_title) AS media_title,"
            "m.media_type,m.entity_kind,CASE WHEN li.custom_title IS NOT NULL THEN 'local' "
            "ELSE m.canonical_title_source END AS media_title_source "
            "FROM library_items li JOIN media_items m ON m.media_id=li.media_id WHERE "
            + " AND ".join(clauses)
            + " ORDER BY li.created_at DESC,li.library_item_id DESC LIMIT ?",
            (*parameters, limit),
        ).fetchall()
        output = [dict(row) for row in rows]
        for row in output:
            for key in ("library_item_id", "owner_id", "media_id"):
                row[key] = str(row[key])
        return output

    def list_library_item_tags_batch(
        self, tenant_id: str, owner_id: str, item_ids: tuple[str, ...]
    ) -> dict[str, list[str]]:
        """Batch tag lookup for one Library page (avoids per-item queries)."""
        if not item_ids:
            return {}
        placeholders = ",".join("?" for _ in item_ids)
        rows = self.execute(
            "SELECT it.library_item_id,t.name FROM library_item_tags it "
            "JOIN library_tags t ON t.tag_id=it.tag_id "
            "WHERE it.library_item_id IN (" + placeholders + ") AND t.tenant_id=? AND t.owner_id=? "
            "ORDER BY it.library_item_id,it.ordinal",
            (*[self._id(item_id) for item_id in item_ids], tenant_id, self._id(owner_id)),
        ).fetchall()
        output: dict[str, list[str]] = {}
        for row in rows:
            output.setdefault(str(row["library_item_id"]), []).append(str(row["name"]))
        return output

    def library_stats(self, tenant_id: str, owner_id: str) -> dict[str, Any]:
        """Aggregate Library counters for bounded analysis input."""
        status_rows = self.execute(
            "SELECT status,COUNT(*) AS count FROM library_items "
            "WHERE tenant_id=? AND owner_id=? GROUP BY status ORDER BY status",
            (tenant_id, self._id(owner_id)),
        ).fetchall()
        rating_rows = self.execute(
            "SELECT rating,COUNT(*) AS count FROM library_items "
            "WHERE tenant_id=? AND owner_id=? AND rating IS NOT NULL "
            "GROUP BY rating ORDER BY rating",
            (tenant_id, self._id(owner_id)),
        ).fetchall()
        tag_rows = self.execute(
            "SELECT t.name,COUNT(*) AS count FROM library_item_tags it "
            "JOIN library_tags t ON t.tag_id=it.tag_id "
            "JOIN library_items li ON li.library_item_id=it.library_item_id "
            "WHERE li.tenant_id=? AND li.owner_id=? "
            "GROUP BY t.name ORDER BY count DESC,t.name ASC LIMIT 20",
            (tenant_id, self._id(owner_id)),
        ).fetchall()
        by_status = {str(row["status"]): int(row["count"]) for row in status_rows}
        total = sum(by_status.values())
        rating_histogram = {int(row["rating"]): int(row["count"]) for row in rating_rows}
        rated_count = sum(rating_histogram.values())
        average = (
            sum(score * count for score, count in rating_histogram.items()) / rated_count
            if rated_count
            else None
        )
        return {
            "total": total,
            "by_status": by_status,
            "rated_count": rated_count,
            "average_rating": round(average, 2) if average is not None else None,
            "rating_histogram": rating_histogram,
            "top_tags": [(str(row["name"]), int(row["count"])) for row in tag_rows],
        }

    def library_media_type_counts(self, tenant_id: str, owner_id: str) -> dict[str, int]:
        """Owner-scoped Library counts by media type using one aggregate query."""
        rows = self.execute(
            "SELECT m.media_type AS media_type,COUNT(*) AS count FROM library_items li "
            "JOIN media_items m ON m.media_id=li.media_id "
            "WHERE li.tenant_id=? AND li.owner_id=? GROUP BY m.media_type ORDER BY m.media_type",
            (tenant_id, self._id(owner_id)),
        ).fetchall()
        return {str(row["media_type"]): int(row["count"]) for row in rows}

    def list_visible_media(
        self,
        tenant_id: str,
        owner_id: str,
        media_ids: tuple[str, ...],
    ) -> list[dict[str, Any]]:
        """Batch-load media metadata visible to one owner (bounded by caller)."""
        if not media_ids:
            return []
        placeholders = ",".join("?" for _ in media_ids)
        rows = self.execute(
            "SELECT * FROM media_items WHERE media_id IN ("
            + placeholders
            + ") AND lifecycle='active' AND (visibility='public' OR "
            "(visibility='private' AND tenant_id=? AND owner_id=?))",
            (*[self._id(media_id) for media_id in media_ids], tenant_id, self._id(owner_id)),
        ).fetchall()
        output = [dict(row) for row in rows]
        for row in output:
            row["media_id"] = str(row["media_id"])
            if row["owner_id"] is not None:
                row["owner_id"] = str(row["owner_id"])
        return output

    def create_progress(
        self,
        progress_id: str,
        tenant_id: str,
        owner_id: str,
        media_id: str,
        kind: str,
        unit_kind: str,
        payload: Any,
        source: str,
        now: str,
    ) -> None:
        self.execute(
            "INSERT INTO "
            "progress_records(progress_id,tenant_id,owner_id,media_id,kind,"
            "unit_kind,payload_version,payload_json,revision,last_source,"
            "created_at,updated_at) "
            "VALUES(?,?,?,?,?,?,1,?,1,?,?,?)",
            (
                self._id(progress_id),
                tenant_id,
                self._id(owner_id),
                self._id(media_id),
                kind,
                unit_kind,
                self._json(payload),
                source,
                self._date(now),
                self._date(now),
            ),
        )

    def get_progress(
        self, tenant_id: str, owner_id: str, media_id: str, kind: str, unit_kind: str
    ) -> dict[str, Any] | None:
        row = _dict(
            self.execute(
                "SELECT * FROM progress_records WHERE tenant_id=? AND owner_id=? "
                "AND media_id=? AND kind=? AND unit_kind=?",
                (tenant_id, self._id(owner_id), self._id(media_id), kind, unit_kind),
            ).fetchone()
        )
        if row:
            for key in ("progress_id", "owner_id", "media_id"):
                row[key] = str(row[key])
            row["payload"] = self.executor.json_result(row.pop("payload_json"))
        return row

    def update_progress(
        self,
        tenant_id: str,
        owner_id: str,
        media_id: str,
        kind: str,
        unit_kind: str,
        payload: Any,
        expected_revision: int,
        source: str,
        now: str,
    ) -> int:
        cursor = self.execute(
            "UPDATE progress_records SET "
            "payload_json=?,revision=revision+1,last_source=?,updated_at=? "
            "WHERE tenant_id=? AND owner_id=? AND media_id=? AND kind=? AND "
            "unit_kind=? AND revision=?",
            (
                self._json(payload),
                source,
                self._date(now),
                tenant_id,
                self._id(owner_id),
                self._id(media_id),
                kind,
                unit_kind,
                expected_revision,
            ),
        )
        return int(cursor.rowcount)

    def list_progress(self, tenant_id: str, owner_id: str, media_id: str) -> list[dict[str, Any]]:
        rows = self.execute(
            "SELECT * FROM progress_records WHERE tenant_id=? AND owner_id=? AND media_id=? "
            "ORDER BY kind,unit_kind",
            (tenant_id, self._id(owner_id), self._id(media_id)),
        ).fetchall()
        output = [dict(row) for row in rows]
        for row in output:
            for key in ("progress_id", "owner_id", "media_id"):
                row[key] = str(row[key])
            row["payload"] = self.executor.json_result(row.pop("payload_json"))
        return output

    def list_progress_batch(
        self, tenant_id: str, owner_id: str, media_ids: tuple[str, ...]
    ) -> dict[str, list[dict[str, Any]]]:
        """Batch progress lookup for one Library page (avoids per-media queries)."""
        if not media_ids:
            return {}
        placeholders = ",".join("?" for _ in media_ids)
        rows = self.execute(
            "SELECT * FROM progress_records WHERE tenant_id=? AND owner_id=? AND media_id IN ("
            + placeholders
            + ") ORDER BY media_id,kind,unit_kind",
            (tenant_id, self._id(owner_id), *[self._id(media_id) for media_id in media_ids]),
        ).fetchall()
        output: dict[str, list[dict[str, Any]]] = {}
        for raw in rows:
            row = dict(raw)
            for key in ("progress_id", "owner_id", "media_id"):
                row[key] = str(row[key])
            row["payload"] = self.executor.json_result(row.pop("payload_json"))
            output.setdefault(str(row["media_id"]), []).append(row)
        return output

    def get_progress_by_id(
        self, tenant_id: str, owner_id: str, progress_id: str
    ) -> dict[str, Any] | None:
        row = _dict(
            self.execute(
                "SELECT * FROM progress_records WHERE tenant_id=? AND owner_id=? AND progress_id=?",
                (tenant_id, self._id(owner_id), self._id(progress_id)),
            ).fetchone()
        )
        if row:
            for key in ("progress_id", "owner_id", "media_id"):
                row[key] = str(row[key])
            row["payload"] = self.executor.json_result(row.pop("payload_json"))
        return row

    def delete_progress(
        self, tenant_id: str, owner_id: str, progress_id: str, revision: int
    ) -> int:
        cursor = self.execute(
            "DELETE FROM progress_records WHERE tenant_id=? AND owner_id=? AND progress_id=? "
            "AND revision=?",
            (tenant_id, self._id(owner_id), self._id(progress_id), revision),
        )
        return int(cursor.rowcount)

    def list_unit_states(
        self, tenant_id: str, owner_id: str, media_id: str
    ) -> list[dict[str, Any]]:
        rows = self.execute(
            "SELECT * FROM progress_unit_states WHERE tenant_id=? AND owner_id=? AND media_id=? "
            "ORDER BY unit_kind,unit_media_id",
            (tenant_id, self._id(owner_id), self._id(media_id)),
        ).fetchall()
        output = [dict(row) for row in rows]
        for row in output:
            row["media_id"] = str(row["media_id"])
            row["unit_media_id"] = str(row["unit_media_id"])
            if row["owner_id"] is not None:
                row["owner_id"] = str(row["owner_id"])
            position = row.pop("position_json")
            row["position"] = self.executor.json_result(position) if position is not None else None
        return output

    def replace_unit_states(
        self,
        tenant_id: str,
        owner_id: str,
        media_id: str,
        unit_kind: str,
        units: list[dict[str, Any]],
        now: str,
    ) -> None:
        self.execute(
            "DELETE FROM progress_unit_states WHERE tenant_id=? AND owner_id=? AND media_id=? "
            "AND unit_kind=?",
            (tenant_id, self._id(owner_id), self._id(media_id), unit_kind),
        )
        for unit in units:
            self.execute(
                "INSERT INTO progress_unit_states(tenant_id,owner_id,media_id,unit_kind,"
                "unit_media_id,state,position_json,updated_at) VALUES(?,?,?,?,?,?,?,?)",
                (
                    tenant_id,
                    self._id(owner_id),
                    self._id(media_id),
                    unit_kind,
                    self._id(unit["unit_media_id"]),
                    unit["state"],
                    self._json(unit["position"]) if unit["position"] is not None else None,
                    self._date(now),
                ),
            )

    def count_watched_unit_states(
        self, tenant_id: str, owner_id: str, media_id: str, unit_kind: str
    ) -> int:
        row = self.execute(
            "SELECT count(*) AS count FROM progress_unit_states WHERE tenant_id=? AND owner_id=? "
            "AND media_id=? AND unit_kind=? AND state IN ('watched','read')",
            (tenant_id, self._id(owner_id), self._id(media_id), unit_kind),
        ).fetchone()
        return int(row["count"])

    def delete_unit_states(
        self, tenant_id: str, owner_id: str, media_id: str, unit_kind: str
    ) -> None:
        self.execute(
            "DELETE FROM progress_unit_states WHERE tenant_id=? AND owner_id=? AND media_id=? "
            "AND unit_kind=?",
            (tenant_id, self._id(owner_id), self._id(media_id), unit_kind),
        )

    def create_media_plan(
        self,
        plan_id: str,
        tenant_id: str,
        owner_id: str,
        media_id: str,
        plan_kind: str,
        payload: Any,
        now: str,
    ) -> None:
        self.execute(
            "INSERT INTO "
            "media_plans(plan_id,tenant_id,owner_id,media_id,plan_kind,"
            "plan_payload_json,status,revision,created_at,updated_at) "
            "VALUES(?,?,?,?,?,?,'planned',1,?,?)",
            (
                self._id(plan_id),
                tenant_id,
                self._id(owner_id),
                self._id(media_id),
                plan_kind,
                self._json(payload),
                self._date(now),
                self._date(now),
            ),
        )

    def get_media_plan(self, tenant_id: str, owner_id: str, plan_id: str) -> dict[str, Any] | None:
        row = _dict(
            self.execute(
                "SELECT * FROM media_plans WHERE tenant_id=? AND owner_id=? AND plan_id=?",
                (tenant_id, self._id(owner_id), self._id(plan_id)),
            ).fetchone()
        )
        if row:
            for key in ("plan_id", "owner_id", "media_id"):
                row[key] = str(row[key])
            row["payload"] = self.executor.json_result(row.pop("plan_payload_json"))
        return row

    def list_media_plans(
        self,
        tenant_id: str,
        owner_id: str,
        *,
        media_id: str | None = None,
        status: str | None = None,
        plan_kind: str | None = None,
        scheduled_from: str | None = None,
        scheduled_to: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        clauses = ["tenant_id=?", "owner_id=?"]
        parameters: list[Any] = [tenant_id, self._id(owner_id)]
        if media_id is not None:
            clauses.append("media_id=?")
            parameters.append(self._id(media_id))
        if status is not None:
            clauses.append("status=?")
            parameters.append(status)
        if plan_kind is not None:
            clauses.append("plan_kind=?")
            parameters.append(plan_kind)
        if scheduled_from is not None or scheduled_to is not None:
            scheduled_date = (
                "json_extract(plan_payload_json, '$.scheduled_date')"
                if self.dialect == "sqlite"
                else "(plan_payload_json->>'scheduled_date')"
            )
            if scheduled_from is not None:
                clauses.append(f"{scheduled_date}>=?")
                parameters.append(scheduled_from)
            if scheduled_to is not None:
                clauses.append(f"{scheduled_date}<=?")
                parameters.append(scheduled_to)
        rows = self.execute(
            "SELECT * FROM media_plans WHERE "
            + " AND ".join(clauses)
            + " ORDER BY created_at DESC,plan_id DESC LIMIT ?",
            (*parameters, limit),
        ).fetchall()
        output = [dict(row) for row in rows]
        for row in output:
            for key in ("plan_id", "owner_id", "media_id"):
                row[key] = str(row[key])
            row["payload"] = self.executor.json_result(row.pop("plan_payload_json"))
        return output

    def update_media_plan(
        self,
        tenant_id: str,
        owner_id: str,
        plan_id: str,
        plan_kind: str,
        payload: Any,
        status: str,
        expected_revision: int,
        now: str,
    ) -> int:
        cursor = self.execute(
            "UPDATE media_plans SET plan_kind=?,plan_payload_json=?,status=?,"
            "revision=revision+1,updated_at=? WHERE tenant_id=? AND owner_id=? AND plan_id=? "
            "AND revision=?",
            (
                plan_kind,
                self._json(payload),
                status,
                self._date(now),
                tenant_id,
                self._id(owner_id),
                self._id(plan_id),
                expected_revision,
            ),
        )
        return int(cursor.rowcount)

    def delete_media_plan(
        self, tenant_id: str, owner_id: str, plan_id: str, expected_revision: int
    ) -> int:
        cursor = self.execute(
            "DELETE FROM media_plans WHERE tenant_id=? AND owner_id=? AND plan_id=? AND revision=?",
            (tenant_id, self._id(owner_id), self._id(plan_id), expected_revision),
        )
        return int(cursor.rowcount)

    def create_calendar_entry(
        self,
        entry_id: str,
        tenant_id: str,
        owner_id: str,
        media_id: str | None,
        plan_id: str | None,
        event_kind: str,
        title: str | None,
        starts_at: str,
        ends_at: str | None,
        timezone: str,
        recurrence: str | None,
        status: str,
        proposal_ref: str | None,
        now: str,
        confirmed_at: str | None,
    ) -> None:
        self.execute(
            "INSERT INTO "
            "calendar_entries(entry_id,tenant_id,owner_id,media_id,"
            "media_plan_id,event_kind,title,starts_at,ends_at,timezone,"
            "recurrence_rule,status,proposal_ref,revision,created_at,updated_at"
            ",confirmed_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,1,?,?,?)",
            (
                self._id(entry_id),
                tenant_id,
                self._id(owner_id),
                self._id(media_id) if media_id else None,
                self._id(plan_id) if plan_id else None,
                event_kind,
                title,
                self._date(starts_at),
                self._date(ends_at) if ends_at else None,
                timezone,
                recurrence,
                status,
                proposal_ref,
                self._date(now),
                self._date(now),
                self._date(confirmed_at) if confirmed_at else None,
            ),
        )

    def get_calendar_entry(
        self, tenant_id: str, owner_id: str, entry_id: str
    ) -> dict[str, Any] | None:
        row = _dict(
            self.execute(
                "SELECT * FROM calendar_entries WHERE tenant_id=? AND owner_id=? AND entry_id=?",
                (tenant_id, self._id(owner_id), self._id(entry_id)),
            ).fetchone()
        )
        if row:
            for key in ("entry_id", "owner_id", "media_id", "media_plan_id"):
                if row.get(key) is not None:
                    row[key] = str(row[key])
        return row

    def list_calendar_entries(
        self,
        tenant_id: str,
        owner_id: str,
        start: str,
        end: str,
        *,
        include_proposals: bool,
        include_cancelled: bool = False,
    ) -> list[dict[str, Any]]:
        clauses = [
            "tenant_id=?",
            "owner_id=?",
            "starts_at < ?",
            "(starts_at >= ? OR recurrence_rule IS NOT NULL)",
        ]
        parameters: list[Any] = [
            tenant_id,
            self._id(owner_id),
            self._date(end),
            self._date(start),
        ]
        if not include_cancelled:
            clauses.append("status IN ('confirmed','proposed')")
        if not include_proposals:
            clauses.append("status='confirmed'")
        rows = self.execute(
            "SELECT * FROM calendar_entries WHERE "
            + " AND ".join(clauses)
            + " ORDER BY starts_at,entry_id",
            tuple(parameters),
        ).fetchall()
        output = [dict(row) for row in rows]
        for row in output:
            for key in ("entry_id", "owner_id", "media_id", "media_plan_id"):
                if row.get(key) is not None:
                    row[key] = str(row[key])
        return output

    def update_calendar_details(
        self,
        tenant_id: str,
        owner_id: str,
        entry_id: str,
        *,
        title: str | None,
        media_id: str | None,
        media_plan_id: str | None,
        starts_at: str,
        ends_at: str | None,
        timezone: str,
        recurrence_rule: str | None,
        expected_revision: int,
        now: str,
    ) -> int:
        cursor = self.execute(
            "UPDATE calendar_entries SET title=?,media_id=?,media_plan_id=?,starts_at=?,ends_at=?,"
            "timezone=?,recurrence_rule=?,revision=revision+1,updated_at=? WHERE tenant_id=? "
            "AND owner_id=? AND entry_id=? AND revision=? AND event_kind IN "
            "('user_event','agent_proposal') AND status IN ('proposed','confirmed')",
            (
                title,
                self._id(media_id) if media_id else None,
                self._id(media_plan_id) if media_plan_id else None,
                self._date(starts_at),
                self._date(ends_at) if ends_at else None,
                timezone,
                recurrence_rule,
                self._date(now),
                tenant_id,
                self._id(owner_id),
                self._id(entry_id),
                expected_revision,
            ),
        )
        return int(cursor.rowcount)

    def update_calendar_entry(
        self,
        tenant_id: str,
        owner_id: str,
        entry_id: str,
        event_kind: str,
        status: str,
        expected_revision: int,
        now: str,
        confirmed_at: str | None,
    ) -> int:
        cursor = self.execute(
            "UPDATE calendar_entries SET "
            "event_kind=?,status=?,revision=revision+1,updated_at=?,confirmed_at=? "
            "WHERE tenant_id=? AND owner_id=? AND entry_id=? AND revision=? "
            "AND event_kind='agent_proposal' AND status='proposed'",
            (
                event_kind,
                status,
                self._date(now),
                self._date(confirmed_at) if confirmed_at else None,
                tenant_id,
                self._id(owner_id),
                self._id(entry_id),
                expected_revision,
            ),
        )
        return int(cursor.rowcount)

    def cancel_calendar_entry(
        self,
        tenant_id: str,
        owner_id: str,
        entry_id: str,
        expected_revision: int,
        now: str,
    ) -> int:
        cursor = self.execute(
            "UPDATE calendar_entries SET status='cancelled',revision=revision+1,updated_at=? "
            "WHERE tenant_id=? AND owner_id=? AND entry_id=? AND revision=? "
            "AND status IN ('proposed','confirmed')",
            (
                self._date(now),
                tenant_id,
                self._id(owner_id),
                self._id(entry_id),
                expected_revision,
            ),
        )
        return int(cursor.rowcount)

    def create_activity(
        self,
        activity_id: str,
        tenant_id: str,
        owner_id: str,
        media_id: str,
        activity_kind: str,
        occurred_at: str,
        quantity: float | None,
        unit: str | None,
        source: str,
        request_key: str,
        digest: str,
        now: str,
    ) -> None:
        self.execute(
            "INSERT INTO "
            "consumption_activities(activity_id,tenant_id,owner_id,media_id,"
            "activity_kind,occurred_at,quantity,unit,source,request_key,"
            "request_digest,created_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                self._id(activity_id),
                tenant_id,
                self._id(owner_id),
                self._id(media_id),
                activity_kind,
                self._date(occurred_at),
                quantity,
                unit,
                source,
                request_key,
                digest,
                self._date(now),
            ),
        )

    def get_activity_by_key(
        self, tenant_id: str, owner_id: str, request_key: str
    ) -> dict[str, Any] | None:
        row = _dict(
            self.execute(
                "SELECT * FROM consumption_activities WHERE tenant_id=? AND "
                "owner_id=? AND request_key=?",
                (tenant_id, self._id(owner_id), request_key),
            ).fetchone()
        )
        if row:
            for key in ("activity_id", "owner_id", "media_id"):
                row[key] = str(row[key])
        return row

    def list_activities(self, tenant_id: str, owner_id: str, media_id: str) -> list[dict[str, Any]]:
        rows = self.execute(
            "SELECT * FROM consumption_activities WHERE tenant_id=? AND "
            "owner_id=? AND media_id=? ORDER BY occurred_at,activity_id",
            (tenant_id, self._id(owner_id), self._id(media_id)),
        ).fetchall()
        result = []
        for raw in rows:
            row = dict(raw)
            for key in ("activity_id", "owner_id", "media_id"):
                row[key] = str(row[key])
            result.append(row)
        return result

    def get_idempotency(
        self,
        tenant_id: str,
        actor: str,
        subject: str | None,
        delegation: str | None,
        action: str,
        request_key: str,
    ) -> dict[str, Any] | None:
        return _dict(
            self.execute(
                "SELECT * FROM idempotency_records WHERE tenant_id=? AND "
                "actor_principal_id=? AND authorization_subject_key=? AND "
                "delegation_key=? AND action=? AND request_key=?",
                (tenant_id, actor, subject or "", delegation or "", action, request_key),
            ).fetchone()
        )

    def claim_idempotency(
        self,
        tenant_id: str,
        actor: str,
        subject: str | None,
        delegation: str | None,
        action: str,
        request_key: str,
        digest: str,
    ) -> bool:
        now = self._date(datetime.now(UTC).isoformat())
        cursor = self.execute(
            "INSERT INTO "
            "idempotency_records(record_id,tenant_id,actor_principal_id,"
            "authorization_subject_ref,authorization_subject_key,delegation_ref"
            ",delegation_key,action,request_key,request_digest,status,"
            "result_json,created_at,completed_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,'in_progress',NULL,?,NULL) "
            "ON CONFLICT(tenant_id,actor_principal_id,authorization_subject_key,"
            "delegation_key,action,request_key) DO NOTHING",
            (
                self._id(str(uuid4())),
                tenant_id,
                actor,
                subject,
                subject or "",
                delegation,
                delegation or "",
                action,
                request_key,
                digest,
                now,
            ),
        )
        return int(cursor.rowcount) == 1

    def complete_idempotency(
        self,
        tenant_id: str,
        actor: str,
        subject: str | None,
        delegation: str | None,
        action: str,
        request_key: str,
        digest: str,
        result: str,
    ) -> int:
        cursor = self.execute(
            "UPDATE idempotency_records SET status='completed',result_json=?,completed_at=? "
            "WHERE tenant_id=? AND actor_principal_id=? AND authorization_subject_key=? "
            "AND delegation_key=? AND action=? AND request_key=? AND request_digest=? "
            "AND status='in_progress'",
            (
                self._json(json.loads(result)),
                self._date(datetime.now(UTC).isoformat()),
                tenant_id,
                actor,
                subject or "",
                delegation or "",
                action,
                request_key,
                digest,
            ),
        )
        return int(cursor.rowcount)

    def append_business_event(
        self,
        *,
        event_id: str,
        event_key: str,
        tenant_id: str,
        owner_id: str,
        media_id: str | None,
        entity_kind: str,
        entity_id: str | None,
        event_type: str,
        old_value: Any | None,
        new_value: Any | None,
        occurred_at: str | None,
        recorded_at: str,
        source: str,
        request_key: str | None = None,
        operation_id: str | None = None,
        source_reference: dict[str, Any] | None = None,
    ) -> int | None:
        """Appends one personal business event.

        ``event_key`` deduplicates retries of the same business operation: a duplicate
        append is a no-op that returns ``None``.  The returned ``sequence`` is the
        monotonic cursor used by incremental readers.
        """

        cursor = self.execute(
            "INSERT INTO personal_business_events("
            "event_id,event_key,tenant_id,owner_id,media_id,entity_kind,entity_id,"
            "event_type,old_value_json,new_value_json,occurred_at,recorded_at,source,"
            "request_key,operation_id,source_reference_json,payload_version,schema_version) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,1,'1.0') "
            "ON CONFLICT(event_key) DO NOTHING RETURNING sequence",
            (
                self._id(event_id),
                event_key,
                tenant_id,
                self._id(owner_id),
                self._id(media_id) if media_id is not None else None,
                entity_kind,
                self._id(entity_id) if entity_id is not None else None,
                event_type,
                self._json(old_value) if old_value is not None else None,
                self._json(new_value) if new_value is not None else None,
                self._date(occurred_at) if occurred_at is not None else None,
                self._date(recorded_at),
                source,
                request_key,
                self._id(operation_id) if operation_id is not None else None,
                self._json(source_reference) if source_reference is not None else None,
            ),
        )
        row = cursor.fetchone()
        if row is None:
            return None
        return int(dict(row)["sequence"])

    def get_business_event_by_key(self, event_key: str) -> dict[str, Any] | None:
        row = _dict(
            self.execute(
                "SELECT * FROM personal_business_events WHERE event_key=?", (event_key,)
            ).fetchone()
        )
        return _normalize_business_event(row, dialect=self.dialect) if row else None

    def list_business_events(
        self,
        tenant_id: str,
        owner_id: str,
        *,
        after_sequence: int = 0,
        limit: int = 50,
        media_id: str | None = None,
        event_types: tuple[str, ...] = (),
        recorded_from: str | None = None,
        recorded_to: str | None = None,
    ) -> list[dict[str, Any]]:
        sql = [
            "SELECT * FROM personal_business_events WHERE tenant_id=? AND owner_id=? AND sequence>?"
        ]
        parameters: list[Any] = [tenant_id, self._id(owner_id), int(after_sequence)]
        if media_id is not None:
            sql.append("AND media_id=?")
            parameters.append(self._id(media_id))
        if event_types:
            placeholders = ",".join("?" for _ in event_types)
            sql.append(f"AND event_type IN ({placeholders})")
            parameters.extend(event_types)
        if recorded_from is not None:
            sql.append("AND recorded_at>=?")
            parameters.append(self._date(recorded_from))
        if recorded_to is not None:
            sql.append("AND recorded_at<?")
            parameters.append(self._date(recorded_to))
        sql.append("ORDER BY sequence LIMIT ?")
        parameters.append(int(limit))
        rows = self.execute(" ".join(sql), tuple(parameters)).fetchall()
        return [_normalize_business_event(dict(row), dialect=self.dialect) for row in rows]

    def get_user_profile(self, tenant_id: str, owner_id: str) -> dict[str, Any] | None:
        row = _dict(
            self.execute(
                "SELECT * FROM user_profiles WHERE tenant_id=? AND owner_id=?",
                (tenant_id, self._id(owner_id)),
            ).fetchone()
        )
        if row:
            row["owner_id"] = str(row["owner_id"])
        return row

    def save_user_profile(
        self,
        tenant_id: str,
        owner_id: str,
        display_name: str,
        locale: str | None,
        timezone: str | None,
        expected_revision: int,
        now: str,
    ) -> int:
        if expected_revision == 0:
            cursor = self.execute(
                "INSERT INTO "
                "user_profiles(tenant_id,owner_id,display_name,locale,timezone,"
                "revision,updated_at) "
                "VALUES(?,?,?,?,?,1,?) ON CONFLICT(tenant_id,owner_id) DO NOTHING",
                (tenant_id, self._id(owner_id), display_name, locale, timezone, self._date(now)),
            )
        else:
            cursor = self.execute(
                "UPDATE user_profiles SET "
                "display_name=?,locale=?,timezone=?,revision=revision+1,updated_at=? "
                "WHERE tenant_id=? AND owner_id=? AND revision=?",
                (
                    display_name,
                    locale,
                    timezone,
                    self._date(now),
                    tenant_id,
                    self._id(owner_id),
                    expected_revision,
                ),
            )
        return int(cursor.rowcount)

    def create_provider_profile_snapshot(
        self,
        snapshot_id: str,
        tenant_id: str,
        owner_id: str,
        provider: str,
        external_account_id: str,
        profile: Any,
        observed_at: str,
        source_version: str | None,
    ) -> None:
        self.execute(
            "INSERT INTO "
            "provider_profile_snapshots(snapshot_id,tenant_id,owner_id,provider"
            ",external_account_id,profile_json,observed_at,source_version) "
            "VALUES(?,?,?,?,?,?,?,?)",
            (
                self._id(snapshot_id),
                tenant_id,
                self._id(owner_id),
                provider,
                external_account_id,
                self._json(profile),
                self._date(observed_at),
                source_version,
            ),
        )

    def get_setting(self, tenant_id: str, owner_id: str, key: str) -> dict[str, Any] | None:
        row = _dict(
            self.execute(
                "SELECT * FROM user_settings WHERE tenant_id=? AND owner_id=? AND setting_key=?",
                (tenant_id, self._id(owner_id), key),
            ).fetchone()
        )
        if row:
            row["value"] = self.executor.json_result(row.pop("value_json"))
        return row

    def list_settings(self, tenant_id: str, owner_id: str) -> list[dict[str, Any]]:
        rows = self.execute(
            "SELECT * FROM user_settings WHERE tenant_id=? AND owner_id=? ORDER BY setting_key",
            (tenant_id, self._id(owner_id)),
        ).fetchall()
        result = []
        for raw in rows:
            row = dict(raw)
            row["value"] = self.executor.json_result(row.pop("value_json"))
            result.append(row)
        return result

    def save_setting(
        self, tenant_id: str, owner_id: str, key: str, value: Any, version: str, now: str
    ) -> None:
        self.execute(
            "INSERT INTO "
            "user_settings(tenant_id,owner_id,setting_key,value_json,schema_version,updated_at) "
            "VALUES(?,?,?,?,?,?) ON CONFLICT(tenant_id,owner_id,setting_key) "
            "DO UPDATE SET "
            "value_json=excluded.value_json,"
            "schema_version=excluded.schema_version,"
            "updated_at=excluded.updated_at",
            (tenant_id, self._id(owner_id), key, self._json(value), version, self._date(now)),
        )

    def _normalize_settings_edit_grant(self, row: dict[str, Any]) -> dict[str, Any]:
        row["grant_id"] = str(row["grant_id"])
        row["owner_ref"] = str(row["owner_ref"])
        row["allowed_fields"] = self.executor.json_result(row.pop("allowed_fields_json"))
        row["draft_version"] = int(row["draft_version"])
        row["issued_at"] = _timestamp_text(row.get("issued_at"))
        row["expires_at"] = _timestamp_text(row.get("expires_at"))
        row["revoked_at"] = _timestamp_text(row.get("revoked_at"))
        row["consumed_at"] = _timestamp_text(row.get("consumed_at"))
        return row

    def create_settings_edit_grant(
        self,
        *,
        grant_id: str,
        tenant_id: str,
        owner_ref: str,
        session_id: str,
        card_id: str,
        draft_id: str,
        target_id: str,
        allowed_fields: list[str],
        base_revision: str | None,
        draft_version: int,
        issued_at: str,
        expires_at: str,
    ) -> None:
        self.execute(
            "INSERT INTO settings_edit_grants("
            "grant_id,tenant_id,owner_ref,session_id,card_id,draft_id,target_id,"
            "allowed_fields_json,base_revision,draft_version,issued_at,expires_at,"
            "revoked_at,consumed_at"
            ") VALUES(?,?,?,?,?,?,?,?,?,?,?,?,NULL,NULL)",
            (
                self._id(grant_id),
                tenant_id,
                self._id(owner_ref),
                session_id,
                card_id,
                draft_id,
                target_id,
                self._json(allowed_fields),
                base_revision,
                draft_version,
                self._date(issued_at),
                self._date(expires_at),
            ),
        )

    def get_settings_edit_grant(self, grant_id: str) -> dict[str, Any] | None:
        row = _dict(
            self.execute(
                "SELECT * FROM settings_edit_grants WHERE grant_id=?",
                (self._id(grant_id),),
            ).fetchone()
        )
        if row is None:
            return None
        return self._normalize_settings_edit_grant(row)

    def get_active_settings_edit_grant(
        self,
        tenant_id: str,
        owner_ref: str,
        session_id: str,
        card_id: str,
    ) -> dict[str, Any] | None:
        row = _dict(
            self.execute(
                "SELECT * FROM settings_edit_grants "
                "WHERE tenant_id=? AND owner_ref=? AND session_id=? AND card_id=? "
                "AND revoked_at IS NULL AND consumed_at IS NULL "
                "ORDER BY issued_at DESC, grant_id DESC LIMIT 1",
                (tenant_id, self._id(owner_ref), session_id, card_id),
            ).fetchone()
        )
        if row is None:
            return None
        return self._normalize_settings_edit_grant(row)

    def has_active_settings_edit_grant_for_session(
        self,
        tenant_id: str,
        owner_ref: str,
        session_id: str,
        now: str,
    ) -> bool:
        row = self.execute(
            "SELECT 1 FROM settings_edit_grants "
            "WHERE tenant_id=? AND owner_ref=? AND session_id=? "
            "AND revoked_at IS NULL AND consumed_at IS NULL AND expires_at > ? "
            "LIMIT 1",
            (tenant_id, self._id(owner_ref), session_id, self._date(now)),
        ).fetchone()
        return row is not None

    def list_active_settings_edit_grants_for_session(
        self,
        tenant_id: str,
        owner_ref: str,
        session_id: str,
        now: str,
    ) -> list[dict[str, Any]]:
        rows = self.execute(
            "SELECT * FROM settings_edit_grants "
            "WHERE tenant_id=? AND owner_ref=? AND session_id=? "
            "AND revoked_at IS NULL AND consumed_at IS NULL AND expires_at > ? "
            "ORDER BY issued_at DESC, grant_id DESC",
            (tenant_id, self._id(owner_ref), session_id, self._date(now)),
        ).fetchall()
        return [self._normalize_settings_edit_grant(dict(row)) for row in rows]

    def advance_settings_edit_grant_version(
        self,
        *,
        grant_id: str,
        tenant_id: str,
        owner_ref: str,
        session_id: str,
        card_id: str,
        draft_id: str,
        expected_draft_version: int,
        now: str,
    ) -> bool:
        cursor = self.execute(
            "UPDATE settings_edit_grants "
            "SET draft_version = draft_version + 1 "
            "WHERE grant_id=? AND tenant_id=? AND owner_ref=? AND session_id=? "
            "AND card_id=? AND draft_id=? AND draft_version=? "
            "AND revoked_at IS NULL AND consumed_at IS NULL AND expires_at > ?",
            (
                self._id(grant_id),
                tenant_id,
                self._id(owner_ref),
                session_id,
                card_id,
                draft_id,
                expected_draft_version,
                self._date(now),
            ),
        )
        return int(cursor.rowcount) == 1

    def revoke_settings_edit_grant(
        self,
        grant_id: str,
        tenant_id: str,
        owner_ref: str,
        now: str,
    ) -> int:
        cursor = self.execute(
            "UPDATE settings_edit_grants SET revoked_at=? "
            "WHERE grant_id=? AND tenant_id=? AND owner_ref=? "
            "AND revoked_at IS NULL AND consumed_at IS NULL",
            (self._date(now), self._id(grant_id), tenant_id, self._id(owner_ref)),
        )
        return int(cursor.rowcount)

    def consume_settings_edit_grant(
        self,
        grant_id: str,
        tenant_id: str,
        owner_ref: str,
        now: str,
    ) -> bool:
        cursor = self.execute(
            "UPDATE settings_edit_grants SET consumed_at=? "
            "WHERE grant_id=? AND tenant_id=? AND owner_ref=? "
            "AND revoked_at IS NULL AND consumed_at IS NULL AND expires_at > ?",
            (self._date(now), self._id(grant_id), tenant_id, self._id(owner_ref), self._date(now)),
        )
        return int(cursor.rowcount) == 1

    def revoke_settings_edit_grants_for_card(
        self,
        tenant_id: str,
        owner_ref: str,
        session_id: str,
        card_id: str,
        now: str,
    ) -> int:
        cursor = self.execute(
            "UPDATE settings_edit_grants SET revoked_at=? "
            "WHERE tenant_id=? AND owner_ref=? AND session_id=? AND card_id=? "
            "AND revoked_at IS NULL AND consumed_at IS NULL",
            (self._date(now), tenant_id, self._id(owner_ref), session_id, card_id),
        )
        return int(cursor.rowcount)

    def revoke_settings_edit_grants_for_session(
        self,
        tenant_id: str,
        owner_ref: str,
        session_id: str,
        now: str,
    ) -> int:
        cursor = self.execute(
            "UPDATE settings_edit_grants SET revoked_at=? "
            "WHERE tenant_id=? AND owner_ref=? AND session_id=? "
            "AND revoked_at IS NULL AND consumed_at IS NULL",
            (self._date(now), tenant_id, self._id(owner_ref), session_id),
        )
        return int(cursor.rowcount)
