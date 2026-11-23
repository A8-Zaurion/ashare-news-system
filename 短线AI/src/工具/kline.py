# -*- coding: utf-8 -*-
"""个股日线获取 + 股价位置计算（「低位」因子用）

【数据源】v2.9.47（2026-09-25）改为**三源兜底**：
    源1 本地 stockdb（:7899，最稳、不走外网）
    源2 新浪日K `quotes.sina.cn/.../CN_MarketDataService.getKLineData`（实测可用）
    源3 腾讯 `web.ifzq.gtimg.cn`（**自 2026-08-29 起被 WAF 拦 501**，保留以便恢复后自动生效）
  ⚠️ 为什么必须兜底：原来只走腾讯单源 → 8/29 起长期返回空 → `batch_drawdown` 取不到回撤 →
     初筛「位置 dd≥25」过滤**形同虚设**（取不到就放行），而缓存只有 1 天有效期，
     缓存一过期过滤就彻底空转。本次修复后任一本源可用即可正常工作。
  ⚠️ **东财 push2his 已实测不可用**（2026-09-18，RemoteDisconnected），不要再改回东财。

【特性】按天本地缓存 + 请求间隔限速 + 失败**显式告警**（不静默吞错 —— 这是 v2.7.98 的教训）。

【用途】选股排序里的「低位」维度：距 60 日高点回撤越深，短线反弹概率越高
"""
import json
import os
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from typing import Optional

from src.工具.logging_config import get_logger

logger = get_logger(__name__)

_BEIJING = timezone(timedelta(hours=8))
_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_CACHE_DIR = os.path.join(_ROOT, "日志", ".kline_cache")
_STOCKDB_PYBAO = r"C:/Users/44924/Downloads/free-stockdb-windows-v0.3.5-more-power/stockdb/pybao"
_MIN_INTERVAL = 0.15          # 秒；太密会被限流
_last_ts = [0.0]

_UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}


def _sym(code: str) -> str:
    return ("sh" if code.startswith(("6", "9")) else "sz") + code


def _from_stockdb(code: str, lmt: int) -> list:
    """源1：本地 stockdb。返回 [(YYYY-MM-DD, close), ...]（旧→新）。"""
    try:
        if _STOCKDB_PYBAO not in os.sys.path:
            os.sys.path.insert(0, _STOCKDB_PYBAO)
        from stock_sdk import rd  # type: ignore
    except Exception:
        return []
    try:
        end = datetime.now(_BEIJING).strftime("%Y%m%d")
        start = (datetime.now(_BEIJING) - timedelta(days=int(lmt * 2.2) + 40)).strftime("%Y%m%d")
        d = rd.get_data(code, start=start, end=end, frequency="1d")
        if not isinstance(d, list) or not d:
            return []
        out = []
        for r in d:
            try:
                ds = str(r["date"])
                out.append((f"{ds[:4]}-{ds[4:6]}-{ds[6:8]}", float(r["close"])))
            except (KeyError, TypeError, ValueError):
                continue
        return out[-lmt:]
    except Exception:
        return []


def _from_sina(code: str, lmt: int) -> list:
    """源2：新浪日K。"""
    try:
        url = ("https://quotes.sina.cn/cn/api/json_v2.php/CN_MarketDataService.getKLineData"
               f"?symbol={_sym(code)}&scale=240&datalen={max(lmt, 60)}")
        req = urllib.request.Request(url, headers=dict(_UA, Referer="https://finance.sina.com.cn/"))
        d = json.loads(urllib.request.urlopen(req, timeout=12).read().decode("utf-8", "ignore"))
        if not isinstance(d, list):
            return []
        return [(str(x["day"])[:10], float(x["close"])) for x in d if x.get("day") and x.get("close")]
    except Exception:
        return []


def _from_tencent(code: str, lmt: int) -> list:
    """源3：腾讯（2026-08-29 起 501，保留备恢复）。"""
    try:
        url = (f"https://web.ifzq.gtimg.cn/appstock/app/fqkline/get"
               f"?param={_sym(code)},day,,,{lmt},qfq")
        req = urllib.request.Request(url, headers=_UA)
        j = json.loads(urllib.request.urlopen(req, timeout=12).read().decode("utf-8"))
        node = (j.get("data") or {}).get(_sym(code)) or {}
        arr = node.get("qfqday") or node.get("day") or []
        return [(r[0], float(r[2])) for r in arr if len(r) >= 3 and r[2]]
    except Exception:
        return []


def fetch_daily(code: str, lmt: int = 160, retries: int = 3) -> list:
    """取日线 → [(date, close), ...]（旧→新）。三源兜底，失败返回 [] 并告警。"""
    os.makedirs(_CACHE_DIR, exist_ok=True)
    cache_file = os.path.join(_CACHE_DIR, f"{code}.json")
    if os.path.exists(cache_file) and (time.time() - os.path.getmtime(cache_file)) < 86400:
        try:
            raw = json.loads(open(cache_file, encoding="utf-8").read())
            if raw:
                return [(d, float(c)) for d, c in raw]
        except Exception:
            pass

    out, used = [], ""
    # v2.9.47 顺序：新浪（数据最新，到昨日收盘）→ stockdb（本地稳，但同步慢、可能滞后几天）
    # → 腾讯（WAF 拦 501，保留备恢复）。盘中算「当前回撤」必须用最新价，故新浪优先。
    for name, fn in (("新浪", _from_sina), ("stockdb", _from_stockdb), ("腾讯", _from_tencent)):
        gap = _MIN_INTERVAL - (time.time() - _last_ts[0])
        if gap > 0:
            time.sleep(gap)
        _last_ts[0] = time.time()
        try:
            out = fn(code, lmt)
        except Exception:
            out = []
        if out:
            used = name
            break

    if out:
        try:
            json.dump(out, open(cache_file, "w", encoding="utf-8"))
        except Exception:
            pass
        return out
    logger.warning(f"K线获取失败 {code}: 三源（stockdb/新浪/腾讯）均无数据")
    return []


def drawdown_from_high(klines: list, win: int = 60, as_of: Optional[str] = None) -> Optional[float]:
    """距最近 win 个交易日高点的回撤%（越大＝位置越低）。

    Args:
        klines: fetch_daily 的返回，[(date, close), ...]
        win: 回看窗口（交易日）
        as_of: 截止日期（不含当日，用于回测防未来函数）；None = 用最新一根
    Returns:
        回撤百分比（如 32.5），数据不足返回 None
    """
    if not klines or len(klines) < win:
        return None
    if as_of:
        idx = None
        for i, (d, _) in enumerate(klines):
            if d < as_of:
                idx = i
            else:
                break
        if idx is None or idx < win - 1:
            return None
    else:
        idx = len(klines) - 1
    window = [c for _, c in klines[idx - win + 1: idx + 1]]
    hi = max(window)
    cur = klines[idx][1]
    if hi <= 0:
        return None
    return round((hi - cur) / hi * 100, 2)


def batch_drawdown(codes: list, win: int = 60) -> dict:
    """批量取回撤：{code: 回撤%}（取不到的 code 不在结果里）。会限速，几十只约数秒。"""
    out = {}
    for c in codes:
        dd = drawdown_from_high(fetch_daily(c), win=win)
        if dd is not None:
            out[c] = dd
    missing = [c for c in codes if c not in out]
    if missing:
        logger.warning(f"低位计算：{len(missing)}/{len(codes)} 只取不到K线 → {missing[:8]}")
    return out


# ══════════════════════════════════════════════════════════════════
# v2.10.141（2026-10-24）技术面筛选：均线排列 + 位置
#
# 依据（`工具/回测_技术形态次日表现.py`，全市场 50.4 万样本、2558 只 × 260 天，
#       口径与生产一致：60 日高点用【收盘价】）：
#
#   均线排列            次日≥5%   次日≥9.5%
#     多头(5>10>20)      7.49%      3.08%
#     纠缠              5.56%      1.88%
#     空头(5<10<20)      4.83%      1.39%   ← 最差，两套独立样本都验证（候选池 0.7x）
#
#   60日回撤（收盘口径） 次日≥5%   开盘买入
#     -1~5%（贴新高）    8.84%     +0.15%
#     10~20%             4.84%     +0.05%   ← 最差段
#     20~30%             5.27%     +0.03%   ← 最差段
#     40~50%             9.89%     +0.21%
#     50~60%            15.76%     +0.47%
#     60%+              21.57%     +0.60%
#   ⇒ **U 型：两头好、中间最差**。故位置只用于排序加权，**不做硬门槛**
#     （硬门槛会把日均票量从 79 砍到 11，还出现 0 票天，见回测记录）
# ══════════════════════════════════════════════════════════════════

def ma_state(klines: list, as_of: Optional[str] = None) -> Optional[dict]:
    """均线排列 + 距 MA20 偏离。

    Args:
        klines: fetch_daily 返回 [(date, close), ...]
        as_of: 截止日期（不含当日，回测防未来函数）；None = 用最新一根
    Returns:
        {"ma": "多头"/"空头"/"纠缠", "ma5","ma10","ma20","dev20"}；数据不足返回 None
    """
    if not klines or len(klines) < 20:
        return None
    if as_of:
        idx = None
        for i, (d, _) in enumerate(klines):
            if d < as_of:
                idx = i
            else:
                break
        if idx is None or idx < 19:
            return None
    else:
        idx = len(klines) - 1

    closes = [c for _, c in klines[idx - 19: idx + 1]]
    ma5 = sum(closes[-5:]) / 5
    ma10 = sum(closes[-10:]) / 10
    ma20 = sum(closes) / 20
    if ma20 <= 0:
        return None
    if ma5 > ma10 > ma20:
        ma = "多头"
    elif ma5 < ma10 < ma20:
        ma = "空头"
    else:
        ma = "纠缠"
    return {"ma": ma, "ma5": round(ma5, 3), "ma10": round(ma10, 3), "ma20": round(ma20, 3),
            "dev20": round((closes[-1] / ma20 - 1) * 100, 2)}


def position_weight(dd: Optional[float]) -> float:
    """位置 U 型加权分（越大越优先），只用于**排序**，不做过滤。

    分档来自 50.4 万样本实测：深跌 50%+ = +2.0 / 40-50% = +1.5 / 贴新高(<5%) = +1.2 /
    30-40% = +0.3 / **10-30%（最差段）= -1.0**。
    取不到回撤（None）→ 0 分（不奖不罚，与「取不到就放行」同语义）。
    """
    if dd is None:
        return 0.0
    if dd >= 50:
        return 2.0
    if dd >= 40:
        return 1.5
    if dd <= 5:
        return 1.2
    if dd >= 30:
        return 0.3
    return -1.0


def batch_position_and_ma(codes: list, win: int = 60) -> dict:
    """**一次拉 K 线**同时算「60 日回撤」和「均线状态」（省掉重复请求）。

    Returns: {code: {"dd": 回撤% 或 None, "ma": "多头"/"空头"/"纠缠" 或 None, "dev20": %}}
             两者都取不到的 code 不出现在结果里
    """
    out = {}
    miss = []
    for c in codes:
        k = fetch_daily(c)
        if not k:
            miss.append(c)
            continue
        dd = drawdown_from_high(k, win=win)
        ms = ma_state(k)
        if dd is None and ms is None:
            miss.append(c)
            continue
        out[c] = {"dd": dd,
                  "ma": (ms or {}).get("ma"),
                  "dev20": (ms or {}).get("dev20")}
    if miss:
        logger.warning(f"技术面：{len(miss)}/{len(codes)} 只取不到K线（放行，不误杀）→ {miss[:8]}")
    return out
