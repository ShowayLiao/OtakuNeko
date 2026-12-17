"use client";

import { Button, Input, Radio, Select, Tag, message, theme } from "antd";
import { ArrowDown, ArrowUp, Pencil, Plus, RotateCcw, Trash2 } from "lucide-react";
import { useMemo, useState } from "react";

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
import {
  CompactEmptyState,
  SettingsRow,
  SettingsSection,
  SettingsSwitch,
} from "./components/SettingsPrimitives";

interface LinkDraft {
  name: string;
  mediaTypes: MediaType[];
  mode: ExternalLinkMode;
  urlTemplate: string;
  searchUrlTemplate: string;
}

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

function mediaTypesLabel(definition: ExternalLinkDefinition): string {
  return definition.mediaTypes.length === 0
    ? "全部类型"
    : definition.mediaTypes.map(mediaTypeLabel).join("、");
}

const MEDIA_TYPE_OPTIONS = MEDIA_TYPES.map((type) => ({
  value: type,
  label: mediaTypeLabel(type),
}));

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

  /** 正在编辑的链接 id；`null` = 未打开编辑器。 */
  const [editingId, setEditingId] = useState<string | null>(null);
  const [draft, setDraft] = useState<LinkDraft>(emptyDraft);

  const sorted = useMemo(
    () => [...links].sort((a, b) => a.order - b.order),
    [links],
  );

  const editingDefinition = useMemo(
    () => sorted.find((link) => link.id === editingId) ?? null,
    [sorted, editingId],
  );
  const editorOpen = editingId !== null;

  const report = (result: { ok: boolean; error: string | null }, successText?: string) => {
    if (!result.ok) {
      message.error(result.error ?? "操作失败，请重试。");
      return false;
    }
    if (successText) message.success(successText);
    return true;
  };

  const openCreate = () => {
    setDraft(emptyDraft());
    setEditingId("new");
  };

  const openEdit = (definition: ExternalLinkDefinition) => {
    setDraft(draftFromDefinition(definition));
    setEditingId(definition.id);
  };

  const closeEditor = () => setEditingId(null);

  const move = (index: number, offset: -1 | 1) => {
    const ids = sorted.map((link) => link.id);
    const target = index + offset;
    if (target < 0 || target >= ids.length) return;
    [ids[index], ids[target]] = [ids[target], ids[index]];
    report(reorder(ids));
  };

  const handleToggle = (definition: ExternalLinkDefinition, enabled: boolean) => {
    report(toggle(definition.id, enabled));
  };

  const handleDelete = (definition: ExternalLinkDefinition) => {
    if (isBuiltinExternalLink(definition)) return;
    if (!window.confirm(`删除自定义平台「${definition.name}」？`)) return;
    report(remove(definition.id), "已删除自定义平台。");
    if (editingId === definition.id) closeEditor();
  };

  const handleReset = () => {
    if (!window.confirm("恢复默认外部链接配置？自定义平台与模板修改将丢失。")) return;
    report(resetDefaults(), "已恢复默认外部链接配置。");
    closeEditor();
  };

  const primaryTemplate = validateExternalLinkTemplate(draft.urlTemplate);
  const fallbackTemplate =
    draft.mode === "direct" && draft.searchUrlTemplate.trim()
      ? validateExternalLinkTemplate(draft.searchUrlTemplate)
      : { ok: true, error: null as string | null };
  const canSave = primaryTemplate.ok && fallbackTemplate.ok && draft.name.trim().length > 0;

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
          draft.mode === "direct" ? draft.searchUrlTemplate.trim() || undefined : undefined,
      });
      if (report(result, "已新增自定义平台。")) closeEditor();
      return;
    }
    if (!editingDefinition) return;
    const result = update(editingDefinition.id, {
      name: draft.name.trim(),
      mediaTypes: draft.mediaTypes,
      mode: draft.mode,
      urlTemplate: draft.urlTemplate.trim(),
      searchUrlTemplate:
        draft.mode === "direct" ? draft.searchUrlTemplate.trim() || undefined : undefined,
    });
    if (report(result, "已保存外部链接配置。")) closeEditor();
  };

  const fieldLabelClass = "mb-1.5 block text-[13px] leading-5";
  const fieldLabelStyle = { color: token.colorTextSecondary };
  const hintStyle = { color: token.colorTextTertiary };

  return (
    <div className="flex flex-col gap-8">
      <SettingsSection
        title="已配置平台"
        description="外部链接只做展示与跳转，不会抓取数据、同步收藏或授予 Agent 任何权限。"
        extra={
          <>
            <Button icon={<Plus size={15} />} onClick={openCreate}>
              新增平台
            </Button>
            <Button icon={<RotateCcw size={15} />} onClick={handleReset}>
              恢复默认
            </Button>
          </>
        }
      >
        {error && (
          <p className="mb-2 text-[13px] leading-5" style={{ color: token.colorWarning }}>
            {error}
          </p>
        )}
        {sorted.length === 0 ? (
          <CompactEmptyState testId="external-links-empty">
            当前没有启用或自定义的外部链接，可通过「恢复默认」还原内置平台。
          </CompactEmptyState>
        ) : (
          <div>
            {sorted.map((definition, index) => (
              <SettingsRow
                key={definition.id}
                align="start"
                title={
                  <span className="flex flex-wrap items-center gap-1.5">
                    <span className="font-medium">{definition.name}</span>
                    <Tag color={isBuiltinExternalLink(definition) ? "default" : "blue"}>
                      {isBuiltinExternalLink(definition) ? "内置" : "自定义"}
                    </Tag>
                    <Tag color={definition.mode === "direct" ? "green" : "orange"}>
                      {definition.mode === "direct" ? "直达" : "搜索"}
                    </Tag>
                    {definition.pinned && <Tag color="purple">海报置顶</Tag>}
                  </span>
                }
                description={
                  <div className="space-y-1">
                    <p className="break-all font-mono text-[12px] leading-5">
                      {definition.urlTemplate}
                    </p>
                    {definition.searchUrlTemplate && (
                      <p className="break-all font-mono text-[12px] leading-5" style={hintStyle}>
                        搜索回退：{definition.searchUrlTemplate}
                      </p>
                    )}
                    <p style={hintStyle}>适用类型：{mediaTypesLabel(definition)}</p>
                  </div>
                }
                control={
                  <>
                    <SettingsSwitch
                      aria-label={`${definition.enabled ? "禁用" : "启用"} ${definition.name}`}
                      checked={definition.enabled}
                      onChange={(checked) => handleToggle(definition, checked)}
                    />
                    <Button
                      size="small"
                      type="text"
                      icon={<ArrowUp size={15} />}
                      aria-label={`上移 ${definition.name}`}
                      disabled={index === 0}
                      onClick={() => move(index, -1)}
                    />
                    <Button
                      size="small"
                      type="text"
                      icon={<ArrowDown size={15} />}
                      aria-label={`下移 ${definition.name}`}
                      disabled={index === sorted.length - 1}
                      onClick={() => move(index, 1)}
                    />
                    <Button
                      size="small"
                      type="text"
                      icon={<Pencil size={15} />}
                      aria-label={`编辑 ${definition.name}`}
                      onClick={() => openEdit(definition)}
                    />
                    {!isBuiltinExternalLink(definition) && (
                      <Button
                        size="small"
                        type="text"
                        danger
                        icon={<Trash2 size={15} />}
                        aria-label={`删除 ${definition.name}`}
                        onClick={() => handleDelete(definition)}
                      />
                    )}
                  </>
                }
              />
            ))}
          </div>
        )}
      </SettingsSection>

      {editorOpen && (
        <SettingsSection
          title={editingId === "new" ? "新增平台" : `编辑 ${editingDefinition?.name ?? ""}`}
          description="模板只能使用下方白名单变量；变量值会被 URL 编码，缺必需变量时不会生成链接。"
          extra={
            <>
              <Button onClick={closeEditor}>取消</Button>
              <Button type="primary" disabled={!canSave} onClick={saveDraft}>
                保存
              </Button>
            </>
          }
        >
          <div className="space-y-4">
            <div>
              <label className={fieldLabelClass} style={fieldLabelStyle} htmlFor="external-link-name">
                平台名称
              </label>
              <Input
                id="external-link-name"
                value={draft.name}
                maxLength={40}
                placeholder="例如：MangaUP!"
                onChange={(event) => setDraft({ ...draft, name: event.target.value })}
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
                onChange={(value) => setDraft({ ...draft, mediaTypes: value as MediaType[] })}
              />
            </div>

            <div>
              <span className={fieldLabelClass} style={fieldLabelStyle}>
                链接方式
              </span>
              <Radio.Group
                value={draft.mode}
                onChange={(event) =>
                  setDraft({ ...draft, mode: event.target.value as ExternalLinkMode })
                }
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
                id="external-link-template"
                autoSize={{ minRows: 2, maxRows: 4 }}
                className="font-mono"
                value={draft.urlTemplate}
                placeholder="https://example.com/search?q={title}"
                onChange={(event) => setDraft({ ...draft, urlTemplate: event.target.value })}
              />
              {draft.urlTemplate.trim() && !primaryTemplate.ok && (
                <p className="mt-1 text-[12px] leading-5" style={{ color: token.colorError }}>
                  {primaryTemplate.error}
                </p>
              )}
            </div>

            {draft.mode === "direct" && (
              <div>
                <label
                  className={fieldLabelClass}
                  style={fieldLabelStyle}
                  htmlFor="external-link-search-template"
                >
                  缺少外部 id 时的搜索回退（可选）
                </label>
                <Input
                  id="external-link-search-template"
                  className="font-mono"
                  value={draft.searchUrlTemplate}
                  placeholder="https://example.com/search?q={title}"
                  onChange={(event) =>
                    setDraft({ ...draft, searchUrlTemplate: event.target.value })
                  }
                />
                <p className="mt-1 text-[12px] leading-5" style={hintStyle}>
                  留空则该作品缺少外部 id 时不生成链接；填写后降级为「搜索」链接，而不是伪造直达链接。
                </p>
                {draft.searchUrlTemplate.trim() && !fallbackTemplate.ok && (
                  <p className="mt-1 text-[12px] leading-5" style={{ color: token.colorError }}>
                    {fallbackTemplate.error}
                  </p>
                )}
              </div>
            )}

            <div
              className="rounded-lg border p-3.5"
              style={{ borderColor: token.colorBorderSecondary }}
            >
              <p className="mb-1.5 text-[13px] font-medium" style={{ color: token.colorText }}>
                实时预览
                <span className="ml-2 font-normal" style={hintStyle}>
                  示例作品：{EXTERNAL_LINK_PREVIEW_CONTEXT.title}（{EXTERNAL_LINK_PREVIEW_CONTEXT.year}）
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
        </SettingsSection>
      )}

      <SettingsSection
        title="可用变量"
        description="变量在 URL 中会被整体 URL 编码，因此标题中的 / ? # & 等字符不会改变链接结构。"
      >
        <div className="flex flex-wrap gap-1.5">
          {EXTERNAL_LINK_VARIABLES.map((variable) => (
            <Tag key={variable} className="font-mono">
              {`{${variable}}`}
            </Tag>
          ))}
        </div>
        <p className="mt-2 text-[13px] leading-5" style={hintStyle}>
          变量只能出现在路径或查询参数中，不能用于协议或主机；{`{website}`} 只能单独作为完整模板。
        </p>
      </SettingsSection>

      <SettingsSection title="存储与同步" description="如实说明当前实现的数据位置。">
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
      </SettingsSection>
    </div>
  );
}
