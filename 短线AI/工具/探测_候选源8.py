# -*- coding: utf-8 -*-
"""候选消息源页面结构探测 · 第十轮（纯抓取零 AI）。

覆盖"前九轮从未探过"的候选：
  ① 财经媒体（中新经纬/观察者网/北京商报/新京报财经）
  ② 科技电子（智东西/中国电子报/电子工程世界/通信产业网/飞象网）
  ③ 医药农业化工（药智网/动脉网/中国医药报/饲料行业信息网/猪e网/中国棉花网/中国化工信息网）
  ④ 官方（教育部/人社部/国家中医药管理局/国家林草局）
  ⑤ 协会（中国期货业协会/中国风能协会/中国机械工业联合会）

用法：
    python 工具/探测_候选源8.py            # 全部
    python 工具/探测_候选源8.py jwview     # 指定 key
产物：HTML 落盘 工具/_probe_out8/<key>.html；stdout 打印状态/长度/条目数。
"""
import asyncio
import os
import re
import sys

sys.path.insert(0, os.getcwd())

from src.工具.http_client import curl_get  # noqa: E402

OUT_DIR = os.path.join(os.path.dirname(__file__), "_probe_out8")

TARGETS = {
    # ── ① 财经媒体（未试）──
    "jwview":     ("中新经纬",          "https://www.jwview.com/"),
    "guancha":    ("观察者网",          "https://www.guancha.cn/"),
    "bjbusiness": ("北京商报",          "https://www.bbtnews.com.cn/"),
    "bjnews":     ("新京报",            "https://www.bjnews.com.cn/"),
    # ── ② 科技电子（未试）──
    "zhidx":      ("智东西",            "https://www.zhidx.com/"),
    "cena":       ("中国电子报",        "http://www.cena.com.cn/"),
    "ccidcom":    ("通信产业网",        "http://www.ccidcom.com/"),
    "cctime":     ("飞象网",            "http://www.cctime.com/"),
    # ── ③ 医药农业化工（未试）──
    "yaozh":      ("药智网",            "https://news.yaozh.com/"),
    "vbdata":     ("动脉网",            "https://www.vbdata.cn/"),
    "cnpharm":    ("中国医药报",        "https://www.cnpharm.com/"),
    "feedtrade":  ("中国饲料行业信息网", "https://www.feedtrade.com.cn/"),
    "zhue":       ("猪e网",             "https://www.zhue.com.cn/"),
    "cotton":     ("中国棉花网",        "https://www.cncotton.com/"),
    "cheminfo":   ("中国化工信息网",    "http://www.cheminfo.gov.cn/"),
    # ── ④ 官方（未试）──
    "moe":        ("教育部",            "http://www.moe.gov.cn/"),
    "mohrss":     ("人社部",            "http://www.mohrss.gov.cn/"),
    "natcm":      ("国家中医药管理局",  "http://www.natcm.gov.cn/"),
    "forestry":   ("国家林草局",        "https://www.forestry.gov.cn/"),
    # ── ⑤ 协会（未试）──
    "cfachina":   ("中国期货业协会",    "http://www.cfachina.org/"),
    "cwea":       ("中国风能协会",      "http://www.cwea.org.cn/"),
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
    print(f"  前3000字符中文字数={cjk}  含JS/接口线索={js}")

    rows = []
    for m in _A_RE.finditer(html):
        href, raw = m.group(1), m.group(2)
        title = _strip(raw)
        if len(title) < 8:
            continue
        rows.append((href, title))
    print(f"  <a> 候选条目数={len(rows)}")
    for href, title in rows[:6]:
        d = _DATE_RE.search(href)
        t = _TIME_RE.search(href)
        marker = []
        if d:
            marker.append(f"URL日期={d.group(0)}")
        if t:
            marker.append(f"URL时间={t.group(1)}")
        print(f"    · {title[:42]:<44} {href[:54]}  {' '.join(marker)}")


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
