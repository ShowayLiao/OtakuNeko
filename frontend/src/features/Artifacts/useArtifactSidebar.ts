import { useCallback, useState } from "react";
import type { RunView } from "@/components/chat/chatDisplayTypes";
import type { Message } from "@/stores/useChatStore";
import { readHtmlArtifact } from "@/services/agent/htmlArtifact";

export type Work = NonNullable<ReturnType<typeof readHtmlArtifact>>;

export function workForMessage(message: Message, run?: RunView) {
  const row = message.artifactEntry;
  if (
    !row ||
    message.role !== "assistant" ||
    !message.runId ||
    message.entryId !== row.entry_id ||
    message.sourceVersion !== row.source_version ||
    message.content !== row.content
  )
    return null;
  const status =
    run?.runId === message.runId
      ? run.terminalStatus
      : message.activityTerminalStatus;
  if (!status) return null;
  return readHtmlArtifact(row, { run_id: message.runId, status });
}

// Only a new locally accepted Run may open automatically. Restore/replay just
// makes its card available. Keep only identity here, never a second source cache.
type Selection = {
  sessionId: string;
  selected?: Pick<Work, "entryId" | "revision">;
  watching?: string;
};

export function useArtifactSidebar(
  messages: Message[],
  sessionId: string | null,
  run: RunView | undefined,
  enabled: boolean,
) {
  const [selection, setSelection] = useState<Selection | null>(null);
  if (selection && (!enabled || selection.sessionId !== sessionId))
    setSelection(null);

  let work: Work | null = null;
  if (enabled && selection && selection.sessionId === sessionId) {
    const { watching, selected } = selection;
    const next =
      watching && messages.find((m) => m.runId === watching && m.artifactEntry);
    if (next) work = workForMessage(next, run);
    if (!work && selected) {
      const pinned = messages.find(
        (m) =>
          m.entryId === selected.entryId &&
          m.sourceVersion === selected.revision,
      );
      if (pinned) work = workForMessage(pinned, run);
    }
  }

  const open = useCallback(
    (message: Message) => {
      if (!sessionId || !message.entryId || !message.sourceVersion) return;
      setSelection({
        sessionId,
        selected: { entryId: message.entryId, revision: message.sourceVersion },
      });
    },
    [sessionId],
  );
  const close = useCallback(() => setSelection(null), []);
  function watch(owner: string, runId: string) {
    setSelection((current) =>
      current !== selection
        ? current
        : {
            sessionId: owner,
            watching: runId,
            selected:
              work && owner === sessionId
                ? { entryId: work.entryId, revision: work.revision }
                : undefined,
          },
    );
  }
  return { work, open, close, watch };
}
