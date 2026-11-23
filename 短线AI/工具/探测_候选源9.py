# -*- coding: utf-8 -*-
"""候选消息源页面结构探测 · 第十一轮（纯抓取零 AI）。

覆盖"前十轮从未探过"的候选：
  ① 金融协会（银行间市场交易商协会/证券投资基金业协会）+ 财经媒体（投中网/中国财富网/中金在线/雪球）
  ② 能源化工（中国能源网/国际能源网/华夏能源网/中国化工报）
  ③ 农业（博亚和讯/中国粮油信息网）
  ④ 科技（量子位/机器之心/虎嗅/亿欧/快科技）
  ⑤ 医药健康（健康界/生物谷）
  ⑥ 纺织水泥（中国纺织经济信息网/全球纺织网/数字水泥网）
  ⑦ 国际中文（路透中文/日经中文网）

用法：python 工具/探测_候选源9.py [key ...]
产物：HTML 落盘 工具/_probe_out9/<key>.html；stdout 打印状态/长度/条目数。
"""
import asyncio
import os
import re
import sys

sys.path.insert(0, os.getcwd())

from src.工具.http_client import curl_get  # noqa: E402

OUT_DIR = os.path.join(os.path.dirname(__file__), "_probe_out9")

TARGETS = {
    # ① 金融协会 + 财经媒体
    "nafmii":      ("中国银行间市场交易商协会", "http://www.nafmii.org.cn/"),
    "amac":        ("中国证券投资基金业协会",   "https://www.amac.org.cn/"),
    "chinaventure":("投中网",          "https://www.chinaventure.com.cn/"),
    "xinhua08":    ("中国财富网",      "https://www.xinhua08.com/"),
    "cnfol":       ("中金在线",        "http://www.cnfol.com/"),
    "xueqiu":      ("雪球",            "https://xueqiu.com/"),
    # ② 能源化工
    "china5e":     ("中国能源网",      "https://www.china5e.com/"),
    "inen":        ("国际能源网",      "https://www.in-en.com/"),
    "hxny":        ("华夏能源网",      "https://www.hxny.com/"),
    "ccin":        ("中国化工报",      "http://www.ccin.com.cn/"),
    # ③ 农业
    "boyar":       ("博亚和讯",        "https://www.boyar.cn/"),
    "chinagrain":  ("中国粮油信息网",  "http://www.chinagrain.cn/"),
    # ④ 科技
    "qbitai":      ("量子位",          "https://www.qbitai.com/"),
    "jiqizhixin":  ("机器之心",        "https://www.jiqizhixin.com/"),
    "huxiu":       ("虎嗅",            "https://www.huxiu.com/"),
    "iyiou":       ("亿欧",            "https://www.iyiou.com/"),
    "mydrivers":   ("快科技",          "https://news.mydrivers.com/"),
    # ⑤ 医药健康
    "cnhealthcare":("健康界",          "https://www.cn-healthcare.com/"),
    "bioon":       ("生物谷",          "https://www.bioon.com/"),
    # ⑥ 纺织水泥
    "ctei":        ("中国纺织经济信息网", "http://www.ctei.cn/"),
    "tnc":         ("全球纺织网",      "https://www.tnc.com.cn/"),
    "dcement":     ("数字水泥网",      "https://www.dcement.com/"),
    # ⑦ 国际中文
    "reuterscn":   ("路透中文",        "https://cn.reuters.com/"),
    "nikkei":      ("日经中文网",      "https://cn.nikkei.com/"),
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
    for href, title in rows[:5]:
        d = _DATE_RE.search(href)
        t = _TIME_RE.search(href)
        marker = []
        if d:
            marker.append(f"URL日期={d.group(0)}")
        if t:
            marker.append(f"URL时间={t.group(1)}")
        print(f"    · {title[:40]:<42} {href[:52]}  {' '.join(marker)}")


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
