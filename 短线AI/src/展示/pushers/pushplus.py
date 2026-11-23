"""PushPlus 推送 — 微信消息，每天200条。Token从settings读取。"""
import json
import time
import urllib.request
from src.工具.logging_config import get_logger
from src.配置.settings import settings

logger = get_logger(__name__)


def _do_send(title: str, content: str, max_retries: int = 3) -> bool:
    """发送 PushPlus 消息，带重试机制。"""
    last_error = None
    for attempt in range(max_retries):
        try:
            data = json.dumps({
                "token": settings.PUSHPLUS_TOKEN,
                "title": title,
                "content": content,
                "template": "markdown",
            }, ensure_ascii=False).encode("utf-8")
            req = urllib.request.Request(
                "https://www.pushplus.plus/send",
                data=data,
                headers={"Content-Type": "application/json; charset=utf-8"},
            )
            resp = urllib.request.urlopen(req, timeout=15)
            result = json.loads(resp.read().decode("utf-8"))
            code = result.get("code")
            if code == 200:
                logger.info(f"PushPlus 推送成功: {title[:30]}")
                return True
            else:
                logger.warning(f"PushPlus 返回非200: code={code}, msg={result.get('msg','')}")
                # 非200的返回码一般不重试
                return False
        except Exception as e:
            last_error = e
            if attempt < max_retries - 1:
                wait = 2 ** attempt
                logger.warning(f"PushPlus 第{attempt+1}次失败: {e}，{wait}秒后重试...")
                time.sleep(wait)
            else:
                logger.error(f"PushPlus 全部{max_retries}次重试失败: {e}")

    return False


async def send(title: str, content: str) -> bool:
    import asyncio
    return await asyncio.get_event_loop().run_in_executor(None, _do_send, title, content)
