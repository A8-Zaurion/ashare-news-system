"""独立消息看板 — SAB三级+板块侧栏+可点击链接，全屏单一页面。"""
from fastapi import APIRouter
from fastapi.responses import HTMLResponse

from src.工具.logging_config import get_logger

logger = get_logger(__name__)

router = APIRouter(tags=["消息看板"])

# v2.10.54：正在跑受益链的消息 id（防重复点击重复烧钱）
_ANALYZING: set = set()

# 🔴 v2.10.129（2026-10-21 23:22）：手动分析**全局串行锁** —— 一次只跑一个。
#   原因：`run_manual_benefit_chain` 是"读结果文件 → 算 → 整体覆盖写"，
#   两个并发时后完成的会把先完成的整份结果覆盖掉（左总看到"两个分析都取消"）。
import asyncio as _asyncio
_ANALYZE_LOCK = _asyncio.Lock()

HTML = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Cache-Control" content="no-cache, no-store, must-revalidate">
<meta http-equiv="Pragma" content="no-cache">
<meta http-equiv="Expires" content="0">
<title>华尔街之狼 · 消息看板</title>
<style>
*,*::before,*::after{margin:0;padding:0;box-sizing:border-box}

:root{
  --bg:#04060d;
  --card:rgba(24,30,52,.72);
  --card-solid:rgb(24,30,52);
  --fill:rgba(62,72,108,.35);
  --separator:rgba(130,150,225,.14);
  --text:rgb(205,215,232);
  --text-secondary:rgb(150,162,195);
  --text-tertiary:rgb(110,122,158);
  --accent:rgb(82,142,255);
  --accent2:rgb(146,104,255);
  --green:rgb(48,209,88);
  --red:rgb(255,84,94);
  --orange:rgb(255,170,58);
  --yellow:rgb(255,214,10);
  --radius-lg:20px;
  --radius-sm:8px;
  --font-serif:"Noto Serif SC","Source Han Serif SC","Songti SC","SimSun",serif;
}

html{font-size:15px;background:var(--bg)}
body{
  font-family:var(--font-serif);
  background:var(--bg);
  color:var(--text);
  font-weight:500;letter-spacing:.1px;
  -webkit-font-smoothing:antialiased;
}

/* ── 深空背景：网格 + 三色光晕 + 扫描线（纯CSS装饰） ── */
body::before{
  content:"";position:fixed;inset:0;z-index:-2;pointer-events:none;
  background:
    radial-gradient(1200px 800px at 12% -12%, rgba(82,142,255,.12), transparent 60%),
    radial-gradient(1000px 760px at 108% 18%, rgba(146,104,255,.10), transparent 60%),
    radial-gradient(900px 660px at 50% 125%, rgba(48,209,88,.05), transparent 60%),
    radial-gradient(700px 520px at 82% 78%, rgba(255,120,255,.03), transparent 60%),
    linear-gradient(rgba(130,150,225,.04) 1px, transparent 1px),
    linear-gradient(90deg, rgba(130,150,225,.04) 1px, transparent 1px);
  background-size:auto,auto,auto,auto,46px 46px,46px 46px;
}
/* v2.10.14（左总："特效减少一点 + 每隔几秒就闪一下的那个特效也删了，太卡了"）：
   **删除全屏扫描线** —— 原来 `position:fixed;inset:0` + `mix-blend-mode:screen`
   + `animation:scan 10s linear infinite`，等于每 10 秒在整屏做一次全屏混合，
   与"每 15 秒全量重渲染 2845 行"叠加，就是卡 + 闪的主因。 */
::-webkit-scrollbar{width:5px}
::-webkit-scrollbar-track{background:transparent}
::-webkit-scrollbar-thumb{background:rgba(140,160,255,.22);border-radius:99px}
::-webkit-scrollbar-thumb:hover{background:rgba(140,160,255,.4)}

.app{max-width:1300px;margin:0 auto;padding:16px 20px 32px}

/* Header */
.header{
  position:sticky;top:8px;z-index:10;
  display:flex;align-items:center;justify-content:space-between;
  padding:13px 20px;margin-bottom:10px;
  background:rgba(24,30,52,.6);
  backdrop-filter:saturate(170%) blur(22px);
  -webkit-backdrop-filter:saturate(170%) blur(22px);
  border-radius:var(--radius-lg);
  border:1px solid rgba(140,160,255,.16);
  box-shadow:0 8px 36px rgba(0,0,0,.35),inset 0 1px 0 rgba(255,255,255,.05);
  animation:cardIn .45s ease both;
}
@keyframes cardIn{from{opacity:0;transform:translateY(12px) scale(.985)}to{opacity:1;transform:none}}
.header h1{
  font-size:1.35rem;font-weight:700;letter-spacing:.5px;font-family:var(--font-serif);
  background:linear-gradient(92deg,#fff 0%,#a6bfff 55%,#c3aeff 100%);
  -webkit-background-clip:text;background-clip:text;-webkit-text-fill-color:transparent;
}
.header-right{display:flex;align-items:center;gap:12px;font-size:.82rem;color:var(--text-tertiary)}
.header-refresh{font-size:.68rem;color:var(--text-tertiary);font-family:var(--font-serif)}
.dot{width:6px;height:6px;border-radius:50%;background:var(--green);display:inline-block;margin-right:4px;box-shadow:0 0 8px rgba(48,209,88,.8);animation:pulse 1.6s ease infinite}
@keyframes pulse{0%,100%{opacity:1;box-shadow:0 0 6px rgba(48,209,88,.6)}50%{opacity:.55;box-shadow:0 0 14px rgba(48,209,88,1)}}

/* ===== Main layout: sidebar + content ===== */
.main-layout{display:flex;gap:8px;align-items:flex-start}
.main-layout > .content-area{flex:1;min-width:0}

/* ===== Sector Sidebar ===== */
.sector-sidebar{
  width:138px;flex-shrink:0;
  background:var(--card);
  backdrop-filter:saturate(160%) blur(24px);
  -webkit-backdrop-filter:saturate(160%) blur(24px);
  border-radius:var(--radius-lg);
  border:1px solid rgba(140,160,255,.14);
  box-shadow:0 10px 44px rgba(0,0,0,.4),inset 0 1px 0 rgba(255,255,255,.05);
  overflow:hidden;
  position:sticky;top:80px;
}
/* v2.10.14：入场动画只在首次加载播（原先每 60 秒重渲染侧栏都重放一遍） */
body.first-paint .sector-sidebar{animation:cardIn .5s ease both}
.sector-sidebar-head{
  font-size:.68rem;font-weight:620;color:var(--text-secondary);
  padding:10px 12px 8px;
  border-bottom:1px solid rgba(140,160,255,.08);
  letter-spacing:.3px;
  background:linear-gradient(180deg,rgba(140,160,255,.07),transparent);
}
.sector-sidebar-list{display:flex;flex-direction:column}
.sector-item{
  display:flex;align-items:center;gap:5px;
  padding:9px 12px;cursor:pointer;
  font-size:.7rem;font-weight:510;
  color:var(--text-secondary);
  transition:all .14s;
  border-left:2px solid transparent;
}
.sector-item:hover{
  background:rgba(120,150,255,.08);
  color:var(--text);
}
.sector-item.on{
  background:linear-gradient(90deg,rgba(82,142,255,.16),rgba(82,142,255,.04));
  color:var(--accent);
  border-left-color:var(--accent);
  box-shadow:inset 0 0 18px rgba(82,142,255,.08);
}
.sector-item-icon{font-size:.72rem;line-height:1;width:16px;text-align:center;flex-shrink:0}
.sector-item-name{flex:1;min-width:0;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.sector-item-heat{
  font-size:.6rem;font-weight:620;font-family:var(--font-serif);
  color:var(--text-tertiary);background:rgba(120,150,255,.1);
  padding:0 5px;border-radius:99px;flex-shrink:0;
}
.sector-item.on .sector-item-heat{
  background:rgba(82,142,255,.18);color:var(--accent);
  box-shadow:0 0 8px rgba(82,142,255,.25) inset;
}
.sector-item-all{
  font-weight:620;border-bottom:1px solid rgba(140,160,255,.1);
}

/* Controls row: tier tabs + count + search */
.controls{
  display:flex;align-items:center;gap:8px;padding:10px 16px;flex-wrap:wrap;
  background:var(--card);
  backdrop-filter:saturate(160%) blur(24px);
  -webkit-backdrop-filter:saturate(160%) blur(24px);
  border-radius:var(--radius-lg);
  border:1px solid rgba(140,160,255,.14);
  box-shadow:0 10px 44px rgba(0,0,0,.4),inset 0 1px 0 rgba(255,255,255,.05);
  margin-bottom:8px;
}
body.first-paint .controls{animation:cardIn .5s ease both}
.tabs{display:flex;gap:4px}
.tab{
  cursor:pointer;padding:6px 18px;border-radius:99px;font-size:.74rem;font-weight:540;
  color:var(--text-secondary);background:rgba(62,72,108,.3);border:none;transition:all .15s;
  font-family:var(--font-serif);
}
.tab:hover{color:var(--text);background:rgba(120,150,255,.15)}
.tab.on{background:linear-gradient(135deg,var(--accent),var(--accent2));color:#fff;box-shadow:0 0 16px rgba(82,142,255,.4)}
/* v2.10.37（2026-10-17 左总"取消 SAB"）：档位筛选按钮样式（.tab-S/.tab-A/.tab-B）已随按钮组删除 */
.count-badge{font-size:.72rem;color:var(--text-tertiary);margin-left:auto}
.sort-toggle{
  cursor:pointer;padding:5px 14px;border-radius:99px;font-size:.7rem;font-weight:540;
  color:var(--text-secondary);background:rgba(62,72,108,.3);border:1px solid var(--separator);
  transition:all .15s;white-space:nowrap;font-family:var(--font-serif);
}
.sort-toggle:hover{color:var(--text);border-color:rgba(150,185,255,.35)}
.sort-toggle.on{background:rgba(82,142,255,.16);color:var(--accent);border-color:rgba(82,142,255,.35);box-shadow:0 0 12px rgba(82,142,255,.15) inset}
.sort-toggle-icon{font-size:.7rem;margin-right:2px}
/* v2.10.35（左总"加一个交互按键，可以换成只有淘汰的消息和被选上的消息"）：链路状态筛选按键 */
.status-filter{display:flex;gap:4px}
.status-pill{
  cursor:pointer;padding:5px 14px;border-radius:99px;font-size:.7rem;font-weight:540;
  color:var(--text-secondary);background:rgba(62,72,108,.3);border:1px solid var(--separator);
  transition:all .15s;white-space:nowrap;font-family:var(--font-serif);
}
.status-pill:hover{color:var(--text);border-color:rgba(150,185,255,.35)}
.status-pill.on{background:rgba(82,142,255,.16);color:var(--accent);border-color:rgba(82,142,255,.35);box-shadow:0 0 12px rgba(82,142,255,.15) inset}
.status-pill.on-picked{background:rgba(48,209,88,.14);color:var(--green);border-color:rgba(48,209,88,.35);box-shadow:0 0 10px rgba(48,209,88,.12) inset}
.status-pill.on-out{background:rgba(120,130,160,.2);color:var(--text);border-color:rgba(120,130,160,.42)}
.status-pill.on-deep{background:rgba(255,170,58,.16);color:var(--orange);border-color:rgba(255,170,58,.36);box-shadow:0 0 10px rgba(255,170,58,.12) inset}
.search-box{
  padding:5px 14px;border-radius:99px;font-size:.72rem;
  background:rgba(62,72,108,.3);border:1px solid var(--separator);
  color:var(--text);outline:none;font-family:var(--font-serif);width:160px;
  transition:border-color .15s,box-shadow .15s;
}
.search-box:focus{border-color:var(--accent);box-shadow:0 0 12px rgba(82,142,255,.2)}
.search-box::placeholder{color:var(--text-tertiary)}

/* v2.10.53（左总"人工深筛"）：入选深筛 → 受益链 → 板块 */
.deep-panel{margin:0 0 10px;padding:9px 13px;border-radius:var(--radius-lg);background:rgba(48,209,88,.055);border:1px solid rgba(48,209,88,.22)}
.deep-head{font-size:.72rem;color:var(--green);font-weight:560;margin-bottom:6px;font-family:var(--font-serif)}
.deep-ts{font-size:.56rem;color:var(--text-tertiary);margin-left:8px;font-weight:400}
.deep-row{display:flex;gap:10px;align-items:baseline;padding:4px 0;border-top:1px solid rgba(150,185,255,.08);font-family:var(--font-serif)}
.deep-row:first-child{border-top:none}
.deep-t{color:var(--text);font-size:.64rem;flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.deep-chain{color:var(--text-secondary);font-size:.56rem;flex:2;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.deep-sec{color:var(--orange);font-size:.6rem;white-space:nowrap}

/* News list */
.news-list{display:flex;flex-direction:column;gap:1px;background:var(--separator);border-radius:var(--radius-lg);overflow:hidden;box-shadow:0 10px 44px rgba(0,0,0,.35)}
/* v2.10.14 性能（左总："太卡了"）：实测 **18 FPS**（消息行 2845 条）。
   ① 去掉每行的 `backdrop-filter: blur(14px)` —— 2845 个模糊层是大头；
   ② 去掉 `will-change:transform` / `transform-style:preserve-3d` —— 强制创建 2845 个合成层；
   ③ 入场动画（rowIn）改为**只在首次加载播**（原先每 15 秒全量重渲染都重放 2845 遍）；
   ④ 删掉每行的斜光扫过（rowSweep）—— 2845 个动画同时跑。 */
.news-row{
  display:flex;gap:0;align-items:stretch;
  background:var(--card);
  transition:background .14s;
  min-height:0;
  position:relative;overflow:hidden;
}
body.first-paint .news-row{animation:rowIn .25s ease both}
@keyframes rowIn{from{opacity:0;transform:translateY(4px)}to{opacity:1;transform:none}}
/* v2.10.16（左总："这个消息看板不要这么亮眼了，有交互就行，特效再少点"）：
   原来 S/A 是**整行渐变底 + 彩色描边**，hover 再叠金色光晕、徽章还是渐变色块 —— 深色底上极刺眼。
   现在：**行一律普通底色**，等级只用**徽章文字颜色**区分（S 金 / A 橙 / B 红），
   交互只保留「hover 背景变亮」，不加上浮、不加光晕。 */
.news-row:hover{background:rgba(120,150,255,.055)}
/* v2.10.58：原 `.news-tier`（SAB 档位列）+ `.tier-S/A/B` 样式已删除（档位制度废弃） */
.news-body{flex:1;padding:12px 16px;min-width:0}
.news-title{font-family:var(--font-serif);font-size:1.1rem;line-height:1.55;color:var(--text)}
.news-title a{color:var(--text);text-decoration:none;transition:color .12s}
.news-title a:hover{color:var(--accent);text-decoration:underline}
.news-title a:visited{color:var(--text-secondary)}
.news-sub{display:flex;align-items:center;gap:8px;margin-top:3px;flex-wrap:wrap}
.news-src{font-size:.5rem;color:var(--text-tertiary);font-weight:540}
.news-time{font-size:.5rem;color:var(--text-tertiary)}
.tag{font-size:.48rem;padding:1px 5px;border-radius:99px;background:rgba(62,72,108,.35);color:var(--text-tertiary)}
.tag-blue{background:rgba(82,142,255,.16);color:var(--accent);border:1px solid rgba(82,142,255,.25)}
.tag-amber{background:rgba(255,170,58,.18);color:var(--orange);border:1px solid rgba(255,170,58,.25)}
.tag-green{background:rgba(48,209,88,.16);color:var(--green);border:1px solid rgba(48,209,88,.25)}
/* v2.10.59：AI 判为利好后打的受益板块（金黄，与采集层词表的橙色 tag-amber 区分开） */
.tag-ai{background:rgba(255,214,10,.18);color:#ffd60a;border:1px solid rgba(255,214,10,.38);font-weight:700}
.news-importance{font-size:.46rem;color:var(--text-tertiary);margin-left:auto;font-family:var(--font-serif)}
/* v2.10.34（左总"消息全保留 + 每条打标签"）：链路状态徽章
   进深筛=绿（参与了选板块）/ 进初筛=橙（过了初筛）/ 淘汰=灰 */
.news-status{font-size:.46rem;padding:1px 6px;border-radius:99px;font-weight:640;letter-spacing:.3px;margin-right:6px;white-space:nowrap}
.st-deep{background:rgba(48,209,88,.16);color:var(--green);border:1px solid rgba(48,209,88,.28)}
.st-filtered{background:rgba(255,170,58,.18);color:var(--orange);border:1px solid rgba(255,170,58,.28)}
/* v2.10.41（左总"按利好程度排序"）：利好强度档徽章 T0/T1/T2（T3 弱档不显示） */
.news-lv{font-size:.44rem;padding:1px 5px;border-radius:4px;font-weight:700;margin-right:5px;white-space:nowrap;letter-spacing:.2px}
.lv-T0{background:rgba(255,214,10,.22);color:#ffd60a;border:1px solid rgba(255,214,10,.5)}
.lv-T1{background:rgba(255,159,10,.18);color:#ff9f0a;border:1px solid rgba(255,159,10,.4)}
.lv-T2{background:rgba(120,170,255,.14);color:#8fb8ff;border:1px solid rgba(120,170,255,.32)}
.st-out{background:rgba(120,130,160,.14);color:var(--text-tertiary);border:1px solid rgba(120,130,160,.22)}
/* v2.10.55：初筛重要度分（只在入选行显示，80+ 金 / 60-79 蓝 / <60 灰） */
.news-score{font-size:.73rem;padding:2px 8px;border-radius:5px;font-weight:800;margin-right:7px;white-space:nowrap;font-family:var(--font-serif);min-width:30px;text-align:center;display:inline-block;letter-spacing:.2px;vertical-align:1px}
.news-score.sc-hi{background:rgba(255,214,10,.24);color:#ffdf4d;border:1px solid rgba(255,214,10,.6);text-shadow:0 0 8px rgba(255,214,10,.25)}
.news-score.sc-mid{background:rgba(120,170,255,.18);color:#a8c8ff;border:1px solid rgba(120,170,255,.42)}
.news-score.sc-lo{background:rgba(120,130,160,.14);color:var(--text-tertiary);border:1px solid rgba(120,130,160,.24)}
/* v2.10.55：同事件合并提示 */
.news-dup{font-size:.5rem;color:var(--text-tertiary);opacity:.82;white-space:nowrap}
/* v2.10.57：三档可信度标记（★高可信 / 备选）
   ⚠️ 类名必须用 `news-tbadge`：`news-tier` 已被第 243 行【旧的 SAB 档位列】占用（flex + padding:14px），
   复用会把自己的 span 撑成整行、背景拉成一根金条（2026-10-17 实测踩到）。 */
.news-tbadge{font-size:.56rem;padding:2px 7px;border-radius:5px;font-weight:700;margin-right:7px;white-space:nowrap;display:inline-block;vertical-align:middle}
.news-tbadge.tier-hi{background:rgba(255,214,10,.20);color:#ffd60a;border:1px solid rgba(255,214,10,.55);text-shadow:0 0 8px rgba(255,214,10,.22)}
.news-tbadge.tier-lo{background:rgba(120,130,160,.12);color:var(--text-tertiary);border:1px solid rgba(120,130,160,.24);font-weight:600}

/* ===== AI按钮 & 聊天窗口 ===== */
.news-ai{display:flex;align-items:center;padding:0 10px;flex-shrink:0}
.ai-btn{
  cursor:pointer;font-size:.72rem;font-weight:540;
  color:var(--accent);background:rgba(82,142,255,.12);border:1px solid rgba(82,142,255,.25);
  transition:all .15s;white-space:nowrap;font-family:var(--font-serif);
}
.ai-btn:hover{background:rgba(82,142,255,.24);color:#fff;border-color:rgba(82,142,255,.45);box-shadow:0 0 12px rgba(82,142,255,.3)}
/* v2.10.53（左总"人工深筛"）：「入选」按钮 —— 点一下把该消息放进"入选深筛"，再点取消。只在入选行显示。 */
.pick-btn{
  cursor:pointer;font-size:.72rem;font-weight:540;padding:4px 10px;border-radius:99px;
  color:var(--green);background:rgba(48,209,88,.12);border:1px solid rgba(48,209,88,.26);
  transition:all .15s;white-space:nowrap;font-family:var(--font-serif);margin-right:6px;
}
.pick-btn:hover{background:rgba(48,209,88,.24);color:#fff;border-color:rgba(48,209,88,.45)}
.pick-btn.on{background:rgba(48,209,88,.32);color:#fff;border-color:rgba(48,209,88,.62)}
.pick-btn:disabled{opacity:.55;cursor:default}
/* v2.10.54：入选深筛行上的「🔗 分析」按钮（受益链只在点它时才跑） */
.an-btn{font-size:12px;padding:3px 9px;margin-left:6px;border-radius:6px;cursor:pointer;
  font-family:inherit;background:rgba(120,150,255,.14);color:#b9c8ff;
  border:1px solid rgba(120,150,255,.34);transition:all .15s}
.an-btn:hover{background:rgba(120,150,255,.26);color:#fff;border-color:rgba(120,150,255,.55)}
.an-btn:disabled{opacity:.55;cursor:default}
.an-btn.busy{background:rgba(255,180,60,.2);color:#ffd489;border-color:rgba(255,180,60,.45)}
/* 聊天窗口 */
.ai-chat-overlay{
  display:none;position:fixed;inset:0;z-index:999;
  background:rgba(2,4,12,.65);backdrop-filter:blur(6px);
  -webkit-backdrop-filter:blur(6px);
  justify-content:center;align-items:center;
  animation:fadeIn .18s ease both;
}
@keyframes fadeIn{from{opacity:0}to{opacity:1}}
.ai-chat-overlay.show{display:flex}
.ai-chat{
  background:var(--card);
  backdrop-filter:saturate(160%) blur(24px);
  -webkit-backdrop-filter:saturate(160%) blur(24px);
  border-radius:var(--radius-lg);
  border:1px solid rgba(140,160,255,.18);
  width:92vw;max-width:620px;height:78vh;max-height:700px;
  display:flex;flex-direction:column;
  box-shadow:0 24px 80px rgba(0,0,0,.6),0 0 40px rgba(82,142,255,.08);
  animation:chatIn .22s ease both;
}
@keyframes chatIn{from{opacity:0;transform:translateY(14px) scale(.97)}to{opacity:1;transform:none}}
.ai-chat-head{
  display:flex;align-items:center;justify-content:space-between;
  padding:12px 18px;border-bottom:1px solid var(--separator);
  font-size:.82rem;font-weight:620;flex-shrink:0;
  background:linear-gradient(180deg,rgba(140,160,255,.08),transparent);
}
.ai-chat-close{
  cursor:pointer;width:28px;height:28px;display:flex;align-items:center;justify-content:center;
  border-radius:99px;font-size:1rem;color:var(--text-tertiary);transition:all .12s;
  border:none;background:transparent;font-family:var(--font-serif);
}
.ai-chat-close:hover{background:rgba(120,150,255,.15);color:var(--text)}
.ai-chat-ctx{
  font-size:.68rem;color:var(--text-tertiary);padding:8px 18px;
  border-bottom:1px solid rgba(140,160,255,.06);flex-shrink:0;
  white-space:nowrap;overflow:hidden;text-overflow:ellipsis;
}
.ai-chat-ctx strong{color:var(--text-secondary);font-weight:540}
.ai-chat-msgs{
  flex:1;overflow-y:auto;padding:12px 16px;
  display:flex;flex-direction:column;gap:8px;
}
.ai-chat-placeholder{
  color:var(--text-tertiary);text-align:center;padding:40px 0;font-size:.76rem;
  margin:auto;
}
.ai-msg{display:flex;max-width:90%;animation:msgIn .2s ease both}
@keyframes msgIn{from{opacity:0;transform:translateY(6px)}to{opacity:1;transform:none}}
.ai-msg.user{align-self:flex-end}
.ai-msg.assistant{align-self:flex-start}
.ai-msg-bubble{
  padding:10px 14px;border-radius:14px;font-size:.76rem;line-height:1.65;
  white-space:pre-wrap;word-break:break-word;
}
.ai-msg.user .ai-msg-bubble{
  background:linear-gradient(135deg,rgba(82,142,255,.3),rgba(146,104,255,.2));color:#fff;
  border-bottom-right-radius:4px;
  box-shadow:0 2px 14px rgba(82,142,255,.2);
}
.ai-msg.assistant .ai-msg-bubble{
  background:rgba(62,72,108,.4);color:var(--text);
  border-bottom-left-radius:4px;
  border:1px solid rgba(140,160,255,.1);
}
.ai-msg-typing .ai-msg-bubble{
  background:rgba(62,72,108,.4);color:var(--text-tertiary);font-size:.7rem;
  padding:8px 14px;
}
.ai-chat-input-area{
  display:flex;gap:8px;padding:10px 14px 14px;
  border-top:1px solid var(--separator);flex-shrink:0;
}
.ai-chat-input{
  flex:1;padding:9px 14px;border-radius:10px;font-size:.76rem;
  background:rgba(62,72,108,.3);border:1px solid var(--separator);
  color:var(--text);outline:none;font-family:var(--font-serif);
  resize:none;min-height:38px;max-height:90px;
  transition:border-color .15s,box-shadow .15s;
}
.ai-chat-input:focus{border-color:var(--accent);box-shadow:0 0 12px rgba(82,142,255,.2)}
.ai-chat-input::placeholder{color:var(--text-tertiary)}
.ai-chat-send{
  cursor:pointer;padding:8px 16px;border-radius:10px;font-size:.76rem;font-weight:540;
  color:#fff;background:linear-gradient(135deg,var(--accent),var(--accent2));
  border:none;
  transition:all .12s;font-family:var(--font-serif);flex-shrink:0;
  box-shadow:0 2px 14px rgba(82,142,255,.3);
}
.ai-chat-send:hover{opacity:.88;box-shadow:0 2px 20px rgba(82,142,255,.5)}
.ai-chat-send:disabled{opacity:.4;pointer-events:none}
@media(max-width:640px){
  .ai-chat{width:100vw;height:100vh;max-height:none;border-radius:0}
}

.loading{color:var(--text-tertiary);text-align:center;padding:60px;font-size:.82rem}
.empty{color:var(--text-tertiary);text-align:center;padding:60px;font-size:.86rem}
.footer{text-align:center;font-size:.62rem;color:var(--text-tertiary);padding:10px 0;margin-top:10px}

/* ===== Responsive ===== */
@media(max-width:860px){
  .main-layout{flex-direction:column}
  .sector-sidebar{
    width:100%;position:static;
    border-radius:var(--radius-lg);
  }
  .sector-sidebar-list{flex-direction:row;flex-wrap:wrap;gap:2px;padding:4px}
  .sector-item{border-left:none;border-bottom:2px solid transparent;padding:6px 10px;font-size:.65rem;border-radius:6px}
  .sector-item.on{border-left:none;border-bottom-color:var(--accent)}
  .sector-item-all{border-bottom:2px solid rgba(140,160,255,.1)}
  .sector-sidebar-head{display:none}
  .controls{flex-direction:column;align-items:flex-start}
  .search-box{width:100%}
}
@media(prefers-reduced-motion:reduce){*{animation:none!important;transition:none!important}}
</style>
</head>
<body class="first-paint">
<div class="app">

<div class="header">
  <h1>📰 华尔街之狼 · 消息看板 <span style="font-size:0.6rem;color:var(--text-tertiary);font-weight:400">v250730</span></h1>
  <div class="header-right">
    <span class="dot"></span><span id="status">连接中</span>
    <span class="header-refresh" id="countdown">刷新 --s</span>
    <span id="clock">--</span>
    <span style="font-size:.65rem;color:var(--text-tertiary)" id="winLabel"></span>
  </div>
</div>

<div class="main-layout">

  <!-- 左侧板块竖排列表 -->
  <div class="sector-sidebar" id="sectorSidebar">
    <div class="sector-sidebar-head">热门板块</div>
    <div class="sector-sidebar-list" id="sectorList">
      <div class="sector-item sector-item-all on" onclick="selectSector('')" id="sec-all">
        <span class="sector-item-icon">🏠</span>
        <span class="sector-item-name">全部</span>
      </div>
      <div class="loading" style="padding:16px;font-size:.65rem">加载中...</div>
    </div>
  </div>

  <!-- 右侧内容区 -->
  <div class="content-area">

    <div class="controls">
      <!-- v2.10.37（2026-10-17 左总"取消 SAB"）：档位筛选组（全部 / S 政策 / A 产业 / B 动态）已删除 -->
      <!-- v2.10.42（2026-10-17 左总"没用的消息别进看板"）：默认只看入选，淘汰的要显式切"全部" -->
      <div class="status-filter">
        <span class="status-pill on-picked" id="st-f" onclick="selectStatus('f')">入选（初筛+深筛）</span>
        <span class="status-pill" id="st-d" onclick="selectStatus('d')">只看深筛</span>
        <span class="status-pill" id="st-all" onclick="selectStatus('all')">全部（含淘汰）</span>
      </div>
      <input class="search-box" id="searchInput" placeholder="搜索标题/代码..." oninput="applyFilters()">
      <span class="sort-toggle on" id="sortToggle" onclick="toggleSort()" title="排序：①初筛状态 ②政策/行业 ③重要度 ④时间">⭐ 初筛优先</span>
      <span class="count-badge" id="resultCount">--</span>
    </div>

    <!-- v2.10.53（左总"人工深筛"）：入选深筛 → 受益链 → 板块（人工点选后约 1 分钟出结果） -->
    <div class="deep-panel" id="deepPanel" style="display:none">
      <div class="deep-head">🔎 入选深筛 · 受益链<span class="deep-ts" id="deepTs"></span>
        <button id="deepAllBtn" onclick="analyzeAll()"
          style="margin-left:10px;padding:3px 10px;font-size:12px;cursor:pointer;border:1px solid #4a7;background:#1e3a2a;color:#7fd;border-radius:4px">🔗 分析全部</button>
      </div>
      <div class="deep-body" id="deepBody"></div>
    </div>

    <div class="news-list" id="newsList"><div class="loading">加载中...</div></div>

    <div class="footer">新闻 15s · 板块热度 60s 刷新 · <span id="lastUpdate">--</span></div>

  </div>
</div>

</div>

<!-- AI 聊天窗口 -->
<div class="ai-chat-overlay" id="aiChatOverlay" onclick="if(event.target===this)closeChat()">
  <div class="ai-chat">
    <div class="ai-chat-head">
      <span>🤖 AI 短线分析</span>
      <button class="ai-chat-close" onclick="closeChat()">✕</button>
    </div>
    <div class="ai-chat-ctx" id="aiChatCtx"></div>
    <div class="ai-chat-msgs" id="aiChatMsgs">
      <div class="ai-chat-placeholder">💡 输入你的问题，AI 帮你分析这条新闻<br>支持多轮追问</div>
    </div>
    <div class="ai-chat-input-area">
      <textarea class="ai-chat-input" id="aiChatInput" rows="1" placeholder="输入你的问题，Enter 发送..."></textarea>
      <button class="ai-chat-send" id="aiChatSend" onclick="sendChat()">发送</button>
    </div>
  </div>
</div>

<script>
const API='/api/v1';
const HOLIDAYS=new Set(/*HOLIDAYS_PLACEHOLDER*/);
// v2.7.45：消息看板分时段。
// v2.10.34（左总"消息全保留+打标签"）：交易日 9:00-15:00 = 【全量消息 + 三档标签】，
//   **不再压缩**（原来只显示初筛后的 55 条）；选股跑完即冻结，15:00 收盘解冻。
//   其余时间（15:00后→次日9:00、盘前、非交易日）仍为全量收集（无标签）。
function isFilteredMode(){
  let now=new Date();
  let bjH=(now.getUTCHours()+8)%24,bjM=now.getUTCMinutes();
  let bjDate=new Date(Date.UTC(now.getUTCFullYear(),now.getUTCMonth(),now.getUTCDate(),-8,0,0));
  if(now.getUTCHours()+8>=24)bjDate.setDate(bjDate.getDate()+1);
  let mins=bjH*60+bjM;
  if(!isTradingDay(bjDate))return false;   // 非交易日→全量
  return mins>=540&&mins<900;              // 交易日 9:00-15:00→全量+标签
}
let allNews=[],curTier='all',allSectors=[],curSector='',curSort='importance',curStatus='f',windowStart=null;
// ↑ v2.10.42（2026-10-17 左总"没用的消息别进看板"）：默认 curStatus='f' = 只看入选（初筛+深筛）
// v2.10.34：盘中冻结 —— 选股跑完（初筛落盘）后停掉自动刷新，15:00 收盘解冻
let frozen=false,newsTimer=null,secTimer=null;
// 🔴 v2.10.82（2026-10-18 18:55 左总"左侧那个板块栏要一起删 要"）；原误标 v2.10.75，2026-10-19 修正编号：
//   左侧「热门板块」侧栏**整个关掉** —— 不再请求 /stats/hot_sectors、不起 60s/300s 定时器、DOM 直接隐藏。
//   理由：消息上已经不显示板块了，这个筛选栏既对不上消息、又白跑接口（还占一列宽度）。
//   要恢复：改成 true 即可（DOM 隐藏 + 定时器都由这个开关控制）。
const SHOW_SECTOR_SIDEBAR=false;
// v2.10.39（2026-10-13 左总"消息看板的板块也没有了"）：板块侧栏的**自愈重试**。
//   🔴 事故链：服务连接池卡死 → `/stats/hot_sectors` 也超时 → 侧栏只剩"全部"；
//      而 `freeze()`（选股跑完 9:16 触发）又把 `secTimer` 清了 ⇒ 页面**永远停在空板块**，
//      不刷新就再也回不来（本次左总"还是没有"就是这么来的）。
//   ⇒ 两条自愈：① 拿到空列表/请求失败就退避重试；② 冻结时板块保留 5 分钟慢心跳。
let secRetry=null,secBackoff=20000;
// v2.10.13：板块已按【申万一级】合并（如"人工智能"含 计算机软件/低空经济…），
//   筛选要按 members（该一级下的**原始话题名**）去比消息 tags，否则点了没结果。
let curSecMembers=[];

// 判断是否为交易日（排除周末+节假日）
function isTradingDay(d){
  // d: Date对象（北京时间）
  let w=d.getDay(); // 0=日 6=六
  if(w===0||w===6)return false;
  let ds=d.getFullYear()+'-'+String(d.getMonth()+1).padStart(2,'0')+'-'+String(d.getDate()).padStart(2,'0');
  return !HOLIDAYS.has(ds);
}

// 获取上一个交易日（往前回溯跳过周末和节假日）
function prevTradingDay(d){
  let p=new Date(d);
  do{p.setDate(p.getDate()-1);}while(!isTradingDay(p));
  return p;
}

const BAD=['跌停','暴跌','崩盘','减持','处罚','立案','退市','亏损','闪崩','ST','净卖出','问询','监管函','警示函','跌超','暴雷','停牌','终止上市','监管措施','行政监管','处罚决定','通报批评','公开谴责','责令改正','立案调查','冻结','强制平仓','被动减持','退市风险','破产','违约','诉讼','仲裁','债务逾期','商誉减值','业绩下滑','预亏','同比下降','大幅下降','问询函','留置','轮候冻结','司法划转','披星戴帽','重整申请'];
const STALE=['董事会决议','股东大会决议','监事会决议','正式公告','官方批复','核准批复','注册批复','备考合并','审阅报告','法律意见书','独立财务顾问','承诺函','说明公告','季度报告','年度报告','半年报','年报摘要','信息披露','公司章程','募集资金','闲置募集','现金管理','委托理财','提供担保','担保额度','对外担保','关联交易','计提减值','资产减值','人事变动','更正公告','补充公告','审计报告','证券代码','公告编号','本公司及董事会','误导性陈述','释义','重要内容提示','会计政策','管理制度','股东大会','年报','信息披露管理制度'];

// SABC 客户端分级（与dashboard一致）
// 🔴 v2.10.58（2026-10-17 左总"把 SABC 全部清掉，代码里也不要"）：
//    **删除 getTier() / TO / SKW / AKW** —— 实测它算完只在 `curTier!=='all'` 里用，
//    而 curTier 永远等于 'all'（档位筛选按钮在 v2.10.37 就下线了）⇒ **纯死代码，白算一遍**。

function esc(s){return s.replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;');}

// v2.10.37（2026-10-17 左总"取消 SAB"）：selectTab / curTier 档位筛选已删除（按钮组一并下线，无调用）

// v2.10.53（2026-10-15 左总"人工深筛"）：链路状态筛选 —— 入选初筛 / 入选深筛。
//   · 入选初筛 = AI 初筛留下的（.filtered_news.json）
//   · 入选深筛 = **人工在看板点「入选」的**（.manual_deep_news.json）—— 深筛暂由人工替代
//   ⚠️ 状态标签只在交易日选股跑完后才有；其余时段选它们会显示 0 条并给提示。
function selectStatus(s){
  curStatus=s;
  document.querySelectorAll('.status-pill').forEach(e=>e.classList.remove('on','on-picked','on-deep'));
  let el=document.getElementById('st-'+s);
  if(s==='all')el.classList.add('on');
  else if(s==='f')el.classList.add('on-picked');
  else el.classList.add('on-deep');
  applyFilters();
}

// v2.10.53（2026-10-15 左总"人工深筛"）：点「入选」→ 写入 配置/.manual_deep_news.json；再点 → 取消。
//   入选后由 WorkBuddy 做受益链分析（点击后约 1 分钟触发；未触发则自动任务兜底）。
async function toggleDeepPick(btn){
  const nid=btn.dataset.nid;
  if(btn.disabled)return;
  btn.disabled=true;
  try{
    const r=await fetch('/news-board/manual-deep',{
      method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({id:nid})
    });
    const j=await r.json();
    if(!j||!j.ok)throw new Error((j&&j.msg)||'服务返回异常');
    // v2.10.54：取消入选 → 连这条的受益链结果一起没了，顶部区域要立刻反映
    refreshDeepChains();
    // v2.10.54（左总"取消回退不了"）：**重拉列表**，让状态徽章/筛选结果立刻跟着变，
    //   而不是等 15s 自动刷新（那样体感就是"点了取消还赖在那儿"）。
    await loadAll();
  }catch(e){
    alert('入选操作失败：'+e.message);
  }finally{
    btn.disabled=false;
  }
}

// v2.10.54（2026-10-17 左总"我要手动点击分析才能开始分析"）：
//   点「🔗 分析」才跑受益链（消息 → 受益链 → 板块）；自动跑已彻底取消。
async function analyzeDeep(btn){
  const nid=btn.dataset.nid;
  // 🔴 v2.10.79（2026-10-18 19:15 左总"开盘了就不分析了呀，看板别让我操作"）：
  //   盘中冻结期间**不允许跑分析**（省 AI 钱、也免得开盘手忙脚乱点错）。
  //   休盘/收盘后冻结自动解除，按钮照常用。
  // 🔴 v2.10.85（2026-10-19 09:12 左总"咋还不让我分析啊"）：
  //   原来用 `frozen` 变量拦 —— 它是页面状态，可能被别处污染/残留，导致**盘前 9:00~9:30
  //   这个最关键的窗口点不动**（左总"9:15 股价就开始变了"）。
  //   改成**直接看当前时段**：只有真正盘中（9:30~11:30 / 13:00~15:00）才拦，
  //   盘前/午休/盘后一律允许分析。
  const _ph0=getMarketPhase();
  if(_ph0==='morning'||_ph0==='afternoon'){
    alert('现在是盘中（9:30-11:30 / 13:00-15:00），看板已冻结。收盘后再点「🔗 分析」。');
    return;
  }
  if(btn.disabled)return;
  btn.disabled=true; btn.classList.add('busy'); btn.textContent='⏳ 分析中';
  try{
    const r=await fetch('/news-board/deep-analyze',{
      method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({id:nid})
    });
    const j=await r.json();
    if(!j||!j.ok)throw new Error((j&&j.msg)||'服务返回异常');
    await pollDeep(180);          // v2.10.129：70→180 秒 —— 并发点两个分析时第二个要排队，
                                  // 排队+自身耗时可能超过 70 秒，原时长会让前端误报"分析失败"
  }catch(e){
    alert('分析失败：'+e.message);
  }finally{
    btn.disabled=false; btn.classList.remove('busy'); btn.textContent='🔗 分析';
    refreshDeepChains();
  }
}

// 🔴 v2.10.131（2026-10-22 08:22 左总"一直分析不成功"）：
//   后端 `deep-analyze` 早就支持 `{"all":true}`（一次处理所有待分析条目），
//   但**前端一直没有按钮** ⇒ 选了 7 条只能一条条点，点到第 3 条就没耐心/漏掉，剩 5 条一直"待分析"。
//   补一个「🔗 分析全部」按钮，一次把待分析的都跑完。
async function analyzeAll(){
  const btn=document.getElementById('deepAllBtn');
  if(!btn||btn.disabled)return;
  const _ph=getMarketPhase();
  if(_ph==='morning'||_ph==='afternoon'){
    alert('现在是盘中（9:30-11:30 / 13:00-15:00），看板已冻结。收盘后再点。');
    return;
  }
  btn.disabled=true; btn.textContent='⏳ 分析中';
  try{
    const r=await fetch('/news-board/deep-analyze',{
      method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({all:true})
    });
    const j=await r.json();
    if(!j||!j.ok)throw new Error((j&&j.msg)||'服务返回异常');
    if(!j.count){ alert(j.msg||'没有待分析的消息'); return; }
    await pollDeep(300);        // 批量：每条约 25 秒，留足 300 秒
  }catch(e){
    alert('批量分析失败：'+e.message);
  }finally{
    btn.disabled=false; btn.textContent='🔗 分析全部';
    refreshDeepChains();
  }
}

// 点分析后轮询：每 3 秒拉一次，全部出结果就停
async function pollDeep(sec){
  const rounds=Math.ceil(sec/3);
  for(let i=0;i<rounds;i++){
    await new Promise(s=>setTimeout(s,3000));
    const allDone=await refreshDeepChains();
    if(allDone)return;
  }
}

// v2.10.35（左总"排名也默认按照重要度排名"）：默认排序 = importance 重要度降序
function toggleSort(){
  curSort=curSort==='importance'?'time':'importance';
  let el=document.getElementById('sortToggle');
  if(curSort==='importance'){el.classList.add('on');el.innerHTML='⭐ 初筛优先';}
  else{el.classList.remove('on');el.innerHTML='🕐 时间';}
  applyFilters();
}

function selectSector(s,members){
  curSector=s;
  // v2.10.13：记下该申万一级下的原始话题名（筛选用）
  curSecMembers=(members&&members.length)?String(members).split(','):(s?[s]:[]);
  // 更新侧栏选中状态
  document.querySelectorAll('.sector-item').forEach(e=>e.classList.remove('on'));
  if(s){
    let el=document.getElementById('sec-'+s.replace(/[^a-zA-Z一-鿿]/g,''));
    if(el)el.classList.add('on');
  }else{
    document.getElementById('sec-all').classList.add('on');
  }
  applyFilters();
}

function renderSectors(sectors){
  // sectors: [{sector, mentions, heat, icon, recommended, reason, avoided}]
  // 优先AI推荐排序：看好的排最前，其次按绝对提及数，回避的排最后
  let sorted=[...sectors].sort(function(a,b){
    let ra=(a.recommended?0:1), rb=(b.recommended?0:1);
    let va=(a.avoided?1:0), vb=(b.avoided?1:0);
    if(ra!==rb)return ra-rb;
    if(va!==vb)return va-vb;
    return (b.mentions||0)-(a.mentions||0);
  });
  let h='<div class="sector-item sector-item-all'+(curSector?'':' on')+'" onclick="selectSector(\'\')" id="sec-all"><span class="sector-item-icon">🏠</span><span class="sector-item-name">全部</span></div>';
  sorted.forEach(s=>{
    let id='sec-'+s.sector.replace(/[^a-zA-Z一-鿿]/g,'');
    let isOn=curSector===s.sector;
    let style='';
    if(s.recommended)style='style="border-left-color:var(--accent);color:var(--text)"';
    else if(s.avoided)style='style="opacity:.45"';
    let tip=s.reason?(' title="'+esc(s.reason)+'"'):'';
    let mark=s.recommended?'✓ ':'';
    let mem=(s.members&&s.members.length)?s.members.join(','):s.sector;   // v2.10.13：带上原始话题名供筛选
    h+='<div class="sector-item'+(isOn?' on':'')+'" onclick="selectSector(\''+s.sector.replace(/'/g,"\\'")+'\',\''+String(mem).replace(/'/g,"\\'")+'\')" id="'+id+'"'+style+tip+'><span class="sector-item-icon">'+(s.icon||'·')+'</span><span class="sector-item-name" title="'+esc(s.sector)+'">'+mark+esc(s.sector)+'</span><span class="sector-item-heat">'+(s.heat||0)+'</span></div>';
  });
  document.getElementById('sectorList').innerHTML=h;
}

function applyFilters(){
  let search=(document.getElementById('searchInput').value||'').trim().toLowerCase();
  // v2.10.42（2026-10-17 左总"没用的消息别进看板"）：**预计算一次**"今天有没有状态标签"，
  //   避免每条都跑 some()（5000 条 = O(n²) 卡顿）。未跑初筛（status 全空）→ 不做状态过滤，免得整片空白。
  const _hasStatus=allNews.some(x=>x.status);

  let items=allNews.filter(n=>{
    if(BAD.some(k=>(n.title||'').indexOf(k)>=0))return false;
    if(STALE.some(k=>(n.title||'').indexOf(k)>=0))return false;
    // 精确时间窗口过滤（毫秒时间戳）——v2.7.45：初筛模式(交易日9:00-15:00)跳过
    // （初筛结果=上一交易日15:00→现在 的隔夜窗口，盘中窗口会把它滤光）；全量模式(盘后/盘前)正常按窗口过滤
    if(!isFilteredMode()&&windowStart&&n.published_at){
      if(new Date(n.published_at).getTime()<windowStart)return false;
    }
    // v2.10.58：档位筛选（curTier）已彻底删除（死代码）
    // v2.10.53：链路状态筛选（全部 / 入选初筛 / 入选深筛）
    // v2.10.42：默认只留"入选初筛/入选深筛"；淘汰的要点「全部（含淘汰）」才看
    if(_hasStatus){
      if(curStatus==='f'&&n.status!=='入选初筛'&&n.status!=='入选深筛')return false;
      if(curStatus==='d'&&n.status!=='入选深筛')return false;
    }
    if(curSector&&!curSecMembers.some(m=>(n.tags||[]).some(t=>t==='sector:'+m)))return false;   // v2.10.13：按 members 匹配
    if(search){
      let title=(n.title||'').toLowerCase();
      let codes=(n.tags||[]).filter(t=>t.startsWith('stock:')).join(' ').toLowerCase();
      if(!title.includes(search)&&!codes.includes(search))return false;
    }
    return true;
  });

  if(curSort==='importance'){
    // v2.10.40（2026-10-17 左总"按新的初筛规则做一个排序，当前成本下"）：**四级排序，零额外 AI 成本**
    //   ① 链路状态：入选深筛(0) > 入选初筛(1) > 淘汰(2) > 未跑初筛(3) ← 初筛的价值直接体现
    //   ② 消息类型：cat:政策(0) > cat:行业(1) > 其他(2)             ← 已有免费标签
    //   ③ 重要度 importance 降序（采集层关键词分，0-10）              ← 已有
    //   ④ 时间最新在前
    //   ⚠️ 原次级键 S>A>B（档位）已删除（v2.10.37 取消 SAB）
    const _ST={'入选深筛':0,'入选初筛':1,'淘汰':2};
    const _LV={'T0':0,'T1':1,'T2':2,'T3':3};
    const _cat=n=>{
      const t=n.tags||[];
      if(t.some(x=>x==='cat:政策'))return 0;
      if(t.some(x=>x==='cat:行业'))return 1;
      return 2;
    };
    // v2.10.41：若今天契约带 news_levels（预计算判的利好强度档）→ **按 T0>T1>T2>T3 排**；
    //   否则回退四级（初筛状态→类型→重要度→时间）。两套都不花 AI 成本。
    // 🔴 v2.10.41-fix：**先算一次 key 再排**（Schwartzian）—— 原来是"每次比较都遍历 tags"，
    //   5000 条 × ~12 层 × 2 ≈ 12 万次数组遍历，直接把浏览器卡死（左总"打开卡在出不来"）。
    //   预计算后 _cat 只跑 5000 次，快约 20 倍。
    const hasLv=items.some(n=>n.news_level);
    // v2.10.55（左总"初筛给分、按分排序"）：有初筛分时，**分数作为状态内的主键**（比 T0-T3 四档更细）。
    //   效果：点「入选初筛」→ 同是"入选初筛"的条目按 90→30 分从高到低排，左总直接看前几条。
    const hasScore=items.some(n=>n.score!=null);
    // v2.10.57：三档可信度（high 优先，low 最后）—— 左总先看 ★高可信 那几条
    const _TIER={'high':0,'mid':1,'low':2};
    // 🔴 v2.10.61（2026-10-18 左总"全部（含淘汰）这一层下面没有淘汰的消息"）：
    //   「全部」模式下 **st / tr / sc 三个键全部归零** —— 只按 分类→重要度→时间 排。
    //   原因：光归零 st 不够，tr(三档可信度) 和 sc(分数) 仍会把入选的 80 条顶在最前，
    //   3400+ 条淘汰照旧沉底（实测：只归零 st 时前 10 条仍全是入选）。
    const _isAll=(curStatus==='all');
    const _keyed=items.map(n=>[n,{
      lv: hasLv?(_LV[n.news_level]??9):0,
      st: _isAll ? 0 : (_ST[n.status]??3),
      tr: _isAll ? 1 : (_TIER[n.tier]??1),
      sc: _isAll ? 0 : (hasScore?-(n.score??0):0),
      cat: _cat(n),
      imp: -(n.importance||0),
      t: n.published_at||''
    }]);
    _keyed.sort((a,b)=>{
      const x=a[1], y=b[1];
      return (x.st-y.st) || (x.tr-y.tr) || (x.sc-y.sc) || (x.lv-y.lv) || (x.cat-y.cat) || (x.imp-y.imp) || (y.t>x.t?1:(y.t<x.t?-1:0));
    });
    items.length=0;
    for(const k of _keyed) items.push(k[0]);
  }else{
    // 时间排序：最新在前
    items.sort((a,b)=>(new Date(b.published_at||0))-(new Date(a.published_at||0)));
  }

  document.getElementById('resultCount').textContent=items.length+' 条';

  if(items.length===0){
    // v2.10.35：状态筛选无结果时，区分"真的没有"和"当前时段没有链路标签"
    let hint='没有匹配的消息';
    if(curStatus!=='all'&&!allNews.some(n=>n.status)){
      hint='当前时段没有链路标签（入选初筛/入选深筛 仅在选股跑完后才有标记）';
    }
    document.getElementById('newsList').innerHTML='<div class="empty">'+hint+'</div>';
    return;
  }

  let h='';
  items.forEach(n=>{
    let title=n.title||'';
    let newsUrl=n.url||'';
    let titleHtml=newsUrl
      ?'<a href="'+newsUrl+'" target="_blank" rel="noopener">'+esc(title)+'</a>'
      :esc(title);
    // v2.9.32：消息不再显示"点名了哪些股票"——左总 2026-09-22 定案"完全取消消息直接对股票的点名制度"。
    // 板块标签保留（板块才是选股入口）。
    // 🔴 v2.10.59（左总"板块标签在 AI 读完以后再打"）：
    //   **优先显示 AI 判完利好后打的板块**（金色 tag-ai）；没有才退回采集层词表的 sector:（橙色）。
    //   原因：实测词表对政策消息基本失效（"禁止出口目录""国常会反内卷"全打不上），AI 才判得出来。
    // 🔴 v2.10.81（2026-10-18 18:50 左总"看板层还是存在，把他改好"）；原误标 v2.10.74，2026-10-19 修正编号：
    //   初筛阶段**不显示任何板块** —— AI 标签（金色）和采集层词表标签（橙色）都不显示。
    //   板块只在「人工入选 → 🔗 分析（深筛）」之后由受益链给出（见下方 deep-sec）。
    //   要恢复旧行为：把 SHOW_SECTORS_BEFORE_DEEP 改成 true。
    const SHOW_SECTORS_BEFORE_DEEP=false;
    let aiSecs=(n.ai_sectors||[]).slice(0,3).map(x=>'<span class="tag tag-ai">'+esc(x)+'</span>').join('');
    let tagSecs=(n.tags||[]).filter(x=>x.startsWith('sector:')).slice(0,4).map(x=>'<span class="tag tag-amber">'+x.slice(7)+'</span>').join('');
    let sectors = SHOW_SECTORS_BEFORE_DEEP ? (aiSecs || tagSecs) : '';
    let policyTag=(n.tags||[]).some(x=>x==='cat:政策')?'<span class="tag tag-green">政策</span>':'';
    let d=new Date(n.published_at);
    let isMidnight=d.getHours()===0&&d.getMinutes()===0;
    let time=isMidnight
      ?d.toLocaleString('zh-CN',{month:'numeric',day:'numeric'})+'日'
      :d.toLocaleString('zh-CN',{hour:'2-digit',minute:'2-digit',month:'numeric',day:'numeric'});
    let imp='⭐'.repeat(Math.min(5,Math.max(1,Math.ceil((n.importance||5)/2))));

    // v2.10.34：链路状态徽章（进深筛/进初筛/淘汰）—— 显示在标题前
    let st=n.status||'';
    let stCls=st==='入选深筛'?'st-deep':(st==='入选初筛'?'st-filtered':'st-out');
    let statusTag=st?('<span class="news-status '+stCls+'">'+esc(st)+'</span>'):'';
    // v2.10.41（左总"按利好程度排序"）：利好强度档徽章（T3 弱档不显示，免得满屏）
    let _lv=n.news_level||'';
    let lvTag=(_lv&&_lv!=='T3')?('<span class="news-lv lv-'+_lv+'">'+_lv+'</span>'):'';
    // v2.10.55（左总"初筛给分、按分排序"）：初筛重要度分徽章（只在入选行显示）
    let scTag='';
    if(n.score!=null&&(st==='入选初筛'||st==='入选深筛')){
      const _s=n.score;
      const _c=_s>=80?'sc-hi':(_s>=60?'sc-mid':'sc-lo');
      scTag='<span class="news-score '+_c+'" title="初筛重要度分（同一批内横向比较）">'+_s+'</span>';
    }
    // v2.10.57（左总"至少要有90%以上"）：三档可信度标记
    //   high = 两遍都留且分≥70（~90%）｜low = 仅一遍留（备选）｜mid = 其余（不标，默认）
    let tierTag='';
    if(n.tier==='high'){
      tierTag='<span class="news-tbadge tier-hi" title="初筛两遍都留 + 高分（约90%是真利好）">★ 高可信</span>';
    }else if(n.tier==='low'){
      tierTag='<span class="news-tbadge tier-lo" title="初筛只有一遍留住（备选，水多）">备选</span>';
    }
    // v2.10.55：同事件合并提示（"另有 N 条同源报道"，只留信息最全的一条）
    let dupTag=(n.merged_count>0)?('<span class="news-dup">另有 '+n.merged_count+' 条同源报道</span>'):'';
    // v2.10.53：只在"入选初筛/入选深筛"的行上显示「入选」按钮（避免整表都堆按钮）
    // v2.10.54：入选深筛的行再多一个「🔗 分析」—— 受益链**只有点了才跑**，不再自动跑
    let pickBtn='';
    if(st==='入选初筛'||st==='入选深筛'){
      pickBtn='<button class="pick-btn'+(st==='入选深筛'?' on':'')+'" data-nid="'+n.id+'" onclick="toggleDeepPick(this)">'+(st==='入选深筛'?'✓ 已入选深筛':'＋ 入选')+'</button>';
      if(st==='入选深筛'){
        pickBtn+='<button class="an-btn" data-nid="'+n.id+'" onclick="analyzeDeep(this)">🔗 分析</button>';
      }
    }

    // v2.10.37（2026-10-17 左总"取消 SAB，只看分数"）：不再渲染消息档位徽章
    h+=`<div class="news-row">
      <div class="news-body">
        <div class="news-title">${scTag}${tierTag}${lvTag}${statusTag}${titleHtml}</div>
        <div class="news-sub">
          <span class="news-src">${n.source_id}</span>
          <span class="news-time">${time}</span>
          ${policyTag}
          ${sectors}
          ${dupTag}
          <span class="news-importance">${imp}</span>
        </div>
      </div>
      <div class="news-ai">
        ${pickBtn}
        <button class="ai-btn" data-nid="${n.id}" onclick="openChat(this)">🤖 询问AI</button>
      </div>
    </div>`;
  });
  document.getElementById('newsList').innerHTML=h;
}

// 计算动态时间窗口：交易时段=开盘到现在，休盘时段=上次收盘到现在
function calcHours(){
  let now=new Date();
  let bjH=(now.getUTCHours()+8)%24,bjM=now.getUTCMinutes();
  let bjDate=new Date(Date.UTC(now.getUTCFullYear(),now.getUTCMonth(),now.getUTCDate(),-8,0,0));
  if(now.getUTCHours()+8>=24)bjDate.setDate(bjDate.getDate()+1);
  let mins=bjH*60+bjM;
  let todayTrading=isTradingDay(bjDate);
  let inTrading=todayTrading&&((mins>=570&&mins<690)||(mins>=780&&mins<900));

  let startMs;
  if(inTrading&&mins>=600){
    // 10:00后：从今日9:30起算（正常盘中窗口）
    startMs=bjDate.getTime()+570*60*1000;
  }else if(inTrading&&mins<600){
    // 开盘前30分钟：延长到上一交易日收盘，覆盖盘前/周末消息
    let pd=prevTradingDay(bjDate);
    startMs=pd.getTime()+900*60*1000;
  }else if(todayTrading&&mins>=900){
    // 🔴 v2.10.90（2026-10-19 左总"收盘了就要选下一日的消息，为什么还保留上一日的"）：
    //   盘后窗口从**今日 15:00** 起（原写 570=9:30，导致 23 点时窗口 14 小时、把早上全包进来）。
    startMs=bjDate.getTime()+900*60*1000; // 今日15:00（选明天的消息）
  }else{
    // 盘前/休市/节假日 → 从上一个交易日15:00开始
    let pd=prevTradingDay(bjDate);
    startMs=pd.getTime()+900*60*1000; // 上一交易日15:00
  }
  let diffMs=now.getTime()-startMs;
  let h=Math.ceil(diffMs/(3600*1000));
  return Math.max(1,Math.min(h,720));
}

// 市场时段检测：开盘/午休/午开/收盘切换时清空消息
let prevPhase='';
function getMarketPhase(){
  let now=new Date();
  let bjH=(now.getUTCHours()+8)%24,bjM=now.getUTCMinutes();
  let bjDate=new Date(Date.UTC(now.getUTCFullYear(),now.getUTCMonth(),now.getUTCDate(),-8,0,0));
  if(now.getUTCHours()+8>=24)bjDate.setDate(bjDate.getDate()+1);
  let mins=bjH*60+bjM;
  if(!isTradingDay(bjDate))return'holiday';
  if(mins<570)return'pre-open';
  if(mins<690)return'morning';
  if(mins<780)return'lunch';
  if(mins<900)return'afternoon';
  return'post-close';
}
function checkTransition(){
  let phase=getMarketPhase();
  if(prevPhase&&phase!==prevPhase){
    // 只有真正的开盘/收盘切换才清空消息，午夜跨天不清
    let meaningful=[
      'pre-open→morning','morning→lunch','lunch→afternoon','afternoon→post-close'
    ];
    let key=prevPhase+'→'+phase;
    if(meaningful.includes(key)){
      // v2.10.34：收盘（afternoon→post-close）解冻 —— 恢复全量刷新、标签消失
      if(key==='afternoon→post-close'){unfreeze();}
      allNews=[];
      document.getElementById('newsList').innerHTML='<div class="loading">⏳ '+prevPhase+' → '+phase+' 时段切换，加载新消息...</div>';
      document.getElementById('resultCount').textContent='--';
      loadAll();
    }
  }
  // 🔴 v2.10.79：**盘中一律冻结、休盘一律解冻**（左总"开盘了就冻结，模拟盘正常跑就行"）
  //   不再依赖"初筛是否跑完"，避免休盘分析时被冻住。
  if(phase==='morning'||phase==='afternoon'){
    freeze();
  }else if(frozen){
    unfreeze();
  }
  prevPhase=phase;
}

// 计算精确窗口起点（北京时间，毫秒时间戳）
function getWindowStartMs(){
  let now=new Date();
  let bjH=(now.getUTCHours()+8)%24,bjM=now.getUTCMinutes();
  let bjDate=new Date(Date.UTC(now.getUTCFullYear(),now.getUTCMonth(),now.getUTCDate(),-8,0,0));
  // 调整北京日期
  if(now.getUTCHours()+8>=24)bjDate.setDate(bjDate.getDate()+1);
  let mins=bjH*60+bjM;
  let todayTrading=isTradingDay(bjDate);

  if(todayTrading&&mins>=600&&mins<900){
    // 10:00后交易时段→今日9:30
    return bjDate.getTime()+570*60*1000;
  }else if(todayTrading&&mins>=570&&mins<600){
    // 开盘前30分钟→上一交易日收盘，覆盖盘前/周末消息
    return prevTradingDay(bjDate).getTime()+900*60*1000;
  }else if(todayTrading&&mins>=900){
    // v2.9.13 修正：盘后应为「今日9:30」（与后端 calc_lookback_hours 一致），原写 900=15:00
    return bjDate.getTime()+570*60*1000;
  }else{
    // 盘前/周末/节假日→上一个交易日15:00
    return prevTradingDay(bjDate).getTime()+900*60*1000;
  }
}

// v2.10.53（左总"人工深筛"）：渲染「入选深筛 → 受益链 → 板块」区域。
// v2.10.54：未分析的条目也列出来，带「🔗 分析」按钮（**点了才跑**，不再自动跑）。
//            返回 true = 全部条目都已分析完（供 pollDeep 判断停止轮询）。
async function refreshDeepChains(){
  try{
    const r=await fetch('/news-board/deep-chains');
    const j=await r.json();
    const panel=document.getElementById('deepPanel');
    if(!panel)return false;
    const ids=(j&&j.manual_ids)||[];
    if(!j||!j.ok||!ids.length){panel.style.display='none';return false;}
    const items=j.items||{};
    const titles=j.titles||{};
    let h='',pending=0;
    for(const nid of ids){
      const it=items[nid];
      // 🔴 v2.10.84（2026-10-19 08:59 左总"为什么除了第一个后面都没有显示板块"）：
      //   原来只有「完全不在 items 里」才当待分析；一旦 items 里有这条、但 sectors 是空数组
      //   （预计算没覆盖 / AI 没给板块），就渲染成**只有标题、没板块、没按钮、也不能重试的死行**。
      //   今早 6 条里 4 条是这种情况。改为：没结果 或 板块为空 → 一律给「🔗 分析」可重试。
      const _secArr=(it&&it.sectors)||[];
      // 🔴 v2.10.133：重复转载项——**已分析过**，只是同一事件。
      //   原来后端把它从 items 里删掉，前端拿不到就判成"待分析"，
      //   点"分析全部"却回"都已分析过"（左总截图就是这个矛盾）。现在明确标出来。
      if(it && it.dup){
        h+='<div class="deep-row"><span class="deep-t">'+esc(it.title||'')+'</span>'+
           '<span class="deep-chain">↩ 同一事件（已并入上方那条）</span>'+
           _secArr.map(s=>'<span class="deep-sec">'+esc(s)+'</span>').join(' ')+'</div>';
        continue;
      }
      if(!it || !_secArr.length){
        pending++;
        const _tag = it ? '⚠ 未推出板块（可重试）' : '⏳ 待分析';
        h+='<div class="deep-row deep-pending"><span class="deep-t">'+esc((it&&it.title)||titles[nid]||nid)+'</span>'+
           '<span class="deep-chain">'+_tag+'</span>'+
           '<button class="an-btn" data-nid="'+nid+'" onclick="analyzeDeep(this)">🔗 分析</button></div>';
        continue;
      }
      const secs=((it.sectors)||[]).map(s=>'<span class="deep-sec">'+esc(s)+'</span>').join(' ');
      h+='<div class="deep-row"><span class="deep-t">'+esc(it.title||'')+'</span>'+
         (it.chain?'<span class="deep-chain">'+esc(it.chain)+'</span>':'')+secs+'</div>';
    }
    document.getElementById('deepBody').innerHTML=h;
    document.getElementById('deepTs').textContent=
      (pending?('· 待分析 '+pending+' 条'):'· 已全部分析')+(j.ts?(' · '+j.ts):'');
    panel.style.display='';
    return pending===0;
  }catch(e){return false;}
}

// 🔴 v2.10.120（左总"看板总是跳一下、或者直接不显示"）：与短线看板同一套修法 ——
//   ① `_nbLoading` 单飞：上一轮没回来就跳过，避免 15 秒一轮把请求叠加成一堆超时；
//   ② 取数失败/结构异常 → **保留上一帧**，不再把列表清空（原来 `allNews=news.items||[]`
//      遇到失败会变成空数组，整张表瞬间白掉）。
let _nbLoading=false;
async function loadAll(){
  if(_nbLoading) return;                    // ① 上一轮还在跑
  _nbLoading=true;
  try{
    let hours=calcHours();
    let tagged=isFilteredMode();     // v2.10.34：交易日 9:00-15:00 = 全量消息 + 三档标签
    windowStart=getWindowStartMs();
    document.getElementById('winLabel').textContent=(function(){
      let now=new Date(),bjH=(now.getUTCHours()+8)%24,bjM=now.getUTCMinutes();
      let bjDate=new Date(Date.UTC(now.getUTCFullYear(),now.getUTCMonth(),now.getUTCDate(),-8,0,0));
      if(now.getUTCHours()+8>=24)bjDate.setDate(bjDate.getDate()+1);
      let mins=bjH*60+bjM,td=isTradingDay(bjDate);
      if(!td)return '节假日 · ';
      if((mins>=570&&mins<690)||(mins>=780&&mins<900))return '盘中 · ';
      if(mins>=900)return '盘后 · ';
      return '休盘 · ';
    })()+(tagged?'全量·带标签 · ':'全量收集 · ')+hours+'h窗口';
    // v2.10.106（左总"打开很慢"）：**加 brief=1** —— 列表不再带正文（正文占 3.28MB 里的 75%），
    //   点「AI 分析」时按 id 单独拉一次 /news/{id}。看板展示完全不受影响。
    let news=await fetch(API+'/news?limit=5000&hours='+hours+(tagged?'&tagged=1':'')+'&brief=1').then(r=>r.json()).catch(()=>null);

    // ② 失败 / 结构不对 → 保留上一帧，只更新状态文字
    if(!news||!Array.isArray(news.items)){
      document.getElementById('status').textContent='本轮未拿到数据 · 保留上次画面';
      return;
    }
    allNews=news.items;

    applyFilters();

    document.getElementById('status').innerHTML='运行中 · '+new Date().toLocaleString('zh-CN');
    document.getElementById('lastUpdate').textContent=new Date().toLocaleTimeString('zh-CN');
    document.getElementById('clock').textContent=new Date().toLocaleTimeString('zh-CN');

    // 🔴 v2.10.79（2026-10-18 19:15 左总"我休盘的时候才要你分析出来呀，开盘了就冻结"）：
    //   原来只要初筛快照落盘就冻结 —— **不分时段**，休盘/周末跑完初筛也冻住，
    //   结果左总点不了「🔗 分析」。现在**只在盘中冻**；休盘一律不冻。
    const _ph=getMarketPhase();
    if(tagged&&news.scan_done&&(_ph==='morning'||_ph==='afternoon')){freeze();}
  }catch(e){
    document.getElementById('status').textContent='加载失败 · 保留上次画面';
    console.error(e);
  }finally{
    _nbLoading=false;                       // ① 无论成败都释放
  }
}

// 板块热度独立刷新（窗口由后端统一计算，与微信推送一致）
async function refreshSectors(){
  if(!SHOW_SECTOR_SIDEBAR)return;
  try{
    let hot=await fetch(API+'/stats/hot_sectors?limit=30').then(r=>r.json());
    const list=hot.hot_sectors||[];
    renderSectors(list);
    // v2.10.39：拿回空列表 = 后端异常/超时 → 退避重试（**冻结期间也一样**）
    if(list.length===0){scheduleSecRetry();}else{secBackoff=20000;}
  }catch(e){scheduleSecRetry();}
}

// v2.10.39：板块拿不到就退避重试（20s→40s→60s 封顶）。一拿到数据就自动停。
function scheduleSecRetry(){
  if(secRetry)return;
  const wait=secBackoff;
  secBackoff=Math.min(secBackoff*2,60000);
  secRetry=setTimeout(function(){secRetry=null;refreshSectors();},wait);
}

// v2.10.14：首屏渲染完成 → 摘掉 body.first-paint。
//   入场动画（rowIn / cardIn）都用 `body.first-paint X` 门控，只在第一次播；
//   之后每 15 秒（新闻）/60 秒（板块）的全量重渲染**不再重放** 2845 遍动画 —— 那就是"每隔几秒闪一下"。
(function(){
  const _t=setInterval(()=>{
    if(document.querySelectorAll('.news-row').length>0){
      document.body.classList.remove('first-paint');
      clearInterval(_t);
    }
  },200);
  // 🔴 兜底必须**同时摘掉 first-paint**：若首屏 8 秒内没有数据（接口慢 / 返回 0 条），
  //    只 clearInterval 的话 class 会永久留着 → 之后每次 15 秒重渲染都重播 2845 遍 rowIn，
  //    等于这次性能优化完全白做。
  setTimeout(()=>{ clearInterval(_t); document.body.classList.remove('first-paint'); },8000);
})();

// 新闻 30s 刷新，板块热度 60s 刷新（减少侧栏抖动）
// v2.10.34：改为可控 timer —— 选股跑完「冻结」时停掉，15:00 收盘解冻时重启
// v2.10.39：冻结只停【新闻】；【板块】保留 5 分钟慢心跳 + 空结果退避重试（见 freeze/scheduleSecRetry）
// 🔴 v2.10.120：新闻 15s → **30s**。5000 条 × brief 的接口本身要 1~3 秒，三页同开时
//   15 秒一轮会把 uvicorn 单进程打到排队（配合 _nbLoading 单飞，彻底杜绝叠加）。
function startTimers(){
  if(newsTimer)clearInterval(newsTimer);
  newsTimer=setInterval(loadAll,30000);
  if(secTimer)clearInterval(secTimer);
  if(SHOW_SECTOR_SIDEBAR) secTimer=setInterval(refreshSectors,60000);
}
function freeze(){
  if(frozen)return;
  frozen=true;
  if(newsTimer){clearInterval(newsTimer);newsTimer=null;}
  // v2.10.39：**新闻**照旧冻结（左总要求选股跑完盘中不刷），但**板块**不再彻底停 ——
  //   保留 5 分钟慢心跳。否则页面若在服务异常那一刻加载，侧栏会永远停在空列表。
  if(secTimer){clearInterval(secTimer);secTimer=null;}
  if(SHOW_SECTOR_SIDEBAR){
    secTimer=setInterval(refreshSectors,300000);
    refreshSectors();                               // 冻结瞬间补刷一次，确保侧栏有数据
  }
  document.getElementById('countdown').textContent='已冻结';
}
function unfreeze(){
  if(!frozen)return;
  frozen=false;
  startTimers();
}
// 左侧板块侧栏：关掉时直接隐藏 DOM（.main-layout 是 flex，隐藏后 .content-area 自动占满）
if(!SHOW_SECTOR_SIDEBAR){
  const _sb=document.getElementById('sectorSidebar');
  if(_sb)_sb.style.display='none';
}
startTimers();

// 倒计时（60s 一轮，对应板块热度刷新）
let cd=60;
function tick(){
  if(frozen){document.getElementById('countdown').textContent='已冻结';return;}
  cd--;if(cd<=0){cd=60;}
  document.getElementById('countdown').textContent='刷新 '+cd+'s';
}
setInterval(tick,1000);

// 时钟 + 时段切换检测
setInterval(function(){
  document.getElementById('clock').textContent=new Date().toLocaleTimeString('zh-CN');
  checkTransition();
},1000);

// ===== AI 多轮聊天窗口 =====
let chatHistory=[],chatNews=null,chatAbort=null,chatNewsReady=null;

function openChat(btn){
  let nid=btn.dataset.nid;
  let found=allNews.find(function(n){return String(n.id)===nid;});
  chatNewsReady=null;
  if(found){
    chatNews={
      title:found.title||'',
      source:found.source_id||'',
      url:found.url||'',
      tags:found.tags||[],
      content:found.content||''
    };
    // v2.10.106：列表已不带正文 → 这里按 id 补拉一次（只在点开时，1 条，不是 2000 条）
    if(!chatNews.content && nid){
      chatNewsReady=fetch(API+'/news/'+encodeURIComponent(nid)).then(function(r){return r.json();})
        .then(function(d){ if(d&&d.content) chatNews.content=d.content; })
        .catch(function(){});
    }
  }else{
    chatNews={title:'',source:'',url:'',tags:[],content:''};
  }
  chatHistory=[];
  if(chatAbort){chatAbort.abort();chatAbort=null;}

  document.getElementById('aiChatCtx').innerHTML='<strong>新闻：</strong>'+esc(chatNews.title);
  document.getElementById('aiChatMsgs').innerHTML='<div class="ai-chat-placeholder">💡 输入你的问题，AI 帮你分析这条新闻<br>支持多轮追问</div>';
  document.getElementById('aiChatInput').value='';
  document.getElementById('aiChatSend').disabled=false;
  document.getElementById('aiChatOverlay').classList.add('show');
  setTimeout(function(){document.getElementById('aiChatInput').focus();},150);
}

function closeChat(){
  if(chatAbort){chatAbort.abort();chatAbort=null;}
  document.getElementById('aiChatOverlay').classList.remove('show');
}

function renderMessages(){
  let msgs=document.getElementById('aiChatMsgs');
  let h='';
  chatHistory.forEach(function(m){
    let role=m.role==='user'?'user':'assistant';
    h+='<div class="ai-msg '+role+'"><div class="ai-msg-bubble">'+esc(m.content)+'</div></div>';
  });
  msgs.innerHTML=h||'<div class="ai-chat-placeholder">💡 输入你的问题，AI 帮你分析这条新闻<br>支持多轮追问</div>';
  msgs.scrollTop=msgs.scrollHeight;
}

function addTyping(){
  let msgs=document.getElementById('aiChatMsgs');
  let el=document.createElement('div');
  el.className='ai-msg assistant ai-msg-typing';
  el.id='typingBubble';
  el.innerHTML='<div class="ai-msg-bubble">AI 思考中...</div>';
  msgs.appendChild(el);
  msgs.scrollTop=msgs.scrollHeight;
}

function removeTyping(){
  let el=document.getElementById('typingBubble');
  if(el)el.remove();
}

async function sendChat(){
  let input=document.getElementById('aiChatInput');
  let sendBtn=document.getElementById('aiChatSend');
  let text=input.value.trim();
  if(!text||!chatNews)return;

  input.value='';
  input.style.height='auto';
  sendBtn.disabled=true;

  chatHistory.push({role:'user',content:text});
  renderMessages();
  addTyping();

  if(chatAbort){chatAbort.abort();}
  chatAbort=new AbortController();

  // v2.10.106：正文是懒加载的 —— 发消息前确保它到位（拿不到也不阻断，按现有内容继续）
  if(chatNewsReady){ try{ await chatNewsReady; }catch(e){} chatNewsReady=null; }

  try{
    let resp=await fetch(API+'/ai/chat',{
      method:'POST',
      headers:{'Content-Type':'application/json'},
      body:JSON.stringify({news:chatNews,messages:chatHistory}),
      signal:chatAbort.signal
    });
    let data=await resp.json();
    removeTyping();
    if(data.ok){
      chatHistory.push({role:'assistant',content:data.reply});
      renderMessages();
    }else{
      chatHistory.push({role:'assistant',content:'❌ '+(data.error||'请求失败，请重试')});
      renderMessages();
    }
  }catch(e){
    removeTyping();
    if(e.name!=='AbortError'){
      chatHistory.push({role:'assistant',content:'❌ 网络错误: '+e.message});
      renderMessages();
    }
  }
  chatAbort=null;
  sendBtn.disabled=false;
  setTimeout(function(){input.focus();},100);
}

// Enter发送，Shift+Enter换行
document.addEventListener('keydown',function(e){
  if(e.target&&e.target.id==='aiChatInput'){
    if(e.key==='Enter'&&!e.shiftKey){
      e.preventDefault();
      sendChat();
    }
  }
});

loadAll();refreshSectors();refreshDeepChains();
setInterval(refreshDeepChains,30000);   // v2.10.53：人工入选 → 受益链，30s 刷新一次
</script>
</body>
</html>"""


@router.get("/news-board", response_class=HTMLResponse)
async def news_board():
    import json
    from pathlib import Path

    # 加载交易日历（注意：目录是中文"配置"，不是"config"）
    cal_file = Path(__file__).parent.parent.parent.parent / "配置" / "trading_calendar.json"
    holidays_js = "[]"
    if cal_file.exists():
        try:
            cal = json.loads(cal_file.read_text(encoding="utf-8"))
            all_holidays = []
            for year_dates in cal.get("holidays", {}).values():
                all_holidays.extend(year_dates)
            holidays_js = json.dumps(all_holidays, ensure_ascii=False)
        except Exception:
            pass

    html = HTML.replace("/*HOLIDAYS_PLACEHOLDER*/", holidays_js)

    from fastapi.responses import HTMLResponse as HR
    return HR(
        content=html,
        headers={
            "Cache-Control": "no-cache, no-store, must-revalidate",
            "Pragma": "no-cache",
            "Expires": "0",
        },
    )


@router.post("/news-board/manual-deep")
async def manual_deep_toggle(payload: dict):
    """v2.10.53（2026-10-15 左总"人工深筛"）：切换一条消息的「入选深筛」状态。

    写 `配置/.manual_deep_news.json` = {"date": 今天, "ids": [...]}（当天快照，跨天自动失效）。
    深筛暂由人工替代：点「入选」= 这条进入深筛，由 WorkBuddy 做受益链分析（点击后约 1 分钟；
    未触发则自动任务兜底）。再点一次 = 取消入选。

    返回 {"ok": true, "picked": bool, "count": int}
    """
    import json
    from datetime import date as _date
    from pathlib import Path

    nid = str((payload or {}).get("id", "")).strip()
    if not nid:
        return {"ok": False, "msg": "缺少 id"}

    cfg = Path(__file__).parent.parent.parent.parent / "配置"
    f = cfg / ".manual_deep_news.json"
    today = _date.today().isoformat()

    data = {"date": today, "ids": []}
    if f.exists():
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
            if isinstance(d, dict) and d.get("date") == today:
                data = {"date": today, "ids": [str(x) for x in (d.get("ids") or [])]}
        except Exception:
            pass

    ids = [i for i in data["ids"] if i]
    if nid in ids:
        ids.remove(nid)
        picked = False
    else:
        ids.append(nid)
        picked = True
    data["ids"] = ids

    # v2.10.54（2026-10-17 左总"深筛的消息取消回退不了"）：
    #   取消入选时必须把**这条已算好的受益链结果一起删掉**，
    #   否则顶部「入选深筛·受益链」区域还挂着它的板块，看着就是"取消不掉"。
    if not picked:
        try:
            from src.分析.核心.manual_deep import drop_result
            drop_result([nid])
        except Exception:
            pass

    try:
        f.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    except Exception as e:
        return {"ok": False, "msg": f"写盘失败: {e}"}

    return {"ok": True, "picked": picked, "count": len(ids)}


@router.get("/news-board/deep-chains")
async def deep_chains():
    """v2.10.53（左总"人工深筛"）：读「入选深筛 → 受益链 → 板块」结果，供看板新区域展示。

    数据源 = 配置/.manual_benefit_chain.json（**只在左总点「🔗 分析」时写入**，
    v2.10.54 起不再自动跑）。未分析的条目额外回传 titles，供看板显示"待分析 + 标题"。
    """
    try:
        from src.分析.核心.manual_deep import _fetch_news, load_manual_ids, load_result
        r = load_result()
        ids = load_manual_ids()
        items = r.get("items", {})
        # 🔴 v2.10.69（2026-10-18 左总截图"同一事件显示 3 遍"）：**展示层也去重**。
        #    上一版只在"跑受益链"时校验，历史脏数据照样显示；这里按"是否同一事件"再兜一层，
        #    同一件事只显示一条（保留先出现的那条）。
        try:
            from src.分析.核心.manual_deep import _same_event
            _kept: dict = {}
            # 🔴 v2.10.133（2026-10-22 08:44 左总截图"明明还有4条没分析，单独点也点不进去"）：
            #   原写法把重复项**从 items 里删掉**（continue 不放进 _kept），
            #   于是前端 `items[nid]` 拿不到 ⇒ 判成"待分析"、显示重试按钮；
            #   而后端 `deep_analyze` 用的是**未去重的原始 items**（有 sectors）⇒ 回"都已分析过"。
            #   两边判定不一致，就出现了"前端说有4条待分析、点了却说都分析过"。
            #   ⇒ 改成**不删、只标记**：保留该条并打 `dup/dup_of`，前端据此显示"↩ 同一事件"。
            _orig = dict(items)
            items = {}
            _kept: dict = {}
            for _id, _v in _orig.items():
                _t = str((_v or {}).get("title") or "")
                _dup_of = None
                for _wid, _wv in _kept.items():
                    if _same_event(_t, str((_wv or {}).get("title") or "")):
                        _dup_of = _wid
                        break
                if _dup_of:
                    items[_id] = {**(_v or {}), "dup": True, "dup_of": _dup_of}
                else:
                    _kept[_id] = _v
                    items[_id] = _v
        except Exception:
            pass
        pending = [i for i in ids if i not in items]
        titles: dict = {}
        if pending:
            try:
                by = _fetch_news(pending)
                titles = {k: str(v["title"] or "") for k, v in by.items()}
            except Exception:
                titles = {}
        return {
            "ok": True,
            "ts": r.get("ts", ""),
            "manual_ids": ids,
            "items": items,
            "titles": titles,
        }
    except Exception as e:
        return {"ok": False, "msg": str(e), "ts": "", "manual_ids": [], "items": {}, "titles": {}}


@router.post("/news-board/deep-analyze")
async def deep_analyze(payload: dict):
    """v2.10.54（2026-10-17 左总"我要手动点击分析才能开始分析"）：**手动触发**受益链分析。

    请求：`{"id": "消息id"}` 单条分析 ｜ `{"all": true}` 分析全部"还没结果"的
    行为：立刻返回（不等分析完）；后台跑受益链 → 写 `.manual_benefit_chain.json` → 看板轮询拉取。
    ⚠️ 这是受益链**唯一**的触发路径（自动的 60s 定时任务已于本版删除）。
    """
    import asyncio

    from src.分析.核心.manual_deep import load_manual_ids, load_result, run_manual_benefit_chain

    nid = str((payload or {}).get("id", "")).strip()
    all_flag = bool((payload or {}).get("all"))
    manual = {str(i) for i in load_manual_ids()}
    if not manual:
        return {"ok": False, "msg": "「入选深筛」里还没有消息，请先点「＋ 入选」"}

    if nid:
        if nid not in manual:
            return {"ok": False, "msg": "该消息不在「入选深筛」里，请先点「＋ 入选」"}
        targets = [nid]
    elif all_flag:
        # 🔴 v2.10.92（2026-10-20 09:26 左总"这个分析不了"）：
        #   原来把"在 items 里"就算已分析，但 sectors 为空的条目也在 items 里 ⇒
        #   前端明明显示「⚠ 未推出板块（可重试）」，点「分析全部」却返回"没有待分析的消息"。
        #   改为：**只有 sectors 非空才算真的分析过**。
        _items = load_result().get("items") or {}
        done = {k for k, v in _items.items() if (v.get("sectors") or [])}
        targets = [i for i in manual if i not in done]
    else:
        return {"ok": False, "msg": "缺少 id"}

    if not targets:
        return {"ok": True, "count": 0, "msg": "没有待分析的消息（都已分析过）"}

    todo = [i for i in targets if i not in _ANALYZING]
    if not todo:
        return {"ok": True, "count": 0, "msg": "正在分析中，请稍候…"}
    _ANALYZING.update(todo)

    async def _run(ids: list) -> None:
        # 🔴 v2.10.129（2026-10-21 23:22 左总"两个分析一起点，马上回退，两个都取消"）：
        #   按钮点两次 = 两个 _run 并发 → 两个 `run_manual_benefit_chain` 同时跑 →
        #   各自"读结果文件 → 算 → 整体覆盖写"，**后完成的把先完成的整份结果覆盖掉**。
        #   ⇒ 现在用**全局串行锁**：一次只跑一个分析任务，第二个排队等前一个跑完。
        #     排队中的请求会重新读结果文件（已含前一个的成果），所以不会互相覆盖。
        async with _ANALYZE_LOCK:
            try:
                n = await run_manual_benefit_chain(force_ids=ids)
                logger.info(f"手动分析完成：请求 {len(ids)} 条 → 处理 {n} 条")
            except Exception as e:
                logger.warning(f"手动分析失败: {e}")
            finally:
                _ANALYZING.difference_update(ids)

    asyncio.create_task(_run(todo))
    return {"ok": True, "count": len(todo), "msg": f"已开始分析 {len(todo)} 条（约 20~60 秒）"}
