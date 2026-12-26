export const examples = {
  ticket: {
    title: "海岸列车 · 交互车票",
    html: `<!doctype html>
<html lang="zh-CN">
<style>
.ticket {max-width:540px;margin:auto}
.sky {
  border-radius:18px; overflow:hidden; position:relative;
  color:white; background:linear-gradient(155deg,#315ce9,#639bf7);
}
.sky header {padding:24px 22px 0}
.sky h1 {font-size:30px; margin:4px 0}
.sky svg {width:100%;display:block}
.route {display:flex;align-items:center;gap:14px}
.route hr {flex:1;border-top:2px dashed var(--border)}
.price {font-size:32px;font-weight:750;color:var(--accent)}
#buy {min-width:130px;padding:12px}
#qty {min-width:28px;text-align:center;font-size:18px}
</style>
<body>
<div class="ticket stack relaxed">
  <div class="sky">
    <header>
      <b>COAST EXPRESS &nbsp; / &nbsp; 06</b>
      <h1>海风专列</h1>
      <span>沿着海岸线，去看一场日落。</span>
    </header>
    <svg viewBox="0 0 500 122" aria-label="海岸列车">
      <circle cx="411" cy="33" r="32" fill="#ffdd99"/>
      <path d="M0 82 L110 38 172 66 220 48 308 81 480 32 500 38V122H0" fill="#aacdff"/>
      <path d="M0 40 Q80 80 165 80 T500 66 V122H0" fill="#71d9e8"/>
      <path d="M0 67 Q200 140 500 79 V122H0" fill="#2377c5"/>
      <path d="M0 96H500V122H0" fill="#194e92"/>
      <path d="M0 100H500 M0 108H500" stroke="#9bbbec" stroke-width="2"/>
      <path d="M104 95V10m-14 9h28M360 95V25m-14 9h28M0 24Q42 34 104 19Q210 56 360 34Q430 48 500 41" stroke="#214583" stroke-width="2" fill="none"/>
      <rect x="138" y="59" width="287" height="36" rx="8" fill="#fff6e3"/>
      <path d="M138 84H425" stroke="#ff6c54" stroke-width="6"/>
      <path d="M148 72H414" stroke="#326198" stroke-width="13" stroke-dasharray="15 6"/>
      <path d="M235 59V95M331 59V95" stroke="#1e4982" stroke-width="4"/>
      <path d="M29 122Q85 92 167 122M302 122Q390 105 500 111V122" fill="#143d73"/>
    </svg>
  </div>
  <div class="card stack">
    <div class="route">
      <div><small>09:20 出发</small><h2>青岚站</h2></div>
      <hr><i data-icon="arrow-right"></i><hr>
      <div><small>10:45 到达</small><h2>海月湾</h2></div>
    </div>
    <div class="between">
      <b>选择席位</b>
      <select id="seat">
        <option value="48">普通座 · ¥48</option>
        <option value="72">观景座 · ¥72</option>
      </select>
    </div>
    <div class="between">
      <b>乘车人数</b>
      <div class="row">
        <button id="minus">−</button>
        <b id="qty">1</b>
        <button id="plus">+</button>
      </div>
    </div>
    <hr>
    <div class="between">
      <div><small>票价合计</small>
        <div class="price" id="total"></div>
      </div>
      <button class="primary" id="buy">生成车票</button>
    </div>
    <div class="alert success" id="receipt" hidden></div>
  </div>
  <small>示例行程 · 仅在预览中计算，不会产生订单</small>
</div>
<script>
const $ = id => document.getElementById(id)
let n = 1
function update() {
  $('qty').textContent = n
  $('minus').disabled = n <= 1
  $('plus').disabled = n >= 6
  $('total').textContent = '¥' + n * $('seat').value
  $('receipt').hidden = true
}
$('minus').onclick = () => { n--; update() }
$('plus').onclick = () => { n++; update() }
$('seat').onchange = update
$('buy').onclick = () => {
  $('receipt').textContent = '示例车票已生成 · ' + n + ' 人'
  $('receipt').hidden = false
  console.log('已生成', n, '张示例车票')
}
update()
</script>
</body>
</html>`,
  },
  chart: {
    title: "月度统计 · Neko UI",
    html: `<div class="card stack">
  <div class="between">
    <h2>观看趋势</h2>
    <button id="change">切换图表</button>
  </div>
  <div id="chart"></div>
  <small>第一季度 · 合成观看记录</small>
</div>
<script>
const plot = document.querySelector('#chart')
const data = {一月:16, 二月:28, 三月:22}
let line = false
function draw(){
  Neko.chart(plot,line?'line':'bar',data,'集')
}
document.querySelector('button').onclick=()=>{
  line=!line
  draw()
  Neko.toast('已切换')
}
draw()
</script>`,
  },
  canvas: {
    title: "星轨 · Canvas",
    mode: "free",
    html: `<style>
body{margin:0;background:#101531;color:#e1e9ff;
font:16px system-ui;text-align:center}
canvas{width:100%;max-width:500px}
</style>
<h2>行星观测站</h2>
<canvas width="500" height="500"></canvas>
<script>
const ctx=document.querySelector('canvas').getContext('2d')
let t=0
function circle(x,y,r,color,fill){
 ctx.beginPath()
 ctx.arc(x,y,r,0,Math.PI*2)
 if(fill){ctx.fillStyle=color;ctx.fill()}
 else {ctx.strokeStyle=color;ctx.stroke()}
}
function tick(){
 ctx.clearRect(0,0,500,500)
 circle(250,250,33,'#ffca72',true)
 for(let i=1;i<=5;i++){
  let r=i*39+30
  let a=t/(i+1)+i*3
  circle(250,250,r,'#526297')
  circle(250+r*Math.cos(a),250+r*Math.sin(a),
   6+i,i%2?'#85bfff':'#ef90b1',true)
 }
 t+=0.04
 requestAnimationFrame(tick)
}
tick()
</script>`,
  },
  blank: {
    title: "空白作品",
    html: `<h1>你好，Neko！</h1>
<p>在左侧粘贴 HTML，或直接修改这段内容。</p>`,
  },
};
