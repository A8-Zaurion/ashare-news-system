# -*- coding: utf-8 -*-
"""抓取个股「主营业务构成」（东财 F10 · 按维度清洗）— 2026-10-18

【接口（实测可用）】
  GET https://emweb.securities.eastmoney.com/PC_HSF10/BusinessAnalysis/PageAjax?code=SH600308
    · code 前缀：沪市 SH / 深市 SZ + 6 位代码
    · 无需 token；UA 普通浏览器即可；返回 gzip 压缩 JSON
  【返回字段】
    zyfw[].BUSINESS_SCOPE     经营范围全文
    zygcfx[].ITEM_NAME        分部名称（机制纸 / 国内 / 黄金行业 …）
    zygcfx[].MBI_RATIO        该分部收入占比（小数）
    zygcfx[].MAINOP_TYPE      🔑 维度：1=按产品 2=按地区 3=按行业
    zygcfx[].REPORT_DATE      报告期（同一产品会有多期，需只取最新）

【为什么必须按 MAINOP_TYPE 清洗】
  不清洗会把「国内 100%」「境内 92.5%」当主营，把真主营（机制纸 74.1%）挤掉。

【输出】回测/.stock_business.json
  { "600308": { "scope": "…", "date": "2026-06-30",
                "products": [["机制纸", 0.741], …],     # MAINOP_TYPE=1
                "industry": [["造纸", 0.98], …] } }     # MAINOP_TYPE=3

实测：1195 只 → 成功 1187（99.3%），8 线程约 2 分钟，未触发限流。
"""
import gzip
import json
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

BASE = Path(r"C:/Users/44924/Desktop/hello/短线AI")
OUT = BASE / "回测/.stock_business.json"
OLD = BASE / "回测/.stock_business.v1.json"

if OUT.exists() and not OLD.exists():
    OLD.write_text(OUT.read_text(encoding="utf-8"), encoding="utf-8")

codes = set()
for f in (BASE / "回测/.rows_45d_filled.json", BASE / "回测/.rows_36d.json.bak-36天",
          BASE / "回测/.rows_full.json"):
    for r in json.loads(f.read_text(encoding="utf-8")):
        if r.get("code"):
            codes.add(r["code"])
codes = sorted(codes)
print(f"待抓 {len(codes)} 只")


def fetch(code):
    sym = "SH" if code[0] == "6" else "SZ"
    u = ("https://emweb.securities.eastmoney.com/PC_HSF10/BusinessAnalysis/"
         f"PageAjax?code={sym}{code}")
    try:
        req = urllib.request.Request(u, headers={
            "User-Agent": "Mozilla/5.0",
            "Referer": "https://emweb.securities.eastmoney.com/"})
        raw = urllib.request.urlopen(req, timeout=15).read()
        try:
            raw = gzip.decompress(raw)
        except Exception:
            pass
        j = json.loads(raw.decode("utf-8", "ignore"))
        scope = ""
        for z in (j.get("zyfw") or []):
            scope = (z.get("BUSINESS_SCOPE") or "").strip()
            break
        recs = j.get("zygcfx") or []
        if not recs:
            return code, ({"scope": scope[:400]} if scope else None)
        dates = sorted({str(g.get("REPORT_DATE") or "") for g in recs}, reverse=True)
        latest = dates[0] if dates else ""
        prod, indu = {}, {}
        for g in recs:
            if str(g.get("REPORT_DATE") or "") != latest:
                continue
            nm = (g.get("ITEM_NAME") or "").strip()
            if not nm:
                continue
            try:
                rt = float(g.get("MBI_RATIO") or 0)
            except (TypeError, ValueError):
                rt = 0.0
            if rt <= 0:
                continue
            t = str(g.get("MAINOP_TYPE") or "")
            if t == "1":
                prod[nm] = max(prod.get(nm, 0), rt)
            elif t == "3":
                indu[nm] = max(indu.get(nm, 0), rt)
        if not prod and not indu and not scope:
            return code, None
        return code, {
            "scope": scope[:400],
            "date": latest[:10],
            "products": sorted([[k, round(v, 4)] for k, v in prod.items()],
                               key=lambda x: -x[1])[:6],
            "industry": sorted([[k, round(v, 4)] for k, v in indu.items()],
                               key=lambda x: -x[1])[:3],
        }
    except Exception:
        return code, None


data, ok = {}, 0
with ThreadPoolExecutor(max_workers=8) as ex:
    for code, rec in ex.map(fetch, codes):
        if rec:
            data[code] = rec
            ok += 1
        if ok and ok % 150 == 0:
            print(f"  {ok}", flush=True)

OUT.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
clean = sum(1 for v in data.values() if v.get("products") or v.get("industry"))
print(f"完成 {len(data)}/{len(codes)}（含产品/行业维度 {clean} 只）")
