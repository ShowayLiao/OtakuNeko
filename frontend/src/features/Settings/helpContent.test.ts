import { describe, expect, it } from "vitest";
import {
  ALL_HELP_TOPIC_IDS,
  getHelpContent,
  getHelpContentById,
  HELP_CONTENT_VERSION,
  HELP_TOPIC_IDS,
  isHelpTopicId,
  type HelpContentFields,
  type HelpDeploymentMode,
} from "./helpContent";

const REQUIRED_TOPIC_IDS = [
  "help.appearance",
  "help.external_links",
  "help.genui",
  "help.models",
  "help.models_provider",
  "help.models_trial",
  "help.bangumi",
  "help.tmdb",
  "help.web_retrieval",
  "help.memory",
  "help.styles",
  "help.data_sources",
  "help.integrations",
  "help.mcp",
  "help.account",
  "help.account_delete",
  "help.legal",
] as const;

const REQUIRED_FIELDS: ReadonlyArray<keyof HelpContentFields> = [
  "title",
  "purpose",
  "required",
  "whereToGet",
  "howToFill",
  "successCriteria",
  "costAndQuota",
  "failureGuidance",
  "howToRevoke",
];

const INTERNAL_LEAK_PATTERNS = [
  /OTAKUNEKO_[A-Z0-9_]+/,
  /backend\/src\//,
  /frontend\/src\//,
  /sk-[a-zA-Z0-9]{10,}/,
  /Bearer\s+[a-zA-Z0-9._-]{8,}/,
];

describe("shared settings help content source (RFC-67 §8)", () => {
  it("covers all 17 required help topics with complete structured user-facing fields", () => {
    expect(new Set(ALL_HELP_TOPIC_IDS)).toEqual(new Set(REQUIRED_TOPIC_IDS));

    const modes: Array<HelpDeploymentMode | undefined> = [
      undefined,
      "local_single_user",
      "server_multi_user",
    ];

    for (const topicId of REQUIRED_TOPIC_IDS) {
      expect(isHelpTopicId(topicId)).toBe(true);
      for (const mode of modes) {
        const entry = getHelpContent(topicId, mode);
        expect(entry.topicId).toBe(topicId);
        expect(entry.version).toBe(HELP_CONTENT_VERSION);
        expect(entry.deploymentMode).toBe(mode ?? "all");

        for (const field of REQUIRED_FIELDS) {
          const text = entry[field];
          expect(typeof text).toBe("string");
          expect(text.trim().length, `${topicId}.${field} must be non-empty`).toBeGreaterThan(0);

          for (const pattern of INTERNAL_LEAK_PATTERNS) {
            expect(
              text,
              `${topicId}.${field} must remain user-facing only`,
            ).not.toMatch(pattern);
          }
        }
      }
    }
  });

  it("adapts deployment-mode-specific guidance cleanly", () => {
    const cloudTrial = getHelpContent(HELP_TOPIC_IDS.MODELS_TRIAL, "server_multi_user");
    const localTrial = getHelpContent(HELP_TOPIC_IDS.MODELS_TRIAL, "local_single_user");
    expect(cloudTrial.costAndQuota).toContain("正常最小计量");
    expect(cloudTrial.costAndQuota).not.toContain("完全免费");
    expect(localTrial.purpose).toContain("本机");

    const cloudTmdb = getHelpContent(HELP_TOPIC_IDS.TMDB, "server_multi_user");
    expect(cloudTmdb.required).toContain("云端");

    const cloudProvider = getHelpContent(HELP_TOPIC_IDS.MODELS_PROVIDER, "server_multi_user");
    expect(cloudProvider.howToFill).toContain("账号隔离");

    const accountDelete = getHelpContent(HELP_TOPIC_IDS.ACCOUNT_DELETE, "server_multi_user");
    expect(accountDelete.purpose).toContain("清除个人数据");
    expect(accountDelete.purpose).toContain("注销账号");
    expect(accountDelete.howToFill).toContain("5 分钟");
    expect(accountDelete.failureGuidance).toContain("备份");
    expect(accountDelete.purpose).toContain("自助数据导出");
    const localAccountDelete = getHelpContent(HELP_TOPIC_IDS.ACCOUNT_DELETE, "local_single_user");
    expect(localAccountDelete.purpose).toContain("本机");
  });

  it("returns null for unknown or empty topic ids via getHelpContentById", () => {
    expect(getHelpContentById("help.unknown")).toBeNull();
    expect(getHelpContentById("")).toBeNull();
    expect(getHelpContentById(null)).toBeNull();
    expect(getHelpContentById(undefined)).toBeNull();
    expect(getHelpContentById("help.models", "server_multi_user")?.title).toBe("模型管理");
  });
});
