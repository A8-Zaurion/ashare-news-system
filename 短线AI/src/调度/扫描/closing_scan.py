"""
定时推送扫描 — 选股扫描 + 复盘。
对应微信推送规格 wechat-push-spec
"""

from datetime import datetime, timezone, timedelta
from src.工具.http_client import curl_get_json
from src.工具.logging_config import get_logger
from src.工具.trading_window import resolve_after

logger = get_logger(__name__)
BEIJING_TZ = timezone(timedelta(hours=8))


def _write_recs_snapshot(picks: list, hot_sectors: list, hours: int, window: str) -> None:
    """9:00/9:30 推送成功后落盘推荐排行快照（v2.7.35）。

    看板 recommendations 接口只读此文件、不再自己现场算 AI（用户"只在9点
    把所有消息汇总→AI调用→推股"）。失败不影响推送本身（静默降级）。
    """
    try:
        import json
        from pathlib import Path
        from datetime import date, datetime as _dt, timezone as _tz, timedelta as _td

        today_str = date.today().isoformat()
        now_bj = _dt.now(_tz(_td(hours=8)))
        wd = now_bj.weekday()
        friday_warning = "⚠️ 周五只观察不买入，周末消息面不确定" if wd == 4 else ""
        next_day = "周一" if wd >= 4 else "明天"

        recs = []
        for i, p in enumerate(picks):
            src_list = sorted(p.get("sources", []))
            recs.append({
                "rank": i + 1,
                "code": p["code"],
                "name": p.get("name", p["code"]),
                "score": p.get("ai_score") or p.get("score") or 0,
                "grade": p.get("grade", "B"),
                "reason": p.get("ai_reason", ""),
                "sources": src_list,
                "is_policy": p.get("is_policy", False),
            })

        data = {
            "mode": "早盘" if window == "早盘" else "午盘",
            "next_trading_day": next_day,
            "lookback_hours": hours,
            "total_news_scanned": len(picks),
            "hot_sectors": [{"name": s, "count": 0} for s in (hot_sectors or [])[:5]],
            "recommendations": recs,
            "friday_warning": friday_warning,
        }
        snap_file = Path(__file__).parent.parent.parent / "配置" / ".recs_snapshot.json"
        snap_file.write_text(json.dumps({"date": today_str, "data": data}, ensure_ascii=False), encoding="utf-8")
        logger.info(f"推荐快照已落盘: {len(recs)}只 → {snap_file.name}")
    except Exception as e:
        logger.warning(f"推荐快照落盘失败(不影响推送): {e}")


def _write_morning_snapshot(picks: list) -> None:
    """9:00/9:30 推送成功后落盘今日追踪快照（v2.7.35）。

    看板 morning_picks 接口只读此文件、不再自己现场算 AI。失败不影响推送。
    """
    try:
        import json
        from pathlib import Path
        from datetime import date

        today_str = date.today().isoformat()
        # v2.10.37（2026-10-17 左总"取消 SAB，只看分数"）：门槛读 `选股策略.yaml → 分数.最低分数`
        # 默认 0 ⇒ 不砍票，只按分数排序（左总"按看板呈现的来买"）。
        _min_score = 0
        try:
            from src.工具.策略配置 import get_strategy
            _min_score = int((get_strategy().get("分数") or {}).get("最低分数", 0) or 0)
        except Exception:
            _min_score = 0
        snapshot = []
        for p in picks:
            # v2.10.37：不再按档位过滤，改按分数门槛
            _sc = p.get("ai_score") or p.get("score") or 0
            if _sc < _min_score:
                continue
            snapshot.append({
                "code": p["code"],
                "name": p.get("name", ""),
                "entry_price": p.get("price", 0),
                "prev_close": p.get("prev_close", 0),
                "score": _sc,
                "window": "早盘",
                # v2.9.32：路1「消息直接点名个股」已下线 → 新纪录恒为 indirect(板块传导)；
                # 字段保留仅为兼容历史快照里的存量 direct 记录。
                "relation": p.get("relation", ""),
                # v2.7.87：补下落盘两个字段——板块归属(来自 ai_penetration 的 conduction_sector)+AI分数
                # （此前 conduction_sector 只有 ai_penetration:328 一处写入、全程无人读取、也不落盘，
                #   导致看板"按受益板块分组"无数据可用；ai_score 同理，不落盘则前端无法按分排序）
                "sector": p.get("conduction_sector", ""),
                "ai_score": p.get("ai_score", 0),
            })
        snap_file = Path(__file__).parent.parent.parent / "配置" / ".morning_snapshot.json"
        snap_file.write_text(json.dumps({"date": today_str, "picks": snapshot}, ensure_ascii=False), encoding="utf-8")
        logger.info(f"今日追踪快照已落盘: {len(snapshot)}只 → {snap_file.name}")
    except Exception as e:
        logger.warning(f"今日追踪快照落盘失败(不影响推送): {e}")


# v2.7.60：_get_top_stocks_from_news / _ai_sab_recommend 两个死函数已删——
# 它们是历史"关键词 BOOST/EXCLUDE 统计 + AI 直接生成 SAB 推荐"的旧路径，
# 已被 get_picks_verified（利空关键词 + AI 六问定档）取代，无调用点。


async def push_sab_scan(window: str, hours: int | None = None, before=None) -> bool:
    """选股扫描推送 — 9:15 早盘 / 12:50 午盘。使用共享选股评分，与看板一致。

    v2.7.15：hours 参数——补推（睡眠错过9:00后唤醒补发）时由 orchestrator 传入
    隔夜窗口 calc_overnight_hours()，避免按当前时间算成盘中1小时窗口导致隔夜消息
    全被排除（8/27 实测候选 77→3 只、S/A 全没）；None 时用原 calc_lookback_hours()。
    """
    from src.调度.复盘.auto_optimize import should_push
    if not should_push("早盘" if window in ("早盘",) else "午盘"):
        return False

    now = datetime.now(BEIJING_TZ)
    if now.weekday() >= 5:
        return False

    emoji = "🌅" if window == "早盘" else "🕐"
    # 统一共享窗口（与看板 calcHours 一致），午盘不再单独收窄
    from src.工具.trading_window import calc_lookback_hours
    if hours is None:
        hours = calc_lookback_hours()

    try:
        # ── 使用共享选股评分引擎（与浏览器看板完全一致）──
        from src.分析.核心.stock_picker import get_picks_verified
        picks = await get_picks_verified(hours=hours, limit=120, before=before)

        # ── P7轨迹检查：3日涨幅>15%直接剔除（v2.10.37：取消档位后对**全部候选**做，原只对 S/A）──
        s_codes = [p["code"] for p in picks]
        if s_codes:
            try:
                from src.分析.质控.signal_quality import check_price_trajectory
                traj_results = await check_price_trajectory(s_codes)
                removed = set()
                for p in picks:
                    code = p["code"]
                    traj = traj_results.get(code, {})
                    if not traj.get("passed", True):
                        logger.info(
                            f"P7轨迹剔除{p['grade']}级: {code} {p.get('name','')} "
                            f"近3日{traj.get('pct_3d',0):+.1f}% 超15%直接拦截"
                        )
                        removed.add(code)
                picks = [p for p in picks if p["code"] not in removed]
            except Exception as _traj_e:
                logger.warning(f"P7轨迹检查异常，跳过: {_traj_e}")

        # ── 板块热度（与看板同一共享引擎：S/A加权 + AI六问穿透推荐/回避）──
        hot_sectors = []
        avoided_sectors = []
        try:
            from src.存储.database import get_sessionmaker
            from src.存储 import repository as repo
            from src.分析.核心.sector_recommender import (
                collect_sectors, build_sector_items, recommend_sectors,
                apply_ai_flags, sort_sector_items,
            )
            sm = get_sessionmaker()
            async with sm() as session:
                items = await repo.list_news(session,
                    # v2.7.90：published_at 为北京时间(naive)，窗口须按北京时间算（原 UTC 写法多放宽 8 小时）
                    # v2.9.12：精确窗口起点（原 "now - hours" 因 ceil 取整会多含最多59分钟过时消息）
                    after=resolve_after(hours), limit=500)
            sector_counter, sector_titles, sector_contents = collect_sectors(items)
            sector_items = build_sector_items(sector_counter, limit=12)
            ai = await recommend_sectors(sector_items, sector_titles, sector_contents)
            sector_items = apply_ai_flags(sector_items, ai)
            sort_sector_items(sector_items)
            for s in sector_items:
                if s["recommended"]:
                    hot_sectors.append(f"{s['sector']}({s['reason']})" if s["reason"] else s["sector"])
                if len(hot_sectors) >= 5:
                    break
            avoided_sectors = [s["sector"] for s in sector_items if s["avoided"]][:3]
            if not hot_sectors:  # AI没给出推荐 → 回退热度榜
                hot_sectors = [f"{s['sector']}({s['mentions']})" for s in sector_items[:5]]
        except Exception as _sec_e:
            logger.warning(f"板块推荐失败，回退热度榜: {_sec_e}")
            try:
                hot_sectors = [f"{s}({c})" for s, c in sector_counter.most_common(12)][:6]
            except Exception:
                hot_sectors = []

        # ── v2.7.88：行业看好度打分 + 落盘（统一板块口径）──
        # 拿 picks 里传导票的行业(同花顺行业, v2.10.97)去重 → AI 打 0-100 看好度分 → 写 .sector_scores.json
        # 看板顶部板块栏 与 今日追踪分组 共用这一份 → 名字/分数/顺序三统一
        try:
            import json as _json
            from pathlib import Path as _Path
            from src.分析.核心.sector_recommender import score_industries
            _ctx: dict = {}
            for _p in picks:
                _sec = _p.get("conduction_sector")
                if not _sec:
                    continue
                _ctx.setdefault(_sec, [])
                for _t in (_p.get("titles") or [])[:2]:
                    if _t and _t not in _ctx[_sec]:
                        _ctx[_sec].append(_t)
            if _ctx:
                _scored = await score_industries(list(_ctx.keys()), _ctx)
                if _scored:
                    _sf = _Path(__file__).parent.parent.parent / "配置" / ".sector_scores.json"
                    _sf.write_text(_json.dumps(
                        {"date": now.date().isoformat(), "sectors": _scored},
                        ensure_ascii=False), encoding="utf-8")
                    logger.info(f"行业看好度分已落盘: {len(_scored)}个 → {_sf.name}")
        except Exception as _ise:
            logger.warning(f"行业看好度打分失败(不影响推送): {_ise}")

        # ── 操作方向 + 一句话理由（v2.10.36：改走 WorkBuddy 预计算，早盘**绝不**调 DeepSeek）──
        # 预计算键 `push_reasons`（WorkBuddy 预判；本环节输入=当日选出的票，故只能服务跑完后判）。
        # 读不到 → 用消息标题拼一句话兜底（纯规则），**不再回退 DeepSeek**
        # （左总 2026-10-12："早上全部交给你，不要用任何 DeepSeek 的额度"）。
        direction = "待确认"
        ai_reasons: dict[str, str] = {}
        try:
            from src.分析.核心.预计算 import get as _pre
            _pr = _pre("push_reasons") or {}
            if _pr:
                direction = str(_pr.get("direction") or "待确认")
                _by_code = {str(x.get("code")): str(x.get("reason") or "")
                            for x in (_pr.get("picks") or []) if isinstance(x, dict)}
                for p in picks:
                    _r = _by_code.get(str(p.get("code")))
                    if _r:
                        ai_reasons[p["code"]] = _r
                logger.info(f"推送文案：用预计算结果（未调 LLM）direction={direction}"
                            f" 理由 {len(ai_reasons)} 条")
        except Exception as e:
            logger.warning(f"推送文案预计算读取失败（不影响推送）: {e}")
        # 兜底：预计算没给理由的票 → 用消息标题拼一句话（纯规则，零 AI）
        for p in picks:
            if not ai_reasons.get(p.get("code")):
                _t = "；".join(p.get("titles", [])[:1])
                if _t:
                    ai_reasons[p["code"]] = _t

        # ── v2.10.37（2026-10-17 左总"取消 SAB，只看分数"）：不再按档位分组，改为按分数排序平铺 ──
        tiers: dict[str, list] = {}                    # 兼容历史调用，恒为空
        ranked = sorted(
            picks,
            key=lambda x: (x.get("ai_score") or x.get("score") or 0),
            reverse=True,
        )

        lines = [f"{emoji} {window}AI扫描", "", f"操作方向: {direction}", ""]
        if hot_sectors:
            lines.append(f"看好的板块: {' | '.join(hot_sectors[:5])}")
        if avoided_sectors:
            lines.append(f"⚠️ 回避板块: {' | '.join(avoided_sectors)}")
        lines.append("")

        has_any = False
        # v2.10.37（2026-10-17 左总"取消 SAB"）：不分档，按分数从高到低平铺（上限 120 只，与看板一致）
        _show_limit = 120
        if ranked:
            has_any = True
            for p in ranked[:_show_limit]:
                code = p["code"]
                name = p.get("name", "")
                display = f"{name}({code})" if name else code
                _sc = p.get("ai_score") or p.get("score") or 0
                lines.append(f"{display}  {int(_sc)}分" if _sc else display)
            lines.append("")

        if not has_any:
            lines.append("⚪ 当前无高确定性机会")
            lines.append("狙击手模式：没好机会不硬推。")



        # ── 缓存本次结果，供纠错函数对比（v2.7.12 上限同步放宽；v2.7.18 S30/A40/B60）──
        global _last_scan_result
        # v2.10.37（2026-10-17"取消 SAB"）：不再按档位分列，改为「候选」单列（按分数序）
        _last_scan_result[window] = {
            "候选": [{"code": p["code"], "name": p.get("name", ""),
                     "reason": ai_reasons.get(p["code"], "")}
                    for p in ranked[:60]],
        }

        # ── 快照落盘（v2.7.83）：在微信推送**前**无条件写——错过9:00后的补推、
        # 或微信推送失败/中断，看板今日追踪仍能拿到当天快照（"交易日当天不论
        # 多晚打开都有9点式快照"）；微信推送成败只决定胜率记不记录，不再卡快照。
        # v2.10.37（2026-10-17"取消 SAB"）：落盘用**分数序**（ranked），rank 即分数排名
        _write_recs_snapshot(ranked, hot_sectors, hours, window)
        _write_morning_snapshot(ranked)

        import sys; sys.path.insert(0, r"C:\Users\44924\Desktop\hello\微信推送")
        from 推送控制器 import push_sab_scan as _push_sab_scan
        ok = await _push_sab_scan(emoji, window, lines)

        # 记录推荐（v2.7.12：修复"推了不记"——原来每档只记前8，推送21只只记10只，胜率漏统计）
        # v2.7.83：仅微信推送成功才记录胜率（推了才算），快照落盘已提到推送前。
        #   ⚠️ v2.10.74 起早盘微信推送已关（PUSH_MORNING_SCAN=False，push_sab_scan 恒返回 True），
        #   所以现在是「选股跑成就记」，不再依赖微信通道。
        # v2.10.74（2026-10-18 取消 SAB 收尾）：旧代码按 tiers 分档记录（S30/A40/B60），
        #   但取消 SAB 后 tiers 恒为空 → **一条都不记**，胜率统计从 10-17 起直接断流。
        #   改为按分数序记录，口径 = "推送了什么就记什么"（展示上限 120，与看板一致）。
        #   回滚：从 closing_scan.py.bak-取消SAB记录 恢复。
        if ok:
            for p in ranked[:_show_limit]:
                try:
                    from src.调度.复盘.performance_tracker import record_pick
                    await record_pick(
                        p["code"], p.get("name", p["code"]),
                        f"{window}扫描", p.get("price", 0),
                        prev_close=p.get("prev_close", 0) or 0,
                        entry_window=window,
                        # v2.7.92：补记归因字段——事后才能按"板块传导 vs 消息直接点名""分数段"复盘
                        sector=p.get("conduction_sector", "") or "",
                        score=p.get("ai_score") or p.get("score") or 0,
                    )
                except Exception as e:
                    logger.warning(f"记录推荐失败（该票不进胜率统计）：{type(e).__name__}: {e}")
        return ok
    except Exception as e:
        logger.error(f"{window}扫描失败: {e}")
        return False



# v2.10.59（2026-10-17 全系统清理）：_last_scan_result + push_sab_correction() **整体删除**。
#   理由：9:30 确认推送自 v2.7.50 起已停用，函数**零调用**（160 行死代码），_last_scan_result 只服务于它。
#   回滚：从 closing_scan.py.bak-清理死函数 恢复。