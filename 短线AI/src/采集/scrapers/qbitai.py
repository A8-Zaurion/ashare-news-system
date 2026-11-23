"""
量子位（QBITAI）抓取器 — AI / 机器人 / 芯片垂直科技媒体。

v2.10.86 新增（左总 2026-10-19："南京世界AI大会开幕都不算利好吗？你要想办法去优化"）：
  · 背景：`2026物理AI与世界模型大会`（10.19 南京开幕）**全国性财经快讯一家没报**，
    只有地方媒体（新华江苏 / 南京市政府网）和**垂直科技媒体（量子位首页第一条）**报了。
    而"物理AI / 世界模型 / 具身智能 / 机器人"正是今年 A 股主线之一 → 这类源必须补。
  · 入口：首页 https://www.qbitai.com/ ，条目形如
      <a href="https://www.qbitai.com/2026/10/504266.html">标题</a>
    → **URL 自带日期** `/YYYY/MM/NNNNNN.html`（无时刻 → 当前时刻兜底）。
  · 正文：文章页 `<p>` 段落，实测单篇 2600+ 字，足够判读。
  · ⚠️ 每条要额外抓一次文章页（20 条 ≈ 21 次请求/轮）→ 轮询间隔设 1800s（30 分钟），
     科技媒体更新慢，不需要 10 分钟一轮。
"""

import re
from datetime import datetime
from typing import Any

from src.采集.scrapers.base import BaseScraper, NewsItem
from src.采集.scrapers._webutil import fetch_html, clean_text, make_dt, BEIJING_TZ
from src.工具.logging_config import get_logger

logger = get_logger(__name__)

_HOME = "https://www.qbitai.com/"
_ITEM_RE = re.compile(
    r'<a[^>]+href="(https://www\.qbitai\.com/\d{4}/\d{2}/\d+\.html)"[^>]*>\s*([^<]{6,120})\s*</a>',
    re.S)
_DATE_RE = re.compile(r'/(\d{4})/(\d{2})/\d+\.html')
_TIME_RE = re.compile(r'(\d{4}-\d{2}-\d{2})\s+(\d{2}):(\d{2})')
_P_RE = re.compile(r'<p[^>]*>(.*?)</p>', re.S)
_MAX_ITEMS = 25          # 首页首屏上限（防失控）
_BODY_CHARS = 2000       # 正文截断（判读只取前 600 字，留余量）


class QbitaiScraper(BaseScraper):
    """量子位 — AI/机器人/芯片垂直科技媒体。"""

    source_id = "qbitai"
    source_name = "量子位"
    poll_interval_trading = 0
    poll_interval_after_hours = 1800
    timeout = 20

    async def fetch(self) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        seen: set[str] = set()
        html = await fetch_html(_HOME, timeout=self.timeout)
        if not html:
            logger.warning("[qbitai] 首页获取失败")
            return items
        for m in _ITEM_RE.finditer(html):
            href, inner = m.group(1), m.group(2)
            title = clean_text(inner)
            if len(title) < 8 or href in seen:
                continue
            seen.add(href)
            items.append({"href": href, "title": title})
            if len(items) >= _MAX_ITEMS:
                break
        logger.info(f"[qbitai] 抓取完成: fetched={len(items)}")
        return items

    async def parse(self, raw: dict[str, Any]) -> NewsItem | None:
        try:
            title, href = raw["title"], raw["href"]

            # 一次抓文章页，同时拿「正文」和「发布时间」
            content = title
            published_at = None
            try:
                page = await fetch_html(href, timeout=self.timeout)
                if page:
                    ps = [clean_text(x) for x in _P_RE.findall(page)]
                    body = " ".join(p for p in ps if len(p) >= 15)
                    if len(body) >= 60:
                        content = body[:_BODY_CHARS]
                    # 文章页有精确时刻（实测 '2026-10-19 18:28'），比 URL 的只到月可靠得多
                    tm = _TIME_RE.search(page)
                    if tm:
                        try:
                            published_at = datetime.strptime(
                                f"{tm.group(1)} {tm.group(2)}:{tm.group(3)}", "%Y-%m-%d %H:%M"
                            ).replace(tzinfo=BEIJING_TZ)
                        except ValueError:
                            published_at = None
            except Exception as e:
                logger.debug(f"[qbitai] 文章页抓取失败（标题/当前时刻兜底）{href}: {e}")

            if published_at is None:
                now = datetime.now(BEIJING_TZ)
                m = _DATE_RE.search(href)
                if m:
                    published_at = make_dt(int(m.group(1)), int(m.group(2)), now.day)
                if published_at is None or published_at > now:
                    published_at = now

            return NewsItem(
                source_id=self.source_id,
                source_item_id=href,
                title=title[:200],
                content=content,
                url=href,
                published_at=published_at,
                tags=["qbitai"],
                importance=0,
                raw_json=raw,
            )
        except Exception as e:
            logger.error(f"[qbitai] parse failed: {e}")
            return None
