"""同花顺行业板块：清单 + 涨跌幅 + 成分股 → 本地缓存。

左总 2026-10-20 决定：**全链路统一用同花顺行业板块**（废弃申万三级/一级）。

数据来源
  · 行业清单 + 涨跌幅 → akshare `stock_board_industry_summary_ths()`（约 2 秒，一次拿全）
  · 成分股 → akshare `stock_board_industry_cons_em()`（东财，低频/易限流 ⇒ **缓存 1 天**）

产出
  `src/配置/ths_sectors.json`
    {
      "updated_at": "2026-10-20 13:30",
      "sectors": {
         "半导体": {"pct": 3.16, "stocks": [{"code":"688608","name":"恒玄科技"}, ...],
                    "leader": "恒玄科技", "up": 168, "down": 22},
         ...
      }
    }

用法
  `python 工具/抓取_同花顺行业.py`            # 只刷涨跌幅（快，2 秒）
  `python 工具/抓取_同花顺行业.py --cons`      # 同时抓成分股（90 个行业，约 2 分钟）
"""
import argparse
import json
import os
import sys
import time

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(BASE, "src", "配置", "ths_sectors.json")


def load_old() -> dict:
    if os.path.exists(OUT):
        try:
            return json.load(open(OUT, encoding="utf-8"))
        except Exception:
            pass
    return {"updated_at": "", "sectors": {}}


def fetch_summary() -> dict:
    """同花顺行业汇总：板块 → 涨跌幅/涨跌家数/领涨股。"""
    import akshare as ak
    df = ak.stock_board_industry_summary_ths()
    out = {}
    for _, r in df.iterrows():
        nm = str(r.get("板块") or "").strip()
        if not nm:
            continue
        try:
            pct = float(r.get("涨跌幅"))
        except (TypeError, ValueError):
            continue
        out[nm] = {"pct": pct,
                   "up": _int(r.get("上涨家数")),
                   "down": _int(r.get("下跌家数")),
                   "leader": str(r.get("领涨股") or "").strip() or None,
                   "turnover": _f(r.get("总成交额"))}
    return out


def _int(v):
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return None


def _f(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def fetch_cons(name: str) -> list:
    """某行业成分股（东财，可能限流）。"""
    import akshare as ak
    df = ak.stock_board_industry_cons_em(symbol=name)
    out = []
    for _, r in df.iterrows():
        c = str(r.get("代码") or "").strip().zfill(6)
        n = str(r.get("名称") or "").strip()
        if len(c) == 6 and c.isdigit() and n:
            out.append({"code": c, "name": n})
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--cons", action="store_true", help="同时抓成分股")
    args = ap.parse_args()

    data = load_old()
    secs = data.setdefault("sectors", {})

    print("拉同花顺行业汇总…", flush=True)
    t0 = time.time()
    summary = fetch_summary()
    print(f"  ✅ {len(summary)} 个行业，{time.time()-t0:.1f}s", flush=True)

    for nm, v in summary.items():
        old = secs.get(nm) or {}
        old.update(v)                       # 涨跌幅等实时覆盖
        old.setdefault("stocks", [])
        secs[nm] = old
    # 清掉同花顺已不存在的旧行业
    for nm in list(secs):
        if nm not in summary:
            del secs[nm]

    if args.cons:
        todo = [nm for nm in summary if not (secs[nm].get("stocks"))]
        print(f"抓成分股：{len(todo)} 个行业（东财，约 {len(todo)*1.2/60:.1f} 分钟）", flush=True)
        for i, nm in enumerate(todo, 1):
            try:
                st = fetch_cons(nm)
                if st:
                    secs[nm]["stocks"] = st
                print(f"  [{i}/{len(todo)}] {nm}: {len(st)} 只", flush=True)
            except Exception as e:
                print(f"  [{i}/{len(todo)}] {nm}: ❌ {type(e).__name__}", flush=True)
                time.sleep(3)
                continue
            time.sleep(1.2)

    data["updated_at"] = time.strftime("%Y-%m-%d %H:%M")
    json.dump(data, open(OUT, "w", encoding="utf-8"), ensure_ascii=False)

    n_stk = sum(len(v.get("stocks") or []) for v in secs.values())
    n_ok = sum(1 for v in secs.values() if v.get("stocks"))
    print(f"\n完成：{len(secs)} 个行业｜{n_ok} 个有成分股｜共 {n_stk} 条板块-个股")
    print(f"输出：{OUT}")


if __name__ == "__main__":
    main()
