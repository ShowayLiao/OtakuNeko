import { afterEach, beforeEach, describe, expect, it } from "vitest";

import {
  chatDraftScope,
  clearChatDraft,
  clearChatDraftsForEpoch,
  migrateChatDraft,
  readChatDraft,
  readChatSessionId,
  rememberChatDraft,
  rememberChatSessionId,
} from "./sessionResume";

const reference = {
  id: "ref-1",
  type: "media" as const,
  target: { kind: "local" as const, media_id: "1" },
};

describe("chat session resume", () => {
  beforeEach(() => {
    window.sessionStorage.clear();
  });

  afterEach(() => {
    window.sessionStorage.clear();
  });

  it("remembers and clears the active session id", () => {
    expect(readChatSessionId()).toBeNull();

    rememberChatSessionId("session-1");
    expect(readChatSessionId()).toBe("session-1");

    rememberChatSessionId(null);
    expect(readChatSessionId()).toBeNull();
  });

  it("restores a draft only for the same identity scope", () => {
    const scope = chatDraftScope(1);

    rememberChatDraft(scope, { text: "未发送的草稿", references: [reference] });
    expect(readChatDraft(scope)).toEqual({
      text: "未发送的草稿",
      references: [reference],
    });
    expect(readChatDraft(chatDraftScope(2))).toEqual({
      text: "",
      references: [],
    });
  });

  it("isolates drafts between Sessions of the same identity", () => {
    const sessionA = chatDraftScope(1, "session-a");
    const sessionB = chatDraftScope(1, "session-b");

    rememberChatDraft(sessionA, { text: "A 的草稿", references: [reference] });
    rememberChatDraft(sessionB, { text: "B 的草稿", references: [] });

    expect(readChatDraft(sessionA).text).toBe("A 的草稿");
    expect(readChatDraft(sessionB).text).toBe("B 的草稿");
  });

  it("migrates the temporary new-session draft into the confirmed Session", () => {
    const temporary = chatDraftScope(4);
    const confirmed = chatDraftScope(4, "session-created");

    rememberChatDraft(temporary, { text: "新会话草稿", references: [reference] });
    migrateChatDraft(temporary, confirmed);

    expect(readChatDraft(confirmed)).toEqual({
      text: "新会话草稿",
      references: [reference],
    });
    expect(readChatDraft(temporary).text).toBe("");
  });

  it("drops the stored draft when the composer is emptied", () => {
    const scope = chatDraftScope(3);

    rememberChatDraft(scope, { text: "临时内容", references: [reference] });
    rememberChatDraft(scope, { text: "", references: [] });

    expect(readChatDraft(scope)).toEqual({ text: "", references: [] });
    expect(window.sessionStorage.getItem("otakuneko:chat:draft")).toBeNull();
  });

  it("clears every draft of the previous identity epoch", () => {
    const oldSession = chatDraftScope(5, "session-a");
    const oldTemporary = chatDraftScope(5);
    const current = chatDraftScope(6, "session-a");

    rememberChatDraft(oldSession, { text: "旧身份", references: [] });
    rememberChatDraft(oldTemporary, { text: "旧临时", references: [] });
    rememberChatDraft(current, { text: "新身份", references: [] });

    clearChatDraftsForEpoch(5);

    expect(readChatDraft(oldSession).text).toBe("");
    expect(readChatDraft(oldTemporary).text).toBe("");
    expect(readChatDraft(current).text).toBe("新身份");
  });

  it("clears a single draft scope", () => {
    const scope = chatDraftScope(7, "session-a");
    rememberChatDraft(scope, { text: "待清理", references: [] });

    clearChatDraft(scope);

    expect(readChatDraft(scope).text).toBe("");
  });

  it("reads the legacy plain-text draft once for the matching scope", () => {
    const scope = chatDraftScope(8);
    window.sessionStorage.setItem(
      "otakuneko:chat:draft",
      JSON.stringify({ scope, text: "旧版纯文本草稿" }),
    );

    expect(readChatDraft(scope)).toEqual({
      text: "旧版纯文本草稿",
      references: [],
    });
    // 旧键在新版写入后失效，避免回退到过时草稿。
    rememberChatDraft(scope, { text: "新草稿", references: [] });
    expect(window.sessionStorage.getItem("otakuneko:chat:draft")).toBeNull();
  });

  it("ignores corrupt stored drafts instead of failing", () => {
    window.sessionStorage.setItem(
      `otakuneko:chat:draft:${chatDraftScope(1)}`,
      "not-json",
    );

    expect(readChatDraft(chatDraftScope(1))).toEqual({
      text: "",
      references: [],
    });
  });
});
