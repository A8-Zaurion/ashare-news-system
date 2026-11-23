# -*- coding: utf-8 -*-
"""候选消息源页面结构探测 · 第四轮（v2.10.44 评估用，纯抓取零 AI）。

覆盖三类"盲区"候选：
  ① 部委延伸（一行一局一会之外的、与 A 股题材强相关的部委）
  ② 行业/大宗价格源（涨价题材的第一落点）
  ③ 地方官媒（左总最初的原痛点："地方性消息根本不报道"）

用法：
    python 工具/探测_候选源3.py            # 全部
    python 工具/探测_候选源3.py nhsa cpca  # 指定 key

产物：HTML 落盘 工具/_probe_out3/<key>.html；stdout 打印状态/长度/条目数。
"""
import asyncio
import os
import re
import sys

sys.path.insert(0, os.getcwd())

from src.工具.http_client import curl_get  # noqa: E402

OUT_DIR = os.path.join(os.path.dirname(__file__), "_probe_out3")

TARGETS = {
    # ── ① 部委延伸（A 股题材强相关）──
    "nhsa":    ("国家医保局",      "http://www.nhsa.gov.cn/"),
    "nda":     ("国家数据局",      "https://www.nda.gov.cn/"),
    "sasac":   ("国资委",          "http://www.sasac.gov.cn/"),
    "samr":    ("市场监管总局",    "https://www.samr.gov.cn/"),
    "customs": ("海关总署",        "http://www.customs.gov.cn/"),
    "moa":     ("农业农村部",      "http://www.moa.gov.cn/"),
    # ── ② 行业/大宗价格（涨价题材源头）──
    "cpca":    ("乘联会",          "http://www.cpcaauto.com/"),
    "100ppi":  ("生意社",          "https://www.100ppi.com/"),
    "smm":     ("上海有色网SMM",    "https://news.smm.cn/"),
    "pv":      ("中国光伏行业协会", "http://www.chinapv.org.cn/"),
    # ── ③ 地方官媒（产业大省/市）──
    "thepaper":("澎湃新闻·财经",    "https://www.thepaper.cn/"),
    "nfnews":  ("南方+",           "https://www.nfnews.com/"),
    "dsb":     ("大众日报",        "https://dzrb.dzng.com/"),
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
    js = '有' if re.search(r'__NEXT_DATA__|window\.__INITIAL|ng-\w|\{\{\w+\.|jpaas|\$\.ajax|\.json', html) else '无'
    print(f"  前3000字符中文字数={cjk}  含JS/接口线索={js}")

    rows = []
    for m in _A_RE.finditer(html):
        href, raw = m.group(1), m.group(2)
        title = _strip(raw)
        if len(title) < 8:
            continue
        rows.append((href, title))
    print(f"  <a> 候选条目数={len(rows)}")
    for href, title in rows[:10]:
        d = _DATE_RE.search(href)
        t = _TIME_RE.search(href)
        marker = []
        if d:
            marker.append(f"URL日期={d.group(0)}")
        if t:
            marker.append(f"URL时间={t.group(1)}")
        print(f"    · {title[:46]:<48} {href[:60]}  {' '.join(marker)}")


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
