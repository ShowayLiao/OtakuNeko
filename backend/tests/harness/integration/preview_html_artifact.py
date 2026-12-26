"""Generate local lab fixtures using synthetic answers and the real Run path."""

import asyncio
import json
from dataclasses import replace
from pathlib import Path

from tests.harness.integration.test_html_artifact import FENCE, OPTIONS, artifact_service
from tests.harness.integration.test_rich_output_integration import (
    _RICH_LINE,
    _identity,
    _model,
    _run_request,
)

from harness_core.contracts.execution import RunStatus, UserInput
from harness_core.contracts.html_artifact import kit_topics, parse_artifact
from harness_core.contracts.rich_output import iter_rich_blocks

DASHBOARD = """<section class="stack">
<div class="between"><h2>我的观影周报</h2><button id="next">切换到上周</button></div>
<div class="grid-3">
<article class="stat"><small>观看集数</small><b class="value" id="total"></b></article>
<article class="stat"><small>累计时间</small><b class="value" id="hours"></b></article>
<article class="stat"><small>最活跃</small><b class="value" id="day"></b></article></div>
<div class="card stack"><div class="between"><b id="week"></b><small>单位 · 集</small></div>
<div id="chart" style="width:100%;max-width:460px;margin:auto"></div></div>
<small>示例数据 · 每集按 24 分钟计算</small>
</section>
<script>
const el=id=>document.getElementById(id)
let current=true
function render(){
  const days=['周一','周二','周三','周四','周五','周六','周日']
  const values=current?[2,4,1,3,5,8,7]:[1,2,0,3,4,3,7]
  const total=values.reduce((a,b)=>a+b)
  el('total').textContent=total+' 集'
  el('hours').textContent=total*0.4+' 小时'
  el('day').textContent=days[values.indexOf(Math.max(...values))]
  el('week').textContent=current?'本周观看分布':'上周观看分布'
  el('next').textContent=current?'切换到上周':'返回本周'
  Neko.chart(el('chart'),'bar',Object.fromEntries(days.map((d,i)=>[d,values[i]])),'集')
}
el('next').addEventListener('click',()=>{current=!current;render()})
render()
</script>"""
FREE = """<style>
#sky{padding:32px;color:white;border-radius:22px;background:linear-gradient(#192547,#654774)}
#sky.day{background:linear-gradient(#0577a1,#eb9870)}
#sun{width:106px;height:106px;border-radius:50%;background:#ffe6ba;margin:35px auto;
box-shadow:0 0 80px #ffcf9c}
#sky button{border:1px solid #ffffff88;border-radius:30px;color:white;background:none;
padding:10px 20px;cursor:pointer}
</style>
<main id="sky"><small>COLOUR STUDY ／ 01</small><div id="sun"></div>
<h1 id="skyTitle">暮色</h1><button id="switch">切换天色</button></main>
<script>
let day=false
document.getElementById('switch').addEventListener('click',()=>{
 day=!day
 document.getElementById('sky').setAttribute('class',day?'day':'night')
 document.getElementById('skyTitle').textContent=day?'日出':'暮色'
})
</script>"""


def wrap(name: str, html: str) -> str:
    return f"{FENCE}otaku-artifact-v1 {name}\n{html}\n{FENCE}"


CASES = [
    (
        "观影周报",
        "用示例数据做一个能切换本周和上周的观影看板，显示每天的图表。",
        wrap("kit 观影周报", DASHBOARD),
    ),
    (
        "光影色卡",
        "设计一张可以切换日出和暮色的交互色卡，自由配色，预览网页。",
        wrap("free 光影色卡", FREE),
    ),
    ("偏好选择", "给我两个电影类型，让我选一个。", _RICH_LINE),
    (
        "代码讲解",
        "只给我一个 HTML 按钮的源码，不需要预览。",
        "按钮的文字放在标签之间。\n" + FENCE[:3] + "html\n<button>收藏</button>\n" + FENCE[:3],
    ),
    ("输出截断", "做一个交互式计数器。", wrap("kit 计数器", "<button>+1</button>")[:-4]),
    ("格式混排", "做一个可以筛选的片单。", _RICH_LINE + "\n" + wrap("kit 片单", "<p>示例</p>")),
]


async def sample(label: str, question: str, answer: str) -> dict[str, object]:
    model = _model(answer)
    service = artifact_service(model)
    identity = _identity()
    session = service.create_session(identity)
    request = replace(
        _run_request(session.session_id, "lab-run", run_options=OPTIONS),
        input=UserInput(text=question),
    )
    outcome = await service.run(identity, request)
    assert outcome.state.status is RunStatus.SUCCEEDED and len(model.requests) == 1
    entry = (await service.get_transcript(identity, session.session_id))[-1]
    assert entry.content == answer
    (instruction,) = [
        msg.content for msg in model.requests[0].messages if "otaku-artifact-v1" in msg.content
    ]
    return {
        "label": label,
        "question": question,
        "instruction": instruction,
        "topics": kit_topics(question),
        "history": entry.history_content,
        "rich": bool(list(iter_rich_blocks(answer))),
        "run": {"run_id": entry.run_id, "status": outcome.state.status.value},
        "row": {
            "entry_id": entry.entry_id,
            "source_version": entry.source_version,
            "run_id": entry.run_id,
            "role": entry.role.value,
            "content": entry.content,
            "genui": OPTIONS["genui"],
            "html_artifact": parse_artifact(entry.content).to_dict(),
        },
    }


if __name__ == "__main__":
    target = Path("../frontend/.tmp/protocol.json")
    target.parent.mkdir(exist_ok=True)
    target.write_text(
        json.dumps([asyncio.run(sample(*case)) for case in CASES], ensure_ascii=False),
        encoding="utf-8",
    )
