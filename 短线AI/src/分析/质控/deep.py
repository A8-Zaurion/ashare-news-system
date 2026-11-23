"""
深度解读 — 市场影响 + 产业链传导 + 风险评估 + 历史参照。
"""

from src.分析.核心.llm_client import llm_client
from src.分析.核心.prompts import DEEP_ANALYSIS_SYSTEM, DEEP_ANALYSIS_USER
from src.配置.settings import settings
from src.工具.logging_config import get_logger

logger = get_logger(__name__)


async def analyze_deep(
    title: str,
    content: str,
    source: str = "",
    tags: list[str] | None = None,
    importance: int = 5,
) -> dict:
    """执行深度解读。

    Args:
        title: 新闻标题
        content: 新闻正文
        source: 来源标识
        tags: 已有标签
        importance: 重要性评分

    Returns:
        深度分析结果字典
    """
    user_prompt = DEEP_ANALYSIS_USER.format(
        title=title,
        source=source,
        importance=importance,
        content=content[:3000],  # 限制长度
        tags=", ".join(tags) if tags else "无",
        expectation_context="（深度分析阶段，如有关联股票预期数据将在后续补充）",
    )

    from src.分析.核心.personalized import get_personalized_prefix
    persona = get_personalized_prefix()
    result = await llm_client.chat_json(
        system_prompt=f"{persona}\n{DEEP_ANALYSIS_SYSTEM}",
        user_prompt=user_prompt,
        model=settings.LLM_MODEL_DEEP,
        max_tokens=settings.LLM_MAX_TOKENS_DEEP,
        temperature=0.3,
    )

    # 确保返回结构完整
    result.setdefault("market_impact", "")
    result.setdefault("sector_chain", [])
    result.setdefault("risk_assessment", "")
    result.setdefault("historical_context", "")
    result.setdefault("trading_suggestion", "")

    return result
