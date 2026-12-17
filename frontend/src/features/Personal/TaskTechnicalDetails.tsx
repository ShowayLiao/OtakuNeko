"use client";

import { Tag, theme } from "antd";

import {
  AdvancedSettingsDisclosure,
  SettingsKeyValue,
} from "@/features/Settings/components/SettingsPrimitives";
import type { AnalysisTaskDetail } from "@/services/v2/personal";

import { TRIGGER_LABELS, formatMemoryType } from "./personalSettingsSupport";

/** 任务的技术细节：来源、证据、回执与预算快照等原始数据默认折叠。 */
export function TaskTechnicalDetails({ task }: { task: AnalysisTaskDetail }) {
  const { token } = theme.useToken();

  return (
    <AdvancedSettingsDisclosure title="技术细节">
      <SettingsKeyValue
        items={[
          {
            label: "Task ID",
            value: <span className="break-all font-mono">{task.task_id}</span>,
          },
          {
            label: "工作流",
            value: `${task.workflow_profile_ref} v${task.workflow_profile_version}`,
          },
          { label: "触发源", value: TRIGGER_LABELS[task.trigger_source] },
          {
            label: "学习结果",
            value:
              task.learning_memory !== null
                ? "已写入记忆"
                : task.status === "succeeded"
                  ? "运行完成，未写入记忆"
                  : "—",
          },
          {
            label: "证据 / 回执数量",
            value: `${task.evidence_count} / ${task.receipt_count}`,
          },
          { label: "关联 Run", value: task.linked_run_id ?? "—" },
          { label: "关联 Query", value: task.linked_query_id ?? "—" },
          { label: "结果引用", value: task.result_ref ?? "—" },
        ]}
      />
      <div className="grid gap-4 md:grid-cols-2">
        <section aria-label="来源范围">
          <h4
            className="m-0 text-xs font-semibold"
            style={{ color: "var(--text-secondary)" }}
          >
            来源范围
          </h4>
          <ul className="m-0 mt-1 list-none space-y-1 p-0 text-[13px]">
            {task.source_scope.map((source) => (
              <li
                key={`${source.source_ref_id}@${source.source_version}`}
                className="break-all font-mono"
                style={{ color: "var(--text-primary)" }}
              >
                {source.source_ref_id}{" "}
                <span style={{ color: "var(--text-secondary)" }}>
                  v{source.source_version}
                </span>
              </li>
            ))}
          </ul>
        </section>
        <section aria-label="精确证据">
          <h4
            className="m-0 text-xs font-semibold"
            style={{ color: "var(--text-secondary)" }}
          >
            精确证据
          </h4>
          <div className="mt-1 flex flex-wrap gap-1">
            {task.exact_evidence_refs.map((evidence) => (
              <Tag
                key={`${evidence.evidence_id}@${evidence.version}`}
                className="m-0 font-mono text-xs"
              >
                {evidence.evidence_id} v{evidence.version}
              </Tag>
            ))}
          </div>
        </section>
        <section aria-label="回执">
          <h4
            className="m-0 text-xs font-semibold"
            style={{ color: "var(--text-secondary)" }}
          >
            回执
          </h4>
          <div className="mt-1 flex flex-wrap gap-1">
            {task.receipt_refs.length > 0 ? (
              task.receipt_refs.map((receipt) => (
                <Tag key={receipt} className="m-0 font-mono text-xs">
                  {receipt}
                </Tag>
              ))
            ) : (
              <span
                className="text-[13px]"
                style={{ color: "var(--text-secondary)" }}
              >
                暂无回执
              </span>
            )}
          </div>
        </section>
      </div>
      {task.run_conclusion ? (
        <section aria-label="运行结论" className="mt-4">
          <h4
            className="m-0 text-xs font-semibold"
            style={{ color: "var(--text-secondary)" }}
          >
            运行结论
          </h4>
          {task.run_conclusion.final_answer ? (
            <pre
              className="m-0 mt-1 max-h-64 overflow-auto whitespace-pre-wrap break-words rounded-md p-2 font-mono text-xs"
              style={{
                backgroundColor: token.colorFillQuaternary,
                color: token.colorText,
              }}
            >
              {task.run_conclusion.final_answer}
            </pre>
          ) : (
            <p
              className="m-0 mt-1 text-[13px]"
              style={{ color: "var(--text-secondary)" }}
            >
              该运行没有留下最终答复（状态：{task.run_conclusion.status}
              {task.run_conclusion.terminal_error
                ? `，错误：${task.run_conclusion.terminal_error}`
                : ""}
              ）。
            </p>
          )}
        </section>
      ) : null}
      {task.learning_memory ? (
        <section aria-label="写入的记忆" className="mt-4">
          <h4
            className="m-0 text-xs font-semibold"
            style={{ color: "var(--text-secondary)" }}
          >
            写入的记忆
          </h4>
          <SettingsKeyValue
            items={[
              {
                label: "记忆 ID",
                value: (
                  <span className="break-all font-mono">
                    {task.learning_memory.memory_id}
                  </span>
                ),
              },
              {
                label: "类型",
                value: `${formatMemoryType(task.learning_memory.type_id)} v${task.learning_memory.type_version}`,
              },
            ]}
          />
          <pre
            className="m-0 mt-1 max-h-40 overflow-auto whitespace-pre-wrap break-words rounded-md p-2 font-mono text-xs"
            style={{
              backgroundColor: token.colorFillQuaternary,
              color: token.colorText,
            }}
          >
            {JSON.stringify(task.learning_memory.payload, null, 2)}
          </pre>
        </section>
      ) : null}
      <section aria-label="预算快照" className="mt-4">
        <h4
          className="m-0 text-xs font-semibold"
          style={{ color: "var(--text-secondary)" }}
        >
          预算快照
        </h4>
        <pre
          className="m-0 mt-1 max-h-40 overflow-auto whitespace-pre-wrap break-words rounded-md p-2 font-mono text-xs"
          style={{
            backgroundColor: token.colorFillQuaternary,
            color: token.colorText,
          }}
        >
          {JSON.stringify(task.budget_snapshot, null, 2)}
        </pre>
      </section>
    </AdvancedSettingsDisclosure>
  );
}
