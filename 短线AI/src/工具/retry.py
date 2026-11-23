"""
异步重试装饰器 — 指数退避，支持指定异常类型。
"""

import asyncio
import functools
from typing import Type, Callable, Awaitable
from src.工具.logging_config import get_logger

logger = get_logger(__name__)


def async_retry(
    max_retries: int = 3,
    base_delay: float = 1.0,
    max_delay: float = 60.0,
    backoff_factor: float = 2.0,
    exceptions: tuple[Type[BaseException], ...] = (Exception,),
) -> Callable:
    """异步函数重试装饰器，指数退避。

    Args:
        max_retries: 最大重试次数
        base_delay: 基础延迟秒数
        max_delay: 最大延迟上限秒数
        backoff_factor: 退避乘数
        exceptions: 需要重试的异常类型元组
    """

    def decorator(func: Callable[..., Awaitable]) -> Callable[..., Awaitable]:
        @functools.wraps(func)
        async def wrapper(*args, **kwargs):
            last_exception = None
            for attempt in range(max_retries + 1):
                try:
                    return await func(*args, **kwargs)
                except exceptions as e:
                    last_exception = e
                    if attempt < max_retries:
                        delay = min(base_delay * (backoff_factor ** attempt), max_delay)
                        logger.warning(
                            f"{func.__name__} 失败 (第{attempt+1}/{max_retries+1}次)，"
                            f"{delay:.1f}秒后重试",
                            error=str(e),
                        )
                        await asyncio.sleep(delay)
                    else:
                        logger.error(
                            f"{func.__name__} 重试{max_retries}次后仍然失败",
                            error=str(e),
                        )
            raise last_exception  # type: ignore
        return wrapper
    return decorator
