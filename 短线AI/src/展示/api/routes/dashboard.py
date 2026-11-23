"""网页看板 — 推荐排行+板块热度+今日追踪+AI建议。"""
import asyncio

from fastapi import APIRouter, HTTPException
from fastapi.responses import HTMLResponse

router = APIRouter(tags=["看板"])


@router.get("/api/v1/inference_log")
async def inference_log(limit: int = 100):
    """AI 推断实时记录（v2.7.33）— 内存最近 N 条推断文字，最新在前，看板3秒轮询。"""
    from src.工具.inference_log import recent_inferences
    return {"items": recent_inferences(limit)}

HTML = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Cache-Control" content="no-cache, no-store, must-revalidate">
<meta http-equiv="Pragma" content="no-cache">
<meta http-equiv="Expires" content="0">
<title>华尔街之狼 · 短线看板</title>
<style>
*,*::before,*::after{margin:0;padding:0;box-sizing:border-box}
:root{
  --bg:#04060d;--card:rgba(24,30,52,.72);--card-solid:rgb(24,30,52);
  --separator:rgba(130,150,225,.14);
  --text:rgb(240,244,255);--text-secondary:rgb(178,190,222);--text-tertiary:rgb(130,142,182);
  --accent:rgb(82,142,255);--accent2:rgb(146,104,255);
  --green:rgb(48,209,88);--red:rgb(255,84,94);--orange:rgb(255,170,58);--yellow:rgb(255,214,10);
  --radius-lg:18px;--radius-sm:10px;--radius-xs:6px;
  --font:"Noto Sans SC","PingFang SC","HarmonyOS Sans SC","MiSans","Microsoft YaHei",sans-serif;
  --font-serif:"Noto Serif SC","Source Han Serif SC","Songti SC","SimSun",serif;
  --font-mono:"SF Mono","JetBrains Mono","Menlo","Consolas",monospace;
  --p0:rgb(190,160,255);--p1:rgb(255,197,61);--p2:rgb(154,163,184);
}
html{font-size:15px;background:var(--bg)}
body{font-family:var(--font-serif);background:var(--bg);color:var(--text);font-weight:500;
  letter-spacing:.1px;line-height:1.5;-webkit-font-smoothing:antialiased;overflow:hidden;height:100vh}
body::before{content:"";position:fixed;inset:0;z-index:-2;pointer-events:none;
  background:
    radial-gradient(1200px 800px at 12% -12%, rgba(82,142,255,.20), transparent 60%),
    radial-gradient(1000px 760px at 108% 18%, rgba(146,104,255,.16), transparent 60%),
    radial-gradient(900px 660px at 50% 125%, rgba(48,209,88,.08), transparent 60%),
    linear-gradient(rgba(130,150,225,.05) 1px, transparent 1px),
    linear-gradient(90deg, rgba(130,150,225,.05) 1px, transparent 1px);
  background-size:auto,auto,auto,46px 46px,46px 46px}
::-webkit-scrollbar{width:6px;height:6px}
::-webkit-scrollbar-track{background:transparent}
::-webkit-scrollbar-thumb{background:rgba(140,160,255,.22);border-radius:99px}
::-webkit-scrollbar-thumb:hover{background:rgba(140,160,255,.4)}

.app{height:100vh;max-width:1560px;margin:0 auto;padding:6px 18px 0;display:flex;flex-direction:column;overflow:hidden}

.header{display:flex;align-items:center;justify-content:space-between;padding:9px 18px;flex-shrink:0;
  background:rgba(24,30,52,.6);backdrop-filter:saturate(170%) blur(22px);-webkit-backdrop-filter:saturate(170%) blur(22px);
  border-radius:var(--radius-lg);border:1px solid rgba(140,160,255,.16);
  box-shadow:0 8px 36px rgba(0,0,0,.35),inset 0 1px 0 rgba(255,255,255,.05)}
.header h1{font-size:1.28rem;font-weight:700;letter-spacing:.5px;font-family:var(--font-serif);
  background:linear-gradient(92deg,#fff 0%,#a6bfff 55%,#c3aeff 100%);
  -webkit-background-clip:text;background-clip:text;-webkit-text-fill-color:transparent}
.h1v{font-size:.55rem;color:var(--text-tertiary);font-weight:400;-webkit-text-fill-color:var(--text-tertiary)}
.header-right{display:flex;align-items:center;gap:10px;flex-wrap:wrap;justify-content:flex-end}
.pill{font-size:.72rem;font-weight:560;padding:4px 12px;border-radius:99px;background:rgba(82,142,255,.16);
  color:var(--accent);border:1px solid rgba(82,142,255,.3)}
.dot{width:6px;height:6px;border-radius:50%;background:var(--green);display:inline-block;margin-right:4px;
  box-shadow:0 0 8px rgba(48,209,88,.8);animation:pulse 1.6s ease infinite}
@keyframes pulse{0%,100%{opacity:1}50%{opacity:.5}}
.fade{font-size:.72rem;color:var(--text-tertiary)}
.btn{font-size:.68rem;font-weight:600;padding:4px 12px;border-radius:99px;cursor:pointer;
  background:rgba(140,160,255,.1);color:var(--text-secondary);border:1px solid rgba(140,160,255,.24);transition:.15s;user-select:none}
.btn:hover{background:rgba(140,160,255,.22);color:var(--text);border-color:rgba(160,190,255,.5)}
.legend{display:flex;align-items:center;gap:8px;font-size:.62rem;color:var(--text-tertiary)}
.lg{display:flex;align-items:center;gap:3px}
.lg i{width:16px;height:2px;border-radius:2px;display:inline-block}

/* 顶部一级板块条
   🔴 v2.10.85（2026-10-19 左总设计）：
      · `#sw1Nav` = **我选的板块**（中间层，不滚动），带 排名/涨跌幅/分时
      · `#conceptRow` = **概念涨幅前 10**（下层，向右慢速滚动），同样三项
      · 我选的若进前十 → 前端加 ★
   v2.10.84：由 flex-wrap 换行 → 单行横向滚动 */
.sw1-row{display:flex;flex-wrap:wrap;gap:6px;padding:6px 0 5px;flex-shrink:0;
  overflow:visible}
.sw1-scroll{display:flex;flex-wrap:nowrap;gap:6px;padding:6px 0 5px;flex-shrink:0;
  overflow-x:hidden;overflow-y:hidden;max-height:none;scroll-behavior:auto}
.sw1-chip{display:flex;align-items:center;gap:6px;padding:5px 12px;border-radius:999px;font-size:.76rem;
  background:linear-gradient(135deg,rgba(82,142,255,.14),rgba(146,104,255,.07));
  border:1px solid rgba(140,160,255,.22);white-space:nowrap}
.sw1-chip b{font-weight:660;color:var(--text)}
.sw1-chip span{font-size:.62rem;color:var(--text-tertiary);font-family:var(--font-serif)}
/* v2.10.85：排名 + 涨跌幅 + 迷你走势 */
.sw1-chip .rk{font-family:var(--font-serif);font-size:.6rem;font-weight:700;color:var(--text-tertiary);
  background:rgba(140,160,255,.12);padding:0 5px;border-radius:4px;letter-spacing:.2px}
.sw1-chip .pc{font-family:var(--font-serif);font-size:.72rem;font-weight:660;letter-spacing:.2px}
.sw1-chip .pc.up{color:#ff5b5b}
.sw1-chip .pc.dn{color:#34d399}
.sw1-chip .pc.fl{color:var(--text-tertiary)}
.sw1-chip .spk{flex:0 0 42px;height:16px;border-radius:4px;
  background:rgba(8,11,22,.45);border:1px solid rgba(140,160,255,.12)}
/* 我选的板块：高亮 + 星标 */
.sw1-chip.mine{border-color:rgba(255,214,10,.55);background:linear-gradient(135deg,rgba(255,214,10,.12),rgba(255,159,10,.06))}
.sw1-chip.mine .star{color:#ffd60a;font-weight:700}
.sw1-chip .pc-wait{font-size:.6rem;color:var(--text-tertiary)}
/* v2.10.108：概念板块涨跌家数（概念没有分时，用这个替代 spark） */
.sw1-chip .ud{font-size:.56rem;color:var(--text-tertiary);font-family:var(--font-serif);opacity:.85}
/* v2.10.135（左总"概念后面就写个概念两字，字小一点"）：概念板块没有分时 →
   把原来那条灰虚线占位换成小字「概念」。宽度与 .spk 对齐（42px）⇒ 不跳版。 */
.sw1-chip .ctag{flex:0 0 42px;height:16px;display:flex;align-items:center;justify-content:center;
  font-size:.55rem;line-height:1;color:var(--text-tertiary);opacity:.7;letter-spacing:1px}
/* v2.10.87：概念条空态提示 */
.sq-hint{font-size:.66rem;color:var(--text-tertiary);padding:6px 2px;font-family:var(--font-serif)}
/* v2.10.88：数据新鲜度标记（左总要"看得出更新"） */
.sq-stamp{font-size:.6rem;color:var(--text-tertiary);padding:1px 2px 4px;font-family:var(--font-serif);letter-spacing:.2px}

.note{display:flex;align-items:center;gap:8px;margin:0 0 5px;padding:7px 12px;border-radius:9px;font-size:.72rem;line-height:1.55;flex-shrink:0}
.note.warn{background:rgba(255,170,58,.09);border-left:3px solid var(--orange);color:rgb(255,200,130)}
.note.info{background:rgba(82,142,255,.08);border-left:3px solid var(--accent);color:var(--text-secondary)}

/* 主体：一级分组 → 行业链路卡 */
.flow{flex:1;min-height:0;overflow-y:auto;padding:2px 2px 14px}
.sw1-block{margin:8px 0 16px}
.sw1-head{display:flex;align-items:center;gap:9px;padding:7px 13px;border-radius:11px;margin-bottom:7px;
  background:linear-gradient(90deg,rgba(140,160,255,.13),rgba(140,160,255,.02));border-left:3px solid var(--accent)}
.sw1-head .nm{font-size:1.06rem;font-weight:700;letter-spacing:.3px}
.sw1-head .sub{font-size:.68rem;color:var(--text-tertiary)}
.sw1-head .off{font-size:.62rem;color:var(--text-tertiary);font-family:var(--font-serif);
  padding:1px 7px;border-radius:99px;background:rgba(140,160,255,.1)}

.chain{margin:0 0 7px 4px;border-radius:12px;overflow:hidden;
  background:rgba(20,26,46,.55);border:1px solid rgba(140,160,255,.13)}
.chain-top{display:flex;align-items:center;gap:8px;padding:7px 12px;flex-wrap:wrap;
  background:linear-gradient(90deg,rgba(140,160,255,.09),transparent);border-bottom:1px solid rgba(140,160,255,.09)}
/* v2.10.116：去重后板块名只剩卡片头这一处 ⇒ 字号/字重沿用原分组头（1.06rem/700），
   颜色由 JS 按板块色条 bar 上色，视觉权重不下降 */
.chain-sec{font-size:1.06rem;font-weight:700;letter-spacing:.3px}
.chain-top .meta{font-size:.66rem;color:var(--text-tertiary)}
/* v2.10.116（2026-10-21 左总"板块名重复，留一个"）：单板块组不再渲染分组头，
   「N 条消息 · M 只票」并到卡片头右侧（margin-left:auto 推到最右） */
.chain-top .sub{font-size:.68rem;color:var(--text-tertiary);margin-left:auto}
.chain-body{display:grid;grid-template-columns:minmax(0,1.35fr) 40px minmax(0,1fr)}
.chain-msgs{padding:7px 8px 8px 10px;border-right:1px solid rgba(140,160,255,.07)}
.chain-stks{padding:7px 10px 8px 8px}
.col-cap{display:flex;align-items:center;gap:6px;font-size:.72rem;color:var(--text-tertiary);
  letter-spacing:1.1px;margin:0 0 6px 3px}
.col-cap .cap-ln{width:14px;height:1px;border-radius:1px;background:rgba(140,160,255,.5);flex-shrink:0}
.col-cap b{font-family:var(--font-serif);font-size:.78rem;font-weight:600;color:var(--text-secondary);letter-spacing:0}
.col-cap em{font-style:normal;font-size:.56rem;opacity:.7;letter-spacing:0}
.arrow-col{display:flex;align-items:center;justify-content:center}
.arrow-col i{display:block;width:100%;height:2px;border-radius:2px;position:relative;
  background:linear-gradient(90deg,rgba(140,160,255,.12),rgba(150,185,255,.6))}
.arrow-col i::after{content:"";position:absolute;right:-1px;top:-3.5px;width:0;height:0;
  border-left:7px solid rgba(150,185,255,.8);border-top:4.5px solid transparent;border-bottom:4.5px solid transparent}
/* v2.10.12「无驱动消息」：板块没挂上消息时，箭头改成断线、说明写清票的来源（不装作是消息推出来的） */
.arrow-col.cut{opacity:.3}
.arrow-col.cut i{background:repeating-linear-gradient(90deg,rgba(140,160,255,.55) 0 4px,transparent 4px 9px)}
.arrow-col.cut i::after{display:none}
.col-cap b.nocap{color:#ffb020;font-weight:700}
.nocap-box{color:rgb(255,196,132);background:rgba(255,170,58,.09);border-left:2px solid rgba(255,170,58,.55);
  border-radius:0 6px 6px 0;line-height:1.6}
.nocap-box b{color:#ffd08a}
.chain-nolink{font-size:.56rem;color:#ffb020;opacity:.9}

.mrow{display:flex;gap:8px;align-items:flex-start;padding:6px 9px;border-radius:7px;margin-bottom:4px;
  cursor:pointer;transition:.13s}
.mrow:hover{background:rgba(120,150,255,.11);transform:translateX(2px)}
.m-hide{display:none}
.more{margin:4px 6px 0;padding:4px 8px;border-radius:7px;font-size:.68rem;color:var(--accent);
  background:rgba(82,142,255,.1);border:1px solid rgba(82,142,255,.22);cursor:pointer;text-align:center;transition:.13s}
.more:hover{background:rgba(82,142,255,.2);color:#fff}
.mrow .mt{font-size:.94rem;line-height:1.48;flex:1;min-width:0}
.mrow .mm{font-size:.70rem;color:var(--text-tertiary);white-space:nowrap;padding-top:4px}
.pricing{font-size:.70rem;font-weight:680;padding:2px 8px;border-radius:99px;border:1px solid transparent;
  white-space:nowrap;font-family:var(--font-serif);flex-shrink:0}
.pricing.p0{color:var(--p0);background:rgba(146,104,255,.16);border-color:rgba(190,160,255,.45)}
.pricing.p1{color:var(--p1);background:rgba(255,170,58,.14);border-color:rgba(255,197,61,.4)}
.pricing.p2{color:var(--p2);background:rgba(154,163,184,.1);border-color:rgba(154,163,184,.26)}
.pricing.px{color:var(--text-tertiary);background:rgba(154,163,184,.06);border-color:rgba(154,163,184,.16)}
.srow{display:flex;align-items:center;gap:8px;padding:5px 8px;border-radius:7px;margin-bottom:3px;transition:.13s}
.srow:hover{background:rgba(120,150,255,.11);transform:translateX(2px)}
.srow .tier{font-family:var(--font-serif);font-weight:740;font-size:.76rem;width:1.05rem;text-align:center;flex-shrink:0}
.srow .code{font-family:var(--font-serif);font-size:.82rem;color:var(--accent);flex-shrink:0}
.srow .nm{font-size:.92rem;flex:1 1 auto;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.srow .spk{flex:0 0 102px;height:28px;display:block;border-radius:7px;padding:1px 3px;
  background:rgba(8,11,22,.5);border:1px solid rgba(140,160,255,.12)}
.srow .pct{font-family:var(--font-serif);font-size:.88rem;font-weight:660;flex-shrink:0;min-width:4.2rem;text-align:right}
.srow .sc{font-family:var(--font-serif);font-size:.7rem;color:var(--text-tertiary);flex-shrink:0;min-width:2.4rem;text-align:right}
.pnl-up{color:#ff5b5b;text-shadow:0 0 8px rgba(255,91,91,.3)}
.pnl-dn{color:#34d399;text-shadow:0 0 8px rgba(52,211,153,.28)}
.pnl-fl{color:var(--text-secondary)}

.loading,.empty{color:var(--text-tertiary);text-align:center;padding:16px;font-size:.8rem}

.drawer{position:fixed;top:0;right:0;height:100vh;width:470px;max-width:92vw;z-index:50;
  background:rgba(16,21,38,.97);backdrop-filter:blur(26px);border-left:1px solid rgba(140,160,255,.2);
  display:flex;flex-direction:column;transform:translateX(102%);transition:transform .28s cubic-bezier(.4,0,.2,1)}
.drawer.open{transform:none}
.drawer-head{display:flex;align-items:center;justify-content:space-between;padding:12px 16px;
  border-bottom:1px solid rgba(140,160,255,.14);font-weight:600;font-size:.95rem}
.drawer-body{flex:1;overflow-y:auto;padding-bottom:10px}
.infer-block{position:relative;padding:7px 16px 7px 26px;border-bottom:1px solid rgba(140,160,255,.07)}
.infer-block:hover{background:rgba(82,142,255,.05)}
.infer-head{font-family:var(--font-serif);font-size:.78rem;color:var(--accent);font-weight:620;margin-bottom:2px}
.infer-line{font-family:var(--font-serif);font-size:.76rem;color:var(--text);line-height:1.6;white-space:pre-wrap;word-break:break-all}
/* 顶栏统计条（v2.10.6） */
.hstat{display:flex;align-items:center;gap:6px;font-size:.68rem;padding:3px 10px;border-radius:99px;
  background:rgba(140,160,255,.1);border:1px solid rgba(140,160,255,.2);color:var(--text-tertiary);white-space:nowrap}
.hstat b{font-size:.72rem;font-weight:660;color:var(--text);font-family:var(--font-serif)}
.hstat em{font-style:normal;font-size:.6rem;opacity:.85;font-family:var(--font-serif)}
.hstat.ok{background:rgba(48,209,88,.1);border-color:rgba(48,209,88,.4)}
.hstat.bad{background:rgba(255,170,58,.14);border-color:rgba(255,170,58,.45)}

/* 大盘及相关指数条（v2.10.6；v2.10.11 自动滚动、隐藏滚动条） */
.idx-wrap{display:flex;align-items:center;gap:8px;flex-shrink:0;min-width:0}
.idx-row{display:flex;align-items:center;gap:7px;padding:3px 0 5px;flex:1 1 auto;min-width:0;overflow-x:auto;
  scrollbar-width:none;-ms-overflow-style:none}
.idx-row::-webkit-scrollbar{display:none;height:0}
.idx{display:flex;align-items:center;gap:8px;padding:4px 10px;border-radius:10px;flex:0 0 auto;
  background:rgba(24,30,52,.62);border:1px solid rgba(140,160,255,.14)}
.idx .nm{font-size:.72rem;color:var(--text-secondary);white-space:nowrap}
.idx .pv{font-family:var(--font-serif);font-size:.86rem;font-weight:660;white-space:nowrap}
.idx .pc{font-family:var(--font-serif);font-size:.74rem;font-weight:660;white-space:nowrap}
.idx .spk{flex:0 0 62px;height:22px;border-radius:5px;padding:0 1px;
  background:rgba(8,11,22,.5);border:1px solid rgba(140,160,255,.1)}
.idx-cap{font-size:.6rem;color:var(--text-tertiary);white-space:nowrap;padding-left:4px}

/* 行内开盘缺口（v2.10.6） */
.gap{font-family:var(--font-serif);font-size:.7rem;font-weight:660;padding:1px 6px;border-radius:99px;
  flex-shrink:0;border:1px solid transparent;white-space:nowrap}
.gap.up{color:#ff5b5b;background:rgba(255,91,91,.12);border-color:rgba(255,91,91,.3)}
.gap.dn{color:#34d399;background:rgba(52,211,153,.12);border-color:rgba(52,211,153,.3)}
.gap.fl{color:var(--text-tertiary);background:rgba(154,163,184,.08);border-color:rgba(154,163,184,.18)}

/* 卡片信号强度（v2.10.6） */
.str{display:flex;align-items:center;gap:3px;flex-shrink:0}
.str span{font-size:.66rem;color:var(--text-tertiary)}
.str i{display:block;width:5px;height:5px;border-radius:50%;background:rgba(154,163,184,.26)}
.str i.on{background:var(--orange)}

/* 一级板块胶囊可点（v2.10.6） */
.sw1-chip{cursor:pointer}
.sw1-chip:hover{border-color:rgba(160,190,255,.5);background:rgba(82,142,255,.2)}
.sw1-block.flash{outline:1px solid rgba(82,142,255,.55);border-radius:12px}

@media(max-width:1120px){.chain-body{grid-template-columns:minmax(0,1.2fr) 30px minmax(0,1fr)}}
@media(max-width:820px){.chain-body{grid-template-columns:1fr}.arrow-col{display:none}.chain-msgs{border-right:none;border-bottom:1px solid rgba(140,160,255,.07)}}
@media(prefers-reduced-motion:reduce){*{animation:none!important;transition:none!important}}
</style>
</head>
<body>
<div class="app">
<div class="header">
  <h1>华尔街之狼 · 短线看板 <span class="h1v">v16</span></h1>
  <div class="header-right">
    <span class="hstat" id="hsSim">模拟盘 —</span>
    <span class="hstat" id="hsPicks" style="display:none"></span>
    <span class="hstat" id="hsGate">大盘闸门 —</span>
    <span class="pill" id="sources">- / -</span>
    <span class="fade"><span class="dot"></span><span id="status">连接中</span></span>
    <span class="fade" id="countdown">刷新 --s</span>
    <span class="btn" id="btnInfer">🧠 实时推断</span>
  </div>
</div>

<div class="idx-wrap"><div class="idx-row" id="idxRow"><div class="loading">指数加载中...</div></div><span class="idx-cap" id="idxCap"></span></div>
<div class="sw1-row" id="sw1Nav"><div class="loading">加载中...</div></div>
<div class="sw1-scroll" id="conceptRow"><div class="loading">概念板块加载中...</div></div>
<div class="sq-stamp" id="sqStamp"></div>
<div id="boardNote"></div>
<div class="flow" id="flow"><div class="loading">加载中...</div></div>
</div>

<div class="drawer" id="inferDrawer">
  <div class="drawer-head"><span>🧠 逻辑推断 · 实时</span><span class="btn" id="btnCloseInfer">关闭</span></div>
  <div class="drawer-body" id="inferLog"><div class="loading">等待 AI 推断…</div></div>
</div>

<script>
const API='/api/v1';
let BOARD=null;
const PRICING_CLS={'零定价':'p0','半定价':'p1','已定价':'p2'};
// v2.10.37（2026-10-17 左总"取消 SAB"）：档位色标常量 TIER_COL 已删除（个股不再显示 S/A/B）
const SW1_BAR=['#9FE1CB','#85B7EB','#AFA9EC','#F0997B','#ED93B1','#C0DD97','#FAC775','#B5D4F4'];

function esc(s){return String(s==null?'':s).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;');}
function pcls(p){return PRICING_CLS[p]||'px';}

/* 迷你分时图：当日 1 分钟价格 → 内联 SVG（基准虚线 = 昨收；涨红跌绿）。
   🔑 v2.10.6 **统一刻度**：所有图共用同一把尺子（昨收居中、上下各 ±R%），
   否则每张图各自缩放 → 振幅 1% 和 8% 画出来一模一样，会误判"稳/猛"。 */
function sparkSVG(sp,R){
  const px=(sp&&sp.px)||[];
  if(px.length<2) return '<span class="spk"></span>';
  const base=sp.base>0?sp.base:px[0];
  const W=102,H=28,PAD=4;
  const RR=(R&&R>0)?R:5, n=px.length, mid=H/2, span=mid-PAD;
  const X=i=>i/(n-1)*W;
  const Y=v=>{let d=base?(v/base-1)*100:0; if(d>RR)d=RR; if(d<-RR)d=-RR; return mid-d/RR*span;};
  const pts=px.map((v,i)=>X(i).toFixed(1)+','+Y(v).toFixed(1)).join(' ');
  const up=px[n-1]>=base, col=up?'#ff5b5b':'#34d399';
  const ly=Y(px[n-1]).toFixed(1);
  return '<svg class="spk" viewBox="0 0 '+W+' '+H+'" aria-hidden="true">'
    +'<line x1="0" y1="'+mid+'" x2="'+W+'" y2="'+mid+'" stroke="rgba(154,163,184,.38)" stroke-width="1"'
    +' stroke-dasharray="3 3"/>'
    +'<polygon points="0,'+H+' '+pts+' '+W+','+H+'" fill="'+col+'" fill-opacity=".09" stroke="none"/>'
    +'<polyline points="'+pts+'" fill="none" stroke="'+col+'" stroke-width="1.4" stroke-linejoin="round"'
    +' stroke-linecap="round"/>'
    +'<circle cx="'+(W-1)+'" cy="'+ly+'" r="2.2" fill="'+col+'"/></svg>';
}

/* 统一刻度：取一批图里最大的偏离幅度，向上取整到 0.5 的倍数（夹在 [lo,hi] 之间） */
function pickScale(items,lo,hi){
  let m=0;
  (items||[]).forEach(sp=>{
    const px=(sp&&sp.px)||[], b=sp&&sp.base;
    if(!b||!px.length) return;
    px.forEach(v=>{const d=Math.abs((v/b-1)*100); if(d>m)m=d;});
  });
  const a=(lo===undefined)?3:lo, b=(hi===undefined)?10:hi;
  let R=Math.ceil(m*2)/2;
  if(!(R>0))R=a;
  return Math.max(a,Math.min(b,R));
}

/* 顶栏统计：模拟盘 / 今日候选 / 大盘闸门（v2.10.6） */
function renderSummary(s){
  if(!s) return;
  const sim=s.sim||{}, pk=s.picks||{}, g=s.gate||{};
  const E=id=>document.getElementById(id);
  if(sim.总额){
    const c=(sim.累计pct||0)>=0?'pnl-up':'pnl-dn';
    E('hsSim').innerHTML='<span>模拟盘</span><b>持仓 '+sim.持仓数+'</b>'
      +'<b class="'+c+'">'+(sim.累计pct>0?'+':'')+Number(sim.累计pct||0).toFixed(2)+'%</b>'
      +(sim.最后运行?'<em>'+esc(String(sim.最后运行).slice(5,16))+'</em>':'');
  }
  if(pk.候选数!==undefined){
    // v2.10.37（2026-10-17 左总"取消 SAB，只看分数"）：不再显示档位分布
    E('hsPicks').style.display='';
    E('hsPicks').innerHTML='<span>今日候选</span><b>'+pk.候选数+' 只</b>'
      +(pk.平均AI分?'<em>均分 '+pk.平均AI分+'</em>':'');
  }else{
    E('hsPicks').style.display='none';   // v2.10.15：没有当日候选（休市/9:00 前）→ 整块隐藏，不留「今日候选 —」占位
  }
  E('hsGate').className='hstat'+(g.open===false?' bad':(g.open===true?' ok':''));
  E('hsGate').innerHTML='<span>大盘闸门</span><b>'+(g.open===false?'关闭':(g.open===true?'开启':'—'))+'</b>'
    +(g.gap!==null&&g.gap!==undefined?'<em>上证'+(g.gap>0?'高开 ':(g.gap<0?'低开 ':'平开 '))+(g.gap>0?'+':'')+Number(g.gap).toFixed(2)+'%</em>':'');
}

/* 大盘及相关指数条（v2.10.6）：指数分时同样用统一刻度
   v2.10.11（左总："做成滚动的，不要滑轮了"）：**自动横向滚动 + 隐藏滚动条**。
   无缝做法：内容渲染【两份】，滚到第一份末尾（scrollWidth/2）时减去半程 → 视觉无跳变。
   鼠标悬停暂停；30 秒重绘时按比例恢复滚动位置（不跳回开头）。 */
let _idxTimer=null;
function startIdxScroll(){
  const box=document.getElementById('idxRow'); if(!box) return;
  if(_idxTimer!==null) return;                      // 只启一次
  box.addEventListener('mouseenter',()=>{box.dataset.p='1';});
  box.addEventListener('mouseleave',()=>{box.dataset.p='';});
  _idxTimer=setInterval(()=>{
    if(box.dataset.p) return;                       // 悬停暂停
    const half=box.scrollWidth/2;
    if(half<=box.clientWidth+2) return;             // 没溢出 → 不滚
    box.scrollLeft += 0.5;
    if(box.scrollLeft>=half) box.scrollLeft -= half; // 无缝回绕
  },16);
}

function renderIndexes(list){
  const box=document.getElementById('idxRow'); if(!box) return;
  // 🔴 v2.10.120：拿不到指数**不清空**（原来 `box.innerHTML=''` → 整条指数栏突然消失 = "跳一下"）。
  //   已有内容就保留上一帧；只有首次、页面还空着时才给占位文案。
  if(!list||!list.length){
    if(!box.children.length){const c0=document.getElementById('idxCap');if(c0)c0.textContent='指数暂不可用';}
    return;
  }
  const R=pickScale(list.map(x=>x.spark),1.5,4);
  // 重绘前记住"滚到一份的百分之几"，重绘后恢复 → 不会跳回开头
  const halfBefore=box.scrollWidth/2;
  const ratio=halfBefore>1?(box.scrollLeft % halfBefore)/halfBefore:0;
  let one='';
  list.forEach(x=>{
    const c=(x.pct>0)?'pnl-up':((x.pct<0)?'pnl-dn':'pnl-fl');
    const gTxt=(x.gap===null||x.gap===undefined)?'':((x.gap>0?'高开 ':(x.gap<0?'低开 ':'平开 '))+(x.gap>0?'+':'')+Number(x.gap).toFixed(2)+'%');
    one+='<div class="idx" title="'+esc(x.name+' '+x.code+(gTxt?'\n'+gTxt:''))+'">'
      +'<span class="nm">'+esc(x.name)+'</span>'
      +'<span class="pv '+c+'">'+Number(x.price).toFixed(2)+'</span>'
      +'<span class="pc '+c+'">'+(x.pct>0?'+':'')+Number(x.pct||0).toFixed(2)+'%</span>'
      +sparkSVG(x.spark,R)+'</div>';
  });
  // v2.10.12：「指数分时统一刻度 ±R%」说明**移出滚动区**（内容复制两份后它会重复两次，滚动时被截断拼接 → 移到固定位置）
  const capEl=document.getElementById('idxCap');
  if(capEl) capEl.textContent='指数分时统一刻度 ±'+R.toFixed(1)+'%';
  box.innerHTML=one+one;                             // 两份纯卡片 → 无缝循环且半程精确
  box.scrollLeft=ratio*(box.scrollWidth/2);
  startIdxScroll();

}

// ══ v2.10.85（2026-10-19 左总设计）══
//   中间固定层 #sw1Nav = **我选的板块**（不滚动）：排名 + 涨跌幅 + 分时，进前十加 ★
//   下层滚动层 #conceptRow = **概念涨幅前 10**：同样三项，向右慢速滚动
//   数据：/api/v1/stats/sector_board（东财概念板块 t:3，全量排名）
function _sparkPath(arr){
  if(!arr||arr.length<2) return null;
  var mn=Math.min.apply(null,arr), mx=Math.max.apply(null,arr), rg=(mx-mn)||1;
  var pts=[];
  for(var i=0;i<arr.length;i++){
    pts.push(((i/(arr.length-1))*42).toFixed(1)+','+(15-((arr[i]-mn)/rg)*13).toFixed(1));
  }
  return pts.join(' ');
}
function _sparkColor(pct){ return (pct>0)?'#ff5b5b':((pct<0)?'#34d399':'#8892a6'); }
function _pctHtml(pct){
  if(pct==null) return '<span class="pc fl">--</span>';
  var cls=(pct>0)?'up':((pct<0)?'dn':'fl');
  return '<span class="pc '+cls+'">'+(pct>0?'+':'')+Number(pct).toFixed(2)+'%</span>';
}
function _fillChip(chip, it){
  if(!it) return;
  var rk=chip.querySelector('.rk'); if(rk) rk.textContent = it.rank?('#'+it.rank):'--';
  var pc=chip.querySelector('.pc'); if(pc) pc.outerHTML = _pctHtml(it.pct);
  var svg=chip.querySelector('.spk');
  var tag=chip.querySelector('[data-ctag]');
  if(svg){
    var pts=_sparkPath(it.spark||[]);
    if(pts){
      svg.style.display='';
      if(tag) tag.style.display='none';
      svg.innerHTML='<polyline points="'+pts+'" fill="none" stroke="'+_sparkColor(it.pct)+'" stroke-width="1.3"/>';
    }else if(it.kind==='concept'){
      // v2.10.135（左总"概念后面就写个概念两字，字小一点"）：同花顺概念分时接口不可用
      //   （实测 bk_/hs_/gn_/zs_ 六种前缀全 404）⇒ 概念板块不再画灰虚线，改显示小字「概念」
      svg.style.display='none';
      if(tag) tag.style.display='';
    }else{
      // v2.10.92：没走势时不要留空白（左总"有一些没有分时图"）→ 画一条灰虚线占位
      //   这里只剩「行业但本轮分时没抓到」的情况，保留虚线 = 真的缺数据，不是概念
      svg.style.display='';
      if(tag) tag.style.display='none';
      svg.innerHTML='<line x1="0" y1="8" x2="42" y2="8" stroke="#4a5266" stroke-width="1" stroke-dasharray="2,2"/>';
    }
  }
}
async function renderSectorBoard(){
  var mineChips=[].slice.call(document.querySelectorAll('#sw1Nav .sw1-chip[data-name]'));
  var names=[];
  mineChips.forEach(function(c){ if(c.dataset.name && names.indexOf(c.dataset.name)<0) names.push(c.dataset.name); });
  var d=null;
  try{
    var r=await fetch('/api/v1/stats/sector_board_ths?mine='+encodeURIComponent(names.join(',')));
    d=await r.json();
  }  catch(e){ d=null; }
  // 🔴 v2.10.108：行业失败**不再阻断概念条** —— 两套数据源（行业 90 / 概念 375）互相独立

  // ── 中间层：我选的（行业，保持原顺序，不滚动）──
  if(d && d.ok){
    var mMine={};
    (d.mine||[]).forEach(function(it){ mMine[it.want]=it; });
    mineChips.forEach(function(c){
      var it=mMine[c.dataset.name]; if(!it) return;
      _fillChip(c, it);
      var st=c.querySelector('[data-star]');
      if(st) st.textContent = it.in_top ? '★' : '';
    });
  }

  // ── 下层：**同花顺概念板块**涨幅前 20（向右循环滚动）──
  // 🔴 v2.10.108（2026-10-21 左总"板块只有概念板块和行业板块，要像手机版同花顺"）：
  //   这条原来标着"概念"、**数据其实是行业**（`sector_board_ths` 的 top20）⇒ 名不副实。
  //   现在改为真概念数据（`/stats/concept_board_ths`，读 `ths_concepts.json`，同花顺官方口径）。
  //   ⚠️ 概念板块**没有分时**（同花顺概念分时接口不可用）⇒ 不画 spark，改显示涨跌家数。
  //
  // 🔴 v2.10.105（2026-10-20 22:38 左总"鼠标卡 + 走到最后会闪"）三处对齐大盘条：
  //   ① 只渲染一份、滚到 scrollLeft<=0 就硬跳 max ⇒ 位置跳一大截 = "闪"
  //      → **渲染两份**，一份走完加回半程，视觉无跳变（与 renderIndexes 同法）
  //   ② 每次刷新把 scrollLeft 重置到最右端 ⇒ 每 60 秒闪一次
  //      → 改成按"滚到一份的百分之几"原样恢复
  var row=document.getElementById('conceptRow');
  if(!row) return;
  var cd=null;
  try{
    var r2=await fetch('/api/v1/stats/concept_board_ths?limit=20');
    cd=await r2.json();
  }catch(e){ cd=null; }
  if(!cd || !cd.ok){
    row.innerHTML='<span class="sq-hint">'+(cd&&cd.err?esc(cd.err):'概念板块数据拉取中…')+'</span>';
    _sqPos=0;
    return;
  }
  // 概念数据新鲜度（行业与概念各有一份时间，这里标概念）
  (function(){
    var el=document.getElementById('sqStamp');
    if(!el) return;
    var age=cd.age_sec;
    var txt=(age==null)?'数据 --':(age<90?('数据 '+age+' 秒前'):('数据 '+Math.round(age/60)+' 分钟前'));
    el.textContent='同花顺概念 '+cd.total+' 个 · '+txt+' · 每 10 分钟刷新';
    el.style.color=(age!=null&&age<400)?'var(--text-tertiary)':'#ff9f0a';
  })();
  var starSet={};
  ((d&&d.mine)||[]).forEach(function(it){ if(it.in_top) starSet[it.name]=1; });
  var items=cd.top20||[];
  var h='';
  items.forEach(function(it){
    var isStar=!!starSet[it.name];
    var ud=(it.up!=null&&it.down!=null)?('<span class="ud">'+it.up+'↑'+it.down+'↓</span>'):'';
    h += '<span class="sw1-chip'+(isStar?' mine':'')+'">'
       + (isStar?'<span class="star">★</span>':'')
       + '<span class="rk">#'+(it.rank||'-')+'</span>'
       + '<b>'+esc(it.name)+'</b>'
       + _pctHtml(it.pct)
       + ud + '</span>';
  });
  if(!h){
    row.innerHTML='<span style="color:var(--text-tertiary);font-size:.68rem">概念板块暂无数据（外部接口限流中）</span>';
    _sqPos=0;
    return;
  }
  var halfOld=row.scrollWidth/2;
  var ratio=halfOld>2?((row.scrollLeft%halfOld)/halfOld):0;   // 重建前记进度
  row.innerHTML=h+h;                                          // 两份 → 无缝循环
  var halfNew=row.scrollWidth/2;
  _sqPos=ratio*halfNew;
  row.scrollLeft=_sqPos;                                      // 重建后原样恢复，不跳回开头
}

// v2.10.85：**独立定时器**（不从 renderTop 里调，避免被后续重绘冲掉）
setTimeout(function(){ try{ renderSectorBoard(); }catch(e){} }, 2500);
// v2.10.86（2026-10-19 左总"不要请求这么快"）：30 秒 → **60 秒**，配合分时 5 分钟缓存，
//   实际外部请求量降约 10 倍，避免被东财限流。
setInterval(function(){ try{ renderSectorBoard(); }catch(e){} }, 60000);   // 实时更新：60 秒

// 概念条**向右**慢速循环：scrollLeft 递减 1px / 120ms ≈ 8px/秒（大盘那条是向左、更快）
// 🔴 v2.10.91（2026-10-20 左总"前20名的板块也没有一直滚动"）：
//   原实现调用 `getMarketPhase()` —— 那个函数只在**消息看板**里定义，大盘看板里根本不存在
//   ⇒ typeof 判断拿到空 → 永远 false ⇒ **永不滚动**（实测 scrollLeft 2533→2533 不动）。
//   改为**自己按北京时间算**（9:30-11:30 / 13:00-15:00 且工作日）。
function _isMarketOpen(){
  try{
    var now = new Date();
    var bj = new Date(now.getTime() + (now.getTimezoneOffset() + 480) * 60000);  // 北京时间
    var wd = bj.getDay();
    if(wd === 0 || wd === 6) return false;                                        // 周末
    var m = bj.getHours() * 60 + bj.getMinutes();
    return (m >= 570 && m < 690) || (m >= 780 && m < 900);                        // 9:30-11:30 / 13:00-15:00
  }catch(e){ return false; }
}
// 🔴 v2.10.105（2026-10-20 22:38 左总"鼠标卡 / 走到最后会闪"）—— 三条规则与大盘条完全一致：
//   ① **悬停暂停**（鼠标移上去停住，移开继续）
//   ② **两份内容无缝回绕**：一份走完 `+= half`，视觉上没有任何跳变（原来跳 max ⇒ 闪）
//   ③ **连续亚像素位移**：保持浮点位置逐帧累加（原来 Math.floor 整数步进 ⇒ 帧间 0/1px 抖动 = 卡）
//   方向仍按 22:33 定案：**向右**（scrollLeft 递减），大盘条是向左，两者都不改。
var _sqPos=null, _sqLast=0;
(function(){
  var SPEED = 40;              // px / 秒
  function tick(ts){
    var dt = _sqLast ? (ts - _sqLast) / 1000 : 0; _sqLast = ts;
    if(dt > 0.25) dt = 0.25;   // 切后台回来时防跳一大截
    try{
      var el = document.getElementById('conceptRow');
      if(el){
        if(el.dataset.p === '1'){
          _sqPos = el.scrollLeft;                     // 悬停暂停：只跟随，不推进
        }else{
          var half = el.scrollWidth / 2;
          if(half > el.clientWidth + 2){              // 有溢出才滚
            if(_sqPos === null || Math.abs(_sqPos - el.scrollLeft) > 3){
              _sqPos = el.scrollLeft;                 // 与真实位置失同步时回读一次
            }
            _sqPos -= SPEED * dt;                     // 浮点累加 → 连续位移，不做整数取整
            if(_sqPos <= 0) _sqPos += half;           // 一份走完 → 无缝接回半程
            el.scrollLeft = _sqPos;
          }else{
            _sqPos = 0;                               // 没溢出 → 不滚
          }
        }
      }
    }catch(e){}
    requestAnimationFrame(tick);
  }
  requestAnimationFrame(tick);
  // 悬停暂停（只挂一次；innerHTML 重建不影响 #conceptRow 元素本身）
  var _el = document.getElementById('conceptRow');
  if(_el){
    _el.addEventListener('mouseenter', function(){ _el.dataset.p = '1'; });
    _el.addEventListener('mouseleave', function(){ _el.dataset.p = ''; });
  }
})();

// v2.10.84：**独立定时器**补涨跌幅/走势（60 秒一轮）。
//   不从 renderTop 里调 —— 实测那里调了不生效（renderTop 会被页面其它刷新重复触发，
//   后一次的 innerHTML 重写把已填好的数据冲掉）；独立轮询则每次重绘后都能补上。


let _topSig='';            // v2.10.120：上次渲染的板块集合签名（相同则不重建 DOM）
function renderTop(board){
  const secs=(board&&board.sectors)||[];
  const g=new Map();
  secs.forEach(s=>{
    const k=s.sw1_display||'其他';
    if(!g.has(k))g.set(k,{off:s.sw1||'',secs:0,stk:0,msg:0,names:[]});
    const o=g.get(k); o.secs++; o.stk+=(s.stock_count||0); o.msg+=(s.msg_count||0); o.names.push(s.name);
  });
  let h='';
  // 🔴 v2.10.107（2026-10-21 左总"太乱了"）：**只渲染前 15 个板块**。
  //   后端 `sector_board_ths` 只给 `want[:15]` 填排名/涨跌幅 ⇒ 原来渲染 24 个时，
  //   后 9 个永远显示「涨跌幅 --」的空壳，看着乱。上限与后端保持一致。
  const _tops=[...g.entries()].slice(0, 15);
  // 🔴 v2.10.120（"跳一下"的一个来源）：chip 里的排名/涨跌幅是 `--` 占位、由
  //   renderSectorBoard() **异步**填真值。若每轮都重建 chip，就等于每 30 秒把
  //   「--」闪一下再填回去。⇒ 板块集合与消息/票数都没变时**不重建 DOM**，只刷数字。
  const _sig=_tops.map(([k,v])=>k+'#'+v.msg+'/'+v.stk).join('|');
  if(_sig===_topSig){ renderSectorBoard(); return; }
  _topSig=_sig;
  _tops.forEach(([k,v])=>{
    h+='<span class="sw1-chip mine" data-go="'+esc(k)+'" data-name="'+esc(k)+'" title="'+esc(v.names.join('、'))+'">'
      +'<span class="star" data-star></span>'
      +'<span class="rk" data-rk>--</span>'
      +'<b>'+esc(k)+'</b>'
      +'<span class="pc fl" data-pc>--</span>'
      +'<svg class="spk" data-spk viewBox="0 0 42 16" preserveAspectRatio="none"></svg>'
      // v2.10.135：概念板块无分时 → 用这两个字顶上（默认隐藏，由 _fillChip 按 kind 切换）
      +'<span class="ctag" data-ctag style="display:none">概念</span>'
      // 🔴 v2.10.115：`off` 与板块名同值时不再重复显示（申万清掉后二者完全一样）；
      //   「N 行业」恒为 1 没信息量，只在真有消息/票时显示数量。
      +'<span>'+((v.off && v.off!==k)?esc(v.off)+' · ':'')
      +((v.stk||v.msg)?(v.msg+'消息/'+v.stk+'票'):'')+'</span></span>';
  });
  h+='<span class="legend" style="margin-left:auto">'
    +'<span class="lg"><i style="background:var(--p0)"></i>零定价</span>'
    +'<span class="lg"><i style="background:var(--p1)"></i>半定价</span>'
    +'<span class="lg"><i style="background:var(--p2)"></i>已定价</span></span>';
  document.getElementById('sw1Nav').innerHTML=h||'<span style="color:var(--text-tertiary);font-size:.68rem">暂无推送板块</span>';
  renderSectorBoard();   // v2.10.85：补「排名 + 涨跌幅 + 分时」（我选的固定层）
  document.querySelectorAll('#sw1Nav .sw1-chip[data-go]').forEach(el=>{
    el.onclick=()=>{
      const tg=document.querySelector('.sw1-block[data-sw1="'+CSS.escape(el.dataset.go)+'"]');
      if(!tg) return;
      tg.scrollIntoView({behavior:'smooth',block:'start'});
      tg.classList.add('flash'); setTimeout(()=>tg.classList.remove('flash'),1300);
    };
  });
}

function renderFlow(board){
  BOARD=board||{};
  const msgs=board.messages||[], links=board.links||[], secs=board.sectors||[], stocks=board.stocks||{};
  const msgById={}; msgs.forEach(m=>{msgById[m.id]=m;});
  const bySec=new Map();
  links.forEach(l=>{ if(!bySec.has(l.sector))bySec.set(l.sector,[]); bySec.get(l.sector).push(l.msg); });

  if(!secs.length){
    // v2.10.15：区分「休市」和「今天还没出票」—— 没有当日数据就不显示票
    const _src=(board&&board.source)||'';
    document.getElementById('flow').innerHTML=_src==='closed'
      // v2.10.83：9:00 自动选股已停用 → 占位文案改成"入选+分析"
      ? '<div class="empty">🌴 今日休市（非交易日）<br><span style="font-size:.62rem">在消息看板「入选 + 分析」后这里就有内容</span></div>'
      : '<div class="empty">⏳ 今天还没出票<br><span style="font-size:.62rem">在消息看板「入选 + 分析」后这里就有内容</span></div>';
    return;
  }
  const groups=new Map();
  secs.forEach(s=>{
    const k=s.sw1_display||'其他';
    if(!groups.has(k))groups.set(k,{off:s.sw1||'',list:[]});
    groups.get(k).list.push(s);
  });

  /* 🔑 v2.10.6：① 分时图**统一刻度**（R 由全屏所有票的最大偏离决定）
     ② 卡片按**信号强度**排（消息数 × 定价权重），不再按"票数"排
     ③ 行内显示**开盘缺口** —— "温吞低开 −2%~0%" 是模拟盘最大杀手（闸门漏斗砍最多的一关） */
  const PW={'零定价':3,'半定价':2,'已定价':1};
  const _allSp=[]; Object.keys(stocks).forEach(k=>{stocks[k].forEach(p=>{if(p.spark)_allSp.push(p.spark);});});
  const R_ALL=pickScale(_allSp,3,10);
  let STR_MAX=0;
  const GRP=[...groups.entries()].map(function(e){
    const k=e[0], v=e[1];
    const cards=v.list.map(function(s){
      const ids=[...new Set(bySec.get(s.name)||[])];
      const mlist=ids.map(i=>msgById[i]).filter(Boolean);
      let st=0; mlist.forEach(m=>{st+=(PW[m.pricing]||0.5);});
      if(st>STR_MAX)STR_MAX=st;
      return {s:s,ms:mlist,sl:(stocks[s.name]||[]),st:st};
    }).sort((a,b)=>b.st-a.st);
    return {k:k,off:v.off,cards:cards,st:cards.reduce((a,c)=>Math.max(a,c.st),0)};
  }).sort((a,b)=>b.st-a.st);

  let h='',gi=0;
  GRP.forEach(v=>{
    const k=v.k;
    const bar=SW1_BAR[gi++%SW1_BAR.length];
    let stk=0,msg=0; v.cards.forEach(c=>{stk+=c.sl.length;msg+=c.ms.length;});
    h+='<div class="sw1-block" data-sw1="'+esc(k)+'">';
    // 🔴 v2.10.116（2026-10-21 左总截图"板块都是同花顺的，不用重复显示，留一个"）：
    //   同花顺只有一级板块 ⇒ 分组名 `k`（sw1_display）**恒等于**卡片名 `s.name`，
    //   v2.10.115 只去掉了别名 off，主名字仍渲染两遍。
    //   ⇒ 单板块组**不再渲染分组头**，板块名由卡片头 `chain-sec` 显示一次；
    //     「N 条消息 · M 只票」并进卡片头右侧。
    //   ⇒ 多板块组（理论上才出现）保留原分组头，避免组内合计口径错位。
    const _single = v.cards.length===1;
    if(!_single){
      h+='<div class="sw1-head" style="border-left-color:'+bar+'"><span class="nm" style="color:'+bar+'">'+esc(k)+'</span>'
        +((v.off && v.off!==k)?'<span class="off">'+esc(v.off)+'</span>':'')
        +'<span class="sub" style="margin-left:auto">'+msg+' 条消息 · '+stk+' 只票</span></div>';
    }
    v.cards.forEach(cd=>{
      const s=cd.s, mlist=cd.ms, slist=cd.sl;
      const pk=s.pricing||'';
      // v2.10.12：强度只按"消息数 × 定价权重"给 —— 0 条消息时**不给强度点**（原来只要有票就给，
      // 看着像"有信号"，其实那条票跟消息无关）
      const lv=(STR_MAX>0&&cd.st>0)?Math.max(1,Math.round(cd.st/STR_MAX*3)):(mlist.length?1:0);
      let dots=''; for(let d=0;d<3;d++) dots+='<i'+(d<lv?' class="on"':'')+'></i>';
      h+='<div class="chain" style="border-left:3px solid '+bar+'">';
      h+='<div class="chain-top"><span class="chain-sec" style="color:'+bar+'">'+esc(s.name)+'</span>'
        +(pk?'<span class="pricing '+pcls(pk)+'">'+esc(pk)+'</span>':'')
        +(lv?'<span class="str" title="信号强度 '+cd.st.toFixed(1)+'（= 消息数 × 定价权重）">强度'+dots+'</span>':'')
        +'<span class="meta">'+(s.reason?esc(s.reason.slice(0,70)):'')+'</span>'
        +(_single?'<span class="sub">'+msg+' 条消息 · '+stk+' 只票</span>':'')
        +'</div>';
      h+='<div class="chain-body">';
      const RS={'零定价':0,'半定价':1,'已定价':2};
      const _r=(x)=>(RS[x]!==undefined?RS[x]:3);
      const ms=mlist.slice().sort((a,b)=>_r(a.pricing)-_r(b.pricing));
      const CAP=6, hide=Math.max(0,ms.length-CAP);
      h+='<div class="chain-msgs"><div class="col-cap"><span class="cap-ln"></span>'
        +(ms.length?('驱动消息<b>'+ms.length+'</b>'):'<b class="nocap">无驱动消息</b>')+(hide?'<em>前 '+CAP+' 条</em>':'')+'</div>';
      if(ms.length){
        ms.forEach((m,i)=>{
          h+='<div class="mrow'+(i>=CAP?' m-extra m-hide':'')+'"'+(m.url?' data-url="'+esc(m.url)+'"':'')+'>'
            +'<span class="pricing '+pcls(m.pricing)+'">'+esc(m.pricing||'—')+'</span>'
            +'<span class="mt">'+esc(m.title)+'</span>'
            +'<span class="mm">'+esc((m.source||'').toUpperCase())+' '+esc(String(m.published_at||'').slice(5,16))+'</span></div>';
        });
        if(hide) h+='<div class="more" data-more="1" data-n="'+hide+'">展开剩余 '+hide+' 条</div>';
      }else{
        // v2.10.12（左总："无驱动消息也能推出股票，你开玩笑呢"）：说清这只票的**真实来源**，
        // 别让兜底数据看起来像"消息推出来的票"
        h+='<div class="empty nocap-box" style="padding:8px;font-size:.62rem">'
          +'⚠ <b>没有消息挂到这个板块</b><br>下面的票来自选股快照，<b>不是消息推出来的</b>。'
          +'<br>（真实链路里，板块是由消息受益链推出来的，不会出现这种空链。）</div>';
      }
      h+='</div>';
      h+='<div class="arrow-col'+(ms.length?'':' cut')+'"'
        +(ms.length?'':' title="没有消息挂靠 —— 这只票来自选股快照，不是消息推出来的"')+'><i></i></div>';
      h+='<div class="chain-stks"><div class="col-cap"><span class="cap-ln"></span>受益个股<b>'+slist.length+'</b>'
        +(R_ALL?'<em>分时统一刻度 ±'+R_ALL.toFixed(1)+'%</em>':'')+'</div>';
      if(slist.length){
        slist.forEach(p=>{
          const t=(p.tier||'?').toUpperCase();
          let pctH='<span class="pct pnl-fl">--</span>';
          if(p.pct!==null&&p.pct!==undefined){
            const c=p.pct>0?'pnl-up':(p.pct<0?'pnl-dn':'pnl-fl');
            pctH='<span class="pct '+c+'">'+(p.pct>0?'+':'')+Number(p.pct).toFixed(2)+'%</span>';
          }
          const sp=p.spark||{};
          let tip=(p.name||p.code);
          if(sp.base) tip+='\n昨收 '+sp.base+(sp.open?' · 今开 '+sp.open:'')+' · 现价 '+(sp.last!=null?sp.last:'-');
          if(p.open_gap!==null&&p.open_gap!==undefined) tip+='\n'+(p.open_gap>0?'高开 ':(p.open_gap<0?'低开 ':'平开 '))+(p.open_gap>0?'+':'')+Number(p.open_gap).toFixed(2)+'%';
          tip+='\n（迷你图为当日分时，虚线=昨收）';
          let gapH='';
          if(p.open_gap!==null&&p.open_gap!==undefined){
            const gc=(p.open_gap>0)?'up':((p.open_gap<0)?'dn':'fl');
            const gt=(p.open_gap>0)?'高开 ':(p.open_gap<0?'低开 ':'平开 ');
            gapH='<span class="gap '+gc+'">'+gt+(p.open_gap>0?'+':'')+Number(p.open_gap).toFixed(1)+'%</span>';
          }
          // v2.10.37（2026-10-17 左总"取消 SAB，只看分数"）：不显示档位色标，只显示分数
          const _sc=p.score||p.ai_score||0;
          h+='<div class="srow" title="'+esc(tip)+'">'
            +'<span class="code">'+esc(p.code)+'</span><span class="nm">'+esc(p.name||'')+'</span>'
            +gapH
            +sparkSVG(p.spark,R_ALL)
            +pctH
            +(_sc?'<span class="sc">'+_sc+'分</span>':'')+'</div>';
        });
      }else{
        h+='<div class="empty" style="padding:8px;font-size:.62rem">今日无票</div>';
      }
      h+='</div></div></div>';
    });
    h+='</div>';
  });
  document.getElementById('flow').innerHTML=h;
  document.querySelectorAll('.mrow[data-url]').forEach(el=>{
    el.onclick=()=>window.open(el.dataset.url,'_blank','noopener');
  });
  document.querySelectorAll('.more[data-more]').forEach(el=>{
    el.onclick=()=>{
      const box=el.closest('.chain-msgs'); if(!box)return;
      const extra=box.querySelectorAll('.m-extra');     // 持久选择器（别用 .m-hide，展开后就选不到了）
      const open=el.dataset.open==='1';
      extra.forEach(x=>x.classList.toggle('m-hide',open));
      el.dataset.open=open?'0':'1';
      el.textContent=open?('展开剩余 '+(el.dataset.n||extra.length)+' 条'):'收起';
    };
  });
}

/* 🔴 v2.10.120（2026-10-21 左总"总是会每隔一段时间跳一下，或者直接不显示"）
   —— 看板闪烁/空白的修法，四条一起：
   ① **_loading 单飞**：上一轮没回来就跳过本轮。原来每 15 秒无条件发 4 个请求，
      而 /board/links 实测 15→25→40 秒递增 ⇒ 请求层层叠加，浏览器 6 连接打满后全部超时。
   ② **失败返回 null 而不是 {}**：原来 `.catch(()=>({}))` 把失败伪装成"空数据"，
      渲染层分不清"没有票"和"没拿到数据"，于是把已有画面清空成
      「⏳ 今天还没出票」「指数暂不可用」「今日候选整块隐藏」 —— 这就是"直接不显示"。
      现在 null = 本轮没数据 = **跳过渲染、保留上一帧**。
   ③ **超时 30s → 12s**：轮询 30 秒，必须在一轮内放弃，否则永远叠加。
   ④ **轮询 15s → 30s**：配合后端缓存，30 秒足够"实时"，请求量直接砍一半。 */
let _loading=false;
async function loadAll(){
  if(_loading) return;                      // ① 上一轮还在跑 → 本轮跳过
  _loading=true;
  const ctl=new AbortController();const tm=setTimeout(()=>ctl.abort(),12000);
  try{
    const [stats,mp,bl,sum]=await Promise.all([
      fetch(API+'/stats/dashboard',{cache:'no-cache',signal:ctl.signal}).then(r=>r.json()).catch(()=>null),
      fetch(API+'/stats/morning_picks',{cache:'no-cache',signal:ctl.signal}).then(r=>r.json()).catch(()=>null),
      fetch(API+'/board/links',{cache:'no-cache',signal:ctl.signal}).then(r=>r.json()).catch(()=>null),
      fetch(API+'/board/summary',{cache:'no-cache',signal:ctl.signal}).then(r=>r.json()).catch(()=>null),
    ]);
    clearTimeout(tm);
    if(stats){
      const _ok=(stats.sources_ok||0),_t=stats.source_total||'?',_se=document.getElementById('sources');
      _se.textContent=_ok+'/'+_t;
      _se.style.color=(typeof _t==='number'&&_ok>=_t)?'var(--green)':'#fbbf24';
      _se.title=(stats.sources_bad&&stats.sources_bad.length)
        ?('未成功 '+stats.sources_bad.length+' 个: '+stats.sources_bad.join(' '))
        :(_ok+' 个源最近一轮抓取全部成功');
      document.getElementById('status').textContent='运行中 · '+new Date().toLocaleTimeString('zh-CN');
    }

    let nt='';
    const me=(mp&&mp.market_env)||{};
    if(me.level&&me.level!=='unknown'&&me.text) nt+='<div class="note warn">⚠ '+esc(me.text)+'</div>';
    // 🔴 v2.10.83（2026-10-19 08:46 左总"这个不要，太丑了，而且9点这个早没用了"）：
    //   ① 删掉那条「实时链路已落盘」的元信息提示 —— 占地方还没用；
    //   ② 旧占位文案里的"9点选股跑完"已作废（MORNING_SCAN_ENABLED=False，改为人工入选+分析触发出票）。
    if(bl&&bl.source==='closed') nt+='<div class="note info">🌴 <b>今日休市</b>（非交易日）—— 在消息看板「入选 + 分析」后，这里会显示 消息→板块→个股 链路。</div>';
    else if(bl&&bl.source==='pending') nt+='<div class="note info">⏳ <b>今天还没出票</b> —— 在消息看板「入选 + 分析」后自动显示。</div>';
    if(mp&&mp.note) nt+='<div class="note info">'+esc(mp.note)+((mp.win_detail)?' ｜ 今日 '+esc(mp.win_detail):'')+'</div>';
    // ② 只有真的拿到数据才覆盖提示条，否则保留上一帧
    if(mp||bl) document.getElementById('boardNote').innerHTML=nt;

    if(sum){                                  // ② 拿不到就保留上一帧的指数条/统计块
      renderSummary(sum);
      renderIndexes(sum.indexes||[]);
    }
    if(bl){                                   // ② 拿不到就保留上一帧的链路，绝不清空
      BOARD=bl;
      renderTop(BOARD);
      renderFlow(BOARD);
    }
  }catch(e){
    // ③ 失败只更新状态文字，**不动画面**
    document.getElementById('status').textContent=(e&&e.name==='AbortError')?'刷新超时·保留上次画面':'加载失败·保留上次画面';
  }finally{
    _loading=false;                           // ① 无论成败都释放
  }
}

async function loadInfer(){
  const box=document.getElementById('inferLog'); if(!box)return;
  try{
    const r=await fetch(API+'/inference_log?limit=80',{cache:'no-cache'}).then(r=>r.json());
    const items=r.items||[];
    if(!items.length){box.innerHTML='<div class="empty">等待 AI 推断…点「🔗 分析」后这里实时滚动</div>';return;}
    let h='';
    items.forEach(it=>{
      h+='<div class="infer-block"><div class="infer-head">'+esc(it.ts)+' · '+esc(it.stage)+'</div>';
      (it.lines||[]).forEach(l=>{h+='<div class="infer-line">'+esc(l)+'</div>';});
      h+='</div>';
    });
    box.innerHTML=h;
  }catch(e){}
}

// 🔴 v2.10.120：轮询 60/15 秒 → **固定 30 秒**。原来首轮 60 秒、之后 15 秒一轮，
//   而单个请求最慢要 30 秒以上 ⇒ 必然叠加。30 秒 + 12 秒超时 + 单飞锁，才配得上"实时"。
let cd=30;
function tick(){cd--;if(cd<=0){loadAll();cd=30;}document.getElementById('countdown').textContent='刷新 '+cd+'s';}
document.getElementById('btnInfer').onclick=()=>{document.getElementById('inferDrawer').classList.add('open');loadInfer();};
document.getElementById('btnCloseInfer').onclick=()=>{document.getElementById('inferDrawer').classList.remove('open');};
loadAll();
// v2.10.106（左总"打开很慢"）：**只在下拉抽屉打开时轮询**。
//   原来无条件每 3 秒拉一次 inference_log?limit=80（73KB）→ 白拉 1.4MB/分钟，
//   而且抽屉关着时那些 DOM 更新完全看不见。
setInterval(function(){
  var d=document.getElementById('inferDrawer');
  if(d && d.classList && d.classList.contains('open')) loadInfer();
},3000);
setInterval(tick,1000);
</script>
</body>
</html>"""


def _sort_sectors_by_ai(board: dict, cfg, today: str) -> None:
    """v2.10.33（左总 2026-10-12）：链路板块按【AI 板块看好度分】排序 —— 与消息看板**同序**。

    原来按 `stock_count` 排 ⇒ 与消息看板（按 score 排）两把尺子、顺序对不上。
    口径唯一来源 = `sector_recommender.hot_sw1_rank()`（消息看板同款过滤/同款归并）。
    榜外板块按 票数 → 消息数 补在后面；`.sector_scores.json` 缺失/非当日 → 保持原序。
    """
    import json as _json
    try:
        from src.分析.核心.sector_recommender import hot_sw1_rank
        doc = _json.loads((cfg / ".sector_scores.json").read_text(encoding="utf-8-sig"))
        if str(doc.get("date") or "") != today:
            return
        rank = {n: i for i, n in enumerate(hot_sw1_rank(doc))}
        if not rank:
            return
        board["sectors"] = sorted(
            board.get("sectors") or [],
            key=lambda x: (rank.get(x.get("sw1_display") or "", 999),
                           -(x.get("stock_count") or 0), -(x.get("msg_count") or 0)),
        )
    except Exception:
        pass


@router.get("/api/v1/board/links")
async def board_links(date: str = ""):
    """看板链路：消息 → 同花顺板块 → 个股（v2.10.111，申万三级已整体移除）。

    优先读出票流程落盘的 配置/.board_links.json（每条消息带 AI 精读的定价档，
    每个板块带申万一级）；文件缺失或不是目标日期 → 用历史快照兜底（source="fallback"）。
    v2.10.2：返回前**给个股统一补实时行情**（涨跌幅 pct / 开盘缺口 open_gap / 现价）。

    v2.10.15（左总："短线看板不是 9 点钟才显示吗？为什么现在就有了"）：
      原来只要 `.board_links.json` 缺失就**无条件兜底历史快照** ⇒ 非交易日、或交易日 9:00 还没出票时，
      会把**上一次的票当今天的显示**。按左总定的口径 —— **没有当日数据就不显示票**：
        · 非交易日 → `source="closed"`（今日休市）
        · 交易日但当日链路还没落盘 → `source="pending"`（今天 9:00 出票）
      ⚠️ 同时修掉一个隐患：原判断 `(not date) or (date == date)`，前端**不传 date** 时等于**不校验日期**。
    """
    import json
    from datetime import datetime
    from pathlib import Path

    from src.工具.trading_day import is_trading_day

    src_root = Path(__file__).resolve().parents[3]        # .../短线AI/src
    cfg = src_root / "配置"

    today = date or datetime.now().strftime("%Y-%m-%d")
    # 🔴 v2.10.18：畸形入参（?date=abc / 2026-13-99）原先直接抛 ValueError → **HTTP 500**，
    #    前端拿到 500 只会显示"加载失败"。改成明确 400，并允许直接取当天。
    try:
        _today_d = datetime.strptime(today, "%Y-%m-%d")
    except ValueError:
        if not date:
            _today_d = datetime.now()
            today = _today_d.strftime("%Y-%m-%d")
        else:
            raise HTTPException(status_code=400, detail="date 必须是 YYYY-MM-DD")
    d = None
    live = cfg / ".board_links.json"
    if live.exists():
        try:
            _d = json.loads(live.read_text(encoding="utf-8"))
            if _d.get("date") == today:                   # 🔴 必须是**当天**（原来不传 date 时等于不校验）
                _d.setdefault("source", "live")
                d = _d
        except Exception:
            d = None
    if d is None:
        # 🔴 v2.10.78（2026-10-18 19:05 左总"短线看板上还是没有我已经分析出来的消息"）：
        #   原来**先判交易日**、非交易日直接返回 closed ⇒ 周末/节假日你人工点「🔗 分析」
        #   算出来的链路，接口一律不返回，看板永远是空的（数据明明已经落盘）。
        #   改为**先看有没有当天的 .board_links.json**：有就照常显示，没有再按交易日/休市区分。
        if not is_trading_day(_today_d):
            return {"date": today, "source": "closed", "updated_at": "",
                    "sectors": [], "messages": [], "links": []}
        return {"date": today, "source": "pending", "updated_at": "",
                "sectors": [], "messages": [], "links": []}

    _sort_sectors_by_ai(d, cfg, today)      # v2.10.33：与消息看板板块排序统一（同一口径来源）
    # 🔴 v2.10.106（2026-10-20 左总"打开很慢"）：原来是**串行** await 两次外部取数
    #   （行情 1.65s + 分时 1.38s ≈ 3s，冷启实测接口 4.8s）⇒ 改**并发**，冷启约 1.7s。
    #   两者互不依赖、各带 5 秒预算（`_budget`），任一卡住也不影响另一方。
    _q = asyncio.ensure_future(_attach_quotes(d))
    _s = asyncio.ensure_future(_attach_sparks(d))
    # 🔴 v2.10.120：两者的取数预算由 5s/6s 收紧到 **3s/3s**。
    #   实测命中缓存时整个接口 0.01s，但"缓存刚好过期"那一轮会被分时的 6 秒预算拖到 7 秒。
    #   行情/分时都是**锦上添花**（缺了只是少一列涨跌幅/少一张小图），不该拖住整条链路；
    #   3 秒拿不到就空着，下一轮（30 秒后）缓存刷新自然补上。
    await asyncio.gather(_q, _s, return_exceptions=True)
    return d


@router.get("/api/v1/board/summary")
async def board_summary():
    """看板顶栏汇总：**大盘及相关指数 + 模拟盘持仓/浮盈 + 今日候选 + 大盘闸门状态**（v2.10.6）。

    全是**只读**汇总，不参与任何选股判断：
      · 指数 → `src/工具.intraday.index_snapshot()`（腾讯分时，同一响应带昨收/今开，25 秒缓存）
      · 模拟盘 → `模拟盘/账户状态.json`（`总额` 已含持仓市值）
      · 候选 → `配置/.morning_snapshot.json`
    任一块取不到就**不返回那一块**，绝不因此报错。
    """
    import json
    from pathlib import Path

    src_root = Path(__file__).resolve().parents[3]       # .../短线AI/src
    proj = src_root.parent                               # .../短线AI
    cfg = src_root / "配置"
    out: dict = {"indexes": [], "sim": {}, "picks": {}, "gate": {}}

    try:
        from src.工具.intraday import SH000001, index_snapshot
        # v2.10.38：指数取数 5 秒预算 —— 卡住就顶栏空着，接口照常 200（原来会整个卡 32 秒）
        out["indexes"] = await _budget(index_snapshot(), 5) or []
    except Exception:
        pass

    try:
        sh = next((x for x in out["indexes"] if x["code"] == SH000001), None)
        gap = (sh or {}).get("gap")
        out["gate"] = {"gap": gap, "open": (None if gap is None else gap >= -0.5),
                       "rule": "上证开盘缺口 ≥ −0.5%"}
    except Exception:
        pass

    try:
        d = json.loads((proj / "模拟盘" / "账户状态.json").read_text(encoding="utf-8-sig"))
        init = float(d.get("初始资金") or 0)
        tot = float(d.get("总额") or 0)
        hold = d.get("持仓") or []
        out["sim"] = {
            "持仓数": len(hold),
            "总额": round(tot),
            "累计pct": (round((tot / init - 1) * 100, 2) if init else None),
            "最后运行": d.get("最后运行") or "",
        }
    except Exception:
        pass

    try:
        from datetime import datetime as _dt15
        _today = _dt15.now().strftime("%Y-%m-%d")
        s = json.loads((cfg / ".morning_snapshot.json").read_text(encoding="utf-8-sig"))
        picks = s.get("picks") or []
        # v2.10.15：快照不是**当天**的 → 顶栏不显示"今日候选"
        #   （原来无条件读，导致非交易日/9:00 前把上一次的票说成"今日候选 8 只"）
        if s.get("date") == _today and picks:
            # v2.10.37（2026-10-17 左总"取消 SAB，只看分数"）：不再统计档位，只给候选数 + 均分
            sc = [p.get("score") or p.get("ai_score") for p in picks]
            sc = [x for x in sc if x]
            out["picks"] = {"date": s.get("date") or "", "候选数": len(picks),
                            "平均AI分": (round(sum(sc) / len(sc)) if sc else None)}
    except Exception:
        pass

    return out


# 🔴 v2.10.120：后台取数闸门（`_budget` 用），同时最多 2 个在跑
_BUDGET_SEM = None
_BUDGET_ACTIVE = 0          # v2.10.121：当前仍在后台跑的取数任务数
_BUDGET_MAX = 2             # v2.10.121：上限，超了直接放弃本次取数（**不排队**）


def _budget_dec(_task=None):
    global _BUDGET_ACTIVE
    _BUDGET_ACTIVE = max(0, _BUDGET_ACTIVE - 1)


async def _budget(coro, secs: float):
    """给一个「取数」协程一个时间预算：超时就**放弃等待并返回 None**，但**绝不取消它**。

    v2.10.38（2026-10-13 左总"短线看板又没啦"）：看板卡死的两道防线之一。
      为什么必须用 `asyncio.shield`：直接 `wait_for(coro)` 超时会**取消**内部协程，
      而内部协程若正卡在 httpx 连接池上，取消会**漏掉池槽位**（这正是本次故障的根因链）。
      shield 让内部请求继续跑完、自己把槽位还回去；请求方拿到 None 直接跳过该块数据。
      ⇒ 效果：板块/个股链路**立刻**返回，只牺牲行情涨跌幅那几列，不会再整个看板白屏。

    🔴 v2.10.120：上面这套"不取消"有代价 —— 超时后协程继续在**后台**跑，
      而腾讯行情连不上时单批 15 秒、`intraday_sparks` 一批 12 只共 7 批 ⇒ 单任务能跑 100 秒+。
      前端每轮发 4 个请求 ⇒ 后台任务**只增不减**，把 HTTP 与 DB 连接全占住。
      ⇒ 加闸门：同时在跑的后台取数任务不超过 2 个。

    🔴🔴 v2.10.121（2026-10-21 19:40 左总实测"打开要 2 分钟"）：
      上一版用 `async with _BUDGET_SEM` 排队 —— **排队时间不算在 secs 预算里**！
      实测 `/board/summary` 被前面卡住的任务堵到 **33.9 秒**（预算写的是 5 秒）。
      ⇒ 改成**不排队**：闸门满就直接放弃本次取数、立刻返回 None。
        行情/分时本来就是锦上添花（少一列涨跌幅、少一张小图），
        **绝不能为了它让整个接口等 30 秒**。宁可少一列数据，不可让左总看着"加载中"。

    ⚠️ 内部任务的异常要当场回收，否则会刷 "Task exception was never retrieved"。
    """
    import asyncio as _aio
    global _BUDGET_ACTIVE

    # 🔴 v2.10.121：闸门满 → 直接放弃，不排队（排队正是"接口 30 秒"的来源）
    if _BUDGET_ACTIVE >= _BUDGET_MAX:
        try:
            coro.close()                 # 丢弃未执行的协程，避免 "never awaited"
        except Exception:
            pass
        return None

    task = _aio.ensure_future(coro)
    _BUDGET_ACTIVE += 1
    task.add_done_callback(_budget_dec)  # 跑完（含超时后继续跑完）才释放名额

    def _swallow(t):
        if not t.cancelled():
            t.exception()

    task.add_done_callback(_swallow)
    try:
        return await _aio.wait_for(_aio.shield(task), timeout=secs)
    except Exception:
        return None


async def _attach_quotes(d: dict) -> None:
    """给 d["stocks"] 里每只票补行情：pct（当日涨跌幅）/ open_gap（开盘缺口）/ cur_price。

    取数走 `src/工具.price_check.check_prices`（腾讯批量，失败静默、绝不报错）。
    ⚠️ 非交易日拿到的是**上一交易日收盘对应的涨跌幅**（前端已标"历史快照兜底"）。

    v2.10.38：加 5 秒预算 —— 行情源卡住时宁可这一栏空着，也不能把整个看板拖死。
    """
    try:
        stocks = d.get("stocks") or {}
        codes = sorted({p.get("code") for v in stocks.values() for p in v if p.get("code")})
        if not codes:
            return
        from src.工具.price_check import check_prices_cached
        # v2.10.120：走 20 秒缓存（与 /stats/morning_picks 共用同一个缓存）
        px = await _budget(check_prices_cached(codes), 3) or {}
        for v in stocks.values():
            for p in v:
                q = px.get(p.get("code")) or {}
                p["cur_price"] = q.get("price") or 0
                p["pct"] = (round(q["pct"], 2) if q.get("pct") is not None else None)
                _o, _pc = q.get("open") or 0, q.get("prev_close") or 0
                p["open_gap"] = (round((_o - _pc) / _pc * 100, 2) if (_o > 0 and _pc > 0) else None)
    except Exception:
        pass


async def _attach_sparks(d: dict) -> None:
    """给每只票补**当日分时序列**（看板迷你分时图用）：p["spark"] = {"px":[..], "base":昨收, ...}。

    取数走 `src/工具.intraday`（腾讯分时，25 秒缓存、最多 40 只、失败静默）。
    ⚠️ 非交易日拿到的是**上一交易日**的分时（与涨跌幅口径一致）。
    """
    try:
        stocks = d.get("stocks") or {}
        # v2.10.24（2026-10-09 左总"没分时图"）：原来 `sorted(...)` 按代码排序，
        #   而 intraday_sparks 只取前 N 只 ⇒ 拿到的是 000/001/002 深主板那批，
        #   页面上排在后面的 600/300/688 **全部没有分时**（空框）。
        #   改为：**保持页面顺序**取前 N 只 ⇒ 用户看的前 N 只一定有分时。
        codes: list[str] = []
        _seen: set[str] = set()
        for _v in stocks.values():
            for _p in _v:
                _c = _p.get("code")
                if _c and _c not in _seen:
                    _seen.add(_c)
                    codes.append(_c)
        if not codes:
            return
        from src.工具.intraday import intraday_sparks
        # v2.10.38：给分时取数 6 秒预算 —— 卡住就跳过迷你图，不拖死整个看板接口
        # 🔴 v2.10.106（2026-10-20 左总"打开很慢"）：**并发 6 → 12**（只作用于看板这条路径，
        #   不改 intraday 的全局默认）。实测 150 只票：并发6 = 6.46s（正好吃满 6 秒预算 ⇒
        #   接口被拖到 4~6 秒），并发12 = 1.89s、并发20 = 1.28s。取 12 —— 留余量、不激进。
        sp = await _budget(intraday_sparks(codes, concurrency=12), 3) or {}
        for v in stocks.values():
            for p in v:
                s = sp.get(p.get("code"))
                if s:
                    p["spark"] = s
    except Exception:
        pass


def _fallback_board_links(src_root, cfg, date: str = ""):
    """历史快照兜底。

    ⚠️ **v2.10.15 起已不再被 `/board/links` 调用**（左总："不是 9 点才有吗，为什么现在就有"）——
       非交易日 / 当日链路未落盘时一律返回空（`source="closed"` / `"pending"`），
       避免把上一次的票当成今天的显示。**本函数保留**供将来做"查看历史某日快照"时复用，勿随手删。

    链路：消息 tags（粗粒度概念，如「半导体」）→ **申万一级**（半导体 = 电子）
          → 当天快照里出现的、属于该一级的**申万三级行业** → 连线。

    🔴 v2.10.1 修正：不再拿粗粒度名去硬凑申万三级（那必然凑不上、会显示成"消息 0 条"）；
       改为**经一级板块挂靠** —— 对不上就不连（宁缺勿滥）。
    """
    import json
    import sqlite3
    from datetime import datetime, timedelta

    def _read(name):
        try:
            return json.loads((cfg / name).read_text(encoding="utf-8-sig"))
        except Exception:
            return {}

    snap = _read(".morning_snapshot.json")          # 个股（含 sector=申万三级）
    recs = _read(".recs_snapshot.json")             # 9:00 推送那条线推的板块
    scores = _read(".sector_scores.json")           # 板块分 + 理由

    day = date or snap.get("date") or recs.get("date") or scores.get("date") or ""
    picks = snap.get("picks") or []

    # ── 板块 → 个股 ──
    stocks: dict = {}
    for p in picks:
        sec = (p.get("sector") or "").strip()
        if not sec:
            continue
        stocks.setdefault(sec, []).append({
            "code": p.get("code", ""), "name": p.get("name", ""),
            # v2.10.37（2026-10-17 左总"取消 SAB"）：不再输出档位，只输出分数
            "score": p.get("score") or p.get("ai_score") or 0,
        })
    for v in stocks.values():
        v.sort(key=lambda x: -(x.get("score") or 0))

    # ── 板块定价档（用评分理由里的降档文字估算）──
    price_of, reason_of = {}, {}
    for x in (scores.get("sectors") or []):
        s = (x.get("sector") or "").strip()
        r = x.get("reason") or ""
        if not s:
            continue
        price_of[s] = ("已定价" if ("已定价" in r or "已兑现" in r)
                       else ("半定价" if "未落地" in r else "零定价"))
        reason_of[s] = r

    # ── 当天涉及的申万三级行业（顺序：AI 看好度 → 有票 → 其余）──
    #   只保留真正的申万三级（能推出上级的）→ 中间列不再混入粗粒度概念名
    cand: list = []
    for h in (recs.get("data", {}).get("hot_sectors") or []):
        nm = (h.get("name") or "").strip()
        nm = nm.split("(")[0].split("（")[0].strip()
        if nm and nm not in cand:
            cand.append(nm)
    for s in list(stocks) + list(price_of):
        if s not in cand:
            cand.append(s)
    # 🔴 v2.10.97（2026-10-20 全链路统一同花顺）：
    #   板块名**已经是同花顺行业**（半导体/光伏设备/医疗服务…），**不做 sw3→sw1 转换** ——
    #   同花顺名走 `sw3_to_sw1()` 会返回空串（它只认申万三级），会把板块**整体过滤掉**（0 个板块）。
    sec_names = list(cand)
    sw1_to_secs: dict = {}
    for s in sec_names:
        sw1_to_secs.setdefault(s, []).append(s)      # 同花顺只有"行业"一级，自己归自己

    # ── 消息：经【一级板块】挂靠 ──
    messages: list = []
    links: list = []
    if day:
        try:
            lo = (datetime.strptime(day, "%Y-%m-%d") - timedelta(hours=18)).strftime("%Y-%m-%d %H:%M:%S")
            hi = day + " 09:00:00"
            db = src_root / "存储" / "ashare_news.db"
            conn = sqlite3.connect("file:%s?mode=ro" % db.as_posix(), uri=True, timeout=10)
            rows = conn.execute(
                "select source_id,title,url,published_at,tier,tags from news_items "
                "where published_at>=? and published_at<=? and tags like '%sector:%' "
                "order by published_at desc limit 80",
                (lo, hi),
            ).fetchall()
            conn.close()
            for source_id, title, url, published_at, tier, tags in rows:
                hit, seen = [], set()
                try:
                    for t in json.loads(tags or "[]"):
                        if not (isinstance(t, str) and t.startswith("sector:")):
                            continue
                        concept = t[7:].strip()
                        off = display_to_sw1(concept) or concept      # 粗粒度概念 → 申万一级
                        for s in sw1_to_secs.get(off, []):            # 一级 → 当天的三级
                            if s not in seen:
                                seen.add(s)
                                hit.append(s)
                except Exception:
                    pass
                if not hit:
                    continue                       # 对不上就不连
                mid = len(messages)
                messages.append({
                    "id": mid, "title": title or "",
                    "pricing": price_of.get(hit[0], "零定价"), "landing": "",
                    "source": source_id or "", "url": url or "",
                    "published_at": str(published_at or ""),
                    "tier": (tier or "").upper(), "chain": "",
                })
                for s in hit[:2]:
                    links.append({"msg": mid, "sector": s})
                if len(messages) >= 30:
                    break
        except Exception:
            pass

    # ── 板块汇总 ──
    _RANK = {"零定价": 3, "半定价": 2, "已定价": 1}
    _msg_pr = {m["id"]: m["pricing"] for m in messages}
    live_pr: dict = {}
    for l in links:
        s = l["sector"]
        pr = _msg_pr.get(l["msg"], "")
        if pr and (s not in live_pr or _RANK.get(pr, 9) < _RANK.get(live_pr[s], 9)):
            live_pr[s] = pr
    sectors = [{
        "name": s,
        "msg_count": sum(1 for l in links if l["sector"] == s),
        "stock_count": len(stocks.get(s, [])),
        "pricing": live_pr.get(s) or price_of.get(s, ""),
        # v2.10.100：同花顺体系下板块名即"一级"，不做 sw3→sw1 转换（会返回空）
        "sw1": s, "sw1_display": s,
        "reason": (reason_of.get(s, "") or "")[:160],
    } for s in sec_names]
    sectors.sort(key=lambda x: (-(x["stock_count"]), -(x["msg_count"])))

    return {
        "date": day, "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "source": "fallback",
        "messages": messages, "links": links, "sectors": sectors, "stocks": stocks,
    }

@router.get("/", response_class=HTMLResponse)
async def dashboard():
    from fastapi.responses import HTMLResponse as HR
    return HR(
        content=HTML,
        headers={
            "Cache-Control": "no-cache, no-store, must-revalidate",
            "Pragma": "no-cache",
            "Expires": "0",
        },
    )
