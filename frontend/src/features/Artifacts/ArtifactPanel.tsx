"use client";

import { useEffect, useLayoutEffect, useRef, useState } from "react";
import {
  Check,
  CodeXml,
  Copy,
  Eye,
  FileCode2,
  Maximize2,
  Minimize2,
  RotateCw,
  Square,
  X,
} from "lucide-react";
import type { Work } from "./useArtifactSidebar";
import styles from "./Artifact.module.css";

function Preview({ work, dark: initialDark }: { work: Work; dark: boolean }) {
  const [dark] = useState(initialDark);
  const host = useRef<HTMLDivElement>(null);
  const [status, setStatus] = useState("正在启动…");
  const [warning, setWarning] = useState("");
  const [failure, setFailure] = useState("");

  useEffect(() => {
    const frame = document.createElement("iframe");
    frame.title = "隔离预览 · " + work.title;
    frame.sandbox.add("allow-scripts");
    frame.referrerPolicy = "no-referrer";
    const channel = new MessageChannel();
    const timeout = window.setTimeout(
      () => fail("预览启动超时，请重试。"),
      12000,
    );
    function dispose() {
      clearTimeout(timeout);
      channel.port1.onmessage = null;
      channel.port1.close();
      frame.onload = null;
      frame.remove();
    }
    function fail(message: string) {
      dispose();
      setFailure(message);
    }
    channel.port1.onmessage = ({ data }) => {
      if (typeof data?.text !== "string" || data.text.length > 450) return;
      if (data.kind === "ready") {
        clearTimeout(timeout);
        setStatus(data.text === "静态预览" ? "静态预览" : "交互运行中");
      }
      if (data.kind === "error") fail(data.text || "无法启动作品");
      if (data.kind === "warn") setWarning(data.text);
    };
    frame.onload = () => {
      frame.onload = null;
      // An opaque origin requires '*'. Only this newly created window receives
      // the one-shot port. No account, session or host APIs cross the boundary.
      frame.contentWindow?.postMessage(
        { source: work.source, mode: work.mode, dark },
        "*",
        [channel.port2],
      );
    };
    frame.src = "/artifact-frame.html";
    host.current!.append(frame);
    return dispose;
  }, [work.source, work.mode, work.title, dark]);

  return (
    <>
      <div ref={host} className={styles.frame}>
        {failure && (
          <div className={styles.failure} role="alert">
            <strong>作品运行已停止</strong>
            <span>{failure}</span>
          </div>
        )}
      </div>
      <div role="status" className={styles.status}>
        {!failure && <span className={styles.indicator} />}
        {failure ? "运行异常" : status}
        {warning && !failure && (
          <span className={styles.warning}>{warning}</span>
        )}
      </div>
    </>
  );
}

export default function ArtifactPanel({
  work,
  dark,
  onClose,
}: {
  work: Work;
  dark: boolean;
  onClose: () => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [expanded, setExpanded] = useState(false);
  const [source, setSource] = useState(false);
  const [stopped, setStopped] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const [copyState, setCopyState] = useState("");

  useLayoutEffect(() => {
    const element = dialog.current!;
    const compact = window.matchMedia("(max-width: 1120px)");
    const sync = () => {
      element.close();
      if (compact.matches || expanded) element.showModal();
      else element.show();
    };
    sync();
    compact.addEventListener("change", sync);
    return () => {
      compact.removeEventListener("change", sync);
      element.close();
    };
  }, [expanded]);

  useEffect(() => {
    if (!copyState) return;
    const timer = window.setTimeout(() => setCopyState(""), 2200);
    return () => clearTimeout(timer);
  }, [copyState]);

  async function copy() {
    try {
      await navigator.clipboard.writeText(work.source);
      setCopyState("已复制源码");
    } catch {
      setSource(true);
      setCopyState("请手动复制");
    }
  }
  const expandLabel = expanded ? "收起作品" : "展开作品";
  return (
    <dialog
      ref={dialog}
      className={styles.panel}
      aria-label={"作品 · " + work.title}
      onCancel={(event) => {
        event.preventDefault();
        onClose();
      }}
      onKeyDown={(event) => {
        if (event.key === "Escape") {
          event.preventDefault();
          onClose();
        }
      }}
    >
      <header className={styles.header}>
        <FileCode2 size={18} className={styles.mark} />
        <h2 title={work.title}>{work.title}</h2>
        <button
          type="button"
          className={styles.expand}
          onClick={() => setExpanded(!expanded)}
          aria-label={expandLabel}
          title={expandLabel}
        >
          {expanded ? <Minimize2 /> : <Maximize2 />}
        </button>
        <button
          type="button"
          onClick={onClose}
          aria-label="关闭作品"
          title="关闭作品"
        >
          <X />
        </button>
      </header>
      <div className={styles.toolbar}>
        <div className={styles.tabs} role="group" aria-label="作品视图">
          <button
            type="button"
            aria-pressed={!source}
            onClick={() => setSource(false)}
          >
            <Eye />
            预览
          </button>
          <button
            type="button"
            aria-pressed={source}
            onClick={() => setSource(true)}
          >
            <CodeXml />
            源码
          </button>
        </div>
        <span className={styles.notice} role="status">
          {copyState}
        </span>
        <button
          type="button"
          onClick={copy}
          aria-label="复制源码"
          title="复制源码"
        >
          {copyState === "已复制源码" ? <Check /> : <Copy />}
        </button>
        {!stopped && (
          <button
            type="button"
            onClick={() => setStopped(true)}
            aria-label="停止运行"
            title="停止运行"
          >
            <Square />
          </button>
        )}
        <button
          type="button"
          onClick={() => {
            setAttempt((n) => n + 1);
            setStopped(false);
            setSource(false);
          }}
          aria-label="重新运行"
          title="重新运行"
        >
          <RotateCw />
        </button>
      </div>
      <div className={styles.stage} hidden={source}>
        {stopped ? (
          <div className={styles.failure}>作品已停止</div>
        ) : (
          <Preview key={attempt} work={work} dark={dark} />
        )}
      </div>
      {source && (
        <pre className={styles.source} tabIndex={0}>
          <code>{work.source}</code>
        </pre>
      )}
    </dialog>
  );
}
