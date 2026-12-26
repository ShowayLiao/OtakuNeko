"use client";

import {
  DndContext,
  KeyboardSensor,
  PointerSensor,
  closestCenter,
  useSensor,
  useSensors,
  type DragEndEvent,
} from "@dnd-kit/core";
import {
  SortableContext,
  arrayMove,
  sortableKeyboardCoordinates,
  useSortable,
  verticalListSortingStrategy,
} from "@dnd-kit/sortable";
import { CSS } from "@dnd-kit/utilities";
import { Button, Dropdown, Input, Modal, Radio, Select, Tag, message, theme } from "antd";
import type { MenuProps } from "antd";
import type { TextAreaRef } from "antd/es/input/TextArea";
import {
  ArrowDown,
  ArrowUp,
  GripVertical,
  MoreHorizontal,
  Pencil,
  Pin,
  Plus,
  RotateCcw,
  Trash2,
} from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";

import { mediaTypeLabel } from "@/components/media/mediaLabels";
import {
  EXTERNAL_LINKS_STORAGE_KEY,
  EXTERNAL_LINK_PREVIEW_CONTEXT,
  isBuiltinExternalLink,
  previewExternalLink,
  useExternalLinks,
  validateExternalLinkTemplate,
} from "@/services/media/externalLinks";
import type {
  ExternalLinkDefinition,
  ExternalLinkMode,
} from "@/services/media/externalLinkTypes";
import { EXTERNAL_LINK_VARIABLES } from "@/services/media/externalLinkTypes";
import { MEDIA_TYPES, type MediaType } from "@/services/v2/types";
import { HELP_TOPIC_IDS } from "./helpContent";
import {
  AdvancedSettingsDisclosure,
  CompactEmptyState,
  SettingsPageTitle,
  SettingsPanel,
  SettingsRow,
  SettingsSection,
  SettingsSwitch,
} from "./components/SettingsPrimitives";
import { SettingsTopicHelpButton } from "./components/SettingsTopicHelp";

interface LinkDraft {
  name: string;
  mediaTypes: MediaType[];
  mode: ExternalLinkMode;
  urlTemplate: string;
  searchUrlTemplate: string;
}

type TemplateField = "urlTemplate" | "searchUrlTemplate";

function emptyDraft(): LinkDraft {
  return {
    name: "",
    mediaTypes: [],
    mode: "search",
    urlTemplate: "",
    searchUrlTemplate: "",
  };
}

function draftFromDefinition(definition: ExternalLinkDefinition): LinkDraft {
  return {
    name: definition.name,
    mediaTypes: [...definition.mediaTypes],
    mode: definition.mode,
    urlTemplate: definition.urlTemplate,
    searchUrlTemplate: definition.searchUrlTemplate ?? "",
  };
}

function draftsEqual(a: LinkDraft, b: LinkDraft): boolean {
  if (a.name !== b.name) return false;
  if (a.mode !== b.mode) return false;
  if (a.urlTemplate !== b.urlTemplate) return false;
  if (a.searchUrlTemplate !== b.searchUrlTemplate) return false;
  if (a.mediaTypes.length !== b.mediaTypes.length) return false;
  return a.mediaTypes.every((type, index) => type === b.mediaTypes[index]);
}

function monogramOf(definition: ExternalLinkDefinition): string {
  const short = definition.shortLabel?.trim();
  if (short) return short.slice(0, 3);
  return definition.name.trim().slice(0, 2) || "链";
}

const MEDIA_TYPE_OPTIONS = MEDIA_TYPES.map((type) => ({
  value: type,
  label: mediaTypeLabel(type),
}));

interface SortableLinkRowProps {
  definition: ExternalLinkDefinition;
  index: number;
  total: number;
  onToggleEnabled: (enabled: boolean) => void;
  onTogglePin: () => void;
  onMove: (offset: -1 | 1) => void;
  onEdit: (trigger?: HTMLElement | null) => void;
  onDelete: () => void;
}

function SortableLinkRow({
  definition,
  index,
  total,
  onToggleEnabled,
  onTogglePin,
  onMove,
  onEdit,
  onDelete,
}: SortableLinkRowProps) {
  const { token } = theme.useToken();
  const moreButtonRef = useRef<HTMLButtonElement | null>(null);
  const builtin = isBuiltinExternalLink(definition);
  const {
    attributes,
    listeners,
    setNodeRef,
    transform,
    transition,
    isDragging,
  } = useSortable({ id: definition.id });

  const menuItems: MenuProps["items"] = [
    {
      key: "edit",
      icon: <Pencil size={14} aria-hidden="true" />,
      label: "编辑",
    },
    {
      key: "pin",
      icon: <Pin size={14} aria-hidden="true" />,
      label: definition.pinned ? "取消置顶" : "置顶到海报",
    },
    { type: "divider" },
    {
      key: "move-up",
      icon: <ArrowUp size={14} aria-hidden="true" />,
      label: "上移",
      disabled: index === 0,
    },
    {
      key: "move-down",
      icon: <ArrowDown size={14} aria-hidden="true" />,
      label: "下移",
      disabled: index === total - 1,
    },
    ...(!builtin
      ? [
          { type: "divider" as const },
          {
            key: "delete",
            icon: <Trash2 size={14} aria-hidden="true" />,
            label: "删除",
            danger: true,
          },
        ]
      : []),
  ];

  const handleMenuClick: MenuProps["onClick"] = ({ key }) => {
    if (key === "edit") onEdit(moreButtonRef.current);
    else if (key === "pin") onTogglePin();
    else if (key === "move-up") onMove(-1);
    else if (key === "move-down") onMove(1);
    else if (key === "delete") onDelete();
  };

  return (
    <div
      ref={setNodeRef}
      data-testid={`external-link-row-${definition.id}`}
      style={{
        transform: CSS.Transform.toString(transform),
        transition,
        borderColor: "var(--border-subtle)",
        background: isDragging ? "var(--ds-surface-overlay)" : undefined,
        boxShadow: isDragging ? "var(--ds-shadow-card)" : undefined,
        zIndex: isDragging ? 2 : undefined,
        position: isDragging ? "relative" : undefined,
      }}
      className="flex items-center justify-between gap-3 border-b px-4 py-3 last:border-b-0 sm:px-5"
    >
      <div className="flex min-w-0 flex-1 items-center gap-3">
        <button
          type="button"
          {...attributes}
          {...listeners}
          aria-label={`拖动排序 ${definition.name}`}
          data-testid={`external-link-drag-${definition.id}`}
          className="inline-flex h-7 w-6 shrink-0 cursor-grab items-center justify-center rounded-md transition-colors hover:bg-(--surface-hover) focus-visible:outline-2 focus-visible:outline-offset-2 active:cursor-grabbing"
          style={{ color: token.colorTextTertiary }}
        >
          <GripVertical size={15} aria-hidden="true" />
        </button>

        <span
          aria-hidden="true"
          className="inline-flex h-9 w-9 shrink-0 items-center justify-center rounded-xl border text-[11px] font-semibold leading-none"
          style={{
            borderColor: "var(--border-subtle)",
            background: definition.enabled
              ? "var(--ds-accent-bg)"
              : "var(--ds-surface-sunken)",
            color: definition.enabled
              ? "var(--ds-accent-text)"
              : "var(--ds-text-tertiary)",
          }}
        >
          {monogramOf(definition)}
        </span>

        <div className="flex min-w-0 flex-wrap items-center gap-1.5">
          <span
            className="truncate text-[14px] font-medium leading-6"
            style={{
              color: definition.enabled
                ? "var(--ds-text-primary)"
                : "var(--ds-text-secondary)",
            }}
          >
            {definition.name}
          </span>
          <Tag
            className="m-0 text-[11px]"
            color={builtin ? "default" : "blue"}
          >
            {builtin ? "内置" : "自定义"}
          </Tag>
          <Tag
            className="m-0 text-[11px]"
            color={definition.mode === "direct" ? "green" : "orange"}
          >
            {definition.mode === "direct" ? "直达" : "搜索"}
          </Tag>
        </div>
      </div>

      <div className="flex shrink-0 items-center gap-1.5 sm:gap-2">
        <button
          type="button"
          data-testid={`external-link-pin-${definition.id}`}
          aria-label={
            definition.pinned
              ? `取消置顶 ${definition.name}`
              : `置顶 ${definition.name}`
          }
          aria-pressed={definition.pinned}
          title={definition.pinned ? "取消置顶" : "置顶到海报"}
          onClick={onTogglePin}
          className="inline-flex h-8 w-8 items-center justify-center rounded-lg border transition-colors hover:bg-(--surface-hover) focus-visible:outline-2 focus-visible:outline-offset-2"
          style={{
            borderColor: definition.pinned
              ? "var(--ds-accent-border)"
              : "transparent",
            background: definition.pinned ? "var(--ds-accent-bg)" : "transparent",
            color: definition.pinned
              ? "var(--ds-accent-text)"
              : "var(--ds-text-tertiary)",
          }}
        >
          <Pin size={14} aria-hidden="true" />
        </button>

        <SettingsSwitch
          size="small"
          aria-label={`${definition.enabled ? "禁用" : "启用"} ${definition.name}`}
          checked={definition.enabled}
          onChange={onToggleEnabled}
        />

        <Dropdown
          menu={{ items: menuItems, onClick: handleMenuClick }}
          trigger={["click"]}
          placement="bottomRight"
        >
          <button
            ref={moreButtonRef}
            type="button"
            data-testid={`external-link-more-${definition.id}`}
            aria-label={`更多操作 ${definition.name}`}
            className="inline-flex h-8 w-8 items-center justify-center rounded-lg transition-colors hover:bg-(--surface-hover) focus-visible:outline-2 focus-visible:outline-offset-2"
            style={{ color: "var(--ds-text-secondary)" }}
          >
            <MoreHorizontal size={16} aria-hidden="true" />
          </button>
        </Dropdown>
      </div>
    </div>
  );
}

/**
 * 外部链接设置页。
 *
 * 这里是纯展示/跳转能力的配置：不注册数据源、不加 MCP 工具、不授予 Agent
 * 任何网络权限，也不依赖 Bangumi 登录。配置保存在本浏览器 localStorage
 * （版本化 key），不会跨设备同步；后端 SETTING_KEYS 保持不变。
 */
export function ExternalLinksSettings() {
  const { token } = theme.useToken();
  const { links, error, add, update, remove, reorder, toggle, resetDefaults } =
    useExternalLinks();

  /** 正在编辑的链接 id；`null` = 未打开编辑器，`new` = 新增。 */
  const [editingId, setEditingId] = useState<string | null>(null);
  const [draft, setDraft] = useState<LinkDraft>(emptyDraft);
  const [initialDraft, setInitialDraft] = useState<LinkDraft>(emptyDraft);
  const [activeTemplateField, setActiveTemplateField] =
    useState<TemplateField>("urlTemplate");
  const [confirmDiscard, setConfirmDiscard] = useState(false);

  const addButtonRef = useRef<HTMLButtonElement | null>(null);
  const returnFocusRef = useRef<HTMLElement | null>(null);
  const mainTemplateRef = useRef<TextAreaRef | null>(null);
  const fallbackTemplateRef = useRef<TextAreaRef | null>(null);

  const sensors = useSensors(
    useSensor(PointerSensor, { activationConstraint: { distance: 6 } }),
    useSensor(KeyboardSensor, {
      coordinateGetter: sortableKeyboardCoordinates,
    }),
  );

  const sorted = useMemo(
    () => [...links].sort((a, b) => a.order - b.order),
    [links],
  );

  const editingDefinition = useMemo(
    () => sorted.find((link) => link.id === editingId) ?? null,
    [sorted, editingId],
  );
  const editorOpen = editingId !== null;
  const isDirty = editorOpen && !draftsEqual(draft, initialDraft);

  // Restore keyboard focus to the trigger control after closing the editor modal.
  const prevOpenRef = useRef(false);
  useEffect(() => {
    if (prevOpenRef.current && !editorOpen) {
      const target = returnFocusRef.current;
      returnFocusRef.current = null;
      if (target && typeof target.focus === "function") {
        window.setTimeout(() => target.focus(), 0);
      }
    }
    prevOpenRef.current = editorOpen;
  }, [editorOpen]);

  const report = (
    result: { ok: boolean; error: string | null },
    successText?: string,
  ) => {
    if (!result.ok) {
      message.error(result.error ?? "操作失败，请重试。");
      return false;
    }
    if (successText) message.success(successText);
    return true;
  };

  const openCreate = () => {
    returnFocusRef.current = addButtonRef.current;
    const next = emptyDraft();
    setDraft(next);
    setInitialDraft(next);
    setActiveTemplateField("urlTemplate");
    setConfirmDiscard(false);
    setEditingId("new");
  };

  const openEdit = (
    definition: ExternalLinkDefinition,
    trigger?: HTMLElement | null,
  ) => {
    returnFocusRef.current =
      trigger ?? (document.activeElement as HTMLElement | null);
    const next = draftFromDefinition(definition);
    setDraft(next);
    setInitialDraft(next);
    setActiveTemplateField("urlTemplate");
    setConfirmDiscard(false);
    setEditingId(definition.id);
  };

  const forceCloseEditor = () => {
    setConfirmDiscard(false);
    setEditingId(null);
  };

  const requestCloseEditor = () => {
    if (isDirty) {
      setConfirmDiscard(true);
      return;
    }
    forceCloseEditor();
  };

  const move = (index: number, offset: -1 | 1) => {
    const ids = sorted.map((link) => link.id);
    const target = index + offset;
    if (target < 0 || target >= ids.length) return;
    [ids[index], ids[target]] = [ids[target], ids[index]];
    report(reorder(ids));
  };

  const handleDragEnd = (event: DragEndEvent) => {
    const { active, over } = event;
    if (!over || active.id === over.id) return;
    const ids = sorted.map((link) => link.id);
    const oldIndex = ids.indexOf(String(active.id));
    const newIndex = ids.indexOf(String(over.id));
    if (oldIndex < 0 || newIndex < 0) return;
    report(reorder(arrayMove(ids, oldIndex, newIndex)));
  };

  const handleToggle = (definition: ExternalLinkDefinition, enabled: boolean) => {
    report(toggle(definition.id, enabled));
  };

  const handleTogglePin = (definition: ExternalLinkDefinition) => {
    report(update(definition.id, { pinned: !definition.pinned }));
  };

  const handleDelete = (definition: ExternalLinkDefinition) => {
    if (isBuiltinExternalLink(definition)) return;
    if (!window.confirm(`删除自定义平台「${definition.name}」？`)) return;
    report(remove(definition.id), "已删除自定义平台。");
    if (editingId === definition.id) forceCloseEditor();
  };

  const handleReset = () => {
    if (!window.confirm("恢复默认外部链接配置？自定义平台与模板修改将丢失。")) return;
    report(resetDefaults(), "已恢复默认外部链接配置。");
    forceCloseEditor();
  };

  const insertVariable = (variable: string) => {
    const placeholder = `{${variable}}`;
    const field: TemplateField =
      draft.mode === "direct" && activeTemplateField === "searchUrlTemplate"
        ? "searchUrlTemplate"
        : "urlTemplate";
    const currentValue = draft[field];
    const inputEl =
      field === "urlTemplate"
        ? mainTemplateRef.current?.resizableTextArea?.textArea
        : fallbackTemplateRef.current?.resizableTextArea?.textArea;

    let nextValue = `${currentValue}${placeholder}`;
    let nextCursor = nextValue.length;
    if (
      inputEl &&
      typeof inputEl.selectionStart === "number" &&
      typeof inputEl.selectionEnd === "number"
    ) {
      const start = inputEl.selectionStart;
      const end = inputEl.selectionEnd;
      nextValue =
        currentValue.slice(0, start) + placeholder + currentValue.slice(end);
      nextCursor = start + placeholder.length;
    }

    setConfirmDiscard(false);
    setDraft((prev) => ({ ...prev, [field]: nextValue }));
    window.setTimeout(() => {
      const target =
        field === "urlTemplate"
          ? mainTemplateRef.current?.resizableTextArea?.textArea
          : fallbackTemplateRef.current?.resizableTextArea?.textArea;
      if (target) {
        target.focus();
        target.setSelectionRange?.(nextCursor, nextCursor);
      }
    }, 0);
  };

  const primaryTemplate = validateExternalLinkTemplate(draft.urlTemplate);
  const fallbackTemplate =
    draft.mode === "direct" && draft.searchUrlTemplate.trim()
      ? validateExternalLinkTemplate(draft.searchUrlTemplate)
      : { ok: true, error: null as string | null };
  const canSave =
    primaryTemplate.ok && fallbackTemplate.ok && draft.name.trim().length > 0;

  const previewDefinition = useMemo<ExternalLinkDefinition>(
    () => ({
      id: "preview",
      name: draft.name.trim() || "预览平台",
      mediaTypes: draft.mediaTypes,
      enabled: true,
      pinned: false,
      order: 0,
      urlTemplate: draft.urlTemplate,
      mode: draft.mode,
      ...(draft.mode === "direct" && draft.searchUrlTemplate.trim()
        ? { searchUrlTemplate: draft.searchUrlTemplate.trim() }
        : {}),
    }),
    [draft],
  );
  const preview = useMemo(
    () => previewExternalLink(previewDefinition, EXTERNAL_LINK_PREVIEW_CONTEXT),
    [previewDefinition],
  );

  const saveDraft = () => {
    if (editingId === "new") {
      const result = add({
        name: draft.name.trim(),
        mediaTypes: draft.mediaTypes,
        mode: draft.mode,
        urlTemplate: draft.urlTemplate.trim(),
        searchUrlTemplate:
          draft.mode === "direct"
            ? draft.searchUrlTemplate.trim() || undefined
            : undefined,
      });
      if (report(result, "已新增自定义平台。")) forceCloseEditor();
      return;
    }
    if (!editingDefinition) return;
    const result = update(editingDefinition.id, {
      name: draft.name.trim(),
      mediaTypes: draft.mediaTypes,
      mode: draft.mode,
      urlTemplate: draft.urlTemplate.trim(),
      searchUrlTemplate:
        draft.mode === "direct"
          ? draft.searchUrlTemplate.trim() || undefined
          : undefined,
    });
    if (report(result, "已保存外部链接配置。")) forceCloseEditor();
  };

  const fieldLabelClass = "mb-1.5 block text-[13px] leading-5";
  const fieldLabelStyle = { color: "var(--ds-text-secondary)" };
  const hintStyle = { color: "var(--ds-text-tertiary)" };
  const isEditingBuiltin = editingDefinition
    ? isBuiltinExternalLink(editingDefinition)
    : false;

  return (
    <div className="flex flex-col gap-6">
      <header className="mb-1">
        <div className="flex flex-wrap items-start justify-between gap-x-6 gap-y-3">
          <div className="min-w-0">
            <div className="flex items-center gap-2">
              <SettingsPageTitle lead="外部" accent="链接" />
              <SettingsTopicHelpButton
                topicId={HELP_TOPIC_IDS.EXTERNAL_LINKS}
                ariaLabel="查看外部链接帮助说明"
              />
            </div>
            <p
              className="mt-1.5 max-w-[64ch] text-[13px] leading-5"
              style={{ color: "var(--ds-text-secondary)" }}
            >
              配置作品海报与详情中跳转到第三方平台的入口，仅做展示与跳转。
            </p>
          </div>
          <div className="flex shrink-0 items-center gap-2 pt-0.5">
            <Button
              ref={addButtonRef}
              type="primary"
              shape="round"
              icon={<Plus size={15} aria-hidden="true" />}
              data-testid="external-links-add-button"
              onClick={openCreate}
            >
              新增
            </Button>
          </div>
        </div>
      </header>

      <SettingsSection
        title="已配置平台"
        description="拖动左侧手柄或使用更多菜单调整顺序；置顶项会优先出现在海报悬浮快捷栏中。"
        extra={
          <Button
            size="small"
            icon={<RotateCcw size={14} aria-hidden="true" />}
            onClick={handleReset}
          >
            恢复默认
          </Button>
        }
      >
        {error && (
          <p
            className="mb-2 text-[13px] leading-5"
            style={{ color: token.colorWarning }}
          >
            {error}
          </p>
        )}
        {sorted.length === 0 ? (
          <CompactEmptyState testId="external-links-empty">
            当前没有启用或自定义的外部链接，可通过「恢复默认」还原内置平台。
          </CompactEmptyState>
        ) : (
          <SettingsPanel>
            <DndContext
              sensors={sensors}
              collisionDetection={closestCenter}
              onDragEnd={handleDragEnd}
            >
              <SortableContext
                items={sorted.map((item) => item.id)}
                strategy={verticalListSortingStrategy}
              >
                {sorted.map((definition, index) => (
                  <SortableLinkRow
                    key={definition.id}
                    definition={definition}
                    index={index}
                    total={sorted.length}
                    onToggleEnabled={(enabled) =>
                      handleToggle(definition, enabled)
                    }
                    onTogglePin={() => handleTogglePin(definition)}
                    onMove={(offset) => move(index, offset)}
                    onEdit={(trigger) => openEdit(definition, trigger)}
                    onDelete={() => handleDelete(definition)}
                  />
                ))}
              </SortableContext>
            </DndContext>
          </SettingsPanel>
        )}
      </SettingsSection>

      <SettingsSection
        title="存储与同步"
        description="如实说明当前实现的数据位置。"
      >
        <SettingsPanel className="px-5">
          <SettingsRow
            align="start"
            title="仅保存在当前浏览器"
            description={
              <span className="break-all">
                配置写入 localStorage（key：{EXTERNAL_LINKS_STORAGE_KEY}，版本化），不会上传服务器，
                也不会跨设备同步；清除浏览器数据或更换设备后会回到默认配置。
                后端 SETTING_KEYS 未新增外部链接键，因此没有服务端持久化。
              </span>
            }
          />
          <SettingsRow
            align="start"
            title="不依赖账号与数据源授权"
            description="链接跳转无需 Bangumi 登录，未授权的平台仍可使用；外部链接不会成为数据源或 Agent 工具。"
          />
        </SettingsPanel>
      </SettingsSection>

      <Modal
        open={editorOpen}
        centered
        destroyOnHidden
        width={600}
        title={
          editingId === "new"
            ? "新增外部链接"
            : `编辑 ${editingDefinition?.name ?? ""}`
        }
        onCancel={requestCloseEditor}
        styles={{
          body: { maxHeight: "72dvh", overflowY: "auto" },
        }}
        footer={
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              {editingDefinition && !isEditingBuiltin && (
                <Button
                  danger
                  type="text"
                  icon={<Trash2 size={14} aria-hidden="true" />}
                  onClick={() => handleDelete(editingDefinition)}
                >
                  删除
                </Button>
              )}
            </div>
            <div className="flex items-center gap-2">
              <Button onClick={requestCloseEditor}>取消</Button>
              <Button type="primary" disabled={!canSave} onClick={saveDraft}>
                保存
              </Button>
            </div>
          </div>
        }
      >
        {confirmDiscard && (
          <div
            role="alert"
            data-testid="external-link-discard-confirm"
            className="mb-4 flex flex-wrap items-center justify-between gap-2 rounded-xl border px-3.5 py-2.5 text-[13px]"
            style={{
              borderColor: "var(--ds-accent-border)",
              background: "var(--ds-surface-sunken)",
              color: "var(--ds-text-primary)",
            }}
          >
            <span>有未保存的修改，确定放弃草稿并关闭吗？</span>
            <div className="flex shrink-0 items-center gap-2">
              <Button size="small" onClick={() => setConfirmDiscard(false)}>
                继续编辑
              </Button>
              <Button
                size="small"
                danger
                data-testid="external-link-discard-yes"
                onClick={forceCloseEditor}
              >
                放弃修改
              </Button>
            </div>
          </div>
        )}

        <div className="space-y-4">
          <div>
            <label
              className={fieldLabelClass}
              style={fieldLabelStyle}
              htmlFor="external-link-name"
            >
              平台名称
            </label>
            <Input
              id="external-link-name"
              value={draft.name}
              maxLength={40}
              placeholder="例如：MangaUP!"
              onChange={(event) => {
                setConfirmDiscard(false);
                setDraft({ ...draft, name: event.target.value });
              }}
            />
          </div>

          <div>
            <span className={fieldLabelClass} style={fieldLabelStyle}>
              适用媒体类型
            </span>
            <Select
              mode="multiple"
              allowClear
              className="w-full"
              placeholder="不选择 = 适用于全部类型"
              value={draft.mediaTypes}
              options={MEDIA_TYPE_OPTIONS}
              onChange={(value) => {
                setConfirmDiscard(false);
                setDraft({ ...draft, mediaTypes: value as MediaType[] });
              }}
            />
          </div>

          <div>
            <span className={fieldLabelClass} style={fieldLabelStyle}>
              链接方式
            </span>
            <Radio.Group
              value={draft.mode}
              onChange={(event) => {
                setConfirmDiscard(false);
                setDraft({
                  ...draft,
                  mode: event.target.value as ExternalLinkMode,
                });
              }}
            >
              <Radio.Button value="search">搜索（按标题）</Radio.Button>
              <Radio.Button value="direct">直达（按外部 id）</Radio.Button>
            </Radio.Group>
          </div>

          <div>
            <label
              className={fieldLabelClass}
              style={fieldLabelStyle}
              htmlFor="external-link-template"
            >
              URL 模板（必须 https://）
            </label>
            <Input.TextArea
              ref={mainTemplateRef}
              id="external-link-template"
              autoSize={{ minRows: 2, maxRows: 4 }}
              className="font-mono"
              value={draft.urlTemplate}
              placeholder="https://example.com/search?q={title}"
              onFocus={() => setActiveTemplateField("urlTemplate")}
              onChange={(event) => {
                setConfirmDiscard(false);
                setDraft({ ...draft, urlTemplate: event.target.value });
              }}
            />
            {draft.urlTemplate.trim() && !primaryTemplate.ok && (
              <p
                className="mt-1 text-[12px] leading-5"
                style={{ color: token.colorError }}
              >
                {primaryTemplate.error}
              </p>
            )}
          </div>

          <div>
            <span className={fieldLabelClass} style={fieldLabelStyle}>
              点击插入可用变量
            </span>
            <div className="flex flex-wrap gap-1.5">
              {EXTERNAL_LINK_VARIABLES.map((variable) => (
                <button
                  key={variable}
                  type="button"
                  data-testid={`external-link-var-${variable}`}
                  onClick={() => insertVariable(variable)}
                  className="inline-flex cursor-pointer items-center rounded-md border px-2 py-0.5 font-mono text-[12px] transition-colors hover:bg-(--surface-hover) focus-visible:outline-2 focus-visible:outline-offset-2"
                  style={{
                    borderColor: "var(--border-subtle)",
                    background: "var(--ds-surface-sunken)",
                    color: "var(--ds-text-primary)",
                  }}
                >
                  {`{${variable}}`}
                </button>
              ))}
            </div>
            <p className="mt-1.5 text-[12px] leading-5" style={hintStyle}>
              变量值会被整体 URL 编码，仅可出现在路径或查询参数中；{`{website}`} 只能单独作为完整模板。
            </p>
          </div>

          {draft.mode === "direct" && (
            <AdvancedSettingsDisclosure
              title="搜索回退设置（可选）"
              defaultOpen={draft.searchUrlTemplate.trim().length > 0}
            >
              <label
                className={fieldLabelClass}
                style={fieldLabelStyle}
                htmlFor="external-link-search-template"
              >
                缺少外部 id 时的搜索回退模板
              </label>
              <Input.TextArea
                ref={fallbackTemplateRef}
                id="external-link-search-template"
                autoSize={{ minRows: 1, maxRows: 3 }}
                className="font-mono"
                value={draft.searchUrlTemplate}
                placeholder="https://example.com/search?q={title}"
                onFocus={() => setActiveTemplateField("searchUrlTemplate")}
                onChange={(event) => {
                  setConfirmDiscard(false);
                  setDraft({ ...draft, searchUrlTemplate: event.target.value });
                }}
              />
              <p className="mt-1 text-[12px] leading-5" style={hintStyle}>
                留空则该作品缺少外部 id 时不生成链接；填写后降级为「搜索」链接，而不是伪造直达链接。
              </p>
              {draft.searchUrlTemplate.trim() && !fallbackTemplate.ok && (
                <p
                  className="mt-1 text-[12px] leading-5"
                  style={{ color: token.colorError }}
                >
                  {fallbackTemplate.error}
                </p>
              )}
            </AdvancedSettingsDisclosure>
          )}

          <div
            className="rounded-xl border p-3.5"
            style={{
              borderColor: "var(--border-subtle)",
              background: "var(--ds-surface-sunken)",
            }}
          >
            <p
              className="mb-1.5 text-[13px] font-medium"
              style={{ color: "var(--ds-text-primary)" }}
            >
              实时预览
              <span className="ml-2 font-normal" style={hintStyle}>
                示例作品：{EXTERNAL_LINK_PREVIEW_CONTEXT.title}（
                {EXTERNAL_LINK_PREVIEW_CONTEXT.year}）
              </span>
            </p>
            {preview ? (
              <div className="space-y-1">
                <Tag color={preview.mode === "direct" ? "green" : "orange"}>
                  {preview.mode === "direct" ? "直达" : "搜索"}
                </Tag>
                <a
                  href={preview.href}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="block break-all font-mono text-[12px] leading-5 underline"
                  style={{ color: token.colorLink }}
                >
                  {preview.href}
                </a>
              </div>
            ) : (
              <p className="text-[12px] leading-5" style={hintStyle}>
                当前模板在该示例作品上不会生成链接（模板无效或缺少必需变量）。
              </p>
            )}
          </div>
        </div>
      </Modal>
    </div>
  );
}
