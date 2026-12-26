import { describe, expect, it } from "vitest";

import {
  ALLOWED_COLLECTION_CATEGORIES,
  ALLOWED_SETTINGS_NAV_SECTIONS,
  createNavReturnContext,
  isRealCalendarDate,
  parseRestrictedNavIntent,
} from "./restrictedTargets";

describe("parseRestrictedNavIntent · 正例", () => {
  it("解析无参数的 settings / collection / timeline 目标", () => {
    expect(parseRestrictedNavIntent({ target: "settings" })).toEqual({
      ok: true,
      value: {
        kind: "route",
        target: "settings",
        href: "/console",
        label: "前往设置",
      },
    });
    expect(parseRestrictedNavIntent({ target: "collection" })).toEqual({
      ok: true,
      value: {
        kind: "route",
        target: "collection",
        href: "/collections",
        label: "查看我的收藏",
      },
    });
    expect(parseRestrictedNavIntent({ target: "timeline" })).toEqual({
      ok: true,
      value: {
        kind: "route",
        target: "timeline",
        href: "/Timetable",
        label: "查看时间条",
      },
    });
  });

  it("接受可选 type: 'Navigate' 与 RFC-59 §3 / RFC-67 §1.2 白名单 settings section", () => {
    expect(
      parseRestrictedNavIntent({
        type: "Navigate",
        target: "settings",
        params: { section: "models" },
      }),
    ).toEqual({
      ok: true,
      value: {
        kind: "route",
        target: "settings",
        section: "models",
        href: "/console/models",
        label: "前往模型设置",
      },
    });

    for (const section of ALLOWED_SETTINGS_NAV_SECTIONS) {
      const result = parseRestrictedNavIntent({
        target: "settings",
        params: { section },
      });
      expect(result.ok).toBe(true);
      if (result.ok && result.value.kind === "route") {
        expect(result.value.href.startsWith("/console")).toBe(true);
      }
    }

    expect(
      parseRestrictedNavIntent({
        target: "settings",
        params: { section: "data.sources.tmdb" },
      }),
    ).toMatchObject({
      ok: true,
      value: { href: "/console/settings/data-sources/tmdb.api" },
    });
  });

  it("接受所有合法收藏分类枚举", () => {
    for (const category of ALLOWED_COLLECTION_CATEGORIES) {
      const result = parseRestrictedNavIntent({
        target: "collection",
        params: { category },
      });
      expect(result.ok).toBe(true);
      if (result.ok && result.value.kind === "route") {
        if (category === "all") {
          expect(result.value.href).toBe("/collections");
        } else {
          expect(result.value.href).toBe(`/collections?category=${category}`);
        }
      }
    }
  });

  it("接受真实存在的 YYYY-MM-DD 日历日（含闰年 2 月 29 日）", () => {
    expect(
      parseRestrictedNavIntent({
        type: "Navigate",
        target: "timeline",
        params: { date: "2026-12-26" },
      }),
    ).toEqual({
      ok: true,
      value: {
        kind: "route",
        target: "timeline",
        date: "2026-12-26",
        href: "/Timetable?date=2026-12-26",
        label: "查看 2026-12-26 时间条",
      },
    });
    expect(isRealCalendarDate("2024-02-29")).toBe(true);
    expect(isRealCalendarDate("2026-02-29")).toBe(false);
    expect(isRealCalendarDate("2026-04-31")).toBe(false);
    expect(isRealCalendarDate("2026-13-01")).toBe(false);
    expect(isRealCalendarDate("2026-00-10")).toBe(false);
    expect(isRealCalendarDate("2026-12-00")).toBe(false);
  });

  it("解析无参数弹窗动作 searchWorks / addWork / addSchedule", () => {
    for (const action of ["searchWorks", "addWork", "addSchedule"] as const) {
      expect(parseRestrictedNavIntent({ target: action })).toMatchObject({
        ok: true,
        value: { kind: "modal", target: action, action },
      });
      expect(
        parseRestrictedNavIntent({ target: action, params: {} }),
      ).toMatchObject({
        ok: true,
        value: { kind: "modal", target: action, action },
      });
    }
  });
});

describe("parseRestrictedNavIntent · 反例与安全拒绝", () => {
  it("拒绝非法顶层值与未知 type", () => {
    for (const raw of [null, undefined, "settings", 123, [], true]) {
      expect(parseRestrictedNavIntent(raw)).toEqual({
        ok: false,
        code: "invalid_payload",
      });
    }
    expect(
      parseRestrictedNavIntent({ type: "OpenUrl", target: "settings" }),
    ).toEqual({ ok: false, code: "invalid_type" });
  });

  it("拒绝任意 URL、javascript:、data:、重定向和代码注入", () => {
    for (const badTarget of [
      "https://evil.example/phish",
      "http://localhost:3000/admin",
      "//evil.example",
      "javascript:alert(1)",
      "data:text/html,<script>alert(1)</script>",
      "github",
      "../settings",
      "settings?redirect=https://evil.example",
      "<script>alert(1)</script>",
    ]) {
      expect(parseRestrictedNavIntent({ target: badTarget }).ok).toBe(false);
    }
  });

  it("拒绝多余字段（URL、账号标识、重定向、自动提交、覆盖文案）", () => {
    const extraPayloads = [
      { target: "settings", url: "https://evil.example" },
      { target: "settings", href: "/admin" },
      { target: "settings", redirect: "/evil" },
      { target: "settings", account_id: "u-1" },
      { target: "settings", label: "伪造按钮" },
      { target: "settings", auto_apply: true },
      { target: "settings", submit: true },
      {
        target: "settings",
        params: { section: "models", preset: "dark" },
      },
      {
        target: "settings",
        params: { section: "models", account_id: "u-1" },
      },
      {
        target: "collection",
        params: { category: "anime", user_id: "u-2" },
      },
      {
        target: "timeline",
        params: { date: "2026-12-26", extra: "1" },
      },
      { target: "searchWorks", params: { query: "进击的巨人" } },
      { target: "addWork", params: { title: "伪造作品" } },
      { target: "addSchedule", params: { date: "2026-12-26" } },
    ];
    for (const payload of extraPayloads) {
      expect(parseRestrictedNavIntent(payload)).toEqual({
        ok: false,
        code: "extra_field",
      });
    }
  });

  it("拒绝不可用、未实现、高风险破坏性或原型链 section", () => {
    for (const section of [
      "extensions.skills",
      "data.storage",
      "account.delete",
      "account.clear_data",
      "account.profile",
      "account.legal",
      "ai.web_retrieval.key_dialog",
      "ai.models.provider",
      "__proto__",
      "constructor",
      "toString",
      "javascript:alert(1)",
      "/console/models",
    ]) {
      expect(
        parseRestrictedNavIntent({ target: "settings", params: { section } }),
      ).toEqual({ ok: false, code: "invalid_section" });
    }
  });

  it("拒绝原型污染键、非法分类与不存在的日期", () => {
    const protoTop = JSON.parse('{"target":"settings","__proto__":{"x":1}}');
    expect(parseRestrictedNavIntent(protoTop)).toEqual({
      ok: false,
      code: "extra_field",
    });
    const protoParams = JSON.parse(
      '{"target":"settings","params":{"constructor":"x"}}',
    );
    expect(parseRestrictedNavIntent(protoParams)).toEqual({
      ok: false,
      code: "extra_field",
    });
    expect(
      parseRestrictedNavIntent({
        target: "collection",
        params: { category: "hentai" },
      }),
    ).toEqual({ ok: false, code: "invalid_category" });
    for (const badDate of [
      "2026-02-29",
      "2026-13-01",
      "2026-12-26T00:00:00Z",
      " 2026-12-26 ",
      "2026/12/26",
      "1800-01-01",
      "javascript:1",
    ]) {
      expect(
        parseRestrictedNavIntent({
          target: "timeline",
          params: { date: badDate },
        }),
      ).toEqual({ ok: false, code: "invalid_date" });
    }
    expect(
      parseRestrictedNavIntent({ target: "settings", params: "models" }),
    ).toEqual({ ok: false, code: "invalid_params" });
  });
});

describe("createNavReturnContext", () => {
  it("只保留安全的会话与站内返回定位字段", () => {
    expect(
      createNavReturnContext({
        sessionId: "sess-1",
        scrollTop: 420,
        fromPath: "/?session=sess-1",
      }),
    ).toEqual({
      sessionId: "sess-1",
      scrollTop: 420,
      fromPath: "/?session=sess-1",
    });

    expect(
      createNavReturnContext({
        sessionId: "  ",
        scrollTop: -10,
        fromPath: "//evil.example",
      }),
    ).toEqual({ sessionId: null });
  });
});
