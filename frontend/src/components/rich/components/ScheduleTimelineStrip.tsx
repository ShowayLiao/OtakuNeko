"use client";

// #59 item 10 — Embedded read-only schedule timeline strip.
//
// Strictly read-only (no drag/edit/delete). Provenance is explicitly typed and
// fail-closed: `committed`（「已添加」）is ONLY rendered when the caller also
// supplies `serverVerified={true}` from a server-verified tool/action result.
// Untrusted or unverified claims downgrade to `plan_preview`（「计划预览」）.

import { Calendar, Clock } from "lucide-react";

import { isValidRichDate } from "../validate";
import { cx } from "./mediaUtils";

export type ScheduleProvenance = "plan_preview" | "queried" | "committed";
export type ScheduleItemStatus = "confirmed" | "unconfirmed" | "failed";

export interface ScheduleStripItem {
  id?: string;
  /** Local calendar day YYYY-MM-DD (validated before linking). */
  date?: string;
  /** Display time slot e.g. "20:00" or "20:00–20:24". */
  timeSlot?: string;
  title: string;
  episode?: string;
  durationMinutes?: number;
  /** Optional per-item status for partial-success server results. */
  status?: ScheduleItemStatus;
  /** Optional secondary note. */
  note?: string;
}

export interface ScheduleStripDay {
  date: string;
  label?: string;
  items: ScheduleStripItem[];
}

export interface ScheduleTimelineStripProps {
  title?: string;
  days: ScheduleStripDay[];
  /** Declared provenance; `committed` requires `serverVerified={true}`. */
  provenance: ScheduleProvenance;
  /** Must be explicitly true from server-verified state to show 「已添加」. */
  serverVerified?: boolean;
  /** Query timestamp label shown when provenance is `queried`. */
  queriedAt?: string;
  /** Override link text for the safe `/Timetable` anchor. */
  timetableLinkLabel?: string;
  /** When false, hides the `/Timetable` jump link. */
  showTimetableLink?: boolean;
  className?: string;
}

/** Validates a local calendar YYYY-MM-DD date string for `/Timetable` links. */
export function validateTimetableDate(raw: string | undefined | null): string | null {
  if (typeof raw !== "string") return null;
  const trimmed = raw.trim();
  if (!isValidRichDate(trimmed)) return null;
  return trimmed;
}

/** Builds a safe internal `/Timetable` href, omitting invalid dates. */
export function buildTimetableHref(date?: string | null): string {
  const valid = validateTimetableDate(date);
  return valid ? `/Timetable?date=${encodeURIComponent(valid)}` : "/Timetable";
}

/**
 * Resolves displayed provenance fail-closed:
 * untrusted callers cannot claim `committed` without `serverVerified === true`.
 */
export function resolveScheduleProvenance(
  provenance: ScheduleProvenance,
  serverVerified?: boolean,
): ScheduleProvenance {
  if (provenance === "committed" && serverVerified !== true) {
    return "plan_preview";
  }
  return provenance;
}

export function scheduleProvenanceLabel(provenance: ScheduleProvenance): string {
  switch (provenance) {
    case "committed":
      return "已添加";
    case "queried":
      return "查询时的安排";
    case "plan_preview":
    default:
      return "计划预览";
  }
}

function itemStatusLabel(status: ScheduleItemStatus | undefined): string | null {
  switch (status) {
    case "confirmed":
      return "已确认";
    case "unconfirmed":
      return "未确认";
    case "failed":
      return "失败";
    default:
      return null;
  }
}

function formatDuration(minutes: number | undefined): string | null {
  if (typeof minutes !== "number" || !Number.isFinite(minutes) || minutes <= 0) {
    return null;
  }
  const rounded = Math.round(minutes);
  if (rounded >= 60) {
    const h = Math.floor(rounded / 60);
    const m = rounded % 60;
    return m > 0 ? `${h}小时${m}分` : `${h}小时`;
  }
  return `${rounded}分钟`;
}

export function ScheduleTimelineStrip({
  title,
  days,
  provenance,
  serverVerified = false,
  queriedAt,
  timetableLinkLabel = "查看时间条",
  showTimetableLink = true,
  className,
}: ScheduleTimelineStripProps) {
  const resolvedProvenance = resolveScheduleProvenance(provenance, serverVerified);
  const badgeText = scheduleProvenanceLabel(resolvedProvenance);
  const firstValidDate =
    days.map((d) => validateTimetableDate(d.date)).find((d): d is string => d !== null) ?? null;
  const href = buildTimetableHref(firstValidDate);

  const hasItems = days.some((d) => d.items.length > 0);

  return (
    <section
      className={cx("rich-schedule-strip", className)}
      data-testid="rich-schedule-strip"
      data-provenance={resolvedProvenance}
      data-readonly="true"
      aria-label={title ?? "只读日程时间条"}
    >
      <header className="rich-schedule-strip__header">
        <div className="rich-schedule-strip__heading">
          {title && <h3 className="rich-schedule-strip__title">{title}</h3>}
          <span
            className={cx(
              "rich-schedule-strip__badge",
              `rich-schedule-strip__badge--${resolvedProvenance}`,
            )}
            data-testid="rich-schedule-provenance"
          >
            {badgeText}
          </span>
          {resolvedProvenance === "queried" && queriedAt && (
            <span className="rich-schedule-strip__queried-at">查询时间：{queriedAt}</span>
          )}
        </div>
        {showTimetableLink && (
          <a
            className="rich-schedule-strip__link"
            href={href}
            data-testid="rich-schedule-timetable-link"
          >
            <Calendar size={14} aria-hidden="true" />
            <span>{timetableLinkLabel}</span>
          </a>
        )}
      </header>

      {!hasItems ? (
        <p className="rich-schedule-strip__empty" role="status">
          当前区间暂无安排记录
        </p>
      ) : (
        <div className="rich-schedule-strip__days">
          {days.map((day, dayIndex) => {
            const validDate = validateTimetableDate(day.date);
            const dayLabel = day.label ?? validDate ?? day.date;
            if (day.items.length === 0) return null;
            return (
              <div
                className="rich-schedule-strip__day"
                key={`${day.date}-${dayIndex}`}
                data-date={validDate ?? undefined}
              >
                <div className="rich-schedule-strip__day-head">
                  <span className="rich-schedule-strip__day-label">{dayLabel}</span>
                  {validDate && day.label && (
                    <time className="rich-schedule-strip__day-date" dateTime={validDate}>
                      {validDate}
                    </time>
                  )}
                </div>
                <ol className="rich-schedule-strip__list">
                  {day.items.map((item, itemIndex) => {
                    const duration = formatDuration(item.durationMinutes);
                    const effectiveStatus =
                      item.status === "confirmed" && !serverVerified
                        ? "unconfirmed"
                        : item.status;
                    const statusText = itemStatusLabel(effectiveStatus);
                    return (
                      <li
                        className="rich-schedule-strip__row"
                        key={item.id ?? `${day.date}-${item.title}-${itemIndex}`}
                        data-status={effectiveStatus}
                      >
                        <span className="rich-schedule-strip__slot">
                          <Clock size={12} aria-hidden="true" />
                          <span>{item.timeSlot ?? "时间未定"}</span>
                        </span>
                        <div className="rich-schedule-strip__main">
                          <span className="rich-schedule-strip__item-title">{item.title}</span>
                          {(item.episode || duration) && (
                            <span className="rich-schedule-strip__meta">
                              {[item.episode, duration].filter(Boolean).join(" · ")}
                            </span>
                          )}
                          {item.note && (
                            <span className="rich-schedule-strip__note">{item.note}</span>
                          )}
                        </div>
                        {statusText && (
                          <span
                            className={cx(
                              "rich-schedule-strip__status",
                              `rich-schedule-strip__status--${effectiveStatus}`,
                            )}
                          >
                            {statusText}
                          </span>
                        )}
                      </li>
                    );
                  })}
                </ol>
              </div>
            );
          })}
        </div>
      )}
    </section>
  );
}
