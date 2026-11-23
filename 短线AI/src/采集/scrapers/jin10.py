"""
金十数据抓取器 — 签名网关 + Flash API。

v2.9.50 修正（2026-10-01 实测）：
  ① **签名与快讯请求都必须带 `x-app-id: bVBF4FyRTn5NJF5n` + `x-version: 1.0.0`**
     —— 缺则恒 502。这就是旧结论"金十接口不通"的真因（接口本身可用）。
  ② 签名 URL 必须 **urlencode**（原来直接拼裸 URL，签名对不上）。
  ③ 返回结构为 `{status,message,data:[{id,time,data:{content,title}}]}`：
     标题/正文在 `item["data"]` 里；`item["time"]` 是 `"YYYY-MM-DD HH:MM:SS"` 字符串。
     原 parse 直接取 `raw["title"]`、并把 `raw["time"]` 当数字时间戳解析 —— 两处都取不到，等于空转。
  ④ VIP 专享项（`lock=true`、正文为空）跳过，不入库。
"""

import re
import time
from datetime import datetime, timezone, timedelta
from typing import Any
from urllib.parse import quote

from src.采集.scrapers.base import BaseScraper, NewsItem
from src.工具.http_client import curl_get_json
from src.工具.logging_config import get_logger

logger = get_logger(__name__)
BEIJING_TZ = timezone(timedelta(hours=8))

# flash-api 强制要求的请求头（缺任一 → 502）
_JIN10_HEADERS = {"x-app-id": "bVBF4FyRTn5NJF5n", "x-version": "1.0.0"}
_FLASH_BASE = "https://flash-api.jin10.com/get_flash_list?channel=-8200&vip=1"


class Jin10Scraper(BaseScraper):
    """金十数据快讯 — 期货+外汇+大宗商品联动。"""

    source_id = "jin10"
    source_name = "金十数据"
    poll_interval_trading = 60
    poll_interval_after_hours = 300
    timeout = 15

    async def fetch(self, max_time: str | None = None) -> list[dict[str, Any]]:
        """抓取快讯列表。

        max_time：翻页游标，传上一页最旧时间（"YYYY-MM-DD HH:MM:SS"）可继续往前翻。
        """
        items: list[dict[str, Any]] = []

        try:
            base = _FLASH_BASE
            if max_time:
                base += "&max_time=" + quote(str(max_time), safe="")

            # 签名网关（返回 JSONP，同样需要自定义头）
            sign_raw = await curl_get_json(
                "https://news-d.jin10.com/sign?url=" + quote(base, safe=""),
                timeout=self.timeout,
                referer="https://www.jin10.com/",
                headers=_JIN10_HEADERS,
            )
            sig = sign_raw.get("data") or {}
            if not sig:
                logger.warning("[jin10] 签名获取失败")
                return items

            # 带签名请求
            signed = (f"{base}&_={sig.get('timestamp', int(time.time()))}"
                      f"&nonce={sig.get('nonceStr', '')}&signature={sig.get('signature', '')}")
            data = await curl_get_json(
                signed, timeout=self.timeout,
                referer="https://www.jin10.com/", headers=_JIN10_HEADERS,
            )

            if isinstance(data, list):
                items = data
            elif isinstance(data, dict):
                items = data.get("data") or []
        except Exception as e:
            logger.warning(f"[jin10] API failed: {e}")

        return items

    def parse(self, raw: dict[str, Any]) -> NewsItem | None:
        try:
            item_id = str(raw.get("id", "") or "")
            if not item_id:
                return None

            body = raw.get("data") if isinstance(raw.get("data"), dict) else {}
            content = str(body.get("content") or "").strip()
            title = str(body.get("title") or "").strip()

            # VIP 专享项（lock=true）正文为空 → 不入库
            if raw.get("lock") is True and not content:
                return None
            if not content and not title:
                return None

            content = re.sub(r"<[^>]+>", "", content)
            title = re.sub(r"<[^>]+>", "", title)
            if not title:
                title = content[:80]

            # 时间："2026-10-01 21:46:48"（北京时间字符串）
            published_at = None
            pub = raw.get("time")
            if isinstance(pub, str) and pub:
                for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
                    try:
                        published_at = datetime.strptime(pub, fmt).replace(tzinfo=BEIJING_TZ)
                        break
                    except ValueError:
                        continue
            elif isinstance(pub, (int, float)) and pub > 0:
                ts = pub / 1000 if pub > 1e12 else pub
                published_at = datetime.fromtimestamp(ts, tz=BEIJING_TZ)
            if published_at is None:
                published_at = datetime.now(BEIJING_TZ)

            importance = 7 if raw.get("important") else 5
            if raw.get("vip") == 1:
                importance = max(importance, 6)
            for kw in ("突发", "暴跌", "暴涨", "熔断"):
                if kw in title + content:
                    importance = 8
                    break

            tags = ["flash"]
            for k in raw.get("kinds") or []:
                if isinstance(k, dict) and k.get("id"):
                    tags.append(f"kind:{k['id']}")

            return NewsItem(
                source_id=self.source_id,
                source_item_id=item_id,
                title=str(title)[:200],
                content=str(content)[:2000],
                url=f"https://www.jin10.com/detail/{item_id}",
                published_at=published_at,
                tags=tags,
                importance=importance,
                raw_json=raw,
            )
        except Exception as e:
            logger.error(f"[jin10] parse failed: {e}")
            return None
