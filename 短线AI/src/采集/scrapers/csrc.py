"""
中国证监会（证监会要闻）抓取器 — 资本市场最高监管机构的一手发布。

v2.10.41 新增（左总 2026-10-14："争夺一手消息源，增加权威性"）：
  · **资本市场最核心的官方原发源**：规则修订/答记者问/监管处罚/座谈会的一手发布。
  · ⚠️ 踩坑：新版官网的静态栏目页 `/csrc/c100028/common_list.shtml` 是**废弃旧入口**
    （内容停在 2021 年），真实数据由开普云（kaipuyun）系统异步加载。
  · ✅ 正确入口 = **JSON 接口**（列表页 <meta name="channelid"> 里的 channelId）：
      http://www.csrc.gov.cn/searchList/{channelId}?_isAgg=true&_isJson=true
          &_pageSize=30&_template=index&_rangeTimeGte=&_channelName=&page=1
    → data.results[].title / content / url / publishedTimeStr（"2026-10-12 19:08:48"，秒级）
  · ⚠️ 一轮一次请求，降低风控。
"""

from datetime import datetime
from typing import Any

from src.采集.scrapers.base import BaseScraper, NewsItem
from src.采集.scrapers._webutil import BEIJING_TZ
from src.工具.http_client import curl_get
from src.工具.logging_config import get_logger

logger = get_logger(__name__)

_ORIGIN = "http://www.csrc.gov.cn"
# "证监会要闻" channelId（取自 /csrc/c100028/common_xq_list.shtml 的 <meta name="channelid">）
_CHANNEL_ID = "a1a078ee0bc54721ab6b148884c784a8"
_API = (f"{_ORIGIN}/searchList/{_CHANNEL_ID}"
        "?_isAgg=true&_isJson=true&_pageSize=30&_template=index"
        "&_rangeTimeGte=&_channelName=&page=1")


class CsrcScraper(BaseScraper):
    """证监会要闻 — 规则 / 监管 / 处罚 / 座谈。"""

    source_id = "csrc"
    source_name = "证监会"
    poll_interval_trading = 0
    poll_interval_after_hours = 900
    timeout = 15

    async def fetch(self) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        status, text = await curl_get(_API, timeout=self.timeout, referer=_ORIGIN + "/")
        if status != 200 or not text:
            logger.warning(f"[csrc] 接口获取失败 status={status}")
            return items
        try:
            import json
            data = json.loads(text)
            results = (data.get("data") or {}).get("results") or []
        except Exception as e:
            logger.warning(f"[csrc] JSON 解析失败: {e}")
            return items
        seen: set[str] = set()
        for r in results:
            title = (r.get("title") or "").strip()
            url = (r.get("url") or "").strip()
            mid = str(r.get("manuscriptId") or url)
            if len(title) < 6 or mid in seen:
                continue
            seen.add(mid)
            items.append({
                "title": title,
                "url": url,
                "mid": mid,
                "published": r.get("publishedTimeStr") or "",
                "content": (r.get("content") or "")[:2000],
            })
        logger.info(f"[csrc] 抓取完成: fetched={len(items)}")
        return items

    def parse(self, raw: dict[str, Any]) -> NewsItem | None:
        try:
            url = raw["url"]
            if url.startswith("//"):
                url = "http:" + url
            published_at = None
            ts = raw.get("published") or ""
            for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
                try:
                    published_at = datetime.strptime(ts, fmt).replace(tzinfo=BEIJING_TZ)
                    break
                except ValueError:
                    continue
            if published_at is None:
                published_at = datetime.now(BEIJING_TZ)
            title = raw["title"]
            return NewsItem(
                source_id=self.source_id,
                source_item_id=raw["mid"],
                title=title[:200],
                content=(raw.get("content") or title)[:2000],
                url=url,
                published_at=published_at,
                tags=["csrc"],
                importance=0,
                raw_json={"title": title, "url": url, "mid": raw["mid"], "published": ts},
            )
        except Exception as e:
            logger.error(f"[csrc] parse failed: {e}")
            return None
