"use client";

import { useCallback, useEffect, useRef, useState } from "react";

import { IDENTITY_CHANGED_EVENT } from "@/services/agent/identity";
import { ApiError } from "@/services/v2/http";
import {
  createPersonalMemory,
  forgetLearningMemory,
  forgetPersonalMemory,
  listLearningMemories,
  listPersonalMemories,
  updatePersonalMemory,
  type LearningPersonalMemory,
  type ManagedPersonalMemory,
} from "@/services/v2/personal";

import {
  defaultExpiryInput,
  describeError,
  expiryInputToUtc,
  expiryToInput,
  type Feedback,
} from "./personalSettingsSupport";

/**
 * 个人记忆（偏好 / 临时便签 / 后台学习记忆）状态与动作（F4 Personal hook 拆分）。
 */
export function usePersonalMemories() {
  const identityGeneration = useRef(0);
  const [preferences, setPreferences] = useState<ManagedPersonalMemory[]>([]);
  const [temporaryNotes, setTemporaryNotes] = useState<ManagedPersonalMemory[]>(
    [],
  );
  const [learningMemories, setLearningMemories] = useState<
    LearningPersonalMemory[]
  >([]);
  const [memoriesLoading, setMemoriesLoading] = useState(true);
  const [memoriesError, setMemoriesError] = useState<string | null>(null);
  const [memoryFeedback, setMemoryFeedback] = useState<Feedback | null>(null);
  const [memoryAction, setMemoryAction] = useState<string | null>(null);
  const [learningMemoryAction, setLearningMemoryAction] = useState<
    string | null
  >(null);
  const [openMemoryMenuId, setOpenMemoryMenuId] = useState<string | null>(null);
  const [preferenceDialogOpen, setPreferenceDialogOpen] = useState(false);
  const [editingPreferenceId, setEditingPreferenceId] = useState<string | null>(
    null,
  );
  const [preferenceDraft, setPreferenceDraft] = useState({
    topic: "",
    preference: "",
  });
  const [noteText, setNoteText] = useState("");
  const [noteExpiry, setNoteExpiry] = useState(defaultExpiryInput);
  const [noteExpiryPreset, setNoteExpiryPreset] = useState("24h");
  const [noteDialogOpen, setNoteDialogOpen] = useState(false);
  const [reschedulingNote, setReschedulingNote] =
    useState<ManagedPersonalMemory | null>(null);
  const [noteExpiryDrafts, setNoteExpiryDrafts] = useState<
    Record<string, string>
  >({});

  const loadMemories = useCallback(async (showSpinner = true) => {
    const generation = identityGeneration.current;
    if (showSpinner) setMemoriesLoading(true);
    setMemoriesError(null);
    try {
      const [preferencePage, notePage, learningPage] = await Promise.all([
        listPersonalMemories("preference"),
        listPersonalMemories("temporary_note"),
        listLearningMemories().catch(() => null),
      ]);
      if (generation !== identityGeneration.current) return;
      setPreferences(preferencePage.items);
      setTemporaryNotes(notePage.items);
      setLearningMemories(learningPage?.items ?? []);
      setNoteExpiryDrafts((current) => {
        const next = { ...current };
        for (const note of notePage.items) {
          next[note.memory_id] ??= expiryToInput(note.valid_until);
        }
        return next;
      });
    } catch (error) {
      if (generation !== identityGeneration.current) return;
      setMemoriesError(describeError(error));
    } finally {
      if (showSpinner && generation === identityGeneration.current)
        setMemoriesLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadMemories();
  }, [loadMemories]);

  useEffect(() => {
    const handleIdentityChange = () => {
      identityGeneration.current += 1;
      setPreferences([]);
      setTemporaryNotes([]);
      setMemoriesError(null);
      setMemoryFeedback(null);
      setMemoryAction(null);
      setLearningMemoryAction(null);
      setOpenMemoryMenuId(null);
      setNoteExpiryDrafts({});
      setPreferenceDraft({ topic: "", preference: "" });
      setEditingPreferenceId(null);
      setPreferenceDialogOpen(false);
      setNoteDialogOpen(false);
      setNoteText("");
      setReschedulingNote(null);
      setMemoriesLoading(true);
      void loadMemories();
    };
    window.addEventListener(IDENTITY_CHANGED_EVENT, handleIdentityChange);
    return () =>
      window.removeEventListener(IDENTITY_CHANGED_EVENT, handleIdentityChange);
  }, [loadMemories]);

  const handleCreatePreference = async () => {
    if (
      !preferenceDraft.topic.trim() ||
      !preferenceDraft.preference.trim() ||
      memoryAction !== null
    ) {
      if (!preferenceDraft.topic.trim() || !preferenceDraft.preference.trim()) {
        setMemoryFeedback({ kind: "error", text: "请填写偏好主题和内容。" });
      }
      return;
    }
    const generation = identityGeneration.current;
    setMemoryAction("create-preference");
    setMemoryFeedback(null);
    try {
      await createPersonalMemory({
        type_id: "preference",
        payload: {
          topic: preferenceDraft.topic.trim(),
          preference: preferenceDraft.preference.trim(),
        },
      });
      if (generation !== identityGeneration.current) return;
      await loadMemories(false);
      setPreferenceDialogOpen(false);
      setPreferenceDraft({ topic: "", preference: "" });
      setMemoryFeedback({
        kind: "success",
        text: "偏好已保存并注入后续会话。",
      });
    } catch (error) {
      if (generation !== identityGeneration.current) return;
      setMemoryFeedback({ kind: "error", text: describeError(error) });
    } finally {
      if (generation === identityGeneration.current) setMemoryAction(null);
    }
  };

  const handleSavePreference = async (memory: ManagedPersonalMemory) => {
    if (memoryAction !== null) return;
    const generation = identityGeneration.current;
    setMemoryAction(memory.memory_id);
    setMemoryFeedback(null);
    try {
      await updatePersonalMemory(memory.memory_id, memory.version, {
        payload: {
          topic: preferenceDraft.topic.trim(),
          preference: preferenceDraft.preference.trim(),
        },
      });
      if (generation !== identityGeneration.current) return;
      setEditingPreferenceId(null);
      await loadMemories(false);
      setPreferenceDialogOpen(false);
      setMemoryFeedback({ kind: "success", text: "偏好已更新。" });
    } catch (error) {
      if (generation !== identityGeneration.current) return;
      if (error instanceof ApiError && error.status === 409) {
        await loadMemories(false);
        setMemoryFeedback({
          kind: "warning",
          text: "偏好已在其他会话中更新，已刷新当前列表。",
        });
      } else {
        setMemoryFeedback({ kind: "error", text: describeError(error) });
      }
    } finally {
      if (generation === identityGeneration.current) setMemoryAction(null);
    }
  };

  const handleCreateNote = async () => {
    const validUntil = expiryInputToUtc(noteExpiry);
    if (!noteText.trim() || !validUntil || memoryAction !== null) {
      setMemoryFeedback({
        kind: "error",
        text: "请填写便签内容和有效的到期时间。",
      });
      return;
    }
    const generation = identityGeneration.current;
    setMemoryAction("create-note");
    setMemoryFeedback(null);
    try {
      await createPersonalMemory({
        type_id: "temporary_note",
        payload: { statement: noteText.trim() },
        valid_until: validUntil,
      });
      if (generation !== identityGeneration.current) return;
      await loadMemories(false);
      setNoteDialogOpen(false);
      setNoteText("");
      setNoteExpiry(defaultExpiryInput());
      setMemoryFeedback({ kind: "success", text: "临时便签已保存。" });
    } catch (error) {
      if (generation !== identityGeneration.current) return;
      setMemoryFeedback({ kind: "error", text: describeError(error) });
    } finally {
      if (generation === identityGeneration.current) setMemoryAction(null);
    }
  };

  const handleRescheduleNote = async (memory: ManagedPersonalMemory) => {
    const validUntil = expiryInputToUtc(
      noteExpiryDrafts[memory.memory_id] ?? "",
    );
    if (!validUntil || memoryAction !== null) {
      setMemoryFeedback({ kind: "error", text: "请填写有效的便签到期时间。" });
      return;
    }
    const generation = identityGeneration.current;
    setMemoryAction(memory.memory_id);
    setMemoryFeedback(null);
    try {
      await updatePersonalMemory(memory.memory_id, memory.version, {
        valid_until: validUntil,
      });
      if (generation !== identityGeneration.current) return;
      await loadMemories(false);
      setReschedulingNote(null);
      setMemoryFeedback({ kind: "success", text: "便签有效期已更新。" });
    } catch (error) {
      if (generation !== identityGeneration.current) return;
      if (error instanceof ApiError && error.status === 409) {
        await loadMemories(false);
        setMemoryFeedback({
          kind: "warning",
          text: "便签已在其他会话中更新，已刷新当前列表。",
        });
      } else {
        setMemoryFeedback({ kind: "error", text: describeError(error) });
      }
    } finally {
      if (generation === identityGeneration.current) setMemoryAction(null);
    }
  };

  const handleForgetMemory = async (memory: ManagedPersonalMemory) => {
    if (memoryAction !== null) return;
    const generation = identityGeneration.current;
    setMemoryAction(memory.memory_id);
    setMemoryFeedback(null);
    try {
      await forgetPersonalMemory(memory.memory_id, memory.version);
      if (generation !== identityGeneration.current) return;
      await loadMemories(false);
      setMemoryFeedback({
        kind: "success",
        text: "记忆已遗忘并从后续上下文移除。",
      });
    } catch (error) {
      if (generation !== identityGeneration.current) return;
      if (error instanceof ApiError && error.status === 409) {
        await loadMemories(false);
        setMemoryFeedback({
          kind: "warning",
          text: "记忆已在其他会话中更新，已刷新当前列表，请重新确认遗忘。",
        });
      } else {
        setMemoryFeedback({ kind: "error", text: describeError(error) });
      }
    } finally {
      if (generation === identityGeneration.current) setMemoryAction(null);
    }
  };

  const handleRemoveLearningMemory = async (memory: LearningPersonalMemory) => {
    if (learningMemoryAction !== null) return;
    const generation = identityGeneration.current;
    setLearningMemoryAction(memory.memory_id);
    setMemoryFeedback(null);
    try {
      await forgetLearningMemory(memory.memory_id, memory.version);
      if (generation !== identityGeneration.current) return;
      await loadMemories(false);
      setMemoryFeedback({
        kind: "success",
        text: "已移出记忆库，后续对话不再使用这条记录。",
      });
    } catch (error) {
      if (generation !== identityGeneration.current) return;
      if (
        error instanceof ApiError &&
        (error.status === 409 || error.status === 404)
      ) {
        await loadMemories(false);
        setMemoryFeedback({
          kind: "warning",
          text:
            error.status === 404
              ? "这条记录已不存在，已刷新记忆列表。"
              : "这条记录已在其他会话中更新，已刷新记忆列表，请重新确认。",
        });
      } else {
        setMemoryFeedback({ kind: "error", text: describeError(error) });
      }
    } finally {
      if (generation === identityGeneration.current) {
        setLearningMemoryAction(null);
      }
    }
  };

  return {
    preferences,
    temporaryNotes,
    learningMemories,
    memoriesLoading,
    memoriesError,
    memoryFeedback,
    setMemoryFeedback,
    memoryAction,
    learningMemoryAction,
    openMemoryMenuId,
    setOpenMemoryMenuId,
    preferenceDialogOpen,
    setPreferenceDialogOpen,
    editingPreferenceId,
    setEditingPreferenceId,
    preferenceDraft,
    setPreferenceDraft,
    noteText,
    setNoteText,
    noteExpiry,
    setNoteExpiry,
    noteExpiryPreset,
    setNoteExpiryPreset,
    noteDialogOpen,
    setNoteDialogOpen,
    reschedulingNote,
    setReschedulingNote,
    noteExpiryDrafts,
    setNoteExpiryDrafts,
    loadMemories,
    handleCreatePreference,
    handleSavePreference,
    handleCreateNote,
    handleRescheduleNote,
    handleForgetMemory,
    handleRemoveLearningMemory,
  };
}
