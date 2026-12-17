"use client";

import { useCallback, useEffect, useRef, useState } from "react";

import { IDENTITY_CHANGED_EVENT } from "@/services/agent/identity";
import {
  getAnalysisTask,
  listAnalysisTasks,
  type AnalysisTaskDetail,
  type AnalysisTaskSummary,
} from "@/services/v2/personal";

import { TASK_PAGE_SIZE, describeError } from "./personalSettingsSupport";

/**
 * 后台分析任务列表 / 详情状态（F4 Personal hook 拆分）。
 */
export function usePersonalAnalysisTasks() {
  const identityGeneration = useRef(0);
  const [tasks, setTasks] = useState<AnalysisTaskSummary[]>([]);
  const [tasksLoading, setTasksLoading] = useState(true);
  const [tasksRefreshing, setTasksRefreshing] = useState(false);
  const [tasksError, setTasksError] = useState<string | null>(null);
  const [nextCursor, setNextCursor] = useState<string | null>(null);
  const [taskTotal, setTaskTotal] = useState<number | null>(null);
  const [loadingMore, setLoadingMore] = useState(false);
  const [loadMoreError, setLoadMoreError] = useState<string | null>(null);
  const [expandedTaskId, setExpandedTaskId] = useState<string | null>(null);
  const [detailById, setDetailById] = useState<
    Record<string, AnalysisTaskDetail>
  >({});
  const [detailLoadingId, setDetailLoadingId] = useState<string | null>(null);
  const [detailErrors, setDetailErrors] = useState<Record<string, string>>({});

  const loadTasks = useCallback(async (showSpinner = true) => {
    const generation = identityGeneration.current;
    if (showSpinner) setTasksLoading(true);
    else setTasksRefreshing(true);
    setTasksError(null);
    try {
      const page = await listAnalysisTasks({ limit: TASK_PAGE_SIZE });
      if (generation !== identityGeneration.current) return;
      setTasks(page.items);
      if (typeof page.total === "number") setTaskTotal(page.total);
      setNextCursor(page.next_cursor);
    } catch (error) {
      if (generation !== identityGeneration.current) return;
      setTasksError(describeError(error));
    } finally {
      if (generation === identityGeneration.current) {
        setTasksLoading(false);
        setTasksRefreshing(false);
      }
    }
  }, []);

  useEffect(() => {
    void loadTasks();
  }, [loadTasks]);

  useEffect(() => {
    const handleIdentityChange = () => {
      identityGeneration.current += 1;
      setTasks([]);
      setTasksError(null);
      setNextCursor(null);
      setDetailLoadingId(null);
      setDetailById({});
      setDetailErrors({});
      setTasksLoading(true);
      void loadTasks();
    };
    window.addEventListener(IDENTITY_CHANGED_EVENT, handleIdentityChange);
    return () =>
      window.removeEventListener(IDENTITY_CHANGED_EVENT, handleIdentityChange);
  }, [loadTasks]);

  const loadMore = useCallback(async () => {
    if (!nextCursor || loadingMore) {
      return;
    }
    const generation = identityGeneration.current;
    setLoadingMore(true);
    setLoadMoreError(null);
    try {
      const page = await listAnalysisTasks({
        limit: TASK_PAGE_SIZE,
        cursor: nextCursor,
      });
      if (generation !== identityGeneration.current) return;
      setTasks((current) => [...current, ...page.items]);
      if (typeof page.total === "number") setTaskTotal(page.total);
      setNextCursor(page.next_cursor);
    } catch (error) {
      if (generation !== identityGeneration.current) return;
      setLoadMoreError(describeError(error));
    } finally {
      if (generation === identityGeneration.current) setLoadingMore(false);
    }
  }, [loadingMore, nextCursor]);

  const loadTaskDetail = useCallback(
    async (taskId: string) => {
      if (detailById[taskId] || detailLoadingId === taskId) {
        return;
      }
      const generation = identityGeneration.current;
      setDetailLoadingId(taskId);
      setDetailErrors((current) => {
        if (!(taskId in current)) {
          return current;
        }
        const next = { ...current };
        delete next[taskId];
        return next;
      });
      try {
        const detail = await getAnalysisTask(taskId);
        if (generation !== identityGeneration.current) return;
        setDetailById((current) => ({ ...current, [taskId]: detail }));
      } catch (error) {
        if (generation !== identityGeneration.current) return;
        setDetailErrors((current) => ({
          ...current,
          [taskId]: describeError(error),
        }));
      } finally {
        if (generation === identityGeneration.current) {
          setDetailLoadingId((current) =>
            current === taskId ? null : current,
          );
        }
      }
    },
    [detailById, detailLoadingId],
  );

  const toggleTask = (task: AnalysisTaskSummary) => {
    if (expandedTaskId === task.task_id) {
      setExpandedTaskId(null);
      return;
    }
    setExpandedTaskId(task.task_id);
    if (!detailById[task.task_id]) {
      void loadTaskDetail(task.task_id);
    }
  };

  return {
    tasks,
    tasksLoading,
    tasksRefreshing,
    tasksError,
    nextCursor,
    taskTotal,
    loadingMore,
    loadMoreError,
    expandedTaskId,
    setExpandedTaskId,
    detailById,
    detailLoadingId,
    detailErrors,
    loadTasks,
    loadMore,
    loadTaskDetail,
    toggleTask,
  };
}
