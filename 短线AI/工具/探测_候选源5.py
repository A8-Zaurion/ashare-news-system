# -*- coding: utf-8 -*-
"""候选消息源页面结构探测 · 第六轮（纯抓取零 AI）。

覆盖本轮候选（第四轮未接的部委/交易所/协会 + 全新媒体/行业垂直源）：
  ① 财经媒体（SPA 多、需找 JSON 接口）
  ② 行业垂直（涨价/供需第一落点，对标 SMM）
  ③ 行业协会 / 官方机构
  ④ 部委延伸（交通/住建/生态环境/药监/外汇/文旅/自然资源）
  ⑤ 交易所（上期所/北交所/中金所/港交所）

用法：
    python 工具/探测_候选源5.py            # 全部
    python 工具/探测_候选源5.py jiemian    # 指定 key
产物：HTML 落盘 工具/_probe_out5/<key>.html；stdout 打印状态/长度/条目数。
"""
import asyncio
import os
import re
import sys

sys.path.insert(0, os.getcwd())

from src.工具.http_client import curl_get  # noqa: E402

OUT_DIR = os.path.join(os.path.dirname(__file__), "_probe_out5")

TARGETS = {
    # ── ① 财经媒体 ──
    "jiemian":   ("界面新闻·财经",   "https://www.jiemian.com/lists/6.html"),
    "thepaper":  ("澎湃·财经",       "https://www.thepaper.cn/channel_25950"),
    "gelonghui": ("格隆汇",          "https://www.gelonghui.com/news/"),
    "yicai":     ("第一财经",        "https://www.yicai.com/news/"),
    "hexun":     ("和讯网",          "https://news.hexun.com/"),
    "jrj":       ("金融界",          "https://finance.jrj.com.cn/"),
    "caixin":    ("财新网",          "https://www.caixin.com/"),
    # ── ② 行业垂直（涨价题材第一落点）──
    "steelhome": ("钢之家",          "https://www.steelhome.cn/"),
    "lgmi":      ("兰格钢铁网",      "https://www.lgmi.com/"),
    "ccement":   ("中国水泥网",      "https://www.ccement.com/"),
    "gglb":      ("高工锂电",        "https://www.gg-lb.com/"),
    "baiinfo":   ("百川盈孚",        "https://www.baiinfo.com/"),
    "jinlian":   ("金联创",          "https://www.315i.com/"),
    "sxcoal":    ("中国煤炭资源网",  "https://www.sxcoal.com/"),
    "gasgoo":    ("盖世汽车",        "https://auto.gasgoo.com/news/"),
    # ── ③ 行业协会 / 官方机构 ──
    "chinapv":   ("中国光伏行业协会", "http://www.chinapv.org.cn/"),
    "csia":      ("中国半导体行业协会", "http://www.csia.net.cn/"),
    "caict":     ("中国信通院",       "http://www.caict.ac.cn/"),
    "cec":       ("中电联",          "https://www.cec.org.cn/"),
    # ── ④ 部委延伸 ──
    "mot":       ("交通运输部",       "https://www.mot.gov.cn/"),
    "mohurd":    ("住建部",          "https://www.mohurd.gov.cn/"),
    "mee":       ("生态环境部",       "https://www.mee.gov.cn/"),
    "nmpa":      ("国家药监局",       "https://www.nmpa.gov.cn/"),
    "safe":      ("国家外汇管理局",   "https://www.safe.gov.cn/"),
    "mct":       ("文化和旅游部",     "https://www.mct.gov.cn/"),
    "mnr":       ("自然资源部",       "https://www.mnr.gov.cn/"),
    # ── ⑤ 交易所 ──
    "shfe":      ("上海期货交易所",   "https://www.shfe.com.cn/"),
    "bse":       ("北京证券交易所",   "https://www.bse.cn/"),
    "cffex":     ("中国金融期货交易所", "http://www.cffex.com.cn/"),
    "hkex":      ("香港交易所",       "https://www.hkex.com.hk/"),
}

_A_RE = re.compile(r'<a\s[^>]*href="([^"]+)"[^>]*>(.*?)</a>', re.S | re.I)
_DATE_RE = re.compile(r'(20\d{2})[-/年.](\d{1,2})[-/月.](\d{1,2})')
_TIME_RE = re.compile(r'(\d{1,2}:\d{2})')


def _strip(frag: str) -> str:
    return re.sub(r'\s+', ' ', re.sub(r'<[^>]+>', '', frag or '')).strip()


async def probe(key: str, name: str, url: str) -> None:
    try:
        status, html = await curl_get(url, timeout=20, referer=url)
    except Exception as e:
        print(f"\n[{key}] {name}  ❌ {type(e).__name__}: {e}")
        return
    print(f"\n{'='*70}\n[{key}] {name}  {url}\n状态={status}  长度={len(html) if html else 0}")
    if status != 200 or not html:
        print("  ❌ 取页失败")
        return
    os.makedirs(OUT_DIR, exist_ok=True)
    with open(os.path.join(OUT_DIR, f"{key}.html"), "w", encoding="utf-8") as f:
        f.write(html)

    cjk = sum(1 for c in html[:3000] if '\u4e00' <= c <= '\u9fff')
    js = '有' if re.search(r'__NEXT_DATA__|window\.__INITIAL|ng-\w|\{\{\w+\.|jpaas|\$\.ajax|__NUXT__', html) else '无'
    redir = re.search(r'window\.location(?:\.href|\.replace\()\s*=?\s*[\'"]([^\'"]+)', html)
    print(f"  前3000字符中文字数={cjk}  含JS/接口线索={js}" + (f"  →JS跳转={redir.group(1)[:50]}" if redir else ""))

    rows = []
    for m in _A_RE.finditer(html):
        href, raw = m.group(1), m.group(2)
        title = _strip(raw)
        if len(title) < 8:
            continue
        rows.append((href, title))
    print(f"  <a> 候选条目数={len(rows)}")
    for href, title in rows[:8]:
        d = _DATE_RE.search(href)
        t = _TIME_RE.search(href)
        marker = []
        if d:
            marker.append(f"URL日期={d.group(0)}")
        if t:
            marker.append(f"URL时间={t.group(1)}")
        print(f"    · {title[:44]:<46} {href[:56]}  {' '.join(marker)}")


async def main():
    keys = sys.argv[1:] or list(TARGETS.keys())
    for k in keys:
        if k not in TARGETS:
            print(f"未知 key: {k}")
            continue
        name, url = TARGETS[k]
        await probe(k, name, url)


if __name__ == "__main__":
    asyncio.run(main())
