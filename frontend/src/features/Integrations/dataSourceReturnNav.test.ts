import { describe, expect, it } from "vitest";

import {
  MCP_DEPENDENCIES_ANCHOR,
  buildDataSourceConfigHref,
  buildMcpReturnPath,
  resolveSafeDataSourceReturnTarget,
} from "./dataSourceReturnNav";

describe("dataSourceReturnNav allowlist & return location helpers", () => {
  it("builds and resolves safe MCP server return locations with section and anchor", () => {
    const returnPath = buildMcpReturnPath("otakuneko-bangumi", {
      sectionId: "settings",
      anchor: true,
    });
    expect(returnPath).toBe(
      `/console/integrations/mcp/server/otakuneko-bangumi?section=settings#${MCP_DEPENDENCIES_ANCHOR}`,
    );

    const href = buildDataSourceConfigHref(
      "/console/settings/data-sources/bangumi.account",
      returnPath,
    );
    expect(href).toBe(
      `/console/settings/data-sources/bangumi.account?from=${encodeURIComponent(returnPath!)}`,
    );

    const resolved = resolveSafeDataSourceReturnTarget(returnPath);
    expect(resolved).toEqual({
      href: returnPath,
      label: "返回 Bangumi MCP",
    });

    const tmdbResolved = resolveSafeDataSourceReturnTarget(
      `/console/integrations/mcp/server/otakuneko-tmdb#${MCP_DEPENDENCIES_ANCHOR}`,
    );
    expect(tmdbResolved).toEqual({
      href: `/console/integrations/mcp/server/otakuneko-tmdb#${MCP_DEPENDENCIES_ANCHOR}`,
      label: "返回 TMDB MCP",
    });

    const tmdbPersonalHref = buildDataSourceConfigHref(
      "/console/settings/data-sources/tmdb.personal",
      tmdbResolved!.href,
    );
    expect(tmdbPersonalHref).toBe(
      `/console/settings/data-sources/tmdb.personal?from=${encodeURIComponent(tmdbResolved!.href)}`,
    );
  });

  it("allows registered static settings routes as safe return targets", () => {
    expect(resolveSafeDataSourceReturnTarget("/console/integrations")).toEqual({
      href: "/console/integrations",
      label: "返回插件与 MCP",
    });
    expect(
      resolveSafeDataSourceReturnTarget("/console/settings/data-sources"),
    ).toEqual({
      href: "/console/settings/data-sources",
      label: "返回数据源",
    });
  });

  it.each([
    ["empty string", ""],
    ["external https URL", "https://evil.example/phish"],
    ["external http URL", "http://evil.example/console/integrations"],
    ["protocol-relative URL", "//evil.example/console/integrations"],
    ["javascript scheme", "javascript:alert(1)"],
    ["data scheme", "data:text/html,<script>alert(1)</script>"],
    ["backslash escape", "/console\\integrations"],
    ["path traversal", "/console/integrations/mcp/server/../../admin"],
    ["encoded traversal", "/console/integrations/mcp/server/%2e%2e/admin"],
    ["unregistered internal route", "/console/unknown-page"],
    ["api route", "/api/v2/settings"],
    ["unexpected query key on MCP route", "/console/integrations/mcp/server/otakuneko-tmdb?redirect=https://evil.com"],
    ["query on non-MCP route", "/console/integrations?section=tools"],
    ["unknown hash anchor", "/console/integrations/mcp/server/otakuneko-tmdb#evil-hash"],
    ["newline injection", "/console/integrations\r\nLocation: https://evil.com"],
  ])("rejects unsafe or unregistered return target: %s", (_label, candidate) => {
    expect(resolveSafeDataSourceReturnTarget(candidate)).toBeNull();
  });

  it("drops unsafe return targets when building data-source hrefs and rejects invalid detail paths", () => {
    expect(
      buildDataSourceConfigHref(
        "/console/settings/data-sources/tmdb.api",
        "https://evil.example",
      ),
    ).toBe("/console/settings/data-sources/tmdb.api");

    expect(
      buildDataSourceConfigHref("https://evil.example/data-sources/tmdb.api", "/console/integrations"),
    ).toBeNull();

    expect(
      buildDataSourceConfigHref("/console/settings/data-sources/..", "/console/integrations"),
    ).toBeNull();
  });
});
