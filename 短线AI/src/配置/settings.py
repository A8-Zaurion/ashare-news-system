from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict

class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(Path(__file__).parent / "secrets.env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    DATABASE_URL: str = "sqlite+aiosqlite:///src/存储/ashare_news.db"
    REDIS_URL: str = "redis://localhost:6379/0"

    # PushPlus 推送 (微信) —— 密钥从同目录 secrets.env 读取（该文件不入库）
    PUSHPLUS_TOKEN: str = ""
    # Server酱 (备选) —— 同上
    SERVERCHAN_SENDKEY: str = ""

    # 企业微信（待接入）
    WECOM_BOT_RAW_URL: str = ""
    WECOM_BOT_ANALYSIS_URL: str = ""
    WECOM_BOT_DEEP_URL: str = ""

    # DeepSeek AI —— 密钥从同目录 secrets.env 读取（该文件不入库）
    LLM_API_KEY: str = ""
    LLM_BASE_URL: str = "https://api.deepseek.com/v1"
    LLM_MODEL_MODERATE: str = "deepseek-chat"
    LLM_MODEL_DEEP: str = "deepseek-reasoner"
    LLM_MAX_TOKENS_MODERATE: int = 1024
    LLM_MAX_TOKENS_DEEP: int = 4096

    # ── v2.10.36（2026-10-12 左总："早上全部交给你，不要用任何 DeepSeek 的额度"）──
    # 早盘**选股链路**禁用 DeepSeek：
    #   · 命中 AI 预计算（.ai_precomputed.json）→ 零调用（正常路径）
    #   · 未命中 → 直接拦截，**绝不调 API**（宁可当天少票/无票，也不烧 DeepSeek）
    # 只拦"选股链路模块"（初筛/精读/受益链/六问/板块推荐/深筛/收盘扫描）；
    # 采集打标签（分析.质控 moderate/deep）与盘后复盘/胜率**不受影响**，照常用 DeepSeek。
    #
    # 🔴 v2.10.76（2026-10-18 左总："这个删了呀，我已经做了新系统了"）：
    #   **默认关闭**。新系统是人工驱动：09:15 定时全量扫描已停（orchestrator
    #   `MORNING_SCAN_ENABLED=False`），选股只由"看板入选 + 🔗分析"触发，
    #   已经不存在"早盘自动跑选股链路"这个拦截对象了。
    #   闸门留着反而会拦你自己点出来的票（如早盘打开看板时板块推荐打分）。
    #   回滚：改回 True —— 恢复"08:00~09:40 自动链路一律不调 DeepSeek"的旧行为。
    MORNING_LLM_BLOCK: bool = False         # 总开关（True = 恢复早盘硬拦）
    MORNING_BLOCK_START: str = "08:00"      # 起（含，北京本地时间 HH:MM）
    MORNING_BLOCK_END: str = "09:40"        # 止（含）
    
    TRADING_HOURS_ONLY: bool = False
    POLL_JITTER_PCT: float = 0.15
    API_HOST: str = "0.0.0.0"
    API_PORT: int = 8000
    LOG_LEVEL: str = "INFO"
    LOG_DIR: str = str(Path(__file__).parent.parent.parent / "日志")
    DEDUP_SIMILARITY_WINDOW_MINUTES: int = 60
    DEDUP_HAMMING_DISTANCE: int = 3
    IMPORTANCE_THRESHOLD_MODERATE: int = 5
    IMPORTANCE_THRESHOLD_DEEP: int = 8

settings = Settings()