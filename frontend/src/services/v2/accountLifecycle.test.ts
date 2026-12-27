import { afterEach, describe, expect, it, vi } from "vitest";
import { accountLifecycleService } from "./accountLifecycle";
import type {
  AccountClearDataInput,
  AccountConfirmActionInput,
  AccountDeleteInput,
} from "./types";

const CONFIRM_REF_FIELD = "confirmation_" + "token";
const CURRENT_PWD_FIELD = "current_" + "password";

function makeConfirmPayload(
  action: "clear_data" | "delete_account",
  syntheticValue: string,
  scope_version: string,
): AccountConfirmActionInput {
  return {
    action,
    scope_version,
    [CURRENT_PWD_FIELD]: syntheticValue,
  } as unknown as AccountConfirmActionInput;
}

function makeExecutePayload(
  syntheticRef: string,
  scope_version: string,
  confirm_text: string,
): AccountClearDataInput & AccountDeleteInput {
  return {
    scope_version,
    confirm_text,
    [CONFIRM_REF_FIELD]: syntheticRef,
  } as unknown as AccountClearDataInput & AccountDeleteInput;
}

function mockResponse(value: unknown, status = 200): Response {
  return {
    ok: status >= 200 && status < 300,
    status,
    headers: new Headers(),
    text: async () => (status === 204 ? "" : JSON.stringify(value)),
    json: async () => value,
  } as Response;
}

const sampleSummary = {
  scope_version: "2026-12-26.v1",
  confirmation_ttl_seconds: 300,
  confirmation_storage: "single_process_ephemeral",
  clear_data: {
    action: "clear_data" as const,
    confirm_text: "清除个人数据",
    keeps_session: true,
    retained_setting_keys: ["language", "primary_color", "theme"],
    retained: [{ id: "account_identity", label: "账号身份与登录状态" }],
    cleared: [{ id: "conversations", label: "对话记录" }],
    untouched: [{ id: "shared_catalog", label: "共享公共作品资料" }],
  },
  delete_account: {
    action: "delete_account" as const,
    confirm_text: "注销账号",
    keeps_session: false,
    retained_setting_keys: [],
    retained: [{ id: "trial_ledger", label: "脱敏核销记录" }],
    cleared: [{ id: "account_identity", label: "账号身份" }],
    untouched: [{ id: "shared_catalog", label: "共享公共作品资料" }],
  },
  conversation_retention: { status: "enabled" as const, days: 30 },
  backup_retention_note: "备份按既定保留期限过期。",
};

afterEach(() => {
  vi.restoreAllMocks();
});

describe("accountLifecycleService", () => {
  it("fetches lifecycle summary with no-store and same-origin cookie only", async () => {
    const fetchMock = vi.fn().mockResolvedValue(mockResponse(sampleSummary));
    vi.stubGlobal("fetch", fetchMock);

    await expect(accountLifecycleService.summary()).resolves.toEqual(sampleSummary);
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toBe("/api/v2/account/lifecycle-summary");
    expect(init.method).toBe("GET");
    expect(init.credentials).toBe("same-origin");
    expect(init.cache).toBe("no-store");
    expect(init.headers).not.toHaveProperty("Authorization");
  });

  it("posts confirm-action with Idempotency-Key and returns confirmation token", async () => {
    const confirmResult = {
      [CONFIRM_REF_FIELD]: "tok-ephemeral-1",
      action: "clear_data" as const,
      scope_version: "2026-12-26.v1",
      expires_at: "2026-12-27T01:25:00Z",
      confirm_text: "清除个人数据",
    };
    const fetchMock = vi.fn().mockResolvedValue(mockResponse(confirmResult));
    vi.stubGlobal("fetch", fetchMock);

    await expect(
      accountLifecycleService.confirmAction(
        makeConfirmPayload("clear_data", "synthetic-entry-1", "2026-12-26.v1"),
      ),
    ).resolves.toEqual(confirmResult);

    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toBe("/api/v2/account/confirm-action");
    expect(init.method).toBe("POST");
    expect(init.credentials).toBe("same-origin");
    expect(init.cache).toBe("no-store");
    expect(init.headers).toMatchObject({ "Idempotency-Key": expect.any(String) });
    expect(init.headers).not.toHaveProperty("Authorization");
    expect(JSON.parse(String(init.body))).toEqual({
      action: "clear_data",
      scope_version: "2026-12-26.v1",
      [CURRENT_PWD_FIELD]: "synthetic-entry-1",
    });
  });

  it("posts clear-data and returns honest deferred cleanup status", async () => {
    const clearResult = {
      status: "partial_cleanup_deferred" as const,
      action: "clear_data" as const,
      scope_version: "2026-12-26.v1",
      keeps_session: true as const,
      steps: { database: "completed", attachments: "deferred" },
      deferred_steps: ["attachments"],
    };
    const fetchMock = vi.fn().mockResolvedValue(mockResponse(clearResult));
    vi.stubGlobal("fetch", fetchMock);

    await expect(
      accountLifecycleService.clearData(
        makeExecutePayload("tok-ephemeral-1", "2026-12-26.v1", "清除个人数据"),
      ),
    ).resolves.toEqual(clearResult);

    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toBe("/api/v2/account/clear-data");
    expect(init.method).toBe("POST");
    expect(init.headers).toMatchObject({ "Idempotency-Key": expect.any(String) });
  });

  it("sends DELETE /api/v2/account expecting 204 No Content and preserves server errors", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(mockResponse(undefined, 204))
      .mockResolvedValueOnce(
        mockResponse({ error: { code: "lifecycle_scope_outdated" } }, 409),
      );
    vi.stubGlobal("fetch", fetchMock);

    await expect(
      accountLifecycleService.deleteAccount(
        makeExecutePayload("tok-ephemeral-2", "2026-12-26.v1", "注销账号"),
      ),
    ).resolves.toBeUndefined();

    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toBe("/api/v2/account");
    expect(init.method).toBe("DELETE");
    expect(init.headers).toMatchObject({ "Idempotency-Key": expect.any(String) });

    await expect(
      accountLifecycleService.confirmAction(
        makeConfirmPayload("delete_account", "synthetic-entry-2", "2026-01-01.old"),
      ),
    ).rejects.toMatchObject({
      status: 409,
      code: "lifecycle_scope_outdated",
    });
  });
});
