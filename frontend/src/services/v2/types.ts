/**
 * Wire-format DTOs for the OtakuNeko `/api/v2` HTTP API.
 *
 * These interfaces mirror the backend dataclasses one-to-one (snake_case field
 * names included) and must not be reshaped: the browser consumes endpoint DTOs
 * directly, without an envelope. Timestamps stay ISO 8601 strings so callers can
 * keep the backend offset/microsecond precision.
 *
 * Source of truth: `backend/src/otakuneko_services/contracts.py` and the
 * per-domain service modules (catalog, library, progress, calendar,
 * settings, account_sync, media_merge).
 */

export type IsoDateTime = string;

/* ------------------------------------------------------------------ */
/* Shared enums                                                        */
/* ------------------------------------------------------------------ */

export const MEDIA_TYPES = [
  "anime",
  "manga",
  "movie",
  "tv",
  "book",
  "game",
  "music",
  "other",
] as const;
export type MediaType = (typeof MEDIA_TYPES)[number];

export const ENTITY_KINDS = [
  "work",
  "series",
  "season",
  "episode",
  "edition",
  "volume",
  "chapter",
  "track",
] as const;
export type EntityKind = (typeof ENTITY_KINDS)[number];

/* ------------------------------------------------------------------ */
/* Identity                                                            */
/* ------------------------------------------------------------------ */

export interface User {
  user_id: string;
  tenant_id: string;
  display_name: string;
  status: string;
}

export interface LocalSession {
  authenticated: boolean;
}

export interface LocalSetupResult {
  user: User;
}

/* ------------------------------------------------------------------ */
/* Authentication bootstrap & password identity (Cloud / Local)        */
/* ------------------------------------------------------------------ */

export type AuthMode = "local_single_user" | "server_multi_user";

export interface LocalAuthBootstrap {
  mode: "local_single_user";
  owner_initialized: boolean;
}

export interface PasswordPolicy {
  min_length: number;
  max_bytes: number;
}

export interface CloudLegalSummary {
  required: boolean;
  terms_version: string;
  privacy_version: string;
}

export interface LegalRetentionInfo {
  status: "enabled" | "disabled";
  days: number;
}

export interface LegalDocumentInfo {
  mode: AuthMode;
  required: boolean;
  terms_version: string | null;
  privacy_version: string | null;
  operator_name: string | null;
  contact_email: string | null;
  conversation_retention: LegalRetentionInfo;
}

export interface CloudAuthBootstrap {
  mode: "server_multi_user";
  registration_open: boolean;
  auth_methods: string[];
  password_policy: PasswordPolicy;
  recovery_code_supported: boolean;
  legal?: CloudLegalSummary;
}

export type AuthBootstrap = LocalAuthBootstrap | CloudAuthBootstrap;

export interface PasswordLoginInput {
  username: string;
  password: string;
  legal_accepted?: boolean;
  terms_version?: string;
  privacy_version?: string;
}

export interface PasswordLoginResult {
  authenticated: boolean;
  user: User;
}

export interface PasswordRegisterInput {
  username: string;
  password: string;
  display_name?: string;
  legal_accepted?: boolean;
  terms_version?: string;
  privacy_version?: string;
}

export interface PasswordRegisterResult {
  user: User;
  recovery_code: string;
}

export interface PasswordRecoverInput {
  username: string;
  recovery_code: string;
  new_password: string;
}

export interface PasswordRecoverResult {
  recovery_code: string;
}

export interface PasswordChangeInput {
  current_password: string;
  new_password: string;
}

/* ------------------------------------------------------------------ */
/* Account lifecycle (Cloud only: clear personal data / delete)        */
/* ------------------------------------------------------------------ */

export type AccountLifecycleAction = "clear_data" | "delete_account";

export interface AccountLifecycleScopeItem {
  id: string;
  label: string;
}

export interface AccountLifecycleScopeInfo {
  action: AccountLifecycleAction;
  confirm_text: string;
  keeps_session: boolean;
  retained_setting_keys: string[];
  retained: AccountLifecycleScopeItem[];
  cleared: AccountLifecycleScopeItem[];
  untouched: AccountLifecycleScopeItem[];
}

export interface AccountLifecycleRetentionInfo {
  status: "enabled" | "disabled";
  days: number | null;
}

export interface AccountLifecycleSummary {
  scope_version: string;
  confirmation_ttl_seconds: number;
  confirmation_storage: string;
  clear_data: AccountLifecycleScopeInfo;
  delete_account: AccountLifecycleScopeInfo;
  conversation_retention: AccountLifecycleRetentionInfo;
  backup_retention_note: string;
}

export interface AccountConfirmActionInput {
  action: AccountLifecycleAction;
  current_password: string;
  scope_version: string;
}

export interface AccountConfirmActionResult {
  confirmation_token: string;
  action: AccountLifecycleAction;
  scope_version: string;
  expires_at: IsoDateTime;
  confirm_text: string;
}

export interface AccountClearDataInput {
  confirmation_token: string;
  scope_version: string;
  confirm_text: string;
}

export interface AccountClearDataResult {
  status: "completed" | "partial_cleanup_deferred";
  action: "clear_data";
  scope_version: string;
  keeps_session: true;
  steps: Record<string, string>;
  deferred_steps: string[];
}

export interface AccountDeleteInput {
  confirmation_token: string;
  scope_version: string;
  confirm_text: string;
}

/* ------------------------------------------------------------------ */
/* Catalog                                                             */
/* ------------------------------------------------------------------ */

export interface MediaSummary {
  media_id: string;
  media_type: MediaType;
  entity_kind: EntityKind;
  title: string;
  original_language: string | null;
  release_year: number | null;
  is_private: boolean;
  title_source: string | null;
  /** Library-shared read projections; filled by local search only. */
  cover_url?: string | null;
  display_title?: string | null;
  community_rating?: LibraryCommunityRating | null;
  bangumi_id?: string | null;
}

export interface ProviderStatus {
  provider: string;
  /** Observed values: "ok", "partial", "timeout", "unsupported", "unavailable". */
  status: string;
  error_code: string | null;
  retry_after_seconds: number | null;
}

export interface CatalogSearchResult {
  query: string;
  items: MediaSummary[];
  providers: ProviderStatus[];
  partial: boolean;
  fetched_at: IsoDateTime;
  next_cursor: string | null;
  policy?: string;
  queried_sources?: string[];
  skipped_sources?: string[];
  freshness?: string;
}

export interface CollectedMedia {
  media_id: string;
  library_item_id: string;
  reused_media: boolean;
  materialization: string;
  completeness: string;
  item: LibraryItem;
}

export interface LibraryHistoryEvent {
  sequence: number;
  event_id: string;
  media_id: string | null;
  entity_kind: string;
  entity_id: string | null;
  event_type: string;
  old_value: unknown;
  new_value: unknown;
  occurred_at: IsoDateTime | null;
  recorded_at: IsoDateTime;
  source: string;
  request_key: string | null;
  operation_id: string | null;
}

export interface LibraryHistoryPage {
  events: LibraryHistoryEvent[];
  next_sequence: number | null;
}

export interface CatalogSourceView {
  source_id: string;
  provider: string;
  label: string;
  kind: string;
  enabled: boolean;
  active_dataset: string | null;
  freshness_seconds: number | null;
}

export interface CatalogDatasetView {
  dataset_id: string;
  source_id: string;
  provider: string;
  version: string | null;
  status: string;
  record_count: number | null;
  checksum: string | null;
  index_path: string | null;
  error_code: string | null;
  created_at: IsoDateTime;
  updated_at: IsoDateTime;
  activated_at: IsoDateTime | null;
  is_active: boolean;
}

export interface CatalogJobView {
  job_id: string;
  status: string;
  phase: string | null;
  progress: Record<string, unknown> | null;
  error_code: string | null;
  attempt: number;
  result: unknown;
}

export interface TitleView {
  title: string;
  language: string | null;
  title_type: string;
  is_primary: boolean;
  source: string;
  source_updated_at: IsoDateTime | null;
  observed_at: IsoDateTime;
}

export interface ExternalRefView {
  provider: string;
  entity_type: string;
  external_id: string;
  url: string | null;
}

export interface SourceValueView {
  provider: string;
  field: string;
  value: unknown;
  value_type: string;
  fetched_at: IsoDateTime;
  source_updated_at: IsoDateTime | null;
  completeness: string;
}

export interface RatingView {
  provider: string;
  score: number;
  scale_min: number;
  scale_max: number;
  vote_count: number | null;
  fetched_at: IsoDateTime;
  source_updated_at: IsoDateTime | null;
}

export interface ImageView {
  provider: string;
  image_kind: string;
  url: string;
  fetched_at: IsoDateTime;
}

export interface RelationView {
  relation_type: string;
  direction: string;
  media: MediaSummary;
  ordinal: number | null;
}

export interface MediaDetails {
  media: MediaSummary;
  titles: TitleView[];
  external_refs: ExternalRefView[];
  source_values: SourceValueView[];
  ratings: RatingView[];
  images: ImageView[];
  relations: RelationView[];
  library_item_id: string | null;
  resolved_from_media_id: string | null;
  /**
   * Poster-class cover image of this work, projected by the read API so a
   * detail surface never has to guess between `images` entries.
   */
  cover_url: string | null;
  /** The caller's collection record for this media, or `null` when not collected. */
  library_item: LibraryItem | null;
}

export interface BroadcastSlotView {
  broadcast_id: string;
  media_id: string;
  episode_media_id: string | null;
  provider: string;
  slot_kind: string;
  starts_at: IsoDateTime;
  ends_at: IsoDateTime | null;
  timezone: string | null;
  status: string;
}

/* ------------------------------------------------------------------ */
/* Library                                                             */
/* ------------------------------------------------------------------ */

export const LIBRARY_STATUSES = [
  "planned",
  "in_progress",
  "completed",
  "on_hold",
  "dropped",
] as const;
export type LibraryStatus = (typeof LIBRARY_STATUSES)[number];

export interface LocalMedia {
  media_id: string;
  tenant_id: string;
  owner_id: string;
  title: string;
  media_type: MediaType;
  entity_kind: EntityKind;
  revision: number;
}

/**
 * Compact progress summary projected on a library row so a poster wall can
 * render "12 / 22" without one progress request per card.
 */
export interface LibraryProgressSummary {
  kind: ProgressKind;
  unit_kind: EpisodicUnitKind | ReadingUnit | "";
  current: number;
  total: number | null;
}

/**
 * Community score projected on a library row so status-driven cards can show
 * e.g. `BGM 8.1` for a planned work without an extra catalog round-trip.
 * The provider is part of the value: a community score is never presented as
 * the user's own rating.
 */
export interface LibraryCommunityRating {
  score: number;
  scale_min: number;
  scale_max: number;
  provider: string;
  vote_count: number | null;
}

export interface LibraryItem {
  library_item_id: string;
  tenant_id: string;
  owner_id: string;
  media_id: string;
  status: LibraryStatus;
  rating: number | null;
  notes: string | null;
  source: string;
  revision: number;
  /** Whether the owner pinned this row for quick access (e.g. 收看计划). */
  pinned: boolean;
  tags: string[];
  created_at: IsoDateTime;
  updated_at: IsoDateTime;
  media_title: string;
  media_type: MediaType;
  entity_kind: EntityKind;
  custom_title: string | null;
  media_title_source: string | null;
  /** Poster-class cover image, projected from the media catalog. */
  cover_url: string | null;
  /** Primary progress record summary, or `null` when the work has no progress. */
  progress: LibraryProgressSummary | null;
  /** Best community rating of this work, or `null` when no source has one. */
  community_rating: LibraryCommunityRating | null;
  /** Localized (Chinese) title when the provider supplied one, else null. */
  display_title: string | null;
  /** Bangumi subject id, used for direct external links when known. */
  bangumi_id: string | null;
}

export interface LibraryPage {
  items: LibraryItem[];
  next_cursor: string | null;
}

/* ------------------------------------------------------------------ */
/* Progress                                                            */
/* ------------------------------------------------------------------ */

export const PROGRESS_KINDS = ["episodic", "completion", "reading"] as const;
export type ProgressKind = (typeof PROGRESS_KINDS)[number];

export const EPISODIC_UNIT_KINDS = ["episode", "volume", "chapter"] as const;
export type EpisodicUnitKind = (typeof EPISODIC_UNIT_KINDS)[number];

export const READING_UNITS = ["page", "chapter", "percent"] as const;
export type ReadingUnit = (typeof READING_UNITS)[number];

export const PROGRESS_UNIT_STATES = [
  "watched",
  "read",
  "played",
  "skipped",
] as const;
export type ProgressUnitStateValue = (typeof PROGRESS_UNIT_STATES)[number];

export interface EpisodicProgressPayload {
  watched_count: number;
  total_units: number | null;
}

export interface CompletionProgressPayload {
  completed: boolean;
}

export interface ReadingProgressPayload {
  unit: ReadingUnit;
  position: number;
  total: number | null;
}

interface ProgressRecordBase {
  progress_id: string;
  tenant_id: string;
  owner_id: string;
  media_id: string;
  revision: number;
  last_source: string;
  updated_at: IsoDateTime;
}

export interface EpisodicProgressRecord extends ProgressRecordBase {
  kind: "episodic";
  unit_kind: EpisodicUnitKind;
  payload: EpisodicProgressPayload;
}

export interface CompletionProgressRecord extends ProgressRecordBase {
  kind: "completion";
  unit_kind: "";
  payload: CompletionProgressPayload;
}

export interface ReadingProgressRecord extends ProgressRecordBase {
  kind: "reading";
  unit_kind: "";
  payload: ReadingProgressPayload;
}

export type ProgressRecord =
  | EpisodicProgressRecord
  | CompletionProgressRecord
  | ReadingProgressRecord;

export interface ProgressUnitState {
  unit_media_id: string;
  unit_kind: EpisodicUnitKind;
  state: ProgressUnitStateValue;
  position: Record<string, unknown> | null;
  updated_at: IsoDateTime;
}

export interface ProgressView {
  media_id: string;
  records: ProgressRecord[];
  unit_states: ProgressUnitState[];
  episodic_episode_watched: number | null;
  episodic_volume_watched: number | null;
}

/* ------------------------------------------------------------------ */
/* Plans                                                               */
/* ------------------------------------------------------------------ */

export const MEDIA_PLAN_STATUSES = [
  "planned",
  "active",
  "on_hold",
  "completed",
  "cancelled",
] as const;
export type MediaPlanStatus = (typeof MEDIA_PLAN_STATUSES)[number];

export interface MediaPlan {
  plan_id: string;
  tenant_id: string;
  owner_id: string;
  media_id: string;
  plan_kind: string;
  payload: Record<string, unknown>;
  status: MediaPlanStatus;
  revision: number;
  created_at: IsoDateTime;
  updated_at: IsoDateTime;
}

/* ------------------------------------------------------------------ */
/* Calendar + consumption activities                                   */
/* ------------------------------------------------------------------ */

export const CALENDAR_EVENT_KINDS = ["user_event", "agent_proposal"] as const;
export type CalendarEventKind = (typeof CALENDAR_EVENT_KINDS)[number];

export const CALENDAR_ENTRY_STATUSES = [
  "proposed",
  "confirmed",
  "agent_confirmed",
  "cancelled",
] as const;
export type CalendarEntryStatus = (typeof CALENDAR_ENTRY_STATUSES)[number];

export const CALENDAR_CONFIRM_DECISIONS = ["accept", "reject"] as const;
export type CalendarConfirmDecision =
  (typeof CALENDAR_CONFIRM_DECISIONS)[number];

export interface CalendarOccurrence {
  starts_at: IsoDateTime;
  ends_at: IsoDateTime | null;
}

export interface CalendarEntry {
  entry_id: string;
  tenant_id: string;
  owner_id: string;
  media_id: string | null;
  media_plan_id: string | null;
  event_kind: CalendarEventKind;
  title: string | null;
  starts_at: IsoDateTime;
  ends_at: IsoDateTime | null;
  timezone: string;
  recurrence_rule: string | null;
  status: CalendarEntryStatus;
  proposal_ref: string | null;
  revision: number;
  confirmed_at: IsoDateTime | null;
  occurrences: CalendarOccurrence[];
}

export interface ConsumptionActivity {
  activity_id: string;
  tenant_id: string;
  owner_id: string;
  media_id: string;
  activity_kind: string;
  occurred_at: IsoDateTime;
  quantity: number | null;
  unit: string | null;
  source: string;
  request_key: string;
}

/* ------------------------------------------------------------------ */
/* Settings                                                            */
/* ------------------------------------------------------------------ */

export const SETTING_KEYS = [
  "language",
  "timezone",
  "week_start",
  "theme",
  "primary_color",
  "default_media_type",
  "provider_preferences",
  "privacy",
  "web_retrieval",
  "onboarding",
] as const;
export type SettingKey = (typeof SETTING_KEYS)[number];

export const ONBOARDING_STEPS = ["bangumi", "library", "plan", "model"] as const;
export type OnboardingStep = (typeof ONBOARDING_STEPS)[number];

export const ONBOARDING_V2_STEP_IDS = [
  "appearance",
  "bangumi",
  "tmdb",
  "web_search",
  "memory",
] as const;
export type OnboardingV2StepId = (typeof ONBOARDING_V2_STEP_IDS)[number];

export const ONBOARDING_V2_STEP_STATUSES = [
  "pending",
  "saved",
  "kept_current",
  "skipped",
  "unavailable",
  "failed",
  "unverified",
  "dismissed",
] as const;
export type OnboardingV2StepStatus = (typeof ONBOARDING_V2_STEP_STATUSES)[number];

export const ONBOARDING_V2_TERMINAL_STATUSES = [
  "saved",
  "kept_current",
  "skipped",
  "unavailable",
] as const;
export type OnboardingV2TerminalStatus =
  (typeof ONBOARDING_V2_TERMINAL_STATUSES)[number];

export const ONBOARDING_V2_PHASES = [
  "not_started",
  "in_progress",
  "paused",
  "completed",
] as const;
export type OnboardingV2Phase = (typeof ONBOARDING_V2_PHASES)[number];

export type OnboardingV2StepSource = "user" | "server" | "legacy";

export interface OnboardingV2StepRecord {
  status: OnboardingV2StepStatus;
  updated_at?: string | null;
  source?: OnboardingV2StepSource | null;
}

export interface OnboardingSettings {
  dismissed: boolean;
  completed_at: string | null;
  skipped_steps: OnboardingStep[];
  chat_disclosure_ack_version: string | null;
  schema_version?: 1 | 2;
  phase?: OnboardingV2Phase;
  current_step?: OnboardingV2StepId | null;
  steps?: Partial<Record<OnboardingV2StepId, OnboardingV2StepRecord>>;
}

export const THEMES = ["system", "light", "dark"] as const;
export type Theme = (typeof THEMES)[number];

export interface PrivacySettings {
  memory: boolean;
  activity: boolean;
  analytics: boolean;
}

/** Paid web retrieval preferences owned by this identity. */
export interface WebRetrievalSettings {
  allow_paid_calls: boolean;
  confirm_each_call: boolean;
}

export interface Settings {
  language: string;
  timezone: string;
  week_start: number;
  theme: Theme;
  primary_color?: string;
  default_media_type: MediaType;
  provider_preferences: Record<string, boolean>;
  privacy: PrivacySettings;
  web_retrieval: WebRetrievalSettings;
  onboarding?: OnboardingSettings;
}

/** `null` means the setting still has its built-in default. */
export type SettingsRevisions = Partial<Record<SettingKey, IsoDateTime | null>>;

export interface SettingsEnvelope {
  settings: Settings;
  revisions: SettingsRevisions;
}

/**
 * Partial update body. Keys are replaced wholesale, so nested objects
 * (`provider_preferences`, `privacy`) must always be sent complete.
 */
export type SettingsPatch = Partial<Settings>;

/** Temporary, server-issued grant allowing AI draft edits on a bounded card/draft/field set. */
export interface SettingsEditGrant {
  grant_id: string;
  tenant_id?: string;
  owner_ref?: string;
  session_id: string;
  card_id: string;
  draft_id: string;
  target_id: string;
  allowed_fields: string[];
  base_revision: string | null;
  draft_version?: number;
  issued_at: IsoDateTime;
  expires_at: IsoDateTime;
  revoked_at: IsoDateTime | null;
  consumed_at: IsoDateTime | null;
}

export interface SettingsGrantIssueInput {
  session_id: string;
  card_id: string;
  draft_id: string;
  target_id: string;
  allowed_fields: readonly string[];
  base_revision?: string | null;
  ttl_seconds?: number;
}

export interface SettingsGrantEnvelope {
  grant: SettingsEditGrant;
}

export interface SettingsNullableGrantEnvelope {
  grant: SettingsEditGrant | null;
}

/* ------------------------------------------------------------------ */
/* Account sync + merge (remote provider reconciliation)               */
/* ------------------------------------------------------------------ */

export interface BindingView {
  binding_id: string;
  provider: string;
  external_account_id: string | null;
  /** Observed values: "active", "revoked". */
  status: string;
  granted_scopes: string[];
  revision: number;
  created_at: IsoDateTime;
  updated_at: IsoDateTime;
  revoked_at: IsoDateTime | null;
}

export interface RemoteSnapshotItem {
  snapshot_item_id: string;
  provider: string;
  entity_type: string;
  external_id: string;
  resolved_media_id: string | null;
  fields: Record<string, unknown>;
  remote_item_digest: string;
  remote_version: string | null;
}

export interface RemoteSnapshot {
  snapshot_id: string;
  binding_id: string;
  provider: string;
  external_account_id: string;
  observed_at: IsoDateTime;
  content_digest: string;
  /** Observed values: "complete", "partial". */
  completeness: string;
  mapping_version: string;
  remote_cursor: string | null;
  entry_count: number;
  items: RemoteSnapshotItem[];
}

/** Snapshot DTO with the pagination cursor injected by the HTTP layer. */
export interface RemoteSnapshotPage extends RemoteSnapshot {
  next_cursor: string | null;
}

export const MERGE_CHOICES = [
  "keep_local",
  "use_remote",
  "skip",
  "remove_local",
] as const;
export type MergeChoiceValue = (typeof MERGE_CHOICES)[number];

export const MERGE_CLASSIFICATIONS = [
  "equal",
  "remote_changed",
  "local_changed",
  "both_changed",
  "no_baseline",
  "unsupported",
  "local_only",
  "remote_only",
  "mapping_missing",
  "remote_missing",
  "partial_unknown",
] as const;
export type MergeClassification = (typeof MERGE_CLASSIFICATIONS)[number];

export interface MergeChoice {
  item_id: string;
  field: string;
  choice: MergeChoiceValue;
}

export interface MergePreviewField {
  item_id: string;
  snapshot_item_id: string;
  external_id: string;
  media_id: string | null;
  field: string;
  local_record_type: string | null;
  local_record_id: string | null;
  local_revision: number;
  local_value: unknown;
  remote_value: unknown;
  baseline_value: unknown;
  override_value: unknown;
  classification: MergeClassification;
  permitted_choices: MergeChoiceValue[];
}

export interface MergePreview {
  preview_id: string;
  preview_digest: string;
  snapshot_id: string;
  snapshot_digest: string;
  binding_id: string;
  mapping_version: string;
  completeness: string;
  created_at: IsoDateTime;
  expires_at: IsoDateTime;
  fields: MergePreviewField[];
}

/** Preview DTO with the pagination cursor injected by the HTTP layer. */
export interface MergePreviewPage extends MergePreview {
  next_cursor: string | null;
}

export interface MergeSelection {
  selection_id: string;
  item_id: string;
  field: string;
  choice: MergeChoiceValue;
  local_revision: number;
  request_key: string;
}

export interface MergeItemReceipt {
  snapshot_item_id: string;
  media_id: string | null;
  /** Observed values: "pending", "completed", "failed". */
  status: string;
  decision_ids: string[];
  result_revisions: Record<string, number>;
  error_code: string | null;
}

export interface MergeReceipt {
  operation_id: string;
  preview_id: string;
  /** Observed values: "pending", "completed", "partial". */
  status: string;
  items: MergeItemReceipt[];
}

/** Returned by the confirmation step; `confirmation_ref` must be passed to commit. */
export interface MergeConfirmation {
  confirmation_ref: string;
  operation_key: string;
}

/* ------------------------------------------------------------------ */
/* Collection sync plans (one-shot import)                             */
/* ------------------------------------------------------------------ */

export const COLLECTION_SYNC_SECTIONS = [
  "importable",
  "differences",
  "manual",
] as const;
export type CollectionSyncSection = (typeof COLLECTION_SYNC_SECTIONS)[number];

export interface CollectionSyncSummary {
  importable_items: number;
  existing_items: number;
  manual_items: number;
  unchanged_fields: number;
}

/** Plan header returned by `POST .../collection-sync/plans`. */
export interface CollectionSyncPlanSummary {
  preview_id: string;
  snapshot_id: string;
  plan_digest: string;
  /** Observed values: "import_only". */
  strategy: string;
  /** Observed values: "complete", "partial". */
  completeness: string;
  summary: CollectionSyncSummary;
}

/** Row of the `importable` / `manual` sections. */
export interface CollectionSyncPlanItem {
  item_id: string;
  snapshot_item_id: string;
  media_id: string | null;
  title: string | null;
  fields: string[];
  reasons: string[];
}

/** Row of the `differences` section (one row per differing field). */
export interface CollectionSyncDifferenceItem {
  item_id: string;
  snapshot_item_id: string;
  media_id: string | null;
  title: string | null;
  field: string;
  classification: string;
  local_value: unknown;
  remote_value: unknown;
}

interface CollectionSyncSectionPageBase extends CollectionSyncPlanSummary {
  next_cursor: string | null;
}

export interface CollectionSyncItemSectionPage
  extends CollectionSyncSectionPageBase {
  section: "importable" | "manual";
  items: CollectionSyncPlanItem[];
}

export interface CollectionSyncDifferenceSectionPage
  extends CollectionSyncSectionPageBase {
  section: "differences";
  items: CollectionSyncDifferenceItem[];
}

export type CollectionSyncPlanSectionPage =
  | CollectionSyncItemSectionPage
  | CollectionSyncDifferenceSectionPage;

/** Receipt of a collection-sync apply, also returned by the `/result` lookup. */
export interface CollectionSyncResult {
  operation_id: string;
  preview_id: string;
  /** Observed values: "pending", "completed", "partial". */
  status: string;
  imported_items: number;
  skipped_items: number;
  failed_items: number;
  /** Entries still waiting for their library write (an interrupted import). */
  pending_items: number;
  total_items: number;
}

/** Collection state for one media id (batch lookup used by search cards). */
export interface LibraryLookupEntry {
  media_id: string;
  library_item_id: string;
  status: LibraryStatus;
}

export interface LibraryLookupResult {
  items: LibraryLookupEntry[];
}

/** Result of explicitly materializing a provider entity into the local catalog. */
export interface MaterializationResult {
  media: MediaSummary;
  source_id: string;
  /** False when the external identity already had local media (idempotent replay). */
  created: boolean;
  minimal: boolean;
  completeness: string;
}
