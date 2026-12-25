"use client";

import { useEffect } from "react";
import { useRouter } from "next/navigation";
import { App, Button, theme } from "antd";
import { Plus } from "lucide-react";
import {
  ConsoleCard,
  ConsoleEmptyHint,
  ConsolePageHeader,
  ConsoleScrollPage,
  ConsoleSectionHeader,
} from "../AIConsole/ConsolePage";
import { PERSONALIZATION_PATH } from "../AIConsole/nav";
import { saveStylePreferences } from "./storage";
import { useStylePreferences } from "./useStylePreferences";
import {
  BUILTIN_STYLE_PROFILES,
  type StylePreferences,
  type StyleProfile,
} from "./types";

/** 「个性化与回复风格」列表页：内置分组 + 我的风格分组。 */
export function StyleGallery() {
  const { token } = theme.useToken();
  const { message } = App.useApp();
  const router = useRouter();
  const { preferences, error } = useStylePreferences();

  useEffect(() => {
    if (error) message.error(error);
  }, [error, message]);

  const activate = (profileId: string) => {
    if (preferences.activeProfileId === profileId) return;
    const next: StylePreferences = {
      ...preferences,
      activeProfileId: profileId,
    };
    const write = saveStylePreferences(next);
    if (!write.ok) {
      message.error(write.error ?? "激活风格失败，配置未能保存。");
    }
  };

  const openEditor = (profileId: string) => {
    router.push(
      `${PERSONALIZATION_PATH}/${encodeURIComponent(profileId)}/edit`,
    );
  };

  const openCreate = () => router.push(`${PERSONALIZATION_PATH}/new`);

  return (
    <ConsoleScrollPage width="wide">
      <ConsolePageHeader
        title="个性化与回复风格"
        subtitle="选择或创建你喜欢的 AI 交流方式"
      />

      <p
        data-testid="style-local-only-note"
        className="text-[13px] leading-5"
        style={{ color: "var(--text-secondary)" }}
      >
        风格配置只保存在本地；当前版本尚未应用于对话，不会改变 AI 的回复。
      </p>

      <div className="flex flex-col gap-8">
        <section>
          <ConsoleSectionHeader title="内置语气风格" meta="预设配置" />
          <div className="grid gap-3 lg:grid-cols-2">
            {BUILTIN_STYLE_PROFILES.map((builtin) => {
              const active = preferences.activeProfileId === builtin.id;
              return (
                <div
                  key={builtin.id}
                  data-testid={`style-card-${builtin.id}`}
                  className="h-full"
                >
                  <ConsoleCard
                    selected={active}
                    className="flex h-full items-start justify-between gap-4"
                    style={
                      active ? { background: "var(--surface-main)" } : undefined
                    }
                  >
                    <div className="min-w-0 flex-1">
                      <h3
                        className="text-sm font-semibold"
                        style={{ color: "var(--text-primary)" }}
                      >
                        {builtin.name}
                      </h3>
                      <p
                        className="mt-1 text-[13px] leading-5"
                        style={{ color: "var(--text-secondary)" }}
                      >
                        {builtin.description}
                      </p>
                    </div>
                    <Button
                      size="small"
                      className="shrink-0"
                      type={active ? "text" : "default"}
                      data-testid={`style-use-${builtin.id}`}
                      style={active ? { color: token.colorPrimaryText } : undefined}
                      onClick={() => activate(builtin.id)}
                    >
                      {active ? "已保存" : "使用"}
                    </Button>
                  </ConsoleCard>
                </div>
              );
            })}
          </div>
        </section>

        <section>
          <ConsoleSectionHeader
            title="我的风格"
            meta={
              <span data-testid="style-count">
                {preferences.customProfiles.length} 个自定义配置
              </span>
            }
            extra={
              <Button
                type="primary"
                data-testid="style-new-button"
                icon={<Plus size={16} aria-hidden="true" />}
                onClick={openCreate}
              >
                新建风格
              </Button>
            }
          />
          {preferences.customProfiles.length === 0 ? (
            <ConsoleEmptyHint testId="style-empty">
              暂无自定义风格
            </ConsoleEmptyHint>
          ) : (
            <div className="grid gap-3 lg:grid-cols-2">
              {preferences.customProfiles.map((profile) => (
                <CustomStyleCard
                  key={profile.id}
                  profile={profile}
                  active={preferences.activeProfileId === profile.id}
                  onActivate={() => activate(profile.id)}
                  onEdit={() => openEditor(profile.id)}
                />
              ))}
            </div>
          )}
        </section>
      </div>
    </ConsoleScrollPage>
  );
}

interface CustomStyleCardProps {
  profile: StyleProfile;
  active: boolean;
  onActivate: () => void;
  onEdit: () => void;
}

function CustomStyleCard({
  profile,
  active,
  onActivate,
  onEdit,
}: CustomStyleCardProps) {
  const { token } = theme.useToken();

  return (
    <div data-testid={`style-card-${profile.id}`} className="h-full">
      <ConsoleCard
        selected={active}
        className="flex h-full items-start justify-between gap-4"
        style={active ? { background: "var(--surface-main)" } : undefined}
      >
        <div className="min-w-0 flex-1">
          <h3
            className="text-sm font-semibold"
            style={{ color: "var(--text-primary)" }}
          >
            {profile.name}
          </h3>
          {profile.description && (
            <p
              className="mt-1 text-[13px] leading-5"
              style={{ color: "var(--text-secondary)" }}
            >
              {profile.description}
            </p>
          )}
        </div>
        <div className="flex shrink-0 items-center gap-1">
          <Button
            size="small"
            type={active ? "text" : "default"}
            data-testid={`style-use-${profile.id}`}
            style={active ? { color: token.colorPrimaryText } : undefined}
            onClick={onActivate}
          >
            {active ? "已保存" : "使用"}
          </Button>
          <Button
            size="small"
            data-testid={`style-edit-${profile.id}`}
            onClick={onEdit}
          >
            编辑
          </Button>
        </div>
      </ConsoleCard>
    </div>
  );
}
