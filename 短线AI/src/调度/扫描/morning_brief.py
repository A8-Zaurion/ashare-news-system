"""盘前简报 — 9:00早盘AI扫描入口（实际逻辑在 closing_scan.push_sab_scan）。

v2.7.6：删除已禁用的盘前简报死代码（fetch_morning_brief/_get_top5_picks/
push_morning_brief/_extract_catalyst_tags 及其中关键词打分/分档路径），
只保留 9:00 早盘扫描入口，避免未来误接线。
"""
from datetime import datetime, timezone, timedelta
from src.工具.logging_config import get_logger

logger = get_logger(__name__)
BEIJING_TZ = timezone(timedelta(hours=8))


async def push_morning_picks(hours: int | None = None, before=None) -> bool:
    """9:00 早盘AI扫描 — 操作方向 + 看好的板块 + 看好的股票 SAB三档。

    v2.7.15：hours 参数透传给 push_sab_scan——补推（睡眠错过9:00后唤醒补发）时
    orchestrator 传隔夜窗口 calc_overnight_hours()，正常 9:00 定时任务不传（默认
    calc_lookback_hours，9:00 时本就等于隔夜窗口）。
    """
    now = datetime.now(BEIJING_TZ)
    if now.weekday() >= 5:
        return False
    from src.调度.扫描.closing_scan import push_sab_scan
    return await push_sab_scan("早盘", hours=hours, before=before)
