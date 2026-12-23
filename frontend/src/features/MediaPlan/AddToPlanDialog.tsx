"use client";

import { App, Button, Input, InputNumber, Modal, Space } from "antd";
import { useEffect, useState } from "react";

import {
  formatProgress,
  mediaDisplayTitle,
  progressUnitLabelFor,
  type MediaDisplayModel,
} from "@/services/media/displayModel";
import { ApiError } from "@/services/v2/http";
import { planService, WATCH_PLAN_KIND } from "@/services/v2/plans";

/** 兼容既有导入路径：常量统一定义在 `services/v2/plans.ts`。 */
export { WATCH_PLAN_KIND };

function todayISODate(): string {
  const now = new Date();
  const local = new Date(now.getTime() - now.getTimezoneOffset() * 60_000);
  return local.toISOString().slice(0, 10);
}

function errorText(error: unknown): string {
  if (error instanceof ApiError) {
    switch (error.status) {
      case 401:
        return "登录已失效，请重新登录后再加入计划。";
      case 404:
        return "作品不存在或已被移除，无法加入计划。";
      default:
        return `加入计划失败（${error.code}），请重试。`;
    }
  }
  return "加入计划失败，请确认本机服务状态后重试。";
}

export interface AddToPlanDialogProps {
  open: boolean;
  media: MediaDisplayModel;
  onClose: () => void;
}

/**
 * 写入一条真实计划（`planService.create`）。
 * 只创建计划，不自动修改作品进度或收藏状态。
 */
export function AddToPlanDialog({
  open,
  media,
  onClose,
}: AddToPlanDialogProps) {
  const { message } = App.useApp();
  const progress = media.collection?.progress ?? null;
  const unit = progress?.unit ? progress.unit : "episode";
  const unitLabel = progressUnitLabelFor(unit, media.mediaType);
  const [date, setDate] = useState(todayISODate());
  const [episode, setEpisode] = useState<number | null>(1);
  const [note, setNote] = useState("");
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    if (!open) return;
    setDate(todayISODate());
    const nextEpisode = (progress?.current ?? 0) + 1;
    setEpisode(
      progress?.total != null
        ? Math.min(nextEpisode, Math.max(progress.total, 1))
        : Math.max(nextEpisode, 1),
    );
    setNote("");
    // eslint-disable-next-line react-hooks/exhaustive-deps -- reset only when the dialog opens for another work
  }, [open, media.mediaId]);

  const submit = async () => {
    if (!date) {
      message.error("请选择计划日期。");
      return;
    }
    const count = episode ?? 0;
    if (!Number.isInteger(count) || count < 1) {
      message.error(`请填写不小于 1 的${unitLabel}数。`);
      return;
    }
    if (progress?.total != null && count > progress.total) {
      message.error(`${unitLabel}数不能超过总数 ${progress.total}。`);
      return;
    }
    const trimmedNote = note.trim();
    setSaving(true);
    try {
      await planService.create({
        media_id: media.mediaId,
        plan_kind: WATCH_PLAN_KIND,
        payload: {
          scheduled_date: date,
          episode: count,
          unit,
          ...(trimmedNote ? { note: trimmedNote } : {}),
        },
      });
      message.success(
        `已将《${mediaDisplayTitle(media)}》加入 ${date} 的计划。`,
      );
      onClose();
    } catch (error) {
      message.error(errorText(error));
    } finally {
      setSaving(false);
    }
  };

  return (
    <Modal
      open={open}
      title="加入计划"
      onCancel={onClose}
      destroyOnHidden
      width={420}
      footer={
        <Space>
          <Button onClick={onClose}>取消</Button>
          <Button type="primary" loading={saving} onClick={() => void submit()}>
            加入计划
          </Button>
        </Space>
      }
    >
      <div
        style={{
          display: "flex",
          flexDirection: "column",
          gap: 12,
          paddingTop: 8,
        }}
      >
        <div style={{ color: "var(--text-secondary)", fontSize: 12 }}>
          {mediaDisplayTitle(media)}
          {progress ? ` · 当前进度 ${formatProgress(progress)}` : ""}
        </div>
        <label style={{ display: "flex", alignItems: "center", gap: 8 }}>
          <span style={{ minWidth: 64 }}>计划日期</span>
          <Input
            type="date"
            aria-label="计划日期"
            value={date}
            onChange={(event) => setDate(event.target.value)}
          />
        </label>
        <label style={{ display: "flex", alignItems: "center", gap: 8 }}>
          <span style={{ minWidth: 64 }}>计划{unitLabel}数</span>
          <InputNumber
            min={1}
            max={progress?.total ?? undefined}
            aria-label={`计划${unitLabel}数`}
            value={episode}
            onChange={(next) => setEpisode(next)}
          />
        </label>
        <label style={{ display: "flex", alignItems: "flex-start", gap: 8 }}>
          <span style={{ minWidth: 64, lineHeight: "32px" }}>备注</span>
          <Input.TextArea
            rows={3}
            maxLength={200}
            placeholder="可选，例如：周末连看 3 集"
            value={note}
            onChange={(event) => setNote(event.target.value)}
          />
        </label>
        <span style={{ fontSize: 12, color: "var(--text-secondary)" }}>
          只会创建计划，不会修改作品进度或收藏状态。
        </span>
      </div>
    </Modal>
  );
}
