"""
胜率追踪 — 自动记录每笔AI推荐，跟踪结果，计算胜率。
"""
import json
from datetime import datetime, timezone, timedelta, time as dt_time
from pathlib import Path
from src.工具.logging_config import get_logger
from src.工具.shared import is_trading_time_wide

logger = get_logger(__name__)
BEIJING_TZ = timezone(timedelta(hours=8))
TRACK_FILE = Path(__file__).parent.parent.parent / "配置" / "自动生成的历史战绩（只读）" / "performance.json"


def determine_entry_window() -> str:
    """根据当前北京时间自动判断交易时段。
    三大窗口：早盘开盘/午盘开盘/盘中实时"""
    now = datetime.now(BEIJING_TZ)
    t = now.time()
    # 早盘开盘：9:20竞价 + 9:25-9:30开盘确认
    if dt_time(9, 15) <= t <= dt_time(9, 30):
        return "早盘开盘"
    # 午盘开盘：12:55 + 13:00
    elif dt_time(12, 55) <= t <= dt_time(13, 0):
        return "午盘开盘"
    # 盘中实时：其他交易时间
    elif is_trading_time_wide():
        return "盘中实时"
    else:
        return "盘后"


def _load() -> list:
    if not TRACK_FILE.exists():
        return []
    try:
        data = json.loads(TRACK_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except Exception:
        logger.error(f"performance.json 读取失败，返回空数据")
        return []


def _save(data: list) -> None:
    tmp = TRACK_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(TRACK_FILE)  # 原子替换


# v2.7.14：名称库反查缓存（code→name），供 record_pick 空名补全
_NAME_MAP_CACHE: dict[str, str] | None = None


def _name_by_code(code: str) -> str:
    """按代码查股票名（反转 stock_names.json 的 name→code 映射），查不到返回空。"""
    global _NAME_MAP_CACHE
    if _NAME_MAP_CACHE is None:
        _NAME_MAP_CACHE = {}
        try:
            p = Path(__file__).parent.parent.parent / "配置" / "stock_names.json"
            if p.exists():
                m = json.loads(p.read_text(encoding="utf-8"))
                # 兼容两种结构：{"full": {...}} 或直接 {...}
                full = m.get("full") if isinstance(m, dict) and isinstance(m.get("full"), dict) else m
                for name, c in full.items():
                    _NAME_MAP_CACHE.setdefault(str(c), name)
        except Exception:
            pass
    return _NAME_MAP_CACHE.get(code, "")


async def record_pick(code: str, name: str, source: str, price: float, prev_close: float = 0, tier: str = "", entry_window: str = "", sector: str = "", relation: str = "", score: int = 0) -> None:
    """记录一次AI推荐。同日同股+同时段去重，不同时段分别记录。

    v2.7.92：补记 sector / relation / score 三个归因字段。
    原先只落 sector（且 4 个调用点都没传），relation、score 从未落盘 →
    事后无法按"板块传导 vs 消息直接点名""AI 分数段"做归因分析。
    v2.9.32：路1「消息直接点名个股」已下线 → relation 新记录恒为 indirect(板块传导)，
    历史存量记录里仍有 direct 值（保留不清理，供历史归因查询）。
    relation：direct=消息直接点名(已停用) / indirect=板块传导；score：AI 利好强度分 0-100。
    """
    # v2.7.14：name 为空时从名称库反查补名（补推/查价失败时记录不再留空名）
    if not name:
        name = _name_by_code(code)
    # v2.7.92：relation 由 sector 推导（有受益板块=板块传导 indirect，无板块=消息直接点名 direct）。
    # v2.9.32：路1 下线后不再有 direct 新记录；此推导保留是为兼容存量/异常情况。
    # 说明：AI 挑股阶段写的 conduction_sector 是唯一可靠的"来源"标记；
    # relation 这个键在历史数据里从未被真正赋值（快照里一直是空串），这里用 sector 兜出真值。
    if not relation:
        relation = "indirect" if sector else "direct"
    today = datetime.now(BEIJING_TZ).strftime("%Y-%m-%d")
    recs = _load()

    # 去重：同日+同股+同时段 → 合并；不同时段 → 新建记录
    for r in recs:
        if r["code"] == code and r.get("date") == today and r.get("entry_window") == entry_window:
            existing_sources = set(r.get("source", "").split("+"))
            if source not in existing_sources:
                r["source"] = r.get("source", "") + "+" + source
            if (r.get("price") or 0) <= 0 and price > 0:
                r["price"] = price
            if (r.get("prev_close") or 0) <= 0 and prev_close > 0:
                r["prev_close"] = prev_close
            if name and not r.get("name"):
                r["name"] = name
            if entry_window and not r.get("entry_window"):
                r["entry_window"] = entry_window
            if tier and not r.get("tier"):
                r["tier"] = tier
            if sector and not r.get("sector"):
                r["sector"] = sector
            # v2.7.92：去重分支同样补齐归因字段（老记录缺字段时补上）
            if relation and not r.get("relation"):
                r["relation"] = relation
            if score and not r.get("score"):
                r["score"] = score
            _save(recs)
            logger.info(f"去重: {code} {name} 追加来源 {source} → {r['source']}")
            return

    # 新记录
    # v2.7.23：开盘前(9:00)腾讯行情对部分股票返回 price=0 → 用昨收兜底
    # （9:00 时刻真实价格=昨收；结算用 prev_close→今收，price 只作展示）
    # v2.7.45：price 和 prev_close 都为 0 时主动查昨收兜底（修 closing_scan 未传 prev_close → price=0）
    if price <= 0 and prev_close <= 0:
        prev_close = await _get_prev_close(code)
    recs.append({
        "code": code, "name": name, "source": source,
        "price": price if price > 0 else prev_close,
        "prev_close": prev_close,
        "tier": tier,
        "entry_window": entry_window or tier,
        "sector": sector,
        # v2.7.92：归因字段（板块传导 vs 消息直接点名、AI 利好强度分）
        "relation": relation,
        "score": score,
        "date": today,
        "time": datetime.now(BEIJING_TZ).strftime("%H:%M"),
        "day1_return": None, "day3_return": None, "result": None,
    })
    _save(recs)


def _normalize_window(w: str) -> str:
    """统一窗口名称 → 早盘开盘/午盘开盘/盘中实时。"""
    if w in ("竞价", "竞价确认", "竞价扫描", "开盘确认", "早盘", "morning"):
        return "早盘开盘"
    if w in ("午盘", "午盘扫描", "午盘前", "午盘开盘"):
        return "午盘开盘"
    if w in ("盘中", "盘中即时", "盘中实时", "盘中机会"):
        return "盘中实时"
    return w


def _settle_day(window: str) -> int:
    """三大窗口当天收盘结算(0天)。"""
    return 0


async def _get_close_price(code: str) -> float:
    """获取最新收盘价（今收）。结算基准永远是今收 vs 昨收。"""
    try:
        # 优先用 price_check 现价（收盘后就是收盘价）
        from src.工具.price_check import get_single_price
        price = await get_single_price(code)
        if price > 0:
            return price
    except Exception:
        pass
    try:
        from src.工具.http_client import curl_get_json
        secid = f"{'1' if code.startswith('6') else '0'}.{code}"
        data = await curl_get_json(
            f"https://push2.eastmoney.com/api/qt/stock/get?secid={secid}&fields=f43",
            timeout=8, referer="https://www.eastmoney.com/",
        )
        price = data.get("data", {}).get("f43", 0) or 0
        if price > 0:
            return price / 100 if price > 10000 else price
    except Exception:
        pass
    return 0


async def _get_prev_close(code: str) -> float:
    """获取昨日收盘价（昨收）。多重兜底。"""
    # 方式1: price_check批量查
    try:
        from src.工具.price_check import check_prices
        prices = await check_prices([code])
        pinfo = prices.get(code, {})
        pc = pinfo.get("prev_close", 0) or 0
        if pc > 0:
            return pc
    except Exception:
        pass
    # 方式2: 东方财富单股API
    try:
        from src.工具.http_client import curl_get_json
        secid = f"{'1' if code.startswith('6') else '0'}.{code}"
        data = await curl_get_json(
            f"https://push2.eastmoney.com/api/qt/stock/get?secid={secid}&fields=f43,f60",
            timeout=8, referer="https://www.eastmoney.com/",
        )
        d = data.get("data", {}) or {}
        prev = d.get("f60", 0) or 0  # 昨收
        if prev > 0:
            return prev / 100 if prev > 10000 else prev
    except Exception:
        pass
    return 0


async def _fetch_daily_rows(code: str) -> list[tuple[str, float]]:
    """取日K序列 [(日期, 收盘), ...]（按时间升序）。三源兜底：东财 → 腾讯 → 新浪。

    v2.7.92 新增：原先 _get_closes_for_date 只走腾讯单源，但腾讯 web.ifzq.gtimg.cn
    自 2026-08-29 起被 WAF 拦 501（v2.7.27 已记录该故障），而本文件没做兜底 →
    该函数长期返回空 → 结算被迫走"当前价 vs 记录昨收"兜底路径，
    v2.7.84 想确立的"锚定推荐日当天历史收盘"口径**实际从未生效**。
    这里改为与 signal_quality._fetch_kline_3d 同款三源兜底（2026-09-16 实测：东财 0 条、
    腾讯 501、新浪可用），任一本源恢复即自动生效。
    """
    from src.工具.http_client import curl_get_json, curl_get
    prefix = "sh" if code.startswith(("6", "9")) else "sz"

    # ── 源1：东财（lmt 可到 320，最全）──
    try:
        secid = f"1.{code}" if code.startswith(("6", "9")) else f"0.{code}"
        url = ("https://push2his.eastmoney.com/api/qt/stock/kline/get"
               f"?secid={secid}&fields1=f1,f2,f3,f4,f5,f6"
               f"&fields2=f51,f52,f53,f54,f55,f56,f57&klt=101&fqt=1&lmt=320")
        data = await curl_get_json(url, timeout=8, referer="https://www.eastmoney.com/")
        klines = ((data or {}).get("data") or {}).get("klines") or []
        rows = []
        for line in klines:
            parts = str(line).split(",")
            if len(parts) >= 3:
                rows.append((parts[0], float(parts[2])))
        if rows:
            return rows
    except Exception:
        pass

    # ── 源2：腾讯（2026-08-29 起 501，保留以便 WAF 解除后自动恢复）──
    try:
        url = (f"https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?"
               f"param={prefix}{code},day,,,320,")
        data = await curl_get_json(url, timeout=8)
        node = ((data or {}).get("data", {}) or {}).get(f"{prefix}{code}", {}) or {}
        rows = []
        for line in (node.get("day") or node.get("qfqday") or []):
            if len(line) >= 3:
                rows.append((str(line[0]), float(line[2])))
        if rows:
            return rows
    except Exception:
        pass

    # ── 源3：新浪（datalen=40 ≈ 近 2 个月，覆盖近期推荐日）──
    try:
        url = (f"https://quotes.sina.cn/cn/api/jsonp_v2.php/var%20{prefix}{code}_30_1700000000="
               f"/CN_MarketDataService.getKLineData?symbol={prefix}{code}&scale=240&ma=no&datalen=40")
        _, text = await curl_get(url, timeout=8, referer="https://finance.sina.com.cn/")
        if text:
            s, e = text.find("(["), text.rfind("])")
            if s >= 0 and e > s:
                arr = json.loads(text[s + 1:e + 1])
                rows = [(str(x.get("day")), float(x.get("close"))) for x in arr
                        if x.get("day") and x.get("close") is not None]
                if rows:
                    return rows
    except Exception:
        pass

    return []


async def _get_closes_for_date(code: str, date_str: str, offset: int = 0) -> tuple[float, float]:
    """取 (推荐日+offset 个交易日的收盘, 推荐日前一交易日收盘)——都用历史日K（不复权）。

    v2.7.84：结算口径修正——结算价必须锚定【推荐日当天】的历史收盘，
    不能用"执行结算那一刻的最新价"。旧口径下（_get_close_price 取当前价），
    一旦当天没结算成（电脑休眠/没开机），隔天补算就会拿"补算那天的收盘"
    去判"推荐那天"的方向，跨了N天口径失真。改用历史K线后，积压再久补算也准。

    v2.7.92：① 数据源改为三源兜底（见 _fetch_daily_rows）——此前单源腾讯已挂，
    本函数实际长期返回 (0,0)，上一条口径修正形同虚设；
    ② 新增 offset——offset=0 取推荐日当天收盘（day1 口径），
    offset=2 取推荐日后第 2 个交易日收盘（day3「持有到第 3 天」口径，
    与用户纪律"第三天无论盈亏必出"一致）。目标交易日尚未产生K线时返回
    (0.0, 0.0)，调用方保持 None、等下次补算。

    推荐日无K线（停牌/非交易日/超出K线范围）返回 (0.0, 0.0)，调用方跳过该条（宁缺毋滥）。
    """
    try:
        rows = await _fetch_daily_rows(code)
        if not rows:
            return 0.0, 0.0
        target = date_str.replace("-", "")
        idx = -1
        for i, (d, _c) in enumerate(rows):
            if str(d).replace("-", "") == target:
                idx = i
                break
        if idx < 0:
            return 0.0, 0.0  # 推荐日无K线（停牌/非交易日/超出K线范围）
        tgt = idx + offset
        if tgt < 0 or tgt >= len(rows):
            return 0.0, 0.0  # 目标交易日还没到（K线尚未产生）→ 保持 None 待补算
        close_on = rows[tgt][1]
        prev_on = rows[idx - 1][1] if idx >= 1 else 0.0
        return close_on, prev_on
    except Exception:
        return 0.0, 0.0



async def check_results() -> str:
    """结算所有到期推荐，返回胜率报告。

    结算规则：
    - 竞价/早盘/盘中 → 当天15:30结算
    - 尾盘/盘后 → 次日15:30结算
    - 结算基准：今收价 vs 昨收价（衡量AI判断方向的准确度，而非交易盈亏）
    - 今收>昨收=赢  今收<昨收=亏  =0=平
    """
    recs = _load()
    if not recs:
        return ""

    now = datetime.now(BEIJING_TZ)
    updated = False

    for r in recs:
        # v2.7.92：day1 与 day3 分开结算——原先 day3_return 直接被赋成 day1 的涨跌幅（假数据，
        # 510 条 100% 相等）。现在 day3 = 持有到第 3 个交易日（T+2）收盘相对前收，只有 T+2
        # 到了才算得出，所以一条记录可能"day1 已结算、day3 待补"，不能再靠 result 一刀跳过。
        todo_d1 = r.get("day1_return") is None
        todo_d3 = r.get("day3_return") is None
        if not todo_d1 and not todo_d3:
            continue

        pick_date = datetime.strptime(r["date"], "%Y-%m-%d").date()
        window = _normalize_window(r.get("entry_window", ""))
        need_days = _settle_day(window)

        # 是否已到结算日
        days = (now.date() - pick_date).days
        if days < need_days:
            continue

        # 结算必须等到收盘后（15:00）
        if now.time() < dt_time(15, 0):
            continue

        # ── v2.7.92：day3 先补算（独立成段，不影响 result）──
        # T+2 收盘拿不到（K线还没产生）→ 保持 None，等下次再补。
        # 只补 day3 的老记录（day1 已结算）补完即跳过，不重复跑 day1 逻辑。
        if todo_d3:
            c3, p3 = await _get_closes_for_date(r["code"], r["date"], offset=2)
            if c3 > 0 and p3 > 0:
                r["day3_return"] = round((c3 - p3) / p3 * 100, 2)
                updated = True
        if not todo_d1:
            continue

        # ── v2.7.84：结算口径修正 ──
        # 首选【推荐日当天收盘 vs 推荐日前一交易日收盘】（历史日K，同源不复权），
        # 与"昨收→今收"定义一致，且积压多久补算都不失真。
        close_on, prev_on = await _get_closes_for_date(r["code"], r["date"])
        if close_on <= 0 or prev_on <= 0:
            # 兜底：历史K线拿不到（推荐日停牌/接口异常）→ 旧口径（当前价 vs 记录昨收）
            prev_close = r.get("prev_close", 0) or 0
            if prev_close <= 0:
                prev_close = await _get_prev_close(r["code"])
                if prev_close > 0:
                    r["prev_close"] = prev_close
                    updated = True
                else:
                    # 昨收拿不到，不结算（等下次重启补做）
                    continue
            close_on = await _get_close_price(r["code"])
            prev_on = prev_close
            if close_on <= 0:
                continue
            logger.info(f"结算兜底(历史K线缺失): {r['code']} {r.get('date')} 用当前价口径")
        else:
            # 记录真实昨收，供展示/核对（不再是结算主路径）
            if not (r.get("prev_close") or 0) > 0:
                r["prev_close"] = prev_on
                updated = True

        # 推荐日收盘 vs 推荐日前收 = AI判断方向的准确度
        # v2.7.92：这里只写 day1_return；day3_return 由上面的 T+2 段单独补算，
        # 不再复制 day1 的值（旧写法让 510 条记录的 day3 与 day1 完全相同，是假数据）。
        change = (close_on - prev_on) / prev_on * 100
        r["day1_return"] = round(change, 2)

        if change > 0:
            r["result"] = "win"
        elif change < 0:
            r["result"] = "loss"
        else:
            r["result"] = "tie"
        updated = True

    if updated:
        _save(recs)

    # ── 统计胜率 ──
    settled = [r for r in recs if r.get("result") is not None]
    total_settled = len(settled)
    if total_settled == 0:
        return ""

    wins = sum(1 for r in settled if r["result"] == "win")
    ties = sum(1 for r in settled if r["result"] == "tie")
    losses = sum(1 for r in settled if r["result"] == "loss")
    rate = wins / total_settled * 100
    avg_ret = sum(r.get("day1_return") or 0 for r in settled) / total_settled

    unsettled_count = len(recs) - total_settled

    # ── 总胜率（最上面，最显眼）──
    rate_icon = "🟢" if rate >= 70 else ("🟡" if rate >= 50 else "🔴")
    lines = [
        f"## {rate_icon} 总胜率 {wins}/{total_settled}={rate:.0f}%",
        f"赢{wins} · 平{ties} · 亏{losses} · 均收益{avg_ret:+.1f}%",
        f"已结算{total_settled}只 · 待结算{unsettled_count}只",
        "",
    ]

    # ── 按时段（三段：早盘/午盘/盘中）──
    WINDOW_ORDER = ["早盘"]
    window_stats = {}
    for r in settled:
        w = _normalize_window(r.get("entry_window") or "未知")
        if w not in window_stats:
            window_stats[w] = {"total": 0, "wins": 0}
        window_stats[w]["total"] += 1
        if r["result"] == "win":
            window_stats[w]["wins"] += 1

    lines.append("### ⏰ 按时段")
    for w in WINDOW_ORDER:
        s = window_stats.get(w)
        if s and s["total"] > 0:
            wr = s["wins"] / s["total"] * 100
            icon = "🟢" if wr >= 70 else ("🟡" if wr >= 50 else "🔴")
            lines.append(f"{icon} {w} {s['wins']}/{s['total']}={wr:.0f}%")
        else:
            lines.append(f"⚪ {w} 暂无数据")

    # ── 按分级（S/A/B/C全部显示）──
    TIER_ORDER = ["S", "A", "B", "C"]
    tier_label = {"S": "S级", "A": "A级", "B": "B级", "C": "C级"}
    tier_stats = {}
    for r in settled:
        t = r.get("tier") or "未分级"
        if t not in tier_stats:
            tier_stats[t] = {"total": 0, "wins": 0}
        tier_stats[t]["total"] += 1
        if r["result"] == "win":
            tier_stats[t]["wins"] += 1

    lines.append("")
    lines.append("### 🏷️ 按分级")
    for t in TIER_ORDER:
        s = tier_stats.get(t)
        if s and s["total"] > 0:
            tr = s["wins"] / s["total"] * 100
            icon = "🟢" if tr >= 70 else ("🟡" if tr >= 50 else "🔴")
            lines.append(f"{icon} {tier_label.get(t, t+'级')} {s['wins']}/{s['total']}={tr:.0f}%")
        else:
            lines.append(f"⚪ {tier_label.get(t, t+'级')} 暂无数据")

    # ── 最近结算明细（最多10条）──
    lines.append("")
    lines.append("### 📋 最近结算")
    settled_sorted = sorted(settled, key=lambda x: (x.get("date", ""), x.get("code", "")), reverse=True)
    for r in settled_sorted[:10]:
        icon = {"win": "🟢", "tie": "🟡", "loss": "🔴"}.get(r.get("result", ""), "⚪")
        w = _normalize_window(r.get("entry_window", "?"))
        t = r.get("tier", "?")
        ret = r.get("day1_return", 0) or 0
        lines.append(f"{icon} {r['code']} {r['name']} {ret:+.1f}% | {w} {t}级")

    return "\n".join(lines)


def get_win_rate_quick() -> dict:
    """快速获取胜率统计（不去重，基于全部记录）。返回dict方便API调用。"""
    recs = _load()
    settled = [r for r in recs if r.get("result") is not None]
    total = len(settled)
    if total == 0:
        return {"total_recommendations": len(recs), "settled": 0, "win_rate": None,
                "note": "暂无结算数据（早盘/盘中=当天结算，尾盘=次日结算）"}

    wins = sum(1 for r in settled if r["result"] == "win")
    ties = sum(1 for r in settled if r["result"] == "tie")
    losses = sum(1 for r in settled if r["result"] == "loss")

    avg_d1 = sum(r.get("day1_return") or 0 for r in settled) / total
    # v2.7.92：day3 会因"T+2 未到"而为 None —— 必须只对已算出的记录求平均，
    # 否则把未结算的当成 0，会把平均涨幅系统性拉低。
    _d3 = [r["day3_return"] for r in settled if r.get("day3_return") is not None]
    avg_d3 = (sum(_d3) / len(_d3)) if _d3 else 0

    # 去重统计（同日同股只算一次）
    deduped = {}
    for r in recs:
        key = f"{r.get('date')}|{r['code']}"
        if key not in deduped or (deduped[key].get("price") or 0) <= 0:
            deduped[key] = r
    deduped_settled = [r for r in deduped.values() if r.get("result") is not None]
    deduped_wins = sum(1 for r in deduped_settled if r["result"] == "win")

    return {
        "total_recommendations": len(recs),
        "unique_picks": len(deduped),
        "duplicates": len(recs) - len(deduped),
        "settled": total,
        "unsettled": len(recs) - total,
        "wins": wins, "ties": ties, "losses": losses,
        "win_rate_raw": round(wins / total * 100, 1),
        "win_rate_deduped": round(deduped_wins / len(deduped_settled) * 100, 1) if deduped_settled else None,
        "avg_day1_return": round(avg_d1, 2),
        "avg_day3_return": round(avg_d3, 2),
        "no_price_count": sum(1 for r in recs if (r.get("price") or 0) <= 0),
    }


def get_trade_summary_text() -> str:
    """生成可读的胜率总结（去重版）。"""
    s = get_win_rate_quick()
    if s["win_rate_raw"] is None:
        return "📊 暂无结算数据（早盘/盘中=当天结算，尾盘=次日结算）"

    lines = [
        "## 📊 胜率统计",
        "",
        f"总推荐: {s['total_recommendations']}条 | 去重后: {s['unique_picks']}只 | 重复: {s['duplicates']}条",
        f"已结算: {s['settled']}只 | 待结算: {s['unsettled']}只 | 缺价格: {s['no_price_count']}只",
        "",
        f"### 胜率: {s['wins']}/{s['settled']} = {s['win_rate_raw']}%",
        f"   赢{s['wins']} | 平{s['ties']} | 亏{s['losses']}",
    ]
    if s["win_rate_deduped"] is not None:
        lines.append(f"### 去重胜率: {s['win_rate_deduped']}%")
    lines.append(f"### 平均收益: {s['avg_day1_return']:+.1f}%")
    return "\n".join(lines)


async def get_today_closing_check() -> str:
    """收盘检查：今日推荐的当前涨跌。"""
    today = datetime.now(BEIJING_TZ).strftime("%Y-%m-%d")
    recs = _load()
    today_picks = [r for r in recs if r.get("date") == today and (r.get("price") or 0) > 0]

    if not today_picks:
        return ""

    # 去重取代码
    seen = set()
    picks = []
    for r in today_picks:
        if r["code"] not in seen:
            seen.add(r["code"])
            picks.append(r)

    # 查当前价
    from src.工具.price_check import check_prices
    codes = [p["code"] for p in picks]
    prices = {}

    try:
        prices = await check_prices(codes)
    except Exception:
        pass

    # 如果腾讯API拿不到，尝试东方财富
    if not prices:
        try:
            from src.工具.http_client import curl_get_json
            secids = ",".join(f"{'1' if c.startswith('6') else '0'}.{c}" for c in codes)
            data = await curl_get_json(
                f"https://push2.eastmoney.com/api/qt/ulist.np/get?fltt=2&invt=2&fields=f12,f14,f2,f3&secids={secids}",
                timeout=10, referer="https://www.eastmoney.com/",
            )
            for item in data.get("data", {}).get("diff", []):
                prices[item["f12"]] = {"price": item.get("f2", 0) or 0, "pct": item.get("f3", 0) or 0, "name": item.get("f14", "")}
        except Exception:
            pass

    lines = ["## 🔍 今日推荐收盘检查", ""]
    up = down = flat = 0

    for p in picks:
        code = p["code"]
        name = p.get("name", code)
        entry = p["price"]
        entry_window = p.get("entry_window", "?")
        tier = p.get("tier") or "?"
        pinfo = prices.get(code, {})
        cur = pinfo.get("price", 0)
        day_pct = pinfo.get("pct", 0)  # 当日涨跌幅

        if cur <= 0:
            lines.append(f"  ⚪ [{entry_window}] [{tier}级] {name}({code}) @{entry:.2f} → 无实时价")
            continue

        change = (cur - entry) / entry * 100
        arrow = "📈" if change > 0 else ("📉" if change < 0 else "➡️")
        status = ""
        if change >= 8:
            status = "🎯 已达止盈"
        elif change <= -3:
            status = "🚨 已触止损"
        elif change > 0:
            status = "✅ 浮盈"
        elif change >= -3:
            status = "⏳ 持有中"
        else:
            status = "⏳ 持有中"

        lines.append(f"  {arrow} [{entry_window}] [{tier}级] {name}({code})")
        lines.append(f"     买入 @{entry:.2f} → 现价 @{cur:.2f} ({change:+.1f}%) | 日涨跌{day_pct:+.1f}% | {status}")

        if change > 0:
            up += 1
        elif change < 0:
            down += 1
        else:
            flat += 1

    if picks:
        hit = up / len(picks) * 100 if picks else 0
        lines.append("")
        lines.append(f"命中: {up}涨/{down}跌/{flat}平 → {hit:.0f}%")

    lines.append("")
    lines.append("> 早盘/盘中推荐=当天收盘结算 | 尾盘/盘后推荐=次日收盘结算")
    return "\n".join(lines)
