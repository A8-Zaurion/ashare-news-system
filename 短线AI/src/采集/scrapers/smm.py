"""
上海有色网（SMM）抓取器 — 有色金属 / 新能源材料的行情快讯第一落点。

v2.10.44 新增（左总 2026-10-14 追问"还有没有值得加的源"）：
  · **A 股"涨价/供需"题材的最源头**：铜/铝/锂/钴/镍/稀土/碳酸锂/多晶硅 的现货价格、
    日评、供需变化（如"碳酸锂十连跌""欧洲铜冶炼厂溢价上调至创纪录每吨 347 美元"），
    媒体转载普遍慢半拍；对应 A 股有色、锂电、稀土、光伏产业链板块。
  · 入口：`https://news.smm.cn/`（Next.js SSR，HTML 内嵌 `__NEXT_DATA__` JSON）。
      解析 `props.pageProps`：
        · `newsList.data.listList`（~60 条主新闻）
        · `liveList.data.listList`（~4 条快讯）
      字段：`title` / `pubDate`（**unix 秒**）/ `newsId` / `profile`（摘要）
  · 详情 URL：`https://news.smm.cn/news/{newsId}`
  · ⚠️ 一轮一次请求，最不易触发风控。
"""

import json
import re
from datetime import datetime
from typing import Any

from src.采集.scrapers.base import BaseScraper, NewsItem
from src.采集.scrapers._webutil import clean_text, BEIJING_TZ
from src.工具.http_client import curl_get
from src.工具.logging_config import get_logger

logger = get_logger(__name__)

_HOME = "https://news.smm.cn/"
_NEXT_RE = re.compile(r'<script id="__NEXT_DATA__" type="application/json">(.*?)</script>', re.S)
_DETAIL = "https://news.smm.cn/news/{news_id}"


class SmmScraper(BaseScraper):
    """上海有色网 — 有色金属/新能源材料行情快讯。"""

    source_id = "smm"
    source_name = "上海有色网"
    poll_interval_trading = 0
    poll_interval_after_hours = 600
    timeout = 20

    async def fetch(self) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        status, html = await curl_get(_HOME, timeout=self.timeout, referer=_HOME)
        if status != 200 or not html:
            logger.warning(f"[smm] 页面获取失败 status={status}")
            return items
        m = _NEXT_RE.search(html)
        if not m:
            logger.warning("[smm] 未找到 __NEXT_DATA__")
            return items
        try:
            pp = json.loads(m.group(1))["props"]["pageProps"]
        except Exception as e:
            logger.warning(f"[smm] JSON 解析失败: {e}")
            return items
        seen: set[str] = set()
        for section in ("liveList", "newsList"):
            lst = ((pp.get(section) or {}).get("data") or {}).get("listList") or []
            for r in lst:
                nid = r.get("newsId")
                title = clean_text(r.get("title") or "")
                if not nid or len(title) < 6 or str(nid) in seen:
                    continue
                seen.add(str(nid))
                items.append({
                    "title": title,
                    "news_id": nid,
                    "pub": r.get("pubDate"),
                    "summary": clean_text(r.get("profile") or ""),
                })
        logger.info(f"[smm] 抓取完成: fetched={len(items)}")
        return items

    def parse(self, raw: dict[str, Any]) -> NewsItem | None:
        try:
            title = raw["title"]
            url = _DETAIL.format(news_id=raw["news_id"])
            published_at = None
            pub = raw.get("pub")
            if isinstance(pub, (int, float)) and pub > 0:
                published_at = datetime.fromtimestamp(int(pub), tz=BEIJING_TZ)
            if published_at is None:
                published_at = datetime.now(BEIJING_TZ)
            return NewsItem(
                source_id=self.source_id,
                source_item_id=str(raw["news_id"]),
                title=title[:200],
                content=(raw.get("summary") or title)[:2000],
                url=url,
                published_at=published_at,
                tags=["smm"],
                importance=0,
                raw_json={"title": title, "newsId": raw["news_id"], "pubDate": pub},
            )
        except Exception as e:
            logger.error(f"[smm] parse failed: {e}")
            return None
