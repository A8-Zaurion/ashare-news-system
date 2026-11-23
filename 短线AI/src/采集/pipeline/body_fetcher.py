"""
正文补全器 —— 把「content=title」的空壳消息补成真全文。

背景（2026-10-17 实测）：
  全项目 44 个抓取器都写成 `content=title[:2000]`，导致 78.5% 的消息
  内容是标题的复制。AI 说要"读全文"，实际读的就是标题。

做法：
  1. 拿 url 抓详情页（httpx，共享连接池）
  2. trafilatura 抽正文（成熟算法，比手写正则稳）
  3. 清洗：去导航条 / 免责声明 / 二维码引导 / 责任编辑
  4. **相关性校验**：标题的字有多少比例在正文里出现过。低于阈值说明抓错页（见过
     eeo 抓成影评、cls 抓成广告），直接丢弃，保留原标题，绝不污染。
  5. 失败不动原值 —— 宁可没有正文，也不要假正文。

用法：
    from src.采集.pipeline.body_fetcher import fetch_body, fill_missing
    text = await fetch_body(url, title)          # 单条
    stats = await fill_missing(limit=300)        # 批量补库
"""

from __future__ import annotations

import asyncio
import os
import re
import warnings
from typing import Iterable

import httpx

from src.工具.logging_config import get_logger

warnings.filterwarnings("ignore")

logger = get_logger(__name__)

_UA = {
    "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"),
    "Accept-Language": "zh-CN,zh;q=0.9",
}

MIN_BODY = 120          # 抽出来少于 120 字，认为没抓到正文
REL_MIN = 0.50          # 标题字的 50% 必须在正文里出现，否则判为抓错页
CONCURRENCY = 4         # 并发（对站点友好）
PER_SITE_GAP = 0.35     # 同站间隔秒数

# ── 清洗：这些片段出现在正文里就是导航/广告，整段丢掉 ──
_JUNK_PAT = re.compile(
    r"(移动版|网页版|返回首页|扫一扫|二维码|下载APP|下载客户端|关注公众号|"
    r"责任编辑|免责声明|风险提示|仅供参考|不构成投资建议|版权所有|"
    r"Copyright|All Rights Reserved|登录|注册|新浪财经|东方财富网)", re.I)

# 这些词出现后，后面的内容基本都是版权声明，直接截断
_CUT_PAT = re.compile(r"(责任编辑|免责声明|【免责声明】|版权声明|特别声明)")


def _clean(text: str) -> str:
    if not text:
        return ""
    text = _CUT_PAT.split(text)[0]
    # 按行切，去掉导航行（短、且含 junk 词）
    lines = []
    for ln in text.splitlines():
        ln = ln.strip()
        if not ln:
            continue
        cn = len(re.findall(r"[\u4e00-\u9fa5]", ln))
        if cn < 8:                       # 太短（导航条/按钮）
            continue
        if _JUNK_PAT.search(ln) and cn < 30:   # 短且含广告词
            continue
        lines.append(ln)
    return "\n".join(lines).strip()


_JIN10_H = {
    "x-app-id": "bVBF4FyRTn5NJF5n",
    "x-version": "1.0.0",
    "Referer": "https://www.jin10.com/",
}


def _strip_html(s: str) -> str:
    import html as _h
    s = re.sub(r"<br\s*/?>", "\n", s or "")
    s = re.sub(r"<[^>]+>", "", s)
    return _clean(_h.unescape(s))


async def _via_api(url: str, client: httpx.AsyncClient) -> str | None:
    """金十 / 华尔街见闻：HTML 是 JS 渲染，走它们自己的 JSON 接口（2026-10-17 实测可用）。"""
    m = re.search(r"jin10\.com/detail/(\d+)", url)
    if m:
        r = await client.get(
            f"https://flash-api.jin10.com/get_flash_detail?flash_id={m.group(1)}",
            headers=_JIN10_H)
        if r.status_code == 200:
            d = ((r.json() or {}).get("data") or {}).get("data") or {}
            return _strip_html(d.get("content") or "")
        return None
    m = re.search(r"wallstreetcn\.com/livenews/(\d+)", url)
    if m:
        r = await client.get(
            f"https://api-one.wallstcn.com/apiv1/content/lives/{m.group(1)}?client=pc")
        if r.status_code == 200:
            d = (r.json() or {}).get("data") or {}
            return _strip_html(d.get("content_text") or d.get("content") or "")
        return None
    return None


def _relevant(title: str, body: str) -> bool:
    """标题里的字，有多少在正文出现过 —— 防抓错页。"""
    t = set(re.findall(r"[\u4e00-\u9fa5]", title or ""))
    if not t:
        return True                      # 英文标题难判，放行
    b = set(re.findall(r"[\u4e00-\u9fa5]", body or ""))
    return len(t & b) / len(t) >= REL_MIN


async def fetch_body(url: str, title: str,
                     client: httpx.AsyncClient | None = None) -> str | None:
    """抓单条正文。成功返回正文，失败/抓错页返回 None。"""
    if not url or not url.startswith("http"):
        return None
    own = client is None
    if own:
        client = httpx.AsyncClient(headers=_UA, timeout=15,
                                   follow_redirects=True, verify=False)
    try:
        # ① 金十 / 华尔街见闻是 JS 渲染，HTML 抓不到 → 先走它们自己的 JSON 接口
        body = await _via_api(url, client)
        if body and len(body) >= 20:
            return body
        # ② 其余站点：HTML + trafilatura
        resp = await client.get(url)
        if resp.status_code != 200:
            return None
        import trafilatura
        raw = trafilatura.extract(
            resp.content, include_comments=False, include_tables=False,
            favor_recall=True,
        ) or ""
        body = _clean(raw)
        if len(body) < MIN_BODY:
            return None
        if not _relevant(title, body):
            logger.debug(f"[body] 抓错页丢弃: {url}")
            return None
        return body
    except Exception as e:
        logger.debug(f"[body] 抓取失败 {url}: {type(e).__name__}")
        return None
    finally:
        if own:
            await client.aclose()


async def fill_missing(limit: int = 200, days: int = 2,
                       only_empty: bool = True) -> dict:
    """批量补库：把 content==title 的消息补成真全文，直接 UPDATE 回 news_items。

    ⚠️ 会改库。默认只补"正文=标题"的行（不动已有真全文的）。
    """
    import sqlite3

    _DB = os.path.join(
        os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
        "存储", "ashare_news.db")
    con = sqlite3.connect(_DB)
    con.row_factory = sqlite3.Row
    where = "url != '' AND published_at >= datetime('now','localtime',?)"
    if only_empty:
        # 🔴 必须写进 SQL：先 LIMIT 再在 Python 里过滤，会让"已经补过的"占满名额，
        #    后面的消息永远轮不到（2026-10-17 自查发现的 bug，每轮都补同样 150 条）。
        where += (" AND (content IS NULL OR TRIM(content)='' "
                  "OR TRIM(content)=TRIM(title))")
    rows = con.execute(
        f"SELECT id,url,title,content FROM news_items WHERE {where} "
        f"ORDER BY published_at DESC LIMIT ?", (f"-{days} days", limit)).fetchall()

    todo = [r for r in rows if (r["url"] or "").startswith("http")]

    sem = asyncio.Semaphore(CONCURRENCY)
    done = {"total": len(todo), "ok": 0, "fail": 0, "chars": 0}
    lock = asyncio.Lock()

    async with httpx.AsyncClient(headers=_UA, timeout=15,
                                 follow_redirects=True, verify=False) as client:
        async def one(r):
            async with sem:
                body = await fetch_body(r["url"], r["title"], client)
                await asyncio.sleep(PER_SITE_GAP)
            if body:
                con.execute("UPDATE news_items SET content=? WHERE id=?",
                            (body[:8000], r["id"]))
                async with lock:
                    done["ok"] += 1
                    done["chars"] += len(body)
            else:
                async with lock:
                    done["fail"] += 1

        await asyncio.gather(*[one(r) for r in todo], return_exceptions=True)

    con.commit()
    avg = done["chars"] // done["ok"] if done["ok"] else 0
    logger.info(f"[body] 补全完成 {done['ok']}/{done['total']} 条，平均 {avg} 字")
    return done


if __name__ == "__main__":
    print(asyncio.run(fill_missing(limit=40)))
