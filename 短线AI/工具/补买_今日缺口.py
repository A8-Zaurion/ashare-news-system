"""补买：把今天"本该买但被槽位卡掉"的票，按**今早的价格**补进模拟盘持仓。

左总 2026-10-20："只要有钱就一直买……你把今天早上本来该买的，按照那个价格买进去吧，
                     你别拿现在价格买，你就拿我们本应该买的去买"

规则（与引擎完全一致，只是不再受"最多 3 只"限制）：
  · 候选 = `.morning_snapshot.json`（按引擎同样的排序）
  · 竞价闸门：−2% ≤ gap ≤ +2%（v2.10.83）
  · 每笔金额 = 总额 × 单票上限 25%（≈26.5 万），现金不够就停
  · **成交价 = 今日开盘价**（不是现价）—— 补历史，不用现价
  · 已持有的票跳过

⚠️ 只读行情、只写 `模拟盘/账户状态.json`（写前自动备份）。
⚠️ 幂等：已补过的（`补买` 标记）不会重复补。
"""
import json
import os
import sys
import time

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

SNAP = os.path.join(BASE, "src", "配置", ".morning_snapshot.json")
ACC = os.path.join(BASE, "模拟盘", "账户状态.json")
CFG = os.path.join(BASE, "模拟盘", "配置.yaml")


def load_cfg():
    import yaml
    return yaml.safe_load(open(CFG, encoding="utf-8"))


def today_open(code: str):
    """今日开盘价 + 昨收。

    用**新浪快照**（`hq.sinajs.cn`，一次一只，轻量）：
      `var hq_str_sh600000="浦发银行,今开,昨收,现价,最高,最低,..."`
    ⚠️ stockdb 数据只到 9-18（未更新），拿不到今天的 K 线，所以不用它。
    """
    import urllib.request as _u
    sym = ("sh" if code.startswith(("6", "9")) else ("bj" if code.startswith(("4", "8")) else "sz")) + code
    url = f"https://hq.sinajs.cn/list={sym}"
    try:
        op = _u.build_opener(_u.ProxyHandler({}))
        req = _u.Request(url, headers={"User-Agent": "Mozilla/5.0",
                                       "Referer": "https://finance.sina.com.cn/"})
        with op.open(req, timeout=10) as r:
            txt = r.read().decode("gbk", "ignore")
        body = txt.split('"')[1] if '"' in txt else ""
        f = body.split(",")
        if len(f) < 4:
            return None, None
        o, pc = float(f[1]), float(f[2])
        if o <= 0 or pc <= 0:
            return None, None
        return o, pc
    except Exception:
        return None, None


def main():
    cfg = load_cfg()
    acc = json.load(open(ACC, encoding="utf-8"))
    snap = json.load(open(SNAP, encoding="utf-8"))
    picks = snap if isinstance(snap, list) else (snap.get("picks") or snap.get("items") or [])

    hold = {p["code"] for p in (acc.get("持仓") or [])}
    print(f"快照 {len(picks)} 只｜已持 {len(hold)} 只｜现金 {acc.get('现金'):.0f}")

    cap_pct = cfg.get("单票最大仓位比例") or 25
    per = acc.get("总额", 1_000_000) * cap_pct / 100
    lo = -(abs(cfg.get("竞价_大幅低开下限") or 2))
    hi = cfg.get("跳过开盘涨幅超过") or 2
    cost_pct = cfg.get("交易成本百分比") or 0

    added = []
    for pk in picks:
        code = str(pk.get("code") or "")
        if not code or code in hold:
            continue
        if acc["现金"] < per * 0.5:
            print("现金不足，停止")
            break
        o, pc = today_open(code)
        if not o or not pc:
            print(f"  {code} {pk.get('name')} 取不到今早开盘价 → 跳过")
            continue
        gap = (o / pc - 1) * 100
        if not (lo <= gap <= hi):
            continue                      # 竞价闸门（与引擎一致）
        amount = min(per, acc["现金"])
        shares = int(amount / o / 100) * 100
        if shares < 100:
            continue
        cost = shares * o
        fee = cost * cost_pct / 100
        if cost + fee > acc["现金"]:
            continue
        acc["现金"] -= (cost + fee)
        pos = {"code": code, "name": pk.get("name", ""), "tier": pk.get("tier", ""),
               "buy_date": time.strftime("%Y-%m-%d"), "buy_price": round(o, 3),
               "shares": shares, "amount": round(cost + fee, 2),
               "补买": True, "note": f"按今早开盘价补买（gap {gap:+.2f}%）"}
        acc.setdefault("持仓", []).append(pos)
        hold.add(code)
        added.append(pos)
        print(f"  ✅ 补买 {code} {pk.get('name')} @{o:.2f}（gap{gap:+.2f}%）{shares}股 花{cost+fee:.0f}")

    if not added:
        print("没有需要补买的票（要么已持、要么没过竞价闸门）")
        return

    # 备份后写入
    bak = ACC + f".bak-补买前-{time.strftime('%H%M')}"
    json.dump(json.load(open(ACC, encoding="utf-8")), open(bak, "w", encoding="utf-8"),
              ensure_ascii=False)
    json.dump(acc, open(ACC, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(f"\n补买 {len(added)} 只，剩余现金 {acc['现金']:.0f}")
    print(f"备份: {bak}")


if __name__ == "__main__":
    main()
