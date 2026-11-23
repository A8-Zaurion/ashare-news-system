"""
共享交易时间窗口计算 — 看板与微信推送统一的消息回看窗口。

前端 dashboard.py / news_board.py 原用 JS calcHours() 动态计算"回看多少小时"，
本模块用 Python 1:1 复刻同一逻辑，让看板接口（recommendations/hot_sectors/morning_picks）
与微信推送（9:00早盘扫描/9:30确认，v2.7.13 已删9:20竞价）在同一时刻使用完全相同的窗口，
保证两端推荐完全一致。

窗口规则（与前端 calcHours 一致）：
- 盘中 10:00 后：从今日 9:30 起算
- 盘中 9:30-10:00：从上一交易日 15:00 起算
- 非盘中但交易日已过 15:00：从今日 9:30 起算
- 其他（盘前/休市/节假日）：从上一交易日 15:00 起算

节假日优先读 src/配置/trading_calendar.json（与消息看板一致），
缺失时回退到硬编码 2026 列表（与短线看板 dashboard.py 一致）。
"""

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

BEIJING_TZ = timezone(timedelta(hours=8))

# 回退节假日（与 dashboard.py 硬编码 HOLIDAYS 同步）
_FALLBACK_HOLIDAYS = {
    '2026-01-01', '2026-01-02',
    '2026-02-16', '2026-02-17', '2026-02-18', '2026-02-19', '2026-02-20',
    '2026-04-06',
    '2026-05-01', '2026-05-04', '2026-05-05',
    '2026-06-22',
    '2026-10-01', '2026-10-02', '2026-10-05', '2026-10-06', '2026-10-07',
}

_holidays_cache: set | None = None


def _load_holidays() -> set:
    """加载节假日集合（优先 trading_calendar.json，回退硬编码）。"""
    global _holidays_cache
    if _holidays_cache is not None:
        return _holidays_cache

    cal_file = Path(__file__).resolve().parent.parent / "配置" / "trading_calendar.json"
    holidays = set(_FALLBACK_HOLIDAYS)
    if cal_file.exists():
        try:
            cal = json.loads(cal_file.read_text(encoding="utf-8"))
            gathered = []
            for year_dates in (cal.get("holidays") or {}).values():
                gathered.extend(year_dates)
            if gathered:
                holidays = set(gathered)
        except Exception:
            pass
    _holidays_cache = holidays
    return holidays


def is_trading_day(d: datetime) -> bool:
    """判断日期是否为交易日（周一~周五且非节假日）。d 为北京时间当天任意时刻。"""
    if d.weekday() >= 5:  # 周六=5 周日=6
        return False
    return d.strftime("%Y-%m-%d") not in _load_holidays()


def prev_trading_day(d: datetime) -> datetime:
    """返回 d 之前最近的交易日（d 为北京当天0点）。"""
    p = d - timedelta(days=1)
    while not is_trading_day(p):
        p -= timedelta(days=1)
    return p


def window_start(now_bj: datetime | None = None) -> datetime:
    """窗口的【精确起点】（naive 北京时间，与 calc_lookback_hours 同规则但不取整）。

    v2.9.12（2026-09-21 实测事故）：取数原来统一用 `now - timedelta(hours=calc_lookback_hours())`，
    而 hours 是 **ceil 向上取整** 的 → 起点会比规则起点**提前最多 59 分钟**。
    当天实测：窗口本应从【周五 15:00】起，实际从 **14:01** 起，
    多含 5 条周五盘中的过时消息（14:29~14:52，当天已反应过），
    而且这 5 条**真的被 AI 挑进了候选池**（占 60 条名额的 8%）。
    → 凡"取数窗口"都应改用本函数拿精确起点，不要再用 hours 反算。

    返回 naive（无 tzinfo），因为消息库的 published_at 就是 naive 北京时间。
    """
    now = now_bj or datetime.now(BEIJING_TZ)
    mins = now.hour * 60 + now.minute
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    today_trading = is_trading_day(today)
    in_trading = today_trading and ((570 <= mins < 690) or (780 <= mins < 900))

    if in_trading and mins >= 600:
        # 10:00后：从今日9:30起算（正常盘中窗口）
        start = today + timedelta(minutes=570)
    elif in_trading and mins < 600:
        # 开盘后30分钟内：延长到上一交易日收盘，覆盖盘前/周末消息
        start = prev_trading_day(today) + timedelta(minutes=900)
    elif today_trading and mins >= 900:
        # 🔴 v2.10.90（2026-10-19 左总"收盘了以后就要开始选下一日的消息了，
        #   为什么还要保留上一日的消息"）：
        #   **收盘后（15:00 起）窗口应从【今日 15:00】**，不是今日 9:30。
        #   原写 570（9:30）⇒ 盘后窗口含当天全部消息（23 点时长达 14 小时），
        #   早上已处理过的消息一直堆在看板上。改成 900 后：盘后只看收盘后的新消息（=选明天的）。
        start = today + timedelta(minutes=900)
    else:
        # 盘前/休市/节假日 → 从上一个交易日15:00开始
        start = prev_trading_day(today) + timedelta(minutes=900)

    return start.replace(tzinfo=None)


def calc_lookback_hours(now_bj: datetime | None = None) -> int:
    """计算当前时刻应回看的小时数（与前端 JS calcHours() 逐分支一致）。

    参数 now_bj 为北京时间；缺省用当前北京时间。
    v2.9.12：改为复用 window_start()，保证"小时数"与"精确起点"永不脱节
    （返回值语义不变，仍是 ceil 向上取整）。
    """
    now = now_bj or datetime.now(BEIJING_TZ)
    start = window_start(now)
    diff_seconds = (now.replace(tzinfo=None) - start).total_seconds()
    h = int(-(-diff_seconds // 3600))  # ceil 小时
    return max(1, min(h, 720))


def resolve_after(hours: int | None = None) -> datetime:
    """**给"取数"用的窗口起点**（naive 北京时间）—— v2.9.12。

    规则：
      · hours 为 None，或与当前默认窗口（calc_lookback_hours）相等
        → 返回**精确起点** `window_start()`（不再用 hours 反算，避免 ceil 取整
          把起点提前最多 59 分钟、放进已反应过的过时消息）
      · 否则（补推等显式指定不同窗口，如 calc_overnight_hours）
        → 按 `now - hours` 反算（保持原行为）

    用法：把 `after=datetime.now(...) - timedelta(hours=hours)` 换成 `after=resolve_after(hours)`。
    """
    now = datetime.now(BEIJING_TZ)
    if hours is None:
        return window_start(now)
    try:
        if hours == calc_lookback_hours(now):
            return window_start(now)
    except Exception:
        pass
    return (now - timedelta(hours=hours)).replace(tzinfo=None)


def calc_overnight_hours(now_bj: datetime | None = None) -> int:
    """隔夜窗口小时数：上一交易日 15:00 收盘 → 现在（v2.7.15 补推专用）。

    与 calc_lookback_hours 的区别：后者按"当前时刻"动态算窗口（10:00 后盘中
    会缩成今日 9:30 起的 1 小时）；而**补推的语义是补发 9:00/9:30 的早盘扫描**，
    早盘扫描的窗口固定是"上一交易日 15:00 收盘后"的隔夜消息。睡眠错过 9:00 后
    唤醒补推若用盘中窗口，隔夜消息会被全部排除（8/27 实测：候选从 77 只掉到 3 只，
    S/A 全没）。任何时刻补推都用本函数保证隔夜消息完整覆盖。
    """
    now = now_bj or datetime.now(BEIJING_TZ)
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    pd = prev_trading_day(today)
    start = pd + timedelta(minutes=900)  # 上一交易日 15:00
    diff_seconds = (now - start).total_seconds()
    h = int(-(-diff_seconds // 3600))  # ceil 小时
    return max(1, min(h, 720))


def overnight_cutoff_utc(now_bj: datetime | None = None) -> datetime:
    """早盘扫描窗口的上界：今天 9:00（北京时间）对应的 UTC datetime。

    语义：早盘扫描只看"上一交易日 15:00 → 今天 9:00"的隔夜消息，盘中（9:00 之后）
    消息一律不进选股（用户硬要求："我只看昨交易日15点到9点，不要盘中消息"）。
    正常 9:00 定时任务跑时本值≈now；补推（晚开机）时用它把窗口截止在 9:00，
    避免把 9:00 后已发酵的盘中消息并进早盘选股。
    """
    now = now_bj or datetime.now(BEIJING_TZ)
    cutoff_bj = now.replace(hour=9, minute=0, second=0, microsecond=0)
    return cutoff_bj.astimezone(timezone.utc)


def overnight_start_utc(now_bj: datetime | None = None) -> datetime:
    """早盘扫描窗口的下界：上一交易日 15:00（北京时间）对应的 UTC datetime。"""
    now = now_bj or datetime.now(BEIJING_TZ)
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    pd = prev_trading_day(today)
    start_bj = pd + timedelta(minutes=900)
    return start_bj.astimezone(timezone.utc)
