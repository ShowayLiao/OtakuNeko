import type {
  MediaDisplayModel,
  MediaProgressInfo,
} from "@/services/media/displayModel";
import type { ProgressRecord } from "@/services/v2/types";

/** Day precision for collected/updated timestamps (`2026.11.28`). */
export function formatDay(value: string | null | undefined): string | null {
  if (!value) return null;
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return null;
  const month = String(date.getMonth() + 1).padStart(2, "0");
  const day = String(date.getDate()).padStart(2, "0");
  return `${date.getFullYear()}.${month}.${day}`;
}

/** Provider release dates are shown at the precision the source supplied. */
export function formatReleaseDate(value: string | null): string | null {
  if (!value) return null;
  const day = /^(\d{4})-(\d{2})-(\d{2})/.exec(value);
  if (day) return `${day[1]}.${day[2]}.${day[3]}`;
  const month = /^(\d{4})-(\d{2})$/.exec(value);
  if (month) return `${month[1]}.${month[2]}`;
  const year = /^(\d{4})$/.exec(value);
  if (year) return year[1];
  const text = value.trim();
  return text.length > 0 ? text : null;
}

export function progressInfoOfRecord(
  record: ProgressRecord | null,
): MediaProgressInfo | null {
  if (!record) return null;
  if (record.kind === "episodic") {
    return {
      current: record.payload.watched_count,
      total: record.payload.total_units,
      unit: record.unit_kind,
    };
  }
  if (record.kind === "reading") {
    return {
      current: record.payload.position,
      total: record.payload.total,
      unit: record.payload.unit,
    };
  }
  return { current: record.payload.completed ? 1 : 0, total: 1, unit: "" };
}

export interface MediaFact {
  label: string;
  value: string;
}

/** Low-frequency provider metadata shown on the「详细资料」tab. */
export function buildMediaFacts(model: MediaDisplayModel | null): MediaFact[] {
  const facts: MediaFact[] = [];
  if (!model) return facts;
  const releaseDate = formatReleaseDate(model.metadata.releaseDate);
  if (releaseDate) facts.push({ label: "发行日期", value: releaseDate });
  if (model.metadata.platforms.length > 0) {
    facts.push({
      label: "平台",
      value: model.metadata.platforms.join(" / "),
    });
  }
  if (model.metadata.runtimeMinutes !== null) {
    facts.push({
      label: "单集时长",
      value: `${model.metadata.runtimeMinutes} 分钟`,
    });
  }
  if (model.metadata.rank !== null) {
    facts.push({ label: "Bangumi 排名", value: `#${model.metadata.rank}` });
  }
  return facts;
}
