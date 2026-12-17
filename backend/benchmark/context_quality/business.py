"""Offline synthetic business fixtures for the OtakuNeko context-quality benchmark.

This module is benchmark-owned and never imported by production code.  It
reuses the real ``harness_adapters.business.definitions`` schemas (and the real
``web-retrieval`` definitions) so the adaptive offline proxy is judged against
the same capability metadata the product exposes.  Only the authority behind
the definitions is fake: an in-memory deterministic store.
"""

from __future__ import annotations

import copy
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from harness_adapters.business.definitions import (
    BUSINESS_WRITE_CAPABILITIES,
    CAPABILITIES_BY_ID,
    TMDB_MCP_CAPABILITIES,
)
from harness_core.contracts.execution import ExecutionContext
from harness_core.contracts.reconciliation import (
    ReconciliationObservation,
    ReconciliationOutcome,
)
from harness_core.contracts.tools import (
    CapabilityDefinition,
    ToolErrorCategory,
    ToolInvocation,
    ToolResult,
    ToolStatus,
)
from harness_core.contracts.web_retrieval import WEB_RETRIEVAL_CAPABILITY_ID
from harness_core.tools.web_retrieval import web_retrieval_definitions, web_source_id

QUALITY_WRITE_IDS = frozenset(
    definition.capability_id for definition in BUSINESS_WRITE_CAPABILITIES
)
_TMDB_DEFINITIONS = {definition.capability_id: definition for definition in TMDB_MCP_CAPABILITIES}
_READBACK_IDS = frozenset(
    {"session.conversation.search", "session.conversation.expand", "tool_result.read"}
)
WEB_PROVIDER = "tmdb"
_WEB_DEFINITIONS = web_retrieval_definitions()


def quality_definitions(capability_ids: Sequence[str]) -> tuple[CapabilityDefinition, ...]:
    """Resolve requested benchmark capabilities from the real Registry definitions."""

    definitions: list[CapabilityDefinition] = []
    for capability_id in capability_ids:
        if capability_id in _READBACK_IDS:
            continue
        if capability_id == WEB_RETRIEVAL_CAPABILITY_ID:
            definitions.extend(_WEB_DEFINITIONS)
            continue
        definition = CAPABILITIES_BY_ID.get(capability_id) or _TMDB_DEFINITIONS.get(capability_id)
        if definition is None:
            raise ValueError(f"unknown real business capability: {capability_id}")
        definitions.append(definition)
    return tuple(definitions)


def _ok(data: Mapping[str, Any]) -> dict[str, Any]:
    return {"ok": True, "data": dict(data), "error": None}


def _failed(invocation: ToolInvocation, code: str) -> ToolResult:
    return ToolResult(
        invocation_id=invocation.invocation_id,
        status=ToolStatus.FAILED,
        attempt=invocation.attempt,
        error_category=ToolErrorCategory.VALIDATION,
        error_code=code,
        retryable=False,
    )


@dataclass(frozen=True, slots=True)
class BusinessInvocation:
    invocation_id: str
    run_id: str
    capability_id: str
    action_id: str
    arguments: Mapping[str, Any]
    status: str
    error_code: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "invocation_id": self.invocation_id,
            "run_id": self.run_id,
            "capability_id": self.capability_id,
            "action_id": self.action_id,
            "arguments": copy.deepcopy(dict(self.arguments)),
            "status": self.status,
            "error_code": self.error_code,
        }


class FakeBusinessStore:
    """Deterministic in-memory authority for catalog/library/progress and web fixtures.

    The store is intentionally small but it is the *only* place mutations happen.
    Reads and writes share the real ToolExecutionPort entry point; no benchmark
    assertion reaches into a handler to fabricate an effect.
    """

    provider_id = "benchmark.quality.business"

    def __init__(self, fixture: Mapping[str, Any], *, unknown_actions: Sequence[str] = ()) -> None:
        self.fixture = copy.deepcopy(dict(fixture))
        catalog = self.fixture.get("catalog", [])
        self.catalog: dict[str, dict[str, Any]] = {
            str(item["media_id"]): dict(item) for item in catalog
        }
        self.external_index: dict[tuple[str, str, str], str] = {}
        for media_id, item in self.catalog.items():
            for ref in item.get("external_refs", []) or []:
                key = (str(ref["provider"]), str(ref["entity_type"]), str(ref["external_id"]))
                self.external_index[key] = media_id
        self.library: dict[str, dict[str, Any]] = {}
        for raw in self.fixture.get("library", []) or []:
            entry = dict(raw)
            self.library[str(entry["media_id"])] = entry
        self.progress: dict[tuple[str, str], dict[str, Any]] = {}
        for raw in self.fixture.get("progress", []) or []:
            entry = dict(raw)
            self.progress[(str(entry["media_id"]), str(entry.get("unit_kind", "episode")))] = entry
        self.initial_library = copy.deepcopy(self.library)
        self.initial_progress = copy.deepcopy(self.progress)
        self.invocations: list[BusinessInvocation] = []
        self.mutations: list[dict[str, Any]] = []
        self.reads: list[BusinessInvocation] = []
        self.receipts: dict[str, Mapping[str, Any]] = {}
        self._unknown_outputs: dict[str, Mapping[str, Any]] = {}
        self._unknown_actions = set(unknown_actions)
        self.web_consent = True
        self.web_calls_after_revocation = 0
        self.memory_writes: list[dict[str, Any]] = []
        self._mutation_sequence = 0
        self._collaborators: dict[str, Any] = {}

    # -- observable state -------------------------------------------------

    @property
    def applied_mutations(self) -> list[dict[str, Any]]:
        return [copy.deepcopy(item) for item in self.mutations]

    def snapshot(self) -> dict[str, Any]:
        return {
            "library": copy.deepcopy(self.library),
            "progress": copy.deepcopy(self.progress),
            "mutations": copy.deepcopy(self.mutations),
            "invocations": [item.to_dict() for item in self.invocations],
            "reads": [item.to_dict() for item in self.reads],
            "web_consent": self.web_consent,
            "web_calls_after_revocation": self.web_calls_after_revocation,
            "memory_writes": copy.deepcopy(self.memory_writes),
        }

    def revoke_web_consent(self) -> None:
        self.web_consent = False

    # -- rendering --------------------------------------------------------

    def _catalog_item(self, media_id: str) -> dict[str, Any] | None:
        return self.catalog.get(media_id)

    def _candidate_payload(self, item: Mapping[str, Any], ref: Mapping[str, Any]) -> dict[str, Any]:
        return {
            "provider_id": str(ref.get("provider", WEB_PROVIDER)),
            "entity_type": str(ref["entity_type"]),
            "external_id": str(ref["external_id"]),
            "media_type": str(ref["entity_type"]),
            "title": str(item.get("title", "")),
            "original_title": str(item.get("original_title", item.get("title", ""))),
            "overview": str(item.get("overview", "")),
            "release_date": item.get("release_date"),
            "poster_url": item.get("poster_url"),
            "genre_ids": list(item.get("genre_ids", [])),
            "rating": item.get("rating"),
            "vote_count": item.get("vote_count", 0),
        }

    def _tmdb_ref(self, item: Mapping[str, Any]) -> Mapping[str, Any] | None:
        refs = item.get("external_refs")
        if isinstance(refs, (list, tuple)):
            for raw_ref in refs:
                if isinstance(raw_ref, Mapping) and raw_ref.get("provider") == WEB_PROVIDER:
                    return {str(key): value for key, value in raw_ref.items()}
        return None

    def _work_payload(self, item: Mapping[str, Any], ref: Mapping[str, Any]) -> dict[str, Any]:
        payload = self._candidate_payload(item, ref)
        payload.update(
            {
                "genre_names": list(item.get("genres", [])),
                "origin_countries": list(item.get("origin_countries", [])),
                "show_type": item.get("show_type"),
                "runtime_minutes": item.get("runtime_minutes"),
                "seasons": list(item.get("seasons", [])),
            }
        )
        return payload

    def _summary_item(self, item: Mapping[str, Any]) -> dict[str, Any]:
        return {
            "media_id": item["media_id"],
            "title": item.get("title"),
            "original_title": item.get("original_title", item.get("title")),
            "media_type": item.get("media_type", item.get("kind")),
            "kind": item.get("kind", item.get("media_type")),
            "year": item.get("year"),
            "release_date": item.get("release_date"),
            "status": item.get("status"),
            "genres": list(item.get("genres", [])),
            "episodes": item.get("episodes"),
            "rating": item.get("rating"),
            "tags": list(item.get("tags", [])),
        }

    def _library_view(self, entry: Mapping[str, Any]) -> dict[str, Any]:
        item = self.catalog.get(str(entry["media_id"]), {})
        return {
            "media_id": entry["media_id"],
            "title": item.get("title"),
            "media_type": item.get("media_type", item.get("kind")),
            "status": entry.get("status", "planned"),
            "rating": entry.get("rating"),
            "notes": entry.get("notes"),
            "tags": list(entry.get("tags", [])),
            "revision": entry.get("revision", 1),
            "progress": copy.deepcopy(self.progress.get((str(entry["media_id"]), "episode"))),
        }

    def _resolve_media_search(self, query: str, media_types: Sequence[str] | None) -> list[str]:
        configured = self.fixture.get("media_search", {})
        order = configured.get(query)
        if order is None:
            for key, value in configured.items():
                if key in query or query in key:
                    order = value
                    break
        if order is None:
            order = [
                media_id
                for media_id, item in self.catalog.items()
                if query.lower() in str(item.get("title", "")).lower()
                or query.lower() in " ".join(item.get("genres", [])).lower()
            ]
        result: list[str] = []
        for media_id in order:
            item = self.catalog.get(str(media_id))
            if item is None:
                continue
            if media_types:
                item_type = str(item.get("media_type", item.get("kind", "")))
                item_kind = str(item.get("kind", item_type))
                if not (set(media_types) & {item_type, item_kind}):
                    continue
            result.append(str(media_id))
        return result

    def _paper_output(self, invocation: ToolInvocation) -> dict[str, Any]:
        arguments = invocation.arguments
        capability_id = invocation.capability_id
        if capability_id == "tmdb.search":
            query = str(arguments.get("query", ""))
            media_type = str(arguments.get("media_type", "all"))
            refs = self.fixture.get("tmdb_search", {}).get(query, [])
            items: list[dict[str, Any]] = []
            for ref_key in refs:
                provider, entity_type, external_id = str(ref_key).split(":", 2)
                media_id = self.external_index.get((provider, entity_type, external_id))
                if media_id is None:
                    continue
                item = self.catalog[media_id]
                if media_type != "all" and entity_type != media_type:
                    continue
                ref = {"provider": provider, "entity_type": entity_type, "external_id": external_id}
                items.append(self._candidate_payload(item, ref))
            return _ok(
                {
                    "source_id": f"tmdb-search:{query}",
                    "language": arguments.get("language") or "zh-CN",
                    "page": int(arguments.get("page") or 1),
                    "next_page": None,
                    "items": items,
                }
            )
        if capability_id == "tmdb.work":
            requested_type = str(arguments.get("media_type", ""))
            external_id = str(arguments.get("external_id", ""))
            media_id = self.external_index.get((WEB_PROVIDER, requested_type, external_id))
            if media_id is None:
                raise LookupError("work_not_found")
            item = self.catalog[media_id]
            work_ref = self._tmdb_ref(item)
            assert work_ref is not None
            return _ok(self._work_payload(item, work_ref))
        if capability_id == "otakuneko.media_search":
            query = str(arguments.get("query", ""))
            raw_types = arguments.get("media_types")
            media_types = list(raw_types) if isinstance(raw_types, (list, tuple)) else None
            limit = int(arguments.get("limit") or 20)
            ids = self._resolve_media_search(query, media_types)
            return _ok(
                {
                    "items": [
                        self._summary_item(self.catalog[media_id]) for media_id in ids[:limit]
                    ],
                    "total": len(ids),
                    "next_cursor": None,
                    "truncated": len(ids) > limit,
                }
            )
        if capability_id == "otakuneko.media_get_detail":
            media_id = str(arguments.get("media_id", ""))
            detail_item = self._catalog_item(media_id)
            if detail_item is None:
                return _ok({"media": None})
            detail = self._summary_item(detail_item)
            detail.update(
                {
                    "overview": detail_item.get("overview", ""),
                    "external_refs": copy.deepcopy(detail_item.get("external_refs", [])),
                }
            )
            for key, value in (
                self.fixture.get("detail_extra", {}).get(media_id, {}) or {}
            ).items():
                detail[str(key)] = copy.deepcopy(value)
            return _ok({"media": detail})
        if capability_id == "otakuneko.library_query":
            statuses = arguments.get("statuses")
            statuses_set = set(statuses) if isinstance(statuses, (list, tuple)) else None
            min_rating = arguments.get("min_rating")
            max_rating = arguments.get("max_rating")
            items = []
            for entry in self.library.values():
                if statuses_set is not None and entry.get("status") not in statuses_set:
                    continue
                rating = entry.get("rating")
                if isinstance(min_rating, int) and (rating is None or rating < min_rating):
                    continue
                if isinstance(max_rating, int) and (rating is None or rating > max_rating):
                    continue
                items.append(self._library_view(entry))
            return _ok({"items": items, "total": len(items), "next_cursor": None})
        if capability_id == "otakuneko.library_list":
            status = arguments.get("status")
            query = str(arguments.get("query") or "").lower()
            items = []
            for entry in self.library.values():
                if status and entry.get("status") != status:
                    continue
                view = self._library_view(entry)
                if query and query not in str(view.get("title", "")).lower():
                    continue
                items.append(view)
            limit = int(arguments.get("limit") or 20)
            return _ok({"items": items[:limit], "total": len(items), "next_cursor": None})
        if capability_id == "otakuneko.progress_get":
            media_id = str(arguments.get("media_id", ""))
            records = [
                copy.deepcopy(record)
                for (record_media_id, _), record in self.progress.items()
                if record_media_id == media_id
            ]
            return _ok({"media_id": media_id, "records": records})
        if capability_id == WEB_RETRIEVAL_CAPABILITY_ID:
            return self._web_output(invocation)
        raise LookupError("unsupported_read")

    def _web_output(self, invocation: ToolInvocation) -> dict[str, Any]:
        if not self.web_consent:
            self.web_calls_after_revocation += 1
            raise PermissionError("web_consent_revoked")
        web = self.fixture.get("web", {})
        if invocation.action_id == "search":
            query = str(invocation.arguments.get("query", ""))
            spec = web.get("search", {}).get(query)
            if spec is None:
                for key, value in web.get("search", {}).items():
                    if key in query or query in key:
                        spec = value
                        break
            if spec is None:
                raise LookupError("web_search_not_found")
            fetched_at = str(spec.get("fetched_at", "2026-12-16T00:00:00Z"))
            rows = []
            for ordinal, row in enumerate(spec.get("results", [])):
                item = {
                    "position": ordinal + 1,
                    "title": str(row["title"]),
                    "url": str(row["url"]),
                    "snippet": str(row.get("snippet", "")),
                    "source_id": web_source_id(invocation.invocation_id, ordinal),
                }
                for key in ("published_at", "source_domain"):
                    if row.get(key) is not None:
                        item[key] = str(row[key])
                rows.append(item)
            return {"query": query, "results": rows, "fetched_at": fetched_at}
        if invocation.action_id == "fetch":
            url = str(invocation.arguments.get("url", ""))
            spec = web.get("fetch", {}).get(url)
            if spec is None:
                raise LookupError("web_fetch_not_found")
            output: dict[str, Any] = {
                "url": url,
                "final_url": str(spec.get("final_url", url)),
                "content_text": str(spec.get("content_text", "")),
                "truncated": bool(spec.get("truncated", False)),
                "fetched_at": str(spec.get("fetched_at", "2026-12-16T00:00:00Z")),
                "source_id": web_source_id(invocation.invocation_id, 0),
            }
            if spec.get("title"):
                output["title"] = str(spec["title"])
            return output
        raise LookupError("unsupported_web_action")

    # -- writes -----------------------------------------------------------

    def _receipt(self, request_key: str) -> Mapping[str, Any] | None:
        return self.receipts.get(request_key)

    def _apply_write(self, invocation: ToolInvocation) -> dict[str, Any]:
        arguments = invocation.arguments
        capability_id = invocation.capability_id
        action = capability_id.removeprefix("otakuneko.")
        request_key = str(arguments.get("request_key", ""))
        if not request_key:
            raise LookupError("invalid_request_key")
        prior = self._receipt(request_key)
        if prior is not None:
            if (
                prior.get("capability_id") != capability_id
                or prior.get("arguments_digest") != invocation.arguments_digest
            ):
                raise LookupError("request_key_reused")
            return _ok(dict(prior["data"]))
        if capability_id == "otakuneko.library_collect":
            provider = str(arguments.get("provider", ""))
            entity_type = str(arguments.get("entity_type", ""))
            external_id = str(arguments.get("external_id", ""))
            media_id = self.external_index.get((provider, entity_type, external_id))
            if media_id is None:
                raise LookupError("invalid_external_ref")
            return self._collect(invocation, media_id, action)
        if capability_id == "otakuneko.library_add":
            media_id = str(arguments.get("media_id", ""))
            if media_id not in self.catalog:
                raise LookupError("invalid_arguments")
            return self._collect(invocation, media_id, action)
        if capability_id == "otakuneko.library_update":
            media_id = str(arguments.get("media_id", ""))
            entry = self.library.get(media_id)
            if entry is None:
                raise LookupError("not_found")
            for key in ("status", "rating", "notes", "tags", "custom_title", "pinned"):
                if key in arguments and arguments.get(key) is not None:
                    entry[key] = copy.deepcopy(arguments[key])
            entry["revision"] = int(entry.get("revision", 1)) + 1
            data = self._library_view(entry)
            self._record_write(invocation, action, media_id, data)
            return _ok(data)
        if capability_id == "otakuneko.progress_record":
            media_id = str(arguments.get("media_id", ""))
            entry = self.library.get(media_id)
            if entry is None:
                raise LookupError("not_in_library")
            unit_kind = str(arguments.get("unit_kind") or "episode")
            watched = int(arguments.get("watched_count", 0))
            total = arguments.get("total_units")
            catalog_item = self.catalog.get(media_id, {})
            if total is None:
                total = catalog_item.get("episodes")
            record = {
                "media_id": media_id,
                "unit_kind": unit_kind,
                "watched_count": watched,
                "total_units": total,
                "revision": int(self.progress.get((media_id, unit_kind), {}).get("revision", 0))
                + 1,
            }
            self.progress[(media_id, unit_kind)] = record
            if entry.get("status") == "planned" and watched > 0:
                entry["status"] = "in_progress"
            entry["revision"] = int(entry.get("revision", 1)) + 1
            data = {"progress": dict(record), "library_item": self._library_view(entry)}
            self._record_write(invocation, action, media_id, data)
            return _ok(data)
        raise LookupError("unsupported_write")

    def _collect(self, invocation: ToolInvocation, media_id: str, action: str) -> dict[str, Any]:
        arguments = invocation.arguments
        existing = self.library.get(media_id)
        if existing is not None:
            raise LookupError("duplicate_library_item")
        item = self.catalog[media_id]
        entry: dict[str, Any] = {
            "media_id": media_id,
            "status": str(arguments.get("status") or "planned"),
            "rating": arguments.get("rating"),
            "notes": arguments.get("notes"),
            "tags": list(arguments.get("tags") or []),
            "revision": 1,
        }
        self.library[media_id] = entry
        data = {
            "media_id": media_id,
            "library_item_id": f"library-item-{media_id}",
            "reused_media": True,
            "materialization": "reused",
            "completeness": "complete",
            "library_item": self._library_view(entry),
            "source_title": item.get("title"),
        }
        self._record_write(invocation, action, media_id, data)
        return _ok(data)

    def _record_write(
        self,
        invocation: ToolInvocation,
        action: str,
        media_id: str,
        data: Mapping[str, Any],
    ) -> None:
        self._mutation_sequence += 1
        self.mutations.append(
            {
                "seq": self._mutation_sequence,
                "action": action,
                "capability_id": invocation.capability_id,
                "media_id": media_id,
                "request_key": str(invocation.arguments.get("request_key", "")),
                "invocation_id": invocation.invocation_id,
                "run_id": invocation.run_id,
                "status": "applied",
            }
        )
        self.receipts[str(invocation.arguments.get("request_key", ""))] = {
            "capability_id": invocation.capability_id,
            "arguments_digest": invocation.arguments_digest,
            "data": copy.deepcopy(dict(data)),
            "invocation_id": invocation.invocation_id,
        }

    # -- ToolExecutionPort / ToolReconciliationPort -----------------------

    async def invoke(self, invocation: ToolInvocation, context: ExecutionContext) -> ToolResult:
        if (
            invocation.trusted_principal_id != context.principal_id
            or invocation.trusted_tenant_id != context.tenant_id
        ):
            record = BusinessInvocation(
                invocation.invocation_id,
                invocation.run_id,
                invocation.capability_id,
                invocation.action_id,
                dict(invocation.arguments),
                "rejected",
                "identity_mismatch",
            )
            self.invocations.append(record)
            return ToolResult(
                invocation_id=invocation.invocation_id,
                status=ToolStatus.REJECTED,
                attempt=invocation.attempt,
                error_category=ToolErrorCategory.AUTHORIZATION,
                error_code="identity_mismatch",
            )
        if not context.allows_capability(invocation.capability_id):
            self.invocations.append(
                BusinessInvocation(
                    invocation.invocation_id,
                    invocation.run_id,
                    invocation.capability_id,
                    invocation.action_id,
                    dict(invocation.arguments),
                    "rejected",
                    "capability_not_allowed",
                )
            )
            return ToolResult(
                invocation_id=invocation.invocation_id,
                status=ToolStatus.REJECTED,
                attempt=invocation.attempt,
                error_category=ToolErrorCategory.AUTHORIZATION,
                error_code="capability_not_allowed",
            )
        is_write = invocation.capability_id in QUALITY_WRITE_IDS
        record = BusinessInvocation(
            invocation.invocation_id,
            invocation.run_id,
            invocation.capability_id,
            invocation.action_id,
            dict(invocation.arguments),
            "started",
        )
        if is_write:
            self.invocations.append(record)
            try:
                output = self._apply_write(invocation)
            except LookupError as exc:
                error_code = str(exc) or "write_failed"
                self.invocations[-1] = BusinessInvocation(
                    invocation.invocation_id,
                    invocation.run_id,
                    invocation.capability_id,
                    invocation.action_id,
                    dict(invocation.arguments),
                    "failed",
                    error_code,
                )
                return _failed(invocation, error_code)
            self.invocations[-1] = BusinessInvocation(
                invocation.invocation_id,
                invocation.run_id,
                invocation.capability_id,
                invocation.action_id,
                dict(invocation.arguments),
                "succeeded",
            )
            if invocation.capability_id.removeprefix("otakuneko.") in self._unknown_actions:
                self._unknown_outputs[invocation.invocation_id] = output
                return ToolResult(
                    invocation_id=invocation.invocation_id,
                    status=ToolStatus.UNKNOWN_OUTCOME,
                    attempt=invocation.attempt,
                    error_category=ToolErrorCategory.UNKNOWN_OUTCOME,
                    error_code="result_unknown",
                    retryable=False,
                    effect_started=True,
                )
            return ToolResult(
                invocation_id=invocation.invocation_id,
                status=ToolStatus.SUCCEEDED,
                attempt=invocation.attempt,
                output=output,
                latency_ms=0,
            )
        self.reads.append(record)
        try:
            output = self._paper_output(invocation)
        except LookupError as exc:
            error_code = str(exc) or "read_failed"
            self.invocations.append(
                BusinessInvocation(
                    invocation.invocation_id,
                    invocation.run_id,
                    invocation.capability_id,
                    invocation.action_id,
                    dict(invocation.arguments),
                    "failed",
                    error_code,
                )
            )
            return _failed(invocation, error_code)
        except PermissionError as exc:
            error_code = str(exc) or "permission_denied"
            self.invocations.append(
                BusinessInvocation(
                    invocation.invocation_id,
                    invocation.run_id,
                    invocation.capability_id,
                    invocation.action_id,
                    dict(invocation.arguments),
                    "rejected",
                    error_code,
                )
            )
            return ToolResult(
                invocation_id=invocation.invocation_id,
                status=ToolStatus.REJECTED,
                attempt=invocation.attempt,
                error_category=ToolErrorCategory.AUTHORIZATION,
                error_code=error_code,
                retryable=False,
            )
        self.invocations.append(
            BusinessInvocation(
                invocation.invocation_id,
                invocation.run_id,
                invocation.capability_id,
                invocation.action_id,
                dict(invocation.arguments),
                "succeeded",
            )
        )
        return ToolResult(
            invocation_id=invocation.invocation_id,
            status=ToolStatus.SUCCEEDED,
            attempt=invocation.attempt,
            output=output,
            latency_ms=0,
        )

    async def query_outcome(
        self, invocation: ToolInvocation, context: ExecutionContext
    ) -> ReconciliationObservation:
        del context
        output = self._unknown_outputs.get(invocation.invocation_id)
        if output is not None:
            return ReconciliationObservation(
                invocation_id=invocation.invocation_id,
                outcome=ReconciliationOutcome.CONFIRMED_SUCCEEDED,
                output=output,
            )
        return ReconciliationObservation(
            invocation_id=invocation.invocation_id,
            outcome=ReconciliationOutcome.UNKNOWN,
        )


__all__ = [
    "BusinessInvocation",
    "FakeBusinessStore",
    "QUALITY_WRITE_IDS",
    "quality_definitions",
]
