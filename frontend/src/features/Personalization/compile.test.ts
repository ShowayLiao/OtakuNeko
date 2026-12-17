import { beforeEach, describe, expect, it } from "vitest";
import { compileStyleSnapshot, getActiveStyleSnapshot } from "./compile";
import { STYLE_PREFERENCES_KEY } from "./storage";
import {
  BUILTIN_STYLE_PROFILES,
  DEFAULT_STYLE_PROFILE_ID,
  DEPTH_INSTRUCTIONS,
  TONE_INSTRUCTIONS,
  type StylePreferences,
  type StyleProfile,
} from "./types";

function createPreferences(
  overrides: Partial<StylePreferences> = {},
): StylePreferences {
  return {
    schemaVersion: 1,
    activeProfileId: DEFAULT_STYLE_PROFILE_ID,
    customProfiles: [],
    ...overrides,
  };
}

function createCustomProfile(
  overrides: Partial<StyleProfile> = {},
): StyleProfile {
  return {
    id: "style_test",
    name: "测试风格",
    description: "用于单元测试的自定义风格",
    tone: "natural",
    depth: "normal",
    customInstructions: "",
    rawOnly: false,
    createdAt: "2026-01-01T00:00:00.000Z",
    updatedAt: "2026-01-01T00:00:00.000Z",
    ...overrides,
  };
}

beforeEach(() => {
  window.localStorage.clear();
});

describe("compileStyleSnapshot", () => {
  it("系统默认不产生风格快照", () => {
    expect(compileStyleSnapshot(createPreferences())).toBeNull();
  });

  it("内置风格使用固定基础规则", () => {
    for (const builtin of BUILTIN_STYLE_PROFILES) {
      if (builtin.id === DEFAULT_STYLE_PROFILE_ID) continue;

      const snapshot = compileStyleSnapshot(
        createPreferences({ activeProfileId: builtin.id }),
      );

      expect(snapshot).not.toBeNull();
      expect(snapshot?.profileId).toBe(builtin.id);
      expect(snapshot?.profileName).toBe(builtin.name);
      expect(snapshot?.source).toBe("builtin");
      expect(snapshot?.instructions).toBe(builtin.baseInstruction);
    }
  });

  it("自定义风格依次拼接语气规则、详细程度规则和自定义指令", () => {
    const profile = createCustomProfile({
      tone: "lively",
      depth: "deep",
      customInstructions: "  回答时给出一个生活化类比。  ",
    });

    const snapshot = compileStyleSnapshot(
      createPreferences({
        activeProfileId: profile.id,
        customProfiles: [profile],
      }),
    );

    expect(snapshot?.source).toBe("custom");
    expect(snapshot?.profileName).toBe(profile.name);
    expect(snapshot?.instructions).toBe(
      [
        TONE_INSTRUCTIONS.lively,
        DEPTH_INSTRUCTIONS.deep,
        "回答时给出一个生活化类比。",
      ].join("\n"),
    );
  });

  it("rawOnly 时只使用自定义指令", () => {
    const profile = createCustomProfile({
      tone: "direct",
      depth: "concise",
      rawOnly: true,
      customInstructions: "只输出关键结论，不解释过程。",
    });

    const snapshot = compileStyleSnapshot(
      createPreferences({
        activeProfileId: profile.id,
        customProfiles: [profile],
      }),
    );

    expect(snapshot?.instructions).toBe("只输出关键结论，不解释过程。");
    expect(snapshot?.instructions).not.toContain(
      TONE_INSTRUCTIONS.direct,
    );
    expect(snapshot?.instructions).not.toContain(
      DEPTH_INSTRUCTIONS.concise,
    );
  });

  it("空指令不产生多余空行", () => {
    const simpleProfile = createCustomProfile({
      id: "style_simple_empty",
      tone: "direct",
      depth: "concise",
    });
    const simpleSnapshot = compileStyleSnapshot(
      createPreferences({
        activeProfileId: simpleProfile.id,
        customProfiles: [simpleProfile],
      }),
    );
    expect(simpleSnapshot?.instructions).toBe(
      `${TONE_INSTRUCTIONS.direct}\n${DEPTH_INSTRUCTIONS.concise}`,
    );

    const rawOnlyProfile = createCustomProfile({
      id: "style_raw_empty",
      rawOnly: true,
    });
    const rawOnlySnapshot = compileStyleSnapshot(
      createPreferences({
        activeProfileId: rawOnlyProfile.id,
        customProfiles: [rawOnlyProfile],
      }),
    );
    expect(rawOnlySnapshot?.instructions).toBe("");
  });

  it("激活项不存在时返回 null", () => {
    expect(
      compileStyleSnapshot(createPreferences({ activeProfileId: "style_missing" })),
    ).toBeNull();
  });
});

describe("getActiveStyleSnapshot", () => {
  it("读取本地存储中的激活风格", () => {
    const profile = createCustomProfile({
      customInstructions: "先讲结论，再分点说明。",
    });
    window.localStorage.setItem(
      STYLE_PREFERENCES_KEY,
      JSON.stringify(
        createPreferences({
          activeProfileId: profile.id,
          customProfiles: [profile],
        }),
      ),
    );

    const snapshot = getActiveStyleSnapshot();

    expect(snapshot?.profileId).toBe(profile.id);
    expect(snapshot?.profileName).toBe(profile.name);
    expect(snapshot?.instructions).toContain("先讲结论，再分点说明。");
  });

  it("没有本地数据时回退系统默认", () => {
    expect(getActiveStyleSnapshot()).toBeNull();
  });

  it("本地数据损坏时回退系统默认", () => {
    window.localStorage.setItem(STYLE_PREFERENCES_KEY, "{not-json");
    expect(getActiveStyleSnapshot()).toBeNull();
  });
});
