"""
中国政府网抓取器 — 最新政策（国务院 / 中共中央政策原文，最高级别官方原发）。

v2.10.42 新增（左总 2026-10-14："争夺一手消息，增加权威性"）：
  · **政策最源头** —— 国务院 / 中共中央 / 中办国办 发布的政策原文（如
    "中共中央 国务院关于发展新质生产力的意见""国办关于发展体育赛事激发消费活力的意见"），
    所有媒体转载均源于此；用于抢时效 + 拿不经二次加工的权威口径。
  · 入口：`https://www.gov.cn/zhengce/zuixin/` 页面用 jQuery `$.ajax` 拉一个**静态 JSON**：
      url = `./ZUIXINZHENGCE.json`
    字段：`TITLE` / `SUB_TITLE` / `URL` / `DOCRELPUBTIME`（日期 `YYYY-MM-DD`，无时刻）。
  · ⚠️ JSON 含 ~1100 条历史政策 → **只取前 120 条**（政策发布频率低，超盘后 24h 的会被
    normalize 时间过滤自然挡掉，不必全量解析）。
  · ⚠️ 只抓一次请求（不做深翻页）：最不容易触发风控。
"""

import json
import re
from datetime import datetime
from typing import Any

from src.采集.scrapers.base import BaseScraper, NewsItem
from src.采集.scrapers._webutil import clean_text, make_dt, BEIJING_TZ
from src.工具.http_client import curl_get
from src.工具.logging_config import get_logger

logger = get_logger(__name__)

_JSON_URL = "https://www.gov.cn/zhengce/zuixin/ZUIXINZHENGCE.json"
_REFERER = "https://www.gov.cn/zhengce/zuixin/"
_MAX_ITEMS = 120
_DATE_RE = re.compile(r"(\d{4})-(\d{1,2})-(\d{1,2})")


class GovScraper(BaseScraper):
    """中国政府网最新政策。"""

    source_id = "gov"
    source_name = "中国政府网"
    poll_interval_trading = 0        # 盘中不抓（与其他源一致）
    poll_interval_after_hours = 1800  # 政策发布频率低 → 长间隔
    timeout = 20

    async def fetch(self) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        status, body = await curl_get(_JSON_URL, timeout=self.timeout, referer=_REFERER)
        if status != 200 or not body:
            logger.warning("[gov] JSON 获取失败")
            return items
        try:
            data = json.loads(body)
        except Exception as e:
            logger.warning(f"[gov] JSON 解析失败: {e}")
            return items
        if not isinstance(data, list):
            logger.warning("[gov] JSON 顶层非列表")
            return items
        for r in data[:_MAX_ITEMS]:
            title = clean_text(r.get("TITLE") or "")
            url = (r.get("URL") or "").strip()
            date = (r.get("DOCRELPUBTIME") or "").strip()
            if len(title) < 6 or not url:
                continue
            items.append({"title": title, "url": url, "date": date})
        logger.info(f"[gov] 抓取完成: fetched={len(items)}")
        return items

    def parse(self, raw: dict[str, Any]) -> NewsItem | None:
        try:
            title, url, date = raw["title"], raw["url"], raw["date"]
            m = _DATE_RE.match(date or "")
            published_at = make_dt(int(m.group(1)), int(m.group(2)), int(m.group(3))) if m else None
            if published_at is None:
                published_at = datetime.now(BEIJING_TZ)
            return NewsItem(
                source_id=self.source_id,
                source_item_id=url,
                title=title[:200],
                content=title[:2000],
                url=url,
                published_at=published_at,
                tags=["gov"],
                importance=0,
                raw_json=raw,
            )
        except Exception as e:
            logger.error(f"[gov] parse failed: {e}")
            return None
