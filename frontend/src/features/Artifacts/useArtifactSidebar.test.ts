import { act, renderHook } from "@testing-library/react";
import { expect, it } from "vitest";
import type { Message } from "@/stores/useChatStore";
import { HTML_ARTIFACT } from "@/services/agent/htmlArtifact";
import { useArtifactSidebar, workForMessage } from "./useArtifactSidebar";

const fence = "\x60".repeat(4);
const content = fence + "otaku-artifact-v1 kit 测试\n<b>1</b>\n" + fence;
const message: Message = {
  id: "entry",
  role: "assistant",
  content,
  runId: "run",
  createdAt: null,
  entryId: "entry",
  sourceVersion: "v1",
  activityTerminalStatus: "succeeded",
  artifactEntry: {
    entry_id: "entry",
    run_id: "run",
    role: "assistant",
    content,
    source_version: "v1",
    turn_id: "t",
    attempt_no: 1,
    genui: { spec_version: 2 },
    html_artifact: {
      ...HTML_ARTIFACT,
      status: "ready",
      mode: "kit",
      title: "测试",
      first_line: 2,
      last_line: 2,
    },
  },
};

it("does not execute a draft, stale row, user text or an unsuccessful attempt", () => {
  expect(workForMessage(message)?.source).toBe("<b>1</b>");
  for (const patch of [
    { role: "user" },
    { artifactEntry: undefined },
    { entryId: "e2" },
    { sourceVersion: "v2" },
    { content: "new" },
    { runId: "run2" },
    { activityTerminalStatus: null },
    { activityTerminalStatus: "failed" },
    { activityTerminalStatus: "cancelled" },
    { activityTerminalStatus: "timeout" },
  ]) {
    expect(workForMessage({ ...message, ...patch } as Message)).toBeNull();
  }
});

it("only opens on local acceptance or a click and closes on scope change", () => {
  const { result, rerender } = renderHook(
    ({ session, enabled }) =>
      useArtifactSidebar([message], session, undefined, enabled),
    { initialProps: { session: "s", enabled: true } },
  );
  expect(result.current.work).toBeNull();
  act(() => result.current.watch("s", "run"));
  expect(result.current.work?.entryId).toBe("entry");
  act(() => result.current.close());
  rerender({ session: "s", enabled: true });
  expect(result.current.work).toBeNull();
  act(() => result.current.open(message));
  expect(result.current.work?.title).toBe("测试");
  rerender({ session: "other", enabled: true });
  expect(result.current.work).toBeNull();
  rerender({ session: "s", enabled: true });
  expect(result.current.work).toBeNull();
  act(() => result.current.open(message));
  rerender({ session: "s", enabled: false });
  expect(result.current.work).toBeNull();
});

it("ignores late acceptance after closing or reselecting", () => {
  const { result } = renderHook(() =>
    useArtifactSidebar([message], "s", undefined, true),
  );
  act(() => result.current.open(message));
  const pending = result.current.watch;
  act(() => result.current.close());
  act(() => pending("s", "next"));
  expect(result.current.work).toBeNull();
  const retry = result.current.watch;
  act(() => result.current.open(message));
  act(() => retry("s", "next"));
  expect(result.current.work?.entryId).toBe("entry");
});
