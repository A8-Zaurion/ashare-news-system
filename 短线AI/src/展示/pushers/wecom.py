"""
企业微信机器人 Webhook 客户端。

支持消息类型: text, markdown, news (图文卡片)
企业微信限制: 20条/分钟/机器人
"""

import time
import asyncio
from typing import Any

import httpx

from src.工具.logging_config import get_logger

logger = get_logger(__name__)


class WeComRateLimiter:
    """异步令牌桶限流器。

    企业微信限制 20条/分/机器人，我们保守设为 18条/分。
    """

    def __init__(self, max_per_minute: int = 18):
        self.tokens = max_per_minute
        self.max_tokens = max_per_minute
        self.refill_interval = 60.0 / max_per_minute  # 每个 token 的补充间隔
        self._last_refill = time.monotonic()
        self._lock = asyncio.Lock()

    async def acquire(self) -> None:
        """获取一个令牌，无令牌时等待。"""
        async with self._lock:
            now = time.monotonic()
            elapsed = now - self._last_refill
            new_tokens = elapsed / self.refill_interval
            self.tokens = min(self.max_tokens, self.tokens + new_tokens)
            self._last_refill = now

            if self.tokens < 1:
                wait_time = (1 - self.tokens) * self.refill_interval
                await asyncio.sleep(wait_time)
                self.tokens = 0
            else:
                self.tokens -= 1


class WeComBot:
    """企业微信群机器人。

    使用方法:
        bot = WeComBot(webhook_url)
        await bot.send_markdown("**标题**\\n内容")
    """

    def __init__(self, webhook_url: str, name: str = "Bot"):
        if not webhook_url:
            raise ValueError(f"{name} webhook URL 未配置")
        self.webhook_url = webhook_url
        self.name = name
        self.rate_limiter = WeComRateLimiter()
        self._http: httpx.AsyncClient | None = None

    @property
    def http(self) -> httpx.AsyncClient:
        if self._http is None:
            self._http = httpx.AsyncClient(timeout=10)
        return self._http

    async def _post(self, payload: dict[str, Any]) -> bool:
        """发送消息到 Webhook，带重试和限流。"""
        await self.rate_limiter.acquire()

        for attempt in range(3):
            try:
                resp = await self.http.post(
                    self.webhook_url,
                    json=payload,
                    headers={"Content-Type": "application/json"},
                )
                result = resp.json()
                errcode = result.get("errcode", -1)

                if errcode == 0:
                    return True

                # 限流错误
                if errcode == 45009:
                    logger.warning(f"[{self.name}] 频率限制, 等待重试...")
                    await asyncio.sleep(5 * (attempt + 1))
                    continue

                # 其他错误
                logger.error(
                    f"[{self.name}] 推送失败: errcode={errcode}, "
                    f"errmsg={result.get('errmsg', 'unknown')}"
                )
                return False

            except Exception as e:
                logger.error(f"[{self.name}] 网络错误 (第{attempt+1}次): {e}")
                if attempt < 2:
                    await asyncio.sleep(2 ** attempt)
                else:
                    return False

        return False

    async def send_text(self, content: str) -> bool:
        """发送纯文本消息。"""
        return await self._post({
            "msgtype": "text",
            "text": {"content": content},
        })

    async def send_markdown(self, content: str) -> bool:
        """发送 Markdown 格式消息。

        企业微信 Markdown 支持的语法:
        - **粗体**
        - [链接](url)
        - > 引用
        - # 标题 (仅支持1-3级)
        - 字体颜色: <font color=\"info\">蓝色</font>
          <font color=\"comment\">灰色</font>
          <font color=\"warning\">橙色</font>
        """
        return await self._post({
            "msgtype": "markdown",
            "markdown": {"content": content},
        })

    async def send_news(self, articles: list[dict[str, str]]) -> bool:
        """发送图文卡片（最多8条）。"""
        return await self._post({
            "msgtype": "news",
            "news": {
                "articles": articles[:8],
            },
        })

    async def close(self) -> None:
        """关闭 HTTP 客户端。"""
        if self._http is not None:
            await self._http.aclose()
            self._http = None
