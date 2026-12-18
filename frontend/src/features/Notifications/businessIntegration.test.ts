// Non-Chat business integration check for the shared notification service.
//
// The notification service must be usable by business modules that know nothing
// about Chat: a Data Source sync and a Task completion both notify through the
// same generic input contract, and neither imports the Chat policy or Chat page.


import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { notificationService } from "./notificationService";
import type { NotificationRecord } from "./notificationService";

describe("non-Chat business notification integration", () => {
  let received: NotificationRecord[] = [];

  beforeEach(() => {
    received = [];
    notificationService.setIdentityEpoch(7);
    notificationService.setSink((record) => {
      received.push(record);
      return { close: () => {} };
    });
  });

  afterEach(() => {
    notificationService.setSink(null);
    notificationService.reset();
  });

  it("lets a Data Source sync report through the generic contract", () => {
    const action = vi.fn();

    notificationService.notify({
      type: "success",
      title: "数据源同步完成",
      description: "Bangumi 已更新 12 条记录",
      source: "data-source",
      dedupeKey: "bangumi:sync:42",
      groupKey: "bangumi",
      action: { label: "查看数据源" },
    });

    expect(received).toHaveLength(1);
    expect(received[0]).toMatchObject({
      type: "success",
      source: "data-source",
      title: "数据源同步完成",
      identityEpoch: 7,
    });
    expect(action).not.toHaveBeenCalled();
  });

  it("dedupes repeated business facts without any Chat involvement", () => {
    const input = {
      type: "warning" as const,
      title: "任务等待审批",
      source: "task",
      dedupeKey: "task-9:waiting-approval",
    };

    notificationService.notify(input);
    notificationService.notify(input);

    expect(received).toHaveLength(1);
  });

  it("bounds the visible queue for bursty non-Chat business events", () => {
    for (let index = 0; index < 6; index += 1) {
      notificationService.notify({
        type: "info",
        title: `同步任务 ${index}`,
        source: "data-source",
        dedupeKey: `sync:${index}`,
      });
    }

    expect(notificationService.visibleCount()).toBe(3);
  });
});
