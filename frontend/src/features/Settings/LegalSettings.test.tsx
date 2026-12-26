import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({
  legal: vi.fn(),
}));

vi.mock("@/services/v2/auth", () => ({
  authService: {
    legal: mocks.legal,
  },
}));

import { LegalSettings } from "./LegalSettings";

beforeEach(() => {
  mocks.legal.mockReset();
});

afterEach(() => {
  cleanup();
});

describe("LegalSettings", () => {
  it("从服务端读取协议版本与已启用的对话保留天数并支持重读弹窗", async () => {
    mocks.legal.mockResolvedValueOnce({
      mode: "server_multi_user",
      required: true,
      terms_version: "2026-12-01",
      privacy_version: "2026-12-02",
      operator_name: "Neko Team",
      contact_email: "hello@example.com",
      conversation_retention: { status: "enabled", days: 45 },
    });

    render(<LegalSettings />);

    expect(await screen.findByText("2026-12-01")).toBeTruthy();
    expect(screen.getByTestId("legal-privacy-version").textContent).toBe("2026-12-02");
    expect(screen.getByTestId("legal-operator-name").textContent).toBe("Neko Team");
    expect(screen.getByTestId("legal-contact-email").textContent).toBe("hello@example.com");
    expect(screen.getByTestId("legal-retention-status").textContent).toContain("已启用");
    expect(screen.getByTestId("legal-retention-status").textContent).toContain("45 天");

    fireEvent.click(screen.getByTestId("legal-open-privacy"));
    expect(await screen.findByRole("dialog")).toBeTruthy();
    expect(screen.getByText("NekoMeow 隐私政策")).toBeTruthy();
  });

  it("保留策略关闭时如实显示未启用", async () => {
    mocks.legal.mockResolvedValueOnce({
      mode: "server_multi_user",
      required: true,
      terms_version: "v1",
      privacy_version: "v1",
      operator_name: null,
      contact_email: null,
      conversation_retention: { status: "disabled", days: 0 },
    });

    render(<LegalSettings />);

    await waitFor(() =>
      expect(screen.getByTestId("legal-retention-status").textContent).toContain("未启用"),
    );
    expect(screen.getByTestId("legal-retention-status").textContent).not.toContain("30 天");
    expect(screen.getByTestId("legal-retention-status").textContent).not.toContain("14 天");
  });

  it("读取失败时显示不可用提示并支持重试恢复", async () => {
    mocks.legal
      .mockRejectedValueOnce(new Error("network"))
      .mockResolvedValueOnce({
        mode: "server_multi_user",
        required: true,
        terms_version: "v2",
        privacy_version: "v2",
        operator_name: "Owner",
        contact_email: "owner@example.com",
        conversation_retention: { status: "enabled", days: 7 },
      });

    render(<LegalSettings />);

    expect(await screen.findByTestId("legal-fetch-error")).toBeTruthy();
    expect(screen.getByTestId("legal-retention-status").textContent).toContain("不可用");

    fireEvent.click(screen.getByRole("button", { name: /重\s*试/ }));
    await waitFor(() =>
      expect(screen.getByTestId("legal-terms-version").textContent).toBe("v2"),
    );
    expect(screen.getByTestId("legal-retention-status").textContent).toContain("7 天");
  });
});
