# -*- coding: utf-8 -*-
"""
模拟盘每日自动运行 —— 分两个时点：
  9:31  盘中买入：读 9:00 落盘的早盘快照 → 按当日开盘价成交
  15:20 收盘结算：检查持仓止盈/止损/到期 → 卖出

每次都会：估值 → 保存账户 → 重新生成看板 HTML

用法：
    python 模拟盘/每日运行.py                 # 跑今天（买卖都做）
    python 模拟盘/每日运行.py 2026-09-18      # 补跑指定日期（买卖都做）
    python 模拟盘/每日运行.py 2026-09-18 buy  # 只买入
    python 模拟盘/每日运行.py 2026-09-18 settle
"""
import json, os, sys, time, datetime, subprocess

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SIM = os.path.join(BASE, "模拟盘")
sys.path.insert(0, SIM)
import 引擎 as eg

PERF = os.path.join(BASE, "src", "配置", "自动生成的历史战绩（只读）", "performance.json")
DASHBOARD = os.path.join(SIM, "看板.py")
# v2.9.29（2026-09-21）：桌面 HTML 快照已废弃 —— 看板改为 `/sim` 服务端实时渲染，
# 文件版只会产生"陈旧数据"（曾出现现价停留在买入价 3.23 的误导）。


def load_cfg():
    p = os.path.join(SIM, "配置.yaml")
    cfg = {}
    for line in open(p, encoding="utf-8"):
        line = line.split("#")[0].strip()
        if not line or ":" not in line:
            continue
        k, v = line.split(":", 1)
        k, v = k.strip(), v.strip()
        # 🔴 剥离引号：`token: ""` 若不处理会变成字符串 '""'（两个双引号字符），
        #    导致"未配置"被误判成"已配置"。空串/带引号的都归一成空字符串。
        if len(v) >= 2 and v[0] == v[-1] and v[0] in ('"', "'"):
            v = v[1:-1]
        if v == "":
            cfg[k] = ""
            continue
        if v.startswith("[") and v.endswith("]"):
            cfg[k] = [x.strip() for x in v[1:-1].split(",")]
        elif v in ("true", "false"):
            cfg[k] = (v == "true")
        # 🔴 必须处理 null：否则 "null" 会变成字符串 → 引擎判断 `is not None` 时当成启用，
        #    再拿 float 和 str 比大小直接 TypeError（已踩过）
        elif v.lower() in ("null", "none", "~"):
            cfg[k] = None
        else:
            try:
                cfg[k] = int(v) if "." not in v else float(v)
            except ValueError:
                cfg[k] = v
    return cfg


SNAP = os.path.join(BASE, "src", "配置", ".morning_snapshot.json")


def today_picks(date: str, cfg: dict):
    """
    取当天系统实际推送的票，按档位优先级排序。
    信号源优先级：
      ① .morning_snapshot.json —— 9:00 推送即落盘，**盘中(9:31)就能用**，且含 ai_score
      ② performance.json       —— 收盘后才写，用作回退/补跑
    """
    # v2.10.59（2026-10-17 清理）：档位制度取消 → `优先档位` 配置作废，改按分数降序（见下方 sort）
    min_score = cfg.get("最少分数", 0) or 0
    src = None
    sub = []

    if os.path.exists(SNAP):
        try:
            d = json.load(open(SNAP, encoding="utf-8-sig"))
            if d.get("date") == date:
                sub = d.get("picks", [])
                src = "早盘快照"
        except Exception:
            pass
    if not sub and os.path.exists(PERF):
        sub = [r for r in json.load(open(PERF, encoding="utf-8-sig"))
               if r.get("date") == date]
        src = "performance"

    if not sub:
        return [], None
    # 最少分数过滤（只有早盘快照带 ai_score，performance 没有该字段）
    if min_score and sub and isinstance(sub[0].get("ai_score"), (int, float)):
        sub = [r for r in sub if (r.get("ai_score") or 0) >= min_score]
    sub.sort(key=lambda r: -(r.get("score") or r.get("ai_score") or 0))   # v2.10.59：改按分数降序（原按档位优先级）
    picks = [{"code": r["code"], "name": r.get("name", ""),
              "tier": r.get("tier", ""), "score": r.get("ai_score")}
             for r in sub]
    return picks, src


def run(date: str = None, phase: str = "all", refresh_dashboard: bool = True) -> dict:
    """
    phase:
      buy    —— 只买入（盘中 9:31 用，读早盘快照按开盘价成交）
      settle —— 只结算卖出（收盘后 15:20 用）
      all    —— 先结算再买入（手动补跑/收盘后一次性跑）
    """
    date = date or datetime.date.today().isoformat()
    cfg = load_cfg()
    st = eg.load_state()

    if not st.get("开始日期"):
        st["开始日期"] = date

    eg._log(f"═══ 模拟盘每日运行 {date} [{phase}] ═══")

    sold, bought = [], []
    src = None
    picks_all = []

    if phase in ("settle", "all"):
        sold = eg.settle(st, cfg, date, eg.get_ohlc)

    if phase in ("buy", "all"):
        picks_all, src = today_picks(date, cfg)
        # 盘中(9:31)早盘快照可能还没写完（9:00推送要跑十几分钟）→ 等待重试，
        # 绝不"一声不吭就不买"（静默失败是红线）。补跑(all)不重试：历史数据不会突然出现。
        _wait = 0
        while not picks_all and phase == "buy" and _wait < 3:
            _wait += 1
            eg._log(f"[!] 第{_wait}次未取到当日推送（快照可能尚未生成），等 60 秒重试...")
            time.sleep(60)
            picks_all, src = today_picks(date, cfg)
        if not picks_all:
            eg._log(f"[!] {date} 无推送记录（非交易日 / 9:00推送未生成 / 已重试{_wait}次）→ 今日不买入")
        # v2.9.56：候选上限（0 = 全部）—— 看板的票都应该看，看完再按自己的关卡卡
        _cap = int(cfg.get("候选上限", 0) or 0)
        picks = picks_all[:_cap] if _cap > 0 else picks_all
        if src:
            _cn = f"取前 {len(picks)} 只" if _cap > 0 else "**全部看**"
            eg._log(f"  信号源: {src}（看板 {len(picks_all)} 只候选 → {_cn}）")
        bought = eg.buy(st, cfg, picks, date, eg.get_ohlc)

    # 估值
    eg.mark_to_market(st, date, eg.get_ohlc)

    # 净值记录（同一天重复跑则覆盖，保证幂等）
    st["每日净值"] = [x for x in st["每日净值"] if x.get("date") != date]
    st["每日净值"].append({"date": date, "equity": st["总额"], "持仓数": len(st["持仓"])})
    st["每日净值"].sort(key=lambda x: x["date"])
    st["最后运行"] = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")

    eg.save_state(st)

    ret = (st["总额"] / st["初始资金"] - 1) * 100
    eg._log(f"  卖出 {len(sold)} 笔 / 买入 {len(bought)} 笔 | "
            f"总资产 {st['总额']:,.0f}（{ret:+.2f}%）| 持仓 {len(st['持仓'])} 只")

    # 4) 看板
    # v2.9.29：不再生成桌面 HTML —— 看板入口是 `/sim`（服务端每次请求实时渲染，
    #   数据永远最新）。原先这里"结算后重生成一次 HTML"是给静态页面打的补丁，现已无必要。
    #   （若真要手动导出快照：`python 模拟盘/看板.py <输出路径>` 仍可用）
    _ = refresh_dashboard

    return {"date": date, "phase": phase, "sold": len(sold), "bought": len(bought),
            "equity": st["总额"], "ret_pct": ret,
            "candidates": len(picks_all), "source": src}


if __name__ == "__main__":
    d = sys.argv[1] if len(sys.argv) > 1 else None
    ph = sys.argv[2] if len(sys.argv) > 2 else "all"
    r = run(d, ph)
    print(json.dumps(r, ensure_ascii=False, indent=2))
