"""
FastAPI 应用工厂。
"""

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from src.展示.api.routes import news, analysis, stats, dashboard, news_board, ai_ask, sim, all_board
from src.存储.database import get_engine, close_engine
from src.工具.logging_config import get_logger

logger = get_logger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """应用生命周期管理。"""
    logger.info("API 服务启动中...")
    # 预热数据库连接
    engine = get_engine()
    async with engine.connect() as conn:
        await conn.close()
    logger.info("API 服务已就绪")
    yield
    logger.info("API 服务关闭中...")
    await close_engine()
    logger.info("API 服务已关闭")


def create_app() -> FastAPI:
    """创建并配置 FastAPI 应用。"""
    app = FastAPI(
        title="A-Share News API",
        description="A股实时新闻抓取与分析系统",
        version="0.1.0",
        lifespan=lifespan,
    )

    # CORS
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # v2.10.106（2026-10-20 左总"打开看板很慢"）：**gzip 压缩**
    #   改前实测：HTML 46KB、消息列表 JSON 3.28MB 全部原样发（每分钟十几 MB）。
    #   压缩后：HTML ≈ 10KB、3.28MB ≈ 300KB。响应都是普通 JSON/HTML（无流式、无 SSE），
    #   minimum_size=1024 让小响应（如 /health 815B）不压，避免白花 CPU。
    #   ⚠️ 回滚：删掉这三行。
    from starlette.middleware.gzip import GZipMiddleware
    app.add_middleware(GZipMiddleware, minimum_size=1024)

    # 注册路由
    app.include_router(ai_ask.router)
    app.include_router(dashboard.router)
    app.include_router(news_board.router)
    app.include_router(news.router)
    app.include_router(analysis.router)
    app.include_router(sim.router)          # v2.9.27：模拟盘看板并入（/sim）
    app.include_router(all_board.router)    # v2.10.7：三合一总看板（/all，内含 /、/news-board、/sim）
    app.include_router(stats.router)

    return app
