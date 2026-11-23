# -*- coding: utf-8 -*-
"""候选消息源页面结构探测 · 第八轮（纯抓取零 AI）。

覆盖"前七轮从未探过"的候选：
  ① 快讯/财经媒体（智通/蓝鲸/经观/证券之星/期货日报/一财）
  ② 行业垂直（煤/有色/医药/通信/能源）
  ③ 部委/官方（民航/粮储/水利/数据局）
  ④ 交易所/协会（广期所/证券业协会/上市公司协会/钢铁协会）

用法：
    python 工具/探测_候选源6.py            # 全部
    python 工具/探测_候选源6.py zhitong    # 指定 key
产物：HTML 落盘 工具/_probe_out6/<key>.html；stdout 打印状态/长度/条目数。
"""
import asyncio
import os
import re
import sys

sys.path.insert(0, os.getcwd())

from src.工具.http_client import curl_get  # noqa: E402

OUT_DIR = os.path.join(os.path.dirname(__file__), "_probe_out6")

TARGETS = {
    # ── ① 快讯 / 财经媒体（未试）──
    "zhitong":   ("智通财经·7x24",   "https://www.zhitongcaijing.com/immediately.html"),
    "lanjinger": ("蓝鲸财经",         "https://www.lanjinger.com/"),
    "eeo":       ("经济观察网",       "https://www.eeo.com.cn/"),
    "stockstar": ("证券之星",         "https://finance.stockstar.com/"),
    "qhrb":      ("期货日报",         "https://www.qhrb.com.cn/"),
    "yicai_news":("第一财经·要闻",    "https://www.yicai.com/news/"),
    # ── ② 行业垂直（未试）──
    "cctd":      ("中国煤炭市场网",   "https://www.cctd.com.cn/"),
    "ccmn":      ("长江有色金属网",   "https://www.ccmn.cn/"),
    "menet":     ("米内网·医药",      "https://www.menet.com.cn/"),
    "c114":      ("C114通信网",       "https://www.c114.com.cn/news/"),
    "cnenergy":  ("中国能源报",       "http://paper.people.com.cn/zgnyb/"),
    # ── ③ 部委 / 官方（未试）──
    "caac":      ("中国民航局",       "http://www.caac.gov.cn/"),
    "lswz":      ("国家粮食和物资储备局", "https://www.lswz.gov.cn/"),
    "mwr":       ("水利部",           "http://www.mwr.gov.cn/"),
    "nda":       ("国家数据局",       "https://www.nda.gov.cn/"),
    # ── ④ 交易所 / 协会（未试）──
    "gfex":      ("广州期货交易所",   "http://www.gfex.com.cn/"),
    "sac":       ("中国证券业协会",   "https://www.sac.net.cn/"),
    "capco":     ("中国上市公司协会", "https://www.capco.org.cn/"),
    "cnsteel":   ("中国钢铁工业协会", "http://www.chinaisa.org.cn/"),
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
    js = '有' if re.search(r'__NEXT_DATA__|window\.__INITIAL|ng-\w|\{\{\w+\.|jpaas|\$\.ajax|__NUXT__|data\[i\]', html) else '无'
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
