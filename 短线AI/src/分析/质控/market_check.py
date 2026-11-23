"""
盘口确认 — 推送前检查市场资金是否真的在认可消息。

用东方财富push2免费API，对推荐股票做4项检查：
1. 量比 > 1.5     — 成交量显著放大
2. 买盘 > 卖盘     — 买方力量占优
3. 大单净流入       — 主力资金在买
4. 涨幅 0%~5%      — 不是已涨完也不是在跌

通过 → 推微信（带盘口确认标记）
失败 → 仅桌面显示，不推微信
非交易时段 → 跳过检查
"""

from datetime import datetime
from typing import Any

from src.工具.http_client import curl_get_json
from src.工具.shared import is_trading_time, BEIJING_TZ
from src.工具.logging_config import get_logger

logger = get_logger(__name__)

# 盘口检查阈值
VOLUME_RATIO_MIN = 1.5       # 量比最低
BUY_SELL_RATIO_MIN = 0.8    # 买盘/卖盘比最低（买盘可以略少于卖盘，但差距不能太大）
MAIN_NET_INFLOW_MIN = 0     # 主力净流入最低（万），大于0说明主力在买
CHANGE_MIN = 0.0             # 最低涨幅（不能跌）
CHANGE_MAX = 3.0             # 最高涨幅（>3%可能利好已兑现，防追高）


def _secid(code: str) -> str:
    """股票代码转push2 secid格式。"""
    if code.startswith("6"):
        return f"1.{code}"
    return f"0.{code}"


async def _fetch_realtime(code: str) -> dict[str, Any]:
    """从push2获取单只股票的实时盘口数据。"""
    # 基础行情 + 资金流向
    fields = (
        "f43,f44,f45,f46,f47,f48,f50,f57,f58,f60,"
        "f62,f64,f66,f69,f72,"
        "f116,f117,f167,f168,f169,f170,f171"
    )
    url = (
        f"https://push2.eastmoney.com/api/qt/stock/get"
        f"?secid={_secid(code)}&fields={fields}"
    )
    try:
        data = await curl_get_json(url, timeout=8, referer="https://www.eastmoney.com/")
        return data.get("data", {}) or {}
    except Exception as e:
        logger.warning(f"[market_check] fetch {code} failed: {e}")
        return {}


async def _fetch_depth(code: str) -> dict[str, Any]:
    """从push2获取5档买卖盘口。"""
    # f19-f28: buy1-buy5, f29-f38: sell1-sell5
    fields = ",".join(f"f{i}" for i in range(19, 39))
    url = (
        f"https://push2.eastmoney.com/api/qt/stock/get"
        f"?secid={_secid(code)}&fields={fields}"
    )
    try:
        data = await curl_get_json(url, timeout=8, referer="https://www.eastmoney.com/")
        return data.get("data", {}) or {}
    except Exception:
        return {}


async def check_stock(code: str) -> dict:
    """单只股票的盘口确认检查。

    Returns:
        {
            "code": str,
            "name": str,
            "price": float,
            "change_pct": float,
            "passed": bool,
            "signals": [{"name": str, "passed": bool, "detail": str}, ...],
            "summary": str,
            "skip_reason": str | None,  # 非空表示跳过了检查
        }
    """
    # ── 非交易时段跳过 ──
    if not is_trading_time():
        return {
            "code": code, "name": "", "price": 0, "change_pct": 0,
            "passed": True,  # 非交易时段不做盘口确认，默认通过
            "signals": [],
            "summary": "非交易时段，跳过盘口确认",
            "skip_reason": "非交易时段",
        }

    # ── 获取实时数据 ──
    rt = await _fetch_realtime(code)
    if not rt:
        return {
            "code": code, "name": "", "price": 0, "change_pct": 0,
            "passed": False,
            "signals": [],
            "summary": "⚠️ 无法获取实时数据",
            "skip_reason": "数据获取失败",
        }

    name = str(rt.get("f58", ""))
    price = (rt.get("f43", 0) or 0) / 100
    change_pct = (rt.get("f170", 0) or 0) / 100
    volume_ratio = (rt.get("f50", 0) or 0) / 100  # 量比
    main_net_inflow = (rt.get("f62", 0) or 0)       # 主力净流入(万)

    # ── 获取买卖盘口 ──
    depth = await _fetch_depth(code)

    # 计算买盘总量和卖盘总量（5档）
    total_buy_vol = 0
    total_sell_vol = 0
    for i in range(5):
        buy_vol = depth.get(f"f{20 + i*2}", 0) or 0  # f20, f22, f24, f26, f28
        sell_vol = depth.get(f"f{32 + i*2}", 0) or 0  # f32, f34, f36, f38
        total_buy_vol += buy_vol
        total_sell_vol += sell_vol

    buy_sell_ratio = total_buy_vol / max(total_sell_vol, 1)

    # ── 4项信号 ──
    signals = []

    # 1. 量比
    vol_ok = volume_ratio >= VOLUME_RATIO_MIN
    signals.append({
        "name": "量能",
        "passed": vol_ok,
        "detail": f"量比={volume_ratio:.2f}{'✅' if vol_ok else '❌ 不足'}",
    })

    # 2. 买卖盘比
    bs_ok = buy_sell_ratio >= BUY_SELL_RATIO_MIN
    signals.append({
        "name": "盘口",
        "passed": bs_ok,
        "detail": f"买/卖={buy_sell_ratio:.2f}{'✅' if bs_ok else '❌ 卖盘偏重'}",
    })

    # 3. 主力资金
    main_ok = main_net_inflow >= MAIN_NET_INFLOW_MIN
    sign = "流入" if main_net_inflow >= 0 else "流出"
    signals.append({
        "name": "主力",
        "passed": main_ok,
        "detail": f"主力{sign}{abs(main_net_inflow):.0f}万{'✅' if main_ok else '❌ 主力流出'}",
    })

    # 4. 涨幅适中 — 分段：0-3%=最佳，3-5%=偏高(防利好兑现)，>5%=危险
    change_ok = CHANGE_MIN <= change_pct <= CHANGE_MAX
    if change_pct <= 3.0:
        change_label = "✅ 最佳"
    elif change_pct <= 5.0:
        change_label = "⚠️ 偏高(防利好兑现)"
        change_ok = False  # 3-5%不通过，防止追高
    else:
        change_label = "❌ 太高"
    signals.append({
        "name": "涨幅",
        "passed": change_ok,
        "detail": f"{change_pct:+.2f}% {change_label}",
    })

    # ── 综合判断：至少3/4通过 ──
    passed_count = sum(1 for s in signals if s["passed"])
    all_passed = passed_count >= 3

    # 生成摘要
    status = "✅ 盘口确认" if all_passed else f"⚠️ 盘口未确认 ({passed_count}/4)"
    signal_detail = " | ".join(s["detail"] for s in signals)
    summary = f"{name}({code}) {price:.2f} {status}\n{signal_detail}"

    return {
        "code": code,
        "name": name,
        "price": price,
        "change_pct": change_pct,
        "passed": all_passed,
        "signals": signals,
        "summary": summary,
        "skip_reason": None,
    }


async def check_stocks(codes: list[str]) -> dict[str, dict]:
    """批量盘口确认检查。"""
    import asyncio

    if not codes:
        return {}

    # 并发检查（限制并发数）
    sem = asyncio.Semaphore(5)

    async def _check_one(code: str) -> dict:
        async with sem:
            return await check_stock(code)

    tasks = [_check_one(c) for c in codes]
    results = await asyncio.gather(*tasks)

    return {r["code"]: r for r in results}


def is_market_confirming(result: dict) -> bool:
    """盘口是否确认通过。"""
    return result.get("passed", False)


def format_market_check_summary(results: dict[str, dict]) -> str:
    """格式化批量盘口检查结果为一句话总结。"""
    if not results:
        return ""

    passed = [r for r in results.values() if r.get("passed")]
    failed = [r for r in results.values() if not r.get("passed") and not r.get("skip_reason")]

    parts = []
    if passed:
        names = ", ".join(r.get("name", r["code"]) for r in passed)
        parts.append(f"✅ 盘口确认: {names}")
    if failed:
        names = ", ".join(r.get("name", r["code"]) for r in failed)
        parts.append(f"⚠️ 盘口未确认: {names} (仅桌面推送)")

    return " | ".join(parts) if parts else ""
