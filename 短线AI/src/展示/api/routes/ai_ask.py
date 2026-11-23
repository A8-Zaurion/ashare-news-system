"""
AI 询问路由 — 看板"询问AI"多轮对话后端，调用 DeepSeek。
"""
from fastapi import APIRouter
from pydantic import BaseModel, Field

from src.分析.核心.llm_client import llm_client
from src.工具.logging_config import get_logger

logger = get_logger(__name__)
router = APIRouter(prefix="/api/v1", tags=["ai-ask"])


class NewsContext(BaseModel):
    title: str = ""
    source: str = ""
    url: str = ""
    tags: list[str] = Field(default_factory=list)
    content: str = ""


class ChatMessage(BaseModel):
    role: str  # "user" | "assistant"
    content: str


class ChatRequest(BaseModel):
    news: NewsContext = Field(default_factory=NewsContext)
    messages: list[ChatMessage]  # 完整对话历史，最后一条是用户新问题


SYSTEM_BASE = """你是一个A股短线交易AI助手，帮用户分析财经新闻对短线交易的影响。

分析要点：
- 影响级别：S（重大政策）/ A（行业级）/ B（普通动态）/ C（无影响）
- 利好方向 + 受益板块 + 受益个股（含代码）
- 持续性判断 + 操作建议

简洁回复，中文，每次控制在200字以内。可以追问细节。"""


@router.post("/ai/chat")
async def chat_with_ai(req: ChatRequest):
    """多轮对话：发送完整历史，返回 AI 回复。"""
    # 构建消息列表
    api_messages = []

    # 系统提示词 + 新闻上下文（含正文）
    news_ctx = f"用户正在看的新闻：\n标题：{req.news.title}\n来源：{req.news.source}"
    if req.news.tags:
        tags_str = "、".join(req.news.tags)
        news_ctx += f"\n标签：{tags_str}"
    if req.news.content:
        content_text = req.news.content[:2000]
        if len(req.news.content) > 2000:
            content_text += "\n…（正文过长已截断）"
        news_ctx += f"\n正文：\n{content_text}"
    api_messages.append({"role": "system", "content": SYSTEM_BASE + "\n\n" + news_ctx})

    # 对话历史
    for msg in req.messages:
        role = msg.role
        if role not in ("user", "assistant"):
            role = "user"
        api_messages.append({"role": role, "content": msg.content})

    if not api_messages[-1]["content"].strip():
        return {"ok": False, "error": "消息为空"}

    try:
        # 直接用底层 chat.completions.create，因为需要自定义 messages
        from src.配置.settings import settings
        from openai import AsyncOpenAI

        client = AsyncOpenAI(
            api_key=settings.LLM_API_KEY,
            base_url=settings.LLM_BASE_URL,
            timeout=120.0,
        )

        response = await client.chat.completions.create(
            model=settings.LLM_MODEL_MODERATE,
            messages=api_messages,
            max_tokens=512,
            temperature=0.3,
        )

        text = response.choices[0].message.content or ""
        if text:
            return {"ok": True, "reply": text}
        else:
            return {"ok": False, "error": "AI 返回为空"}

    except Exception as e:
        logger.error(f"AI对话失败: {e}")
        return {"ok": False, "error": str(e)}
