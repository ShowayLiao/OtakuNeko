import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import type { AgentSourceCitation } from "@/services/agent/client";
import MessageSources from "./MessageSources";

function citation(
  overrides: Partial<AgentSourceCitation> = {},
): AgentSourceCitation {
  return {
    schema_version: "web-source-reference-v1",
    source_id: "web-src-1",
    url: "https://example.com/guide",
    title: "官方指南",
    read: true,
    available: true,
    ...overrides,
  };
}

describe("MessageSources", () => {
  it("renders verified citations as safe plain-text links", () => {
    render(
      <MessageSources
        citations={[
          citation(),
          citation({
            source_id: "web-src-2",
            url: "https://news.example.org/story",
            title: "新闻摘要",
            read: false,
          }),
        ]}
      />,
    );

    expect(screen.getByTestId("message-sources")).toBeTruthy();
    expect(screen.getAllByTestId("message-source")).toHaveLength(2);

    const link = screen.getByRole("link", { name: "官方指南" });
    expect(link.getAttribute("href")).toBe("https://example.com/guide");
    expect(link.getAttribute("target")).toBe("_blank");
    expect(link.getAttribute("rel")).toBe("noopener noreferrer");
    expect(screen.getByText("example.com")).toBeTruthy();
    expect(screen.getByText("news.example.org")).toBeTruthy();
    expect(screen.getByText("已读正文")).toBeTruthy();
    expect(screen.getByText("仅搜索摘要")).toBeTruthy();
  });

  it("renders nothing for an empty citation list", () => {
    const { container } = render(<MessageSources citations={[]} />);
    expect(container.innerHTML).toBe("");
  });

  it("renders an unavailable citation without an anchor", () => {
    render(
      <MessageSources citations={[citation({ available: false })]} />,
    );

    expect(screen.getByText("不可用")).toBeTruthy();
    expect(screen.getByText("官方指南")).toBeTruthy();
    expect(screen.queryByRole("link")).toBeNull();
  });

  it("degrades unsafe citation URLs and sanitizes embedded credentials", () => {
    render(
      <MessageSources
        citations={[
          citation({ url: "javascript:alert(1)" }),
          citation({ source_id: "web-src-2", url: "https://user:pass@example.com/x" }),
        ]}
      />,
    );

    expect(screen.getAllByTestId("message-source")).toHaveLength(2);
    const links = screen.getAllByRole("link");
    expect(links).toHaveLength(1);
    expect(links[0].getAttribute("href")).toBe("https://example.com/x");
    expect(links[0].outerHTML).not.toContain("pass@");
    expect(screen.getAllByText("官方指南")).toHaveLength(2);
  });

  it("renders an unresolved aggregate hint even with zero valid citations", () => {
    render(<MessageSources citations={[]} unresolvedCount={3} />);

    expect(screen.getByTestId("message-sources")).toBeTruthy();
    expect(screen.queryAllByTestId("message-source")).toHaveLength(0);
    expect(screen.getByTestId("message-sources-unresolved").textContent).toContain(
      "3 条来源无法验证",
    );
    expect(screen.queryByRole("link")).toBeNull();
  });

  it("shows unresolved count next to valid citations and hides it at zero", () => {
    const { unmount } = render(
      <MessageSources citations={[citation()]} unresolvedCount={2} />,
    );
    expect(screen.getByTestId("message-sources-unresolved").textContent).toContain(
      "2 条来源无法验证",
    );
    expect(screen.getByRole("link", { name: "官方指南" })).toBeTruthy();
    unmount();

    render(
      <MessageSources
        citations={[citation()]}
        unresolvedCount={0}
      />,
    );
    expect(screen.queryByTestId("message-sources-unresolved")).toBeNull();
  });

  it("never renders remote images or leaks internal ids", () => {
    const { container } = render(
      <MessageSources
        citations={[citation({ title: "https://example.com/not-an-image.png" })]}
      />,
    );

    expect(container.querySelector("img")).toBeNull();
    expect(container.textContent).not.toContain("web-src-1");
    expect(container.textContent).not.toContain("web-source-reference-v1");
  });
});
