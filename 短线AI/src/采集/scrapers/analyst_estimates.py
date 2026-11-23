"""
分析师一致预期抓取 — 从东方财富F10获取盈利预测。

不继承BaseScraper，因为不产出NewsItem。
定时调用：每日盘前更新一次 + 按需补充。
"""

import asyncio
import random
from datetime import datetime, timedelta, timezone
from typing import Any

from src.工具.http_client import _get_client, _rotate_ua
from src.工具.logging_config import get_logger

logger = get_logger(__name__)

BEIJING_TZ = timezone(timedelta(hours=8))

# 市值前300的A股代表性标的（代码→市场映射）
# SH: 600/601/603, SZ: 000/001/002/300
# 按市值排序，覆盖主要板块
TOP_STOCKS: list[tuple[str, str, str]] = []  # (market_prefix, code, name) — 运行时加载


def _market_for_code(code: str) -> str:
    """根据代码判断交易所前缀。"""
    if code.startswith(("6",)):
        return "SH"
    return "SZ"


async def _load_watchlist_and_top_stocks() -> list[tuple[str, str]]:
    """加载需要预取预期的股票列表：自选股+top活跃股。

    Returns: [(market_prefix, code), ...]
    """
    import json
    from pathlib import Path
    import yaml

    config_dir = Path(__file__).parent.parent.parent.parent / "config"
    codes: set[str] = set()

    # 1. 自选股
    try:
        watchlist_path = config_dir / "自选股列表" / "watchlist.yaml"
        if watchlist_path.exists():
            wl = yaml.safe_load(watchlist_path.read_text(encoding="utf-8"))
            for item in wl.get("stocks", []):
                if isinstance(item, dict) and item.get("code"):
                    codes.add(str(item["code"]))
                elif isinstance(item, str) and len(item) == 6:
                    codes.add(item)
    except Exception:
        pass

    # 2. 从stock_names.json补充热门股
    try:
        names_path = Path(__file__).parent.parent.parent.parent / "config" / "stock_names.json"
        if names_path.exists():
            all_names = json.loads(names_path.read_text(encoding="utf-8"))
            # 只取主板+创业板(300)，排除科创板/北交所
            for name_entry in all_names[:500]:
                c = name_entry.get("code", "")
                if len(c) == 6 and (c.startswith(("6", "0", "3"))):
                    codes.add(c)
    except Exception:
        pass

    return [(_market_for_code(c), c) for c in codes if len(c) == 6]


async def fetch_stock_estimates(
    code: str,
    market: str | None = None,
) -> list[dict[str, Any]]:
    """从东方财富F10获取单只股票的盈利预测。

    Args:
        code: 6位股票代码
        market: SH 或 SZ

    Returns:
        一致预期数据列表，含各年份EPS+评级。失败返回空列表。
    """
    if market is None:
        market = _market_for_code(code)

    url = (
        f"https://emweb.securities.eastmoney.com/PC_HSF10/"
        f"ProfitForecast/PageAjax?code={market}{code}"
    )

    client = _get_client()
    _rotate_ua()
    headers = {
        "Referer": "https://emweb.securities.eastmoney.com/",
        "Accept": "application/json",
    }

    try:
        resp = await client.get(url, timeout=10, headers=headers)
        if resp.status_code != 200:
            logger.warning(f"[estimates] HTTP {resp.status_code} for {code}")
            return []

        data = resp.json()
        if not data:
            return []

        results: list[dict] = []

        # ── 评级统计 (pjtj) ──
        pjtj_list = data.get("pjtj", [])
        rating_info = {}
        if pjtj_list:
            # 取"1月内"或第一条
            first_rating = pjtj_list[0]
            rating_info = {
                "rating_score": first_rating.get("COMPRE_RATING_NUM"),
                "rating_name": first_rating.get("COMPRE_RATING", ""),
                "rating_org_num": first_rating.get("RATING_ORG_NUM"),
            }

        # ── 机构预测 (jgyc) — 取"近六月平均"即一致预期 ──
        jgyc_list = data.get("jgyc", [])
        stock_name = ""
        for item in jgyc_list:
            if not stock_name:
                stock_name = item.get("SECURITY_NAME_ABBR", "")
            # 只取"近六月平均"的一致预期，其他是单个机构的
            org_name = item.get("ORG_NAME_ABBR", "")
            if "平均" not in org_name and "一致" not in org_name:
                continue

            results.append({
                "stock_code": item.get("SECURITY_CODE", code),
                "stock_name": stock_name or item.get("SECURITY_NAME_ABBR", ""),
                "forecast_year": item["YEAR2"],  # 当年预测
                "year_mark": item.get("YEAR_MARK2", "E"),
                "consensus_eps": item.get("EPS2"),
                "consensus_bvps": None,
                "consensus_roe": None,
                "consensus_net_profit": None,
                "consensus_revenue": None,
                **rating_info,
            })

            # 如果有YEAR3（明年预测），也加进去
            if item.get("YEAR3"):
                results.append({
                    "stock_code": item.get("SECURITY_CODE", code),
                    "stock_name": stock_name or item.get("SECURITY_NAME_ABBR", ""),
                    "forecast_year": item["YEAR3"],
                    "year_mark": item.get("YEAR_MARK3", "E"),
                    "consensus_eps": item.get("EPS3"),
                    "consensus_bvps": None,
                    "consensus_roe": None,
                    "consensus_net_profit": None,
                    "consensus_revenue": None,
                    **rating_info,
                })

        # ── 盈利预测统计 (yctj_list) — 补实际年份(A)数据 ──
        yctj_list = data.get("yctj_list", [])
        for item in yctj_list:
            if item.get("YEAR_MARK") == "A":  # 实际数据
                results.append({
                    "stock_code": item.get("SECURITY_CODE", code),
                    "stock_name": stock_name or item.get("SECURITY_NAME_ABBR", ""),
                    "forecast_year": item["YEAR"],
                    "year_mark": "A",
                    "consensus_eps": item.get("EPS"),
                    "consensus_bvps": item.get("BVPS"),
                    "consensus_roe": item.get("ROE"),
                    "consensus_net_profit": item.get("PARENT_NETPROFIT"),
                    "consensus_revenue": item.get("TOTAL_OPERATE_INCOME"),
                    **rating_info,
                })

        return results

    except Exception as e:
        logger.warning(f"[estimates] fetch error {code}: {e}")
        return []


async def batch_fetch_popular_stocks(
    session,
    max_concurrency: int = 5,
) -> int:
    """批量获取热门股票的一致预期，存储到数据库。

    Args:
        session: AsyncSession
        max_concurrency: 最大并发数

    Returns: 成功获取的股票数
    """
    from src.分析.质控.expectation_gap import store_estimates

    stocks = await _load_watchlist_and_top_stocks()
    if not stocks:
        logger.warning("[estimates] 没有需要预取的股票")
        return 0

    logger.info(f"[estimates] 开始预取 {len(stocks)} 只股票的预期数据...")

    sem = asyncio.Semaphore(max_concurrency)
    success_count = 0
    total_estimates = 0

    async def _fetch_one(market: str, code: str):
        nonlocal success_count, total_estimates
        async with sem:
            try:
                estimates = await fetch_stock_estimates(code, market)
                if estimates:
                    stored = await store_estimates(session, estimates)
                    total_estimates += stored
                    success_count += 1
                # 随机延迟防止被ban
                await asyncio.sleep(random.uniform(0.3, 0.8))
            except Exception as e:
                logger.error(f"[estimates] {code} error: {e}")

    tasks = [_fetch_one(m, c) for m, c in stocks]
    await asyncio.gather(*tasks)

    logger.info(
        f"[estimates] 完成: {success_count}/{len(stocks)}只股票成功, "
        f"共{total_estimates}条预期记录"
    )
    return success_count
