# -*- coding: utf-8 -*-
"""
端到端演练（用临时账户，不污染真实状态）：
  ① 9/17 买入 → ② 9/18 结算（卖出）→ ③ 看板生成
验证：买入/卖出/估值/记账/看板 全链路真的能跑通
"""
import sys, os, json, shutil, datetime

BASE = r"C:/Users/44924/Desktop/hello/短线AI"
sys.path.insert(0, os.path.join(BASE, "模拟盘"))
# v2.9.29：演练用临时账户，是"演戏"→ 不发真实微信通知（否则左总会收到一串假成交）
os.environ["SIM_NO_PUSH"] = "1"
import 引擎 as eg
import 每日运行 as dr

STATE = eg.ACCOUNT_FILE
print("=" * 84)
print("① 备份真实账户")
print("=" * 84)
print(f"  状态文件: {STATE}")
backup = None
if STATE and os.path.exists(STATE):
    # v2.9.29：备份放【系统 temp 目录】—— 原先放项目里（.e2e_backup），
    #   删除失败就会在项目里留垃圾。
    import tempfile
    backup = os.path.join(tempfile.gettempdir(), "_sim_state_e2e_backup.json")
    shutil.copy2(STATE, backup)
    print(f"  已备份 → {backup}")

try:
    cfg = dr.load_cfg()
    print()
    print("=" * 84)
    print("② 用 9/17 信号买入（模拟 9:31 那一档）")
    print("=" * 84)
    st = eg.load_state() if hasattr(eg, "load_state") else eg.DEFAULT_STATE.copy()
    # 重置为演练用
    st["开始日期"] = "2026-09-17"
    st["持仓"], st["已平仓"], st["每日净值"] = [], [], []
    st["现金"] = st["总额"] = float(cfg["初始资金"])
    picks, src = dr.today_picks("2026-09-17", cfg)
    print(f"  信号源={src} 候选={len(picks)} 只")
    _cap = int(cfg.get("候选上限", 0) or 0)
    bought = eg.buy(st, cfg, picks[:_cap] if _cap > 0 else picks, "2026-09-17", eg.get_ohlc)
    print(f"  → 买入 {len(bought)} 只")
    for p in bought:
        print(f"     {p['code']} {p.get('name',''):<8} @{p['buy_price']:.2f} ×{p['shares']}股 "
              f"竞价{p['gap']:+.2f}%  分时资金={p.get('分时资金')}")

    print()
    print("=" * 84)
    print("③ 9/18 结算（含止盈/止损/到期）")
    print("=" * 84)
    sold = eg.settle(st, cfg, "2026-09-18", eg.get_ohlc)
    print(f"  → 卖出 {len(sold)} 笔")
    for s in sold:
        print(f"     {s['code']} {s.get('name',''):<8} {s['pnl_pct']:+.2f}%  {s['reason']}")

    print()
    print("=" * 84)
    print("④ 估值 + 账户汇总")
    print("=" * 84)
    eg.mark_to_market(st, "2026-09-18", eg.get_ohlc)
    ret = (st["总额"] / st["初始资金"] - 1) * 100
    print(f"  总资产 {st['总额']:,.0f}  收益 {ret:+.2f}%  "
          f"持仓 {len(st['持仓'])} 只  已平仓 {len(st['已平仓'])} 笔")
    if st["已平仓"]:
        wins = [x for x in st["已平仓"] if x["pnl"] > 0]
        print(f"  胜率 {len(wins)/len(st['已平仓'])*100:.0f}%（{len(wins)}胜 / "
              f"{len(st['已平仓'])-len(wins)}负）")

    print()
    print("=" * 84)
    print("⑤ 看板渲染（与 /sim 路由同一个函数，只在内存渲染，不落盘）")
    print("=" * 84)
    # v2.9.29（2026-09-21）：不再往桌面写 HTML —— 那个快照已废弃（只会产生陈旧数据，
    # 曾出现"现价停留在买入价"的误导）。改为 write=False 在内存里渲染一次，
    # 渲染成功即证明 /sim 的渲染链路是通的。
    import importlib
    _kb = importlib.import_module("看板")
    html = _kb.main(write=False)
    ok = bool(html) and len(html) > 500
    print(f"  渲染 {'成功 ✅' if ok else '失败 ❌'}  （{len(html) if html else 0:,} 字节，未落盘）")

finally:
    print()
    print("=" * 84)
    print("⑥ 恢复真实账户（保持 100万 / 0 持仓，等周一开跑）")
    print("=" * 84)
    if backup and os.path.exists(backup):
        shutil.copy2(backup, STATE)          # ← 恢复在前（这一步成功 = 账户已还原）
        s = json.load(open(STATE, encoding="utf-8"))
        print(f"  已恢复: 资金 {s['初始资金']:,.0f}  持仓 {len(s['持仓'])}  已平仓 {len(s['已平仓'])}")
        # v2.9.22：删备份失败【不能中断演练】—— 沙箱的 safe-delete 在回收站不可用时会抛 OSError
        #   （2026-09-21 每次跑都因此弹 Traceback，但账户其实已恢复完）。删不掉就留着并提示。
        try:
            os.remove(backup)
        except Exception as _e:
            print(f"  ⚠️ 备份文件没能自动删除（{type(_e).__name__}）—— 账户已恢复，备份残留在:")
            print(f"     {backup}  （可手工删除，不影响任何交易）")
    else:
        print("  无备份（原本就没有状态文件）")
