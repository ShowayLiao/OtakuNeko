'use client';

import { useDraggable, useDroppable } from '@dnd-kit/core';
import { Popconfirm } from 'antd';
import { Clock, Plus, Trash2 } from 'lucide-react';

import { NekoMascot } from '@/components/brand';
import { cn } from '@/lib/utils';
import type { LibraryItem } from '@/services/v2/types';

import { planDraggableId } from './dnd';
import { coverGradient, displayTitle, type WeekPlanCard } from './model';
import type { WeekDay } from './week';

import styles from './WeeklyPlan.module.css';

interface WeekBoardProps {
  days: WeekDay[];
  plans: WeekPlanCard[];
  mediaById: Map<string, LibraryItem>;
  dayCount: 7 | 3;
  /** 正在删除的计划 id 集合。 */
  deletingPlanIds: ReadonlySet<string>;
  onAddPlan: (dateKey: string) => void;
  onDeletePlan: (planId: string) => void;
}

interface PlanCardProps {
  plan: WeekPlanCard;
  media: LibraryItem | null;
  pending: boolean;
  onDelete: (planId: string) => void;
}

function PlanCard({ plan, media, pending, onDelete }: PlanCardProps) {
  const { isDragging, listeners, setNodeRef } = useDraggable({
    id: planDraggableId(plan.planId),
    data: { kind: 'plan', planId: plan.planId },
  });
  const title = media ? displayTitle(media) : '已移出收藏的作品';
  const gradient = coverGradient(media ? media.media_id : plan.mediaId);

  return (
    <article
      ref={setNodeRef}
      {...listeners}
      aria-busy={pending || undefined}
      className={cn(
        'relative cursor-grab select-none overflow-hidden rounded-[10px] border border-[var(--wp-border-subtle)] bg-[var(--wp-surface-card)] py-2.5 pl-3 pr-2.5 transition-colors duration-[var(--ds-motion-base)] ease-[var(--ds-ease-standard)] hover:border-[var(--wp-border-strong)]',
        isDragging && 'cursor-grabbing opacity-40',
        pending && 'opacity-60',
      )}
    >
      <span
        aria-hidden="true"
        className="absolute inset-y-0 left-0 w-[3px]"
        style={{ backgroundImage: `linear-gradient(180deg, ${gradient.from} 0%, ${gradient.to} 100%)` }}
      />
      <div className="flex items-center gap-1 pr-5 text-[11.5px] leading-4 text-[var(--wp-text-muted)]">
        <Clock size={12} className="flex-none" aria-hidden="true" />
        <span className="truncate">{plan.period}</span>
      </div>
      <Popconfirm
        title="删除这条排期？"
        okText="删除"
        cancelText="取消"
        okButtonProps={{ danger: true }}
        onConfirm={() => onDelete(plan.planId)}
      >
        <button
          type="button"
          aria-label={`删除计划 ${title}`}
          disabled={pending}
          onPointerDown={(event) => event.stopPropagation()}
          className="absolute right-1 top-1.5 flex h-5 w-5 items-center justify-center rounded-[6px] text-[var(--wp-text-faint)] opacity-60 transition-[opacity,color] hover:bg-[var(--wp-surface-sunken)] hover:text-[var(--wp-text-strong)] hover:opacity-100 focus-visible:opacity-100 focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-[var(--wp-accent)] disabled:cursor-not-allowed disabled:opacity-40"
        >
          <Trash2 size={12} aria-hidden="true" />
        </button>
      </Popconfirm>
      <h5
        className={cn(
          'mt-1.5 truncate text-[13.5px] font-semibold leading-5',
          media ? 'text-[var(--wp-text-strong)]' : 'text-[var(--wp-text-faint)]',
        )}
        title={title}
      >
        {title}
      </h5>
      <p className="mt-1 truncate text-[11.5px] leading-4 text-[var(--wp-text-faint)]">
        {plan.episodeLabel}
      </p>
    </article>
  );
}

interface DayColumnProps {
  day: WeekDay;
  dayPlans: { plan: WeekPlanCard; media: LibraryItem | null }[];
  dayCount: 7 | 3;
  deletingPlanIds: ReadonlySet<string>;
  onAddPlan: (dateKey: string) => void;
  onDeletePlan: (planId: string) => void;
}

function DayColumn({
  day,
  dayPlans,
  dayCount,
  deletingPlanIds,
  onAddPlan,
  onDeletePlan,
}: DayColumnProps) {
  const { isOver, setNodeRef } = useDroppable({
    id: `day:${day.dateKey}`,
    data: { dateKey: day.dateKey },
  });

  return (
    <section
      ref={setNodeRef}
      aria-label={`${day.weekday} ${day.shortDate}`}
      className={cn(
        'flex flex-col rounded-xl border p-3 transition-colors duration-[var(--ds-motion-base)] ease-[var(--ds-ease-standard)]',
        dayCount === 3 ? 'min-w-[172px] flex-1' : 'w-[172px] flex-none',
        isOver
          ? 'border-[var(--wp-accent-border-strong)] bg-[var(--wp-accent-wash)] ring-2 ring-[var(--wp-accent)]/15'
          : 'border-[var(--wp-border)] bg-[var(--surface-main)]',
      )}
    >
      <header className="flex flex-none items-start justify-between gap-2">
        <div className="min-w-0">
          <h4 className="whitespace-nowrap text-[14px] font-semibold leading-5 text-[var(--wp-text-strong)]">
            {day.weekday}
          </h4>
          <p className="mt-0.5 whitespace-nowrap text-[12px] leading-4 text-[var(--wp-text-faint)]">
            {day.shortDate}
          </p>
        </div>
        <span className="flex-none text-[12px] leading-5 text-[var(--wp-text-faint)]">
          {dayPlans.length}项
        </span>
      </header>

      <div className="mt-3 flex min-h-0 flex-col gap-2">
        {dayPlans.map(({ plan, media }) => (
          <PlanCard
            key={plan.planId}
            plan={plan}
            media={media}
            pending={deletingPlanIds.has(plan.planId)}
            onDelete={onDeletePlan}
          />
        ))}

        <button
          type="button"
          data-guide="day"
          onClick={() => onAddPlan(day.dateKey)}
          className="flex h-[38px] w-full flex-none items-center justify-center gap-1 rounded-[10px] border border-dashed border-[var(--wp-border-strong)] text-[12.5px] text-[var(--wp-text-muted)] transition-colors hover:border-[var(--wp-border-hover)] hover:bg-[var(--wp-surface-sunken)] hover:text-[var(--wp-text-secondary)] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--wp-accent)]/40"
        >
          <Plus size={13} aria-hidden="true" />
          添加计划
        </button>
      </div>
    </section>
  );
}

export function WeekBoard({
  days,
  plans,
  mediaById,
  dayCount,
  deletingPlanIds,
  onAddPlan,
  onDeletePlan,
}: WeekBoardProps) {
  return (
    <section className="flex min-h-0 flex-1 flex-col px-4 pb-3 pt-4 sm:px-5" aria-label="每周计划">
      <div className="flex flex-none items-center justify-between gap-3 px-1 pb-3">
        <div className="flex min-w-0 items-center gap-2">
          <NekoMascot action="schedule" play="once" size={26} decorative />
          <h3 className="whitespace-nowrap text-[15.5px] font-semibold text-[var(--wp-text-strong)]">
            每周计划
          </h3>
        </div>
        <span className="hidden truncate text-[12.5px] text-[var(--wp-text-faint)] sm:block">
          拖拽作品或计划卡片即可调整排期
        </span>
      </div>

      {plans.length === 0 ? (
        <div
          className="mb-3 flex-none px-3.5 py-2 text-[12.5px]"
          style={{
            borderRadius: 'var(--ds-radius-lg)',
            background: 'var(--ds-surface-track)',
            color: 'var(--wp-text-secondary)',
          }}
        >
          <span>选择一天安排本周计划</span>
        </div>
      ) : null}

      <div
        className={cn(
          'flex min-h-0 flex-1 overflow-auto rounded-[14px] border border-[var(--wp-border)] bg-[var(--wp-surface-sunken)] p-3',
          styles.scrollArea,
        )}
      >
        <div className="flex min-h-full w-full items-stretch gap-2.5">
          {days.map((day) => {
            const dayPlans = plans
              .filter((plan) => plan.date === day.dateKey)
              .map((plan) => ({ plan, media: mediaById.get(plan.mediaId) ?? null }));

            return (
              <DayColumn
                key={day.dateKey}
                day={day}
                dayPlans={dayPlans}
                dayCount={dayCount}
                deletingPlanIds={deletingPlanIds}
                onAddPlan={onAddPlan}
                onDeletePlan={onDeletePlan}
              />
            );
          })}
        </div>
      </div>
    </section>
  );
}
