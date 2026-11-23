# -*- coding: utf-8 -*-
"""用新浪 F10 补「主营一句话」— 备用源兜底 — 2026-10-18

为什么需要：
  东财 zygcfx 里部分公司（如 600547 山东黄金）只给了「按地区」维度，
  没有「按产品」维度 → 主营构成抓不到，只剩经营范围。

备用源（实测可用）：
  GET https://vip.stock.finance.sina.com.cn/corp/go.php/vCI_CorpInfo/stockid/600308.phtml
    · 页面 GBK；正则取「主营业务」那一行
    · 返回如：造纸、纸制品、纸料加工的生产和销售等。

输出：把一句话主营写回 回测/.stock_business.json 的 "main" 字段
"""
import json
import re
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

BASE = Path(r"C:/Users/44924/Desktop/hello/短线AI")
F = BASE / "回测/.stock_business.json"
data = json.loads(F.read_text(encoding="utf-8"))

need = [c for c, v in data.items() if not v.get("products")]
print(f"缺产品维度 {len(need)} 只 → 用新浪补")

PAT = re.compile(r"主营业务.{0,80}?</td>\s*<td[^>]*>(.{0,300}?)</td>", re.S)


def fetch(code):
    u = ("https://vip.stock.finance.sina.com.cn/corp/go.php/vCI_CorpInfo/"
         f"stockid/{code}.phtml")
    try:
        req = urllib.request.Request(u, headers={"User-Agent": "Mozilla/5.0"})
        h = urllib.request.urlopen(req, timeout=15).read().decode("gbk", "ignore")
        m = PAT.search(h)
        if not m:
            return code, ""
        t = re.sub(r"<[^>]+>", "", m.group(1))
        return code, re.sub(r"\s+", "", t)[:150]
    except Exception:
        return code, ""


ok = 0
with ThreadPoolExecutor(max_workers=6) as ex:
    for code, main in ex.map(fetch, need):
        if main:
            data[code]["main"] = main
            ok += 1

F.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
print(f"补齐 {ok}/{len(need)} 只")
for c in ("600547", "600308"):
    v = data.get(c, {})
    print(f"  {c}: main={v.get('main', '(空)')[:40]} | products={v.get('products')}")
