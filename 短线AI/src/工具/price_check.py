"""实时价格查询 — 腾讯财经API，用于过滤涨停/跌停/大涨大跌股。"""
import asyncio
import re
from src.工具.http_client import curl_get
from src.工具.logging_config import get_logger

logger = get_logger(__name__)

# 🔴 v2.10.120（2026-10-21 看板闪烁/卡死）：**按 50 只分批 + 有限并发**。
#   原来把全部代码拼成**一个** URL（164 只 = 1497 字符）串行发一次，实测 2.75s；
#   分批 50 只并发后实测 **0.34s**（快 8 倍），且单批失败不会拖垮整批结果。
#   为什么是 50：与模拟盘盘口批量口径一致（腾讯一次 50 只 ≈0.2s）。
_BATCH = 50
_CONC = 4
_TIMEOUT = 8      # 原来 10s；看板 12s 超时，单批必须更短才来得及


def _parse_tencent(text: str) -> dict[str, dict]:
    """解析腾讯股票API返回。格式: v_sh600000="1~名称~代码~现价~昨收~..." """
    result = {}
    for line in text.strip().split("\n"):
        if not line.strip() or "=" not in line:
            continue
        try:
            # 提取引号内的数据
            match = re.search(r'"([^"]*)"', line)
            if not match:
                continue
            fields = match.group(1).split("~")
            if len(fields) < 33:
                continue
            code = fields[2]
            name = fields[1]
            price = float(fields[3]) if fields[3] else 0
            prev_close = float(fields[4]) if fields[4] else 0
            pct = (price - prev_close) / prev_close * 100 if prev_close else 0
            result[code] = {
                "name": name,
                "price": price,
                "prev_close": prev_close,
                "pct": round(pct, 2),
                "open": float(fields[5]) if len(fields) > 5 and fields[5] else 0,  # v2.7.78 今开（开盘缺口信号用）
                # 弹性数据：盘子小+换手高 = 主力好拉
                "circulating_market_cap": float(fields[44]) if len(fields) > 44 and fields[44] else 0,  # 流通市值(亿)
                "turnover_rate": float(fields[38]) if len(fields) > 38 and fields[38] else 0,  # 换手率(%)
                "volume": int(fields[6]) if len(fields) > 6 and fields[6] else 0,  # 成交量(手)
            }
        except (ValueError, IndexError):
            continue
    return result


async def _one_batch(batch: list[str]) -> dict[str, dict]:
    """查一批（≤50 只）实时行情；失败返回空 dict，不影响其它批。"""
    symbols = ",".join(f"sh{c}" if c.startswith("6") else f"sz{c}" for c in batch)
    try:
        _, text = await curl_get(
            f"https://qt.gtimg.cn/q={symbols}",
            timeout=_TIMEOUT,
            referer="https://gu.qq.com/",
        )
        return _parse_tencent(text)
    except Exception as e:
        logger.warning(f"Price check 分批失败（{len(batch)} 只）: {e}")
        return {}


async def check_prices(codes: list[str]) -> dict[str, dict]:
    """批量查询股票实时涨跌幅（分批 50 + 并发 4）。

    Returns: {code: {"name": str, "price": float, "pct": float}}
    """
    if not codes:
        return {}

    # 去重保序（同一只票重复出现只会浪费 URL 长度）
    seen: set[str] = set()
    uniq: list[str] = []
    for c in codes:
        if c and c not in seen:
            seen.add(c)
            uniq.append(c)

    batches = [uniq[i:i + _BATCH] for i in range(0, len(uniq), _BATCH)]
    sem = asyncio.Semaphore(_CONC)

    async def _guarded(b: list[str]) -> dict[str, dict]:
        async with sem:
            return await _one_batch(b)

    parts = await asyncio.gather(*[_guarded(b) for b in batches], return_exceptions=True)
    out: dict[str, dict] = {}
    for p in parts:
        if isinstance(p, dict):
            out.update(p)
    return out


async def get_single_price(code: str) -> float:
    """查询单只股票当前价，失败返回0。"""
    result = await check_prices([code])
    info = result.get(code, {})
    return info.get("price", 0)


# ══════════════════════════════════════════════════════════════
# 🔴 v2.10.120：行情内存缓存（看板专用）
#   背景：`/stats/morning_picks` 每次请求都把 164 只票全量查一遍，
#         `/board/links` 也在查同一批 —— 两个接口每 30 秒各查一次，
#         行情商那边看到的是重复的成百上千次请求，慢的时候整页卡住。
#   做法：按代码缓存 20 秒，只查"缓存过期/没缓存"的那些。
#   代价：看板上的涨跌幅最多落后 20 秒 —— 对分钟级看板完全够，且**失败时保留上次价位**
#        （好过整列变成 `--`，那正是"跳一下"的来源）。
# ══════════════════════════════════════════════════════════════
_CACHE: dict[str, tuple[float, dict]] = {}
_CACHE_TTL = 20.0
_CACHE_MAX = 3000          # 防意外膨胀（全 A 股约 5400，看板场景远小于此）


async def check_prices_cached(codes: list[str], ttl: float = _CACHE_TTL) -> dict[str, dict]:
    """带缓存的批量行情：只请求"缓存里没有或已过期"的代码。

    返回 {code: info}，**包含缓存里已有的旧值**（过期数据也用，比空好）。
    """
    import time as _t
    if not codes:
        return {}
    now = _t.time()
    miss = [c for c in codes
            if not (c in _CACHE and now - _CACHE[c][0] < ttl)]
    if miss:
        got = await check_prices(miss)
        for c, v in got.items():
            _CACHE[c] = (now, v)
        if len(_CACHE) > _CACHE_MAX:
            # 简单清理：按时间戳丢掉最旧的一半
            for c, _ in sorted(_CACHE.items(), key=lambda kv: kv[1][0])[:len(_CACHE) // 2]:
                _CACHE.pop(c, None)
    return {c: _CACHE[c][1] for c in codes if c in _CACHE}


def is_buyable(pct: float) -> bool:
    """判断涨跌幅是否在可买入范围（跌超5%有雷不买；涨停可以追）。"""
    if pct <= -5:   # 跌太多，可能有雷
        return False
    return True
