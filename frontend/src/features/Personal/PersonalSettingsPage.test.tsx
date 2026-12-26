import {
  act,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("@/services/v2/personal", () => ({
  getLearningSettings: vi.fn(),
  updateLearningSettings: vi.fn(),
  listAnalysisTasks: vi.fn(),
  getAnalysisTask: vi.fn(),
  listPersonalMemories: vi.fn(),
  listLearningMemories: vi.fn(),
  createPersonalMemory: vi.fn(),
  updatePersonalMemory: vi.fn(),
  forgetPersonalMemory: vi.fn(),
  forgetLearningMemory: vi.fn(),
}));

vi.mock("@/services/agent/modelCheck", () => ({
  authorizeBackgroundModel: vi.fn(),
  getModelReasoningCapabilities: vi.fn().mockResolvedValue({
    supported: true,
    selections: ["off", "auto", "low", "high"],
    default: "auto",
  }),
  revokeBackgroundModelAuthorization: vi.fn(),
}));

import { ApiError } from "@/services/v2/http";
import { IDENTITY_CHANGED_EVENT } from "@/services/agent/identity";
import {
  PERSONAL_MOCK_SETTINGS,
  PERSONAL_MOCK_TASKS,
} from "@/services/v2/personal.fixtures";
import {
  getAnalysisTask,
  createPersonalMemory,
  forgetLearningMemory,
  forgetPersonalMemory,
  getLearningSettings,
  listPersonalMemories,
  listLearningMemories,
  listAnalysisTasks,
  updatePersonalMemory,
  updateLearningSettings,
  type AnalysisTaskDetail,
  type AnalysisTaskPage,
  type AnalysisTaskSummary,
  type LearningSettings,
  type LearningSettingsResponse,
} from "@/services/v2/personal";

import { PersonalSettingsPage } from "./PersonalSettingsPage";
import {
  authorizeBackgroundModel,
  getModelReasoningCapabilities,
  revokeBackgroundModelAuthorization,
} from "@/services/agent/modelCheck";
import { DEFAULT_PROVIDER_CONFIG, useApiStore } from "@/store/useApiStore";

const getSettingsMock = vi.mocked(getLearningSettings);
const updateSettingsMock = vi.mocked(updateLearningSettings);
const listTasksMock = vi.mocked(listAnalysisTasks);
const getDetailMock = vi.mocked(getAnalysisTask);
const listMemoriesMock = vi.mocked(listPersonalMemories);
const listLearningMemoriesMock = vi.mocked(listLearningMemories);
const createMemoryMock = vi.mocked(createPersonalMemory);
const updateMemoryMock = vi.mocked(updatePersonalMemory);
const forgetMemoryMock = vi.mocked(forgetPersonalMemory);
const forgetLearningMemoryMock = vi.mocked(forgetLearningMemory);
const authorizeBackgroundModelMock = vi.mocked(authorizeBackgroundModel);
const revokeBackgroundModelMock = vi.mocked(revokeBackgroundModelAuthorization);

function settingsResponse(
  overrides: Partial<LearningSettings> = {},
): LearningSettingsResponse {
  return {
    subject_ref: "subject_local_owner",
    background_runtime: PERSONAL_MOCK_SETTINGS.background_runtime,
    effective_budget: PERSONAL_MOCK_SETTINGS.effective_budget,
    background_budget_limits: PERSONAL_MOCK_SETTINGS.background_budget_limits,
    settings: { ...PERSONAL_MOCK_SETTINGS.settings, ...overrides },
  };
}

function toSummary(task: AnalysisTaskDetail): AnalysisTaskSummary {
  return {
    task_id: task.task_id,
    task_kind: task.task_kind,
    status: task.status,
    trigger_source: task.trigger_source,
    workflow_profile_ref: task.workflow_profile_ref,
    workflow_profile_version: task.workflow_profile_version,
    evidence_count: task.evidence_count,
    receipt_count: task.receipt_count,
    memory_written: task.memory_written,
    linked_query_id: task.linked_query_id,
    linked_run_id: task.linked_run_id,
    result_ref: task.result_ref,
    created_at: task.created_at,
    updated_at: task.updated_at,
    version: task.version,
  };
}

function taskPage(
  items: AnalysisTaskSummary[],
  nextCursor: string | null = null,
  total?: number,
): AnalysisTaskPage {
  return {
    items,
    next_cursor: nextCursor,
    ...(total === undefined ? {} : { total }),
  };
}

const QUEUED_TASK = PERSONAL_MOCK_TASKS[0];
const WAITING_TASK = PERSONAL_MOCK_TASKS[1];
const SUCCEEDED_TASK = PERSONAL_MOCK_TASKS[2];

beforeEach(() => {
  vi.resetAllMocks();
  useApiStore.setState({ config: DEFAULT_PROVIDER_CONFIG });
  window.localStorage.removeItem("otakuneko-background-model-selection");
  window.localStorage.removeItem("otakuneko-background-reasoning");
  authorizeBackgroundModelMock.mockResolvedValue({
    schema_version: "1.0",
    authorized: true,
  });
  vi.mocked(getModelReasoningCapabilities).mockResolvedValue({
    supported: true,
    selections: ["off", "auto", "low", "high"],
    default: "auto",
  });
  revokeBackgroundModelMock.mockResolvedValue({
    schema_version: "1.0",
    authorized: false,
  });
  vi.stubGlobal(
    "ResizeObserver",
    class {
      observe() {}
      unobserve() {}
      disconnect() {}
    },
  );
  getSettingsMock.mockResolvedValue(settingsResponse());
  updateSettingsMock.mockResolvedValue(settingsResponse());
  listTasksMock.mockResolvedValue(taskPage([]));
  getDetailMock.mockResolvedValue(SUCCEEDED_TASK);
  listMemoriesMock.mockResolvedValue({
    subject_ref: "subject_local_owner",
    items: [],
    next_cursor: null,
  });
  listLearningMemoriesMock.mockResolvedValue({
    subject_ref: "subject_local_owner",
    items: [],
    next_cursor: null,
  });
  createMemoryMock.mockResolvedValue(
    {} as Awaited<ReturnType<typeof createPersonalMemory>>,
  );
  updateMemoryMock.mockResolvedValue(
    {} as Awaited<ReturnType<typeof updatePersonalMemory>>,
  );
  forgetMemoryMock.mockResolvedValue({ revoked_memory_ids: [] });
  forgetLearningMemoryMock.mockResolvedValue({ revoked_memory_ids: [] });
});

describe("PersonalSettingsPage", () => {
  it("defaults to memory management with 3-row real-data overview and hides the unavailable long-term memory section", async () => {
    render(<PersonalSettingsPage />);

    expect(await screen.findByRole("tab", { name: "记忆管理" })).toBeTruthy();
    expect(
      screen
        .getByRole("tab", { name: "记忆管理" })
        .getAttribute("aria-selected"),
    ).toBe("true");
    expect(screen.getByTestId("personal-memory-overview")).toBeTruthy();
    expect(screen.getByTestId("personal-overview-preferences")).toBeTruthy();
    expect(screen.getByTestId("personal-overview-notes")).toBeTruthy();
    expect(screen.getByTestId("personal-overview-auto-memory")).toBeTruthy();
    fireEvent.click(screen.getByRole("tab", { name: "学习设置" }));
    expect(await screen.findByRole("tab", { name: "活动记录" })).toBeTruthy();
    fireEvent.click(screen.getByRole("tab", { name: "记忆管理" }));

    expect(
      screen.queryByText(
        /长期记忆列表、详情和来源查看暂未由 Personal Service 提供/,
      ),
    ).toBeNull();
    expect(listMemoriesMock).toHaveBeenCalledWith("preference");
    expect(listMemoriesMock).toHaveBeenCalledWith("temporary_note");
  });

  it("keeps memory sections and retry actions visible when loading fails", async () => {
    listMemoriesMock.mockRejectedValueOnce(new Error("service unavailable"));
    render(<PersonalSettingsPage />);

    expect(
      await screen.findAllByText(/记忆加载失败：service unavailable/),
    ).toHaveLength(2);
    expect(screen.getAllByRole("button", { name: /重\s*试/ })).toHaveLength(2);
    expect(screen.getByRole("button", { name: /添加偏好/ })).toBeTruthy();
    expect(screen.getByRole("button", { name: /新建便签/ })).toBeTruthy();
  });

  it("keeps preference input in the dialog when saving fails", async () => {
    createMemoryMock.mockRejectedValueOnce(new Error("save failed"));
    render(<PersonalSettingsPage />);

    fireEvent.click(await screen.findByRole("button", { name: /添加偏好/ }));
    const dialog = await screen.findByRole("dialog", { name: "添加偏好" });
    const topic = screen.getByRole("textbox", { name: "偏好主题" });
    const preference = screen.getByRole("textbox", { name: "偏好内容" });
    fireEvent.change(topic, { target: { value: "回答风格" } });
    fireEvent.change(preference, { target: { value: "简洁" } });
    fireEvent.click(screen.getByRole("button", { name: /保\s*存/ }));

    expect(await screen.findByText(/save failed|请求失败/)).toBeTruthy();
    expect(screen.getByRole("dialog", { name: "添加偏好" })).toBe(dialog);
    expect((topic as HTMLInputElement).value).toBe("回答风格");
    expect((preference as HTMLTextAreaElement).value).toBe("简洁");
  });

  it("显示跨 Session 偏好与临时便签，并通过服务保存新便签", async () => {
    render(<PersonalSettingsPage />);

    expect(
      await screen.findByRole("region", { name: "基本偏好管理" }),
    ).toBeTruthy();
    expect(
      await screen.findByRole("region", { name: "临时便签管理" }),
    ).toBeTruthy();
    expect(listMemoriesMock).toHaveBeenCalledWith("preference");
    expect(listMemoriesMock).toHaveBeenCalledWith("temporary_note");

    fireEvent.click(await screen.findByRole("button", { name: /新建便签/ }));
    fireEvent.change(screen.getByRole("textbox", { name: "便签内容" }), {
      target: { value: "保持短期项目回答简洁" },
    });
    fireEvent.click(screen.getByRole("button", { name: /保\s*存/ }));

    await waitFor(() =>
      expect(createMemoryMock).toHaveBeenCalledWith(
        expect.objectContaining({
          type_id: "temporary_note",
          payload: { statement: "保持短期项目回答简洁" },
          valid_until: expect.any(String),
        }),
      ),
    );
    expect((await screen.findByRole("status")).textContent).toContain(
      "临时便签已保存",
    );
  });

  it("切换身份时清除旧记忆并重新加载当前身份的数据", async () => {
    listMemoriesMock.mockResolvedValueOnce({
      subject_ref: "subject_old",
      items: [
        {
          memory_id: "old-preference",
          type_id: "preference",
          type_version: 1,
          payload: { topic: "旧账号", preference: "不可继续显示" },
          valid_until: null,
          status: "active",
          version: 1,
          assertion_origin: "user_statement",
          updated_at: "2026-11-26T09:00:00Z",
        },
      ],
      next_cursor: null,
    });
    listMemoriesMock.mockResolvedValue({
      subject_ref: "subject_new",
      items: [],
      next_cursor: null,
    });

    render(<PersonalSettingsPage />);
    expect(await screen.findByText("不可继续显示")).toBeTruthy();
    act(() => window.dispatchEvent(new Event(IDENTITY_CHANGED_EVENT)));

    expect(await screen.findByText("暂无偏好")).toBeTruthy();
    expect(screen.queryByText("不可继续显示")).toBeNull();
  });

  it("用当前偏好版本修正已保存偏好", async () => {
    listMemoriesMock.mockImplementation(async (typeId) => ({
      subject_ref: "subject_local_owner",
      items:
        typeId === "preference"
          ? [
              {
                memory_id: "memory-preference-1",
                type_id: "preference",
                type_version: 1,
                payload: { topic: "回答风格", preference: "简洁" },
                valid_until: null,
                status: "active",
                version: 3,
                assertion_origin: "model_inference",
                updated_at: "2026-11-26T09:00:00Z",
              },
            ]
          : [],
      next_cursor: null,
    }));

    render(<PersonalSettingsPage />);
    fireEvent.click(
      await screen.findByRole("button", { name: /更多偏好操作：回答风格/ }),
    );
    fireEvent.click(await screen.findByRole("menuitem", { name: "编辑" }));
    fireEvent.change(screen.getByRole("textbox", { name: "偏好内容" }), {
      target: { value: "使用项目符号" },
    });
    fireEvent.click(screen.getByRole("button", { name: /保\s*存/ }));

    expect(await screen.findByText("来源：模型推断")).toBeTruthy();
    await waitFor(() =>
      expect(updateMemoryMock).toHaveBeenCalledWith("memory-preference-1", 3, {
        payload: { topic: "回答风格", preference: "使用项目符号" },
      }),
    );
  });

  it("加载后以单列设置行展示学习设置与分析任务列表", async () => {
    listTasksMock.mockResolvedValue(
      taskPage([toSummary(QUEUED_TASK), toSummary(SUCCEEDED_TASK)], null, 7),
    );

    render(<PersonalSettingsPage />);
    fireEvent.click(screen.getByRole("tab", { name: "学习设置" }));

    const online = await screen.findByRole("switch", { name: "即时学习" });
    expect(online.getAttribute("aria-checked")).toBe("true");
    const incremental = screen.getByRole("switch", {
      name: "后台学习",
    });
    expect(incremental.getAttribute("aria-checked")).toBe("false");
    expect(screen.getByRole("switch", { name: "历史对话" })).toBeTruthy();
    expect(screen.getByText("已告知")).toBeTruthy();

    // Runtime limits and raw budget details stay folded by default.
    expect(screen.queryByText("单次运行证据上限")).toBeNull();
    expect(screen.queryByText("保存运行额度")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "高级运行信息" }));
    expect(screen.getByText("单次运行证据上限")).toBeTruthy();
    expect(screen.getByText("每日后台运行上限")).toBeTruthy();
    expect(screen.getByText("今日已派发")).toBeTruthy();
    expect(screen.getByText("今日剩余额度")).toBeTruthy();
    expect(screen.getByText("额度日期（UTC）")).toBeTruthy();
    expect(screen.getByRole("button", { name: "保存运行额度" })).toBeTruthy();

    // 配置版本、更新时间等默认折叠在「高级信息」中。
    expect(screen.queryByText("配置版本")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "高级信息" }));
    expect(screen.getByText("配置版本")).toBeTruthy();
    expect(screen.getByText("v3")).toBeTruthy();
    const updatedAt = new Date(PERSONAL_MOCK_SETTINGS.settings.updated_at);
    const expectedUpdatedAt =
      `${updatedAt.getFullYear()}年${updatedAt.getMonth() + 1}月${updatedAt.getDate()}日 ` +
      `${String(updatedAt.getHours()).padStart(2, "0")}:` +
      `${String(updatedAt.getMinutes()).padStart(2, "0")}`;
    expect(screen.getByText(expectedUpdatedAt)).toBeTruthy();

    expect(getSettingsMock).toHaveBeenCalledTimes(1);
    expect(listTasksMock).toHaveBeenCalledWith({ limit: 20 });
    expect(screen.getByText(/后台协调器尚未接通/)).toBeTruthy();
    fireEvent.click(screen.getByRole("tab", { name: "活动记录" }));
    expect(await screen.findByText("0 / 4 次")).toBeTruthy();
    expect(await screen.findByText("已加载 2 / 共 7 条")).toBeTruthy();
    expect(await screen.findByText("后台学习")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "刷新分析任务" }));
    await waitFor(() => expect(listTasksMock).toHaveBeenCalledTimes(2));
    expect(listMemoriesMock).toHaveBeenCalledTimes(2);
    expect(updateSettingsMock).not.toHaveBeenCalled();
    expect(getDetailMock).not.toHaveBeenCalled();
  });

  it("在高级运行信息中下调后台学习额度并保存", async () => {
    render(<PersonalSettingsPage />);
    fireEvent.click(screen.getByRole("tab", { name: "学习设置" }));
    fireEvent.click(
      await screen.findByRole("button", { name: "高级运行信息" }),
    );

    fireEvent.change(
      screen.getByRole("spinbutton", { name: "单次运行证据上限" }),
      { target: { value: "8" } },
    );
    fireEvent.change(
      screen.getByRole("spinbutton", { name: "每日后台运行上限" }),
      { target: { value: "2" } },
    );
    fireEvent.click(screen.getByRole("button", { name: "保存运行额度" }));

    await waitFor(() =>
      expect(updateSettingsMock).toHaveBeenCalledWith({}, 3, true, undefined, {
        max_evidence_items_per_run: 8,
        max_runs_per_day: 2,
      }),
    );
    expect(
      await screen.findByText("已保存运行额度，当前版本 v3。"),
    ).toBeTruthy();
  });

  it("可以把后台学习额度上调到默认值以上并保存", async () => {
    render(<PersonalSettingsPage />);
    fireEvent.click(screen.getByRole("tab", { name: "学习设置" }));
    fireEvent.click(
      await screen.findByRole("button", { name: "高级运行信息" }),
    );

    fireEvent.change(
      screen.getByRole("spinbutton", { name: "单次运行证据上限" }),
      { target: { value: "60" } },
    );
    fireEvent.change(
      screen.getByRole("spinbutton", { name: "每日后台运行上限" }),
      { target: { value: "24" } },
    );
    fireEvent.click(screen.getByRole("button", { name: "保存运行额度" }));

    await waitFor(() =>
      expect(updateSettingsMock).toHaveBeenCalledWith({}, 3, true, undefined, {
        max_evidence_items_per_run: 60,
        max_runs_per_day: 24,
      }),
    );
    expect(
      await screen.findByText("已保存运行额度，当前版本 v3。"),
    ).toBeTruthy();
  });

  it("从已配置模型授权后台任务，并能撤销授权", async () => {
    useApiStore.setState((state) => ({
      config: {
        ...state.config,
        openai: {
          ...state.config.openai,
          enabled: true,
          apiKey: "your-openai-api-key",
          endpoint: "https://api.openai.com/v1",
        },
      },
    }));
    getSettingsMock.mockResolvedValue({
      ...settingsResponse(),
      background_runtime: {
        available: true,
        reason_code: null,
        model_authorized: false,
      },
    });

    render(<PersonalSettingsPage />);
    fireEvent.click(screen.getByRole("tab", { name: "学习设置" }));
    fireEvent.click(
      await screen.findByRole("button", { name: "授权后台使用" }),
    );

    await waitFor(() =>
      expect(authorizeBackgroundModelMock).toHaveBeenCalledWith(
        {
          name: "gpt-4o",
          endpoint: "https://api.openai.com/v1",
        },
        "your-openai-api-key",
        "auto",
      ),
    );
    expect(
      await screen.findByRole("button", { name: "撤销授权" }),
    ).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "撤销授权" }));
    await waitFor(() =>
      expect(revokeBackgroundModelMock).toHaveBeenCalledOnce(),
    );
  });

  it("切换开关成功时提交 changes/expected_version/informed 并更新版本", async () => {
    getSettingsMock.mockResolvedValue(
      settingsResponse({ informed_at: null, version: 3 }),
    );
    updateSettingsMock.mockResolvedValue(
      settingsResponse({
        incremental_enabled: true,
        informed_at: null,
        version: 4,
      }),
    );

    render(<PersonalSettingsPage />);
    fireEvent.click(screen.getByRole("tab", { name: "学习设置" }));

    const incremental = await screen.findByRole("switch", {
      name: "后台学习",
    });
    expect(screen.getByText("未告知")).toBeTruthy();
    fireEvent.click(incremental);

    await waitFor(() =>
      expect(updateSettingsMock).toHaveBeenCalledWith(
        { incremental_enabled: true },
        3,
        false,
      ),
    );
    await waitFor(() =>
      expect(incremental.getAttribute("aria-checked")).toBe("true"),
    );
    expect(await screen.findByText(/已保存，当前版本 v4/)).toBeTruthy();
    expect(screen.queryByText(/尚未完成必要告知/)).toBeNull();
  });

  it("开启 Dreaming 时携带 informed=true", async () => {
    getSettingsMock.mockResolvedValue(
      settingsResponse({ informed_at: null, version: 3 }),
    );
    updateSettingsMock.mockResolvedValue(
      settingsResponse({ dreaming_enabled: true, version: 4 }),
    );

    render(<PersonalSettingsPage />);
    fireEvent.click(screen.getByRole("tab", { name: "学习设置" }));

    fireEvent.click(await screen.findByRole("switch", { name: "记忆整理" }));
    expect(
      await screen.findByRole("dialog", { name: "开启记忆整理" }),
    ).toBeTruthy();
    expect(screen.getByText(/不会扩大这些访问范围/)).toBeTruthy();
    expect(updateSettingsMock).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "同意并开启" }));

    await waitFor(() =>
      expect(updateSettingsMock).toHaveBeenCalledWith(
        { dreaming_enabled: true },
        3,
        true,
      ),
    );
  });

  it("收到 409 版本冲突时重新加载最新设置", async () => {
    getSettingsMock.mockResolvedValueOnce(settingsResponse({ version: 3 }));
    getSettingsMock.mockResolvedValueOnce(
      settingsResponse({ online_enabled: false, version: 5 }),
    );
    updateSettingsMock.mockRejectedValue(
      new ApiError(
        409,
        "revision_mismatch",
        "PATCH /api/v2/personal/learning-settings",
        5,
      ),
    );

    render(<PersonalSettingsPage />);
    fireEvent.click(screen.getByRole("tab", { name: "学习设置" }));

    const online = await screen.findByRole("switch", { name: "即时学习" });
    fireEvent.click(online);

    expect(await screen.findByText(/设置已在其他会话中更新/)).toBeTruthy();
    await waitFor(() => expect(getSettingsMock).toHaveBeenCalledTimes(2));
    await waitFor(() =>
      expect(online.getAttribute("aria-checked")).toBe("false"),
    );
    fireEvent.click(screen.getByRole("button", { name: "高级信息" }));
    expect(screen.getByText("v5")).toBeTruthy();
  });

  it("展开任务行时展示可读信息，技术细节按需展开，收起后隐藏", async () => {
    listTasksMock.mockResolvedValue(taskPage([toSummary(SUCCEEDED_TASK)]));
    getDetailMock.mockResolvedValue(SUCCEEDED_TASK);

    render(<PersonalSettingsPage />);
    fireEvent.click(screen.getByRole("tab", { name: "活动记录" }));

    fireEvent.click(
      await screen.findByRole("button", {
        name: `展开任务 ${SUCCEEDED_TASK.task_id}`,
      }),
    );

    await waitFor(() =>
      expect(getDetailMock).toHaveBeenCalledWith(SUCCEEDED_TASK.task_id),
    );
    // 普通视图只展示用户可读状态；技术引用默认折叠。
    expect(screen.queryByText("结果引用")).toBeNull();
    expect(screen.queryByText(/来源范围/)).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "技术细节" }));
    expect(await screen.findByText("结果引用")).toBeTruthy();
    expect(screen.getByText("result_3b8c2d7f")).toBeTruthy();
    expect(await screen.findByText(/来源范围/)).toBeTruthy();
    expect(screen.getByText(/bangumi:entry:3901/)).toBeTruthy();
    expect(screen.getByText("ev_0c1d2e v2")).toBeTruthy();
    expect(screen.getByText("receipt_aa10bb")).toBeTruthy();
    expect(await screen.findByText("运行结论")).toBeTruthy();
    expect(screen.getByText(/已从历史记录中整理出阅读节奏偏好/)).toBeTruthy();

    fireEvent.click(
      screen.getByRole("button", {
        name: `收起任务 ${SUCCEEDED_TASK.task_id}`,
      }),
    );
    await waitFor(() => expect(screen.queryByText(/来源范围/)).toBeNull());
  });

  it("成功任务区分“已写入记忆”和“运行完成但未写入记忆”", async () => {
    const noMemoryTask: AnalysisTaskDetail = {
      ...SUCCEEDED_TASK,
      task_id: "no-memory-task",
      memory_written: false,
      learning_memory: null,
    };
    listTasksMock.mockResolvedValue(
      taskPage([toSummary(SUCCEEDED_TASK), toSummary(noMemoryTask)]),
    );
    getDetailMock.mockResolvedValue(noMemoryTask);

    render(<PersonalSettingsPage />);
    fireEvent.click(screen.getByRole("tab", { name: "活动记录" }));

    expect(await screen.findByText("已写入记忆")).toBeTruthy();
    expect(screen.getByText("未写入记忆")).toBeTruthy();

    fireEvent.click(
      screen.getByRole("button", {
        name: `展开任务 ${noMemoryTask.task_id}`,
      }),
    );
    await waitFor(() =>
      expect(getDetailMock).toHaveBeenCalledWith(noMemoryTask.task_id),
    );
    fireEvent.click(screen.getByRole("button", { name: "技术细节" }));
    expect(await screen.findByText("运行完成，未写入记忆")).toBeTruthy();
  });

  it("记忆管理展示后台学习写入的兴趣假设，并可移出记忆库", async () => {
    listLearningMemoriesMock
      .mockResolvedValueOnce({
        subject_ref: "subject_local_owner",
        items: [
          {
            memory_id: "mem_interest_1",
            type_id: "interest_hypothesis",
            type_version: 1,
            payload: {
              topic: "Bangumi 收藏与本地媒体整理",
              confidence_level: "低",
              evidence_set_version: 1,
            },
            valid_until: null,
            status: "active",
            version: 1,
            assertion_origin: "model_inference",
            updated_at: "2026-11-28T19:48:42+08:00",
          },
        ],
        next_cursor: null,
      })
      .mockResolvedValueOnce({
        subject_ref: "subject_local_owner",
        items: [],
        next_cursor: null,
      });

    render(<PersonalSettingsPage />);
    fireEvent.click(screen.getByRole("tab", { name: "记忆管理" }));

    expect(await screen.findByText("后台学习写入的记忆")).toBeTruthy();
    expect(
      screen.getByText(/Bangumi 收藏与本地媒体整理（置信度：低）/),
    ).toBeTruthy();
    expect(screen.getByText("兴趣假设")).toBeTruthy();
    expect(screen.getByLabelText("后台学习记忆说明")).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "移出记忆库" }));
    const dialog = await screen.findByRole("dialog", {
      name: "移出这条记忆？",
    });
    fireEvent.click(within(dialog).getByRole("button", { name: "移出记忆库" }));

    await waitFor(() =>
      expect(forgetLearningMemoryMock).toHaveBeenCalledWith(
        "mem_interest_1",
        1,
      ),
    );
    expect(
      await screen.findByText(/已移出记忆库，后续对话不再使用/),
    ).toBeTruthy();
    await waitFor(() =>
      expect(
        screen.queryByText(/Bangumi 收藏与本地媒体整理（置信度：低）/),
      ).toBeNull(),
    );
  });

  it("通过 next_cursor 加载更多任务", async () => {
    listTasksMock.mockResolvedValueOnce(
      taskPage([toSummary(QUEUED_TASK)], "cursor-2"),
    );
    listTasksMock.mockResolvedValueOnce(
      taskPage([toSummary(WAITING_TASK)], null),
    );

    render(<PersonalSettingsPage />);
    fireEvent.click(screen.getByRole("tab", { name: "活动记录" }));

    await screen.findByText("后台学习");
    fireEvent.click(screen.getByRole("button", { name: "加载更多" }));

    await waitFor(() =>
      expect(listTasksMock).toHaveBeenLastCalledWith({
        limit: 20,
        cursor: "cursor-2",
      }),
    );
    expect(
      await screen.findByRole("button", {
        name: `展开任务 ${WAITING_TASK.task_id}`,
      }),
    ).toBeTruthy();
    expect(screen.getByText("已加载全部任务")).toBeTruthy();
  });

  it("学习设置加载失败后可重试", async () => {
    getSettingsMock.mockRejectedValueOnce(
      new ApiError(
        500,
        "internal_error",
        "GET /api/v2/personal/learning-settings",
      ),
    );
    getSettingsMock.mockResolvedValueOnce(settingsResponse({ version: 7 }));

    render(<PersonalSettingsPage />);
    fireEvent.click(screen.getByRole("tab", { name: "学习设置" }));

    expect(await screen.findByText("学习设置加载失败")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /重\s*试/ }));

    expect(
      await screen.findByRole("switch", { name: "即时学习" }),
    ).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "高级信息" }));
    expect(screen.getByText("v7")).toBeTruthy();
  });

  it("没有分析任务时展示紧凑空态", async () => {
    listTasksMock.mockResolvedValue(taskPage([]));

    render(<PersonalSettingsPage />);
    fireEvent.click(screen.getByRole("tab", { name: "活动记录" }));

    expect(await screen.findByText(/暂无学习记录/)).toBeTruthy();
  });
});
