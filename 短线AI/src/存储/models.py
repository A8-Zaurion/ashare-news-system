"""
SQLAlchemy ORM 模型 — 兼容 SQLite 和 PostgreSQL。

用 JSON 存储 simhash 值（SQLite 没有 BIT 类型），最简单可靠。
"""

import uuid
from datetime import datetime, timezone

from sqlalchemy import (
    Column,
    String,
    Text,
    Integer,
    Float,
    SmallInteger,
    BigInteger,
    DateTime,
    ForeignKey,
    UniqueConstraint,
    CheckConstraint,
    Index,
    JSON,
)
from sqlalchemy.orm import DeclarativeBase, relationship


class Base(DeclarativeBase):
    pass


def _new_id() -> uuid.UUID:
    return uuid.uuid4()


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


# ═══════════════════════════════════════════════════════════════
# 1. news_items — 主新闻表
# ═══════════════════════════════════════════════════════════════

class NewsItem(Base):
    __tablename__ = "news_items"

    id = Column(String(36), primary_key=True, default=lambda: str(_new_id()))
    source_id = Column(String(32), nullable=False, index=True)
    source_item_id = Column(String(128), nullable=False)
    title = Column(Text, nullable=False)
    content = Column(Text, nullable=False, default="")
    url = Column(Text, nullable=True)
    published_at = Column(DateTime(timezone=True), nullable=False, index=True)
    ingested_at = Column(DateTime(timezone=True), nullable=False, default=_now_utc)
    simhash = Column(String(20), nullable=True)            # SimHash 指纹（十六进制字符串，兼容 SQLite）
    tags = Column(JSON, nullable=False, default=list)
    importance = Column(SmallInteger, nullable=False, default=5)
    tier = Column(String(4), nullable=True, default=None, index=True)  # S/A/B/C
    raw_json = Column(JSON, nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, default=_now_utc)

    # 关系
    cross_refs_as_primary = relationship(
        "NewsCrossRef", foreign_keys="NewsCrossRef.primary_news_id",
        back_populates="primary_news", lazy="selectin",
    )
    cross_refs_as_duplicate = relationship(
        "NewsCrossRef", foreign_keys="NewsCrossRef.duplicate_news_id",
        back_populates="duplicate_news", lazy="selectin",
    )
    moderate_analysis = relationship(
        "ModerateAnalysis", back_populates="news", uselist=False, lazy="selectin",
    )
    deep_analysis = relationship(
        "DeepAnalysis", back_populates="news", uselist=False, lazy="selectin",
    )

    __table_args__ = (
        UniqueConstraint("source_id", "source_item_id", name="uq_source_item"),
        Index("idx_news_published", "published_at"),
        Index("idx_news_importance", "importance", "published_at"),
    )

    def __repr__(self) -> str:
        return f"<NewsItem {self.source_id}:{self.source_item_id} '{self.title[:50]}'>"


# ═══════════════════════════════════════════════════════════════
# 2. news_cross_refs — 去重关系表
# ═══════════════════════════════════════════════════════════════

class NewsCrossRef(Base):
    __tablename__ = "news_cross_refs"

    id = Column(String(36), primary_key=True, default=lambda: str(_new_id()))
    primary_news_id = Column(String(36), ForeignKey("news_items.id", ondelete="CASCADE"), nullable=False, index=True)
    duplicate_news_id = Column(String(36), ForeignKey("news_items.id", ondelete="CASCADE"), nullable=False, index=True)
    similarity_score = Column(Float, nullable=False, default=0.0)
    method = Column(String(16), nullable=False, default="simhash")
    created_at = Column(DateTime(timezone=True), nullable=False, default=_now_utc)

    primary_news = relationship("NewsItem", foreign_keys=[primary_news_id], back_populates="cross_refs_as_primary")
    duplicate_news = relationship("NewsItem", foreign_keys=[duplicate_news_id], back_populates="cross_refs_as_duplicate")

    __table_args__ = (
        UniqueConstraint("primary_news_id", "duplicate_news_id", name="uq_dup_pair"),
        CheckConstraint("primary_news_id <> duplicate_news_id", name="chk_not_same"),
    )


# ═══════════════════════════════════════════════════════════════
# 3. moderate_analysis — Bot 2 中度分析
# ═══════════════════════════════════════════════════════════════

class ModerateAnalysis(Base):
    __tablename__ = "moderate_analysis"

    id = Column(String(36), primary_key=True, default=lambda: str(_new_id()))
    news_id = Column(String(36), ForeignKey("news_items.id", ondelete="CASCADE"), nullable=False, unique=True, index=True)
    key_points = Column(JSON, nullable=False, default=list)
    related_stocks = Column(JSON, nullable=False, default=list)
    related_sectors = Column(JSON, nullable=False, default=list)
    sentiment = Column(String(16), nullable=True)
    summary = Column(Text, nullable=False, default="")
    analyzed_at = Column(DateTime(timezone=True), nullable=False, default=_now_utc)
    model_used = Column(String(64), nullable=False, default="")
    processing_ms = Column(Integer, nullable=False, default=0)

    news = relationship("NewsItem", back_populates="moderate_analysis")


# ═══════════════════════════════════════════════════════════════
# 4. deep_analysis — Bot 3 深度分析
# ═══════════════════════════════════════════════════════════════

class DeepAnalysis(Base):
    __tablename__ = "deep_analysis"

    id = Column(String(36), primary_key=True, default=lambda: str(_new_id()))
    news_id = Column(String(36), ForeignKey("news_items.id", ondelete="CASCADE"), nullable=False, unique=True, index=True)
    market_impact = Column(Text, nullable=False, default="")
    sector_chain = Column(JSON, nullable=False, default=list)
    risk_assessment = Column(Text, nullable=False, default="")
    historical_context = Column(Text, nullable=False, default="")
    trading_suggestion = Column(Text, nullable=False, default="")
    related_news_ids = Column(JSON, nullable=False, default=list)
    analyzed_at = Column(DateTime(timezone=True), nullable=False, default=_now_utc)
    model_used = Column(String(64), nullable=False, default="")
    processing_ms = Column(Integer, nullable=False, default=0)

    news = relationship("NewsItem", back_populates="deep_analysis")


# ═══════════════════════════════════════════════════════════════
# 5. scraping_log — 抓取运行日志
# ═══════════════════════════════════════════════════════════════

class ScrapingLog(Base):
    __tablename__ = "scraping_log"

    id = Column(String(36), primary_key=True, default=lambda: str(_new_id()))
    source_id = Column(String(32), nullable=False, index=True)
    started_at = Column(DateTime(timezone=True), nullable=False)
    ended_at = Column(DateTime(timezone=True), nullable=True)
    items_fetched = Column(Integer, nullable=False, default=0)
    items_new = Column(Integer, nullable=False, default=0)
    items_duplicate = Column(Integer, nullable=False, default=0)
    error_message = Column(Text, nullable=True)
    status = Column(String(16), nullable=False, default="running")

    __table_args__ = (
        Index("idx_scraping_log_source_time", "source_id", "started_at"),
    )


# ═══════════════════════════════════════════════════════════════
# 6. analyst_estimates — 分析师一致预期
# ═══════════════════════════════════════════════════════════════

class AnalystEstimate(Base):
    __tablename__ = "analyst_estimates"

    id = Column(String(36), primary_key=True, default=lambda: str(_new_id()))
    stock_code = Column(String(6), nullable=False, index=True)
    stock_name = Column(String(32), nullable=False)
    forecast_year = Column(SmallInteger, nullable=False)
    year_mark = Column(String(1), nullable=False, default="E")  # A=实际 E=预测
    consensus_eps = Column(Float, nullable=True)
    consensus_bvps = Column(Float, nullable=True)
    consensus_roe = Column(Float, nullable=True)
    consensus_net_profit = Column(Float, nullable=True)
    consensus_revenue = Column(Float, nullable=True)
    rating_score = Column(Float, nullable=True)           # 综合评级分(1-5, 5=强力买入)
    rating_name = Column(String(16), nullable=True)       # 综合评级: 买入/增持/中性
    rating_org_num = Column(SmallInteger, nullable=True)  # 评级机构数
    fetched_at = Column(DateTime(timezone=True), nullable=False, default=_now_utc)

    __table_args__ = (
        UniqueConstraint("stock_code", "forecast_year", name="uq_stock_year"),
        Index("idx_estimate_code", "stock_code"),
    )
