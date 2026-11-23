"""
预期差分析 — 查询分析师一致预期，生成AI上下文。

当AI分析业绩/政策类消息时，需要知道"市场预期了多少"，
才能判断消息是超预期、符合预期还是不及预期。

数据来源: 东方财富F10盈利预测接口
存储: ashare_news.db → analyst_estimates 表
"""

from datetime import datetime, timedelta, timezone
from typing import Sequence
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.存储.models import AnalystEstimate
from src.工具.logging_config import get_logger

logger = get_logger(__name__)

BEIJING_TZ = timezone(timedelta(hours=8))


async def get_estimates_for_stocks(
    session: AsyncSession,
    stock_codes: list[str],
) -> dict[str, list[AnalystEstimate]]:
    """批量查询股票的一致预期。

    Returns:
        {stock_code: [AnalystEstimate(各年份), ...]}
    """
    if not stock_codes:
        return {}

    # 只取24小时内的缓存数据
    cutoff = datetime.now(timezone.utc) - timedelta(hours=24)

    result = await session.execute(
        select(AnalystEstimate)
        .where(
            AnalystEstimate.stock_code.in_(stock_codes),
            AnalystEstimate.fetched_at >= cutoff,
        )
        .order_by(AnalystEstimate.stock_code, AnalystEstimate.forecast_year)
    )
    rows = result.scalars().all()

    out: dict[str, list[AnalystEstimate]] = {}
    for row in rows:
        out.setdefault(row.stock_code, []).append(row)

    return out


async def store_estimates(
    session: AsyncSession,
    estimates: list[dict],
) -> int:
    """存储一批一致预期数据。已存在的(同stock_code+forecast_year)更新。

    每条dict需含:
        stock_code, stock_name, forecast_year, year_mark,
        consensus_eps, consensus_bvps, consensus_roe,
        consensus_net_profit, consensus_revenue,
        rating_score, rating_name, rating_org_num

    Returns: 存储条数
    """
    count = 0
    for est in estimates:
        code = est["stock_code"]
        year = est["forecast_year"]

        existing = await session.scalar(
            select(AnalystEstimate).where(
                AnalystEstimate.stock_code == code,
                AnalystEstimate.forecast_year == year,
            )
        )

        if existing:
            existing.stock_name = est.get("stock_name", existing.stock_name)
            existing.year_mark = est.get("year_mark", existing.year_mark)
            existing.consensus_eps = est.get("consensus_eps")
            existing.consensus_bvps = est.get("consensus_bvps")
            existing.consensus_roe = est.get("consensus_roe")
            existing.consensus_net_profit = est.get("consensus_net_profit")
            existing.consensus_revenue = est.get("consensus_revenue")
            existing.rating_score = est.get("rating_score")
            existing.rating_name = est.get("rating_name")
            existing.rating_org_num = est.get("rating_org_num")
            existing.fetched_at = datetime.now(timezone.utc)
        else:
            session.add(AnalystEstimate(
                stock_code=code,
                stock_name=est.get("stock_name", ""),
                forecast_year=year,
                year_mark=est.get("year_mark", "E"),
                consensus_eps=est.get("consensus_eps"),
                consensus_bvps=est.get("consensus_bvps"),
                consensus_roe=est.get("consensus_roe"),
                consensus_net_profit=est.get("consensus_net_profit"),
                consensus_revenue=est.get("consensus_revenue"),
                rating_score=est.get("rating_score"),
                rating_name=est.get("rating_name"),
                rating_org_num=est.get("rating_org_num"),
            ))
        count += 1

    await session.flush()
    return count


def build_expectation_context(
    stock_code: str,
    stock_name: str,
    estimates: list[AnalystEstimate],
) -> str:
    """为AI生成预期差分析上下文。

    将一致预期数据格式化为AI可理解的文本。
    只输出预测年份(E)的数据，实际年份(A)作为参考。
    """
    if not estimates:
        return ""

    forecast_years = [e for e in estimates if e.year_mark == "E"]
    actual_years = [e for e in estimates if e.year_mark == "A"]

    parts = [f"【一致预期】{stock_name}({stock_code})："]

    # 评级信息 (从第一条取)
    first = estimates[0]
    if first.rating_name and first.rating_org_num:
        parts.append(
            f"综合评级：{first.rating_name}({first.rating_org_num}家机构)，"
            f"评分{first.rating_score:.1f}/5；"
        )

    # 预测年份EPS
    for e in forecast_years:
        parts.append(
            f"{e.forecast_year}年预测EPS={e.consensus_eps:.2f}元；"
        )

    # 最新实际年份EPS（参考基准）
    if actual_years:
        latest_actual = actual_years[-1]
        parts.append(
            f"(最新实际：{latest_actual.forecast_year}年EPS={latest_actual.consensus_eps:.2f}元)"
        )

    parts.append(
        "\n请判断：消息中的业绩数据，相对以上一致预期是超预期、符合预期还是不及预期？"
        "超预期=加仓信号；不及预期=观望或减仓。"
    )

    return "".join(parts)


def detect_earnings_news(title: str, content: str, tags: list[str]) -> bool:
    """检测是否为业绩相关消息（需要预期差分析）。"""
    earnings_keywords = [
        "业绩预告", "业绩快报", "年报", "季报", "中报", "半年报",
        "净利润", "归母净利润", "营收", "营业收入",
        "预增", "预减", "预亏", "扭亏", "大幅增长", "大幅下降",
        "盈利", "亏损", "EPS", "每股收益",
        "业绩", "财报", "预报",
    ]
    text = f"{title} {content} {' '.join(tags)}"
    return any(kw in text for kw in earnings_keywords)
