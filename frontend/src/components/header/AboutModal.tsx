"use client";

import { Modal } from "antd";
import { ExternalLink } from "lucide-react";

import { NekoMascot, NekoWordmark } from "@/components/brand";
import { usePrefersReducedMotion } from "@/hooks/usePrefersReducedMotion";
import {
  GITHUB_STAR_TOOLTIP,
  GitHubMark,
  OTAKUNEKO_GITHUB_URL,
} from "./GitHubStarLink";

interface AboutModalProps {
  open: boolean;
  onClose: () => void;
}

/**
 * Lightweight About dialog accessible from the user menu in the header.
 * Features the 04-Star hug-star NekoMeow mascot and a link to the repository.
 */
export function AboutModal({ open, onClose }: AboutModalProps) {
  const reducedMotion = usePrefersReducedMotion();

  return (
    <Modal
      open={open}
      onCancel={onClose}
      footer={null}
      width={380}
      title="关于 NekoMeow"
      centered
      destroyOnHidden
    >
      <div
        className="flex flex-col items-center gap-3 py-3 text-center"
        data-testid="about-modal-content"
      >
        <span className="overflow-hidden rounded-2xl">
          <NekoMascot
            action="04"
            play={reducedMotion ? "still" : "loop"}
            size={84}
            decorative
            testId="about-modal-mascot"
          />
        </span>

        <NekoWordmark height={24} play="still" label="NekoMeow" />

        <p
          className="m-0 max-w-xs text-xs leading-relaxed"
          style={{ color: "var(--ds-text-secondary)" }}
        >
          你的二次元与泛娱乐收藏助手，支持 AI 对话检索、进度管理与本周排期。
        </p>

        <a
          href={OTAKUNEKO_GITHUB_URL}
          target="_blank"
          rel="noopener noreferrer"
          title={GITHUB_STAR_TOOLTIP}
          data-testid="about-github-link"
          className="mt-1 inline-flex items-center gap-2 rounded-full border border-[var(--ds-border-subtle)] bg-[var(--ds-surface-raised)] px-4 py-2 text-xs font-medium text-[var(--ds-text-primary)] transition-colors hover:border-[var(--ds-border-default)] hover:bg-[var(--ds-surface-hover)] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--ds-border-focus)]"
        >
          <GitHubMark size={15} />
          <span>前往 GitHub 仓库</span>
          <ExternalLink size={12} aria-hidden="true" />
        </a>
      </div>
    </Modal>
  );
}
