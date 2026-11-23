"""
分析相关 API 路由。
"""

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from src.存储.database import get_session
from src.存储 import repository as repo
from src.展示.api.schemas import ModerateAnalysisOut, DeepAnalysisOut

router = APIRouter(prefix="/api/v1", tags=["analysis"])


@router.get("/analysis/{news_id}", response_model=ModerateAnalysisOut)
async def get_moderate_analysis(
    news_id: UUID,
    session: AsyncSession = Depends(get_session),
):
    """获取中度分析结果 (Bot 2 输出)。"""
    analysis = await repo.get_moderate_analysis(session, news_id)
    if analysis is None:
        raise HTTPException(status_code=404, detail="分析结果不存在或尚未完成")
    return ModerateAnalysisOut.model_validate(analysis)


@router.get("/deep/{news_id}", response_model=DeepAnalysisOut)
async def get_deep_analysis(
    news_id: UUID,
    session: AsyncSession = Depends(get_session),
):
    """获取深度分析结果 (Bot 3 输出)。"""
    analysis = await repo.get_deep_analysis(session, news_id)
    if analysis is None:
        raise HTTPException(status_code=404, detail="深度分析结果不存在或尚未完成")
    return DeepAnalysisOut.model_validate(analysis)
