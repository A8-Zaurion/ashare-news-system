"""
中度分析 — 要点提取 + 板块/个股关联 + 情绪判断。
"""

from src.分析.核心.llm_client import llm_client
from src.分析.核心.prompts import MODERATE_ANALYSIS_SYSTEM, MODERATE_ANALYSIS_USER
from src.配置.settings import settings
from src.工具.logging_config import get_logger

logger = get_logger(__name__)


async def analyze_moderate(
    title: str,
    content: str,
    source: str = "",
    tags: list[str] | None = None,
) -> dict:
    """执行中度分析。

    Args:
        title: 新闻标题
        content: 新闻正文
        source: 来源标识
        tags: 已有标签

    Returns:
        分析结果字典
    """
    # 检测是否业绩相关，尝试获取预期差上下文
    from src.分析.质控.expectation_gap import detect_earnings_news
    expectation_context = ""
    if detect_earnings_news(title, content, tags or []):
        # 尝试从内容中提取6位股票代码
        import re
        codes_found = list(set(re.findall(r'\b(6\d{5}|0\d{5}|3\d{5})\b', title + content)))
        if codes_found:
            from src.分析.核心.personalized import get_expectation_context_for_stocks
            expectation_context = get_expectation_context_for_stocks(codes_found[:5])

    user_prompt = MODERATE_ANALYSIS_USER.format(
        title=title,
        source=source,
        content=content[:2000],  # 限制长度，节省 token
        tags=", ".join(tags) if tags else "无",
        expectation_context=expectation_context or "（无一致预期数据）",
    )

    from src.分析.核心.personalized import get_personalized_prefix
    persona = get_personalized_prefix()
    result = await llm_client.chat_json(
        system_prompt=f"{persona}\n{MODERATE_ANALYSIS_SYSTEM}",
        user_prompt=user_prompt,
        model=settings.LLM_MODEL_MODERATE,
        max_tokens=settings.LLM_MAX_TOKENS_MODERATE,
    )

    # 确保返回结构完整
    result.setdefault("key_points", [])
    result.setdefault("related_stocks", [])
    result.setdefault("related_sectors", [])
    result.setdefault("sentiment", "neutral")
    result.setdefault("expectation_gap", "none")
    result.setdefault("summary", "")

    return result
