# -*- coding: utf-8 -*-
"""候选消息源页面结构探测 · 第五轮（纯抓取零 AI）。

覆盖三类新盲区候选：
  ① 行业垂直/大宗价格源（像 SMM 那样的"涨价第一落点"）
  ② 行业协会（月度产销/价格数据，机构必炒）
  ③ 部委延伸 + 期货交易所 + 媒体再试

用法：
    python 工具/探测_候选源4.py            # 全部
    python 工具/探测_候选源4.py mysteel    # 指定 key
产物：HTML 落盘 工具/_probe_out4/<key>.html；stdout 打印状态/长度/条目数。
"""
import asyncio
import os
import re
import sys

sys.path.insert(0, os.getcwd())

from src.工具.http_client import curl_get  # noqa: E402

OUT_DIR = os.path.join(os.path.dirname(__file__), "_probe_out4")

TARGETS = {
    # ── ① 行业垂直 / 大宗价格（涨价题材第一落点）──
    "mysteel":  ("我的钢铁网",      "https://www.mysteel.com/"),
    "sci99":    ("卓创资讯",        "https://www.sci99.com/"),
    "oilchem":  ("隆众资讯",        "https://www.oilchem.net/"),
    "bjx":      ("北极星电力网",    "https://news.bjx.com.cn/"),
    "cctd":     ("中国煤炭市场网",   "https://www.cctd.com.cn/"),
    "jiwei":    ("集微网（半导体）", "https://www.laoyaoba.com/"),
    "100ppi":   ("生意社·资讯",      "https://www.100ppi.com/news/"),
    # ── ② 行业协会（月度数据）──
    "caam":     ("中汽协",          "http://www.caam.org.cn/"),
    "cpca":     ("乘联会",          "http://www.cpcaauto.com/news.php?types=csjd"),
    "cec":      ("中电联",          "https://www.cec.org.cn/"),
    "caict":    ("中国信通院",       "http://www.caict.ac.cn/"),
    # ── ③ 部委延伸 ──
    "mot":      ("交通运输部",       "https://www.mot.gov.cn/"),
    "mohurd":   ("住建部",          "https://www.mohurd.gov.cn/"),
    "mnr":      ("自然资源部",       "https://www.mnr.gov.cn/"),
    "mee":      ("生态环境部",       "https://www.mee.gov.cn/"),
    "nmpa":     ("国家药监局",       "https://www.nmpa.gov.cn/"),
    "safe":     ("外汇局",          "https://www.safe.gov.cn/"),
    "most":     ("科技部",          "https://www.most.gov.cn/"),
    "mct":      ("文旅部",          "https://www.mct.gov.cn/"),
    # ── ④ 期货交易所 + 深交所 ──
    "shfe":     ("上期所",          "https://www.shfe.com.cn/"),
    "dce":      ("大商所",          "http://www.dce.com.cn/"),
    "czce":     ("郑商所",          "http://www.czce.com.cn/"),
    "szse":     ("深交所",          "https://www.szse.cn/"),
    # ── ⑤ 媒体再试 ──
    "people":   ("人民网·财经",      "http://finance.people.com.cn/"),
    "ce":       ("中国经济网",       "http://www.ce.cn/"),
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
