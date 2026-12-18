"use client";

import {
  type ChangeEvent,
  type FormEvent,
  type MouseEvent,
  useEffect,
  useState,
} from "react";
import { useRouter } from "next/navigation";
import {
  App,
  Button,
  Checkbox,
  Input,
  Segmented,
  Select,
  Spin,
  theme,
} from "antd";
import {
  ConsoleCard,
  ConsolePageHeader,
  ConsoleScrollPage,
} from "../AIConsole/ConsolePage";
import { createConsoleId } from "../AIConsole/consoleStorage";
import { PERSONALIZATION_PATH } from "../AIConsole/nav";
import { loadStylePreferences, saveStylePreferences } from "./storage";
import {
  useIsClientHydrated,
  useStylePreferences,
} from "./useStylePreferences";
import {
  DEFAULT_STYLE_PROFILE_ID,
  STYLE_DEPTH_OPTIONS,
  STYLE_TONE_OPTIONS,
  type StyleDepth,
  type StylePreferences,
  type StyleProfile,
  type StyleTone,
} from "./types";

const NAME_MAX_LENGTH = 40;

type EditorTab = "simple" | "advanced";

interface StyleDraft {
  name: string;
  description: string;
  tone: StyleTone;
  depth: StyleDepth;
  customInstructions: string;
  rawOnly: boolean;
}

function createEmptyDraft(): StyleDraft {
  return {
    name: "",
    description: "",
    tone: "natural",
    depth: "normal",
    customInstructions: "",
    rawOnly: false,
  };
}

function draftFromProfile(profile: StyleProfile | null): StyleDraft {
  if (!profile) return createEmptyDraft();
  return {
    name: profile.name,
    description: profile.description,
    tone: profile.tone,
    depth: profile.depth,
    customInstructions: profile.customInstructions,
    rawOnly: profile.rawOnly,
  };
}

function isDraftChanged(draft: StyleDraft, baseline: StyleDraft): boolean {
  return (
    draft.name !== baseline.name ||
    draft.description !== baseline.description ||
    draft.tone !== baseline.tone ||
    draft.depth !== baseline.depth ||
    draft.customInstructions !== baseline.customInstructions ||
    draft.rawOnly !== baseline.rawOnly
  );
}

export type StyleEditorProps =
  | { mode: "create" }
  | { mode: "edit"; profileId: string };

/** 新建/编辑共用的风格编辑器入口。 */
export function StyleEditor(props: StyleEditorProps) {
  if (props.mode === "create") {
    return <StyleEditorForm mode="create" initialProfile={null} />;
  }
  return <StyleEditorLoader profileId={props.profileId} />;
}

function StyleEditorLoader({ profileId }: { profileId: string }) {
  const router = useRouter();
  const { message } = App.useApp();
  const hydrated = useIsClientHydrated();
  const { preferences, error } = useStylePreferences();
  const profile =
    preferences.customProfiles.find((item) => item.id === profileId) ?? null;

  useEffect(() => {
    if (error) message.error(error);
  }, [error, message]);

  useEffect(() => {
    if (!hydrated || profile) return;
    message.error("风格不存在或已被删除。");
    router.replace(PERSONALIZATION_PATH);
  }, [hydrated, message, profile, router]);

  if (!hydrated || !profile) {
    return (
      <div className="flex h-full items-center justify-center">
        <Spin />
      </div>
    );
  }

  return (
    <StyleEditorForm key={profile.id} mode="edit" initialProfile={profile} />
  );
}

interface StyleEditorFormProps {
  mode: "create" | "edit";
  initialProfile: StyleProfile | null;
}

function StyleEditorForm({ mode, initialProfile }: StyleEditorFormProps) {
  const { token } = theme.useToken();
  const { message, modal } = App.useApp();
  const router = useRouter();

  const [draft, setDraft] = useState<StyleDraft>(() =>
    draftFromProfile(initialProfile),
  );
  const [baseline] = useState<StyleDraft>(() =>
    draftFromProfile(initialProfile),
  );
  const [tab, setTab] = useState<EditorTab>("simple");
  const [nameError, setNameError] = useState<string | null>(null);

  const dirty = isDraftChanged(draft, baseline);

  const updateDraft = (patch: Partial<StyleDraft>) => {
    setDraft((previous) => ({ ...previous, ...patch }));
  };

  const handleNameChange = (event: ChangeEvent<HTMLInputElement>) => {
    updateDraft({ name: event.target.value });
    if (nameError) setNameError(null);
  };

  const goBackToList = () => {
    router.push(PERSONALIZATION_PATH);
  };

  const requestLeave = () => {
    if (!dirty) {
      goBackToList();
      return;
    }
    modal.confirm({
      title: "放弃未保存的修改？",
      content: "当前修改尚未保存，离开后不会保留。",
      okText: "离开",
      cancelText: "取消",
      onOk: goBackToList,
    });
  };

  const handleBackClick = (event: MouseEvent<HTMLAnchorElement>) => {
    event.preventDefault();
    requestLeave();
  };

  const handleSubmit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const name = draft.name.trim();
    if (!name) {
      setNameError("请输入风格名称。");
      return;
    }
    setNameError(null);

    const { preferences } = loadStylePreferences();
    const now = new Date().toISOString();
    let next: StylePreferences;

    if (mode === "create") {
      const profile: StyleProfile = {
        id: createConsoleId("style"),
        name,
        description: draft.description.trim(),
        tone: draft.tone,
        depth: draft.depth,
        customInstructions: draft.customInstructions,
        rawOnly: draft.rawOnly,
        createdAt: now,
        updatedAt: now,
      };
      next = {
        ...preferences,
        customProfiles: [...preferences.customProfiles, profile],
      };
    } else {
      const targetId = initialProfile?.id;
      if (
        !targetId ||
        !preferences.customProfiles.some((item) => item.id === targetId)
      ) {
        message.error("风格不存在或已被删除。");
        return;
      }
      next = {
        ...preferences,
        customProfiles: preferences.customProfiles.map((profile) =>
          profile.id === targetId
            ? {
                ...profile,
                name,
                description: draft.description.trim(),
                tone: draft.tone,
                depth: draft.depth,
                customInstructions: draft.customInstructions,
                rawOnly: draft.rawOnly,
                updatedAt: now,
              }
            : profile,
        ),
      };
    }

    const write = saveStylePreferences(next);
    if (!write.ok) {
      message.error(write.error ?? "保存失败，配置未能保存。");
      return;
    }
    router.push(PERSONALIZATION_PATH);
  };

  const handleDelete = () => {
    const targetId = initialProfile?.id;
    if (!targetId) return;
    modal.confirm({
      title: "删除这个风格？",
      content: "删除后无法恢复。",
      okText: "删除",
      okButtonProps: { danger: true },
      cancelText: "取消",
      onOk: () => {
        const { preferences } = loadStylePreferences();
        const next: StylePreferences = {
          ...preferences,
          activeProfileId:
            preferences.activeProfileId === targetId
              ? DEFAULT_STYLE_PROFILE_ID
              : preferences.activeProfileId,
          customProfiles: preferences.customProfiles.filter(
            (profile) => profile.id !== targetId,
          ),
        };
        const write = saveStylePreferences(next);
        if (!write.ok) {
          message.error(write.error ?? "删除失败，配置未能保存。");
          return;
        }
        router.push(PERSONALIZATION_PATH);
      },
    });
  };

  const tabButtonStyle = (active: boolean) => ({
    borderColor: active ? token.colorPrimary : "transparent",
    color: active ? token.colorPrimary : "var(--text-secondary)",
    fontWeight: active ? 600 : 400,
  });

  return (
    <ConsoleScrollPage width="standard">
      <ConsolePageHeader
        back={{
          href: PERSONALIZATION_PATH,
          label: "个性化与回复风格",
          onClick: handleBackClick,
        }}
        title={mode === "create" ? "新建风格" : "编辑风格"}
        subtitle="自定义 AI 的回复方式与交流习惯"
      />

      <form onSubmit={handleSubmit}>
        <ConsoleCard>
          <div className="flex flex-col gap-5">
            <div>
              <label
                htmlFor="style-name-input"
                className="mb-1.5 block text-sm font-medium"
                style={{ color: "var(--text-primary)" }}
              >
                风格名称
              </label>
              <Input
                id="style-name-input"
                data-testid="style-name-input"
                maxLength={NAME_MAX_LENGTH}
                value={draft.name}
                status={nameError ? "error" : undefined}
                aria-invalid={nameError ? true : undefined}
                aria-describedby={nameError ? "style-name-error" : undefined}
                onChange={handleNameChange}
                placeholder="例如：日常闲聊助手"
              />
              {nameError && (
                <p
                  id="style-name-error"
                  role="alert"
                  className="mt-1 text-xs"
                  style={{ color: token.colorError }}
                >
                  {nameError}
                </p>
              )}
            </div>

            <div>
              <label
                htmlFor="style-desc-input"
                className="mb-1.5 block text-sm font-medium"
                style={{ color: "var(--text-primary)" }}
              >
                风格描述
              </label>
              <Input
                id="style-desc-input"
                data-testid="style-desc-input"
                value={draft.description}
                onChange={(event) =>
                  updateDraft({ description: event.target.value })
                }
                placeholder="选填，仅用于列表展示"
              />
            </div>

            <div
              role="tablist"
              aria-label="编辑模式"
              className="flex gap-6 border-b"
              style={{ borderColor: "var(--border-subtle)" }}
            >
              <button
                type="button"
                role="tab"
                id="style-tab-simple"
                aria-selected={tab === "simple"}
                aria-controls="style-panel-simple"
                data-testid="style-tab-simple"
                onClick={() => setTab("simple")}
                className="min-h-10 border-b-2 px-0.5 pb-2 text-sm transition-colors focus-visible:outline-2 focus-visible:outline-offset-2"
                style={tabButtonStyle(tab === "simple")}
              >
                简单编辑
              </button>
              <button
                type="button"
                role="tab"
                id="style-tab-advanced"
                aria-selected={tab === "advanced"}
                aria-controls="style-panel-advanced"
                data-testid="style-tab-advanced"
                onClick={() => setTab("advanced")}
                className="min-h-10 border-b-2 px-0.5 pb-2 text-sm transition-colors focus-visible:outline-2 focus-visible:outline-offset-2"
                style={tabButtonStyle(tab === "advanced")}
              >
                高级自定义
              </button>
            </div>

            {tab === "simple" ? (
              <div
                role="tabpanel"
                id="style-panel-simple"
                aria-labelledby="style-tab-simple"
                className="space-y-5"
              >
                <div>
                  <div
                    className="mb-1.5 text-sm font-medium"
                    style={{ color: "var(--text-primary)" }}
                  >
                    交流风格
                  </div>
                  <Select
                    data-testid="style-tone-select"
                    className="w-full"
                    value={draft.tone}
                    options={[...STYLE_TONE_OPTIONS]}
                    onChange={(value: StyleTone) =>
                      updateDraft({ tone: value })
                    }
                  />
                </div>
                <div>
                  <div
                    className="mb-1.5 text-sm font-medium"
                    style={{ color: "var(--text-primary)" }}
                  >
                    详细程度
                  </div>
                  <Segmented
                    data-testid="style-depth-segmented"
                    value={draft.depth}
                    options={[...STYLE_DEPTH_OPTIONS]}
                    onChange={(value) =>
                      updateDraft({ depth: value as StyleDepth })
                    }
                  />
                </div>
                <p
                  className="text-xs leading-5"
                  style={{ color: "var(--text-secondary)" }}
                >
                  用预设选项即可表达回复偏好，需要更细的控制时切换到高级自定义。
                </p>
              </div>
            ) : (
              <div
                role="tabpanel"
                id="style-panel-advanced"
                aria-labelledby="style-tab-advanced"
                className="space-y-4"
              >
                <div>
                  <label
                    htmlFor="style-advanced-input"
                    className="mb-1.5 block text-sm font-medium"
                    style={{ color: "var(--text-primary)" }}
                  >
                    自定义指令
                  </label>
                  <Input.TextArea
                    id="style-advanced-input"
                    data-testid="style-advanced-input"
                    rows={7}
                    value={draft.customInstructions}
                    onChange={(event) =>
                      updateDraft({ customInstructions: event.target.value })
                    }
                    placeholder="例如：回答时先给出结论，再补充必要的解释。"
                  />
                </div>
                <Checkbox
                  data-testid="style-raw-only"
                  checked={draft.rawOnly}
                  onChange={(event) =>
                    updateDraft({ rawOnly: event.target.checked })
                  }
                >
                  完全自定义，不叠加简单模式的预设规则
                </Checkbox>
              </div>
            )}
          </div>
        </ConsoleCard>

        <div className="mt-6 flex flex-wrap items-center justify-between gap-3">
          <div>
            {mode === "edit" && (
              <Button
                danger
                type="text"
                data-testid="style-delete-button"
                onClick={handleDelete}
              >
                删除
              </Button>
            )}
          </div>
          <div className="flex items-center gap-2">
            <Button data-testid="style-cancel-button" onClick={requestLeave}>
              取消
            </Button>
            <Button
              type="primary"
              htmlType="submit"
              data-testid="style-save-button"
            >
              保存风格
            </Button>
          </div>
        </div>
      </form>
    </ConsoleScrollPage>
  );
}
