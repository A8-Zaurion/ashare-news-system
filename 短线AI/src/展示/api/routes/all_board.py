# -*- coding: utf-8 -*-
"""三合一总看板 —— 短线看板 / 消息看板 / 模拟盘看板 收进同一窗口。

左总 2026-10-07："把三个窗口合并，只留一个。"

做法（方案 B · 外壳 + 三标签 + iframe）：
  · 本路由只返回一个【外壳】：顶部一条标签栏 + 下方一整块 iframe；
  · 三个原页面（`/`、`/news-board`、`/sim`）**代码一行不改**，各自照常可用；
  · iframe 懒加载：切到哪个才加载哪个，避免三个页面同时轮询；
  · 切走用 display:none 隐藏、不卸载 → 各页自己的 30 秒刷新照常跑，切回来即最新。

⚠️ 只读：三个子页面各自负责自己的只读展示，本路由不碰任何交易/生产状态。
"""
from fastapi import APIRouter
from fastapi.responses import HTMLResponse

router = APIRouter(tags=["总看板"])

HTML = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Cache-Control" content="no-cache, no-store, must-revalidate">
<meta http-equiv="Pragma" content="no-cache">
<meta http-equiv="Expires" content="0">
<title>华尔街之狼 · 总看板</title>
<style>
*,*::before,*::after{margin:0;padding:0;box-sizing:border-box}
:root{
  --bg:#04060d;--bar:rgba(20,26,46,.92);
  --text:rgb(240,244,255);--text-secondary:rgb(178,190,222);--text-tertiary:rgb(130,142,182);
  --accent:rgb(82,142,255);--accent2:rgb(146,104,255);
  --font:"PingFang SC","HarmonyOS Sans SC","MiSans","Microsoft YaHei",sans-serif;
  --font-mono:"SF Mono","JetBrains Mono","Menlo","Consolas",monospace;
}
html,body{height:100%;overflow:hidden;background:var(--bg)}
body{font-family:var(--font);color:var(--text);-webkit-font-smoothing:antialiased}

/* 顶部标签栏 */
.bar{height:42px;display:flex;align-items:center;gap:6px;padding:0 12px;
  background:var(--bar);backdrop-filter:saturate(170%) blur(22px);-webkit-backdrop-filter:saturate(170%) blur(22px);
  border-bottom:1px solid rgba(140,160,255,.18);
  box-shadow:0 2px 18px rgba(0,0,0,.4)}
.brand{font-size:.86rem;font-weight:700;letter-spacing:.4px;margin-right:10px;
  background:linear-gradient(92deg,#fff 0%,#a6bfff 55%,#c3aeff 100%);
  -webkit-background-clip:text;background-clip:text;-webkit-text-fill-color:transparent;white-space:nowrap}
.tabs{display:flex;align-items:center;gap:4px;
  background:rgba(140,160,255,.07);border:1px solid rgba(140,160,255,.16);
  border-radius:99px;padding:3px}
.tab{padding:5px 16px;border-radius:99px;font-size:.78rem;font-weight:600;cursor:pointer;
  color:var(--text-secondary);transition:.15s;user-select:none;white-space:nowrap}
.tab:hover{color:var(--text);background:rgba(140,160,255,.14)}
.tab.on{color:#fff;background:linear-gradient(135deg,rgba(82,142,255,.95),rgba(146,104,255,.85));
  box-shadow:0 2px 12px rgba(82,142,255,.45)}
.spacer{flex:1}
.clock{font-size:.72rem;color:var(--text-tertiary);font-family:var(--font-mono);white-space:nowrap}
.dot{width:6px;height:6px;border-radius:50%;background:rgb(48,209,88);display:inline-block;margin-right:5px;
  box-shadow:0 0 8px rgba(48,209,88,.8);animation:pulse 1.6s ease infinite}
@keyframes pulse{0%,100%{opacity:1}50%{opacity:.45}}

/* 舞台：整块 iframe */
.stage{position:absolute;top:42px;left:0;right:0;bottom:0;background:var(--bg)}
.stage iframe{position:absolute;inset:0;width:100%;height:100%;border:0;background:var(--bg)}

/* 加载遮罩（iframe 首帧前避免白闪） */
.loading{position:absolute;inset:0;display:flex;align-items:center;justify-content:center;
  color:var(--text-tertiary);font-size:.8rem;z-index:5;background:var(--bg);pointer-events:none}
.loading.hide{opacity:0;transition:opacity .3s}
</style>
</head>
<body>
<div class="bar">
  <div class="brand">华尔街之狼 · 总看板</div>
  <div class="tabs" id="tabs"></div>
  <div class="spacer"></div>
  <div class="clock"><span class="dot"></span><span id="clock">--:--:--</span></div>
</div>
<div class="stage" id="stage">
  <div class="loading" id="loading">加载中…</div>
</div>

<script>
const TABS = [
  {k:'main', n:'短线看板', u:'/'},
  {k:'news', n:'消息看板', u:'/news-board'},
  {k:'sim',  n:'模拟盘看板', u:'/sim'}
];
const loaded = {};           // 已建过的 iframe
const stage  = document.getElementById('stage');
const tabsEl = document.getElementById('tabs');
const loadingEl = document.getElementById('loading');

// 顶部标签（只建一次）
TABS.forEach(t => {
  const b = document.createElement('div');
  b.className = 'tab';
  b.dataset.k = t.k;
  b.textContent = t.n;
  b.onclick = () => show(t.k);
  tabsEl.appendChild(b);
});

function show(k){
  document.querySelectorAll('.tab').forEach(el => el.classList.toggle('on', el.dataset.k === k));
  const conf = TABS.find(t => t.k === k);
  if(!conf) return;

  if(!loaded[k]){
    // 首帧白闪遮罩
    loadingEl.classList.remove('hide');
    const f = document.createElement('iframe');
    f.id = 'f_' + k;
    f.src = conf.u + '?v=' + Date.now();
    f.onload = () => { loadingEl.classList.add('hide'); };
    stage.appendChild(f);
    loaded[k] = f;
    // 兜底：8 秒后无论如何撤掉遮罩
    setTimeout(() => loadingEl.classList.add('hide'), 8000);
  } else {
    loadingEl.classList.add('hide');
  }

  // 只显示当前，其余隐藏但保留（不卸载 → 各页刷新继续跑）
  Object.keys(loaded).forEach(key => {
    loaded[key].style.display = (key === k) ? 'block' : 'none';
  });
  try { history.replaceState(null, '', '?tab=' + k); } catch(e) {}
}

// 时钟
function tick(){
  const d = new Date();
  const p = n => String(n).padStart(2,'0');
  document.getElementById('clock').textContent =
    p(d.getHours()) + ':' + p(d.getMinutes()) + ':' + p(d.getSeconds());
}
tick(); setInterval(tick, 1000);

// 初始标签：?tab=news / ?tab=sim；默认短线看板
const want = new URLSearchParams(location.search).get('tab');
show(TABS.some(t => t.k === want) ? want : 'main');
</script>
</body>
</html>"""


@router.get("/all", response_class=HTMLResponse)
async def all_board():
    """三合一总看板外壳（内部 iframe 指向 /、/news-board、/sim）。"""
    return HTMLResponse(
        content=HTML,
        headers={
            "Cache-Control": "no-cache, no-store, must-revalidate",
            "Pragma": "no-cache",
            "Expires": "0",
        },
    )
