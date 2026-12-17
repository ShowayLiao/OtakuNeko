"use client";

import { Button } from "antd";
import { Languages } from "lucide-react";
import { useEffect, useRef, useState } from "react";

import { ExpandableText } from "@/components/media/ExpandableText";
import {
  mediaAssistClient,
  type MediaTranslationOutput,
} from "@/services/agent/assist";
import { mediaAssistErrorMessage } from "./assistError";

interface TranslationSnapshot {
  mediaId: string;
  source: string;
  translation: MediaTranslationOutput;
}

/**
 * Heuristic for "the description is already Chinese, so translating it would
 * be a no-op": count Han, kana and Latin letters and require a clear Han
 * majority with no Japanese kana. Kana keep Japanese originals translatable,
 * while mostly-Chinese descriptions hide the action.
 */
export function looksLikeChineseText(text: string): boolean {
  let han = 0;
  let kana = 0;
  let latin = 0;
  for (const char of text) {
    const code = char.codePointAt(0) ?? 0;
    if ((code >= 0x4e00 && code <= 0x9fff) || (code >= 0x3400 && code <= 0x4dbf)) {
      han += 1;
    } else if (code >= 0x3040 && code <= 0x30ff) {
      kana += 1;
    } else if (
      (code >= 0x41 && code <= 0x5a) ||
      (code >= 0x61 && code <= 0x7a)
    ) {
      latin += 1;
    }
  }
  const letters = han + kana + latin;
  if (letters === 0) return true;
  return kana === 0 && han / letters >= 0.6;
}

/**
 * 作品简介的「翻译为中文」：一次 Infer 调用（media.description.translate），
 * 译文与原文在同一位置切换，不弹窗、不进聊天。译文按 media id + 原文缓存，
 * 仅在一次详情弹窗会话内有效；切换显隐不会重复调用模型。
 */
export function MediaDescriptionTranslation({
  mediaId,
  text,
}: {
  mediaId: string;
  text: string;
}) {
  const [snapshot, setSnapshot] = useState<TranslationSnapshot | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [view, setView] = useState<"original" | "translation">("original");
  const controllerRef = useRef<AbortController | null>(null);

  const needsTranslation = !looksLikeChineseText(text);
  const current =
    snapshot && snapshot.mediaId === mediaId && snapshot.source === text
      ? snapshot
      : null;

  // Leaving the modal must not leave a provider call running.
  useEffect(() => () => controllerRef.current?.abort(), []);

  // Another work (or another description) invalidates the in-flight call and
  // the cached translation; a late response is dropped by the abort signal.
  useEffect(() => {
    controllerRef.current?.abort();
    setSnapshot(null);
    setLoading(false);
    setError(null);
    setView("original");
  }, [mediaId, text]);

  const translate = async () => {
    if (loading) return;
    controllerRef.current?.abort();
    const controller = new AbortController();
    controllerRef.current = controller;
    setLoading(true);
    setError(null);
    try {
      const inference = await mediaAssistClient.inferMediaTranslation(mediaId, {
        signal: controller.signal,
      });
      if (controller.signal.aborted) return;
      setSnapshot({ mediaId, source: text, translation: inference.output });
      setView("translation");
    } catch (error) {
      if (
        controller.signal.aborted ||
        (error instanceof DOMException && error.name === "AbortError")
      ) {
        return;
      }
      setError(mediaAssistErrorMessage(error));
    } finally {
      if (!controller.signal.aborted) setLoading(false);
    }
  };

  const showingTranslation = current !== null && view === "translation";

  return (
    <div className="media-detail__description">
      {showingTranslation ? (
        <ExpandableText text={current.translation.translation} lines={5} />
      ) : (
        <ExpandableText text={text} lines={5} />
      )}
      {showingTranslation && current.translation.truncated ? (
        <p className="media-detail__hint">
          译文为节选，原文过长时只翻译了前一部分。
        </p>
      ) : null}
      {needsTranslation ? (
        <div className="media-detail__description-actions">
          {current ? (
            <button
              type="button"
              className="media-detail__text-toggle"
              aria-pressed={showingTranslation}
              onClick={() => setView(showingTranslation ? "original" : "translation")}
            >
              {showingTranslation ? "显示原文" : "显示译文"}
            </button>
          ) : (
            <Button
              type="text"
              size="small"
              icon={<Languages size={13} aria-hidden="true" />}
              loading={loading}
              onClick={() => void translate()}
            >
              翻译为中文
            </Button>
          )}
          {error ? (
            <span className="media-detail__assist-error" role="alert">
              {error}
              <button
                type="button"
                className="media-detail__link"
                onClick={() => void translate()}
              >
                重试
              </button>
            </span>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}
