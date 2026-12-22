-- RFC-04 managed trial invite-code redemption ledger and global budget control.
-- Monetary amounts are integer micro-units. Redemption rows survive account
-- deletion so a code id can never be redeemed again.

CREATE TABLE trial_redemptions (
    code_id TEXT PRIMARY KEY CHECK(length(code_id) BETWEEN 1 AND 128),
    user_id TEXT NULL REFERENCES users(user_id) ON DELETE SET NULL,
    model_profile TEXT NOT NULL CHECK(length(model_profile) BETWEEN 1 AND 128),
    granted_micro INTEGER NOT NULL CHECK(granted_micro > 0),
    redeemed_at TEXT NOT NULL
) STRICT;

CREATE INDEX trial_redemptions_user ON trial_redemptions(user_id);

CREATE TABLE trial_accounts (
    user_id TEXT PRIMARY KEY REFERENCES users(user_id) ON DELETE CASCADE,
    model_profile TEXT NOT NULL CHECK(length(model_profile) BETWEEN 1 AND 128),
    total_granted_micro INTEGER NOT NULL CHECK(total_granted_micro >= 0),
    spent_micro INTEGER NOT NULL DEFAULT 0 CHECK(spent_micro >= 0),
    reserved_micro INTEGER NOT NULL DEFAULT 0 CHECK(reserved_micro >= 0),
    status TEXT NOT NULL DEFAULT 'active' CHECK(status IN ('active','exhausted','suspended')),
    updated_at TEXT NOT NULL,
    CHECK(spent_micro + reserved_micro <= total_granted_micro)
) STRICT;

CREATE TABLE trial_ledger_entries (
    ledger_id TEXT PRIMARY KEY CHECK(length(ledger_id) = 36),
    user_id TEXT NULL REFERENCES users(user_id) ON DELETE SET NULL,
    code_id TEXT NULL REFERENCES trial_redemptions(code_id),
    run_id TEXT NULL CHECK(run_id IS NULL OR length(run_id) BETWEEN 1 AND 256),
    model_call_id TEXT NOT NULL UNIQUE CHECK(length(model_call_id) BETWEEN 1 AND 256),
    model_profile TEXT NOT NULL CHECK(length(model_profile) BETWEEN 1 AND 128),
    status TEXT NOT NULL CHECK(
        status IN ('reserved','settled','released','pending_reconciliation')
    ),
    reserved_micro INTEGER NOT NULL CHECK(reserved_micro >= 0),
    settled_micro INTEGER NULL CHECK(settled_micro >= 0),
    cache_read_tokens INTEGER NULL CHECK(cache_read_tokens >= 0),
    cache_miss_tokens INTEGER NULL CHECK(cache_miss_tokens >= 0),
    output_tokens INTEGER NULL CHECK(output_tokens >= 0),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    CHECK(settled_micro IS NULL OR settled_micro <= reserved_micro)
) STRICT;

CREATE INDEX trial_ledger_entries_user ON trial_ledger_entries(user_id);

CREATE INDEX trial_ledger_entries_status ON trial_ledger_entries(status);

CREATE TABLE revoked_invite_codes (
    code_id TEXT PRIMARY KEY CHECK(length(code_id) BETWEEN 1 AND 129),
    reason TEXT NULL,
    revoked_at TEXT NOT NULL
) STRICT;

CREATE TABLE trial_global_control (
    control_id TEXT PRIMARY KEY DEFAULT 'default' CHECK(control_id = 'default'),
    paused INTEGER NOT NULL DEFAULT 0 CHECK(paused IN (0,1)),
    total_budget_micro INTEGER NOT NULL CHECK(total_budget_micro >= 0),
    daily_budget_micro INTEGER NOT NULL CHECK(daily_budget_micro >= 0),
    total_spent_micro INTEGER NOT NULL DEFAULT 0 CHECK(total_spent_micro >= 0),
    total_reserved_micro INTEGER NOT NULL DEFAULT 0 CHECK(total_reserved_micro >= 0),
    daily_date_utc TEXT NOT NULL CHECK(length(daily_date_utc) = 10),
    daily_spent_micro INTEGER NOT NULL DEFAULT 0 CHECK(daily_spent_micro >= 0),
    daily_reserved_micro INTEGER NOT NULL DEFAULT 0 CHECK(daily_reserved_micro >= 0),
    updated_at TEXT NOT NULL
) STRICT;

INSERT INTO trial_global_control(
    control_id,paused,total_budget_micro,daily_budget_micro,total_spent_micro,
    total_reserved_micro,daily_date_utc,daily_spent_micro,daily_reserved_micro,updated_at
) VALUES(
    'default',0,0,0,0,0,'1970-01-01',0,0,'1970-01-01T00:00:00+00:00'
);
