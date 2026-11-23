"""
北向资金抓取器 — 外资实时买卖方向。
"""
import time
from datetime import datetime, timezone, timedelta
from typing import Any
from src.采集.scrapers.base import BaseScraper, NewsItem
from src.工具.http_client import curl_get_json
from src.工具.logging_config import get_logger

logger = get_logger(__name__)
BEIJING_TZ = timezone(timedelta(hours=8))


class NorthFlowScraper(BaseScraper):
    """北向资金 — 盘中实时，每2分钟。"""

    source_id = "northflow"
    source_name = "北向资金"
    poll_interval_trading = 120
    poll_interval_after_hours = 0  # 盘后不抓

    async def fetch(self) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        try:
            now = int(time.time() * 1000)
            data = await curl_get_json(
                f"https://push2his.eastmoney.com/api/qt/kamt.kline/get?"
                f"fields1=f1,f2,f3,f4&fields2=f51,f52,f53,f54,f55,f56&"
                f"klt=1&lmt=5&_={now}",
                timeout=self.timeout,
                referer="https://data.eastmoney.com/hsgt/index.html",
            )
            inner = data.get("data", {}) or {}
            # API返回4个方向: hk2sh(沪股通), sh2hk(港股通沪), hk2sz(深股通), sz2hk(港股通深)
            # 格式: "日期,北向净流入(亿),南向净流入(亿),累计净流入(元)"
            for key in ("hk2sh", "hk2sz"):
                klines = inner.get(key, []) or []
                if klines:
                    items.append({"_type": "northflow", "key": key, "data": klines[-1]})
                    break  # 沪股通+深股通合计就是北向，取沪股通即可
        except Exception as e:
            logger.warning(f"[northflow] fetch failed: {e}")
        return items

    def parse(self, raw: dict[str, Any]) -> NewsItem | None:
        try:
            line = raw.get("data", "")
            key = raw.get("key", "hk2sh")
            parts = str(line).split(",")
            if len(parts) < 4:
                return None
            # 格式: 日期,北向净流入(元),南向净流入(元),累计北向(元)
            north_yuan = float(parts[1]) if len(parts) > 1 else 0
            total = north_yuan / 100000000  # 元→亿

            if abs(total) < 0.01:
                # 北向资金几乎为0（通常是盘后/非交易时段），不产出消息
                return None

            direction = "流入" if total > 0 else "流出"
            icon = "📈" if total > 20 else ("📉" if total < -20 else "➡️")
            label = "沪股通" if key == "hk2sh" else "深股通"
            title = f"{icon} {label}净{direction}{abs(total):.1f}亿"
            importance = 8 if abs(total) > 30 else (6 if abs(total) > 10 else 4)

            return NewsItem(
                source_id=self.source_id,
                source_item_id=f"north_{int(time.time())}",
                title=title,
                content=f"{label}净{direction}{abs(total):.1f}亿元",
                published_at=datetime.now(BEIJING_TZ),
                tags=["北向资金", "外资"],
                importance=importance,
                raw_json=raw,
            )
        except Exception:
            return None
