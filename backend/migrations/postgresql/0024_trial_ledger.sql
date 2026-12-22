-- RFC-04 managed trial invite-code redemption ledger and global budget control.
-- Monetary amounts are integer micro-units. Redemption rows survive account
-- deletion so a code id can never be redeemed again.

CREATE TABLE trial_redemptions (
    code_id TEXT NOT NULL,
    user_id UUID NULL,
    model_profile TEXT NOT NULL,
    granted_micro BIGINT NOT NULL,
    redeemed_at TIMESTAMPTZ NOT NULL,
    CONSTRAINT trial_redemptions_pkey PRIMARY KEY (code_id),
    CONSTRAINT trial_redemptions_code_id_length CHECK(char_length(code_id) BETWEEN 1 AND 128),
    CONSTRAINT trial_redemptions_profile_length CHECK(char_length(model_profile) BETWEEN 1 AND 128),
    CONSTRAINT trial_redemptions_granted_positive CHECK(granted_micro > 0),
    CONSTRAINT trial_redemptions_user_fk FOREIGN KEY (user_id)
        REFERENCES users(user_id) ON DELETE SET NULL
);

CREATE INDEX trial_redemptions_user ON trial_redemptions(user_id);

CREATE TABLE trial_accounts (
    user_id UUID NOT NULL,
    model_profile TEXT NOT NULL,
    total_granted_micro BIGINT NOT NULL,
    spent_micro BIGINT NOT NULL DEFAULT 0,
    reserved_micro BIGINT NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'active',
    updated_at TIMESTAMPTZ NOT NULL,
    CONSTRAINT trial_accounts_pkey PRIMARY KEY (user_id),
    CONSTRAINT trial_accounts_user_fk FOREIGN KEY (user_id)
        REFERENCES users(user_id) ON DELETE CASCADE,
    CONSTRAINT trial_accounts_profile_length CHECK(char_length(model_profile) BETWEEN 1 AND 128),
    CONSTRAINT trial_accounts_granted_nonnegative CHECK(total_granted_micro >= 0),
    CONSTRAINT trial_accounts_spent_nonnegative CHECK(spent_micro >= 0),
    CONSTRAINT trial_accounts_reserved_nonnegative CHECK(reserved_micro >= 0),
    CONSTRAINT trial_accounts_status_check CHECK(status IN ('active','exhausted','suspended')),
    CONSTRAINT trial_accounts_balance_check CHECK(spent_micro + reserved_micro <= total_granted_micro)
);

CREATE TABLE trial_ledger_entries (
    ledger_id TEXT NOT NULL,
    user_id UUID NULL,
    code_id TEXT NULL,
    run_id TEXT NULL,
    model_call_id TEXT NOT NULL,
    model_profile TEXT NOT NULL,
    status TEXT NOT NULL,
    reserved_micro BIGINT NOT NULL,
    settled_micro BIGINT NULL,
    cache_read_tokens INTEGER NULL,
    cache_miss_tokens INTEGER NULL,
    output_tokens INTEGER NULL,
    created_at TIMESTAMPTZ NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL,
    CONSTRAINT trial_ledger_entries_pkey PRIMARY KEY (ledger_id),
    CONSTRAINT trial_ledger_entries_model_call_key UNIQUE (model_call_id),
    CONSTRAINT trial_ledger_entries_user_fk FOREIGN KEY (user_id)
        REFERENCES users(user_id) ON DELETE SET NULL,
    CONSTRAINT trial_ledger_entries_code_fk FOREIGN KEY (code_id)
        REFERENCES trial_redemptions(code_id),
    CONSTRAINT trial_ledger_entries_ledger_id_length CHECK(char_length(ledger_id) = 36),
    CONSTRAINT trial_ledger_entries_run_id_length CHECK(
        run_id IS NULL OR char_length(run_id) BETWEEN 1 AND 256
    ),
    CONSTRAINT trial_ledger_entries_model_call_length CHECK(
        char_length(model_call_id) BETWEEN 1 AND 256
    ),
    CONSTRAINT trial_ledger_entries_profile_length CHECK(char_length(model_profile) BETWEEN 1 AND 128),
    CONSTRAINT trial_ledger_entries_status_check CHECK(
        status IN ('reserved','settled','released','pending_reconciliation')
    ),
    CONSTRAINT trial_ledger_entries_reserved_nonnegative CHECK(reserved_micro >= 0),
    CONSTRAINT trial_ledger_entries_settled_nonnegative CHECK(settled_micro IS NULL OR settled_micro >= 0),
    CONSTRAINT trial_ledger_entries_cache_read_nonnegative CHECK(cache_read_tokens IS NULL OR cache_read_tokens >= 0),
    CONSTRAINT trial_ledger_entries_cache_miss_nonnegative CHECK(cache_miss_tokens IS NULL OR cache_miss_tokens >= 0),
    CONSTRAINT trial_ledger_entries_output_nonnegative CHECK(output_tokens IS NULL OR output_tokens >= 0),
    CONSTRAINT trial_ledger_entries_settled_cap CHECK(settled_micro IS NULL OR settled_micro <= reserved_micro)
);

CREATE INDEX trial_ledger_entries_user ON trial_ledger_entries(user_id);

CREATE INDEX trial_ledger_entries_status ON trial_ledger_entries(status);

CREATE TABLE revoked_invite_codes (
    code_id TEXT NOT NULL,
    reason TEXT NULL,
    revoked_at TIMESTAMPTZ NOT NULL,
    CONSTRAINT revoked_invite_codes_pkey PRIMARY KEY (code_id),
    CONSTRAINT revoked_invite_codes_code_id_length CHECK(char_length(code_id) BETWEEN 1 AND 129)
);

CREATE TABLE trial_global_control (
    control_id TEXT NOT NULL DEFAULT 'default',
    paused BOOLEAN NOT NULL DEFAULT FALSE,
    total_budget_micro BIGINT NOT NULL,
    daily_budget_micro BIGINT NOT NULL,
    total_spent_micro BIGINT NOT NULL DEFAULT 0,
    total_reserved_micro BIGINT NOT NULL DEFAULT 0,
    daily_date_utc TEXT NOT NULL,
    daily_spent_micro BIGINT NOT NULL DEFAULT 0,
    daily_reserved_micro BIGINT NOT NULL DEFAULT 0,
    updated_at TIMESTAMPTZ NOT NULL,
    CONSTRAINT trial_global_control_pkey PRIMARY KEY (control_id),
    CONSTRAINT trial_global_control_singleton CHECK(control_id = 'default'),
    CONSTRAINT trial_global_control_total_budget_nonnegative CHECK(total_budget_micro >= 0),
    CONSTRAINT trial_global_control_daily_budget_nonnegative CHECK(daily_budget_micro >= 0),
    CONSTRAINT trial_global_control_total_spent_nonnegative CHECK(total_spent_micro >= 0),
    CONSTRAINT trial_global_control_total_reserved_nonnegative CHECK(total_reserved_micro >= 0),
    CONSTRAINT trial_global_control_daily_spent_nonnegative CHECK(daily_spent_micro >= 0),
    CONSTRAINT trial_global_control_daily_reserved_nonnegative CHECK(daily_reserved_micro >= 0),
    CONSTRAINT trial_global_control_daily_date_length CHECK(char_length(daily_date_utc) = 10)
);

INSERT INTO trial_global_control(
    control_id,paused,total_budget_micro,daily_budget_micro,total_spent_micro,
    total_reserved_micro,daily_date_utc,daily_spent_micro,daily_reserved_micro,updated_at
) VALUES(
    'default',FALSE,0,0,0,0,'1970-01-01',0,0,'1970-01-01T00:00:00+00:00'
);
