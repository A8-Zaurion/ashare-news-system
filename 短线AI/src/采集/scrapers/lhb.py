"""
龙虎榜抓取器 — 收盘后看游资机构买了什么。
"""
import asyncio
import time
from datetime import datetime, timezone, timedelta
from typing import Any
from src.采集.scrapers.base import BaseScraper, NewsItem
from src.工具.http_client import curl_get_json
from src.工具.logging_config import get_logger

logger = get_logger(__name__)
BEIJING_TZ = timezone(timedelta(hours=8))


class LHBScraper(BaseScraper):
    """龙虎榜 — 收盘后15:30-18:00更新，盘中不产出数据。"""

    source_id = "lhb"
    source_name = "龙虎榜"
    poll_interval_trading = 600  # 10分钟
    poll_interval_after_hours = 600

    async def fetch(self) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        target = getattr(self, "deep_until", None)   # v2.9.58：历史回填目标时间（北京时区）或 None
        # 盘中不抓（龙虎榜盘后才发布）——回填模式跳过此限制
        from src.工具.shared import is_trading_time
        if target is None and is_trading_time():
            return items
        try:
            if target is None:
                # ── 原行为（生产轮询）：最新 30 条 ──
                data = await curl_get_json(
                    "https://datacenter-web.eastmoney.com/api/data/v1/get?"
                    "sortColumns=TRADE_DATE,SECURITY_CODE&sortTypes=-1,-1&pageSize=30&pageNumber=1"
                    "&reportName=RPT_DAILYBILLBOARD_DETAILS&columns=ALL",
                    timeout=self.timeout,
                    referer="https://data.eastmoney.com/stock/tradedetail.html",
                )
                for r in (data.get("result", {}) or {}).get("data", []) or []:
                    r["_type"] = "lhb"
                    items.append(r)
            else:
                # ── v2.9.58 历史回填：按交易日逐日查（TRADE_DATE 过滤）+ 翻页取全 ──
                #   deep_start_ts = 库内该源已有段的最早时间（补全脚本设）→ 已有段跳过，
                #   避免把库内已存的大半年重翻一遍（省 2/3 请求）。
                from src.工具.trading_day import is_trading_day
                start_ts = getattr(self, "deep_start_ts", None)
                day = target.date()
                today = datetime.now(BEIJING_TZ).date()
                while day <= today:
                    if start_ts and datetime.combine(
                            day, datetime.min.time(), tzinfo=BEIJING_TZ).timestamp() >= start_ts:
                        day += timedelta(days=1)
                        continue
                    if is_trading_day(day):
                        page = 1
                        while page <= 20:
                            url = ("https://datacenter-web.eastmoney.com/api/data/v1/get?"
                                   "sortColumns=TRADE_DATE,SECURITY_CODE&sortTypes=-1,-1"
                                   f"&pageSize=500&pageNumber={page}"
                                   "&reportName=RPT_DAILYBILLBOARD_DETAILS&columns=ALL"
                                   f"&filter=(TRADE_DATE%3D%27{day:%Y-%m-%d}%27)")
                            data = await curl_get_json(
                                url, timeout=self.timeout,
                                referer="https://data.eastmoney.com/stock/tradedetail.html",
                            )
                            rows = (data.get("result", {}) or {}).get("data", []) or []
                            for r in rows:
                                r["_type"] = "lhb"
                                items.append(r)
                            if len(rows) < 500:
                                break
                            page += 1
                            await asyncio.sleep(0.2)
                        await asyncio.sleep(0.2)
                    day += timedelta(days=1)
        except Exception as e:
            logger.warning(f"[lhb] fetch failed: {e}")
        return items

    def parse(self, raw: dict[str, Any]) -> NewsItem | None:
        try:
            code = str(raw.get("SECURITY_CODE", ""))
            name = raw.get("SECURITY_NAME_ABBR", "")
            reason = raw.get("EXPLANATION", "")
            buy_amt = raw.get("BUY_AMT", 0) or 0  # 买入金额（万元）
            sell_amt = raw.get("SELL_AMT", 0) or 0
            net = (buy_amt - sell_amt) / 10000  # 转为亿元

            if not code:
                return None

            direction = "买入" if net > 0 else "卖出"
            title = f"🐉 {name}({code}) 龙虎榜净{direction}{abs(net):.2f}亿"
            content = f"{reason}\n买入: {buy_amt/10000:.2f}亿 | 卖出: {sell_amt/10000:.2f}亿"

            # v2.9.58：published_at 用 TRADE_DATE（盘后 15:30）——**回填历史时绝不能用 now**
            #   （否则几十上百个历史龙虎榜全被标成"今天"，回测直接废）；实时抓时 TRADE_DATE=当天、
            #   与原来的 now 同属"当天 15:00 之后"→ 归属窗口不变，行为等价。
            trade_date = str(raw.get("TRADE_DATE", "") or "")[:10]
            try:
                published_at = datetime.strptime(trade_date, "%Y-%m-%d").replace(
                    hour=15, minute=30, tzinfo=BEIJING_TZ)
            except ValueError:
                published_at = datetime.now(BEIJING_TZ)

            return NewsItem(
                source_id=self.source_id,
                source_item_id=f"lhb_{code}_{raw.get('TRADE_DATE','')}",
                title=title,
                content=content,
                published_at=published_at,
                tags=["龙虎榜", f"stock:{code}"],
                importance=8 if abs(net) > 0.5 else 6,
                raw_json=raw,
            )
        except Exception as e:
            logger.error(f"[lhb] parse failed: {e}")
            return None
