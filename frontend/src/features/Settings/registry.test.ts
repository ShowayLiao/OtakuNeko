import { describe, expect, it } from "vitest";
import { settingsGroups, settingsSections } from "./nav";
import {
  SETTINGS_REGISTRY,
  SETTINGS_REGISTRY_BY_ID,
  SETTINGS_TARGET_IDS,
  TARGET_ID_PATTERN,
  canAiDraftEdit,
  getOpenableSettingsTargetIds,
  getRegistryEntryForSection,
  getSettingsTarget,
  isRegisteredTargetId,
} from "./registry";

describe("settings target_id registry (RFC-67 §1.2)", () => {
  it("keeps all target_id entries unique and format-compliant", () => {
    const ids = SETTINGS_REGISTRY.map((entry) => entry.targetId);
    expect(new Set(ids).size).toBe(ids.length);
    for (const id of ids) {
      expect(id).toMatch(TARGET_ID_PATTERN);
    }
    expect(SETTINGS_REGISTRY_BY_ID.size).toBe(SETTINGS_REGISTRY.length);
  });

  it("registers every SETTINGS_TARGET_IDS constant without orphans", () => {
    const constantIds = Object.values(SETTINGS_TARGET_IDS);
    expect(new Set(constantIds).size).toBe(constantIds.length);
    for (const id of constantIds) {
      expect(isRegisteredTargetId(id)).toBe(true);
      expect(getSettingsTarget(id)?.targetId).toBe(id);
    }
    expect(SETTINGS_REGISTRY.length).toBe(constantIds.length);
  });

  it("enforces two-way consistency between settingsGroups and SETTINGS_REGISTRY", () => {
    // 遗漏守卫：每个 nav section 必须已登记，且分组/可用性/路由/feature 完全一致。
    for (const section of settingsSections) {
      const byTargetId = getSettingsTarget(section.targetId);
      expect(byTargetId, `missing registry entry for ${section.targetId}`).not.toBeNull();
      expect(byTargetId?.kind).toBe("section");
      expect(byTargetId?.sectionId).toBe(section.id);
      expect(byTargetId?.group).toBe(section.group);
      expect(byTargetId?.availability).toBe(section.availability);
      expect(byTargetId?.route).toBe(section.href);
      expect(byTargetId?.feature).toBe(section.feature);

      const bySection = getRegistryEntryForSection(section.id);
      expect(bySection?.targetId).toBe(section.targetId);
    }

    // 反向守卫：每个 section 类型注册项都必须在 settingsGroups 中存在。
    const registrySections = SETTINGS_REGISTRY.filter((entry) => entry.kind === "section");
    expect(registrySections.length).toBe(settingsSections.length);
    const navIds = new Set(settingsSections.map((section) => section.id));
    for (const entry of registrySections) {
      expect(navIds.has(entry.sectionId)).toBe(true);
    }
  });

  it("keeps parentTargetId references valid and aligned to the same group", () => {
    for (const entry of SETTINGS_REGISTRY) {
      if (!entry.parentTargetId) continue;
      const parent = getSettingsTarget(entry.parentTargetId);
      expect(parent, `missing parent ${entry.parentTargetId} for ${entry.targetId}`).not.toBeNull();
      expect(parent?.group).toBe(entry.group);
    }
  });

  it("keeps the 5-group structure with extensions and account groups", () => {
    expect(settingsGroups.map((group) => group.id)).toEqual([
      "general",
      "ai",
      "extensions",
      "data",
      "account",
    ]);
    const extensions = settingsGroups.find((group) => group.id === "extensions")!;
    expect(extensions.sections.map((section) => section.id)).toEqual([
      "integrations",
      "skills",
    ]);
    const account = settingsGroups.find((group) => group.id === "account")!;
    expect(account.sections.map((section) => section.id)).toEqual([
      "account-profile",
      "account-legal",
    ]);
    expect(account.sections.every((section) => section.availability === "available")).toBe(true);
    expect(
      account.sections.find((section) => section.id === "account-legal")?.deploymentScopes,
    ).toEqual(["server_multi_user"]);
  });

  it("forbids AI draft editing on credential, authorization, and destructive targets", () => {
    const restrictedTargets = [
      SETTINGS_TARGET_IDS.AI_MODELS,
      SETTINGS_TARGET_IDS.AI_MODELS_TRIAL,
      SETTINGS_TARGET_IDS.AI_WEB_RETRIEVAL_KEY_DIALOG,
      SETTINGS_TARGET_IDS.DATA_SOURCES_BANGUMI_PUBLIC,
      SETTINGS_TARGET_IDS.DATA_SOURCES_BANGUMI_ACCOUNT,
      SETTINGS_TARGET_IDS.DATA_SOURCES_TMDB,
      SETTINGS_TARGET_IDS.ACCOUNT_PROFILE,
      SETTINGS_TARGET_IDS.ACCOUNT_LEGAL,
      SETTINGS_TARGET_IDS.ACCOUNT_CLEAR_DATA,
      SETTINGS_TARGET_IDS.ACCOUNT_DELETE,
    ];
    for (const targetId of restrictedTargets) {
      const entry = getSettingsTarget(targetId)!;
      expect(canAiDraftEdit(entry), `${targetId} must not allow AI draft edit`).toBe(false);
    }
  });

  it("keeps unavailable entries excluded while marking cloud account lifecycle dialogs available and open_only", () => {
    const openable = getOpenableSettingsTargetIds();
    expect(openable).toContain(SETTINGS_TARGET_IDS.GENERAL_APPEARANCE);
    expect(openable).toContain(SETTINGS_TARGET_IDS.ACCOUNT_PROFILE);
    expect(openable).toContain(SETTINGS_TARGET_IDS.ACCOUNT_LEGAL);
    expect(openable).not.toContain(SETTINGS_TARGET_IDS.EXTENSIONS_SKILLS);
    expect(openable).not.toContain(SETTINGS_TARGET_IDS.DATA_STORAGE);
    expect(getSettingsTarget(SETTINGS_TARGET_IDS.EXTENSIONS_SKILLS)?.availability).toBe(
      "unavailable",
    );
    expect(getSettingsTarget(SETTINGS_TARGET_IDS.DATA_STORAGE)?.availability).toBe(
      "unavailable",
    );
    expect(getSettingsTarget(SETTINGS_TARGET_IDS.ACCOUNT_CLEAR_DATA)).toMatchObject({
      availability: "available",
      deploymentScopes: ["server_multi_user"],
      aiEditMode: "open_only",
    });
    expect(getSettingsTarget(SETTINGS_TARGET_IDS.ACCOUNT_DELETE)).toMatchObject({
      availability: "available",
      deploymentScopes: ["server_multi_user"],
      aiEditMode: "open_only",
    });
  });
});
