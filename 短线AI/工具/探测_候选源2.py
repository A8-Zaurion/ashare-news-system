# -*- coding: utf-8 -*-
"""候选消息源页面结构探测 · 第三轮（v2.10.42 加源专用，纯抓取零 AI）。

目的：加源前先看清候选源列表页结构（条目正则 / 时间戳位置 / 是否 JS 渲染 / 是否 WAF），
      避免"照猜正则 → 抓 0 条还静默"。

用法：
    python 工具/探测_候选源2.py                 # 探测全部
    python 工具/探测_候选源2.py stcn gov        # 只探测指定 key

产物：HTML 落盘 工具/_probe_out2/<key>.html；stdout 打印状态 / 长度 / 中文字数 / <a>条目数。
"""
import asyncio
import os
import re
import sys

sys.path.insert(0, os.getcwd())

from src.工具.http_client import curl_get  # noqa: E402

OUT_DIR = os.path.join(os.path.dirname(__file__), "_probe_out2")

# key -> (显示名, 入口 URL)
TARGETS = {
    # ── 待补的官方原发（题材最源头）──
    "gov":      ("中国政府网·最新政策", "https://www.gov.cn/zhengce/zuixin/"),
    "miit":     ("工信部·工信动态",     "https://www.miit.gov.cn/xwdt/gxdt/index.html"),
    "mof":      ("财政部·财政新闻",     "https://www.mof.gov.cn/zhengwuxinxi/caizhengxinwen/"),
    "nea":      ("国家能源局·要闻",     "https://www.nea.gov.cn/xwzx/index.htm"),
    "szse":     ("深交所·本所要闻",     "https://www.szse.cn/aboutus/trends/news/index.html"),
    # ── 三大证券报收尾 ──
    "stcn":     ("证券时报",           "https://www.stcn.com/"),
    # ── 权威财经媒体 ──
    "ce":       ("经济日报·中国经济网", "http://www.ce.cn/"),
    "cctvfin":  ("央视财经",           "https://jingji.cctv.com/"),
    "nbd":      ("每日经济新闻",       "https://www.nbd.com.cn/"),
    "caixin":   ("财新网",             "https://www.caixin.com/"),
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
    js_hint = '有' if re.search(r'__NEXT_DATA__|window\.__INITIAL|<script[^>]+src=', html) else '无'
    print(f"  前3000字符中文字数={cjk}  含JS线索={js_hint}")

    rows = []
    for m in _A_RE.finditer(html):
        href, raw = m.group(1), m.group(2)
        title = _strip(raw)
        if len(title) < 8:
            continue
        rows.append((href, title))
    print(f"  <a> 候选条目数={len(rows)}")
    for href, title in rows[:12]:
        d = _DATE_RE.search(href)
        t = _TIME_RE.search(href)
        marker = []
        if d:
            marker.append(f"URL日期={d.group(0)}")
        if t:
            marker.append(f"URL时间={t.group(1)}")
        print(f"    · {title[:48]:<50} {href[:64]}  {' '.join(marker)}")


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
