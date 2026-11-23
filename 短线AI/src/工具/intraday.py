"""当日分时（1 分钟）取数 —— 供看板画「迷你分时图」。

数据源：腾讯 `web.ifzq.gtimg.cn/appstock/app/minute/query`，与模拟盘
`引擎.minute_flow()` 同源（那边是用来算盘中资金净额的）。

要点：
  · 同一响应里就带 qt 快照（现价 / 昨收 / 今开）→ **不需要再单独查一次行情**。
  · 返回的分钟点第 1 列是“时间 HHMM”、第 2 列是“价格”，**后面两列是当日累计量额**
    （要差分才是每分钟量；这里画图只用到价格，不做差分）。
  · 剔除 `>1500` 的盘后固定价时段（价格不动，画进图里会拖一条平尾）。
  · 带 25 秒内存缓存：看板 15 秒轮询一次，没有缓存会把请求量翻倍还多。

对外只暴露 `intraday_sparks(codes)`；失败/无数据一律静默返回缺项，绝不抛错
（看板是只读展示，取不到就不画那条线，不能因此让接口 500）。
"""
import asyncio
import time

from src.工具.logging_config import get_logger

logger = get_logger(__name__)

_TTL = 25.0            # 单只票的缓存有效期（秒）
_MAX_PTS = 60          # 下采样上限：前端迷你图约 120px 宽，60 个点已经足够密
_DEFAULT_MAX_CODES = 150   # 一次最多取 150 只（v2.10.24：票量上限放宽到 100 只/天后，40 只不够用）
_DEFAULT_CONCURRENCY = 6

_CACHE: dict = {}      # code -> (ts, payload|None)


def _sym(code: str) -> str:
    """代码 → 腾讯符号（sh/sz/bj 前缀）。"""
    c = str(code or "").strip().lower()
    if c.startswith(("sh", "sz", "bj")):
        return c
    if c.startswith(("6", "9")):
        return "sh" + c
    if c.startswith(("4", "8")):
        return "bj" + c
    return "sz" + c


def _parse(sym: str, node: dict) -> dict | None:
    """从腾讯分时响应里取出价格序列 + 昨收/今开。无数据返回 None。"""
    raw = ((node or {}).get("data") or {}).get("data") or []
    px: list = []
    for r in raw:
        parts = str(r).split()
        if len(parts) < 2:
            continue
        if parts[0] > "1500":          # 盘后固定价，剔除
            continue
        try:
            px.append(float(parts[1]))
        except (TypeError, ValueError):
            continue
    if len(px) < 2:
        return None

    qt = (node.get("qt") or {}).get(sym) or []

    def _f(i: int) -> float:
        try:
            return float(qt[i])
        except (IndexError, TypeError, ValueError):
            return 0.0

    base = _f(4) or px[0]              # 昨收（画基准线用）

    if len(px) > _MAX_PTS:             # 等间隔下采样，末点必留
        step = len(px) / _MAX_PTS
        idx = sorted({int(i * step) for i in range(_MAX_PTS)} | {len(px) - 1})
        px = [px[i] for i in idx]

    return {
        "px": [round(v, 2) for v in px],
        "base": round(base, 2),
        "open": round(_f(5), 2),
        "last": round(_f(3) or px[-1], 2),
    }


async def _one(code: str, sem: asyncio.Semaphore) -> tuple:
    now = time.time()
    hit = _CACHE.get(code)
    if hit and now - hit[0] < _TTL:
        return code, hit[1]

    sym = _sym(code)
    # v2.10.24（2026-10-09 左总"看板没分时图"）：腾讯 `web.ifzq.gtimg.cn/appstock/app/minute/query`
    #   返回 **HTTP 501**（WAF 拦截，2026-08-29 起；`kline.py` 早有记录，但**本文件漏改**）
    #   → 全部取不到分时 → 迷你分时图空白。
    #   实测（2026-10-09）：**去掉 `web.` 前缀的 `ifzq.gtimg.cn` 返回 200 且格式完全一致**。
    #   改为：**新域名优先、旧域名兜底**（万一哪天新域名也被拦）。
    #   ⚠️ 注意：`fqkline`（K线）接口两个域名都正常，只有 `minute/query` 被拦，别一起改。
    val = None
    async with sem:
        for host in ("https://ifzq.gtimg.cn", "https://web.ifzq.gtimg.cn"):
            try:
                url = f"{host}/appstock/app/minute/query?code={sym}"
                from src.工具.http_client import curl_get_json
                j = await curl_get_json(url, timeout=8, referer="https://gu.qq.com/")
                node = ((j.get("data") or {}).get(sym)) or {}
                val = _parse(sym, node)
                if val:
                    break
            except Exception:
                continue
    _CACHE[code] = (now, val)
    return code, val


async def intraday_sparks(codes: list, max_codes: int = _DEFAULT_MAX_CODES,
                          concurrency: int = _DEFAULT_CONCURRENCY) -> dict:
    """批量取当日分时。返回 {code: {"px": [...], "base": 昨收, "open": 今开, "last": 现价}}。

    取不到的票**直接不在返回值里**（调用方跳过即可）。全程不抛异常。
    """
    seen, uniq = set(), []
    for c in codes or []:
        c = str(c or "").strip()
        if c and c not in seen:
            seen.add(c)
            uniq.append(c)
    uniq = uniq[:max_codes]
    if not uniq:
        return {}

    sem = asyncio.Semaphore(max(1, concurrency))
    res = await asyncio.gather(*[_one(c, sem) for c in uniq], return_exceptions=True)
    out: dict = {}
    for r in res:
        if isinstance(r, tuple) and len(r) == 2 and r[1]:
            out[r[0]] = r[1]
    return out


# ──────────────────────────────────────────────────────────────────────
# 大盘及相关指数（看板顶栏 / 环境判断用）
#   ⚠️ 必须是【带前缀的指数代码】：000001 不加前缀 = 平安银行，不是上证指数
#      （回测里踩过这个坑，见 MEMORY「前视审计」）。
# ──────────────────────────────────────────────────────────────────────
INDEXES: list = [
    ("sh000001", "上证指数"),
    ("sz399001", "深证成指"),
    ("sz399006", "创业板指"),
    ("sh000688", "科创50"),
    ("sh000300", "沪深300"),
    ("sh000852", "中证1000"),
    ("bj899050", "北证50"),
]

SH000001 = "sh000001"          # 大盘闸门判定用（生产口径：缺口 ≥ −0.5% 才买）


async def index_snapshot() -> list:
    """大盘及各相关指数快照（含迷你分时）。

    每项：`{code, name, price, pct, gap, spark}`；`gap` = 开盘缺口（今开 vs 昨收，%）。
    取不到的指数**直接略过**，不抛异常（顶栏少一格 ≠ 看板出错）。
    """
    sp = await intraday_sparks([c for c, _ in INDEXES])
    out: list = []
    for code, name in INDEXES:
        v = sp.get(code)
        if not v:
            continue
        base = v.get("base") or 0
        last = v.get("last") or 0
        op = v.get("open") or 0
        out.append({
            "code": code, "name": name,
            "price": round(last, 2),
            "pct": (round((last / base - 1) * 100, 2) if (base and last) else None),
            "gap": (round((op / base - 1) * 100, 2) if (base and op) else None),
            "spark": v,
        })
    return out
