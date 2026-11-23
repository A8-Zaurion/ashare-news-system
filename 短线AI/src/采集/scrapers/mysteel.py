"""
我的钢铁网（Mysteel）抓取器 — 钢铁 + 宏观资讯。

v2.10.45 新增（左总 2026-10-14："还有没有可以加进来的消息源"）：
  · **钢铁/基建/地产链的行业垂直第一落点**——实测首页含
    "Mysteel晚餐：9月中国出口钢材1049.2万吨""中国9月CPI同比上涨0.9%"
    "萍乡旭阳年产180万吨焦化项目投产"等硬料，商用快讯平台转载慢半拍。
  · 入口 https://news.mysteel.com/ ，条目形如
      <a href="https://news.mysteel.com/a/26101417/000AE65…html" title="标题">
    → URL 段 `261014`(YYMMDD) + `17`(HH) **自带日期 + 小时**，无需进详情页。
  · ⚠️ 只抓首屏（不做深翻页）：一轮一次请求，最不容易触发风控。
"""

import re
from typing import Any

from src.采集.scrapers.base import BaseScraper, NewsItem
from src.采集.scrapers._webutil import fetch_html, clean_text, make_dt
from src.工具.logging_config import get_logger

logger = get_logger(__name__)

_HOME = "https://news.mysteel.com/"
_ITEM_RE = re.compile(
    r'<a href="(https://news\.mysteel\.com/a/(\d{6})(\d{2})/[0-9A-F]+\.html)"[^>]*title="([^"]+)"')


class MysteelScraper(BaseScraper):
    """我的钢铁网资讯首页。"""

    source_id = "mysteel"
    source_name = "我的钢铁网"
    poll_interval_trading = 0        # 盘中不抓（与其他源一致）
    poll_interval_after_hours = 600  # 钢铁资讯更新较勤
    timeout = 20

    async def fetch(self) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        seen: set[str] = set()
        html = await fetch_html(_HOME, timeout=self.timeout)
        if not html:
            logger.warning("[mysteel] 首页获取失败")
            return items
        for m in _ITEM_RE.finditer(html):
            url, ymd, hh, title = m.group(1), m.group(2), m.group(3), clean_text(m.group(4))
            if len(title) < 6 or url in seen:
                continue
            seen.add(url)
            items.append({"url": url, "ymd": ymd, "hh": hh, "title": title})
        logger.info(f"[mysteel] 抓取完成: fetched={len(items)}")
        return items

    def parse(self, raw: dict[str, Any]) -> NewsItem | None:
        try:
            ymd, hh = raw["ymd"], raw["hh"]
            y, mo, d = 2000 + int(ymd[:2]), int(ymd[2:4]), int(ymd[4:6])
            dt = make_dt(y, mo, d, int(hh), 0)
            return NewsItem(
                source_id=self.source_id,
                source_item_id=raw["url"],
                title=raw["title"][:200],
                content=raw["title"][:2000],
                url=raw["url"],
                published_at=dt,
                tags=["mysteel"],
                importance=0,          # 交给 enricher 统一评分
                raw_json=raw,
            )
        except Exception as e:
            logger.error(f"[mysteel] parse failed: {e}")
            return None
