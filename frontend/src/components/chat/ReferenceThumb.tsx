"use client";

import { useState } from "react";
import { FileText, Film, Image as ImageIcon, Quote } from "lucide-react";
import type { AgentReferenceItem } from "@/services/agent/client";
import styles from "./Composer.module.css";

type ReferenceType = AgentReferenceItem["type"];

interface ReferenceThumbProps {
  type: ReferenceType;
  /** 真实作品封面；仅媒体引用且有可用封面时展示图片。 */
  coverUrl?: string | null;
  variant?: "chip" | "detail";
}

const ICON_SIZE = { chip: 13, detail: 16 } as const;

function TypeIcon({ type, size }: { type: ReferenceType; size: number }) {
  if (type === "media") return <Film size={size} />;
  if (type === "quote") return <Quote size={size} />;
  if (type === "image") return <ImageIcon size={size} />;
  return <FileText size={size} />;
}

/**
 * 引用缩略图：作品优先使用真实封面，缺失或加载失败才降级为类型图标。
 * 记忆最后一次加载失败的 URL，换封面地址后仍会重试。
 */
export default function ReferenceThumb({
  type,
  coverUrl,
  variant = "chip",
}: ReferenceThumbProps) {
  const [failedUrl, setFailedUrl] = useState<string | null>(null);
  const showImage = type === "media" && Boolean(coverUrl) && failedUrl !== coverUrl;

  return (
    <span
      className={`${styles.referenceThumb} ${
        variant === "chip"
          ? styles.referenceThumbChip
          : styles.referenceThumbDetail
      }`}
      aria-hidden="true"
    >
      {showImage ? (
        // eslint-disable-next-line @next/next/no-img-element
        <img
          className={styles.referenceThumbImage}
          src={coverUrl ?? undefined}
          alt=""
          loading="lazy"
          referrerPolicy="no-referrer"
          onError={() => setFailedUrl(coverUrl ?? null)}
        />
      ) : (
        <TypeIcon type={type} size={ICON_SIZE[variant]} />
      )}
    </span>
  );
}
