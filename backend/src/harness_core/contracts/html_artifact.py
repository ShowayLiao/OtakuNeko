"""Negotiated HTML answers. Never execute or interpret the document here."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from importlib.resources import files
from typing import Any, Literal

from .context import InstructionComponent, InstructionComponentKind
from .markdown_fences import closes_fence, iter_markdown_lines
from .rich_output import (
    build_rich_instruction,
    project_rich_history_content,
    supported_genui_spec_version,
)

# Internal transcript profile only. Never advertise this as a GenUI version.
COMBINED_PROFILE = 3
_KIT = json.loads(files(__package__).joinpath("artifact_kit.json").read_text(encoding="utf-8"))
KIT_VERSION: str = _KIT["version"]
_FENCE = "\x60" * 4
_HEADER = re.compile(_FENCE + r"otaku-artifact-v1 (kit|free) ([^\x00-\x1f\x7f-\x9f<>\x60]{1,80})")
_CANDIDATE = re.compile(r"(?:\x60{3,}|~{3,})\s*otaku-artifact")
_TOPICS = {
    "collection": ("搜索", "排序", "筛选", "分页", "filter", "sort", "search"),
    "chart": ("图表", "趋势", "统计", "看板", "仪表", "柱状", "折线", "饼图", "dashboard", "chart"),
    "media": ("影视", "动画", "动漫", "番剧", "片单", "海报", "电影", "poster"),
    "actions": ("交互", "切换", "标签页", "弹窗", "选项卡", "tabs", "dialog"),
    "controls": ("表单", "按钮", "输入", "计算器", "form", "button"),
    "data": ("指标", "表格", "排行", "步骤", "table", "ranking"),
    "icon": ("图标", "icon"),
    "type": ("主题", "排版", "配色", "theme"),
    "layout": ("布局", "分栏", "网格", "layout", "grid"),
}


def artifact_version(options: Mapping[str, Any]) -> int | None:
    if "html_artifact" not in options:
        return None
    raw = options["html_artifact"]
    if (
        not isinstance(raw, Mapping)
        or set(raw) != {"spec_version", "kit_version"}
        or type(raw["spec_version"]) is not int
        or raw["spec_version"] != 1
        or raw["kit_version"] != KIT_VERSION
        or supported_genui_spec_version(options) != 2
    ):
        raise ValueError("invalid html_artifact capability")
    return 1


def transcript_ui_version(options: Mapping[str, Any]) -> int | None:
    if artifact_version(options) == 1:
        return COMBINED_PROFILE
    return supported_genui_spec_version(options)


def kit_topics(question: str) -> tuple[str, ...]:
    text = question.casefold()
    return tuple(key for key, words in _TOPICS.items() if any(word in text for word in words))[:2]


def artifact_instruction_component(question: str) -> InstructionComponent:
    topics = kit_topics(question)
    guide = f"""自主选择一种主格式，不询问用户切换模式，不解释协议。
普通问答、说明、代码教学、只要源码或不要预览时用 Markdown，示例用普通代码块。
单张信息卡、简单图表、选项或日期选择优先 GenUI v2。仅此格式遵循下方卡片规则。
独立页面、联动看板、计算器、模拟、小游戏或明确要网页预览时生成 HTML 作品。
可附简短说明，禁止混排卡片。缺关键数据先询问，示例须标明，不虚构操作结果。
仅一个顶格四反引号围栏，照例替换标题和正文，末行严格闭合。
标题限 1–80 字，无尖括号、反引号或换行。
{_FENCE}otaku-artifact-v1 kit 计数器
<button class="primary" id="add">0</button>
<script>let n=0;const b=document.getElementById('add');
b.addEventListener('click',()=>b.textContent=++n)</script>
{_FENCE}
默认 kit，复用预制样式和交互，可加 style。自绘改为 free，自带样式且不用 Neko。
仅自包含 HTML 和内联 script，限 131072 UTF-16 码元。隔离 JS 支持 document 查询、
textContent、addEventListener、计时器及基础 Canvas 2D。
无网络、外链、外部库、存储、宿主访问、业务操作或权限。"""
    sections = [
        guide,
        _KIT["summary"],
        *(_KIT["modules"][key] for key in topics),
        "以下仅约束 GenUI v2 卡片，不适用于独立 HTML 作品。",
        build_rich_instruction(),
    ]
    return InstructionComponent(
        component_id="html-artifact-v1",
        kind=InstructionComponentKind.EXTENSION_PROTOCOL,
        version="-".join(("1", *topics)),
        content="\n".join(sections),
    )


@dataclass(frozen=True, slots=True)
class Artifact:
    status: Literal["none", "ready", "invalid"]
    title: str = ""
    mode: str = ""
    first_line: int = 0
    last_line: int = 0

    def to_dict(self) -> dict[str, object]:
        result: dict[str, object] = {
            "status": self.status,
            "spec_version": 1,
            "kit_version": KIT_VERSION,
        }
        if self.status == "ready":
            result.update(
                title=self.title,
                mode=self.mode,
                first_line=self.first_line,
                last_line=self.last_line,
            )
        return result


def parse_artifact(content: str) -> Artifact:
    found = Artifact("none")
    mixed = False
    start = 0
    body: list[str] = []
    mode = title = ""
    for number, line, inside in iter_markdown_lines(content):
        if start:
            if closes_fence(line, (_FENCE[0], 4)):
                source = "\n".join(body)
                if (
                    line != _FENCE
                    or not re.search(r"<[a-zA-Z][^<>]*>", source)
                    or len(source.encode("utf-16-le")) > 262144
                ):
                    return Artifact("invalid")
                found = Artifact("ready", title, mode, start, number - 1)
                start = 0
            elif _CANDIDATE.match(line) or re.search(r"[\x00\r\ud800-\udfff]", line):
                return Artifact("invalid")
            else:
                body.append(line)
        elif not inside:
            if line.startswith(":::otaku-ui-"):
                mixed = True
            if _CANDIDATE.match(line):
                header = _HEADER.fullmatch(line)
                if not header or found.status != "none":
                    return Artifact("invalid")
                mode, title = header.groups()
                if title != title.strip() or re.search(r"[\ud800-\udfff]", title):
                    return Artifact("invalid")
                start = number + 1
    if start or (mixed and found.status == "ready"):
        return Artifact("invalid")
    return found


def project_artifact_history(content: str) -> str:
    artifact = parse_artifact(content)
    if artifact.status == "none":
        return project_rich_history_content(content)
    if artifact.status == "invalid":
        return "[HTML 作品格式无效，已省略]"
    lines = content.split("\n")
    lines[artifact.first_line - 2 : artifact.last_line + 1] = [f"[HTML 作品：{artifact.title}]"]
    return "\n".join(lines)
