"""抓东财板块（行业 t:2 + 概念 t:3）及每个板块的成分股，存本地 JSON。

左总 2026-10-20 决定：**全链路统一用东财板块**（不再申万三级 + 转换）。
本脚本只读（拉东财公开接口），产出 `src/配置/eastmoney_sectors.json`：

    {
      "updated_at": "2026-10-20 11:05",
      "sectors": {
         "BK1318": {"name": "光伏主材", "kind": "industry", "pct": 1.23,
                    "stocks": [{"code":"601012","name":"隆基绿能"}, ...]},
         ...
      }
    }

防封（查到的东财规则：60 次/分、并发≤5、1h 45000 次封 20h）：
  · **串行**，每次请求间隔 1.0~1.4 秒随机
  · **断点续传**：已抓过的板块跳过（重跑只补没抓的）
  · 失败重试 2 次（间隔翻倍），仍失败则记录并继续
"""
import json
import os
import random
import sys
import time
import urllib.request

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(BASE, "src", "配置", "eastmoney_sectors.json")
HDR = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                     "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36",
       "Referer": "https://quote.eastmoney.com/"}

# 榜单里混的涨停统计类伪板块（不是真概念）
SKIP = ("昨日", "涨停", "连板", "打板", "首板", "二板", "三板", "四板",
        "题材股", "次新股", "融资融券", "转融券", "沪深300", "上证50",
        "中证500", "创业板综", "标普", "MSCI")


def _get(url: str, retry: int = 2):
    op = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    for i in range(retry + 1):
        try:
            with op.open(urllib.request.Request(url, headers=HDR), timeout=12) as r:
                return json.loads(r.read().decode("utf-8", "ignore"))
        except Exception:
            if i == retry:
                raise
            time.sleep(1.5 * (i + 1))
    return None


def fetch_list(fs: str) -> list:
    """板块列表（行业 m:90+t:2 / 概念 m:90+t:3）。"""
    url = ("https://push2.eastmoney.com/api/qt/clist/get"
           f"?pn=1&pz=200&po=1&np=1&fltt=2&invt=2&fid=f3&fs={fs}"
           "&fields=f2,f3,f12,f14")
    d = _get(url)
    items = ((d or {}).get("data") or {}).get("diff") or []
    out = []
    for it in items:
        nm = it.get("f14") or ""
        if any(k in nm for k in SKIP):
            continue
        try:
            pct = float(it.get("f3"))
        except (TypeError, ValueError):
            continue
        out.append({"code": it.get("f12"), "name": nm, "pct": pct})
    return out


def fetch_stocks(bk: str) -> list:
    """某板块的成分股。"""
    url = ("https://push2.eastmoney.com/api/qt/clist/get"
           f"?pn=1&pz=200&po=1&np=1&fltt=2&invt=2&fid=f3&fs=b:{bk}"
           "&fields=f12,f14")
    d = _get(url)
    items = ((d or {}).get("data") or {}).get("diff") or []
    out = []
    for it in items:
        c, n = it.get("f12"), it.get("f14")
        if c and n and len(str(c)) == 6:
            out.append({"code": str(c), "name": str(n)})
    return out


def main():
    # 断点续传：已有文件里的板块不重复抓
    data = {"updated_at": "", "sectors": {}}
    if os.path.exists(OUT):
        try:
            data = json.load(open(OUT, encoding="utf-8"))
            print(f"续传：已有 {len(data.get('sectors') or {})} 个板块")
        except Exception:
            pass
    secs = data.setdefault("sectors", {})

    # ① 板块清单
    print("拉板块清单…", flush=True)
    inds = fetch_list("m:90+t:2")
    time.sleep(1.2)
    cons = fetch_list("m:90+t:3")
    print(f"  行业 {len(inds)} 个｜概念 {len(cons)} 个", flush=True)
    meta = {}
    for s in inds:
        meta[s["code"]] = {"name": s["name"], "kind": "industry", "pct": s["pct"]}
    for s in cons:
        meta[s["code"]] = {"name": s["name"], "kind": "concept", "pct": s["pct"]}

    # ② 逐个抓成分股（已抓过的跳过）
    todo = [(c, m) for c, m in meta.items()
            if not (secs.get(c) or {}).get("stocks")]
    print(f"待抓成分股：{len(todo)} 个板块（间隔 1.0~1.4s，预计 {len(todo)*1.2/60:.1f} 分钟）",
          flush=True)

    for i, (c, m) in enumerate(todo, 1):
        try:
            st = fetch_stocks(c)
        except Exception as e:
            print(f"  [{i}/{len(todo)}] {c} {m['name']} 失败 {type(e).__name__}", flush=True)
            secs[c] = {"name": m["name"], "kind": m["kind"], "pct": m["pct"], "stocks": []}
            time.sleep(2)
            continue
        secs[c] = {"name": m["name"], "kind": m["kind"], "pct": m["pct"], "stocks": st}
        if i % 20 == 0 or i == len(todo):
            print(f"  [{i}/{len(todo)}] {m['name']} {len(st)} 只（累计 {len(secs)} 个板块）",
                  flush=True)
            data["updated_at"] = time.strftime("%Y-%m-%d %H:%M")
            json.dump(data, open(OUT, "w", encoding="utf-8"), ensure_ascii=False)
        time.sleep(1.0 + random.random() * 0.4)

    data["updated_at"] = time.strftime("%Y-%m-%d %H:%M")
    json.dump(data, open(OUT, "w", encoding="utf-8"), ensure_ascii=False)

    # ③ 汇总
    n_ok = sum(1 for v in secs.values() if v.get("stocks"))
    n_stk = sum(len(v.get("stocks") or []) for v in secs.values())
    print(f"\n完成：{n_ok}/{len(secs)} 个板块有成分股，共 {n_stk} 条板块-个股关系")
    print(f"输出：{OUT}")


if __name__ == "__main__":
    main()
