"use client";

/**
 * 激活风格的 Snapshot 编译。
 *
 * 只把本地风格配置编译为提示词指令文本，不接入聊天请求、模型参数或
 * 任何 payload 组装逻辑；调用方负责决定何时使用。
 *
 * 注意：Run 契约目前没有风格字段，生产代码尚无调用方；在接入对话之前，
 * 个性化页面必须把选择标注为“已保存（尚未应用于对话）”，不得声称已生效。
 */

import { loadStylePreferences } from "./storage";
import {
  DEFAULT_STYLE_PROFILE_ID,
  DEPTH_INSTRUCTIONS,
  TONE_INSTRUCTIONS,
  getBuiltinStyleProfile,
  type StylePreferences,
  type StyleProfile,
} from "./types";

export interface StyleSnapshot {
  profileId: string;
  profileName: string;
  source: "builtin" | "custom";
  instructions: string;
}

function compileCustomInstructions(profile: StyleProfile): string {
  const customInstructions = profile.customInstructions.trim();
  if (profile.rawOnly) return customInstructions;

  const parts = [
    TONE_INSTRUCTIONS[profile.tone],
    DEPTH_INSTRUCTIONS[profile.depth],
  ];
  if (customInstructions) parts.push(customInstructions);
  return parts.join("\n");
}

/** 将当前配置编译为激活风格快照；系统默认或激活项无效时返回 null。 */
export function compileStyleSnapshot(
  preferences: StylePreferences,
): StyleSnapshot | null {
  const builtin = getBuiltinStyleProfile(preferences.activeProfileId);
  if (builtin) {
    if (builtin.id === DEFAULT_STYLE_PROFILE_ID) return null;
    return {
      profileId: builtin.id,
      profileName: builtin.name,
      source: "builtin",
      instructions: builtin.baseInstruction,
    };
  }

  const customProfile = preferences.customProfiles.find(
    (profile) => profile.id === preferences.activeProfileId,
  );
  if (!customProfile) return null;

  return {
    profileId: customProfile.id,
    profileName: customProfile.name,
    source: "custom",
    instructions: compileCustomInstructions(customProfile),
  };
}

/** 读取本地配置并编译当前激活风格的快照。 */
export function getActiveStyleSnapshot(): StyleSnapshot | null {
  return compileStyleSnapshot(loadStylePreferences().preferences);
}
