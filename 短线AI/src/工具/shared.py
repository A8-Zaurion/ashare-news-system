"""共享工具 — 避免代码重复。"""
from datetime import timezone, timedelta, datetime, time

BEIJING_TZ = timezone(timedelta(hours=8))


def is_trading_time() -> bool:
    """判断当前是否在A股交易时段（北京时间 9:00-11:30, 13:00-15:30，周一至周五）。"""
    now = datetime.now(BEIJING_TZ)
    if now.weekday() >= 5:
        return False
    t = now.time()
    return (time(9, 0) <= t <= time(11, 30)) or (time(13, 0) <= t <= time(15, 30))


# ══════════════════════════════════════════════════════════════
# v2.9.32：has_stock_tags() / is_actionable() 已删除
# ──────────────────────────────────────────────────────────────
# 原逻辑：「消息必须关联了具体股票代码（tags 里的 stock:）才算可推微信的
# 交易机会」—— 这是"消息直接对股票点名"制度在推送层的体现。
# 左总 2026-09-22 定案完全取消该制度 → 两个函数已无调用点，整段删除。
# 消息是否值得推，现在由「消息分级 S/A/B + 板块受益链」决定，不看是否点名个股。
# ══════════════════════════════════════════════════════════════


def is_buyable_code(code: str) -> bool:
    """判断股票代码是否可以买入。

    v2.10.20（2026-10-08 左总"全 A 股走同一个通道"）：**放开创业板(300/301) / 科创板(688)**，
    只排除北交所(8x/4x)。与 `src/分析/核心/ai_penetration._VALID_CODE` 保持同一口径。
    回滚：把 300/301/688 三行加回来。
    """
    return not (code.startswith("8") or code.startswith("4"))  # 仅排除北交所


def is_trading_time_wide() -> bool:
    """盘中实时：早晨竞价+午间+下午全算（9:15-11:30, 12:55-15:00，周一至周四）。"""
    now = datetime.now(BEIJING_TZ)
    if now.weekday() >= 5:
        return False
    t = now.time()
    return (time(9, 15) <= t <= time(11, 30)) or (time(12, 55) <= t <= time(15, 0))


POSITIVE_WORDS = ["利好", "涨停", "增持", "回购", "业绩增", "中标", "突破", "政策扶持", "签约", "订单", "涨价"]
NEGATIVE_WORDS = ["利空", "跌停", "暴跌", "减持", "处罚", "立案", "退市", "亏损", "暴雷", "崩盘", "违约"]
EXCLUDE_NEWS = ["跌停", "暴跌", "崩盘", "减持", "处罚", "立案", "退市", "亏损", "闪崩"]
