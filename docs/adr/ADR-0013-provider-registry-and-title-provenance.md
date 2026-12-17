# ADR-0013: Provider Registry and Media Title Provenance

**Status:** Accepted

**Date:** 2026-11-04

## Context

The public catalog and read-only account synchronization had separate Provider registration paths. That allowed the Catalog Descriptor and the account Connector set to disagree. Catalog refreshes also replaced `media_items.canonical_title` with whichever provider happened to refresh last, without exposing the selected source or preserving user-specific title choices.

Stage04 requires a second independent read-only Provider, a Search/Detail-only Provider without account support, and a deterministic explanation for the title currently shown.

## Decisions

1. The explicit Provider Registry is the source of truth for Lookup, Import and Account Connector capabilities. A descriptor that declares `account_connector` must have a bound connector with the same Provider ID. A Search/Detail-only Provider may omit the connector; account operations for it return `unsupported/provider_capability_unavailable`.
2. Keep each Provider's primary and alternate titles as separate provenance rows. The uniqueness key includes the Provider ID, and each `(media_id, provider)` has at most one primary title. Preserve the Provider-reported `source_updated_at` separately from the local observation time.
3. Select the Catalog Canonical Title from the Provider primary title most recently observed successfully. If observation timestamps tie, select the lexicographically smallest Provider ID. Persist its source in `media_items.canonical_title_source` and expose the per-source observation metadata.
4. A user's `library_items.custom_title` overrides the Catalog title only for that user's Library display. A null value means no override. Catalog refreshes never overwrite or clear it; Library writes retain the existing owner, revision, idempotency and ACL rules.
5. Add migration `0005_media_title_provenance` in SQLite and PostgreSQL without editing migrations 0001–0004. PostgreSQL acceptance still requires real isolated-instance tests.

## Consequences

- Title changes can be explained by the selected Provider and observation time; other source titles remain queryable.
- Equal provider titles remain distinct provenance rows and never establish media identity by themselves.
- Personal title customization does not mutate shared media metadata.
- Provider installation remains explicit composition work; no dynamic plug-in discovery or capability negotiation is added.
- The two database implementations must preserve the same migrations and title-selection behavior. A migration file alone is not evidence of PostgreSQL acceptance.
