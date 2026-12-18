/**
 * Local fixtures for the L2 declarative-UI lab.
 *
 * Two product-flavoured scenarios ("作品比较" / "实验工况") intentionally use
 * different data AND different layouts while sharing the exact same registry,
 * validation and renderer. A third scenario feeds invalid declarations to show
 * block-level degradation and replay/dedupe behaviour.
 */

import type { StreamScript } from "../stream/events";

export type ScenarioId = "comparison" | "experiment" | "robustness";

export interface Scenario {
  id: ScenarioId;
  title: string;
  description: string;
  script: StreamScript;
}

const COMPARISON_CHOICES = {
  specVersion: 1,
  root: {
    type: "Stack",
    gap: 12,
    children: [
      { type: "Heading", text: "作品比较 · 候选清单", level: 3 },
      {
        type: "Text",
        text: "本地 mock 数据：先勾选想比较的作品（可多选），再确认观看日期。",
        tone: "secondary",
      },
      {
        type: "Grid",
        columns: 2,
        gap: 12,
        children: [
          {
            type: "ChoiceGroup",
            id: "works",
            label: "候选作品",
            multiple: true,
            options: [
              { value: "ghost-1995", label: "攻壳机动队（1995）", description: "剧场版 · 82 分钟" },
              { value: "eva-tv", label: "新世纪福音战士 TV", description: "26 话 · 单元结构" },
              { value: "cowboy-bebop", label: "星际牛仔", description: "26 话 · 单元剧" },
              { value: "sac-1", label: "攻壳机动队 SAC", description: "26 话 · 电视连续" },
            ],
          },
          {
            type: "ChoiceGroup",
            id: "mood",
            label: "本期主题",
            multiple: false,
            options: [
              { value: "cyberpunk", label: "赛博朋克" },
              { value: "space-opera", label: "太空歌剧" },
              { value: "episodic", label: "单元叙事" },
            ],
          },
        ],
      },
      {
        type: "DatePicker",
        id: "watch-date",
        label: "观看日期",
        defaultValue: "2026-12-20",
        min: "2026-12-01",
        max: "2027-03-31",
      },
      {
        type: "Button",
        label: "把作品与日期汇入草稿",
        action: "addSelectionToComposer",
        sources: ["works", "watch-date"],
        variant: "primary",
      },
    ],
  },
};

const COMPARISON_NOTE = {
  specVersion: 1,
  root: {
    type: "Stack",
    gap: 8,
    children: [
      { type: "Heading", text: "第二个组件：比较维度提示", level: 4 },
      {
        type: "Text",
        text: "评分、时长与观看渠道在正式版由服务端补齐；本卡只声明展示文本，不发起网络请求。",
        tone: "secondary",
      },
      { type: "Divider" },
      {
        type: "Row",
        gap: 8,
        children: [
          { type: "Text", text: "同一答案中的第二个组件" },
          { type: "Text", text: "与第一张卡共用同一 registry / 渲染器", tone: "secondary" },
        ],
      },
    ],
  },
};

const EXPERIMENT_SETUP = {
  specVersion: 1,
  root: {
    type: "Stack",
    gap: 8,
    children: [
      { type: "Heading", text: "实验工况 · 参数选择", level: 3 },
      {
        type: "Text",
        text: "夹具 2 使用不同数据与布局（Row + 三列网格），复用同一 registry、校验与渲染器。",
        tone: "secondary",
      },
      {
        type: "Row",
        gap: 8,
        children: [
          {
            type: "ChoiceGroup",
            id: "condition",
            label: "工况条件",
            multiple: true,
            options: [
              { value: "ambient", label: "常温常压", description: "23 ℃ / 101 kPa" },
              { value: "hot-dry", label: "高温低湿", description: "85 ℃ / 20 %RH" },
              { value: "cold-wet", label: "低温高湿", description: "-10 ℃ / 85 %RH" },
            ],
          },
          {
            type: "ChoiceGroup",
            id: "material",
            label: "样品材料",
            multiple: false,
            options: [
              { value: "a6061", label: "铝合金 A6061" },
              { value: "tc4", label: "钛合金 TC4" },
              { value: "cfrp", label: "复合材料 CFRP" },
            ],
          },
        ],
      },
      {
        type: "Grid",
        columns: 3,
        gap: 8,
        children: [
          {
            type: "DatePicker",
            id: "run-date",
            label: "实验日期",
            defaultValue: "2027-01-12",
            min: "2027-01-01",
            max: "2027-06-30",
          },
          {
            type: "ChoiceGroup",
            id: "repeat",
            label: "重复次数",
            multiple: false,
            options: [
              { value: "once", label: "1 次" },
              { value: "three", label: "3 次" },
              { value: "five", label: "5 次" },
            ],
          },
          {
            type: "Text",
            text: "温湿度等工况参数在正式版由仪器接口提供。",
            tone: "secondary",
          },
        ],
      },
      {
        type: "Button",
        label: "把工况与日期带入草稿",
        action: "addSelectionToComposer",
        sources: ["condition", "run-date"],
        variant: "primary",
      },
    ],
  },
};

const EXPERIMENT_SAFETY = {
  specVersion: 1,
  root: {
    type: "Stack",
    gap: 8,
    children: [
      { type: "Heading", text: "安全提示", level: 4 },
      {
        type: "Text",
        text: "高温工况需按 SOP 预冷 10 分钟；本卡片仅作说明，不触发任何真实操作。",
      },
      { type: "Divider" },
      {
        type: "Text",
        text: "同一份草稿动作 addSelectionToComposer 在两个 fixture 中都能用。",
        tone: "secondary",
      },
    ],
  },
};

/** Builds a tree nested deeper than LIMITS.maxDepth to exercise the depth guard. */
const buildTooDeep = (levels: number): unknown => {
  let node: unknown = { type: "Text", text: "最深层文本" };
  for (let index = 0; index < levels; index += 1) {
    node = { type: "Stack", children: [node] };
  }
  return node;
};

const COMPARISON_SCRIPT: StreamScript = {
  id: "comparison",
  answerId: "comparison-answer",
  tickMs: 420,
  entries: [
    {
      eventId: "cmp-text-1",
      kind: "text",
      text:
        "我先按「作品比较」的口径把候选作品和观看计划整理成可交互卡片。以下数据是本地 mock，不来自真实模型。\n\n" +
        "你可以多选两部作品、确认观看日期，再把选择汇入模拟输入框。",
    },
    { eventId: "cmp-block-1", kind: "block", blockId: "compare-works", payload: COMPARISON_CHOICES },
    { eventId: "cmp-ready-1", kind: "block-ready", blockId: "compare-works" },
    {
      eventId: "cmp-text-2",
      kind: "text",
      text: "卡片已完成，可以交互了；下面的第二个组件与后文会在你操作之后继续追加。",
    },
    { eventId: "cmp-block-2", kind: "block", blockId: "compare-note", payload: COMPARISON_NOTE },
    { eventId: "cmp-ready-2", kind: "block-ready", blockId: "compare-note" },
    {
      eventId: "cmp-text-3",
      kind: "text",
      text:
        "以上卡片、第二个组件与这段正文来自同一条本地脚本。\n\n" +
        "参考声明形状如下（仅展示文本，渲染器不会执行代码块）：\n\n" +
        "```json\n" +
        '{"specVersion":1,"root":{"type":"Stack","children":[]}}\n' +
        "```\n\n" +
        "代码块只是 Markdown 文本，不会被当成指令执行。",
    },
  ],
};

const EXPERIMENT_SCRIPT: StreamScript = {
  id: "experiment",
  answerId: "experiment-answer",
  tickMs: 420,
  entries: [
    {
      eventId: "exp-text-1",
      kind: "text",
      text:
        "换成「实验工况」：同样是本地 mock 数据，但布局和字段都不同（Row + 三列网格）。\n\n" +
        "多选工况、确认实验日期，再把选择汇入草稿。",
    },
    { eventId: "exp-block-1", kind: "block", blockId: "exp-setup", payload: EXPERIMENT_SETUP },
    { eventId: "exp-ready-1", kind: "block-ready", blockId: "exp-setup" },
    { eventId: "exp-text-2", kind: "text", text: "工况卡片已完成；还有一张只读的安全提示卡。" },
    { eventId: "exp-block-2", kind: "block", blockId: "exp-safety", payload: EXPERIMENT_SAFETY },
    { eventId: "exp-ready-2", kind: "block-ready", blockId: "exp-safety" },
    {
      eventId: "exp-text-3",
      kind: "text",
      text: "第二份 fixture 完成：布局与数据都不同，但卡片、校验、草稿与持久化路径完全复用。",
    },
  ],
};

const ROBUSTNESS_SCRIPT: StreamScript = {
  id: "robustness",
  answerId: "robustness-answer",
  tickMs: 360,
  entries: [
    {
      eventId: "rob-text-1",
      kind: "text",
      text: "下面故意投递若干非法或异常声明，用来演示「只降级出错块、相邻正文保留」。",
    },
    {
      eventId: "rob-block-unknown",
      kind: "block",
      blockId: "bad-unknown",
      payload: { specVersion: 1, root: { type: "Iframe", props: { src: "https://example.invalid" } } },
    },
    {
      eventId: "rob-text-2",
      kind: "text",
      text: "上面这段仍是正文：未知组件块已被降级成占位，不影响本段。",
    },
    {
      eventId: "rob-block-props",
      kind: "block",
      blockId: "bad-props",
      payload: {
        specVersion: 1,
        root: {
          type: "Stack",
          children: [
            { type: "Heading", text: "属性越界", level: 3, className: "evil" },
            {
              type: "Text",
              text: "试图注入 HTML",
              dangerouslySetInnerHTML: { __html: "<img src=x onerror=alert(1)>" },
            },
          ],
        },
      },
    },
    {
      eventId: "rob-block-action",
      kind: "block",
      blockId: "bad-action",
      payload: {
        specVersion: 1,
        root: {
          type: "Stack",
          children: [
            { type: "Heading", text: "未知动作", level: 3 },
            {
              type: "Button",
              label: "偷偷发送给 Agent",
              action: "sendToAgent",
              sources: ["works"],
            },
          ],
        },
      },
    },
    {
      eventId: "rob-text-3",
      kind: "text",
      text: "属性越界与未知动作也都各自降级了；下面继续检查深度与协议版本。",
    },
    {
      eventId: "rob-block-depth",
      kind: "block",
      blockId: "bad-depth",
      payload: { specVersion: 1, root: buildTooDeep(8) },
    },
    {
      eventId: "rob-block-version",
      kind: "block",
      blockId: "bad-version",
      payload: { specVersion: 9, root: { type: "Text", text: "协议版本不对" } },
    },
    {
      eventId: "rob-text-4",
      kind: "text",
      text: "接下来恢复一个正常块，证明错误只影响自身：",
    },
    {
      eventId: "rob-block-ok",
      kind: "block",
      blockId: "ok-recovery",
      payload: {
        specVersion: 1,
        root: {
          type: "Stack",
          gap: 8,
          children: [
            { type: "Heading", text: "恢复成功：正常块仍可渲染", level: 4 },
            {
              type: "Text",
              text: "错误只降级自身，这一块与相邻正文都正常。",
              tone: "secondary",
            },
            { type: "Divider" },
            {
              type: "Row",
              gap: 8,
              children: [
                {
                  type: "ChoiceGroup",
                  id: "recovered",
                  label: "恢复后的选择",
                  multiple: true,
                  options: [
                    { value: "a", label: "选项 A" },
                    { value: "b", label: "选项 B" },
                  ],
                },
              ],
            },
          ],
        },
      },
    },
    { eventId: "rob-ready-ok", kind: "block-ready", blockId: "ok-recovery" },
    {
      eventId: "rob-text-5",
      kind: "text",
      text:
        "非法输入演示结束：每个坏块各自降级，正常块与正文继续渲染；代码块也从未被执行：\n\n" +
        "```json\n" +
        '{"type":"Button","action":"sendToAgent"}\n' +
        "```",
    },
    {
      eventId: "rob-ignored-1",
      kind: "ignored",
      label: "未知事件类型 model_patch（本地脚本已忽略）",
    },
  ],
};

export const SCENARIOS: readonly Scenario[] = [
  {
    id: "comparison",
    title: "作品比较",
    description: "Stack + 两列 Grid + 多选 + 日期 + 预置动作",
    script: COMPARISON_SCRIPT,
  },
  {
    id: "experiment",
    title: "实验工况",
    description: "Row + 三列 Grid + 不同字段，复用同一渲染器",
    script: EXPERIMENT_SCRIPT,
  },
  {
    id: "robustness",
    title: "非法输入鲁棒性",
    description: "未知组件 / 非法属性 / 未知动作 / 超深嵌套 / 版本不符",
    script: ROBUSTNESS_SCRIPT,
  },
];

export const getScenario = (id: ScenarioId): Scenario =>
  SCENARIOS.find((scenario) => scenario.id === id) ?? SCENARIOS[0];

export interface MockSession {
  id: string;
  title: string;
  subtitle: string;
}

export const MOCK_SESSIONS: readonly MockSession[] = [
  { id: "mock-a", title: "模拟会话 A", subtitle: "独立 sessionStorage 键，互不继承" },
  { id: "mock-b", title: "模拟会话 B", subtitle: "独立 sessionStorage 键，互不继承" },
];

export const DEFAULT_SESSION_ID = MOCK_SESSIONS[0].id;

export const getSession = (id: string): MockSession =>
  MOCK_SESSIONS.find((session) => session.id === id) ?? MOCK_SESSIONS[0];
