"""
新股上市日期判定 — 腾讯K线接口取上市首日，上市不满 N 天的新股从候选剔除。

v2.7.51：打新红利不算选股能力（N长鑫+465% / 嘉立创+146% / 马矿+290% 全是上市首日/次日
无涨跌幅限制暴涨被算 win），选股时新股硬拦。用户"把打新股去了，不要打新股"。

数据源：腾讯K线接口，每只候选一次请求取最近 640 根 K 线（接口单次上限），
第一根日期即上市日——
  · 次新股（K线 < 640 根）：第一根 = 真实上市日（马矿只有1根/嘉立创21根/长鑫27根，实测准确）
  · 老股（K线 ≥ 640 根）：第一根距今 2.5 年+，自动安全（无需翻页，逻辑自洽）
失败返回空 → 放行不误杀（老股占绝大多数，宁放勿误杀），记警告日志。
"""

import asyncio
from datetime import datetime, date

from src.工具.http_client import curl_get_json
from src.工具.logging_config import get_logger

logger = get_logger(__name__)

# 上市不满多少自然日 = 新股（覆盖注册制前5日无涨跌幅限制 + 首月筹码不稳定期）
NEW_STOCK_DAYS = 60
# 腾讯K线接口单次最大根数（实测 count>640 也只返回640根）
_KLINE_COUNT = 640

# 内存缓存：code -> 上市日期 "YYYY-MM-DD"；查询失败存 "" 防止重复请求
_cache: dict[str, str] = {}


def _symbol(code: str) -> str:
    """6开头=沪市sh，其余=深市sz（含 001/002/003/300/301）。"""
    return f"sh{code}" if code.startswith("6") else f"sz{code}"


async def _fetch_listing_date(code: str) -> str:
    """单只查询上市日期，失败返回 "". """
    url = (
        f"https://web.ifzq.gtimg.cn/appstock/app/fqkline/get"
        f"?param={_symbol(code)},day,,,{_KLINE_COUNT},qfq"
    )
    data = await curl_get_json(url, timeout=20, referer="https://gu.qq.com/")
    try:
        for key, node in (data.get("data") or {}).items():
            if len(key) != 8 or not key.startswith(("sh", "sz")):
                continue
            days = (node or {}).get("qfqday") or (node or {}).get("day")
            if days and days[0]:
                return str(days[0][0])
    except Exception:
        pass
    return ""


async def get_listing_date(code: str) -> str:
    """查询上市日期（带内存缓存）。失败返回 ""（放行不误杀）。"""
    if code not in _cache:
        try:
            _cache[code] = await _fetch_listing_date(code)
        except Exception as e:
            logger.warning(f"上市日期查询失败 {code}: {e}")
            _cache[code] = ""
    return _cache[code]


def days_since_listing(listing_date: str, today: date | None = None) -> int | None:
    """上市天数（自然日）。无日期/解析失败返回 None。"""
    if not listing_date:
        return None
    try:
        d = datetime.strptime(listing_date, "%Y-%m-%d").date()
    except ValueError:
        return None
    today = today or date.today()
    return (today - d).days


async def filter_new_stocks(scored: list[dict], new_stock_days: int = NEW_STOCK_DAYS) -> list[dict]:
    """从候选里剔除上市不满 new_stock_days 天的新股，返回过滤后列表。

    并发查上市日期（信号量限流防腾讯封IP），查不到的新股放行（宁放勿误杀）。
    """
    if not scored:
        return scored

    codes = [s["code"] for s in scored]
    sem = asyncio.Semaphore(8)

    async def _get(code: str) -> str:
        async with sem:
            return await get_listing_date(code)

    dates = dict(zip(codes, await asyncio.gather(*[_get(c) for c in codes])))

    kept = []
    for s in scored:
        d = days_since_listing(dates.get(s["code"], ""))
        if d is not None and d < new_stock_days:
            logger.warning(
                f"新股剔除: {s['code']} {s.get('name', '')} 上市{d}天"
                f"(<{new_stock_days}天)，打新红利不算选股能力")
            continue
        kept.append(s)
    return kept
