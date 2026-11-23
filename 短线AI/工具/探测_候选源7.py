# -*- coding: utf-8 -*-
"""候选消息源页面结构探测 · 第九轮（纯抓取零 AI）。

覆盖"前八轮从未探过"的候选：
  ① 财经媒体（中新网财经/中国经济网/经济参考报/基金报/券商中国/时代周报/华夏时报/中国经营报/财经网/投资界/钛媒体）
  ② 行业垂直（光伏/电池/储能/医药经济报/通信世界/电力报/能源报）
  ③ 官方（应急管理部/知识产权局/铁路局/邮政局/气象局）
  ④ 行业协会（有色金属工业协会/石油和化学工业联合会）

用法：
    python 工具/探测_候选源7.py            # 全部
    python 工具/探测_候选源7.py chinanews  # 指定 key
产物：HTML 落盘 工具/_probe_out7/<key>.html；stdout 打印状态/长度/条目数。
"""
import asyncio
import os
import re
import sys

sys.path.insert(0, os.getcwd())

from src.工具.http_client import curl_get  # noqa: E402

OUT_DIR = os.path.join(os.path.dirname(__file__), "_probe_out7")

TARGETS = {
    # ── ① 财经媒体（未试）──
    "chinanews":  ("中国新闻网·财经", "https://www.chinanews.com.cn/cj/"),
    "ce":         ("中国经济网",       "http://www.ce.cn/"),
    "jjckb":      ("经济参考报",       "http://jjckb.xinhuanet.com/"),
    "chinafund":  ("中国基金报",       "http://www.chinafund.com.cn/"),
    "quanshangcn":("券商中国",         "https://www.quanshangcn.com/"),
    "timeweekly": ("时代周报",         "https://www.time-weekly.com/"),
    "chinatimes": ("华夏时报",         "https://www.chinatimes.net.cn/"),
    "cb":         ("中国经营报",       "http://www.cb.com.cn/"),
    "caijing":    ("财经网",           "https://www.caijing.com.cn/"),
    "pedaily":    ("投资界",           "https://www.pedaily.cn/"),
    "tmtpost":    ("钛媒体",           "https://www.tmtpost.com/"),
    # ── ② 行业垂直（未试）──
    "solarbe":    ("索比光伏网",       "https://www.solarbe.com/"),
    "cbea":       ("电池中国网",       "https://www.cbea.com/"),
    "escn":       ("储能网",           "https://www.escn.com.cn/"),
    "yiyaojj":    ("医药经济报",       "https://www.yiyaojingjibao.com/"),
    "cww":        ("通信世界",         "https://www.cww.net.cn/"),
    "cpnn":       ("中国电力报",       "http://www.cpnn.com.cn/"),
    "cnenergynews":("中国能源报",      "https://www.cnenergynews.cn/"),
    # ── ③ 官方（未试）──
    "mem":        ("应急管理部",       "https://www.mem.gov.cn/"),
    "cnipa":      ("国家知识产权局",   "https://www.cnipa.gov.cn/"),
    "nra":        ("国家铁路局",       "https://www.nra.gov.cn/"),
    "spb":        ("国家邮政局",       "https://www.spb.gov.cn/"),
    "cma":        ("中国气象局",       "https://www.cma.gov.cn/"),
    # ── ④ 行业协会（未试）──
    "chinania":   ("中国有色金属工业协会", "https://www.chinania.org.cn/"),
    "cpcif":      ("中国石油和化学工业联合会", "http://www.cpcif.org.cn/"),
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
