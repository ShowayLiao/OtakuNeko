import { useState } from "react";
import { ChevronRight, CodeXml, FileCode2, LoaderCircle } from "lucide-react";
import type { Message } from "@/stores/useChatStore";
import type { RunView } from "@/components/chat/chatDisplayTypes";
import RichParts from "@/components/rich/RichParts";
import { workForMessage } from "./useArtifactSidebar";
import styles from "./Artifact.module.css";

// Presentation only: never construct an executable document from deltas.
const marker = /^(?:\x60{3,}|~{3,})\s*otaku-artifact/m;
export function hasArtifact(message: Message) {
  return Boolean(
    message.artifactEntry ||
      (message.artifactPending && marker.test(message.content)),
  );
}

export default function ArtifactAnswer({
  message,
  run,
  streaming,
  onOpen,
}: {
  message: Message;
  run?: RunView;
  streaming: boolean;
  onOpen?: (message: Message) => void | Promise<void>;
}) {
  const [verifying, setVerifying] = useState(false);
  const lines = message.content.split("\n");
  const meta = message.artifactEntry?.html_artifact;
  const work = workForMessage(message, run);
  const terminal = run ? run.terminalStatus : message.activityTerminalStatus;
  const prose = (text: string, part: string) =>
    text.trim() && (
      <RichParts
        messageId={message.id + "-" + part}
        revisionId={message.sourceVersion ?? null}
        content={text}
        enabled={false}
        streaming={false}
        interactive={false}
      />
    );
  if (!meta && streaming && !terminal) {
    return (
      <>
        {prose(message.content.split(marker, 1)[0], "lead")}
        <div className={styles.pending} role="status">
          <LoaderCircle size={17} className="motion-safe:animate-spin" />
          正在生成作品…
        </div>
      </>
    );
  }
  if (meta?.status !== "ready" || !work) {
    const checking = meta?.status === "ready" && !terminal;
    if (checking && !run && !streaming && onOpen) {
      return (
        <>
          {prose(lines.slice(0, meta.first_line - 2).join("\n"), "lead")}
          <button
            type="button"
            className={styles.card}
            disabled={verifying}
            onClick={async () => {
              setVerifying(true);
              try {
                await onOpen(message);
              } finally {
                setVerifying(false);
              }
            }}
          >
            <FileCode2 size={20} className={styles.mark} />
            <span className={styles.caption}>
              <strong>{meta.title}</strong>
            </span>
            <span className={styles.open}>
              {verifying ? "确认中…" : "确认并打开"}
            </span>
          </button>
          {prose(lines.slice(meta.last_line + 1).join("\n"), "tail")}
        </>
      );
    }
    return (
      <details className={styles.fallback}>
        <summary>
          {checking && onOpen ? "正在确认作品状态" : "未运行作品"} ·
          查看原始回答
        </summary>
        <pre>{message.content}</pre>
      </details>
    );
  }
  return (
    <>
      {prose(lines.slice(0, meta.first_line - 2).join("\n"), "lead")}
      {onOpen ? (
        <button
          type="button"
          className={styles.card}
          onClick={() => onOpen(message)}
          aria-label={"打开作品 " + work.title}
        >
          <span className={styles.fileIcon}>
            <FileCode2 size={22} />
          </span>
          <span className={styles.caption}>
            <strong>{work.title}</strong>
            <span>HTML 作品</span>
          </span>
          <span className={styles.open}>
            打开
            <ChevronRight size={15} />
          </span>
        </button>
      ) : (
        <details className={styles.fallback}>
          <summary>
            <CodeXml size={15} /> {work.title} · 查看源码
          </summary>
          <pre>{work.source}</pre>
        </details>
      )}
      {prose(lines.slice(meta.last_line + 1).join("\n"), "tail")}
    </>
  );
}
