"""v2.10.53（2026-10-15 左总"人工深筛"）：**人工入选 → 受益链**。

左总在【消息看板】点「＋ 入选」→ 该消息进入「入选深筛」；
再点该条的「🔗 分析」→ 本模块给它跑受益链（消息 → 受益链 → 板块）
→ 结果落 `配置/.manual_benefit_chain.json` → 看板顶部区域展示。

🔴 v2.10.54（2026-10-17 左总"取消马上开始分析，我要手动点才分析"）：
   **不再有定时自动跑**。触发**只有**看板 POST `/news-board/deep-analyze` 这一条路径。
   旧行为（服务侧 60s 扫一遍自动跑）已删除。

与自动深筛的关系：本模块**独立于选股链路**，不写 `.deep_filtered_news.json`、不影响出票。
"""
import json
import re
import time
from datetime import date
from pathlib import Path

from src.工具.logging_config import get_logger

logger = get_logger(__name__)

_MANUAL = ".manual_deep_news.json"          # 人工点选的 id（看板写入）
_RESULT = ".manual_benefit_chain.json"      # 受益链结果（本模块写、看板读）
_RESET_MARK = ".manual_deep_reset.json"     # v2.10.138：今天是否已自动清过（防开机补清误伤）

# ── v2.10.75（2026-10-18 左总"入选并分析的同时就把股票选出来"）────────────
#   旧流程：点「🔗 分析」只出受益链板块，股票要等 09:15 定时扫描。
#   新流程：受益链落盘后**立刻**按这些板块出票 → 写看板快照（.morning_snapshot.json
#           / .recs_snapshot.json）→ 看板下一次刷新就能看到股票，不用等 9:15。
#   ⚠️ 出票是后台任务（不阻塞接口返回），并做**防重入**：连续点几条只会跑一轮。
_REFRESHING = False

# 🔴 v2.10.130（2026-10-22 08:10 左总"点了一个分析出结果后马上点下一个，就分析不成功"）：
#   原来 `refresh_picks_from_manual` 的防重入是"**正在跑就直接 return 0（丢弃）**"。
#   实测日志（08:07:09 点第一条、08:07:14 点第二条）：
#     · 两条受益链都算完了（都写进了 .manual_benefit_chain.json）
#     · 但第二条触发出票时第一条正在跑 ⇒ 被"跳过本次重复触发" ⇒ 看板看不到它的票 ⇒ 像失败
#   ⇒ 改成**排队补跑**：忙时只记标记，等当前这轮跑完自动再跑一次（会把新落盘的受益链一起带上）。
_REFRESH_PENDING = False


def _cfg() -> Path:
    return Path(__file__).resolve().parent.parent.parent / "配置"


def load_manual_ids() -> list:
    """读人工入选的消息 id（当天快照，跨天自动失效）。"""
    f = _cfg() / _MANUAL
    if not f.exists():
        return []
    try:
        d = json.loads(f.read_text(encoding="utf-8"))
        if isinstance(d, dict) and d.get("date") == date.today().isoformat():
            return [str(x) for x in (d.get("ids") or []) if x]
    except Exception:
        pass
    return []


def load_result() -> dict:
    """读受益链结果（当天快照）。结构 {"date","ts","items":{news_id:{"title","chain","sectors"}}}"""
    f = _cfg() / _RESULT
    empty = {"date": date.today().isoformat(), "ts": "", "items": {}}
    if not f.exists():
        return empty
    try:
        d = json.loads(f.read_text(encoding="utf-8"))
        if isinstance(d, dict) and d.get("date") == date.today().isoformat():
            d.setdefault("items", {})
            return d
    except Exception:
        pass
    return empty


def _save_result(d: dict) -> None:
    # 🔴 v2.10.129（2026-10-21 23:22 左总"两个分析一起点，马上回退，两个都取消"）：
    #   原来直接 `write_text(json.dumps(d))` 覆盖写。两个分析并发时：
    #     A 读 res(还没有B) → 算A → 写 res(A)
    #     B 读 res(还没有A) → 算B → 写 res(B)  ← **把 A 的结果整个覆盖掉**
    #   表现就是"两个分析都消失"。改成**原子写**（先写 .tmp 再 replace），
    #   至少不会留下半截文件；并发覆盖由调用方（news_board 的全局锁）串行化解决。
    try:
        p = _cfg() / _RESULT
        tmp = p.with_name(p.name + ".tmp")
        tmp.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
        tmp.replace(p)
    except Exception as e:
        logger.warning(f"人工受益链落盘失败: {e}")


def reset_if_due(after_hour: int = 16) -> dict:
    """v2.10.138（2026-10-22 19:58 左总「假如中途关机，我在5点开机怎么办」）：

    **开机补清**。16:00 那次是 apscheduler 定时任务 —— 服务没在跑就不会执行，
    所以"16:00 关机、17:00 才开机"会整天不清，面板继续挂着白天的旧条目。

    ⇒ 服务启动时调用本函数：**已过 16:00 且今天还没清过** → 立刻清一次。

    🔴 为什么必须判"今天还没清过"（`.manual_deep_reset.json` 标记）：
       他 17:00 开机 → 补清（清掉白天的）→ 然后筛了几条新消息入选 → 20:00 又重启
       如果启动时无条件清，就会把**他刚筛的**也抹掉。标记保证**一天只自动清一次**。

    返回 `{}` 表示没到时间 / 今天已清过（调用方当作"什么都没做"）。
    """
    from datetime import datetime
    if datetime.now().hour < after_hour:
        return {}
    if load_reset_mark():
        return {}
    return reset_today()


def load_reset_mark() -> str:
    """今天自动清空的时间戳（`YYYY-MM-DD HH:MM:SS`）；今天没清过返回空串。"""
    try:
        f = _cfg() / _RESET_MARK
        if f.exists():
            d = json.loads(f.read_text(encoding="utf-8"))
            if isinstance(d, dict) and d.get("date") == date.today().isoformat():
                return str(d.get("at") or "")
    except Exception:
        pass
    return ""


def _save_reset_mark() -> None:
    try:
        p = _cfg() / _RESET_MARK
        tmp = p.with_name(p.name + ".tmp")
        tmp.write_text(json.dumps({"date": date.today().isoformat(),
                                   "at": time.strftime("%Y-%m-%d %H:%M:%S")},
                                  ensure_ascii=False), encoding="utf-8")
        tmp.replace(p)
    except Exception as e:
        logger.warning(f"入选深筛清理标记写入失败（不影响清空）: {e}")


def reset_today(archive: bool = True) -> dict:
    """v2.10.136（2026-10-22 19:30 左总「收盘了你就可以把这个去除了，
    只需要保留短线看板的就行了，到了次日也要一并更新」）：

    **清空「入选深筛 · 受益链」面板当天的记录**（人工入选 id + 受益链结果）。

    为什么需要：`load_manual_ids()` 只按 `date` 判断跨天失效 —— 所以**次日会自动清**，
    但**当天收盘后不清**。左总晚上要筛新消息时，面板里还挂着白天（甚至昨天发布）的一堆
    旧条目，挡住视线。

    边界（重要）：
      · **消息本身一条不删**（`news_items` 完全不动），只清"入选标记 + 分析结果"
      · 清之前**归档**到 `日志/入选深筛归档/YYYY-MM-DD.json`，同一天多次清空会追加成 runs
      · 本来就没东西 → 直接返回，不产生空归档（但仍打"今天已清过"标记）
      · 不判断日期/交易时段，由调用方决定何时清（orchestrator 16:00 定时 + 开机补清）
    """
    cfg = _cfg()
    man = cfg / _MANUAL
    out = {"ids": 0, "items": 0, "archived": ""}

    ids: list = []
    if man.exists():
        try:
            d = json.loads(man.read_text(encoding="utf-8"))
            if isinstance(d, dict):
                ids = [str(x) for x in (d.get("ids") or []) if x]
        except Exception:
            pass
    items = (load_result().get("items") or {})

    if not ids and not items:
        _save_reset_mark()      # v2.10.138：空转也算"今天处理过"，避免开机补清反复判
        return out

    today = date.today().isoformat()

    if archive:
        try:
            # 归档放**项目根**的 `日志/`（与 system.log 同级）。
            # `_cfg()` = 短线AI/src/配置 ⇒ 项目根 = cfg.parent.parent（不是 cfg.parent=src）。
            ad = cfg.parent.parent / "日志" / "入选深筛归档"
            ad.mkdir(parents=True, exist_ok=True)
            ap = ad / f"{today}.json"
            runs = []
            if ap.exists():
                try:
                    old = json.loads(ap.read_text(encoding="utf-8"))
                    runs = old.get("runs") or []
                except Exception:
                    runs = []
            runs.append({"ts": time.strftime("%Y-%m-%d %H:%M:%S"),
                         "ids": ids, "items": items})
            tmp = ap.with_name(ap.name + ".tmp")
            tmp.write_text(json.dumps({"date": today, "runs": runs},
                                      ensure_ascii=False, indent=1), encoding="utf-8")
            tmp.replace(ap)
            out["archived"] = str(ap)
        except Exception as e:
            logger.warning(f"入选深筛归档失败（继续清空，不阻塞）: {e}")

    try:
        tmp = man.with_name(man.name + ".tmp")
        tmp.write_text(json.dumps({"date": today, "ids": []}, ensure_ascii=False),
                       encoding="utf-8")
        tmp.replace(man)
    except Exception as e:
        logger.warning(f"入选深筛清空失败: {e}")
        return out

    _save_result({"date": today, "ts": "", "items": {}})

    out["ids"] = len(ids)
    out["items"] = len(items)
    _save_reset_mark()          # v2.10.138：标记今天已自动清过
    logger.info(f"入选深筛已清空：{len(ids)} 条入选 / {len(items)} 条结果"
                f"（已归档 {out['archived'] or '无'}；消息本身未删）")
    return out


def _fetch_news(ids: list) -> dict:
    """按 id 取消息（只取 title/content），返回 {id: Row}。"""
    import sqlite3
    if not ids:
        return {}
    db = Path(__file__).resolve().parent.parent.parent / "存储" / "ashare_news.db"
    if not db.exists():
        return {}
    con = sqlite3.connect(str(db))
    con.row_factory = sqlite3.Row
    try:
        q = ",".join("?" * len(ids))
        rows = con.execute(
            f"SELECT id,title,content FROM news_items WHERE id IN ({q})", ids).fetchall()
    finally:
        con.close()
    # v2.10.54：转成普通 dict —— sqlite3.Row 不支持 .get()，下游多处按 dict 用会拿不到值
    return {r["id"]: dict(r) for r in rows}


def drop_result(news_ids: list) -> int:
    """v2.10.54（2026-10-17 左总"取消入选要能回退"）：删掉这些消息已算好的受益链结果。

    「取消入选」时必须调用，否则顶部区域/结果文件里还残留着这条的受益链，
    左总体感就是"取消了还赖在那儿不走"。
    """
    if not news_ids:
        return 0
    res = load_result()
    items = res.get("items") or {}
    n = 0
    for i in news_ids:
        if str(i) in items:
            items.pop(str(i), None)
            n += 1
    if n:
        res["items"] = items
        res["date"] = date.today().isoformat()
        _save_result(res)
    return n


def _same_event(a: str, b: str) -> bool:
    """两条标题是不是同一件事（共享 ≥8 个连续汉字，或一方包含另一方前 10 字）。"""
    import re as _re

    from src.分析.关键词筛选.keyword_filter import _lcs
    x = _re.sub(r"[^\u4e00-\u9fa5A-Za-z0-9]", "", a or "")
    y = _re.sub(r"[^\u4e00-\u9fa5A-Za-z0-9]", "", b or "")
    if not x or not y:
        return True                       # 空标题无法判断，放行（不误杀）
    if x[:10] in y or y[:10] in x:
        return True
    return _lcs(x, y) >= 6


async def _load_window_news() -> list:
    """读当天窗口消息（供出票时构建"个股当天利好/利空表"）。取不到 → 空列表。"""
    try:
        from src.工具.trading_window import calc_lookback_hours, resolve_after
        from src.存储.database import get_sessionmaker
        from src.存储 import repository as repo
        sm = get_sessionmaker()
        async with sm() as session:
            return await repo.list_news(
                session, after=resolve_after(calc_lookback_hours()), limit=3000)
    except Exception as e:
        logger.warning(f"人工出票读窗口消息失败（降级为「无消息」继续）: {e}")
        return []


async def refresh_picks_from_manual() -> int:
    """v2.10.75：**人工受益链结果 → 立刻出票 → 写看板快照**。返回出票数。

    触发点：`run_manual_benefit_chain` 落盘后的后台任务（看板点「🔗 分析」）。
    输入：`.manual_benefit_chain.json` 里所有带 `sectors` 的条目（= 你入选并分析过的）。
    输出：`.morning_snapshot.json`（看板今日追踪）+ `.recs_snapshot.json`（推荐榜）。

    ⚠️ 全程 `manual_pass(True)` —— 次日 08:00~09:40 你补做的那几条不会被早盘闸门拦住。
    ⚠️ 失败只记日志，绝不影响已经算好的受益链结果。
    """
    global _REFRESHING, _REFRESH_PENDING
    if _REFRESHING:
        # v2.10.130：不再丢弃 —— 打标记，当前这轮跑完会自动补跑一次
        _REFRESH_PENDING = True
        logger.info("人工出票正在跑 → 已标记待补跑（本轮结束后自动再跑一次）")
        return 0
    _REFRESHING = True
    try:
        res = load_result()
        items = res.get("items") or {}
        chains = [
            {"title": v.get("title", ""), "chain": v.get("chain", ""),
             "sectors": [s for s in (v.get("sectors") or []) if s],
             "landing": v.get("landing", "")}
            for v in items.values()
        ]
        chains = [c for c in chains if c["sectors"]]
        if not chains:
            logger.info("人工出票：还没有算出板块的入选消息 → 不出票")
            return 0

        from src.分析.核心.llm_client import manual_pass
        from src.分析.核心.ai_penetration import picks_from_chains

        manual_pass(True)      # 人工亲手触发 → 早盘也放行 DeepSeek
        try:
            news_items = await _load_window_news()
            picks = await picks_from_chains(chains, news_items)
        finally:
            manual_pass(False)

        if not picks:
            logger.info("人工出票：本轮没有候选（板块没挑出股 / 六问全淘汰）")
            return 0

        # 落看板快照（与 09:15 扫描写的是同一对文件，看板立刻能读到）
        from src.调度.扫描.closing_scan import _write_morning_snapshot, _write_recs_snapshot
        _write_morning_snapshot(picks)
        _write_recs_snapshot(picks, [c["sectors"][0] for c in chains], 0, "早盘")
        logger.info(f"人工出票完成：{len(picks)} 只已写上看板快照（看板刷新即见）")

        # 🔴🔴 v2.10.77（2026-10-18 19:00 左总"短线看板上还是没有我已经分析出来的消息"）：
        #   原来人工分析只写「股票快照」，**没写「消息→板块→个股」三列链路**
        #   （`_dump_board_links` 只在自动选股 ai_penetration 里调用）
        #   ⇒ 总看板那个三列区域永远停在旧日期（实测还停在 10-16 09:21）。
        #   这里补写一次 .board_links.json（纯追加，失败只记日志、不影响出票）。
        try:
            from src.分析.核心.ai_penetration import _dump_board_links
            for _p in picks:      # picks 里字段叫 sector；_dump_board_links 认 conduction_sector
                if not _p.get("conduction_sector"):
                    _p["conduction_sector"] = _p.get("sector", "") or ""

            # 🔴 v2.10.96（2026-10-20 09:41 左总"有板块没股票，你再怎么也要给我选几只"）：
            #   六问定档会把某些板块的票全砍（钨/黄金/面板/半导体设备这些大市值板块），
            #   于是链路里出现"受益个股 0 / 今日无票"。这里给**0 票的板块补 3 只**，
            #   ⚠️ 仅补到展示层（.board_links.json），**不进 picks、不进模拟盘**，
            #   不影响任何选股/交易判断。
            try:
                from src.分析.核心.ai_penetration import _load_code_name_map
                from src.工具.sector_constituents import get_sector_constituents
                _have = {(_p.get("conduction_sector") or "") for _p in picks}
                _all_secs = [x for c in chains for x in (c.get("sectors") or [])]
                _nm = _load_code_name_map()
                for _sec in dict.fromkeys(_all_secs):
                    if not _sec or _sec in _have:
                        continue
                    _mem = await get_sector_constituents(_sec)
                    for _c in (_mem or [])[:3]:
                        picks.append({
                            "code": _c, "name": _nm.get(_c, _c), "ai_score": 0,
                            "grade": "B", "sector": _sec,
                            "conduction_sector": _sec, "fallback": True,
                            "titles": [f"{_sec}板块（六问全砍，展示用兜底）"],
                        })
                    if _mem:
                        logger.info(f"链路兜底[{_sec}]：六问后 0 票 → 补 3 只展示用")
            except Exception as _e2:
                logger.debug(f"链路兜底失败（不影响出票）: {_e2}")

            _dump_board_links(chains, picks, news_items)
            logger.info(f"人工分析三列链路已落盘：消息 {len(chains)} 条 / 股票 {len(picks)} 只")
        except Exception as e:
            logger.warning(f"三列链路落盘失败（不影响出票）: {type(e).__name__}: {e}")

        # v2.10.76（2026-10-18 取消 SAB 收尾）：人工出票已是现在的主线
        #   （09:15 定时扫描已停用 MORNING_SCAN_ENABLED=False），但它只写快照不记账
        #   → performance.json 断流、胜率统计永远不更新。这里补记一次。
        #   同日+同股+同时段由 record_pick 自动去重，重复点「🔗 分析」不会重复记账。
        try:
            from src.调度.复盘.performance_tracker import record_pick
            for p in picks:
                await record_pick(
                    p["code"], p.get("name", p["code"]), "人工分析",
                    p.get("price", 0),
                    prev_close=p.get("prev_close", 0) or 0,
                    entry_window="早盘",
                    sector=p.get("conduction_sector", "") or "",
                    score=p.get("ai_score") or p.get("score") or 0,
                )
            logger.info(f"人工出票已记账 {len(picks)} 只（供胜率统计）")
        except Exception as e:
            logger.warning(f"人工出票记账失败（不影响出票）: {type(e).__name__}: {e}")
        return len(picks)
    except Exception as e:
        logger.warning(f"人工出票失败（不影响分析结果）: {type(e).__name__} {e}")
        return 0
    finally:
        _REFRESHING = False
        # 🔴 v2.10.130：跑完检查有没有"排队等着"的触发 → 有就自动补跑一次
        #   （新落盘的受益链会被这一轮带上；再触发也不会无限递归，因为 pending 只置一次）
        if _REFRESH_PENDING:
            _REFRESH_PENDING = False
            logger.info("检测到待补跑的出票请求 → 立即补跑一次")
            try:
                import asyncio as _aio
                _aio.create_task(refresh_picks_from_manual())
            except Exception as _e:
                logger.warning(f"补跑出票启动失败: {_e}")


# ══════════════════════════════════════════════════════════════════
# v2.10.146（2026-11-05 09:00 左总"一条消息里有很多好内容，怎么只出银行和证券"）
#
# 问题：财联社「晚间新闻精选」这类**汇总型消息**——445 字里塞了 6 个互不相关的主题
#   （央行逆回购 / DRAM涨价 / 空芯光纤 / 公司回购 / AI主线 / 个股公告），
#   但入库时是**一条**记录，受益链只输出一条 → 6 个主题只出 1 个方向（银行、证券）。
#
# 解法：**分析时拆**（不动采集、不动初筛、不动下游）。
#   识别汇总型 → 按编号拆成子主题 → 每个子主题单独调一次受益链 → 板块求并集。
#   · 初筛成本不变（它本来就整条读、只判利好/中性/利空）
#   · 只增加受益链调用次数：一条汇总消息 1 次 → 3~6 次（每天多约 0.1~0.3 元）
#   · 下游零改动：`links` 结构本来就支持"一条消息连多个板块"
# ══════════════════════════════════════════════════════════════════
_DIGEST_HINT = ("精选", "盘点", "汇总", "要闻", "简报", "速递", "一览", "摘要")
_NUM_SPLIT = re.compile(r"(?=^\s*\d{1,2}、)", re.M)


def _split_digest(title: str, content: str, max_items: int = 8) -> list[str]:
    """汇总型消息按编号拆子主题。不是汇总型 → 返回 [title]（长度 1，调用方按原逻辑走）。"""
    if not content or not any(h in (title or "") for h in _DIGEST_HINT):
        return [title]
    parts = [p.strip() for p in _NUM_SPLIT.split(content) if p.strip()]
    parts = [p for p in parts
             if re.match(r"^\d{1,2}、", p) and len(p) >= 15]
    if len(parts) < 3:
        return [title]
    return [p[:300] for p in parts[:max_items]]


async def run_manual_benefit_chain(force_ids: list | None = None) -> int:
    """跑受益链。返回本次处理条数（0 = 无待办/失败）。

    force_ids=None  → 只跑"人工入选里还没跑过受益链的"（兼容旧调用）
    force_ids=[...] → **强制重跑这些 id**（左总在看板点「🔗 分析」就是这条路径，
                      已有结果也会重算，因为他要的是"我点才分析"）

    ⚠️ v2.10.54（2026-10-17）：**不再由定时任务自动调用** —— 左总要求
       "我要手动点击分析才能开始分析"。触发只剩看板 POST /news-board/deep-analyze。
    """
    ids = load_manual_ids()
    if not ids:
        return 0

    res = load_result()
    items = res.setdefault("items", {})
    if force_ids:
        want = {str(i) for i in force_ids}
        todo = [i for i in ids if i in want]      # 强制重跑：不看是否已有结果
    else:
        todo = [i for i in ids if i not in items]
    if not todo:
        return 0

    by_id = _fetch_news(todo)
    ordered = [by_id[i] for i in todo if i in by_id]
    if not ordered:
        return 0

    from src.分析.核心.benefit_chain import infer_benefit_chain, news_to_deep_read
    from src.分析.核心.llm_client import manual_pass
    # v2.10.75：你亲手点的分析 → 早盘闸门（08:00~09:40）也放行 DeepSeek。
    #   你的选题窗口是"收盘后到次日 09:15"，晚上本来不受限；这层只为早上补做那几条。
    # v2.10.146：汇总型消息 → 拆子主题逐条分析，板块求并集（详见文件顶部 _split_digest 注释）
    async def _chain_for(_one) -> list:
        _subs = _split_digest(str(_one.get("title") or ""), str(_one.get("content") or ""))
        if len(_subs) <= 1:
            return await infer_benefit_chain(news_to_deep_read([_one]), use_cache=False)
        logger.info(f"汇总型消息拆分：{len(_subs)} 个子主题 → 逐条分析（v2.10.146）")
        _acc, _why = [], []
        for _s in _subs:
            try:
                _r = await infer_benefit_chain(
                    news_to_deep_read([{"title": _s, "content": _s}]), use_cache=False)
            except Exception as _e:
                logger.warning(f"子主题分析失败（继续下一条）: {type(_e).__name__} {_e}")
                continue
            for _c in (_r or []):
                _acc += [str(x) for x in (_c.get("sectors") or [])]
                if _c.get("chain"):
                    _why.append(str(_c["chain"]))
        _seen, _merged = set(), []
        for _x in _acc:
            if _x not in _seen:
                _seen.add(_x)
                _merged.append(_x)
        logger.info(f"汇总消息合并板块：{len(_subs)} 个子主题 → {len(_merged)} 个板块 {_merged[:6]}")
        return [{"title": str(_one.get("title") or ""),
                 "chain": "；".join(_why[:4]), "sectors": _merged, "landing": ""}]

    manual_pass(True)
    try:
        # 🔴 v2.10.132（2026-10-22 08:32 左总"只能用一次分析，再点还是不行"）：
        #   **批量送 AI 会串行**（一次给 N 条，AI 常把 N 份结果都写成第一条的内容），
        #   下面的标题校验一旦判不一致就 `continue` 丢弃 ⇒ 那条 sectors 为空
        #   ⇒ 前端永远显示「待分析」⇒ 左总点几次都一样（白烧 N 次钱、一条也出不来）。
        #   ⇒ 改成**逐条送**：每次只给 1 条，AI 不可能串行，校验也不会误杀。
        #   成本几乎不变（批量 15K tokens vs 单条 4K×N，且不会白跑）。
        if len(ordered) > 1:
            chains = []
            for _pos, _one in enumerate(ordered):
                try:
                    # v2.10.143：手动分析必须绕过「本小时缓存」，否则第二条起会拿到第一条的结果
                    _c = await _chain_for(_one)
                    # 单条时 AI 回传的 index 一定是 0 → 重新标成它在 ordered 里的位置，
                    # 保证下面的 idx2id 能对上（不能用 list.index，内容相同的 dict 会取错）
                    for _x in (_c or []):
                        _x = dict(_x)
                        _x["index"] = _pos
                        chains.append(_x)
                except Exception as _e1:
                    logger.warning(f"受益链单条失败（继续下一条）: {type(_e1).__name__} {_e1}")
            logger.info(f"受益链逐条分析完成：{len(ordered)} 条 → {len(chains)} 份结果")
        else:
            # v2.10.143：同上，手动分析不用缓存
            chains = await _chain_for(ordered[0])
    except Exception as e:
        logger.warning(f"人工受益链异常（本轮不落盘，下轮重试）: {e}")
        return 0
    finally:
        manual_pass(False)

    # 受益链返回按 index 对应输入顺序 → 映射回 news id
    # v2.10.54 修：早先受益链**不返回 index** ⇒ 这里全对不上 ⇒ "0 条推出版块"。
    #   现在 benefit_chain 已回传 index；仍保留"按顺序兜底"以防旧返回格式。
    idx2id = {i: r["id"] for i, r in enumerate(ordered)}
    got: dict = {}
    for seq, c in enumerate(chains or []):
        i = None
        try:
            i = int(str(c.get("index")).strip())
        except (TypeError, ValueError):
            i = seq if seq < len(ordered) else None
        if i is None:
            continue
        nid = idx2id.get(i)
        if nid:
            # 🔴 v2.10.69（2026-10-18 左总发截图："同一个事件显示 3 遍"）：
            #    真因不是去重没做，而是 **AI 批量返回时输出串了** ——
            #    3 个 id 对应 3 条完全不同的消息（电摩国标/普惠养老/城镇供热），
            #    但 3 份受益链全写成了第一条（电摩国标）的内容，标题/链/板块一模一样。
            #    ⇒ 这里做**标题一致性校验**：AI 回传的 title 跟输入那条不是同一件事 → 丢弃。
            # 🔴 v2.10.93（2026-10-20 09:25 左总"又没分析出来，别一直浪费我钱"）：
            #   标题一致性校验（防 AI 串行）**只在批量 ≥2 条时有意义**。
            #   只有 1 条时 AI 不可能串行，但返回标题常被它自己改写/缩写 →
            #   `_same_event` 判不一致 → 结果被丢弃、白花一次调用（氦气那条实测反复中招）。
            #   改为：单条时跳过校验。
            if len(ordered) > 1 and not _same_event(str(c.get("title") or ""),
                                                   str(by_id[nid].get("title") or "")):
                logger.warning(
                    f"受益链疑似串行，丢弃：输入「{str(by_id[nid].get('title') or '')[:28]}」"
                    f" ← 返回「{str(c.get('title') or '')[:28]}」")
                continue
            got[nid] = {
                "title": str(c.get("title") or by_id[nid].get("title") or ""),
                "chain": str(c.get("chain") or ""),
                "sectors": [str(s) for s in (c.get("sectors") or [])],
                "landing": str(c.get("landing") or ""),
            }

    # ⚠️ 即使某条没返回（AI 判"落地兑现/例行"→ 板块为空），也要标记已处理，
    #    否则会反复重跑、白烧钱。
    # ⚠️ v2.10.54：必须用赋值而不是 setdefault —— 否则「🔗 分析」强制重跑时
    #    新结果会被旧结果挡住、永远更新不了。
    for nid in todo:
        items[nid] = got.get(nid) or {
            "title": str(by_id[nid]["title"] or "") if nid in by_id else "",
            "chain": "", "sectors": [], "landing": "",
        }

    res["date"] = date.today().isoformat()
    res["ts"] = time.strftime("%Y-%m-%d %H:%M:%S")
    _save_result(res)
    logger.info(f"人工受益链: 处理 {len(todo)} 条（{len(got)} 条推出版块）")

    # ── v2.10.75：板块已出 → **立刻出票上看板**（后台跑，接口立即返回、页面不卡）──
    #   左总："入选并分析的同时就开始在短线看板上呈现，股票同时选出来"
    try:
        import asyncio
        asyncio.create_task(refresh_picks_from_manual())
    except Exception as e:
        logger.warning(f"触发出票失败（不影响分析结果）: {type(e).__name__} {e}")

    return len(todo)
