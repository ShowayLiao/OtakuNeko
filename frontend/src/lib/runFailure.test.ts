import { describe, expect, it } from "vitest";

import {
  knownFailureMessage,
  RUN_FAILED_MESSAGE,
  runFailureMessage,
} from "./runFailure";

describe("runFailure", () => {
  it("maps normalized provider and trial failure codes to actionable Chinese copy", () => {
    const cases: Array<[string, string]> = [
      [
        "provider_response_incomplete",
        "模型输出中途中断（可能是上游服务繁忙或连接断开），请点击重试。",
      ],
      ["provider_timeout", "模型响应超时，请稍后点击重试。"],
      ["provider_transport_error", "与模型服务的连接中断，请检查网络后重试。"],
      ["provider_rate_limited", "模型服务触发限流，请稍后再试。"],
      ["provider_protocol_error", "模型服务返回格式异常，请稍后重试或切换模型。"],
      ["provider_stream_protocol_error", "模型流式返回格式异常，请稍后重试。"],
      [
        "context_length_exceeded",
        "当前对话上下文超出模型长度限制，请新建会话或精简内容后重试。",
      ],
      [
        "trial_quota_exhausted",
        "当前体验额度已用完，请在设置中切换个人模型继续对话。",
      ],
      [
        "trial_global_budget_exhausted",
        "官方体验通道总预算已达上限，请稍后再试或切换个人模型。",
      ],
      ["trial_ledger_unavailable", "体验额度服务暂时不可用，请稍后重试。"],
      [
        "trial_service_paused",
        "官方体验通道已暂停，请稍后再试或切换个人模型。",
      ],
      [
        "trial_account_suspended",
        "当前账号的体验通道已停用，请联系管理员或切换个人模型。",
      ],
    ];

    for (const [code, expected] of cases) {
      expect(knownFailureMessage(code)).toBe(expected);
      expect(runFailureMessage(code)).toBe(expected);
    }
  });

  it("falls back safely for unknown codes", () => {
    expect(knownFailureMessage("unrecognized_code")).toBeNull();
    expect(runFailureMessage("unrecognized_code")).toBe(RUN_FAILED_MESSAGE);
  });
});
