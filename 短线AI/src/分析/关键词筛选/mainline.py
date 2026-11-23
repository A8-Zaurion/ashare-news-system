"""主线池 —— 左总三道门里的第③条：只对应「近 7 天成交额前 20 的板块」。

为什么要有：冷门板块再大的利好也没资金承接，涨不动。
本模块只提供一个判断：这条消息说的方向，是不是当下有钱在做的方向。

数据源：东财行业板块成交额排行（申万口径，`m:90 t:2`）。API 给的是**当日**成交额，
        左总标尺写的是「近 7 天」—— 当日成交额与近 7 天排名的差异只在少数轮动日出现，
        先用当日近似；后续要严格 7 日，需接本地日线累计（`.stock_daily_vol.json` 里 amt 字段）。

用法：
    from src.分析.关键词筛选.mainline import top_sectors, in_mainline
    top = top_sectors(20)            # {"电子": 3582.2, "半导体": 1802.9, ...}
    ok, hit = in_mainline("三部门发布氢能试点管理办法", top)
"""

from __future__ import annotations

import re
import time

import httpx

from src.工具.logging_config import get_logger

logger = get_logger(__name__)

_API = ("https://push2.eastmoney.com/api/qt/clist/get?pn=1&pz=80&po=1&np=1"
        "&fltt=2&invt=2&fid=f6&fs=m:90+t:2&fields=f12,f14,f6,f3")
_UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/120",
       "Referer": "https://quote.eastmoney.com/"}
_TTL = 600
_cache: dict = {"at": 0.0, "data": {}}

# 2 字行业名太宽（"电子"能命中任何电子相关），要求出现在标题前 12 字才算
_SHORT = 2


def top_sectors(n: int = 20, ttl: int = _TTL) -> dict:
    """成交额前 n 的行业板块 → {板块名: 成交额(亿)}，降序。失败返回上次缓存。"""
    now = time.time()
    if now - _cache["at"] < ttl and _cache["data"]:
        return dict(list(_cache["data"].items())[:n])
    try:
        r = httpx.get(_API, headers=_UA, timeout=10)
        lst = (r.json().get("data") or {}).get("diff") or []
        d = {}
        for x in lst:
            name = (x.get("f14") or "").strip()
            amt = x.get("f6")
            if name and isinstance(amt, (int, float)) and amt > 0:
                d[name] = round(amt / 1e8, 1)
        if d:
            _cache.update({"at": now, "data": d})
        return dict(list(d.items())[:n])
    except Exception as e:
        logger.warning(f"[主线池] 取板块成交额失败: {e}")
        return dict(list(_cache["data"].items())[:n]) if _cache["data"] else {}


def in_mainline(text: str, top: dict | None = None) -> tuple[bool, list]:
    """这条消息是否落在主线池里 → (是否, 命中的板块名)。

    规则：板块名出现在文本里；2 字板块名（电子/通信/汽车…）要求出现在**标题前 12 字**
    （当主语），否则算噪声。
    """
    if not text:
        return False, []
    if top is None:
        top = top_sectors()
    head = re.sub(r"^[\s【\[（(]*", "", text)[:12]
    hits = []
    for name in top:
        if name in text:
            if len(name) <= _SHORT and name not in head:
                continue
            hits.append(name)
    return bool(hits), hits


if __name__ == "__main__":
    t = top_sectors()
    print(f"主线池（成交额前 {len(t)}）：")
    for k, v in t.items():
        print(f"  {k:10s} {v:8.1f} 亿")
    for s in ["三部门发布氢能综合应用试点管理办法 中央财政先预拨后清算",
              "半导体设备国产化率提升", "新疆出台条例促进旅游民宿发展"]:
        print(s[:24], "→", in_mainline(s, t))
