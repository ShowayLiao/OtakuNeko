"use client";

import { App, Button, theme } from "antd";
import { ChevronDown } from "lucide-react";
import { NekoMascot } from "@/components/brand";
import type { ReactNode } from "react";
import { useCallback, useState } from "react";

import {
  AdvancedSettingsDisclosure,
  SettingsKeyValue,
} from "@/features/Settings/components/SettingsPrimitives";
import { collectionSyncService } from "@/services/v2/collectionSync";
import { ApiError, newIdempotencyKey } from "@/services/v2/http";
import {
  COLLECTION_SYNC_SECTIONS,
  type CollectionSyncDifferenceItem,
  type CollectionSyncPlanItem,
  type CollectionSyncPlanSummary,
  type CollectionSyncResult,
  type CollectionSyncSection,
} from "@/services/v2/types";

const FIELD_LABELS: Record<string, string> = {
  __library_item__: "新增收藏记录",
  __mapping__: "远程作品身份映射",
  __remote_presence__: "远程收藏是否仍存在",
  status: "收藏状态",
  rating: "个人评分",
  notes: "个人点评",
  episode_progress: "剧集进度",
  volume_progress: "卷进度",
  custom_title: "自定义标题",
};

const MANUAL_REASON_LABELS: Record<string, string> = {
  mapping_unresolved: "远程作品身份未映射到本地",
  import_choice_unavailable: "无法自动导入",
  remote_entry_missing: "远程收藏已不存在",
  snapshot_partial: "快照不完整",
  unsupported_remote_field: "远程字段不受支持",
};

const SECTION_LABELS: Record<CollectionSyncSection, string> = {
  importable: "可导入",
  differences: "已有收藏差异",
  manual: "需人工处理",
};

function fieldLabel(field: string): string {
  return FIELD_LABELS[field] ?? field;
}

function manualReasonLabel(reason: string): string {
  return MANUAL_REASON_LABELS[reason] ?? reason;
}

function errorMessage(error: unknown): string {
  if (error instanceof ApiError) {
    switch (error.code) {
      case "stale_preview":
        return "同步计划生成后本地数据已变化，请重新发起同步。";
      case "plan_changed":
        return "同步计划内容已变化（摘要与提交时不一致），请重新发起同步。";
      case "conflict":
        return "本地数据与同步计划冲突，请刷新后重新发起同步。";
      case "provider_unauthorized":
        return "Bangumi 授权已失效，请重新连接账户后重试。";
      case "secure_transport_required":
        return "此操作需要 HTTPS 或本机回环连接；当前服务连接不满足安全要求。";
      case "provider_rate_limited":
        return "Bangumi 暂时限制了请求，请稍后再试。";
      case "not_found":
        return "没有找到对应的同步计划或收据；请重新发起同步，或稍后再查收据。";
      case "invalid_request_key":
        return "请求键无效，请重新发起同步。";
      case "authentication_required":
        return "登录状态已失效，请重新登录后再试。";
      case "nothing_to_import":
        return "当前计划没有可导入的条目。";
      default:
        return `请求失败：${error.code}。`;
    }
  }
  return "请求结果未确认。请先查询收据，确认后再决定是否重试。";
}

type Tone = "neutral" | "success" | "warning" | "error";

function toneColor(
  token: ReturnType<typeof theme.useToken>["token"],
  tone: Tone,
): string {
  if (tone === "success") return token.colorSuccess;
  if (tone === "warning") return token.colorWarning;
  if (tone === "error") return token.colorError;
  return token.colorTextSecondary;
}

/** 轻量状态标签：浅中性底 + 语义色文字，不使用重边框。 */
function StatusChip({
  children,
  tone = "neutral",
}: {
  children: ReactNode;
  tone?: Tone;
}) {
  const { token } = theme.useToken();
  return (
    <span
      className="inline-flex items-center rounded-md px-1.5 py-0.5 text-xs leading-5"
      style={{ background: "var(--surface-hover)", color: toneColor(token, tone) }}
    >
      {children}
    </span>
  );
}

/** 摘要计数：保持与卡片同一浅色标签风格。 */
function CountChip({ label, value, tone = "neutral" }: {
  label: string;
  value: number;
  tone?: Tone;
}) {
  return (
    <StatusChip tone={tone}>
      {label} {value}
    </StatusChip>
  );
}

/** 字段取值：标量直接展示，对象或数组收进「技术细节」折叠。 */
function DisplayValue({ value }: { value: unknown }) {
  if (value === undefined) {
    return (
      <p className="m-0 mt-1 text-[13px] leading-5" style={{ color: "var(--ds-text-secondary)" }}>
        未提供
      </p>
    );
  }
  if (
    typeof value === "string" ||
    typeof value === "number" ||
    typeof value === "boolean"
  ) {
    return (
      <p
        className="m-0 mt-1 whitespace-pre-wrap break-words text-[13px] leading-5"
        style={{ color: "var(--text-primary)" }}
      >
        {String(value)}
      </p>
    );
  }
  return (
    <details className="mt-1">
      <summary
        className="cursor-pointer select-none text-xs"
        style={{ color: "var(--ds-text-secondary)" }}
      >
        技术细节
      </summary>
      <pre
        className="m-0 mt-1.5 max-h-32 overflow-auto whitespace-pre-wrap break-words rounded-md border p-2 text-xs"
        style={{ borderColor: "var(--border-subtle)", color: "var(--text-primary)" }}
      >
        {JSON.stringify(value, null, 2) ?? String(value)}
      </pre>
    </details>
  );
}

interface SectionEntry {
  items: Array<CollectionSyncPlanItem | CollectionSyncDifferenceItem>;
  nextCursor: string | null;
  loaded: boolean;
  loading: boolean;
  error: string | null;
}

function emptySections(): Record<CollectionSyncSection, SectionEntry> {
  const entry = (): SectionEntry => ({
    items: [],
    nextCursor: null,
    loaded: false,
    loading: false,
    error: null,
  });
  return { importable: entry(), differences: entry(), manual: entry() };
}

function PlanItemList({
  items,
  section,
}: {
  items: CollectionSyncPlanItem[];
  section: "importable" | "manual";
}) {
  return (
    <ul className="m-0 flex list-none flex-col gap-0 p-0">
      {items.map((item) => (
        <li
          key={item.item_id}
          className="flex flex-col gap-1.5 border-b py-2.5 first:pt-0 last:border-b-0 last:pb-0"
          style={{ borderColor: "var(--border-subtle)" }}
        >
          <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
            <span className="break-words text-sm" style={{ color: "var(--text-primary)" }}>
              {item.title ?? "未命名作品"}
            </span>
            {item.media_id ? (
              <span
                className="break-all font-mono text-xs"
                style={{ color: "var(--ds-text-secondary)" }}
              >
                media_id: {item.media_id}
              </span>
            ) : null}
          </div>
          {section === "importable" ? (
            <div className="flex flex-wrap items-center gap-1.5">
              <StatusChip tone="success">将新增收藏</StatusChip>
              {item.fields.map((field) => (
                <StatusChip key={field}>{fieldLabel(field)}</StatusChip>
              ))}
            </div>
          ) : (
            <div className="flex flex-wrap items-center gap-1.5">
              {item.reasons.length === 0 ? (
                <StatusChip tone="warning">需人工确认</StatusChip>
              ) : (
                item.reasons.map((reason) => (
                  <StatusChip key={reason} tone="warning">
                    {manualReasonLabel(reason)}
                  </StatusChip>
                ))
              )}
            </div>
          )}
        </li>
      ))}
    </ul>
  );
}

function DifferenceList({ items }: { items: CollectionSyncDifferenceItem[] }) {
  return (
    <div className="flex flex-col">
      {items.map((item, index) => (
        <article
          key={`${item.item_id}:${item.field}:${index}`}
          className="border-b py-3 first:pt-0 last:border-b-0 last:pb-0"
          style={{ borderColor: "var(--border-subtle)" }}
        >
          <div className="mb-1.5 flex flex-wrap items-center gap-x-2 gap-y-1.5">
            <span className="break-words text-sm" style={{ color: "var(--text-primary)" }}>
              {item.title ?? "未命名作品"}
            </span>
            <StatusChip>{fieldLabel(item.field)}</StatusChip>
            <StatusChip tone="warning">{item.classification}</StatusChip>
          </div>
          <div className="grid gap-3 md:grid-cols-2">
            <div>
              <div className="text-xs" style={{ color: "var(--ds-text-secondary)" }}>
                本地值
              </div>
              <DisplayValue value={item.local_value} />
            </div>
            <div>
              <div className="text-xs" style={{ color: "var(--ds-text-secondary)" }}>
                Bangumi 值
              </div>
              <DisplayValue value={item.remote_value} />
            </div>
          </div>
        </article>
      ))}
    </div>
  );
}

interface CollectionSyncPlanState extends CollectionSyncPlanSummary {
  /** apply 的稳定请求键：同一计划内重试与查收据都复用它。 */
  applyKey: string;
}

/**
 * 已连接账户的「个人收藏同步」：发起同步 → 核对摘要 → 一次确认导入。
 * 计划由后端生成快照与摘要；明细分页按需加载，确认后一次性写入。
 * 凭据来自后端账户绑定，页面不再接收或暂存 Token。
 */
export function BangumiCollectionSync({
  bindingId,
  sourceEnabled,
}: {
  bindingId: string;
  sourceEnabled: boolean;
}) {
  const { message } = App.useApp();
  const [busy, setBusy] = useState(false);
  const [plan, setPlan] = useState<CollectionSyncPlanState | null>(null);
  const [sections, setSections] = useState(emptySections);
  const [openSections, setOpenSections] = useState<Record<CollectionSyncSection, boolean>>({
    importable: false,
    differences: false,
    manual: false,
  });
  const [result, setResult] = useState<CollectionSyncResult | null>(null);
  const [resultLoading, setResultLoading] = useState(false);
  const [applyError, setApplyError] = useState<string | null>(null);

  const resetSections = () => {
    setSections(emptySections());
    setOpenSections({ importable: false, differences: false, manual: false });
  };

  const startPlan = useCallback(async () => {
    setBusy(true);
    setPlan(null);
    setResult(null);
    setApplyError(null);
    resetSections();
    try {
      const created = await collectionSyncService.createPlan(bindingId, {
        // 每次新点击都生成新的请求键；计划创建不是可重试的写入。
        idempotencyKey: newIdempotencyKey(),
      });
      setPlan({ ...created, applyKey: newIdempotencyKey() });
    } catch (error) {
      message.error(errorMessage(error));
    } finally {
      setBusy(false);
    }
  }, [bindingId, message]);

  const loadSection = useCallback(
    async (section: CollectionSyncSection, cursor: string | null = null) => {
      if (!plan) return;
      setSections((current) => ({
        ...current,
        [section]: { ...current[section], loading: true, error: null },
      }));
      try {
        const page = await collectionSyncService.getPlanSection(
          plan.preview_id,
          section,
          cursor ? { cursor } : {},
        );
        setSections((current) => {
          const previous = current[section];
          return {
            ...current,
            [section]: {
              items: cursor ? [...previous.items, ...page.items] : page.items,
              nextCursor: page.next_cursor,
              loaded: true,
              loading: false,
              error: null,
            },
          };
        });
      } catch (error) {
        const text = errorMessage(error);
        setSections((current) => ({
          ...current,
          [section]: { ...current[section], loading: false, error: text },
        }));
        message.error(text);
      }
    },
    [message, plan],
  );

  const toggleSection = (section: CollectionSyncSection) => {
    const opening = !openSections[section];
    setOpenSections((current) => ({ ...current, [section]: opening }));
    const entry = sections[section];
    if (opening && !entry.loaded && !entry.loading) {
      void loadSection(section);
    }
  };

  const applyPlan = useCallback(async () => {
    if (!plan) return;
    setBusy(true);
    setApplyError(null);
    try {
      const applied = await collectionSyncService.applyPlan(plan.preview_id, plan.plan_digest, {
        idempotencyKey: plan.applyKey,
      });
      setResult(applied);
      if (applied.imported_items > 0) {
        window.dispatchEvent(new Event("guide:collected"));
      }
      if (applied.status === "partial") {
        message.warning("导入已执行，但部分条目未成功；请查看结果或查询收据。");
      } else {
        message.success("收藏已导入。");
      }
    } catch (error) {
      // 写入结果未知：用同一个请求键查一次收据，拿到就不再让用户盲目重试。
      try {
        setResult(await collectionSyncService.getPlanResult(plan.preview_id, plan.applyKey));
      } catch {
        const text = errorMessage(error);
        setApplyError(text);
        message.error(text);
      }
    } finally {
      setBusy(false);
    }
  }, [message, plan]);

  const refreshResult = useCallback(async () => {
    if (!plan) return;
    setResultLoading(true);
    try {
      setResult(await collectionSyncService.getPlanResult(plan.preview_id, plan.applyKey));
    } catch (error) {
      message.error(errorMessage(error));
    } finally {
      setResultLoading(false);
    }
  }, [message, plan]);

  const sectionCounts: Record<CollectionSyncSection, string> = plan
    ? {
        importable: `${plan.summary.importable_items} 条`,
        differences: `${plan.summary.existing_items} 条`,
        manual: `${plan.summary.manual_items} 条`,
      }
    : { importable: "", differences: "", manual: "" };

  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap items-center gap-2">
        <Button
          size="small"
          loading={busy}
          disabled={busy || !sourceEnabled}
          data-testid="data-source-sync-plan-start"
          onClick={() => void startPlan()}
        >
          {plan ? "重新发起同步" : "发起同步"}
        </Button>
        <span className="text-xs" style={{ color: "var(--ds-text-secondary)" }}>
          {sourceEnabled
            ? "生成同步计划 → 核对摘要 → 一次确认导入。发起同步不会修改本地收藏。"
            : "账户数据源已停用，不能发起新的远程拉取。绑定和已有收据保留。"}
        </span>
      </div>

      {busy ? (
        <div
          className="flex items-center gap-3 px-3.5 py-2.5 text-xs"
          data-testid="data-source-sync-busy-banner"
          style={{
            borderRadius: "var(--ds-radius-lg)",
            background: "var(--ds-surface-track)",
            color: "var(--ds-text-primary)",
          }}
        >
          <NekoMascot action="sync" play="loop" size={36} decorative />
          <span>正在同步 Bangumi 收藏</span>
        </div>
      ) : null}

      {plan ? (
        <div className="border-t pt-4" style={{ borderColor: "var(--border-subtle)" }}>
          <div
            className="flex flex-wrap items-center gap-x-3 gap-y-2"
            data-testid="data-source-sync-plan-summary"
          >
            <StatusChip tone={plan.completeness === "complete" ? "success" : "warning"}>
              {plan.completeness === "complete" ? "完整快照" : "部分快照"}
            </StatusChip>
            <CountChip label="可导入" value={plan.summary.importable_items} />
            <CountChip label="已有收藏" value={plan.summary.existing_items} />
            <CountChip
              label="需人工"
              value={plan.summary.manual_items}
              tone={plan.summary.manual_items > 0 ? "warning" : "neutral"}
            />
            <CountChip label="无变化字段" value={plan.summary.unchanged_fields} />
          </div>
          <p
            className="m-0 mt-2 text-xs"
            style={{
              color:
                plan.completeness === "complete"
                  ? "var(--ds-text-secondary)"
                  : "var(--ds-warning)",
            }}
          >
            {plan.completeness === "complete"
              ? "计划基于完整快照；确认后只会新增可自动处理的收藏，不修改已有收藏字段。"
              : "快照不完整，计划只覆盖已读取的数据；「需人工处理」中的条目不会自动导入。"}
          </p>

          <div className="mt-3 flex flex-wrap items-center gap-2">
            <Button
              size="small"
              type="primary"
              loading={busy}
              disabled={
                busy || result !== null || !plan || plan.summary.importable_items === 0
              }
              data-testid="data-source-sync-apply"
              onClick={() => void applyPlan()}
            >
              {applyError ? "重试导入" : "确认导入"} {plan.summary.importable_items} 条
            </Button>
            {plan.summary.importable_items === 0 ? (
              <span className="text-xs" style={{ color: "var(--ds-text-secondary)" }}>
                当前计划没有可自动导入的条目。
              </span>
            ) : null}
          </div>
          {applyError ? (
            <div
              className="mt-2 flex flex-wrap items-center gap-3 px-3.5 py-2.5"
              data-testid="data-source-sync-apply-error"
              style={{
                borderRadius: "var(--ds-radius-lg)",
                background: "var(--ds-surface-track)",
              }}
            >
              <NekoMascot action="verify" play="still" size={36} decorative />
              <p
                className="m-0 min-w-0 flex-1 text-xs"
                style={{ color: "var(--ds-error)" }}
              >
                {applyError} 重试会复用同一请求键，不会重复导入。
              </p>
              <Button
                size="small"
                loading={resultLoading}
                disabled={resultLoading}
                onClick={() => void refreshResult()}
              >
                查询收据
              </Button>
            </div>
          ) : null}

          {result ? (
            <div
              className="mt-3 flex flex-col gap-2 border-t pt-3"
              data-testid="data-source-sync-result"
              style={{ borderColor: "var(--border-subtle)" }}
            >
              <div className="flex flex-wrap items-center gap-3">
                <NekoMascot
                  action={
                    result.status === "completed"
                      ? "done"
                      : result.pending_items > 0
                        ? "verify"
                        : "error"
                  }
                  play={
                    result.status === "completed" || result.pending_items === 0
                      ? "once"
                      : "still"
                  }
                  size={36}
                  decorative
                />
                <StatusChip tone={result.status === "completed" ? "success" : "warning"}>
                  {result.status === "completed"
                    ? "导入完成"
                    : result.status === "pending"
                      ? "导入未完成"
                      : "部分完成"}
                </StatusChip>
                <span className="text-sm" style={{ color: "var(--text-primary)" }}>
                  已导入 {result.imported_items} 条 · 待处理 {result.pending_items} 条 · 跳过{" "}
                  {result.skipped_items} 条 · 失败 {result.failed_items} 条 · 共{" "}
                  {result.total_items} 条
                </span>
              </div>
              {result.status !== "completed" ? (
                <div className="flex flex-wrap items-center gap-2">
                  <span
                    className="text-xs"
                    style={{ color: "var(--ds-warning)" }}
                  >
                    {result.pending_items > 0
                      ? `有 ${result.pending_items} 条仍待处理；重新确认导入会复用同一请求键，只补写未完成的条目。`
                      : `有 ${result.failed_items} 条未导入成功；已导入的条目和本地已有收藏保持不变。`}
                  </span>
                  <Button
                    size="small"
                    loading={resultLoading}
                    disabled={resultLoading}
                    onClick={() => void refreshResult()}
                  >
                    查询收据
                  </Button>
                </div>
              ) : null}
            </div>
          ) : null}

          <div className="mt-3 flex flex-col">
            {COLLECTION_SYNC_SECTIONS.map((section) => {
              const entry = sections[section];
              return (
                <section
                  key={section}
                  className="border-t py-3"
                  style={{ borderColor: "var(--border-subtle)" }}
                >
                  <button
                    type="button"
                    aria-expanded={openSections[section]}
                    data-testid={`data-source-sync-section-${section}`}
                    className="flex w-full items-center gap-2 text-left text-sm"
                    style={{ color: "var(--text-primary)" }}
                    onClick={() => toggleSection(section)}
                  >
                    <ChevronDown
                      size={14}
                      aria-hidden="true"
                      className="shrink-0 transition-transform"
                      style={{
                        transform: openSections[section] ? "rotate(180deg)" : undefined,
                      }}
                    />
                    <span>{SECTION_LABELS[section]}</span>
                    <StatusChip>{sectionCounts[section]}</StatusChip>
                    {entry.loading ? (
                      <span className="text-xs" style={{ color: "var(--ds-text-secondary)" }}>
                        加载中…
                      </span>
                    ) : null}
                  </button>
                  {openSections[section] ? (
                    <div className="mt-2">
                      {entry.error ? (
                        <p
                          className="m-0 text-xs"
                          style={{ color: "var(--ds-error)" }}
                        >
                          {entry.error}
                        </p>
                      ) : null}
                      {entry.loaded && entry.items.length === 0 && !entry.error ? (
                        <p className="m-0 text-xs" style={{ color: "var(--ds-text-secondary)" }}>
                          没有需要展示的条目。
                        </p>
                      ) : null}
                      {section === "differences" ? (
                        <DifferenceList
                          items={entry.items as CollectionSyncDifferenceItem[]}
                        />
                      ) : (
                        <PlanItemList
                          section={section}
                          items={entry.items as CollectionSyncPlanItem[]}
                        />
                      )}
                      {entry.nextCursor ? (
                        <Button
                          size="small"
                          className="mt-2"
                          loading={entry.loading}
                          disabled={entry.loading}
                          data-testid={`data-source-sync-section-${section}-more`}
                          onClick={() => void loadSection(section, entry.nextCursor)}
                        >
                          加载更多
                        </Button>
                      ) : null}
                    </div>
                  ) : null}
                </section>
              );
            })}
          </div>

          <div className="mt-3">
            <AdvancedSettingsDisclosure title="技术细节">
              <SettingsKeyValue
                items={[
                  {
                    label: "预览 ID",
                    value: (
                      <span className="break-all font-mono text-xs">{plan.preview_id}</span>
                    ),
                  },
                  {
                    label: "计划摘要",
                    value: (
                      <span className="break-all font-mono text-xs">{plan.plan_digest}</span>
                    ),
                  },
                  {
                    label: "操作 ID",
                    value: result ? (
                      <span className="break-all font-mono text-xs">
                        {result.operation_id}
                      </span>
                    ) : (
                      "尚未执行"
                    ),
                  },
                  {
                    label: "同步策略",
                    value:
                      plan.strategy === "import_only"
                        ? "仅导入（不覆盖本地字段）"
                        : plan.strategy,
                  },
                ]}
              />
            </AdvancedSettingsDisclosure>
          </div>
        </div>
      ) : null}
    </div>
  );
}
