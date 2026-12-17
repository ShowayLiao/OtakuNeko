"use client";

import { useEffect, useRef } from "react";
import { toast } from "@lobehub/ui";
import { openNotificationSession } from "./chatNotificationPolicy";
import {
  notificationService,
  type NotificationRecord,
} from "./notificationService";

interface NotificationToastBridgeProps {
  identityEpoch: number;
  onOpenSession: (sessionId: string) => void;
}

/**
 * Bridges the generic notification service onto the existing ToastHost.
 *
 * It never mounts a second ToastHost: the application shell already renders
 * one, and this component only submits toasts with an explicit top-right
 * placement so unrelated application toasts keep their own position.
 */
export function NotificationToastBridge({
  identityEpoch,
  onOpenSession,
}: NotificationToastBridgeProps) {
  const epochRef = useRef(identityEpoch);
  const openSessionRef = useRef(onOpenSession);

  useEffect(() => {
    epochRef.current = identityEpoch;
    openSessionRef.current = onOpenSession;
  }, [identityEpoch, onOpenSession]);

  useEffect(() => {
    notificationService.listenForOtherTabs();
    notificationService.setSink((record: NotificationRecord) => {
      const instance = toast({
        type: record.type,
        title: record.title,
        description: record.description,
        placement: "top-right",
        duration: record.duration ?? 5000,
        closable: true,
        // Keep the notification clear of the page header bar. The toast root
        // is absolutely positioned inside the top-right viewport, so a margin
        // shifts the whole stack down without touching other toasts.
        style: { marginTop: 56 },
        // Never steal focus or block the current interaction.
        data: { notificationId: record.id, source: record.source },
        actions: record.action
          ? [
              {
                label: record.action.label,
                onClick: () => {
                  const sessionId = record.action?.sessionId;
                  if (!sessionId) return;
                  openNotificationSession(
                    {
                      identityEpoch: epochRef.current,
                      openSession: openSessionRef.current,
                    },
                    sessionId,
                    record.identityEpoch,
                  );
                },
              },
            ]
          : undefined,
        onRemove: () => notificationService.release(record.id),
      });
      return { close: () => instance.close() };
    });
    return () => {
      notificationService.setSink(null);
    };
  }, []);

  return null;
}
