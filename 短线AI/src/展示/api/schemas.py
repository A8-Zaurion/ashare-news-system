"""
FastAPI Pydantic 响应模式。
"""

from datetime import datetime
from uuid import UUID
from pydantic import BaseModel, Field


# ═══════════════════════════════════════════════════════════════
# 新闻
# ═══════════════════════════════════════════════════════════════

class NewsItemOut(BaseModel):
    id: UUID
    source_id: str
    source_item_id: str
    title: str
    content: str
    url: str | None = None
    published_at: datetime
    ingested_at: datetime
    tags: list[str] = Field(default_factory=list)
    importance: int = 5
    tier: str | None = None
    # v2.10.34（左总"消息全保留+打标签"）：链路状态标签
    #   进深筛（推出了受益链板块）/ 进初筛（过了 AI 初筛）/ 淘汰（初筛就没过）
    #   仅交易日选股跑完后的盘中窗口返回；其余时间为 None（看板不显示）
    status: str | None = None
    # v2.10.41（2026-10-17 左总"按利好程度排序"）：消息**利好强度档**
    #   T0 国家级顶层/板块集体涨停潮级｜T1 部委·全行业级｜T2 地方·常规级｜T3 偏弱兜底
    #   来源：契约 `news_levels`（预计算产出，零额外 AI 成本）；缺失 = None → 看板回退旧排序
    news_level: str | None = None
    # v2.10.55（2026-10-17 左总"初筛给分、按分排序"）：初筛重要度分 0-100
    #   由初筛 AI 在同一批内横向比较给出；只用于**排序与展示**，不参与留/丢判定。
    score: int | None = None
    # v2.10.55：同事件被合并掉的条数（"另有 N 条同源报道"）
    merged_count: int = 0
    # v2.10.57（左总"至少要有90%以上"）：三档可信度
    #   high = 两遍都留且分≥70（~2 条/天，~90%）｜mid = 两遍都留（~6 条/天）｜low = 仅一遍留（备选）
    tier: str | None = None
    # v2.10.59（左总"板块标签在 AI 读完以后再打"）：**AI 判为利好后**才打的受益板块。
    #   ⚠️ 与 `tags` 里的 `sector:` 不同 —— 那个是采集层词表打的（实测对政策消息基本失效）。
    ai_sectors: list[str] = []

    model_config = {"from_attributes": True}


class NewsListOut(BaseModel):
    total: int
    items: list[NewsItemOut]
    page: int = 1
    page_size: int = 50
    # v2.10.34：今日选股是否已跑完（初筛产物落盘）→ 前端据此"冻结"看板
    scan_done: bool = False


# ═══════════════════════════════════════════════════════════════
# 分析
# ═══════════════════════════════════════════════════════════════

class ModerateAnalysisOut(BaseModel):
    id: UUID
    news_id: UUID
    key_points: list[str] = Field(default_factory=list)
    related_stocks: list[dict] = Field(default_factory=list)
    related_sectors: list[dict] = Field(default_factory=list)
    sentiment: str | None = None
    summary: str = ""
    analyzed_at: datetime
    model_used: str = ""

    model_config = {"from_attributes": True}


class DeepAnalysisOut(BaseModel):
    id: UUID
    news_id: UUID
    market_impact: str = ""
    sector_chain: list[dict] = Field(default_factory=list)
    risk_assessment: str = ""
    historical_context: str = ""
    trading_suggestion: str = ""
    analyzed_at: datetime
    model_used: str = ""
    processing_ms: int = 0

    model_config = {"from_attributes": True}


# ═══════════════════════════════════════════════════════════════
# 统计
# ═══════════════════════════════════════════════════════════════

class StatsDashboard(BaseModel):
    total_news: int
    news_last_hour: int
    news_last_24h: int
    by_source: dict[str, int] = Field(default_factory=dict)
    source_total: int = 0   # v2.10.51 源总数（供看板显示「在线/总」）
    sources_ok: int = 0     # v2.10.51 最近一轮抓取成功的源数（真状态，查 scraping_log）
    sources_bad: list[str] = Field(default_factory=list)  # v2.10.51 未成功的源


class HealthCheck(BaseModel):
    status: str = "ok"
    version: str = "0.1.0"
    sources: dict[str, str] = Field(default_factory=dict)
