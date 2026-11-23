# -*- coding: utf-8 -*-
"""候选消息源页面结构探测（v2.10.41 第二轮加源专用，纯抓取零 AI）。

目的：加源前先看清每个候选源的列表页结构（条目正则 / 时间戳所在位置 / 编码），
      避免"照着猜正则 → 抓 0 条还静默"。

用法：
    python 工具/探测_候选源.py            # 探测全部
    python 工具/探测_候选源.py csrc pbc   # 只探测指定 key

产物：HTML 落盘到 工具/_probe_out/<key>.html（供人工 Read 看结构），
      stdout 打印状态码 / 长度 / 通用正则提取的候选条目（前 10 条）。
"""
import asyncio
import os
import re
import sys

sys.path.insert(0, os.getcwd())

from src.工具.http_client import curl_get  # noqa: E402

OUT_DIR = os.path.join(os.path.dirname(__file__), "_probe_out")

# key -> (显示名, 入口 URL)
TARGETS = {
    # ── 官方部委（权威原发源，最高优先级）──
    "pbc":      ("央行",       "http://www.pbc.gov.cn/goutongjiaoliu/113456/113469/index.html"),
    "csrc":     ("证监会",     "http://www.csrc.gov.cn/csrc/c100028/common_list.shtml"),
    "ndrc":     ("发改委",     "https://www.ndrc.gov.cn/xwdt/xwfb/"),
    "mofcom":   ("商务部",     "http://www.mofcom.gov.cn/xwfb/"),
    "sse":      ("上交所",     "http://www.sse.com.cn/aboutus/mediacenter/hotandd/"),
    # ── 财经媒体（独家率高）──
    "cnstock":  ("上海证券报", "https://www.cnstock.com/"),
    "j21":      ("21财经",     "https://www.21jingji.com/"),
    "yicai":    ("第一财经",   "https://www.yicai.com/"),
    "cctvfin":  ("央视财经",   "https://jingji.cctv.com/"),
}

# 通用：抓 <a href> + 文本 + 附近的日期/时间
_A_RE = re.compile(r'<a\s[^>]*href="([^"]+)"[^>]*>(.*?)</a>', re.S | re.I)
_DATE_RE = re.compile(r'(20\d{2})[-/年.](\d{1,2})[-/月.](\d{1,2})')
_TIME_RE = re.compile(r'(\d{1,2}:\d{2})')


def _strip(frag: str) -> str:
    return re.sub(r'\s+', ' ', re.sub(r'<[^>]+>', '', frag or '')).strip()


async def probe(key: str, name: str, url: str) -> None:
    status, html = await curl_get(url, timeout=20, referer=url)
    print(f"\n{'='*70}\n[{key}] {name}  {url}\n状态={status}  长度={len(html) if html else 0}")
    if status != 200 or not html:
        print("  ❌ 取页失败")
        return
    os.makedirs(OUT_DIR, exist_ok=True)
    with open(os.path.join(OUT_DIR, f"{key}.html"), "w", encoding="utf-8") as f:
        f.write(html)

    # 编码体检：是否有中文乱码迹象
    cjk = sum(1 for c in html[:3000] if '\u4e00' <= c <= '\u9fff')
    print(f"  前3000字符中文字数={cjk}")

    rows = []
    for m in _A_RE.finditer(html):
        href, raw = m.group(1), m.group(2)
        title = _strip(raw)
        if len(title) < 8:
            continue
        rows.append((href, title))
    print(f"  <a> 候选条目数={len(rows)}")

    # 打印前 12 条，附带 href 里能提取的日期/时间线索
    for href, title in rows[:12]:
        d = _DATE_RE.search(href)
        t = _TIME_RE.search(href)
        marker = []
        if d:
            marker.append(f"URL日期={d.group(0)}")
        if t:
            marker.append(f"URL时间={t.group(1)}")
        print(f"    · {title[:50]:<52} {href[:70]}  {' '.join(marker)}")


async def main():
    keys = sys.argv[1:] or list(TARGETS.keys())
    for k in keys:
        if k not in TARGETS:
            print(f"未知 key: {k}")
            continue
        name, url = TARGETS[k]
        try:
            await probe(k, name, url)
        except Exception as e:
            print(f"[{k}] ❌ {type(e).__name__}: {e}")


if __name__ == "__main__":
    asyncio.run(main())
