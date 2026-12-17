const WEEKDAY_NAMES = ['周一', '周二', '周三', '周四', '周五', '周六', '周日'] as const;

export interface WeekDay {
  /** 0 = 周一，6 = 周日 */
  index: number;
  weekday: string;
  shortDate: string;
  /** YYYY-MM-DD，用于把计划定位到具体日期 */
  dateKey: string;
}

export function startOfMondayWeek(base: Date): Date {
  const date = new Date(base.getFullYear(), base.getMonth(), base.getDate());
  const offset = (date.getDay() + 6) % 7;
  date.setDate(date.getDate() - offset);
  return date;
}

export function addDays(base: Date, days: number): Date {
  const date = new Date(base);
  date.setDate(date.getDate() + days);
  return date;
}

export function formatMonthDay(date: Date): string {
  return `${date.getMonth() + 1}/${date.getDate()}`;
}

export function formatChineseDate(date: Date): string {
  return `${date.getMonth() + 1}月${date.getDate()}日`;
}

export function toDateKey(date: Date): string {
  const month = String(date.getMonth() + 1).padStart(2, '0');
  const day = String(date.getDate()).padStart(2, '0');
  return `${date.getFullYear()}-${month}-${day}`;
}

export function buildWeekDays(weekStart: Date, count: number): WeekDay[] {
  return Array.from({ length: count }, (_, index) => {
    const date = addDays(weekStart, index);
    return {
      index,
      weekday: WEEKDAY_NAMES[index],
      shortDate: formatMonthDay(date),
      dateKey: toDateKey(date),
    };
  });
}

export function formatWeekRange(weekStart: Date, dayCount: number): string {
  return `${formatChineseDate(weekStart)} — ${formatChineseDate(addDays(weekStart, dayCount - 1))}`;
}
