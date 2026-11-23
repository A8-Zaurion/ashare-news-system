"""
P7 信号质量过滤器 — 三把刀砍噪音。

7A. 时效检查 — 按交易窗口单一分界线（v2.7.0，上一交易日15:00后一律新鲜）
7B. 落地性 — v2.7.1 移交 AI 六问语义判断（v2.7.6-C 已删关键词规则）
7C. 预期轨迹 — 消息前3天涨幅>15%→"买预期卖事实"直接拦截（v2.7.54：取消警告机制）
7D. 市场温度 — v2.7.10 已删除（用户：没必要）

三刀综合评分 → 决定是否推微信。

用法:
    from src.分析.质控.signal_quality import check_signal_quality
    result = await check_signal_quality(title, content, tags, published_at, stock_codes)
    if result["passed"]:
        # 推微信
    else:
        # 仅桌面通报
"""

import re
import asyncio
import json
from datetime import datetime, timezone, timedelta
from typing import Any

from src.工具.http_client import curl_get_json, curl_get
from src.工具.shared import BEIJING_TZ
from src.工具.logging_config import get_logger

logger = get_logger(__name__)

# ══════════════════════════════════════════════════════════════════════════════
# 7A: 时效检查（v2.7.0 重写：按交易窗口，不按分钟衰减）
# ══════════════════════════════════════════════════════════════════════════════
# 背景（用户2026-08-25确认）：选股只在 9:00/9:20/9:30 跑，9:30 后不再选股。
# 选股用的全是隔夜消息（上一交易日15:00收盘后→今早），对9:30来说全部一样新鲜，
# 按"距现在X分钟"衰减毫无意义（旧规则15/30分钟阈值会把隔夜消息全判过期）。
# 新规则：消息发布晚于"上一交易日15:00" → 一律新鲜（满分）；早于 → 过期。

# 时效阈值（分钟）—— 保留常量但不再用于分钟衰减判定（兼容旧调用方）
FRESH_THRESHOLD = 15       # 保留：旧接口兼容
STALE_THRESHOLD = 30       # 保留：旧接口兼容


def _minutes_ago(published_at: datetime | None) -> float:
    """计算消息发布了多少分钟。无法解析返回999（视为过期）。"""
    if published_at is None:
        return 999.0
    now = datetime.now(timezone.utc)
    if published_at.tzinfo is None:
        # v2.7.90：published_at 存的是【北京时间】(naive)，须按北京时间解释后再转 UTC。
        # 旧写法 replace(tzinfo=timezone.utc) 等于凭空 +8 小时 → 旧闻被误判"新鲜"、minutes_ago 少算 480 分钟。
        published_at = published_at.replace(tzinfo=BEIJING_TZ).astimezone(timezone.utc)
    return (now - published_at).total_seconds() / 60.0


def _fresh_window_start() -> datetime:
    """"新鲜"分界线：上一交易日 15:00 收盘（北京时间 → UTC）。

    用户2026-08-25确认：选股只在 9:00/9:20/9:30 跑，用的全是隔夜消息，
    只要"晚于上一交易日收盘"发布的消息一律新鲜，不分先后、不做分钟衰减。
    单一分界线，与当前几点无关：晚于它 = 隔夜/最新批次（新鲜）；早于它 = 昨日盘中旧闻（过期）。
    """
    from datetime import datetime as _dt, timedelta as _td
    from src.工具.trading_window import prev_trading_day
    now_bj = _dt.now(BEIJING_TZ)
    today0 = now_bj.replace(hour=0, minute=0, second=0, microsecond=0)
    pd = prev_trading_day(today0)
    start_bj = pd + _td(minutes=900)  # 上一交易日 15:00
    return start_bj.astimezone(timezone.utc)


def check_timeliness(published_at: datetime | None) -> dict:
    """7A 时效检查 — v2.7.0 按交易窗口判断，不做分钟衰减。

    选股只用隔夜消息（上一交易日15:00后→今早9:30），这批消息一律"新鲜"；
    早于窗口起点的（昨日的盘中旧闻/更早）判"过期"。

    Returns:
        {
            "passed": bool,
            "score": float,       # 1.0=新鲜, 0.0=过期（不再有0.5减半）
            "minutes_ago": float,
            "verdict": str,        # "新鲜" | "过期"
            "action": str,         # "正常推送" | "仅通报"
        }
    """
    if published_at is None:
        return {
            "passed": False, "score": 0.0, "minutes_ago": 999.0,
            "verdict": "过期", "action": "仅通报",
            "detail": "发布时间未知 — 无法判定时效",
        }
    if published_at.tzinfo is None:
        # v2.7.90：published_at 存的是【北京时间】(naive)，须按北京时间解释后再转 UTC。
        # 旧写法 replace(tzinfo=timezone.utc) 等于凭空 +8 小时 → 旧闻被误判"新鲜"、minutes_ago 少算 480 分钟。
        published_at = published_at.replace(tzinfo=BEIJING_TZ).astimezone(timezone.utc)

    mins = _minutes_ago(published_at)
    if published_at >= _fresh_window_start():
        return {
            "passed": True, "score": 1.0, "minutes_ago": mins,
            "verdict": "新鲜", "action": "正常推送",
            "detail": "隔夜/当日最新消息 — 时效优秀 ✅（选股窗口内一律新鲜，不做分钟衰减）",
        }
    else:
        return {
            "passed": False, "score": 0.0, "minutes_ago": mins,
            "verdict": "过期", "action": "仅通报",
            "detail": "早于上一交易日收盘 — 已过期，仅通报不推操作方案 ❌",
        }


# ══════════════════════════════════════════════════════════════════════════════
# 7B: 落地性 — ⚠️ v2.7.6 已彻底删除（v2.7.1 移交 AI 六问语义判断后成为死代码）
# 落地性（首次vs兑现/利好出尽）由 ai_penetration.py 六问穿透语义判断；
# 原 check_concreteness / FENG_KEYWORDS / LUODI_KEYWORDS / QUANTIFIABLE_PATTERNS
# 关键词吹风/落地规则已删除，避免未来被误接线。
# ══════════════════════════════════════════════════════════════════════════════


# ══════════════════════════════════════════════════════════════════════════════
# 7C: 预期轨迹检查
# ══════════════════════════════════════════════════════════════════════════════

TRAJECTORY_LOOKBACK = 3          # 回看天数
TRAJECTORY_LIMIT_PCT = 15.0      # 涨幅>15%直接拦截（v2.7.54：取消警告机制，>15%硬拦，≤15%无所谓）


def _secid(code: str) -> str:
    """股票代码转东方财富 secid 格式。"""
    if code.startswith("6"):
        return f"1.{code}"
    return f"0.{code}"


async def _fetch_kline_3d_tx(code: str) -> list[dict]:
    """腾讯日K备用源（v2.7.25：东财K线接口整体故障时自动切换，2026-08-28实测可用）。"""
    prefix = "sh" if code.startswith("6") else "sz"
    url = (
        f"https://web.ifzq.gtimg.cn/appstock/app/fqkline/get"
        f"?param={prefix}{code},day,,,6,qfq"
    )
    try:
        data = await curl_get_json(url, timeout=8)
        node = (data or {}).get("data", {}).get(f"{prefix}{code}", {})
        klines = node.get("qfqday") or node.get("day") or []
        result = []
        for line in klines:
            # 腾讯K线每行: [0]date [1]open [2]close [3]high [4]low [5]volume
            if len(line) >= 6:
                result.append({
                    "date": line[0],
                    "open": float(line[1]),
                    "close": float(line[2]),
                    "high": float(line[3]),
                    "low": float(line[4]),
                    "volume": float(line[5]),
                })
        return result
    except Exception as e:
        logger.warning(f"[trajectory] 腾讯K线 {code} 失败: {e}")
        return []


async def _fetch_kline_3d_sina(code: str) -> list[dict]:
    """新浪日K备用源（v2.7.27：腾讯接口被 WAF 拦 501 时第三源，2026-08-29 实测可用）。

    腾讯 web.ifzq.gtimg.cn 于 2026-08-29 起返回 501（WAF 拦截）——v2.7.25 的备用源
    也会失效，必须再加新浪兜底，否则"数据不足→静默放行"的老问题会复发。
    """
    prefix = "sh" if code.startswith("6") else "sz"
    url = (
        f"https://quotes.sina.cn/cn/api/jsonp_v2.php/var%20{prefix}{code}_30_1700000000="
        f"/CN_MarketDataService.getKLineData?symbol={prefix}{code}&scale=240&ma=no&datalen=40"
    )
    try:
        _, text = await curl_get(url, timeout=8, referer="https://finance.sina.com.cn/")
        if not text:
            raise ValueError("sina kline empty")
        # JSONP 数组：var xxx=([{...},{...}])
        start = text.find("([")
        end = text.rfind("])")
        if start < 0 or end <= start:
            raise ValueError("sina kline parse fail")
        arr = json.loads(text[start + 1:end + 1])
        result = []
        for line in arr:
            # 新浪K线每行: {"day":..,"open":..,"close":..,"high":..,"low":..,"volume":..}
            result.append({
                "date": str(line.get("day", "")),
                "open": float(line.get("open", 0) or 0),
                "close": float(line.get("close", 0) or 0),
                "high": float(line.get("high", 0) or 0),
                "low": float(line.get("low", 0) or 0),
                "volume": float(line.get("volume", 0) or 0),
            })
        if not result:
            raise ValueError("sina kline no rows")
        return result
    except Exception as e:
        logger.warning(f"[trajectory] 新浪K线 {code} 失败: {e}")
        return []


async def _fetch_kline_3d(code: str) -> list[dict]:
    """拉取最近5个交易日K线（覆盖3天回看+容错）。

    v2.7.25: 东财 push2his 接口整体故障（RemoteDisconnected，2026-08-28 实测全量失败）
    时自动切腾讯备用源——此前失败静默放行导致"3日>15%拦截"规则失效，连续涨停股漏推。
    v2.7.27: 腾讯 2026-08-29 起被 WAF 拦 501，再切新浪第三源——三源都失败才算"数据不足"。
    """
    url = (
        f"https://push2his.eastmoney.com/api/qt/stock/kline/get"
        f"?secid={_secid(code)}&fields1=f1,f2,f3,f4,f5,f6"
        f"&fields2=f51,f52,f53,f54,f55,f56,f57"
        f"&klt=101&fqt=1&lmt=5"
    )
    try:
        data = await curl_get_json(url, timeout=8, referer="https://www.eastmoney.com/")
        # 东财失败/返回空 → 走备用源（不静默放行）
        if data is None or not (data.get("data") or {}).get("klines"):
            raise ValueError("eastmoney klines empty")
        klines = data["data"]["klines"]
        result = []
        for line in klines:
            parts = line.split(",")
            if len(parts) >= 3:
                result.append({
                    "date": parts[0],
                    "open": float(parts[1]),
                    "close": float(parts[2]),
                    "high": float(parts[3]),
                    "low": float(parts[4]),
                    "volume": float(parts[5]),
                })
        if not result:
            raise ValueError("eastmoney klines no rows")
        return result
    except Exception as e:
        logger.warning(f"[trajectory] 东财K线 {code} 失败: {e}，切腾讯备用源")
        tx = await _fetch_kline_3d_tx(code)
        if tx:
            return tx
        logger.warning(f"[trajectory] 腾讯K线 {code} 也失败，切新浪备用源")
        return await _fetch_kline_3d_sina(code)


async def check_price_trajectory(codes: list[str], max_codes: int = 20) -> dict[str, dict]:
    """7C 预期轨迹检查 — 消息前3天涨幅是否异常。

    如果消息出来之前已经大涨 → "买预期卖事实"风险 → 接盘警告。

    Args:
        codes: 股票代码列表
        max_codes: 最多检查数量（默认20；AI六问穿透需要全量候选，S级检查通常几只）

    Returns:
        {code: {"passed": bool, "pct_3d": float, "verdict": str, "detail": str}}
    """
    if not codes:
        return {}

    results = {}
    for code in codes[:max_codes]:  # 最多查 max_codes 只
        klines = await _fetch_kline_3d(code)
        if len(klines) < 3:
            results[code] = {
                "passed": True, "pct_3d": 0, "verdict": "数据不足",
                "detail": "⚠️K线获取失败（东财+腾讯+新浪均异常），抢跑风险未知——注意连续涨停可能",
            }
            continue

        # 取最近3根K线（排除今天，因为消息可能今天才出）
        recent = klines[-4:-1] if len(klines) >= 4 else klines[-3:]
        if len(recent) < 2:
            results[code] = {
                "passed": True, "pct_3d": 0, "verdict": "数据不足",
                "detail": "历史K线不足，跳过轨迹检查",
            }
            continue

        first_close = recent[0]["close"]
        last_close = recent[-1]["close"]
        if first_close <= 0:
            results[code] = {
                "passed": True, "pct_3d": 0, "verdict": "数据异常",
                "detail": "价格数据异常，跳过",
            }
            continue

        pct_3d = (last_close - first_close) / first_close * 100

        if pct_3d > TRAJECTORY_LIMIT_PCT:
            verdict = "拦截"
            passed = False
            icon = "🔴"
        else:
            verdict = "正常"
            passed = True
            icon = "✅"

        results[code] = {
            "passed": passed,
            "pct_3d": round(pct_3d, 2),
            "verdict": verdict,
            "detail": f"{icon} 近3日涨幅 {pct_3d:+.2f}% — {verdict}" +
                      ("：超15%买预期卖事实，直接拦截" if not passed else ""),
        }

    return results


# ══════════════════════════════════════════════════════════════════════════════
# 综合检查
# ══════════════════════════════════════════════════════════════════════════════

async def check_signal_quality(
    title: str,
    content: str = "",
    tags: list[str] | None = None,
    published_at: datetime | None = None,
    stock_codes: list[str] | None = None,
    tier: str = "",
) -> dict:
    """四刀综合信号质量检查。

    Args:
        title: 消息标题
        content: 消息正文
        tags: 消息标签
        published_at: 发布时间
        stock_codes: 关联股票代码列表
        tier: 消息分级 S/A/B/C

    Returns:
        {
            "passed": bool,           # 综合是否通过
            "total_score": float,     # 0.0-3.0
            "verdict": str,           # "推微信" | "仅桌面通报" | "不推"
            "filters": {
                "timeliness": {...},
                "concreteness": {...},
                "trajectory": {...},
            },
            "summary": str,           # 一句话总结
        }
    """
    if tags is None:
        tags = []
    if stock_codes is None:
        stock_codes = []

    # 提取消息中的股票代码
    codes_from_tags = [t[6:] for t in tags if t.startswith("stock:")]
    # 也尝试从内容中用正则提取
    codes_from_text = re.findall(r'\b([36]\d{5}|0\d{5})\b', title + (content or "")[:500])
    all_codes = list(set(codes_from_tags + codes_from_text))

    # ── 7A 时效性 ──
    timeliness = check_timeliness(published_at)

    # ── 7B 落地性：v2.7.1 起移交 AI 六问语义判断，规则层不再评分（保留中性占位保返回结构） ──
    concreteness = {"passed": True, "score": 1.0, "verdict": "AI语义判断", "detail": "落地性由AI六问判断（首次vs兑现）"}

    # ── 7C 预期轨迹（有股票代码才检查） ──
    trajectory = {}
    if all_codes:
        trajectory = await check_price_trajectory(all_codes)
    trajectory_passed = all(
        v.get("passed", True) for v in trajectory.values()
    ) if trajectory else True
    trajectory_verdicts = [
        v.get("verdict", "") for v in trajectory.values() if v.get("verdict")
    ]

    # ── 综合评分（三把刀都针对单条消息本身，不依赖第二源）──
    scores = [
        timeliness["score"],
        concreteness["score"],
        1.0 if trajectory_passed else 0.0,
    ]
    total_score = sum(scores)

    # ── 判定 ──
    # S级政策消息：时效和落地性可以宽松（政策=最高优先级）
    is_policy = any("政策" in t for t in tags) or tier == "S"

    if is_policy:
        # 政策消息只要时效过关就推（落地性由AI六问语义判断）
        if timeliness["passed"] or timeliness["score"] >= 0.5:
            passed = True
            verdict = "推微信"
        else:
            passed = False
            verdict = "仅桌面通报"
    else:
        # 非政策消息：总分>=2.5才推微信
        if total_score >= 2.5 and timeliness["passed"] and trajectory_passed:
            passed = True
            verdict = "推微信"
        elif total_score >= 1.5:
            passed = False
            verdict = "仅桌面通报"
        else:
            passed = False
            verdict = "不推"

    # ── 一句话总结 ──
    fail_reasons = []
    if not timeliness["passed"]:
        fail_reasons.append(f"时效过期({timeliness['minutes_ago']:.0f}分钟)")
    if not trajectory_passed:
        codes_warn = [c for c, v in trajectory.items() if not v.get("passed")]
        fail_reasons.append(f"股价已抢跑({','.join(codes_warn[:3])})")

    if passed:
        summary = f"✅ 信号质量通过 (总分{total_score:.1f}/3.0) — {verdict}"
    else:
        summary = f"⚠️ 信号质量不通过 (总分{total_score:.1f}/3.0) — {'; '.join(fail_reasons)} — {verdict}"

    return {
        "passed": passed,
        "total_score": round(total_score, 1),
        "verdict": verdict,
        "filters": {
            "timeliness": timeliness,
            "concreteness": concreteness,
            "trajectory": trajectory,
        },
        "summary": summary,
    }


def format_quality_summary(result: dict) -> str:
    """格式化信号质量结果为推送用的简短字符串。"""
    if not result:
        return ""

    f = result.get("filters", {})
    lines = ["📋 信号质量:"]

    t = f.get("timeliness", {})
    if t:
        lines.append(f"  ⏱️ {t.get('detail', '')}")

    c = f.get("concreteness", {})
    if c:
        lines.append(f"  📝 {c.get('detail', '')}")

    traj = f.get("trajectory", {})
    if traj:
        for code, v in traj.items():
            lines.append(f"  📈 {v.get('detail', '')}")

    lines.append(f"  → {result.get('summary', '')}")

    return "\n".join(lines)
