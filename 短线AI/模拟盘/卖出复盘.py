# -*- coding: utf-8 -*-
"""
模拟盘 · 单票卖出复盘（v2.9.31，2026-09-21）
====================================================================
左总要求：
  "模拟盘一只股票，结算以后，无论是亏损还是盈利，要写这一只股票的复盘，
   写在一个文本文档上（hello\\复盘统计-AI），并且新增一条复盘推送。"

产出：
  ① 把本次交易的完整经过**追加**写入 hello\\复盘统计-AI\\模拟盘复盘.txt
  ② 生成复盘要点，供微信推送（见 微信推送.push_sell_review）

原则（重要）：
  - 只写【真实记录下来的数据】：买入时的档位/竞价/量比/净额、卖出的原因与盈亏、
    持有期内的真实最高最低。
  - **不编造、不猜测**"为什么涨/为什么跌"（那需要消息面，我们没有留存当日消息）。
  - 小结用【规则化的事实描述】：触发了哪条规则（止盈/止损/到期/延长回撤），
    以及"最高冲到多少、最后卖在多少"，不做主观归因。

⚠️ 演练/自检（SIM_NO_PUSH=1）时**不写文件也不推送**，避免假数据污染复盘文档。
"""
import os
import datetime

REVIEW_DIR = r"C:\Users\44924\Desktop\hello\复盘统计-AI"
REVIEW_FILE = os.path.join(REVIEW_DIR, "模拟盘复盘.txt")

LINE = "─" * 46


def _f(v, default=None):
    try:
        return float(v)
    except Exception:
        return default


def _range_stats(code, buy_date, sell_date, kline_fn):
    """持有期内的真实最高 / 最低价（来自日K，不猜）。"""
    try:
        kl = kline_fn(code)
    except Exception:
        return None, None
    if not kl:
        return None, None
    ds = [r[0] for r in kl]
    if buy_date not in ds:
        return None, None
    i0 = ds.index(buy_date)
    i1 = ds.index(sell_date) if sell_date in ds else len(kl) - 1
    seg = kl[i0:i1 + 1]
    try:
        return max(r[2] for r in seg), min(r[3] for r in seg)
    except Exception:
        return None, None


def _summary(rec, buy_price, hi, lo):
    """规则化的小结 —— 只说事实，不归因。"""
    pnl_pct = _f(rec.get("pnl_pct")) or 0.0
    reason = str(rec.get("reason") or "")
    bits = []

    if "止盈" in reason:
        bits.append("涨到 +20% 止盈线，按规则锁定利润。")
    elif "止损" in reason:
        bits.append(f"跌破 −5% 止损线，按纪律离场（实亏 {pnl_pct:.2f}%）。")
    elif "延长" in reason or "回撤" in reason:
        bits.append("触发「格局延长」后从最高点回撤 4%，按规则卖出，保住了部分利润。")
    elif "到期" in reason:
        if pnl_pct > 0:
            bits.append(f"持有满 2 天到期，正常了结（{pnl_pct:+.2f}%）。")
        else:
            bits.append(f"持有满 2 天到期，未能走强，小亏了结（{pnl_pct:+.2f}%）。")

    bp = _f(buy_price)
    if hi and bp:
        hi_pct = (hi / bp - 1) * 100
        if hi_pct > pnl_pct + 2:
            bits.append(f"持有期最高冲到 {hi:.2f}（{hi_pct:+.2f}%），"
                        f"但没能在高点卖出，回吐了一部分。")
        elif hi_pct > 0:
            bits.append(f"持有期最高 {hi:.2f}（{hi_pct:+.2f}%）。")
    if lo and bp:
        lo_pct = (lo / bp - 1) * 100
        if lo_pct < -2:
            bits.append(f"持有期最低下探 {lo:.2f}（{lo_pct:+.2f}%）。")
    return " ".join(bits) if bits else "（无额外说明）"


def build_review(pos, rec, kline_fn=None):
    """生成 (文档段落, 推送要点) —— 两段文本，都不落盘。"""
    code = pos.get("code", "")
    name = pos.get("name") or ""
    nm = f"{name}({code})" if name else code

    buy_px = _f(pos.get("buy_price")) or 0.0
    sell_px = _f(rec.get("sell_price")) or 0.0
    shares = pos.get("shares") or 0
    amount = _f(pos.get("amount")) or 0.0
    pnl = _f(rec.get("pnl")) or 0.0
    pnl_pct = _f(rec.get("pnl_pct")) or 0.0
    hold = rec.get("hold_days")
    reason = rec.get("reason") or ""
    buy_date = pos.get("buy_date") or ""
    sell_date = rec.get("sell_date") or ""

    hi, lo = _range_stats(code, buy_date, sell_date, kline_fn)
    pk = pos.get("盘口") or {}
    gap = _f(pos.get("gap"))
    lv = _f(pk.get("量比"))
    net = pk.get("净额万")
    turn = pk.get("换手")
    dev = pk.get("价vs均价")

    emoji = "📈" if pnl > 0 else ("📉" if pnl < 0 else "➖")

    # ── 文档段落（详细）──
    L = []
    L.append("")
    L.append("═" * 50)
    L.append(f"  模拟盘 · 单票复盘   {emoji} {pnl_pct:+.2f}%")
    L.append("═" * 50)
    L.append(f"  股票：{nm}")
    L.append(f"  档位：{pos.get('tier') or '—'}")
    L.append("")
    L.append("【买 入】")
    L.append(f"  买入日   {buy_date}")
    L.append(f"  买入价   {buy_px:.2f} 元 × {shares:,} 股 = {amount:,.0f} 元")
    if gap is not None:
        L.append(f"  竞价涨幅 {gap:+.2f}%")
    if lv is not None:
        L.append(f"  当时量比 {lv:.2f}")
    if net is not None:
        L.append(f"  分时净额 {net:+.0f} 万")
    if turn is not None:
        L.append(f"  当时换手 {turn}%")
    if dev is not None:
        L.append(f"  价vs均价 {dev:+.2f}%")
    L.append("")
    L.append("【卖 出】")
    L.append(f"  卖出日   {sell_date}")
    L.append(f"  卖出价   {sell_px:.2f} 元")
    L.append(f"  持有     {hold} 天（{reason}）")
    L.append(f"  盈亏     {pnl:+,.0f} 元（{pnl_pct:+.2f}%）")
    L.append("")
    L.append("【过 程】")
    if hi:
        L.append(f"  最高 {hi:.2f}（{(hi/buy_px-1)*100:+.2f}%）" if buy_px else f"  最高 {hi:.2f}")
    if lo:
        L.append(f"  最低 {lo:.2f}（{(lo/buy_px-1)*100:+.2f}%）" if buy_px else f"  最低 {lo:.2f}")
    L.append("")
    L.append("【小 结】")
    L.append(f"  {_summary(rec, buy_px, hi, lo)}")
    L.append("")
    doc = "\n".join(L)

    # ── 推送要点（精简）──
    P = [f"【模拟盘 · 卖出复盘】",
         f"股票：{nm}",
         f"买入 {buy_date} @{buy_px:.2f}",
         f"卖出 {sell_date} @{sell_px:.2f}（{reason}，持有 {hold} 天）",
         f"{LINE[:22]}",
         f"盈亏：{pnl:+,.0f} 元（{pnl_pct:+.2f}%）"]
    if hi and buy_px:
        P.append(f"过程：最高 {(hi/buy_px-1)*100:+.2f}% / 最低 {(lo/buy_px-1)*100:+.2f}%")
    P.append(f"{_summary(rec, buy_px, hi, lo)}")
    P.append("（虚拟交易，未下真实订单）")
    push = "\n".join(P)

    return doc, push


def append_review(doc_text, path=None):
    """追加写入复盘文档。返回文件路径。"""
    path = path or REVIEW_FILE
    os.makedirs(os.path.dirname(path), exist_ok=True)
    enc = "utf-8" if os.path.exists(path) else "utf-8-sig"   # 首次带 BOM（记事本友好）
    stamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
    with open(path, "a", encoding=enc) as f:
        f.write(f"\n[记录于 {stamp}]\n")
        f.write(doc_text)
    return path


def make_review(pos, rec, kline_fn=None, path=None, enabled=True):
    """主入口：写文件 + 返回推送要点。enabled=False（演练）时什么都不做。"""
    if not enabled:
        return None, None
    try:
        doc, push = build_review(pos, rec, kline_fn)
        p = append_review(doc, path)
        return p, push
    except Exception:
        # v2.10.30：不再静默吞异常（原为直接 return）—— 失败必须留痕，否则"写了没写"无从查证
        import traceback
        traceback.print_exc()
        return None, None


if __name__ == "__main__":
    # 自测（写临时文件，不污染正式文档）
    import tempfile
    tmp = os.path.join(tempfile.gettempdir(), "_review_selftest.txt")
    if os.path.exists(tmp):
        os.remove(tmp)
    pos = {"code": "600110", "name": "诺德股份", "tier": "A", "buy_date": "2026-09-16",
           "buy_price": 12.0, "shares": 6000, "amount": 72000, "gap": 1.0,
           "盘口": {"量比": 1.9, "净额万": 23, "换手": 0.8, "价vs均价": 0.3}}
    rec = {"sell_date": "2026-09-18", "sell_price": 12.28, "hold_days": 2,
           "reason": "到期", "pnl": 1643, "pnl_pct": 2.28}
    p, push = make_review(pos, rec, kline_fn=None, path=tmp)
    print("写入:", p)
    print(open(tmp, encoding="utf-8-sig").read())
    print("──── 推送要点 ────")
    print(push)
