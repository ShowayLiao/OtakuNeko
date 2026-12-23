"use client";

import { useState } from "react";
import { Check, ChevronDown, ChevronUp, ExternalLink, Film, Globe, KeyRound, Library } from "lucide-react";
import styles from "./Onboarding.module.css";

export const TMDB_API_SETTINGS_URL = "https://www.themoviedb.org/settings/api";
export const BANGUMI_ACCESS_TOKEN_URL = "https://next.bgm.tv/demo/access-token";

export interface TmdbSetupTutorialProps {
  /** 是否默认展开（在插件配置页未配置时建议展开，在抽屉里可默认折叠）。 */
  defaultExpanded?: boolean;
  configured?: boolean;
}

/**
 * TMDB API Read Access Token 3 步图文教程：
 * - 同时服务于 Onboarding Dock（让用户知道有这个能力且能随时看教程）
 *   以及 PersonalTmdb 配置卡（用户在填写令牌时直接对照操作）。
 */
export function TmdbSetupTutorial({
  defaultExpanded = false,
  configured = false,
}: TmdbSetupTutorialProps) {
  const [expanded, setExpanded] = useState(defaultExpanded);

  return (
    <div className={styles.tutorialBox} data-testid="tmdb-setup-tutorial">
      <div className={styles.tutorialHeader}>
        <span className={styles.tutorialTitle}>
          <Film size={14} aria-hidden="true" />
          如何获取 TMDB Read Access Token（约 2 分钟）
        </span>
        <button
          type="button"
          className={styles.exampleChip}
          aria-expanded={expanded}
          onClick={() => setExpanded((prev) => !prev)}
        >
          {expanded ? "收起教程" : configured ? "查看说明" : "展开 3 步教程"}
          {expanded ? (
            <ChevronUp size={12} className="ml-1" aria-hidden="true" />
          ) : (
            <ChevronDown size={12} className="ml-1" aria-hidden="true" />
          )}
        </button>
      </div>

      {expanded && (
        <ol className={styles.tutorialSteps}>
          <li>
            <strong>注册并登录 TMDB</strong>：前往{" "}
            <a
              href={TMDB_API_SETTINGS_URL}
              target="_blank"
              rel="noopener noreferrer"
              className={styles.tutorialLink}
            >
              themoviedb.org/settings/api
              <ExternalLink size={12} aria-hidden="true" />
            </a>
            （若尚未开通 API，点击「Create / Request an API Key」选择个人用途 Developer 即可）。
          </li>
          <li>
            <strong>复制「API Read Access Token」</strong>：注意不是短小的{" "}
            <code>API Key (v3)</code>，而是较长的 Bearer Token（通常以{" "}
            <code>eyJ…</code> 开头）。
          </li>
          <li>
            <strong>粘贴到下方输入框并保存</strong>：该令牌仅归属于你当前账号、加密存储，
            不会展示给其他用户；保存后即可在「添加作品」切换 TMDB 搜索电影和剧集。
          </li>
        </ol>
      )}
    </div>
  );
}

/**
 * Bangumi 账户配置 3 步教程：
 * - 面向普通用户讲清 OAuth 与个人 Access Token 两条路径（无开发者环境变量负担）；
 * - 明确「先预览再合并、不回写 Bangumi、不影响当前登录」。
 */
export function BangumiSetupTutorial({
  defaultExpanded = false,
  connected = false,
  oauthAvailable = false,
}: {
  defaultExpanded?: boolean;
  connected?: boolean;
  oauthAvailable?: boolean;
}) {
  const [expanded, setExpanded] = useState(defaultExpanded);

  return (
    <div className={styles.tutorialBox} data-testid="bangumi-setup-tutorial">
      <div className={styles.tutorialHeader}>
        <span className={styles.tutorialTitle}>
          <Library size={14} aria-hidden="true" />
          如何连接 Bangumi 账户（约 1 分钟）
        </span>
        <button
          type="button"
          className={styles.exampleChip}
          aria-expanded={expanded}
          onClick={() => setExpanded((prev) => !prev)}
        >
          {expanded ? "收起教程" : connected ? "查看说明" : "展开 3 步教程"}
          {expanded ? (
            <ChevronUp size={12} className="ml-1" aria-hidden="true" />
          ) : (
            <ChevronDown size={12} className="ml-1" aria-hidden="true" />
          )}
        </button>
      </div>

      {expanded && (
        <ol className={styles.tutorialSteps}>
          <li>
            <strong>选择连接方式</strong>：
            {oauthAvailable
              ? "当前环境已开启 OAuth，推荐直接点击「连接 Bangumi 账户」网页授权；也可切换「Access Token」。"
              : "若当前环境未开启 OAuth，请直接切换到「Access Token」标签，无需管理员配置应用。"}
          </li>
          <li>
            <strong>获取个人 Access Token</strong>：登录{" "}
            <a
              href={BANGUMI_ACCESS_TOKEN_URL}
              target="_blank"
              rel="noopener noreferrer"
              className={styles.tutorialLink}
            >
              next.bgm.tv/demo/access-token
              <ExternalLink size={12} aria-hidden="true" />
            </a>{" "}
            生成令牌并复制，粘贴到下方输入框点击「验证并连接」。
          </li>
          <li>
            <strong>手动预览并合并收藏</strong>：连接成功后，在下方「个人收藏同步」中先拉取预览、
            确认条目再合并进来。全程不会向 Bangumi 回写，也不会改变你当前的 OtakuNeko 登录状态。
          </li>
        </ol>
      )}
    </div>
  );
}

/** 轻量能力提示行：用于 Dock 进阶扩展区展示其它可选能力。 */
export function OptionalExtensionRow({
  icon,
  title,
  description,
  badge,
  actionLabel,
  onAction,
}: {
  icon: "bangumi" | "tmdb" | "web" | "memory";
  title: string;
  description: string;
  badge?: string;
  actionLabel: string;
  onAction: () => void;
}) {
  const Icon =
    icon === "bangumi" ? Library : icon === "tmdb" ? Film : icon === "web" ? Globe : KeyRound;
  const done = badge === "已配置" || badge === "已连接";

  return (
    <button type="button" className={styles.dockItem} onClick={onAction}>
      <span
        className={`${styles.stepIndex} ${done ? styles.stepIndexDone : ""}`}
        aria-hidden="true"
      >
        {done ? <Check size={12} /> : <Icon size={12} />}
      </span>
      <span className={styles.dockItemBody}>
        <span className={styles.dockItemTitle}>
          <span>{title}</span>
          {badge && (
            <span className={`${styles.statusBadge} ${done ? styles.statusBadgeDone : ""}`}>
              {badge}
            </span>
          )}
        </span>
        <span className={`${styles.dockItemDesc} block`}>{description}</span>
      </span>
      <span className={styles.roadmapAction}>{actionLabel}</span>
    </button>
  );
}
