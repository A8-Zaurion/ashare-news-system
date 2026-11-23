# -*- coding: utf-8 -*-
"""
用历史推送数据回放模拟盘，验证交易规则效果
信号源：performance.json（每天实际推送的票）
"""
import json, os, sys, statistics, argparse, shutil
from collections import defaultdict
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
# v2.9.29：回放是"演戏"，不发真实微信通知（否则左总会收到一堆假成交）
os.environ["SIM_NO_PUSH"] = "1"
import 引擎 as eg

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PERF = os.path.join(BASE, "src", "配置", "自动生成的历史战绩（只读）", "performance.json")

# 复用回测阶段已抓好的 K 线缓存，避免重复请求
SRC_CACHE = os.path.join(BASE, "回测", ".ohlc_cache")
if os.path.isdir(SRC_CACHE) and not os.path.isdir(eg.OHLC_CACHE):
    shutil.copytree(SRC_CACHE, eg.OHLC_CACHE)
    print(f"已复用 K线缓存 {len(os.listdir(eg.OHLC_CACHE))} 只")


def load_cfg():
    """极简 yaml 读取（只支持 key: value 和单行列表）"""
    p = os.path.join(BASE, "模拟盘", "配置.yaml")
    cfg = {}
    for line in open(p, encoding="utf-8"):
        line = line.split("#")[0].strip()
        if not line or ":" not in line:
            continue
        k, v = line.split(":", 1)
        k, v = k.strip(), v.strip()
        if v.startswith("[") and v.endswith("]"):
            cfg[k] = [x.strip() for x in v[1:-1].split(",")]
        elif v in ("true", "false"):
            cfg[k] = (v == "true")
        else:
            try:
                cfg[k] = int(v) if "." not in v else float(v)
            except ValueError:
                cfg[k] = v
    return cfg


_CACHE = {}


def kline_of(code):
    if code not in _CACHE:
        _CACHE[code] = eg.get_ohlc(code)
    return _CACHE[code]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0, help="只回放最近N天")
    ap.add_argument("--cash", type=float, default=0, help="覆盖初始资金")
    args = ap.parse_args()

    cfg = load_cfg()
    if args.cash:
        cfg["初始资金"] = args.cash
    eg._log(f"═══ 模拟盘回放启动 ═══  规则：{cfg['进场方式']}买 / 持有{cfg['持有天数']}天 / "
            f"止盈{cfg['止盈百分比']}% 止损{cfg['止损百分比']}% / 高开>{cfg['跳过开盘涨幅超过']}%不买")

    perf = json.load(open(PERF, encoding="utf-8-sig"))
    by_day = defaultdict(list)
    for r in perf:
        by_day[r["date"]].append(r)
    days = sorted(by_day)
    if args.limit:
        days = days[-args.limit:]

    # 预热 K 线
    all_codes = sorted({r["code"] for r in perf})
    print(f"样本 {len(perf)} 条 / {len(all_codes)} 只股票 / {len(days)} 个交易日")
    print("预载 K 线中...", flush=True)
    for i, c in enumerate(all_codes, 1):
        kline_of(c)
        if i % 100 == 0:
            print(f"  {i}/{len(all_codes)}", flush=True)
    ok = sum(1 for c in all_codes if _CACHE.get(c))
    print(f"K线可用 {ok}/{len(all_codes)}\n", flush=True)

    st = eg.DEFAULT_STATE.copy()
    st["初始资金"] = st["现金"] = st["总额"] = float(cfg["初始资金"])
    st["持仓"] = []; st["已平仓"] = []; st["每日净值"] = []
    st["开始日期"] = days[0]

    # v2.10.59（2026-10-17 清理）：档位制度取消 → 不再按 `优先档位` 排序，改**按分数降序**

    for d in days:
        picks = by_day[d]
        picks.sort(key=lambda r: -(r.get("score") or r.get("ai_score") or 0))
        picks = picks[:cfg["候选上限"]] if cfg.get("候选上限") else picks

        sold = eg.settle(st, cfg, d, kline_of)
        bought = eg.buy(st, cfg, picks, d, kline_of)
        eg.mark_to_market(st, d, kline_of)
        st["每日净值"].append({"date": d, "equity": st["总额"],
                               "持仓数": len(st["持仓"])})
        print(f"{d}  买入{len(bought):>2} 卖出{len(sold):>2} | "
              f"市值 {st['总额']:>12,.0f}  持仓 {len(st['持仓']):>2}只  "
              f"累计收益 {(st['总额']/st['初始资金']-1)*100:>+6.2f}%", flush=True)

    # ── 回放结束：剩余持仓按最后收盘价强制平仓（否则只算浮盈、进不了胜率统计）──
    force = []
    for p in st["持仓"]:
        kl = kline_of(p["code"])
        if not kl:
            continue
        px = kl[-1][4]
        gross = px * p["shares"]
        fee = gross * cfg["交易成本百分比"] / 100
        pnl = gross - fee - p["amount"]
        rec = dict(p, sell_date=kl[-1][0], sell_price=round(px, 3),
                   hold_days=0, pnl=round(pnl, 2),
                   pnl_pct=round(pnl / p["amount"] * 100, 2), reason="回放结束强平")
        force.append(rec)
    st["已平仓"].extend(force)
    st["现金"] += sum(r["pnl"] + r["amount"] for r in force)
    st["持仓"] = []
    if force:
        print(f"\n  （回放结束，剩余 {len(force)} 只按最后收盘价平仓）")

    # ── 结算 ──
    print("\n" + "=" * 78)
    print("【回放结果】")
    print("=" * 78)
    total = st["总额"]
    print(f"  初始资金 : {st['初始资金']:>14,.0f} 元")
    print(f"  最终资金 : {total:>14,.0f} 元   （含浮盈持仓）")
    print(f"  总收益率 : {(total/st['初始资金']-1)*100:>+13.2f}%")
    print(f"  区间     : {days[0]} → {days[-1]}（{len(days)} 个交易日）")

    closed = st["已平仓"]
    if closed:
        wins = [t for t in closed if t["pnl"] > 0]
        losses = [t for t in closed if t["pnl"] <= 0]
        print(f"\n  已平仓   : {len(closed)} 笔")
        print(f"  胜率     : {len(wins)/len(closed)*100:>13.1f}%  （{len(wins)}胜 / {len(losses)}负）")
        print(f"  平均盈利 : {statistics.mean([t['pnl_pct'] for t in wins]) if wins else 0:>+13.2f}%")
        print(f"  平均亏损 : {statistics.mean([t['pnl_pct'] for t in losses]) if losses else 0:>+13.2f}%")
        pl = abs(statistics.mean([t['pnl_pct'] for t in wins]) / statistics.mean([t['pnl_pct'] for t in losses])) if wins and losses else 0
        print(f"  盈亏比   : {pl:>13.2f}")
        print(f"  单笔最好 : {max(t['pnl_pct'] for t in closed):>+13.2f}%")
        print(f"  单笔最差 : {min(t['pnl_pct'] for t in closed):>+13.2f}%")
        print(f"  平仓原因 : {dict((k, sum(1 for t in closed if t['reason']==k)) for k in set(t['reason'] for t in closed))}")
        print(f"  平均持仓 : {statistics.mean([t['hold_days'] for t in closed]):>13.1f} 天")

    eq = [x["equity"] for x in st["每日净值"]]
    if eq:
        peak = eq[0]; mdd = 0
        for v in eq:
            peak = max(peak, v)
            mdd = min(mdd, (v / peak - 1) * 100)
        print(f"\n  最大回撤 : {mdd:>13.2f}%")
        print(f"  最高净值 : {max(eq):>14,.0f}")

    # 对照组：同样资金、同样信号，但「开盘追」进场
    print("\n" + "=" * 78)
    print("【对照】如果改成「9:30 开盘追」（其余规则不变）")
    print("=" * 78)
    alt = json.loads(json.dumps(cfg))
    st2 = eg.DEFAULT_STATE.copy()
    st2["初始资金"] = st2["现金"] = st2["总额"] = float(cfg["初始资金"])
    st2["持仓"] = []; st2["已平仓"] = []
    for d in days:
        picks = sorted(by_day[d], key=lambda r: (tier_rank.get(r.get("tier", "B"), 9),))
        picks = picks[:cfg["候选上限"]] if cfg.get("候选上限") else picks
        eg.settle(st2, alt, d, kline_of)
        # 开盘买：直接按当日 open 成交
        for pk in picks:
            if len(st2["持仓"]) >= cfg["最大同时持仓"] or any(p["code"] == pk["code"] for p in st2["持仓"]):
                continue
            kl = kline_of(pk["code"])
            i = next((j for j, r in enumerate(kl) if r[0] == d), None)
            if i is None or i < 1:
                continue
            prev = kl[i - 1][4]
            gap = (kl[i][1] / prev - 1) * 100 if prev else 0
            if gap > cfg["跳过开盘涨幅超过"]:
                continue
            entry = kl[i][1]
            amt = min(st2["现金"] * cfg["单日最大投入比例"] / 100 / max(1, cfg["最大同时持仓"] - len(st2["持仓"])),
                      st2["现金"])
            shares = int(amt / entry / 100) * 100
            if shares < 100 or shares * entry > st2["现金"]:
                continue
            fee = shares * entry * cfg["交易成本百分比"] / 100 / 2
            st2["现金"] -= shares * entry + fee
            st2["持仓"].append(dict(code=pk["code"], name=pk.get("name", ""), tier=pk.get("tier", ""),
                                    buy_date=d, buy_price=round(entry, 3), shares=shares,
                                    amount=round(shares * entry + fee, 2), gap=round(gap, 2)))
        eg.mark_to_market(st2, d, kline_of)
    print(f"  最终资金 : {st2['总额']:>14,.0f} 元   收益率 {(st2['总额']/st2['初始资金']-1)*100:>+6.2f}%")
    if st2["已平仓"]:
        w = [t for t in st2["已平仓"] if t["pnl"] > 0]
        print(f"  已平仓 {len(st2['已平仓'])} 笔，胜率 {len(w)/len(st2['已平仓'])*100:.1f}%")
    diff = (total - st2["总额"]) / st2["初始资金"] * 100
    print(f"\n  ★ 尾盘买 比 开盘追 {'多' if diff>0 else '少'}赚 {abs(diff):.2f} 个百分点")

    eg.save_state(st)
    print(f"\n账户状态已保存 → {eg.ACCOUNT_FILE}")


if __name__ == "__main__":
    main()
