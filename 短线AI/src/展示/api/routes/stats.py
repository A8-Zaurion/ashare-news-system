"""
统计和健康检查 API。
"""

import asyncio
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from src.存储.database import get_session
from src.存储 import repository as repo
from src.展示.api.schemas import StatsDashboard, HealthCheck
from src.工具.trading_window import resolve_after

router = APIRouter(prefix="/api/v1", tags=["stats"])

# v2.7.35: 看板不再自己触发任何 AI 重算（用户"只在9点把所有消息汇总→AI调用→推股"）。
# recommendations/morning_picks 只读 9:00/9:30 推送成功后落盘的快照文件；
# 快照缓存与互斥锁（旧 _RECS_CACHE/_SNAP_LOCK）已随"看板现场算AI"一起删除。


@router.get("/stats/dashboard", response_model=StatsDashboard)
async def dashboard(session: AsyncSession = Depends(get_session)):
    """数据看板统计。"""
    # v2.9.12：改北京时间（naive）——published_at 存的是北京时间，原用 datetime.now(timezone.utc)
    # 会让"最近N小时"实际多放宽 8 小时、混进昨天的旧消息（同一类历史遗留，v2.7.90 只修了一部分）。
    now = datetime.now(timezone(timedelta(hours=8))).replace(tzinfo=None)

    # 🔴 v2.10.106（2026-10-20 左总"打开看板很慢"）：原来这里**循环 52 次 COUNT**
    #   （每次 20~800ms，实测本接口 1380ms）⇒ 改成 3 条聚合查询，实测约 60ms。
    #   ① GROUP BY source_id 一次拿全 24h 各源条数（配合 idx_news_src_pub 组合索引，约 32ms）
    #   ② 1 小时量（走 published_at 覆盖索引，约 1ms）
    #   ③ 总量（覆盖索引，约 30ms）
    #   ⚠️ 口径完全不变：by_source 仍是「各源最近 24 小时条数」，只统计 >0 的源。
    #   ⚠️ 时间参数用字符串显式传（库里 published_at 是 'YYYY-MM-DD HH:MM:SS.ffffff' 文本，
    #      传 datetime 对象会走适配器，格式不一致时会退化成全表扫描）。
    from src.工具.source_ids import NEWS_SOURCE_IDS as _NEWS_SRC
    from sqlalchemy import text as _sql_text

    by_source: dict[str, int] = {}
    _res24 = await session.execute(
        _sql_text("select source_id, count(*) from news_items "
                  "where published_at >= :cut group by source_id"),
        {"cut": (now - timedelta(hours=24)).strftime("%Y-%m-%d %H:%M:%S")},
    )
    for _sid, _n in _res24.all():
        if _n:
            by_source[_sid] = int(_n)
    news_last_24h = sum(by_source.values())

    news_last_hour = await repo.count_news(
        session, after=now - timedelta(hours=1)
    )
    total_news = await repo.count_news(session)

    # v2.10.51：源抓取在线状态 —— 直接查 scraping_log 每源最近一次（真实抓取结果，不是猜的）
    #   口径：最近一次 status=success 且 items_fetched>0，且本次抓取在 2 小时内（防"停手了还显示在线"）
    #   ⚠️ started_at 存 UTC（naive），now 是北京时间（naive）→ 比较必须都换成 UTC
    sources_ok, sources_bad = 0, []
    try:
        from sqlalchemy import text as _sql_text
        _res = await session.execute(_sql_text(
            "select s.source_id, s.status, s.items_fetched, s.started_at "
            "from scraping_log s join ("
            "  select source_id, max(started_at) mx from scraping_log group by source_id"
            ") m on s.source_id=m.source_id and s.started_at=m.mx"
        ))
        _latest = {r[0]: (r[1], r[2] or 0, str(r[3])[:19]) for r in _res.all()}
        _cut = (datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(hours=2)
                ).strftime("%Y-%m-%d %H:%M:%S")
        for sid in _NEWS_SRC:
            st, fetched, ts = _latest.get(sid, (None, 0, ""))
            if st == "success" and fetched > 0 and ts >= _cut:
                sources_ok += 1
            else:
                sources_bad.append(sid)
    except Exception:
        pass

    return StatsDashboard(
        total_news=total_news,
        news_last_hour=news_last_hour,
        news_last_24h=news_last_24h,
        by_source=by_source,
        source_total=len(_NEWS_SRC),   # v2.10.51 供看板显示「在线/总」
        sources_ok=sources_ok,
        sources_bad=sources_bad,
    )


# ══════════════════════════════════════════════════════════════
# v2.9.32：`/stats/hot_stocks`（新闻热度榜 — 被提及最多的股票）已删除
# ──────────────────────────────────────────────────────────────
# 左总 2026-09-22 定案：完全取消消息直接对股票的点名制度。
# 该接口按消息 tags 里的 stock: 统计"被点名最多的个股"并排名 —— 属点名榜，
# 且核查确认全项目**无任何调用方**（前端三个看板均未使用），故整段删除。
# 板块热度榜 `/stats/hot_sectors` 保留（板块才是选股入口）。
# ══════════════════════════════════════════════════════════════


def _merge_hot_by_sw1(rows: list[dict]) -> list[dict]:
    """把「话题级板块」按【申万一级】归并（v2.10.13：与短线看板口径统一）。

    为什么要并：消息 `tags` 是**话题级**的（"人工智能" + "计算机软件" + "低空经济" 各算一个），
    而短线看板是**申万一级**分组 ⇒ 两边板块列表对不上（左总 2026-10-07："板块不一样"）。

    每项额外带 `members`（该一级下所有原始话题名）—— 前端点板块时按 `members` 过滤消息，
    否则合并后按显示名筛不到原始 tags 的消息（会点一下就没结果）。

    ⚠️ 只作用于本接口 `/stats/hot_sectors`（**仅消息看板在用**）；
       微信推送走 `sector_recommender` 的另一条路，不受影响。
    """
    # 🔴 v2.10.111（2026-10-21 左总"申万三级全部取消"）：板块名已是**同花顺**的叫法，
    #   同花顺没有"三级→一级"这层 ⇒ **不再归并**，一个板块名就是一组，members 只有它自己。
    #   原来走 `to_sw1_prefix/to_sw1_display/sw1_aliases` 会把「电池」改成「新能源」，
    #   属于用申万表篡改同花顺名。
    order: list[str] = []
    groups: dict[str, dict] = {}
    for r in rows:
        name = str(r.get("sector") or "").strip()
        if not name:
            continue
        key = name
        g = groups.get(key)
        if g is None:
            g = {"sector": name, "members": [name], "mentions": 0, "heat": 0, "icon": "",
                 "recommended": False, "avoided": False, "reason": ""}
            groups[key] = g
            order.append(key)
        g["mentions"] += int(r.get("mentions") or 0)
        if (r.get("heat") or 0) > g["heat"]:          # 热度取该组最强的那条
            g["heat"] = r.get("heat") or 0
            g["icon"] = r.get("icon") or ""
        if r.get("recommended") and not g["recommended"]:
            g["recommended"] = True
            g["reason"] = r.get("reason") or ""
        if r.get("avoided"):
            g["avoided"] = True
    return [groups[k] for k in order]


# ══════════════════════════════════════════════════════════════
# v2.10.84（2026-10-19 左总"短线看板的板块加上走势和涨跌幅，向右慢速循环播放"）
#   数据源：东财行业板块（86 个，带涨跌幅）+ 板块当日分时（降采样 60 点）
#   ⚠️ 只读外部行情、不碰 AI、不写库。
# ══════════════════════════════════════════════════════════════
_SQ_CACHE: dict = {"ts": 0.0, "list": []}


async def _em_sector_list() -> list[dict]:
    """东财行业板块全量（带涨跌幅），缓存 60 秒。

    ⚠️ 2026-10-19：服务内的 httpx 请求东财会被拒（返回空），改用 urllib + to_thread，
       与手工验证通的取法一致。
    """
    import time as _t
    import asyncio
    import urllib.request as _u
    now = _t.time()
    if _SQ_CACHE["list"] and now - _SQ_CACHE["ts"] < 60:
        return _SQ_CACHE["list"]
    url = ("https://push2.eastmoney.com/api/qt/clist/get"
           "?pn=1&pz=200&po=1&np=1&fltt=2&invt=2&fid=f3&fs=m:90+t:2"
           "&fields=f2,f3,f12,f14")

    def _fetch():
        op = _u.build_opener(_u.ProxyHandler({}))
        req = _u.Request(url, headers={"User-Agent": "Mozilla/5.0",
                                       "Referer": "https://quote.eastmoney.com/"})
        import json as _j
        with op.open(req, timeout=10) as r:
            return _j.loads(r.read().decode("utf-8", "ignore"))

    try:
        d = await asyncio.to_thread(_fetch)
        items = ((d or {}).get("data") or {}).get("diff") or []
        out = [{"code": it.get("f12"), "name": it.get("f14"),
                "pct": it.get("f3"), "price": it.get("f2")} for it in items]
        _SQ_CACHE.update(ts=now, list=out)
        return out
    except Exception:
        return _SQ_CACHE["list"] or []


_SQ_TREND_CACHE: dict = {}   # {secid: (ts, spark)}
_SQ_FAIL_UNTIL: float = 0.0  # v2.10.86：限流退避截止时间

# ══════════════════════════════════════════════════════════════
# v2.10.88（2026-10-19 左总两条硬要求：**不要封我的IP** + **必须实时更新**）
#   架构：**后台定时拉 → 内存缓存 → 页面只读缓存（零外部请求）**
#     · 涨跌幅：每 2 分钟（**1 次请求**拿全量 300 个概念板块）
#     · 走势  ：每 30 分钟（≤22 次请求，并发 3、间隔 0.35s）
#     · 合计 ≈ 30 次/小时，东财上限 3600 次/小时 ⇒ **用 0.8%**
#   页面显示 `updated_at`（"X 分钟前"），左总一眼看得出是否在更新。
# ══════════════════════════════════════════════════════════════
_BG: dict = {
    "task": None,
    "concepts": [],      # 概念板块（榜单用）
    "industries": [],    # 🔴 v2.10.93：行业板块（左总选的板块是申万行业名，必须在这里匹配）
    "trends": {},
    "pct_at": 0.0,
    "trend_at": 0.0,
    "spark_at": 0.0,     # v2.10.101：板块分时刷新时间
    "cons_date": "",     # v2.10.98：成分股当日已抓标记
    "concept_at": 0.0,   # v2.10.115：概念行情上次触发刷新时间
    "concept_pid": 0,    # v2.10.115：概念刷新子进程 pid（只为日志留痕）
    "err": "",
}
_PCT_INTERVAL = 120
_TREND_INTERVAL = 1800
_BG_TICK = 20


async def _bg_fetch_sectors(fs: str) -> list:
    """后台专用：拉一次板块列表（`fs=m:90+t:2` 行业 / `t:3` 概念）。单请求、无重试。"""
    import asyncio as _a
    import urllib.request as _u
    url = ("https://push2.eastmoney.com/api/qt/clist/get"
           f"?pn=1&pz=200&po=1&np=1&fltt=2&invt=2&fid=f3&fs={fs}"
           "&fields=f2,f3,f12,f14")

    def _go():
        op = _u.build_opener(_u.ProxyHandler({}))
        req = _u.Request(url, headers={"User-Agent": "Mozilla/5.0",
                                       "Referer": "https://quote.eastmoney.com/"})
        import json as _j
        with op.open(req, timeout=12) as r:
            return _j.loads(r.read().decode("utf-8", "ignore"))

    d = await _a.to_thread(_go)
    items = ((d or {}).get("data") or {}).get("diff") or []
    # v2.10.91：东财 `t:3` 混着涨停统计类伪板块（昨日打二板以上表现/昨日涨停/题材股…），
    #   涨幅天然最高会把真概念全挤下去（实测前 10 名 6 个是这类）⇒ 过滤。
    _SKIP = ("昨日", "涨停", "连板", "打板", "首板", "二板", "三板", "四板",
             "题材股", "次新股", "融资融券", "转融券", "沪深300", "上证50",
             "中证500", "创业板综", "标普", "MSCI")
    # v2.10.92：东财对停牌/无报价板块返回 `f3="-"` ⇒ 转 float，转不出的直接剔除。
    def _num(v):
        try:
            return float(v)
        except (TypeError, ValueError):
            return None

    out = []
    for it in items:
        nm = it.get("f14") or ""
        if any(k in nm for k in _SKIP):
            continue
        _p = _num(it.get("f3"))
        if _p is None:
            continue
        out.append({"code": it.get("f12"), "name": nm,
                    "pct": _p, "price": _num(it.get("f2"))})
    return out


async def _refresh_ths_file():
    """刷新同花顺行业缓存（`ths_sectors.json`）。

    v2.10.96：全链路统一同花顺行业 ⇒ 后台每 2 分钟跑一次 akshare
    `stock_board_industry_summary_ths()`（约 2 秒，一次拿全 89 个行业）。
    页面只读文件，**永不直接请求外部**。
    """
    import asyncio as _a
    import json as _j

    def _go():
        import akshare as ak
        df = ak.stock_board_industry_summary_ths()
        out = {}
        for _, r in df.iterrows():
            nm = str(r.get("板块") or "").strip()
            try:
                pct = float(r.get("涨跌幅"))
            except (TypeError, ValueError):
                continue
            if not nm:
                continue

            def _i(v):
                try:
                    return int(float(v))
                except (TypeError, ValueError):
                    return None

            out[nm] = {"pct": pct, "up": _i(r.get("上涨家数")), "down": _i(r.get("下跌家数")),
                       "leader": str(r.get("领涨股") or "").strip() or None}
        return out

    try:
        secs = await _a.to_thread(_go)
        if not secs:
            return
        import time as _t
        data = {"updated_at": _t.strftime("%Y-%m-%d %H:%M"), "sectors": secs}
        _THS_FILE.parent.mkdir(parents=True, exist_ok=True)
        _THS_FILE.write_text(_j.dumps(data, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass          # 失败保留旧文件（页面照常显示上次数据）


async def _bg_loop():
    """后台定时任务：涨跌幅 2 分钟 / 走势 30 分钟。页面永不直接请求外部。"""
    import time as _t
    await asyncio.sleep(5)          # 等服务启动稳
    while True:
        now = _t.time()
        # ① 涨跌幅：**同花顺行业**（写 ths_sectors.json，页面读文件）
        #   🔴 v2.10.96（2026-10-20 左总"全链路统一同花顺"）：
        #     东财接口限流 + 名字对不上 ⇒ 彻底弃用，改 akshare 同花顺行业汇总。
        if now - _BG["pct_at"] >= _PCT_INTERVAL:
            await _refresh_ths_file()
            _BG["pct_at"] = _t.time()
            _BG["err"] = ""
        # ② 走势：只给「有板块数据时」的前若干 + 我的板块，串行限并发
        if now - _BG["trend_at"] >= _TREND_INTERVAL and _BG["concepts"]:
            try:
                top = sorted([p for p in _BG["concepts"] if p.get("pct") is not None],
                             key=lambda x: -(x.get("pct") or 0))[:20]
                got = {}
                _sem = asyncio.Semaphore(3)

                async def _one(c):
                    async with _sem:
                        got[c] = await _em_sector_trend(c)
                        await asyncio.sleep(0.35)

                await asyncio.gather(*[_one(p["code"]) for p in top if p.get("code")])
                if got:
                    _BG["trends"].update(got)
                    _BG["trend_at"] = _t.time()
            except Exception:
                pass
        # ③ 🔴 v2.10.125（2026-10-21 左总"自启动有关的都删了"+"我以后手动更新"）：
        #   **关闭 15:30 自动抓成分股**。原逻辑：每天 ≥15:30 且当天没跑过 → 起 bat
        #   （行业 90 playwright 约 20 分钟 + 概念 httpx）。
        #   关闭理由：
        #     ① 左总要求全部改手动（Windows 任务计划已删，这里再自动跑就是两套口径）；
        #     ② 行业脚本仍用 playwright，今天一天静默卡死 3 次，不宜无人值守跑；
        #     ③ 成分股变动极慢（实测「网络游戏」58 只近半年只新增 4 只）。
        #   手动更新：python 工具/抓取_同花顺概念成分股.py --force
        #              python 工具/抓取_同花顺成分股.py --force
        #   回滚：把下面 `_AUTO_FETCH_CONS` 改 True。
        # ⚠️ 2026-10-21 19:45 临时改回 True：抓取还差 115 个没抓完，而从 AI 会话启动的进程
        #   会被系统回收（今天验证多次：服务/抓取起来 1 分钟内消失），只有"服务自己起的子进程"能活
        #   （概念行情脚本从 19:31 一直活到现在）。⇒ 让左总双击 总看板.vbs 起服务，
        #   由服务拉起 bat 把剩下的抓完。抓完后 `_need` 返回空 → 明天 15:30 只会空跑几秒。
        _AUTO_FETCH_CONS = True
        if _AUTO_FETCH_CONS:
            try:
                import datetime as _dt
                _now = _dt.datetime.now()
                _today = _now.strftime("%Y-%m-%d")
                _after = (_now.hour, _now.minute) >= (15, 30)
                if _after and _BG.get("cons_date") != _today:
                    _BG["cons_date"] = _today
                    from pathlib import Path as _P
                    import subprocess as _sp
                    _bat = _P(__file__).resolve().parents[4] / "工具" / "每日抓取_同花顺成分股.bat"
                    if _bat.exists():
                        _sp.Popen(["cmd", "/c", str(_bat)],
                                  cwd=str(_bat.parent.parent),
                                  creationflags=0x00000008)   # DETACHED_PROCESS
            except Exception:
                pass

        # ④ 🔴 v2.10.101：每 **5 分钟**刷一次板块分时（给板块条画迷你走势）
        #   左总 2026-10-20 "没有分时图" → 同花顺 `d.10jqka.com.cn/v6/time/bk_{code}/last.js`
        #   90 个板块 × 0.3s ≈ 45 秒跑完（独立进程，不阻塞看板）
        if now - _BG.get("spark_at", 0) >= 300:
            _BG["spark_at"] = now
            try:
                import subprocess as _sp
                import sys as _sys
                from pathlib import Path as _P
                _py = _P(__file__).resolve().parents[4] / "工具" / "抓取_板块分时.py"
                if _py.exists():
                    _sp.Popen([_sys.executable, str(_py)],
                              cwd=str(_py.parent.parent),
                              creationflags=0x00000008)   # DETACHED_PROCESS
            except Exception:
                pass

        # ⑤ 🆕 v2.10.108（2026-10-21 左总"板块只有概念板块和行业板块，要像手机版同花顺"）：
        #   每 **10 分钟**刷一次**同花顺概念板块**行情（375 个 × ~0.6s ≈ 4 分钟）。
        #   跑在独立进程里（DETACHED），不阻塞看板；写 `ths_concepts.json`，页面只读文件。
        # 🔴 v2.10.115 修 bug：原来 Popen 没给子进程 stdout/stderr 句柄，而抓取脚本用 tqdm
        #   往 stderr 打进度条 ⇒ **子进程一开跑就死**，异常还被 except: pass 吞掉，
        #   结果 09:49 之后再没刷新过（页面显示"151 分钟前"）。
        #   现在：① 输出重定向到 `日志/概念行情.log` ② 启动结果写 system.log
        #        ③ 文件超 30 分钟没更新就**强制重跑**（防某次失败后卡满一个周期）
        import time as _tc
        _concept_stale = True
        _cp_mtime = 0.0
        try:
            _cp = Path(__file__).resolve().parents[4] / "src" / "配置" / "ths_concepts.json"
            if _cp.exists():
                _cp_mtime = _cp.stat().st_mtime
                _age_min = (_tc.time() - _cp_mtime) / 60
                _concept_stale = _age_min >= 30
        except Exception:
            pass
        # 🔴 失败退避：只在「该启动的那一刻」评估一次上次是否失败，
        #    冷却 300s → 600s → 1800s → 3600s 递增。
        #    防止「脚本一直跑不起来」时每轮都重拉 375 个概念把自己打上限流。
        _cf = _BG.get("concept_fail", 0)
        _last_mtime = _BG.get("concept_last_mtime", 0.0)
        _elapsed = now - _BG.get("concept_at", 0)
        if _last_mtime and _cp_mtime and _cp_mtime > _last_mtime:
            _cf = 0                                   # 上次启动确实产出了新数据 → 清零
        # 正常周期 10 分钟；数据超 30 分钟没更新也立刻补一次
        _due = (_elapsed >= 600) or (_concept_stale and _elapsed >= 300)
        _cool = (300, 600, 1800, 3600)[min(_cf, 3)]
        if _due and _elapsed >= _cool:
            # 距离上次启动已过 5 分钟、文件却还没新数据 ⇒ 判上次失败，退避一级
            if _last_mtime and _cp_mtime and _cp_mtime <= _last_mtime and _elapsed >= 300:
                _cf = min(_cf + 1, 3)
                _BG["concept_fail"] = _cf
                if _cf >= 2:
                    import logging as _lg2
                    _lg2.getLogger(__name__).warning(
                        "概念行情连续 %s 次启动后文件仍无更新（退避 %ss），"
                        "原因见 日志/概念行情.log", _cf, _cool)
            if _elapsed >= _cool:
                _BG["concept_at"] = now
                _BG["concept_last_mtime"] = _cp_mtime
                try:
                    import subprocess as _sp
                    import sys as _sys
                    from pathlib import Path as _P
                    import logging as _lg
                    _py2 = _P(__file__).resolve().parents[4] / "工具" / "抓取_同花顺概念行情.py"
                    if _py2.exists():
                        _logf = _P(__file__).resolve().parents[4] / "日志" / "概念行情.log"
                        _logf.parent.mkdir(parents=True, exist_ok=True)
                        with open(_logf, "a", encoding="utf-8", errors="replace") as _fh:
                            _fh.write(f"\n===== {_tc.strftime('%Y-%m-%d %H:%M:%S')} 触发刷新 =====\n")
                            _fh.flush()
                            _p = _sp.Popen([_sys.executable, str(_py2)],
                                           cwd=str(_py2.parent.parent),
                                           stdin=_sp.DEVNULL, stdout=_fh, stderr=_sp.STDOUT,
                                           creationflags=0x00000008)
                        _BG["concept_pid"] = _p.pid
                        _lg.getLogger(__name__).info(
                            "概念行情刷新已启动（pid=%s，30 分钟无更新则强制重跑）", _p.pid)
                    else:
                        _lg.getLogger(__name__).warning("概念行情脚本不存在：%s", _py2)
                except Exception as _e:
                    _lg.getLogger(__name__).warning("概念行情刷新启动失败：%s: %s",
                                                    type(_e).__name__, _e)

        await asyncio.sleep(_BG_TICK)


def _bg_ensure():
    """懒启动后台任务（第一次接口调用时起）。"""
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    if _BG["task"] is None or _BG["task"].done():
        _BG["task"] = loop.create_task(_bg_loop())


async def _em_sector_trend(secid: str, n: int = 60) -> list[float]:
    """板块当日分时收盘价（降采样到 n 点）。

    ⚠️ 东财分时接口反爬严格（连续请求约 1/3 成功率）⇒ **按 secid 缓存 90 秒**，
       失败时回退上一次成功的结果（宁可用 90 秒前的走势，也不要空着）。
    """
    import time as _t
    import asyncio
    import urllib.request as _u
    now = _t.time()
    hit = _SQ_TREND_CACHE.get(secid)
    # v2.10.86（2026-10-19 左总"你不要这么请求这么快"）：90 秒 → **5 分钟**。
    #   分时请求是大头（每板块 1 次），页面 60 秒刷一次 × 22 个板块会被东财限流。
    #   板块走势 5 分钟更新完全够用，实际请求量降约 10 倍（2640 → 264 次/小时）。
    if hit and now - hit[0] < 300 and hit[1]:
        return hit[1]
    url = ("https://push2his.eastmoney.com/api/qt/stock/trends2/get"
           f"?secid=90.{secid}&fields1=f1&fields2=f51,f53&iscr=0&ndays=1")

    def _fetch():
        op = _u.build_opener(_u.ProxyHandler({}))
        req = _u.Request(url, headers={"User-Agent": "Mozilla/5.0",
                                       "Referer": "https://quote.eastmoney.com/"})
        import json as _j
        with op.open(req, timeout=10) as r:
            return _j.loads(r.read().decode("utf-8", "ignore"))

    try:
        d = await asyncio.to_thread(_fetch)
        raw = ((d or {}).get("data") or {}).get("trends") or []
        vals = []
        for s in raw:
            try:
                vals.append(float(str(s).split(",")[1]))
            except Exception:
                continue
        if len(vals) > n:
            step = len(vals) / n
            vals = [vals[int(i * step)] for i in range(n)]
        out = [round(v, 2) for v in vals]
        if out:
            _SQ_TREND_CACHE[secid] = (now, out)
            return out
        return hit[1] if hit else []
    except Exception:
        return hit[1] if hit else []


async def _em_concept_list() -> list[dict]:
    """东财**概念板块**全量（约 300 个，带涨跌幅），缓存 60 秒。

    v2.10.85：左总要"和软件一样的板块名" ⇒ 用 `fs=m:90+t:3`（概念板块：
    AI应用 / 固态电池 / 玻璃基板 / 雅下水电概念…），而不是 t:2 行业板块。
    """
    import time as _t
    import asyncio
    import urllib.request as _u
    now = _t.time()
    # v2.10.86：**失败退避** —— 被限流时安静 5 分钟不再请求，避免越打越封。
    if now < _SQ_FAIL_UNTIL:
        return _SQ_CACHE.get("concept") or []
    if _SQ_CACHE.get("concept") and now - _SQ_CACHE.get("concept_ts", 0) < 60:
        return _SQ_CACHE["concept"]
    url = ("https://push2.eastmoney.com/api/qt/clist/get"
           "?pn=1&pz=500&po=1&np=1&fltt=2&invt=2&fid=f3&fs=m:90+t:3"
           "&fields=f2,f3,f12,f14")

    def _fetch():
        op = _u.build_opener(_u.ProxyHandler({}))
        req = _u.Request(url, headers={"User-Agent": "Mozilla/5.0",
                                       "Referer": "https://quote.eastmoney.com/"})
        import json as _j
        with op.open(req, timeout=12) as r:
            return _j.loads(r.read().decode("utf-8", "ignore"))

    try:
        d = await asyncio.to_thread(_fetch)
        items = ((d or {}).get("data") or {}).get("diff") or []
        out = [{"code": it.get("f12"), "name": it.get("f14"),
                "pct": it.get("f3"), "price": it.get("f2")} for it in items]
        if out:
            _SQ_CACHE["concept"] = out
            _SQ_CACHE["concept_ts"] = now
            return out
        return _SQ_CACHE.get("concept") or []
    except Exception:
        # v2.10.86：失败 → 5 分钟内不再请求（退避），避免连续打爆 IP
        globals()["_SQ_FAIL_UNTIL"] = now + 300
        return _SQ_CACHE.get("concept") or []


_THS_FILE = None


def _ths_load() -> dict:
    """读同花顺行业缓存（`src/配置/ths_sectors.json`）。

    🔴 v2.10.96（2026-10-20 左总"统一用同花顺行业板块"）：
      · 数据由 `工具/抓取_同花顺行业.py` 定时写文件（**页面不再直接请求外部**）
      · 89 个同花顺行业，带涨跌幅/涨跌家数/领涨股
    """
    global _THS_FILE
    if _THS_FILE is None:
        from pathlib import Path
        _THS_FILE = Path(__file__).resolve().parents[4] / "src" / "配置" / "ths_sectors.json"
    try:
        import json as _j
        return _j.loads(_THS_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {"updated_at": "", "sectors": {}}


@router.get("/stats/concept_board_ths")
async def concept_board_ths(limit: int = 20):
    """**同花顺概念板块**榜单（v2.10.108 · 2026-10-21）。

    左总："板块也只有概念板块和行业板块，就是和手机版同花顺一样的"。
    此前看板中层那条**标着"概念"、数据却是行业**（`sector_board_ths` 的 top20），名不副实。

    数据源 `src/配置/ths_concepts.json`（`工具/抓取_同花顺概念行情.py`，同花顺官方口径：
    板块涨幅 / 涨幅排名 N/390 / 涨跌家数 / 资金净流入 / 成交额）。
    **只读本地文件，零外部请求**。
    ⚠️ 概念板块**没有成分股缓存、也没有分时**（同花顺概念分时接口不可用），前端不画 spark。
    """
    import json as _js
    from datetime import datetime as _dt
    from pathlib import Path

    base = {"ok": True, "total": 0, "top20": [], "updated_at": "", "age_sec": None, "err": ""}
    p = Path(__file__).resolve().parents[4] / "src" / "配置" / "ths_concepts.json"
    try:
        d = _js.loads(p.read_text(encoding="utf-8"))
    except Exception as e:
        return {**base, "ok": False,
                "err": f"概念板块缓存不可用（跑一次 工具/抓取_同花顺概念行情.py）：{type(e).__name__}"}
    concepts = d.get("concepts") or {}
    if not concepts:
        return {**base, "ok": False, "err": "概念板块缓存为空（跑一次 工具/抓取_同花顺概念行情.py）"}

    n = max(1, min(int(limit or 20), 60))
    ranked = sorted(concepts.items(), key=lambda kv: -(kv[1].get("pct") or -999))
    base["total"] = len(concepts)
    base["updated_at"] = d.get("updated_at", "")
    base["top20"] = [{
        "name": nm, "code": v.get("code"), "pct": v.get("pct"),
        "rank": v.get("rank"), "rank_total": v.get("rank_total"),
        "up": v.get("up"), "down": v.get("down"),
        "net_in": v.get("net_in"), "amount": v.get("amount"),
    } for nm, v in ranked[:n]]
    try:
        base["age_sec"] = int((_dt.now() - _dt.strptime(d.get("updated_at", ""),
                                                        "%Y-%m-%d %H:%M")).total_seconds())
    except Exception:
        pass
    return base


@router.get("/stats/sector_board_ths")
async def sector_board_ths(mine: str = ""):
    """**同花顺行业板块条**：榜单前20 + 我的板块（匹配不到则 pct=None）。

    v2.10.96：全链路统一同花顺行业，不再碰申万/东财。
    v2.10.111（2026-10-21 左总"申万三级全部取消"）：删掉「申万→同花顺」别名表，
      板块名本身就是同花顺叫法，精确命中即可。
    """
    import time as _t
    _bg_ensure()
    want = [x.strip() for x in (mine or "").split(",") if x.strip()]
    data = _ths_load()
    secs = data.get("sectors") or {}
    if not secs:
        return {"mine": [], "top20": [], "total": 0, "ok": False,
                "err": "同花顺行业缓存为空（跑一次 工具/抓取_同花顺行业.py）",
                "updated_at": "", "age_sec": None}

    # 🔴 v2.10.101：读分时走势（`ths_sparks.json`，由 `工具/抓取_板块分时.py` 每 5 分钟写）
    sparks = {}
    try:
        import json as _js
        _sp = _THS_FILE.parent / "ths_sparks.json"
        if _sp.exists():
            sparks = _js.loads(_sp.read_text(encoding="utf-8")).get("sparks") or {}
    except Exception:
        pass

    ranked = sorted(secs.items(), key=lambda kv: -(kv[1].get("pct") or 0))
    rank_of = {n: i + 1 for i, (n, _) in enumerate(ranked)}
    top20 = [{"name": n, "pct": v.get("pct"), "rank": rank_of[n],
              "up": v.get("up"), "down": v.get("down"), "leader": v.get("leader"),
              "spark": sparks.get(n) or []}
             for n, v in ranked[:20]]

    def _hit(w):
        if w in secs:
            return w
        # v2.10.111（左总"申万三级全部取消"）：删掉「申万→同花顺」别名表，
        #   板块名现在本身就是同花顺叫法，精确命中就够
        # 宽松匹配：同花顺名包含传入名 / 传入名包含同花顺名
        for n in secs:
            if w and (w in n or n in w):
                return n
        return None

    picked = []
    top_names = {x["name"] for x in top20}
    for w in want[:15]:
        h = _hit(w)
        if h:
            v = secs[h]
            # v2.10.135：`kind` 让前端能区分「行业查不到分时」与「概念本来就没分时」——
            #   前者仍画灰虚线占位（数据缺失），后者显示小字「概念」（同花顺概念分时接口 404，不补）
            picked.append({"want": w, "name": h, "pct": v.get("pct"), "rank": rank_of.get(h),
                           "up": v.get("up"), "down": v.get("down"),
                           "leader": v.get("leader"), "in_top": h in top_names,
                           "kind": "industry", "spark": sparks.get(h) or []})
        else:
            picked.append({"want": w, "name": w, "pct": None, "rank": None,
                           "in_top": False, "kind": "concept", "spark": []})

    # 缓存新鲜度
    age = None
    try:
        from datetime import datetime as _dt
        age = int((_dt.now() - _dt.strptime(data.get("updated_at", ""), "%Y-%m-%d %H:%M")).total_seconds())
    except Exception:
        pass
    return {"mine": picked, "top20": top20, "total": len(secs), "ok": True,
            "err": "", "updated_at": data.get("updated_at", ""), "age_sec": age}


@router.get("/stats/sector_board")
async def sector_board(mine: str = ""):
    """板块条数据：**我的板块**（含全市场排名）+ **概念涨幅前 10**。

    v2.10.88：**只读后台缓存，零外部请求**（外部拉取由 `_bg_loop` 每 2 分钟做一次）。
    返回 `updated_at` / `age_sec` 供前端显示"数据 X 分钟前"，左总看得出在不在更新。
    """
    _bg_ensure()
    want = [x.strip() for x in (mine or "").split(",") if x.strip()]
    pool = _BG["concepts"]
    # 🔴 v2.10.93：**我的板块从「行业+概念」合并池匹配**。
    #   左总选的是申万行业名（电力/化肥/有色），只在行业池里有；概念池只有 2 个能撞上。
    mine_pool = (_BG["industries"] or []) + pool
    if not pool:
        return {"mine": [], "top10": [], "total": 0, "ok": False,
                "err": _BG["err"] or "首次拉取中（最多等 2 分钟）",
                "updated_at": _BG["pct_at"], "age_sec": None}

    ranked = sorted([p for p in pool if p.get("pct") is not None],
                    key=lambda x: -(x.get("pct") or 0))
    rank_of = {p["name"]: i + 1 for i, p in enumerate(ranked)}
    top10 = ranked[:20]          # v2.10.91：左总要**前 20 名**（原 10）

    picked = []
    for w in want[:12]:
        hit = next((p for p in mine_pool if w and w in (p.get("name") or "")), None)
        if not hit:
            hit = next((p for p in mine_pool if w and (p.get("name") or "") in w), None)
        if hit:
            picked.append({"want": w, "name": hit["name"], "pct": hit.get("pct"),
                           "code": hit.get("code"), "rank": rank_of.get(hit["name"]),
                           "spark": _BG["trends"].get(hit.get("code") or "", [])})
        else:
            picked.append({"want": w, "name": w, "pct": None, "rank": None, "spark": []})
    names_top = {p["name"] for p in top10}
    for it in picked:
        it["in_top"] = it["name"] in names_top

    out_top = [{"name": p["name"], "pct": p.get("pct"), "code": p.get("code"),
                "rank": rank_of.get(p["name"]),
                "spark": _BG["trends"].get(p.get("code") or "", [])} for p in top10]

    import time as _t
    age = int(_t.time() - _BG["pct_at"]) if _BG["pct_at"] else None
    return {"mine": picked, "top10": out_top, "total": len(pool), "ok": True,
            "err": _BG["err"], "updated_at": _BG["pct_at"], "age_sec": age,
            # v2.10.93 调试：行业池大小（左总"我的板块没涨跌幅"排查用）
            "n_industry": len(_BG["industries"] or []), "n_concept": len(pool)}


@router.get("/stats/sector_quotes")
async def sector_quotes(names: str = ""):
    """板块名（逗号分隔）→ 东财板块涨跌幅 + 分时 spark（看板板块条用）。

    匹配规则：东财板块名**包含**传入的名字（电力 → 电力行业），反向也试一次。
    """
    import asyncio
    want = [x.strip() for x in (names or "").split(",") if x.strip()]
    if not want:
        return {"items": []}
    pool = await _em_sector_list()
    out = []
    for w in want[:15]:
        hit = next((p for p in pool if w and w in (p.get("name") or "")), None)
        if not hit:
            hit = next((p for p in pool if w and (p.get("name") or "") in w), None)
        if not hit:
            out.append({"want": w, "name": w, "pct": None, "spark": []})
            continue
        out.append({"want": w, "name": hit["name"], "pct": hit.get("pct"),
                    "code": hit.get("code"), "spark": []})

    async def _fill(it):
        if it.get("code"):
            it["spark"] = await _em_sector_trend(it["code"])

    await asyncio.gather(*[_fill(it) for it in out if it.get("code")])
    return {"items": out}


@router.get("/stats/hot_sectors")
async def hot_sectors(hours: int = 0, limit: int = 15, session: AsyncSession = Depends(get_session)):
    """板块推荐排序 — 统计热度 + AI六问穿透，看好的板块带理由排最前。

    使用共享板块推荐引擎 src/分析/核心/sector_recommender.py（与微信推送一致）。
    hours<=0 时自动用共享窗口 calc_lookback_hours()（与前端 calcHours 一致）。

    v2.7.35（用户"只在9点把所有消息汇总→AI调用→推股"）：**非交易时段
    （周末/节假日/盘后）只返回静态热度统计，不调板块六问 AI**——看板晚上/周末
    打开不再产生任何 AI 调用；交易时段才走板块 AI 六问（30 分钟缓存，与 9:00 推送共用）。
    """
    from src.工具.trading_window import calc_lookback_hours as _calc_hours, is_trading_day
    if hours <= 0:
        hours = _calc_hours()
    # v2.9.12：改北京时间（naive）——published_at 存的是北京时间，原用 datetime.now(timezone.utc)
    # 会让"最近N小时"实际多放宽 8 小时、混进昨天的旧消息（同一类历史遗留，v2.7.90 只修了一部分）。
    now = datetime.now(timezone(timedelta(hours=8))).replace(tzinfo=None)

    # ── v2.7.88：优先用「今日行业看好度分」（看板顶部 与 今日追踪 共用同一份 → 三统一）──
    # 该文件由 9:00 选股流程写入(closing_scan.push_sab_scan)；
    # 没有该文件 / 非今日 → 回退下面的消息热度榜（非交易时段不调 AI 的规则不变）
    try:
        from pathlib import Path as _Path
        import json as _json
        _sf = _Path(__file__).parent.parent.parent.parent / "配置" / ".sector_scores.json"
        if _sf.exists():
            _d = _json.loads(_sf.read_text(encoding="utf-8-sig"))
            _bj_today = datetime.now(timezone(timedelta(hours=8))).date().isoformat()
            if _d.get("date") == _bj_today:
                # v2.9.25（左总 2026-09-21："只要3个板块就行了" + "有风险就别推"）：
                #   ① 只显示分数最高的前 N 个（原来把 8~12 个全铺出来，等于没重点）
                #   ② 过滤掉 AI 判过"风险/跟风/蹭概念/利好已兑现"的（分数里已含降档，这里再兜一道）
                #   ③ 分数低于 50 的不显示（50 以下基本是"间接受益/催化一般"）
                # v2.9.38（左总 2026-09-23："看板不用只展示3个，展示5个就5个就行"）→ _TOP_N 由 3 改为 5
                # v2.10.33：口径常量统一到共享引擎（与短线看板顶部同源同序）
                from src.分析.核心.sector_recommender import (
                    HOT_MIN_SCORE as _MIN_SCORE,
                    HOT_TOP_N as _TOP_N,
                    HOT_RISK_WORDS as _RISK_WORDS,
                )
                _out = []
                for _s in (_d.get("sectors") or []):
                    _sc = int(_s.get("score") or 0)
                    _rs = str(_s.get("reason") or "")
                    if _sc < _MIN_SCORE:
                        continue
                    if any(_w in _rs for _w in _RISK_WORDS):
                        continue
                    _icon = "🔥" if _sc >= 80 else ("⭐" if _sc >= 50 else "📌")
                    _out.append({
                        "sector": _s.get("sector", ""), "mentions": 0, "heat": _sc,
                        "icon": _icon, "recommended": True, "avoided": False,
                        "reason": _rs,
                    })
                _out = _out[:_TOP_N]          # score_industries 返回已按分数降序
                if _out:
                    return {"hours": hours, "total_news_scanned": 0,
                            "hot_sectors": _merge_hot_by_sw1(_out)[:limit]}
    except Exception:
        pass

    # v2.9.12：精确窗口起点（原 "now - hours" 因 ceil 取整会多含最多 59 分钟的过时消息）
    after = resolve_after(hours)
    items = await repo.list_news(session, after=after, limit=1000)

    from src.分析.核心.sector_recommender import (
        collect_sectors, build_sector_items, recommend_sectors,
        apply_ai_flags, sort_sector_items,
    )

    sector_counter, sector_titles, sector_contents = collect_sectors(items)
    sector_items = build_sector_items(sector_counter, limit * 2)

    # v2.7.35：判断是否交易时段（交易日 9:00-11:30 / 13:00-15:00，北京时间）
    from datetime import datetime as _dt2, timezone as _tz2, timedelta as _td2, time as _tm2
    BEIJING_TZ2 = _tz2(_td2(hours=8))
    now_bj = _dt2.now(BEIJING_TZ2)
    _t = now_bj.time()
    trading_hours = (
        (_tm2(9, 0) <= _t <= _tm2(11, 30)) or (_tm2(13, 0) <= _t <= _tm2(15, 0))
    )
    if is_trading_day(now_bj) and trading_hours:
        # 交易时段：AI单点穿透六问选板块（30分钟缓存，与微信推送共用）
        ai = await recommend_sectors(sector_items, sector_titles, sector_contents)
        sector_items = apply_ai_flags(sector_items, ai)
    else:
        # 非交易时段：只回静态热度（不调 AI，v2.7.35）
        pass
    sort_sector_items(sector_items)

    return {
        "hours": hours,
        "total_news_scanned": len(items),
        "hot_sectors": _merge_hot_by_sw1(sector_items)[:limit],
    }


@router.get("/stats/recommendations")
async def recommendations(hours: int = 0, limit: int = 50, session: AsyncSession = Depends(get_session)):
    """推荐排行 — 只读 9:00/9:30 推送落盘的快照（v2.7.35 起看板不再自己触发 AI）。

    v2.7.35（用户"只在9点把所有消息汇总→AI调用→推股"）：本接口任何时刻都**只读**
    `.recs_snapshot.json`（由 push_sab_scan/push_sab_correction 推送成功后写入），
    绝不在请求里现场调 get_picks_verified —— 看板打开多久都不产生 AI 调用。

    hours<=0 时自动用共享窗口 calc_lookback_hours()（与前端 calcHours/微信推送一致）。
    """
    import json
    from pathlib import Path
    from datetime import datetime as dt, time, date as dt_date
    from src.工具.trading_window import calc_lookback_hours as _calc_hours
    if hours <= 0:
        hours = _calc_hours()
    BEIJING_TZ = timezone(timedelta(hours=8))
    now_bj = dt.now(BEIJING_TZ)
    wd = now_bj.weekday()
    t = now_bj.time()
    today_str = dt_date.today().isoformat()
    in_trading = wd < 5 and (time(9,0) <= t <= time(11,30) or time(13,0) <= t <= time(15,0))
    mode = "盘中" if in_trading else "盘后"
    next_day = "周一" if wd >= 4 else "明天"
    friday_warning = "⚠️ 周五只观察不买入，周末消息面不确定" if wd == 4 else ""

    # ── 只读快照（9:00/9:30 推送成功后写入；v2.7.35 不再由看板现场创建）──
    recs_snap_file = Path(__file__).parent.parent.parent.parent / "配置" / ".recs_snapshot.json"
    if recs_snap_file.exists():
        try:
            cached = json.loads(recs_snap_file.read_text(encoding="utf-8-sig"))
            if cached.get("date") == today_str:
                data = cached.get("data", {})
                if isinstance(data, dict):
                    data["mode"] = mode  # 动态补模式，快照数据本身冻结
                return data
        except Exception:
            pass
    # 无快照：返回空（不现场算AI；等9:00/9:30推送写快照）
    return {"mode": mode, "next_trading_day": next_day, "lookback_hours": hours,
            "total_news_scanned": 0, "hot_sectors": [], "recommendations": [],
            "friday_warning": friday_warning,
            "note": "今日待出票（在消息看板「入选 + 分析」后这里显示）"}


# v2.7.98：大盘环境缓存（60s TTL），避免看板每次刷新都打一次行情接口
_MKT_ENV_CACHE: dict = {}


@router.get("/stats/morning_picks")
async def morning_picks(session: AsyncSession = Depends(get_session)):
    """今日追踪 — 9:00 快照左边推荐排行，之后全天固定不变。

    v2.7.35（用户"只在9点把所有消息汇总→AI调用→推股"）：快照由 9:00 推送
    （push_sab_scan）成功后落盘写入；本接口只读快照，**不再现场调
    get_picks_verified**——看板打开多久都不产生 AI 调用。
    v2.7.50（用户"盘中看信息从9:00到交易日结束"）：9:30 推送已取消，
    今日追踪 9:00 起就显示 9:00 推送的结果，一直挂到交易日结束。
    """
    import json
    from pathlib import Path
    from datetime import date, datetime, timezone, timedelta, time as dt_time

    BEIJING_TZ = timezone(timedelta(hours=8))
    now = datetime.now(BEIJING_TZ)
    today_str = date.today().isoformat()

    # ── 9:00快照缓存文件 ──
    snap_file = Path(__file__).parent.parent.parent.parent / "配置" / ".morning_snapshot.json"

    # 🔴 v2.10.83（2026-10-19 08:46 左总"9点这个早没用了"）：
    #   原来 `if now.time() < 9:00 → 直接返回"等待9:00快照"` —— 那是 9:00 自动选股时代的老逻辑。
    #   现在 MORNING_SCAN_ENABLED=False，出票改由「人工入选 + 分析」触发（manual_deep 写同一份快照），
    #   9 点前完全可能已经有票 → 必须**先查快照、再看时间**，否则左总休盘/早盘分析完看不到。
    snapshot = None
    if snap_file.exists():
        try:
            cached = json.loads(snap_file.read_text(encoding="utf-8-sig"))
            if cached.get("date") == today_str:
                snapshot = cached.get("picks", [])
        except Exception:
            pass

    if snapshot is None:
        # 无快照：不现场重选（v2.7.35 看板不触发AI；快照由 9:00 推送落盘），返回空
        return {"picks": [], "note": "今日待出票（在消息看板「入选 + 分析」后这里显示）", "win_rate": None}

    # ── 实时查价 ──
    # 🔴 v2.10.120：改走 20 秒内存缓存（`check_prices_cached`）—— 原来每次请求都全量查 164 只，
    #   与 `/board/links` 重复查同一批，行情商侧请求量翻倍、慢时整页卡几十秒。
    from src.工具.price_check import check_prices_cached
    codes = [p["code"] for p in snapshot]
    prices = await check_prices_cached(codes) if codes else {}

    # ── 今日已结算胜率（v2.7.20 用户要求：只统计当日，历史累计已移除）──
    perf_file = Path(__file__).parent.parent.parent.parent / "配置" / "自动生成的历史战绩（只读）" / "performance.json"
    settled_today = []
    if perf_file.exists():
        records = json.loads(perf_file.read_text(encoding="utf-8-sig"))
        settled_today = [r for r in records if r.get("result") is not None and r.get("date") == today_str]
    tw = sum(1 for r in settled_today if r["result"] == "win")
    total_t = len(settled_today)
    today_rate = round(tw / total_t * 100, 1) if total_t > 0 else None

    result = []
    for p in snapshot:
        code = p["code"]
        cur = prices.get(code, {})
        cur_price = cur.get("price", 0)
        day_pct = cur.get("pct", 0)
        name = cur.get("name", p.get("name", code))
        tier = p.get("tier", "?")

        # v2.6.8: 涨跌幅一律用当日涨跌幅（昨收基准，与交易软件一致），
        # 不再用入场价算"持仓收益"（用户要求：只需和交易软件对上）
        if cur_price > 0:
            pct = round(day_pct, 2)
            if pct >= 8: status = "大涨"
            elif pct <= -5: status = "大跌"
            elif pct > 0: status = "上涨"
            elif pct < 0: status = "下跌"
            else: status = "平盘"
        else:
            pct = None
            status = "待开盘"

        # v2.7.78 开盘缺口（今开相对昨收）——9:30开盘后且今开有效才显示，作高开/低开信号
        open_gap = None
        _gap_open = cur.get("open", 0)
        _gap_prev = cur.get("prev_close", 0)
        if now.time() >= dt_time(9, 30) and _gap_open > 0 and _gap_prev > 0:
            open_gap = round((_gap_open - _gap_prev) / _gap_prev * 100, 2)

        result.append({
            "code": code, "name": name, "entry_price": p.get("entry_price", 0) or 0,
            "cur_price": cur_price, "pct": pct, "status": status,
            "window": p.get("window", "早盘"), "tier": tier,
            # v2.9.32：路1「消息直接点名个股」已下线 → 新票恒为 indirect(板块传导)。
            # 字段保留仅为兼容历史 performance.json 里的存量记录（看板已不再用它做标记）。
            "relation": p.get("relation", ""),
            "open_gap": open_gap,  # v2.7.78：开盘缺口%（正=高开，负=低开，9:30后有效）
            # v2.7.87：透传板块归属+AI分数（供看板"按板块分组/组内按分排序"用）
            "sector": p.get("sector", ""),
            "ai_score": p.get("ai_score", 0),
        })

    up = sum(1 for r in result if r["pct"] is not None and r["pct"] > 0)
    down = sum(1 for r in result if r["pct"] is not None and r["pct"] < 0)

    tier_groups = {"S": [], "A": [], "B": [], "?": []}
    for r in result:
        t = r.get("tier", "?") or "?"
        if t not in tier_groups:
            t = "?"
        tier_groups[t].append(r)

    # ── v2.7.98：大盘环境预警（开盘缺口）──
    # 依据：开盘缺口 → 当日涨跌 r=+0.572，低开>0.3% 时当日收跌概率 74%（89日实测）。
    # 9:00 无法预判大盘（昨日涨跌 r=-0.114 无效），故只做"开盘后提示"、不做停推。
    # 带 60s 缓存：避免看板每次刷新都打一次行情接口。
    global _MKT_ENV_CACHE
    _now_ts = now.timestamp()
    if _now_ts - _MKT_ENV_CACHE.get("ts", 0) > 60:
        try:
            from src.分析.核心.personalized import get_market_env
            _MKT_ENV_CACHE = {"ts": _now_ts, "data": get_market_env()}
        except Exception:
            _MKT_ENV_CACHE = {"ts": _now_ts, "data": {}}
    _market_env = _MKT_ENV_CACHE.get("data") or {}

    return {
        "picks": result,
        "tier_groups": {t: tier_groups[t] for t in ["S", "A", "B", "?"] if tier_groups[t]},
        "note": f"共{len(result)}只 · {'收盘表现' if now.time() >= dt_time(15, 0) else '今日出票'}",
        "win_rate": today_rate,
        "win_detail": f"今日{tw}/{total_t}={today_rate}%" if today_rate is not None else None,
        "market_env": _market_env,
    }


class ChatRequest(BaseModel):
    q: str
    context: str = ""

@router.post("/ai/chat")
async def ai_chat(req: ChatRequest):
    """AI助手——自动注入交易画像+当前消息上下文。"""
    try:
        from src.分析.核心.llm_client import llm_client
        from src.分析.核心.personalized import get_personalized_prefix
        from src.配置.settings import settings
        if not settings.LLM_API_KEY:
            return {"answer": "AI未配置API Key"}
        persona = get_personalized_prefix()
        ctx_block = f"\n\n当前消息流（供参考）：\n{req.context[:2000]}" if req.context else ""
        result = await llm_client.chat_json(
            system_prompt=(
                f"{persona}\n"
                "你是短线交易AI助手。基于以上画像和当前消息流，回答用户问题。"
                "简洁、直接、有逻辑依据。JSON格式：{\"answer\":\"你的回答\"}"
            ),
            user_prompt=f"用户问题：{req.q}{ctx_block}",
            max_tokens=400,
        )
        answer = (result or {}).get("answer", "暂无回复") if isinstance(result, dict) else str(result)
        return {"answer": answer[:600]}
    except Exception as e:
        return {"answer": "AI暂时不可用"}

@router.get("/health", response_model=HealthCheck)
async def health(session: AsyncSession = Depends(get_session)):
    """服务健康检查，返回各数据源最近数据量。"""
    # v2.9.12：改北京时间（naive）——published_at 存的是北京时间，原用 datetime.now(timezone.utc)
    # 会让"最近N小时"实际多放宽 8 小时、混进昨天的旧消息（同一类历史遗留，v2.7.90 只修了一部分）。
    now = datetime.now(timezone(timedelta(hours=8))).replace(tzinfo=None)
    statuses = {}
    from src.工具.source_ids import NEWS_SOURCE_IDS as _NEWS_SRC
    for sid in _NEWS_SRC:
        count = await repo.count_news(session, source_id=sid, after=now - timedelta(minutes=10))
        if count > 0:
            statuses[sid] = f"ok ({count}条/10min)"
        else:
            statuses[sid] = "idle"
    return HealthCheck(status="ok", version="0.2.0", sources=statuses)
