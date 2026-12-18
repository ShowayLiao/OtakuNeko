/**
 * v1 GenUI 的纯文本投影（总开关关闭/纯文本模式/服务端能力不可用时使用）。
 *
 * 只读取已通过校验的节点文本与标签，确定性拼接成可读摘要；不输出 JSON 键值、
 * 控件 id/option value、URL 或原始协议行，卡片本身也不再渲染。
 */
import type { GenuiNode, ValidatedGenuiBlock } from "./schema";

export function summarizeGenuiBlock(block: ValidatedGenuiBlock): string {
  const parts: string[] = [];
  const visit = (node: GenuiNode): void => {
    switch (node.type) {
      case "Stack":
      case "Row":
      case "Grid":
        node.children.forEach(visit);
        return;
      case "Heading":
      case "Text":
        if (node.text) parts.push(node.text);
        return;
      case "Divider":
        return;
      case "ChoiceGroup": {
        const label = node.label ?? (node.multiple ? "多选" : "选择");
        const options = node.options.map((option) => option.label).join("、");
        parts.push(options ? `${label}：${options}` : label);
        return;
      }
      case "DatePicker":
        parts.push(node.label ?? "日期");
        return;
      case "Button":
        parts.push(node.label);
        return;
      default:
        return;
    }
  };
  visit(block.root);
  return parts.join(" ");
}
