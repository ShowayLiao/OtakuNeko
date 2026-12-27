import { request } from "./http";
import type { IdempotencyOptions } from "./http";
import type {
  AccountClearDataInput,
  AccountClearDataResult,
  AccountConfirmActionInput,
  AccountConfirmActionResult,
  AccountDeleteInput,
  AccountLifecycleSummary,
} from "./types";

/**
 * Cloud-only account lifecycle client (`clear_data` and `delete_account`).
 *
 * Security invariants:
 * - Uses HttpOnly same-origin session cookie only (no `Authorization` header).
 * - Never reads or writes passwords or confirmation tokens to Web Storage.
 * - Confirmation tokens stay strictly in ephemeral React state until consumed,
 *   expired, rejected, or closed.
 */
export const accountLifecycleService = {
  /** Authoritative preview scope shared by the UI and execution endpoints. */
  summary(signal?: AbortSignal): Promise<AccountLifecycleSummary> {
    return request<AccountLifecycleSummary>("/account/lifecycle-summary", {
      method: "GET",
      signal,
    });
  },

  /** Re-verify current password and obtain a short-lived, single-use token. */
  confirmAction(
    input: AccountConfirmActionInput,
    options: IdempotencyOptions = {},
  ): Promise<AccountConfirmActionResult> {
    return request<AccountConfirmActionResult>("/account/confirm-action", {
      method: "POST",
      body: input,
      ...options,
    });
  },

  /** Erase personal data while keeping the account identity and active session. */
  clearData(
    input: AccountClearDataInput,
    options: IdempotencyOptions = {},
  ): Promise<AccountClearDataResult> {
    return request<AccountClearDataResult>("/account/clear-data", {
      method: "POST",
      body: input,
      ...options,
    });
  },

  /** Permanently delete the Cloud account and revoke every session (204). */
  deleteAccount(
    input: AccountDeleteInput,
    options: IdempotencyOptions = {},
  ): Promise<void> {
    return request<void>("/account", {
      method: "DELETE",
      body: input,
      ...options,
    });
  },
};
