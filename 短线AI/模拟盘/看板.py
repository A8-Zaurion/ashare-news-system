# -*- coding: utf-8 -*-
"""
生成模拟盘看板 HTML（自包含、离线可开、暗色主题）

日常用法 —— 不需要跑这个脚本：
    双击 `总看板.vbs` → 切到「模拟盘看板」标签（Chrome --app 模式打开 `http://localhost:8000/sim`）
    （`/sim` 路由每次请求实时渲染本文件，见 src/展示/api/routes/sim.py）

应急 / 手动导出快照：
    python 模拟盘/看板.py                    → 输出 短线AI/模拟盘/看板.html
    python 模拟盘/看板.py <输出路径.html>     → 输出到指定位置

v2.9.29（2026-09-21）：**桌面 `模拟盘看板.html` 快照已废弃**。
  它只能反映"生成那一刻"，会产生陈旧数据误导（实盘出现过"现价停留在买入价 3.23"）。
  因此不再有任何自动落盘：v2.9.14 的"交易时段每分钟生成"任务、以及每日运行里的
  "结算后刷新看板"均已移除。看板入口统一为 `/sim`。
"""
import json, os, sys, statistics, urllib.request, datetime

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SIM = os.path.join(BASE, "模拟盘")
STATE = os.path.join(SIM, "账户状态.json")

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0 Safari/537.36")


def _live_prices(codes):
    """批量取实时现价（腾讯，一次请求）。拿不到返回 {} —— 调用方回退账户里的旧值。

    v2.9.10（2026-09-21 用户看板截图："现价3.23/浮盈+0.00%"但实际已 +5.59%）：
    看板原先的"现价"和"总资产"都取自账户状态.json —— 那是最后一次估值
    （mark_to_market，每天只在 5 个调度点跑）写下的快照，
    **盘中不刷新 → 一直显示买入那一刻的价**。
    这里改成生成看板时现取实时价，只影响显示、不改账户文件。
    """
    if not codes:
        return {}
    syms = ",".join(("sh" if c[0] in "56" else "sz") + c for c in codes)
    try:
        req = urllib.request.Request(f"https://qt.gtimg.cn/q={syms}",
                                     headers={"User-Agent": UA})
        raw = urllib.request.urlopen(req, timeout=10).read().decode("gbk", "ignore")
        out = {}
        for blk in raw.split(";"):
            if "~" not in blk:
                continue
            f = blk.split("~")
            if len(f) > 4:
                try:
                    v = float(f[3])
                    if v > 0:
                        out[f[2]] = v
                except Exception:
                    pass
        return out
    except Exception:
        return {}
# 输出路径可用命令行第一个参数指定（vbs 双击时传 hello 根目录，方便直接打开）
OUT = sys.argv[1] if len(sys.argv) > 1 else os.path.join(SIM, "看板.html")


def esc(s):
    return (str(s).replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;"))


def money(v):
    return f"{v:,.0f}"


def main(write: bool = True) -> str:
    """生成看板 HTML。
    write=True  → 写文件（双击 VBS / 命令行用）
    write=False → 只返回 HTML 字符串（FastAPI 的 /sim 路由用，见 routes/sim.py）
    v2.9.27：加 write 参数，让看板能"并入主看板用网址打开"。
    """
    s = json.load(open(STATE, encoding="utf-8"))
    init = s["初始资金"]
    total = s["总额"]
    closed = s["已平仓"]
    holds = s["持仓"]
    nav = s["每日净值"]

    # v2.9.10：用【实时价】重算总资产 —— 账户里的"总额"是最后一次估值
    # （mark_to_market，每天只在 9:31/9:35/10:00/10:30/15:20 跑）写下的快照，
    # 盘中不刷新。只影响看板显示，不改账户文件。
    _live = _live_prices([p["code"] for p in holds])
    if _live:
        total = s["现金"] + sum(
            _live.get(p["code"], p.get("现价", p["buy_price"])) * p["shares"]
            for p in holds
        )

    wins = [t for t in closed if t["pnl"] > 0]
    losses = [t for t in closed if t["pnl"] <= 0]
    wr = len(wins) / len(closed) * 100 if closed else 0
    aw = statistics.mean([t["pnl_pct"] for t in wins]) if wins else 0
    al = statistics.mean([t["pnl_pct"] for t in losses]) if losses else 0
    pl = abs(aw / al) if al else 0
    ret = (total / init - 1) * 100

    # 最大回撤
    eq = [x["equity"] for x in nav]
    peak, mdd = (eq[0] if eq else init), 0.0
    for v in eq:
        peak = max(peak, v)
        mdd = min(mdd, (v / peak - 1) * 100)

    # 平仓原因
    reasons = {}
    for t in closed:
        reasons[t["reason"]] = reasons.get(t["reason"], 0) + 1

    # ── 净值曲线 SVG ──
    # v2.10.17（左总"模拟盘看板太奇怪了"）：原来 Y 轴只用 `min(eq)/max(eq)`，
    #   ±0.5% 的小波动被拉成断崖，看着像崩盘 —— 实际只差几千块。
    #   改法：① Y 轴范围**纳入初始资金**（真实比例，基准线必画得出）
    #        ② 加最高/最低刻度标注，让人一眼看出幅度 ③ 基准线右侧标注金额。
    W, H, PAD = 900, 220, 84
    if len(eq) >= 2:
        lo, hi = min(list(eq) + [init]), max(list(eq) + [init])
        rng = (hi - lo) or 1
        pts = []
        for i, v in enumerate(eq):
            x = PAD + (W - 2 * PAD) * i / (len(eq) - 1)
            y = H - PAD - (H - 2 * PAD) * (v - lo) / rng
            pts.append(f"{x:.1f},{y:.1f}")
        poly = " ".join(pts)
        # 基准线（初始资金）—— 现在 init 必在 [lo,hi] 内，一定画得出
        y0 = H - PAD - (H - 2 * PAD) * (init - lo) / rng
        base = (f'<line x1="{PAD}" y1="{y0:.1f}" x2="{W-PAD}" y2="{y0:.1f}" '
                f'stroke="#6b7280" stroke-width="1" stroke-dasharray="4,4"/>'
                f'<text x="{W-PAD}" y="{y0-6:.1f}" fill="#6b7280" font-size="11" '
                f'text-anchor="end">初始 {init:,.0f}</text>')
        # 纵轴刻度（最高 / 最低）—— 让人知道波动到底多小
        ylab = (f'<text x="8" y="{H-PAD-30}" fill="#6b7280" font-size="11">最高 {hi:,.0f}</text>'
                f'<text x="8" y="{H-PAD+4}" fill="#6b7280" font-size="11">最低 {lo:,.0f}</text>'
                f'<text x="8" y="16" fill="#4b5262" font-size="10">纵轴自适应（含初始资金）</text>')
        area = f"{PAD},{H-PAD} " + poly + f" {W-PAD},{H-PAD}"
        svg = f'''<svg viewBox="0 0 {W} {H}" style="width:100%;height:auto">
  <defs><linearGradient id="g1" x1="0" y1="0" x2="0" y2="1">
    <stop offset="0%" stop-color="#f5455c" stop-opacity="0.25"/>
    <stop offset="100%" stop-color="#f5455c" stop-opacity="0"/>
  </linearGradient></defs>
  {ylab}
  <polygon points="{area}" fill="url(#g1)"/>
  {base}
  <polyline points="{poly}" fill="none" stroke="#f5455c" stroke-width="2"/>
</svg>'''
        xlabels = "".join(
            f'<span>{nav[i]["date"][5:]}</span>'
            for i in (0, len(nav) // 2, len(nav) - 1))
    else:
        svg = "<p>（净值数据不足）</p>"
        xlabels = ""

    # ── 成交明细 ──
    rows = []
    for t in sorted(closed, key=lambda x: -x["pnl"]):
        c = "#f5455c" if t["pnl"] > 0 else "#21c07a"
        rows.append(f"""<tr>
<td>{esc(t['code'])}</td><td>{esc(t.get('name',''))}</td>
<td>{esc(t['buy_date'])}</td>
<td class="n">{t['buy_price']:.2f}</td><td class="n">{t['sell_date']}</td>
<td class="n">{t['sell_price']:.2f}</td><td class="n">{t['hold_days']}</td>
<td>{esc(t['reason'])}</td>
<td class="n" style="color:{c};font-weight:600">{t['pnl_pct']:+.2f}%</td>
<td class="n" style="color:{c}">{t['pnl']:+,.0f}</td></tr>""")
    tbody = "\n".join(rows)

    # ── 持仓 ──
    hrows = []
    for p in holds:
        px = _live.get(p["code"]) or p.get("现价", p["buy_price"])
        pl_pct = (px / p["buy_price"] - 1) * 100
        c = "#f5455c" if pl_pct > 0 else "#21c07a"
        hrows.append(f"""<tr><td>{esc(p['code'])}</td><td>{esc(p.get('name',''))}</td>
<td>{esc(p['buy_date'])}</td><td class="n">{p['buy_price']:.2f}</td>
<td class="n">{px:.2f}</td><td class="n">{p['shares']}</td>
<td class="n" style="color:{c};font-weight:600">{pl_pct:+.2f}%</td></tr>""")
    htbody = "\n".join(hrows) or '<tr><td colspan="7" class="dim">（当前空仓）</td></tr>'

    # ── v2.10.17 主角区（左总"模拟盘看板太奇怪了，重点不够突出"）──
    #   一眼要看到的是【赚了多少】和【手里拿着什么】，其余都是次要信息。
    hold_pl = 0.0
    hold_cost = 0.0
    for _p in holds:
        _px = _live.get(_p["code"]) or _p.get("现价", _p["buy_price"])
        hold_pl += (_px - _p["buy_price"]) * _p["shares"]
        hold_cost += _p["buy_price"] * _p["shares"]
    if holds:
        _word = "盈利" if hold_pl > 0 else ("亏损" if hold_pl < 0 else "持平")
        hold_hint = f"浮动盈亏 <b style='color:{'#f5455c' if hold_pl > 0 else ('#21c07a' if hold_pl < 0 else '#8b93a1')}'>{hold_pl:+,.0f} 元</b>（{_word}）"
    else:
        hold_hint = "空仓中 · 今日未买入"

    rc = "".join(f'<span class="chip">{esc(k)} {v}笔</span>' for k, v in reasons.items())

    # ── 当前规则（实时读 配置.yaml；改了配置看板自动跟着变，不用手改 HTML）──
    def _cfg():
        p = os.path.join(os.path.dirname(os.path.abspath(__file__)), "配置.yaml")
        out = {}
        try:
            for line in open(p, encoding="utf-8"):
                line = line.split("#")[0].strip()
                if ":" in line and not line.startswith("-"):
                    k, v = line.split(":", 1)
                    v = v.strip()
                    # 剥引号（与 每日运行.load_cfg 保持一致）：否则 `"09:31"` 会连引号一起显示
                    if len(v) >= 2 and v[0] == v[-1] and v[0] in ('"', "'"):
                        v = v[1:-1]
                    out[k.strip()] = v
        except Exception:
            pass
        return out

    c = _cfg()
    def g(k, d="—"):
        return c.get(k, d)
    y = "true"
    _probe = (f"{g('巡视开始')} ~ {g('巡视结束')} 每分钟（达标才买）"
              if g("巡视开始") != "—" else "9:31 / 9:35 / 10:00 / 10:30")
    # v2.9.17：盘中确认按【配置实际值】拼，不能硬编码 ——
    #   原来固定写"主动买占优 ＋ 站上均价"，但那两条 v2.9.5 已停用（配置为 null/false），
    #   导致看板显示的规则比实际执行的更严（误导）。
    _cond = [f"量比 {g('盘中_要求量比')}~{g('盘中_量比上限')}"]
    if g("盘中_要求净额万") not in ("—", ""):
        _cond.append(f"分时净额>{g('盘中_要求净额万')}万")
    _off = []
    if g("盘中_要求主动差") in ("—", "", "null", "none", "~"):
        _off.append("主动买占优")
    if g("盘中_要求站上均价") in ("false", "—", ""):
        _off.append("站上均价")
    _confirm = " ＋ ".join(_cond) + (f"（{'、'.join(_off)}已停用）" if _off else "")
    # v2.9.22：持有规则也从配置拼（含"格局延长"）—— 硬编码会让看板与实际执行不符
    _hold = f"持有 {g('持有天数')} 天"
    _eth = g("延长_门槛浮盈")
    if _eth not in ("—", "", "0"):
        _hold += (f"（浮盈≥{_eth}% 可延长到 {g('延长_最长持有')} 天，"
                  f"回撤 {g('延长_回撤保护')}% 保护利润）")
    _hold += f" ｜ 止盈 {g('止盈百分比')}% ｜ 止损 {g('止损百分比')}%"
    rules = [
        ("最低分数", g("最低分数")),
        ("市值区间", f"{g('市值下限')} – {g('市值上限')} 亿"),
        ("竞价过滤", "排除 −2%~0%（只买大幅低开 / 小幅高开）" if g("竞价_排除小幅低开") == y else "未启用"),
        ("大盘闸门", "剔除大幅低开（上证 < −0.5%）" if g("大盘过滤_剔除大幅低开") == y else "未启用"),
        ("买入时点", _probe),
        ("早盘要求", "现价 ≥ 今开（走强才动手）" if g("盘中_早盘要求走强") == y else "无"),
        ("盘中确认", _confirm if g("盘中确认启用") == y else "未启用"),
        ("持有 / 风控", _hold),
    ]
    rhtml = "".join(
        f'<div class="rule"><span class="rk">{esc(k)}</span><span class="rv">{esc(str(v))}</span></div>'
        for k, v in rules)

    # ── 最近一次筛选漏斗（读 引擎.buy() 写的 日志/筛选_*.json）──
    #    左总："你可能推了二十几个、只交易了一只、甚至一只都没交易" → 让他看得见为什么
    funnel = ""
    try:
        import glob
        from collections import Counter as _C
        _d = os.path.join(os.path.dirname(os.path.abspath(__file__)), "日志")
        _fs = sorted(glob.glob(os.path.join(_d, "筛选_*.json")))
        if _fs:
            _fd = json.load(open(_fs[-1], encoding="utf-8"))

            def _cat(s):
                for k in ("已持仓", "分数", "当日K线", "K线", "高开", "竞价",
                          "盘口", "市值", "盘中未达标", "取不到", "资金", "现金"):
                    if k in s:
                        return k
                return s[:8]
            _sk = [x for x in _fd.get("明细", []) if x.get("结果") == "跳过"]
            _cnt = _C(_cat(x.get("原因", "")) for x in _sk)
            _chips = "".join(f'<span class="chip">{esc(k)} {v}只</span>'
                             for k, v in _cnt.most_common(8))
            _bought = [x for x in _fd.get("明细", []) if x.get("结果") == "买入"]
            _bl = "".join(f'<span class="chip" style="background:#1e3a28;color:#8fd6a8">'
                          f'{esc(x["代码"])} {esc(x.get("名称",""))}</span>' for x in _bought)
            funnel = (f'<div class="rules">'
                      f'<div class="rt">最近一次选股筛查（{esc(_fd.get("日期",""))}）：'
                      f'推荐 <b style="color:#cfd5df">{_fd.get("推荐",0)}</b> 只'
                      f' → 实际买入 <b style="color:#8fd6a8">{_fd.get("买入",0)}</b> 只'
                      f'&nbsp;&nbsp;<span style="color:#6b7280">'
                      f'（模拟盘会独立再筛一遍，买 0~几只都正常）</span></div>'
                      f'{_bl}{_chips}'
                      f'<div style="font-size:11px;color:#6b7280;margin-top:8px">'
                      f'↑ 绿色=实际成交｜灰色=被筛掉的原因分布</div></div>')
    except Exception:
        pass

    # 顶部提示：区分「历史回放」与「真实模拟」，避免看数据的人误读
    # v2.10.17（左总："感觉这个没用，删了"）：**真实模拟的绿色横幅已删** ——
    #   它整句都在重复副标题「虚拟资金，纯模拟，不接券商不下真实订单」，白占一整行。
    #   ⚠️ **历史回放的橙色警告必须保留** —— 那是防止把旧逻辑的负收益误读成"新逻辑不行"。
    mode = s.get("模式", "历史回放")
    warn = ""
    if mode != "真实模拟":
        warn = ('<div class="warn">⚠️ 当前展示的是 <b>历史回放</b>'
                '（用旧版选股逻辑产出的信号，7/27–9/18 推演出来的结果）。'
                'v2.8.0 新排序（20–100亿 + 低位 + 四维加权）尚未据此实跑，'
                '<b>此处的负收益不代表新逻辑不行</b>。</div>')

    ret_c = "#f5455c" if ret > 0 else "#21c07a"
    # v2.9.14：自动刷新（左总 2026-09-21："它是一直不会刷新的吗？"）
    #   页面自己每 30 秒 reload 一次；而"数据"由主系统调度器每 60 秒重新生成
    #   （见 orchestrator._refresh_sim_dashboard）。两者配合 → 不用再反复双击 VBS。
    #   非交易日/主系统没开时，reload 拿到的是同一份文件，无害（页面会显示数据时间）。
    _auto = os.environ.get("SIM_DASH_NO_REFRESH") != "1"
    _meta = '<meta http-equiv="refresh" content="30">' if _auto else ""
    _now = datetime.datetime.now().strftime("%H:%M:%S")
    _tip = ("本页每 30 秒自动刷新（数据由主系统每 60 秒重生成）"
            if _auto else "自动刷新已关闭（手动刷新请双击「总看板.vbs」）")

    html = f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
{_meta}
<title>模拟盘 · 短线AI</title>
<style>
*{{box-sizing:border-box}}
body{{margin:0;background:#14161a;color:#e6e8eb;
font-family:"Noto Serif SC","Source Han Serif SC","Songti SC",SimSun,serif;padding:22px}}
h1{{font-size:19px;margin:0 0 4px;font-weight:600}}
.sub{{color:#8b93a1;font-size:12px;margin-bottom:18px}}
.cards{{display:grid;grid-template-columns:repeat(auto-fit,minmax(140px,1fr));gap:12px;margin-bottom:18px}}
/* v2.10.17 主角区（左总"重点不够突出"）：【赚多少 + 持什么仓】放大成主角，
   其余统计压成一行小标签，规则说明这种低频信息挪到最底部。 */
.hero{{display:grid;grid-template-columns:1.25fr 1fr 1fr;gap:14px;margin-bottom:14px}}
.hero .hi{{background:#1c1f26;border:1px solid #262a33;border-radius:12px;padding:16px 20px}}
.hero .hi.main{{border-color:#39404d;background:#20242c}}
.hero .hk{{font-size:12px;color:#8b93a1;margin-bottom:9px;letter-spacing:.5px}}
.hero .hv{{font-size:32px;font-weight:600;letter-spacing:-.5px;line-height:1.05}}
.hero .hv small{{font-size:15px;font-weight:400;color:#8b93a1;margin-left:4px}}
.hero .hs{{font-size:12px;color:#7c8494;margin-top:9px}}
.mini{{display:flex;flex-wrap:wrap;gap:8px;margin-bottom:16px}}
.mini>span{{background:#1c1f26;border:1px solid #262a33;border-radius:8px;
padding:7px 12px;font-size:12px;color:#8b93a1}}
.mini>span b{{color:#e6e8eb;font-weight:600;margin-left:7px;font-variant-numeric:tabular-nums}}
.card{{background:#1c1f26;border:1px solid #262a33;border-radius:10px;padding:13px 15px}}
.card .k{{font-size:11px;color:#8b93a1;margin-bottom:6px}}
.card .v{{font-size:21px;font-weight:600;letter-spacing:-0.5px}}
.card .v small{{font-size:12px;font-weight:400;color:#8b93a1;margin-left:3px}}
.panel{{background:#1c1f26;border:1px solid #262a33;border-radius:10px;padding:16px;margin-bottom:16px}}
.panel h2{{font-size:13px;margin:0 0 14px;color:#c3c9d4;font-weight:600}}
.xlab{{display:flex;justify-content:space-between;color:#6b7280;font-size:11px;padding:0 36px}}
table{{width:100%;border-collapse:collapse;font-size:12px}}
th{{text-align:left;color:#8b93a1;font-weight:500;padding:7px 8px;border-bottom:1px solid #262a33;
position:sticky;top:0;background:#1c1f26}}
td{{padding:6px 8px;border-bottom:1px solid #20242c}}
td.n,th.n{{text-align:right;font-variant-numeric:tabular-nums}}
tbody tr:hover{{background:#22262f}}
.dim{{color:#6b7280;text-align:center;padding:14px}}
.chip{{display:inline-block;background:#252932;color:#a8b0be;border-radius:5px;
padding:3px 9px;font-size:11px;margin:0 6px 6px 0}}
.scroll{{max-height:460px;overflow:auto}}
.warn{{background:#2a2118;border:1px solid #4a3a22;border-radius:8px;padding:11px 14px;
font-size:12px;color:#d9b678;margin-bottom:16px;line-height:1.7}}
.rules{{background:#1c1f26;border:1px solid #262a33;border-radius:10px;
padding:13px 15px;margin-bottom:18px}}
.rules .rt{{font-size:12px;color:#8b93a1;margin-bottom:9px}}
.rule{{display:flex;font-size:12px;line-height:1.9}}
.rule .rk{{color:#8b93a1;width:86px;flex:none}}
.rule .rv{{color:#cfd5df}}
</style></head><body>
<h1>模拟盘 · 短线AI选股系统</h1>
<div class="sub">虚拟资金，纯模拟，不接券商不下真实订单 ｜ {esc(s.get('开始日期',''))} 起 ｜ 最后更新 {esc(s.get('最后运行') or '历史回放')}<br>
<span style="color:#5b6472">数据生成于 {_now} ｜ {_tip}</span></div>

{warn}

<!-- v2.10.17 主角区（左总"重点不够突出"）：一眼看到【赚多少 + 持什么仓】 -->
<div class="hero">
<div class="hi main"><div class="hk">总资产</div><div class="hv">{money(total)}<small>元</small></div>
<div class="hs">初始 {money(init)} ｜ 可用现金 {money(s['现金'])}</div></div>
<div class="hi"><div class="hk">总收益率</div><div class="hv" style="color:{ret_c}">{ret:+.2f}<small>%</small></div>
<div class="hs">最后结算 {esc(str(s.get('最后运行') or '—'))}</div></div>
<div class="hi"><div class="hk">当前持仓</div><div class="hv">{len(holds)}<small>只</small></div>
<div class="hs">{hold_hint}</div></div>
</div>

<div class="panel"><h2>当前持仓明细</h2>
<div class="scroll"><table>
<thead><tr><th>代码</th><th>名称</th><th>买入日</th><th class="n">买入价</th>
<th class="n">现价</th><th class="n">股数</th><th class="n">浮动盈亏</th></tr></thead>
<tbody>{htbody}</tbody></table></div></div>

<div class="mini">
<span>已平仓<b>{len(closed)} 笔</b></span>
<span>胜率<b>{wr:.1f}%</b></span>
<span>盈亏比<b>{pl:.2f}</b></span>
<span>平均盈利<b style="color:#f5455c">{aw:+.2f}%</b></span>
<span>平均亏损<b style="color:#21c07a">{al:.2f}%</b></span>
<span>最大回撤<b style="color:#21c07a">{mdd:.2f}%</b></span>
</div>

<!-- v2.10.17：规则说明 + 选股漏斗已挪到页面最底部（低频信息，别占首屏） -->

<!-- v2.10.17：原 8 张等大卡片已删 —— 总资产/收益率/当前持仓 → hero 主角区；其余 6 项 → .mini 一行小标签 -->

<div class="panel"><h2>净值曲线</h2>{svg}<div class="xlab">{xlabels}</div></div>

<div class="panel"><h2>平仓原因分布</h2>{rc}</div>

<!-- v2.10.17：原「当前持仓」面板已上移到 hero 主角区正下方（这里避免重复渲染） -->

<div class="panel"><h2>成交明细（按盈亏排序）</h2>
<div class="scroll"><table>
<thead><tr><th>代码</th><th>名称</th><th>买入日</th><th class="n">买入价</th>
<th>卖出日</th><th class="n">卖出价</th><th class="n">持有</th><th>原因</th>
<th class="n">收益率</th><th class="n">盈亏(元)</th></tr></thead>
<tbody>{tbody}</tbody></table></div></div>

<div class="rules">
<div class="rt">当前生效规则（实时读「配置.yaml」，改配置这里自动跟着变）</div>
{rhtml}
</div>

{funnel}
</body></html>"""

    if write:
        open(OUT, "w", encoding="utf-8").write(html)
        print(f"OK -> {OUT}  ({len(html)} bytes)")
        print(f"  总资产 {total:,.0f} | 收益 {ret:+.2f}% | 平仓 {len(closed)} 笔 | 胜率 {wr:.1f}%")
    return html


if __name__ == "__main__":
    main()
