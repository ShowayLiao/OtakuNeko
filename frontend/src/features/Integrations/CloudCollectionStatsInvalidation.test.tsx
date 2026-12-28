import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("next/navigation", () => ({
  usePathname: () => "/",
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), back: vi.fn() }),
}));

vi.mock("@lobehub/ui", async () => {
  const React = await import("react");
  const h = React.createElement;
  const Button = ({
    children,
    icon,
    onClick,
    disabled,
  }: {
    children?: ReactNode;
    disabled?: boolean;
    icon?: ReactNode;
    onClick?: () => void;
  }) => h("button", { disabled, onClick, type: "button" }, icon ?? null, children ?? null);
  const Flexbox = ({ children }: { children?: ReactNode }) => h("div", null, children);
  const Popover = ({
    children,
    content,
    open,
  }: {
    children?: ReactNode;
    content?: ReactNode;
    open?: boolean;
  }) => h("div", null, children, open ? content : null);
  return {
    Avatar: () => null,
    Button,
    Flexbox,
    Popover,
    Tag: ({ children }: { children?: ReactNode }) => h("span", null, children),
    toast: { error: vi.fn(), success: vi.fn() },
  };
});

vi.mock("@/components/Modal/LoginModal", () => ({ default: () => null }));
vi.mock("@/components/Modal/ImportModal", () => ({ default: () => null }));
vi.mock("@/services/v2/auth", () => ({
  authService: {
    bootstrap: vi.fn(),
    me: vi.fn(),
    logout: vi.fn(),
  },
}));

import User from "@/components/header/User";
import { dashboardService } from "@/services/dashboard";
import { collectionSyncService } from "@/services/v2/collectionSync";
import type { CollectionSyncPlanSummary, CollectionSyncResult } from "@/services/v2/types";
import { useAuthStore } from "@/stores/useAuthStore";

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function syncResult(overrides: Partial<CollectionSyncResult> = {}): CollectionSyncResult {
  return {
    operation_id: "synthetic-operation",
    preview_id: "preview-1",
    status: "completed",
    imported_items: 0,
    skipped_items: 0,
    failed_items: 0,
    pending_items: 0,
    total_items: 5,
    ...overrides,
  };
}

const planSummary: CollectionSyncPlanSummary = {
  preview_id: "preview-1",
  snapshot_id: "snapshot-1",
  plan_digest: "synthetic-plan-digest",
  strategy: "import_only",
  completeness: "complete",
  summary: {
    importable_items: 5,
    manual_items: 0,
    unchanged_fields: 0,
    existing_items: 0,
  },
};

const state = {
  stats: { total: 10, anime: 10 },
  statsCalls: [] as number[],
  apply: async (): Promise<Response> => jsonResponse(syncResult()),
  result: async (): Promise<Response> => jsonResponse(syncResult()),
};

const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
  const url = String(input);
  const method = init?.method ?? "GET";
  if (url === "/api/v2/library/stats") {
    state.statsCalls.push(state.stats.total);
    return jsonResponse({
      total: state.stats.total,
      by_media_type: { anime: state.stats.anime },
    });
  }
  if (method === "POST" && url.endsWith("/collection-sync/plans")) {
    return jsonResponse(planSummary);
  }
  if (method === "POST" && url.endsWith("/apply")) {
    return state.apply();
  }
  if (method === "GET" && url.includes("/collection-sync/plans/") && url.includes("/result")) {
    return state.result();
  }
  if (method === "GET" && url.startsWith("/api/v2/collection-sync/plans/")) {
    return jsonResponse({ items: [], next_cursor: null });
  }
  throw new Error(`unexpected synthetic request: ${method} ${url}`);
});

function authenticatedUser(name: string, id: string) {
  return { user_id: id, tenant_id: `tenant-${id}`, display_name: name, status: "active" as const };
}

function openMenu(name: string) {
  const trigger = screen.getByRole("button", { name: new RegExp(`${name}.*账户与设置`) });
  fireEvent.click(trigger);
  return trigger;
}

beforeEach(() => {
  vi.clearAllMocks();
  state.stats = { total: 10, anime: 10 };
  state.statsCalls = [];
  state.apply = async () => jsonResponse(syncResult());
  state.result = async () => jsonResponse(syncResult());
  vi.stubGlobal("fetch", fetchMock);
  useAuthStore.setState({
    status: "authenticated",
    user: authenticatedUser("Tester", "user-a"),
    identityMode: "server_multi_user",
    bootstrap: null,
    error: null,
    identityEpoch: 1,
  });
  dashboardService.invalidateStats();
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("collection statistics invalidation from confirmed sync results", () => {
  it("refreshes an already opened avatar menu from 10 to 15 after a confirmed 5-item import", async () => {
    render(<User />);
    await screen.findByText("Tester");
    const trigger = openMenu("Tester");
    expect(await screen.findByText("10")).toBeTruthy();
    expect(state.statsCalls).toEqual([10]);
    fireEvent.click(trigger);

    // The server commits five new titles; the next response is the confirmed receipt.
    state.stats = { total: 15, anime: 15 };
    state.apply = async () => jsonResponse(syncResult({ imported_items: 5, status: "completed" }));
    await act(async () => {
      const result = await collectionSyncService.applyPlan("preview-1", "synthetic-plan-digest", {
        idempotencyKey: "synthetic-apply-key",
      });
      expect(result.imported_items).toBe(5);
    });
    // Closed menu is not fetched eagerly; the cached aggregate was only invalidated.
    expect(state.statsCalls).toEqual([10]);

    fireEvent.click(trigger);
    expect(await screen.findByText("15")).toBeTruthy();
    expect(state.statsCalls).toEqual([10, 15]);
  });

  it("invalidates on the recovered receipt when the apply response is interrupted", async () => {
    render(<User />);
    await screen.findByText("Tester");
    const trigger = openMenu("Tester");
    expect(await screen.findByText("10")).toBeTruthy();
    fireEvent.click(trigger);
    const versionBefore = dashboardService.version();

    state.apply = async () => {
      // The backend committed the import, but the network response was lost.
      state.stats = { total: 15, anime: 15 };
      throw new TypeError("synthetic interrupted response");
    };
    state.result = async () => jsonResponse(syncResult({ imported_items: 5, status: "completed" }));
    await act(async () => {
      await expect(
        collectionSyncService.applyPlan("preview-1", "synthetic-plan-digest", {
          idempotencyKey: "synthetic-apply-key",
        }),
      ).rejects.toThrow("synthetic interrupted response");
    });
    expect(dashboardService.version()).toBe(versionBefore);
    expect(state.statsCalls).toEqual([10]);

    await act(async () => {
      const recovered = await collectionSyncService.getPlanResult("preview-1", "synthetic-apply-key");
      expect(recovered.imported_items).toBe(5);
      expect(recovered.status).toBe("completed");
    });
    expect(dashboardService.version()).toBe(versionBefore + 1);
    fireEvent.click(trigger);
    expect(await screen.findByText("15")).toBeTruthy();
    expect(state.statsCalls).toEqual([10, 15]);
  });

  it("does not invalidate for preview, cancellation/failure, or pending receipts without imports", async () => {
    render(<User />);
    await screen.findByText("Tester");
    const trigger = openMenu("Tester");
    expect(await screen.findByText("10")).toBeTruthy();
    fireEvent.click(trigger);
    const versionBefore = dashboardService.version();

    await act(async () => {
      await collectionSyncService.createPlan("binding-1", { idempotencyKey: "plan-key" });
      await collectionSyncService.getPlanSection("preview-1", "importable");
    });
    expect(dashboardService.version()).toBe(versionBefore);

    state.apply = async () => jsonResponse(syncResult({ status: "pending", pending_items: 5 }));
    await act(async () => {
      await collectionSyncService.applyPlan("preview-1", "synthetic-plan-digest", {
        idempotencyKey: "apply-key",
      });
    });
    expect(dashboardService.version()).toBe(versionBefore);

    state.result = async () =>
      jsonResponse(syncResult({ status: "failed", failed_items: 5, pending_items: 0 }));
    await act(async () => {
      await collectionSyncService.getPlanResult("preview-1", "apply-key");
    });
    expect(dashboardService.version()).toBe(versionBefore);

    state.apply = async () => {
      throw new TypeError("synthetic transport failure");
    };
    await act(async () => {
      await expect(
        collectionSyncService.applyPlan("preview-1", "synthetic-plan-digest", {
          idempotencyKey: "apply-key-2",
        }),
      ).rejects.toThrow("synthetic transport failure");
    });
    expect(dashboardService.version()).toBe(versionBefore);
    expect(state.statsCalls).toEqual([10]);

    openMenu("Tester");
    expect(await screen.findByText("10")).toBeTruthy();
    expect(screen.queryByText("15")).toBeNull();
  });

  it("keeps the new account's count when an old account's sync result arrives late", async () => {
    render(<User />);
    await screen.findByText("Tester");
    const trigger = openMenu("Tester");
    expect(await screen.findByText("10")).toBeTruthy();
    fireEvent.click(trigger);

    let finishOldApply: ((response: Response) => void) | undefined;
    state.apply = () =>
      new Promise<Response>((resolve) => {
        finishOldApply = resolve;
      });
    let oldRequest: Promise<CollectionSyncResult> | undefined;
    await act(async () => {
      oldRequest = collectionSyncService.applyPlan("preview-old-account", "digest", {
        idempotencyKey: "old-account-key",
      });
      await Promise.resolve();
    });

    // Account B now owns the UI. Its aggregate is 7, never account A's 15.
    state.stats = { total: 7, anime: 7 };
    act(() => {
      useAuthStore.setState({
        status: "authenticated",
        user: authenticatedUser("Second", "user-b"),
        identityEpoch: 2,
      });
    });
    await screen.findByText("Second");
    const secondTrigger = openMenu("Second");
    expect(await screen.findByText("7")).toBeTruthy();
    const callsBeforeLateResult = state.statsCalls.length;

    await act(async () => {
      finishOldApply?.(jsonResponse(syncResult({ imported_items: 5, status: "completed" })));
      await expect(oldRequest).resolves.toMatchObject({ imported_items: 5 });
    });
    // The invalidation makes the mounted menu re-read the *current* account's
    // aggregate; the old response carries no count that could overwrite it.
    await waitFor(() => expect(state.statsCalls.length).toBeGreaterThan(callsBeforeLateResult));
    expect(state.statsCalls.every((value) => value === 10 || value === 7)).toBe(true);
    expect(screen.getByText("7")).toBeTruthy();
    expect(screen.queryByText("15")).toBeNull();
    expect(await dashboardService.getStats()).toMatchObject({ total: 7, anime: 7 });
    fireEvent.click(secondTrigger);
  });
});
