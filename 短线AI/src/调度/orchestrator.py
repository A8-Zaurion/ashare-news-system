"""
总调度器 — 抓取 → Pipeline → 存储 → 推送。
"""

import json
import random
import asyncio
from pathlib import Path
from datetime import datetime, time, timedelta, timezone

from apscheduler.schedulers.asyncio import AsyncIOScheduler

from src.采集.scrapers.base import BaseScraper
from src.采集.scrapers.registry import ScraperRegistry
from src.采集.pipeline.normalizer import normalize
from src.采集.pipeline.dedup import deduplicate
from src.采集.pipeline.enricher import enrich
from src.存储.database import get_sessionmaker
from src.存储 import repository as repo
from src.工具.logging_config import get_logger
from src.工具.shared import BEIJING_TZ, is_trading_time  # v2.9.32：去掉死导入 is_actionable（点名制度已取消）
from src.工具.trading_day import is_trading_day, trading_day_reason  # v2.9.46 法定节假日判断

logger = get_logger(__name__)

# ══════════════════════════════════════════════════════════════════════
# v2.10.73（2026-10-18 左总："接口探活告警取消"）
#   探活**照跑**（每 5 分钟照样打 127.0.0.1 探一遍、照样写日志），只是**不再推微信**。
#   回滚：改回 True。
# ══════════════════════════════════════════════════════════════════════
PUSH_API_ALERT = False

# ══════════════════════════════════════════════════════════════════════
# v2.10.75（2026-10-18 左总："选股不需要等到 9 点，人工入选并分析的同时就出票"）
#   09:15 定时全量选股 + 开机补推 morning **整体停用**。
#   出票改由人工路径驱动：看板点「🔗 分析」→ 受益链 → 立刻出票写看板快照
#   （`src/分析/核心/manual_deep.py::refresh_picks_from_manual`）。
#   ⚠️ 停的是"定时全量扫描"，不是选股能力：
#      · `.morning_snapshot.json` 仍会写（由人工路径写）
#      · 模拟盘 9:31 仍读快照：当天没点分析 → 快照为空 → 不买票（符合"不点就不出票"）
#   回滚：改回 True 即恢复 09:15 定时扫描 + 开机补推。
# ══════════════════════════════════════════════════════════════════════
MORNING_SCAN_ENABLED = False

# ══════════════════════════════════════════════════════════════════════
# 🔴 v2.10.123（2026-10-21 19:52 左总"假如我关掉再打开，打开再关掉怎么办？"）
#   问题：`_run_backfill` 永远按 registry 的固定顺序从 **sina** 开始。
#     实测今天开机 4 次（19:04 / 19:11 / 19:25 / 19:44），**每次都是从 sina 重新开始**
#     （日志里 4 条 "深翻页补全 sina: 目标 10-21 18:00"）。
#     而补全一轮要 ~50 分钟（1 分钟/源 × 52 源）⇒ 反复开关机的话，
#     **后 40 多个源永远轮不到**，它们的空档会一直留着。
#   解法：① 核心 5 源**每次都补**（它们 gap 小、补得快，且是最该保证最新的）；
#        ② 其余源按**持久化轮转游标**接着上次的位置往后补，关机不丢进度。
# ══════════════════════════════════════════════════════════════════════
_BACKFILL_CORE_SOURCES = ("cls", "sina", "eastmoney", "ths", "wallstreetcn")
_BACKFILL_CURSOR_FILE = "配置/.backfill_cursor.json"

# 🔴 v2.10.134（2026-10-22 18:57 左总"改"）：**已知慢源排到最后**。
#   实测（10-22 08:50~09:05 逐源耗时）：mwr **531 秒**、mysteel 245s、cnstock 232s、
#   eeo 231s、nea 230s；其余 50 个源都在 2~36 秒（多数 <10 秒）。
#   这 5 个源合计 1469 秒 ≈ 24.5 分钟，单源上限 180s × 5 = 900s 正好吃光 15 分钟整轮预算
#   ⇒ 其余二十多个源一个都没轮到，"只补 27/53"是这么来的。
#   排到最后 = 先把快的补完（保住绝大多数源），慢源有时间就补、超时下次再来。
#   ⚠️ 名单来源是实测耗时，不是拍脑袋；发现新慢源（日志里单源超时 60s 的）往里加。
_BACKFILL_SLOW_SOURCES = ("mwr", "mysteel", "cnstock", "eeo", "nea")

# v2.10.134：单源超时 180 → **60 秒**。正常源实测最多 36 秒，60 秒足够；
#   卡住的源 60 秒直接跳过，不再用 3 分钟拖死整轮（5 个慢源 × 180s 就是 15 分钟）。
# 🔴 v2.10.142（2026-10-26 实盘事故）：60 秒只适用于**慢源名单**。
#   实测 sina 翻 55 页抓 1100 条要 58 秒，再入库必然破 60s ⇒ 整个源被取消、1100 条全丢。
#   ⇒ 正常源 180s，慢源仍 60s（慢源在队尾，切了不影响别人）。
_BACKFILL_SOURCE_TIMEOUT = 60          # 慢源
_BACKFILL_NORMAL_TIMEOUT = 360         # 其余源（要覆盖"抓取 + 入库"全程）
#   v2.10.142 二次修正（2026-10-26 08:47 实测）：180 秒**依然不够**。
#   sina 抓 1100 条用 58 秒，剩下 122 秒入库没跑完 → 又被切。
#   实测进程 CPU 212s / 8 分钟 ⇒ 不是卡死，是 `enrich()`（jieba 分词 + 465 个板块匹配）
#   逐条串行太吃 CPU，560 条的 wallstreetcn 也要 100 秒以上。
#   ⇒ 360 秒。**代价**：单源最坏占用 6 分钟，整轮 30 分钟预算下，
#     只有"跨多日补全"（每源上千条）才会触发，日常增量不受影响。
#   根治方向（未做）：补全时 enrich 并行化，见 AGENTS 遗留项。


def catchup_plan(now_bj: datetime) -> tuple[bool, int, str]:
    """按"开机时刻"决定追补方案 → (是否深翻页补全, 浅抓轮数, 说明)。

    v2.9.56（左总 2026-10-02："假如我 9 点/9 点半/10 点/下午/晚上打开怎么办？"）：
    **交易日任何时段开机都做深翻页补全**，理由三条：
      ① v2.9.55 起**盘中不轮询** → 盘中开机时库里必然缺"停机期间 + 隔夜"的消息；
      ② 9:00 之后开机会触发 **morning 补推**（`_check_recover_push`，窗口固定为
         上一交易日 15:00 → 今早 9:00）→ 不补全，这个窗口就是空的 → **补推 0 票**
         （这正是"9 点整开机反而没料"的原因）；
      ③ 开机是补齐的**唯一机会**，而 gap-aware 目标让它"已最新就一页即停"，成本可控。
    休市日不补（等下一个交易日盘前 / 8:40 定时任务）。

    ⚠️ 不要改回"盘中只浅抓 1 轮"：那样 9:00~14:59 开机都补不回隔夜窗口。
    """
    if not is_trading_day(now_bj):
        # 🔴 v2.10.144（2026-11-01 22:29 左总"不能每次我启动程序以后就自动补吗，不一直都这样吗"）：
        #   原 `return False, 1` → **休市日只浅抓 1 轮、不深翻页**。
        #   但周末/节假日消息量并不小（政策、公告、海外、深度报道），
        #   实测 2026-11-01（周日）21:48 才开机 → 当天只回补到 413 条，
        #   而同样服务全天在线的 10-26（周一）是 4082 条。
        #   ⇒ 休市日也深翻页。配合 `_backfill_until(min_lookback_hours=24)`，
        #     启动即回补最近 24 小时，堵住"开机前的空洞"。
        return True, 1, f"休市日（{trading_day_reason(now_bj)}）→ 深翻页补全（周末也有消息）"
    wd_cn = ["一", "二", "三", "四", "五", "六", "日"][now_bj.weekday()]
    if now_bj.hour < 9:
        return True, 0, f"开盘前（周{wd_cn} {now_bj:%H:%M}）→ 深翻页补全隔夜"
    if now_bj.hour < 15:
        return True, 0, f"盘中（{now_bj:%H:%M}）→ 深翻页补全（补回隔夜窗口供 morning 补推）"
    return True, 0, f"盘后（{now_bj:%H:%M}）→ 深翻页补全停机空档"


class Orchestrator:
    """总调度器。"""

    def __init__(self, registry: ScraperRegistry):
        self.registry = registry
        self.scheduler = AsyncIOScheduler(timezone=BEIJING_TZ)
        self._sessionmaker = get_sessionmaker()
        self._pending_pushes: list = []
        self._flush_task: asyncio.Task | None = None
        self._job_intervals: dict[str, tuple[int, int]] = {}  # source_id -> (trading, after_hours)
        self._failures: dict[str, int] = {}  # 熔断计数器
        self._circuit_broken: dict[str, float] = {}  # 熔断恢复时间
        self._watchlist: dict[str, str] = {}  # 自选股缓存
        self._watchlist_mtime: float = 0  # 文件修改时间
        self._recovering: set = set()  # 正在推送中的类型（cron+补推共用防重入，v2.7.22）
        self._catchup_task: asyncio.Task | None = None  # 开机追补任务（v2.7.84）
        self._backfill_task: asyncio.Task | None = None  # 8:40 盘前补全任务（v2.9.56）
        self._backfilling: bool = False  # 深翻页补全进行中（v2.9.56，期间挂起常规轮询）
        # v2.10.121：服务启动后的"静默期"截止时间戳 —— 期间只服务 API，不跑常规轮询，
        #   免得左总双击看板的头几分钟被 52 源抓取挤住（实测打开要 2 分钟）。
        self._quiet_until: float = 0.0
        # v2.10.122：深翻页补全的起始时间戳（0 = 未在跑），供看门狗判断是否卡死
        self._backfill_started: float = 0.0
        # v2.10.134：本次补全的预算秒数（看门狗阈值 = 预算 + 180s，别写死 18 分钟）
        self._backfill_budget: int = 900

    def start(self) -> None:
        scrapers = self.registry.get_all()
        if not scrapers:
            logger.warning("没有已启用的抓取器")
            return

        # 🔴 v2.10.121：开机 180 秒内不跑常规轮询（与 `_startup_catchup` 的静默期同口径）。
        #   常规轮询首次触发是"启动即跑"，52 个源同时冲上去 = 事件循环被打满。
        import time as _t0
        self._quiet_until = _t0.time() + 180
        logger.info("开机静默 180s：常规轮询暂停，优先保证看板秒开")

        for scraper in scrapers:
            # v2.9.55（左总"盘中不收集消息"）：`poll_interval_trading = 0` 表示**盘中根本不抓**
            #   → 建 job 时不能传 seconds=0（APScheduler 会报错），先用盘后值建，
            #   再由 `_adjust_intervals()` 在交易时段把它 pause 掉。
            interval = scraper.poll_interval_trading
            if not interval or interval <= 0:
                interval = scraper.poll_interval_after_hours or 600
            jitter = int(interval * 0.15)
            self._job_intervals[scraper.source_id] = (
                scraper.poll_interval_trading,
                scraper.poll_interval_after_hours,
            )
            self.scheduler.add_job(
                self._poll_source,
                trigger="interval",
                seconds=interval,
                args=[scraper],
                jitter=jitter,
                id=f"poll_{scraper.source_id}",
                name=f"抓取: {scraper.source_name}",
                max_instances=1,
                misfire_grace_time=30,
                coalesce=True,
            )
            logger.info(f"已注册: {scraper.source_id} 间隔={interval}s")

        # ═══════════════════════════════════════════════════════════
        # 早盘选股推送（仅保留早盘，午盘+盘中已删除）
        # ═══════════════════════════════════════════════════════════

        # 9:00 早盘AI扫描 — 操作方向+看好的板块+看好的股票 SAB三档
        from src.调度.扫描.morning_brief import push_morning_picks

        async def _morning_scan_with_mark():
            # v2.9.46：非交易日不跑（修复中秋 9/25 休市日仍推「早盘扫描」）
            if not is_trading_day():
                return
            # v2.10.75：定时全量选股已停用 → 出票改由人工「入选+分析」触发
            if not MORNING_SCAN_ENABLED:
                logger.info("09:15 定时全量选股已停用（改由人工入选+分析触发出票，见 manual_deep）")
                return
            # v2.9.56：先等"盘前补全 / 开机追补"跑完再选股 —— 否则 8:40 补全还在翻页时
            # 9:00 就开跑，读到的是残缺的隔夜窗口（补全通常 30 秒内完成，只有在长时间
            # 停机后才会跑较久；超时也照常继续，不阻塞推送）。
            for _attr in ("_backfill_task", "_catchup_task"):
                _t = getattr(self, _attr, None)
                if _t is not None and not _t.done():
                    try:
                        logger.info(f"9:00 早盘扫描等待 {_attr} 完成…")
                        await asyncio.wait_for(asyncio.shield(_t), timeout=300)
                    except Exception as _e:
                        logger.warning(f"等待 {_attr} 超时/异常，继续扫描: {_e}")
            # v2.7.22 防双推：cron 与 60s 周期补推共用 _recovering 互斥——
            # 推送期间挂"正在推"牌子，周期检查不会误判"没推"而重复补推；
            # 真失败/真漏时牌子为空、标记未写，补推照常兜底。
            if "morning" in self._recovering:
                return  # 补推正在跑，cron 不重复推
            self._recovering.add("morning")
            try:
                ok = await push_morning_picks()
                if ok:
                    self._mark_pushed("morning")
            finally:
                self._recovering.discard("morning")

        # ── 8:40 盘前补全（v2.9.56，左总 2026-10-02"可以 9 点整一次补全吗"）──
        # 目的：保证 9:00 早盘选股时，隔夜窗口（上一交易日 15:00 → 今早 9:00）的消息
        #   **是完整的** —— 不管电脑几点开的、夜里有没有断过、盘中不抓有没有漏。
        # 做法：gap-aware 深翻页（`_run_backfill`）—— 目标 = max(该源库内最新一条,
        #   上一交易日 15:00)，只补"我们没抓到的空档"；已连续抓取时第一页即停。
        # ⚠️ 为什么放 8:40 而不是 9:00：9:00 整点是早盘扫描推送任务本身，补全若放在
        #   同一时刻会与它抢同一个窗口；8:40 留 20 分钟缓冲（期间常规轮询照常覆盖
        #   8:40~9:00 的新消息）。开机晚于 8:40 时 misfire_grace 会让它开机后补跑，
        #   且 9:00 扫描会等它跑完（见 `_morning_scan_with_mark`）。
        # 🔴 v2.10.132（2026-10-22 左总"初筛才不到 100 条，不是要 200~300 条吗"）：
        #   **盘前补全 15 分钟预算不够 → 一半源没补 → 判读池少一半 → 入选自然少一半。**
        #   实测（10-22 08:50~09:05）：15 分钟只补完 **27/53** 源，日志明写"整体超时"；
        #   而 10-21 22:10 / 23:35 两次补全日志都是 **53/53 完成**（那两次没有触发超时）。
        #   按今日 7.6% 通过率反推：判读池 2400 条 → 183 条；池子 4000 条 → 约 300 条。
        #   ⇒ 预算 900 → **1800（30 分钟）**，触发 8:40 → **8:35**，正好在 9:05
        #     `_adjust_intervals` 把源 pause 掉之前收尾（**盘中依然一条不抓**）。
        #   ⚠️ 只放宽"盘前这一次"，开机追补仍用默认 900 —— 那个在交易时段内跑，
        #      跑太久会把看板拖慢（v2.10.121 教训）。
        #   回滚：minute 改回 40、budget_sec 删掉即回 15 分钟。
        async def _preopen_backfill():
            if not is_trading_day():
                return
            self._backfill_task = asyncio.current_task()
            try:
                await self._run_backfill(
                    scrapers, "盘前补全（8:35，保证 9:05 前 53 源全补完）",
                    budget_sec=1800)
            finally:
                self._backfill_task = None

        self.scheduler.add_job(
            _preopen_backfill,
            trigger="cron", day_of_week="mon-fri",
            hour=8, minute=35,
            id="preopen_backfill", max_instances=1,
            misfire_grace_time=1200, coalesce=True,
        )

        # 🔴 v2.10.136（2026-10-22 19:30 左总"这个啥意思，怎么还在，昨天也是这样，我要开始
        #   筛新消息了，收盘了你就可以把这个去除了，只需要保留短线看板的就行了，
        #   到了次日也要一并更新"）：
        #   「入选深筛 · 受益链」面板**当天收盘后自动清空**。
        #   原因：`load_manual_ids()` 只按 `date` 判跨天失效 ⇒ **次日会自动清，但当天不清**。
        #   左总晚上要筛新消息时，面板还挂着白天（实测 8 条里 6 条是昨天发布的）旧条目。
        #   ⇒ 每交易日 16:00 清（不在 15:05 清，留 1 小时余量，别打断他收盘前最后几次分析）。
        #   **只清入选标记 + 分析结果，消息本身一条不删**；清前归档到 `日志/入选深筛归档/`。
        #   回滚：删掉这个 add_job 即可，不牵连其它任何链路。
        async def _deep_reset_daily():
            if not is_trading_day():
                return
            try:
                from src.分析.核心.manual_deep import reset_today
                reset_today()
            except Exception as e:
                logger.warning(f"入选深筛收盘清理失败（不影响其它链路）: {e}")

        self.scheduler.add_job(
            _deep_reset_daily,
            trigger="cron", day_of_week="mon-fri",
            hour=16, minute=0,
            id="deep_reset_daily", max_instances=1,
            misfire_grace_time=3600, coalesce=True,
        )

        # 🔴 v2.10.138（2026-10-22 19:58 左总"假如中途关机，我在5点开机怎么办"）：
        #   上面那个 16:00 是 apscheduler 定时任务 —— **服务没在跑就不会执行**。
        #   他 16:00 前关机、17:00 才开机 ⇒ 当天整天不清，面板继续挂着白天的旧入选。
        #   ⇒ 启动时补一次：已过 16:00 且今天还没清过 → 立刻清。
        #   防误伤：`reset_if_due()` 靠 `.manual_deep_reset.json` 标记保证**一天只自动清一次**
        #   （17:00 开机补清 → 他筛了几条新的 → 20:00 又重启，不会被再清一遍）。
        try:
            from datetime import datetime as _dtm
            if is_trading_day() and _dtm.now().hour >= 16:
                from src.分析.核心.manual_deep import reset_if_due
                _rr = reset_if_due()
                if _rr.get("ids") or _rr.get("items"):
                    logger.info(
                        f"开机补清入选深筛（今天 16:00 那次服务没在跑）："
                        f"{_rr['ids']} 条入选 / {_rr['items']} 条结果")
        except Exception as e:
            logger.warning(f"开机补清入选深筛失败（不影响启动）: {e}")

        self.scheduler.add_job(
            _morning_scan_with_mark,
            trigger="cron", day_of_week="mon-fri",
            # v2.10.36（2026-10-12 左总："早上全部交给你，不要用任何 DeepSeek 的额度"）：
            #   9:00 → **9:15**。早盘 AI 链路已全交 WorkBuddy 预计算（automation 工作日 8:45 起跑，
            #   实测整链约 20~25 分钟）。原 9:00 起跑与预计算抢时间 → 预计算赶不上 →
            #   全线回退 DeepSeek（10-12 白烧约 24 万 tokens）。让出 15 分钟窗口。
            #   配套：llm_client 已加早盘禁调闸门（settings.MORNING_LLM_BLOCK）。
            #   回滚：minute 改回 0。
            hour=9, minute=15,
            id="scan_0900", max_instances=1, misfire_grace_time=120,
        )

        # v2.7.50：9:30 早盘确认推送已取消（用户"9:30所有东西都调到9:00，
        # 包括消息/微信推送；盘中看信息从9:00到交易日结束"）——9:00 一次做完
        # 选股+推送+今日追踪快照，9:30 不再重扫消息/不再推微信/不再刷新快照。
        # push_sab_correction 函数保留（代码可恢复，符合"已禁用代码保留"惯例）。

        # ── 9:20 影子深筛（v2.9.39，2026-09-23）：**只记录、不改推送** ──
        # 对当日推荐票再跑 2 种问法（相对排序 / 买不买对抗），把"多方法共识"记到
        # 日志/影子深筛/YYYY-MM-DD.json，攒 2~3 周再决定是否接进推力逻辑。
        # 依据：9/23 实验（741条/8天）——单换问法无用，但"多方法一致"的票
        # rank∩bullbear +0.50%/54.7%、rank∩score∩bullbear +0.76%/60.0%。
                # 🔴 v2.10.80（2026-10-18 19:50 左总"因为我要人工代替，所以暂时禁用深筛，停掉深筛"）：
        #   影子深筛也是 AI 深筛（跑相对排序/买不买两种问法），一并停掉。
        #   False = 直接返回、不调 AI；True = 恢复（原行为：只记录不改推送）。
        _SHADOW_DEEPSCREEN = False

        async def _shadow_deepscreen():
            if not _SHADOW_DEEPSCREEN:
                return
            try:
                from src.分析.核心.深筛交叉验证 import run_shadow_cross_verify
                await run_shadow_cross_verify()
            except Exception as e:
                logger.warning(f"影子深筛任务异常(不影响推送): {e}")

        self.scheduler.add_job(
            _shadow_deepscreen,
            trigger="cron", day_of_week="mon-fri",
            # v2.10.36：9:20 → 9:35（给 9:15 早盘扫描让路，避免抢消息/行情；该任务只记录不改推送）
            hour=9, minute=35,
            id="shadow_deepscreen", max_instances=1, misfire_grace_time=300,
        )

        # ═══════════════════════════════════════════════════════════
        # 复盘与胜率推送
        # ═══════════════════════════════════════════════════════════

        # 15:05 全天复盘 + 全天胜率 + 三个时段分别胜率 + AI错误分析 + 整改方案
        from src.调度.复盘.performance_tracker import check_results

        async def _closing_review():
            # v2.9.46：非交易日不跑（休市日没有当日行情，复盘无意义且会推送错误战报）
            if not is_trading_day():
                return
            try:
                # 先结算（防止check_results还没跑）
                from src.调度.复盘.performance_tracker import check_results
                await check_results()

                from src.调度.复盘.performance_tracker import _load as _load2
                today = datetime.now(BEIJING_TZ).strftime("%Y-%m-%d")
                recs = _load2()
                settled_all = [r for r in recs if r.get("result") is not None]
                settled_today = [r for r in settled_all if r.get("date") == today]

                parts = []

                # ── 今日战绩 ──
                if settled_today:
                    tw = sum(1 for r in settled_today if r["result"] == "win")
                    tl = sum(1 for r in settled_today if r["result"] == "loss")
                    tr = tw / len(settled_today) * 100
                    icon_t = "🟢" if tr >= 70 else ("🟡" if tr >= 50 else "🔴")
                    lines = [f"{icon_t} 今日 {tw}赢{tl}亏 胜率{tr:.0f}%", ""]
                    for r in sorted(settled_today, key=lambda x: x.get('day1_return', 0) or 0, reverse=True):
                        arrow = "↑" if r["result"] == "win" else "↓"
                        ret = r.get('day1_return', 0) or 0
                        lines.append(f"{arrow} {r['code']} {r.get('name','')} {ret:+.1f}%")
                    parts.append("\n".join(lines))
                else:
                    # v2.7.20 到点必推：今日无结算也推（不出现历史累计）
                    parts.append("⏰ 今日无已结算记录")

                # ── 胜率+复盘结果（v2.7.20 用户要求：历史累计总胜率彻底移除，微信只推今日）──
                import subprocess, sys
                from pathlib import Path
                # v2.9.31（2026-09-21 左总）：**取消原「短线看板股票」的复盘记录**
                #   原来每天 15:05 跑 `复盘统计-AI\复盘更新.py` → 生成「复盘-YYYY-MM-DD.txt」，
                #   内容是【当天推荐的几十只票】的复盘（其中绝大多数我们根本没买）。
                #   左总要求改为：**只复盘模拟盘真正成交的那一只票，结算后无论盈亏都写**。
                #   新实现见 `模拟盘\卖出复盘.py`（写 复盘统计-AI\模拟盘复盘.txt + 推送复盘）。
                #   ⚠️ 胜率统计保留不变（左总："还是要推送"）。
                for script_name, script_path in [
                    ("胜率", Path(r"C:\Users\44924\Desktop\hello\胜率统计-AI\胜率更新.py")),
                ]:
                    if not script_path.exists():
                        continue
                    try:
                        result = subprocess.run(
                            [sys.executable, str(script_path)],
                            capture_output=True, text=True, encoding="utf-8", timeout=120,
                        )
                        stdout = (result.stdout or "").strip()
                        stderr = (result.stderr or "").strip()
                        if result.returncode == 0:
                            # 只提取 📌 行（每只亏损股的错误分析），去掉📌前缀和摘要废话
                            bullets = []
                            for l in stdout.split("\n"):
                                l = l.strip()
                                if l.startswith("📌"):
                                    bullets.append(l[2:].strip())
                            if bullets:
                                parts.append("\n".join(bullets))
                            else:
                                parts.append(f"✅ {script_name}")
                        else:
                            parts.append(f"❌ {script_name}失败: {(stderr or stdout)[:80]}")
                    except Exception as _sub_e:
                        logger.warning(f"复盘子进程异常: {script_name} {_sub_e}")
                        parts.append(f"❌ {script_name}: 运行异常")

                import sys; sys.path.insert(0, r"C:\Users\44924\Desktop\hello\微信推送")
                from 推送控制器 import push_closing_review
                ok = await push_closing_review(parts)
                if ok:
                    self._mark_pushed("closing")
                return ok
            except Exception as e:
                logger.warning(f"全天复盘失败: {e}")
                return False

        async def _closing_review_wrapped():
            # v2.7.22 防双推：复盘推送耗时 2-3 分钟（结算+两个统计子进程），
            # 直接注册 _closing_review 时周期补推会撞在执行窗口内误判"没推"→ 双推；
            # 包一层与补推共用 _recovering 互斥（_closing_review 本身仍可被补推调用）。
            if "closing" in self._recovering:
                return  # 补推正在跑，cron 不重复推
            self._recovering.add("closing")
            try:
                await _closing_review()
            finally:
                self._recovering.discard("closing")

        self.scheduler.add_job(
            _closing_review_wrapped,
            trigger="cron", day_of_week="mon-fri",
            hour=15, minute=5,
            id="review_1505", max_instances=1, misfire_grace_time=300,
        )

        # 模拟盘：拆成两个时点
        #   9:31  盘中买入 —— 读 9:00 就落盘的 .morning_snapshot.json，按当日开盘价成交
        #   15:20 收盘结算 —— 检查持仓止盈/止损/到期，卖出
        def _sim_trade_sync(phase):
            """同步跑模拟盘撮合（含网络请求），放线程里跑避免阻塞事件循环"""
            import os as _os, sys as _sys
            _root = _os.path.dirname(_os.path.dirname(
                _os.path.dirname(_os.path.abspath(__file__))))
            _sim = _os.path.join(_root, "模拟盘")
            if _sim not in _sys.path:
                _sys.path.insert(0, _sim)
            import 每日运行
            return 每日运行.run(phase=phase)

        async def _sim_dispatch(phase):
            # v2.9.46：非交易日直接跳过
            #   （修复 2026-09-25 中秋：休市日照样每分钟跑 buy → 一直推微信 + 刷 K线501 报错）
            if not is_trading_day():
                return
            # 整段包异常：模拟盘是旁路功能，绝不能因为它报错影响主流程
            try:
                r = await asyncio.to_thread(_sim_trade_sync, phase)
                logger.info(f"模拟盘[{phase}]完成: 卖{r.get('sold')}笔/买{r.get('bought')}笔 "
                            f"| 总资产 {r.get('equity', 0):,.0f}（{r.get('ret_pct', 0):+.2f}%）"
                            f" | 信号源={r.get('source')}")
            except Exception as _e:
                logger.error(f"模拟盘[{phase}]失败（不影响主流程）: {type(_e).__name__} {_e}")

        async def _sim_buy_probe():
            await _sim_dispatch("buy")

        async def _sim_settle_1520():
            await _sim_dispatch("settle")

        # v2.8.2：不再"一到点就买"，改成开盘后【多次看盘口，达标才下手】
        #   （左总："我是在开盘后几分钟内看暗盘资金流入流出…
        #          你应该在开盘以后看哪些指标，然后去进行买入或者卖出操作"）
        # 这些时刻是【看一眼盘口】的时点，达标才买 —— 不是"到点就买"。
        #   每次只补买还没买的；已持仓会被 buy() 自动跳过，重复触发安全。
        #
        # v2.9.17（左总 2026-09-21 拍板）：由"4 个固定时刻"改成【窗口中每分钟】。
        #   依据（回测/回测_巡视频率对比.py，712 条真实信号，规则完全不变，只改巡视点）：
        #     4 档(9:31/9:35/10:00/10:30): 14 笔  胜率71.4%  总收益指数 +129%
        #     每分钟(9:31~10:30)         : 29 笔  胜率58.6%  总收益指数 +355%  ★
        #   分段质量：09点 +8.5% ｜ 10点 +3.6% ｜ 11点 −5.1% ｜ 13点 −5.1%
        #     → 10:30 之后转负，故窗口停在 10:30。
        #   窗口值从 模拟盘/配置.yaml 的「巡视开始/巡视结束」读 → 改配置即生效，不用改代码。
        #   misfire_grace_time 由 600s 收紧到 25s：每分钟一档时若给 10 分钟容忍，
        #   进程卡顿后会"补跑"一串，没必要（左总："没事不用管补跑"）。
        _probe_ranges = [(9, "31-59"), (10, "0-30")]        # 兜底默认 = 9:31~10:30
        try:
            import os as _os, sys as _sys
            _r = _os.path.dirname(_os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))
            _simdir = _os.path.join(_r, "模拟盘")
            if _simdir not in _sys.path:
                _sys.path.insert(0, _simdir)
            import 每日运行 as _dr
            _c = _dr.load_cfg()
            _s = str(_c.get("巡视开始") or "").replace(":", "")
            _e = str(_c.get("巡视结束") or "").replace(":", "")
            if len(_s) == 4 and len(_e) == 4 and _s.isdigit() and _e.isdigit():
                _sh, _sm, _eh, _em = int(_s[:2]), int(_s[2:]), int(_e[:2]), int(_e[2:])
                _rng = []
                for _hh in range(_sh, _eh + 1):
                    _lo = _sm if _hh == _sh else 0
                    _hi = _em if _hh == _eh else 59
                    if _hh == 12:
                        continue                              # 午休 11:30~13:00
                    if _hh == 11:
                        _hi = min(_hi, 30)
                    if _lo <= _hi:
                        _rng.append((_hh, f"{_lo}-{_hi}"))
                if _rng:
                    _probe_ranges = _rng
                    logger.info(f"模拟盘巡视窗口 {_s[:2]}:{_s[2:]}~{_e[:2]}:{_e[2:]} "
                                f"（每分钟一次，共 {sum(int(x.split('-')[1]) - int(x.split('-')[0]) + 1 for _, x in _rng)} 次/天）")
        except Exception as _e:
            logger.warning(f"读取巡视窗口失败，用默认 9:31~10:30: {type(_e).__name__} {_e}")

        for _h, _mexpr in _probe_ranges:
            self.scheduler.add_job(
                _sim_buy_probe,
                trigger="cron", day_of_week="mon-fri",
                hour=_h, minute=_mexpr,
                id=f"sim_probe_{_h:02d}", max_instances=1, misfire_grace_time=25,
            )
        self.scheduler.add_job(
            _sim_settle_1520,
            trigger="cron", day_of_week="mon-fri",
            hour=15, minute=20,
            id="sim_settle_1520", max_instances=1, misfire_grace_time=600,
        )

        # ── 开机补做模拟盘结算（v2.9.56，左总"假如下午/晚上打开怎么办"）──
        # 问题：上面那个任务 misfire 宽限只有 600s → 电脑在 15:20 之后才开机时**不会补跑**，
        #   持仓会一直挂到"下一个交易日的 15:20"才卖 → 实际变成"持 3 天"，偏离"持 2 天"设计。
        # 做法：开机时若"已是交易日 15:20 之后"且"仍有持仓"，补跑一次【只结算】。
        #   幂等：没到期/已清仓 → 卖出 0 笔，无副作用（到期判断按日期，重复跑不会重复卖）。
        async def _sim_settle_catchup():
            if not is_trading_day():
                return
            try:
                from datetime import datetime as _dt4
                if _dt4.now(BEIJING_TZ).time() < time(15, 20):
                    return
                import json as _json4
                from pathlib import Path as _Path4
                _sf = _Path4(__file__).parent.parent.parent / "模拟盘" / "账户状态.json"
                if not _sf.exists():
                    return
                _st = _json4.loads(_sf.read_text(encoding="utf-8-sig"))
                if not _st.get("持仓"):
                    return  # 空仓 → 没什么可结算的
                logger.info("开机补做模拟盘结算（已过 15:20 且仍有持仓）…")
                await _sim_dispatch("settle")
            except Exception as _e:
                logger.warning(f"开机补做模拟盘结算失败（不影响主流程）: {_e}")

        asyncio.create_task(_sim_settle_catchup())

        # v2.9.29（2026-09-21）：**删除「交易时段每分钟生成桌面 HTML」的任务**。
        #   原委：v2.9.14 加它，是因为看板当时是【静态 HTML】，页面打开后永远是死数据。
        #   现在看板已改为【服务端实时渲染】—— `/sim` 路由每次请求现渲染（内部
        #   importlib.reload(看板.py)），数据永远最新，**不需要任何落盘文件**。
        #   而且桌面 HTML 只能反映"生成那一刻"，反而会产生**陈旧数据误导**
        #   （2026-09-21 实盘出现过：看板显示现价 3.23 = 买入价，实际已 3.40）。
        #   左总 2026-09-21："这个东西可以不要了吗？" → 桌面 HTML + 本任务一并清掉。
        #   ⇒ 看板入口统一为：双击 `总看板.vbs` → 切「模拟盘看板」标签（Chrome --app 打开 `/sim`）
        #      （v2.10.7 起三个看板合并为 `/all`，本注释保留历史结论）

        # 盘前预期差数据：周一至周五8:30 提前拉取分析师一致预期
        from src.采集.scrapers.analyst_estimates import batch_fetch_popular_stocks
        async def prefetch_estimates():
            try:
                logger.info("开始预取分析师预期数据...")
                sm = get_sessionmaker()
                async with sm() as session:
                    count = await batch_fetch_popular_stocks(session)
                    await session.commit()
                logger.info(f"分析师预期预取完成: {count}只股票")
            except Exception as e:
                logger.error(f"分析师预期预取失败: {e}")
        self.scheduler.add_job(
            prefetch_estimates,
            trigger="cron",
            day_of_week="mon-fri",
            hour=8, minute=30,
            id="prefetch_estimates",
            max_instances=1,
            misfire_grace_time=300,
        )

        # ── 开机历史结算：检查未结算记录，补跑胜率+复盘（不推微信）──
        try:
            from datetime import datetime as dt
            now = dt.now(BEIJING_TZ)
            today = now.strftime("%Y-%m-%d")
            wd = now.weekday()
            # v2.9.46：只在【真交易日】做（跳过周末 + 法定节假日；修复中秋 9/25 照跑）
            if is_trading_day(now):
                import json
                from pathlib import Path
                catchup_file = Path(__file__).parent.parent.parent / "src/配置" / ".catchup"
                catchup = {}
                if catchup_file.exists():
                    catchup = json.loads(catchup_file.read_text())

                if catchup.get("date") != today:
                    catchup = {"date": today}

                    # 只做数据结算，不补推微信（错过就错过了）
                    # 检查是否有历史未结算记录需要补跑
                    from src.调度.复盘.performance_tracker import _load as _perf_load
                    all_recs = _perf_load()
                    past_unsettled = [
                        r for r in all_recs
                        if r.get("result") is None
                        and r.get("date") != today
                        and r.get("date", "") >= "2026-07-01"
                    ]
                    if past_unsettled:
                        async def _settle_past():
                            from src.调度.复盘.performance_tracker import check_results
                            await check_results()
                            import subprocess
                            # v2.9.31：复盘更新已取消（改为「模拟盘单票卖出复盘」，见 模拟盘/卖出复盘.py）
                            script_map = {
                                "胜率更新": Path(r"C:\Users\44924\Desktop\hello\胜率统计-AI\胜率更新.py"),
                            }
                            for name, spath in script_map.items():
                                if spath.exists():
                                    try:
                                        subprocess.run([sys.executable, str(spath)],
                                            capture_output=True, text=True, encoding="utf-8", timeout=120)
                                        logger.info(f"历史补跑: {name}")
                                    except Exception as e2:
                                        logger.warning(f"历史补跑{name}失败: {e2}")
                            logger.info(f"历史遗留结算完成")
                        asyncio.create_task(_settle_past())

                    # ── 今日收盘后开机：补做胜率+复盘（仅交易日15:05后）──
                    t = now.time()
                    if t >= time(15, 5):
                        today_recs2 = [r for r in all_recs if r.get("date") == today]
                        today_settled2 = [r for r in today_recs2 if r.get("result") is not None]
                        if today_recs2 and not today_settled2:
                            async def _catchup_today():
                                try:
                                    logger.info("开机补做今日收盘复盘...")
                                    from src.调度.复盘.performance_tracker import check_results
                                    await check_results()
                                    # v2.9.31：复盘更新已取消（改为模拟盘单票卖出复盘）
                                    for name, spath in [
                                        ("胜率更新", Path(r"C:\Users\44924\Desktop\hello\胜率统计-AI\胜率更新.py")),
                                    ]:
                                        if spath.exists():
                                            try:
                                                subprocess.run([sys.executable, str(spath)],
                                                    capture_output=True, text=True, encoding="utf-8", timeout=120)
                                                logger.info(f"开机补做{name}完成")
                                            except Exception as e3:
                                                logger.warning(f"开机补做{name}失败: {e3}")
                                    logger.info("今日收盘复盘补做完成")
                                except Exception as e3:
                                    logger.warning(f"今日收盘补做失败: {e3}")
                            asyncio.create_task(_catchup_today())

                    catchup_file.write_text(json.dumps(catchup))

        except Exception as e:
            logger.warning(f"开机补推失败: {e}")

        # ── 推送补发：启动时立即检查一次；另注册周期任务每60秒复查 ──
        # v2.6.6：电脑睡眠/休眠唤醒后（服务未重启）由周期任务自动补推，
        # 不再依赖"开机=重启"这一前提。跨天时重置 .catchup 的 pushed 标记
        # （防止把昨天的标记当成今天已推过）。
        if not hasattr(self, "_recovering"):
            self._recovering = set()  # 正在补推中的类型，防周期任务重入

        async def _check_recover_push():
            """到点没推就补：morning/correction/closing（v2.7.13 已删9:20竞价）。"""
            try:
                from datetime import datetime as _dt2
                now2 = _dt2.now(BEIJING_TZ)
                if not is_trading_day(now2):
                    return
                import json as _json2
                from pathlib import Path as _Path2
                catchup_f = _Path2(__file__).parent.parent.parent / "src/配置" / ".catchup"
                today2 = now2.strftime("%Y-%m-%d")
                catchup_d = _json2.loads(catchup_f.read_text()) if catchup_f.exists() else {}
                # 跨天/新一天：清空昨日推送标记，重新开始计数
                if catchup_d.get("date") != today2:
                    catchup_d = {"date": today2, "pushed": []}
                    try:
                        catchup_f.write_text(_json2.dumps(catchup_d))
                    except Exception:
                        pass
                pushed = catchup_d.get("pushed", [])
                t2 = now2.time()

                async def _recover_push(push_name: str, coro):
                    if push_name in self._recovering:
                        return  # 已在补推中，防周期任务并发重复
                    self._recovering.add(push_name)
                    try:
                        logger.info(f"开机补推: {push_name}")
                        ok = await coro
                        # v2.6.7: 必须推送真正成功才标记；返回 False（如NameError被内部捕获）
                        # 时不写标记，下一轮周期检查自动重试，防止"失败也算推过"永久漏推
                        if ok is not True:
                            logger.warning(f"开机补推{push_name}未成功(返回{ok!r})，不标记，下轮重试")
                            return
                        catchup_d2 = _json2.loads(catchup_f.read_text()) if catchup_f.exists() else {}
                        if catchup_d2.get("date") != today2:
                            catchup_d2 = {"date": today2, "pushed": []}
                        if push_name not in catchup_d2.get("pushed", []):
                            catchup_d2.setdefault("pushed", []).append(push_name)
                            catchup_f.write_text(_json2.dumps(catchup_d2))
                    except Exception as e4:
                        logger.warning(f"开机补推{push_name}失败: {e4}")
                    finally:
                        self._recovering.discard(push_name)

                # v2.10.37（2026-10-13 左总"早上全部交给你"）：9:00 → **9:15**。
                #   v2.10.36 只改了 cron，漏了这处「开机补推」闸门 —— 实测 10-13 09:00:11
                #   补推抢跑直接把选股跑了（cron 9:15 形同虚设），且当时预计算 grades 只
                #   覆盖 146/174 → 28 只候选静默丢失 + 触发 1 次闸门拦截。
                #   补推闸门必须 >= cron 时间，否则补推永远先跑。
                #   ⚠️ 下一行的「隔夜窗口截止」仍是今早 9:00（选股口径不变，勿动）。
                #   回滚：改回 time(9, 0)。
                if MORNING_SCAN_ENABLED and t2 >= time(9, 15) and "morning" not in pushed:
                    # v2.7.83：当天快照已存在 → morning 扫描已跑过（AI已出票、快照已在
                    # push_sab_scan 推送前落盘），直接把 morning 标记完成，不再补推——
                    # 避免"9:00扫描成功但微信推送失败"时每60秒重复全量重跑AI烧钱；
                    # 看板今日追踪读快照不受微信影响。
                    snap_f = _Path2(__file__).parent.parent.parent / "src/配置" / ".morning_snapshot.json"
                    snap_today = False
                    if snap_f.exists():
                        try:
                            snap_d = _json2.loads(snap_f.read_text(encoding="utf-8-sig"))
                            snap_today = snap_d.get("date") == today2
                        except Exception:
                            snap_today = False
                    if snap_today:
                        if "morning" not in catchup_d.get("pushed", []):
                            catchup_d.setdefault("pushed", []).append("morning")
                            try:
                                catchup_f.write_text(_json2.dumps(catchup_d))
                            except Exception:
                                pass
                    else:
                        # v2.7.84：等开机追补（含深翻页回补隔夜消息）完成再选股——
                        # 否则补推抢跑，隔夜窗口还是空的 → AI 无候选 → 看板 0 只。
                        _ct = getattr(self, "_catchup_task", None)
                        if _ct is not None and not _ct.done():
                            try:
                                await asyncio.wait_for(asyncio.shield(_ct), timeout=600)
                            except Exception as _ct_e:
                                logger.warning(f"开机追补等待超时/异常，继续补推: {_ct_e}")
                        # v2.7.15/77：补推必须用隔夜窗口，且截止到今早 9:00（不含盘中消息）——
                        # 用户硬要求"只看昨交易日15点到9点，不要盘中消息"。晚开机补推时若窗口
                        # 按"现在"算，会把 9:00 后已发酵的盘中消息并进来，故加 before 截止。
                        from src.工具.trading_window import calc_overnight_hours as _calc_overnight
                        from src.工具.trading_window import overnight_cutoff_utc as _overnight_cutoff
                        _ov_hours = _calc_overnight()
                        _ov_cutoff = _overnight_cutoff()  # 今早 9:00（UTC），截止盘中消息
                        from src.调度.扫描.morning_brief import push_morning_picks
                        asyncio.create_task(_recover_push(
                            "morning", push_morning_picks(hours=_ov_hours, before=_ov_cutoff)))

                # v2.7.50：9:30 早盘确认补推已删除（9:30 推送整体取消，全部并到 9:00）

                if t2 >= time(15, 5) and "closing" not in pushed:
                    asyncio.create_task(_recover_push("closing", _closing_review()))

            except Exception as e:
                logger.warning(f"开机补推检查失败: {e}")

        asyncio.create_task(_check_recover_push())

        # ── 开机追补：快速跑几轮填补停机期间的消息空白 ──
        self._catchup_task = asyncio.create_task(self._startup_catchup(scrapers))

        # ── 开机统计补齐：每次开机（交易日）无条件结算+刷新胜率Excel+复盘txt ──
        # 幂等：check_results只结算未结算；胜率更新按(code,date)去重；复盘按code去重
        # 作用：不依赖15:05是否跑成/是否失败，只要电脑开机就保证统计文档写全
        asyncio.create_task(self._stats_catchup())

        self.scheduler.start()
        # 战报不推微信了，只推精选
        self._flush_task = asyncio.create_task(self._flush_to_desktop())
        # 每分钟检查一次交易时段，调整频率
        self.scheduler.add_job(
            self._adjust_intervals,
            trigger="interval",
            seconds=60,
            id="adjust_intervals",
            max_instances=1,
        )
        # v2.9.36（2026-09-22 左总"检测出问题马上推送"）：自检巡检
        # 每 20 分钟一遍；只在工作日 8:00-22:00 真正执行（夜里跳过防误报）；
        # 只在发现问题时推微信，同类问题每天最多 1 次（防刷屏）。
        self.scheduler.add_job(
            self._selfcheck,
            trigger="interval",
            minutes=20,
            id="selfcheck",
            max_instances=1,
        )
        # ── v2.10.19（2026-10-07 左总"像程序员一样检测哪里有故障、哪个 API 掉了"）──
        # **接口探活**每 5 分钟一遍（只发 HTTP 请求，约 2 秒，零 token、不调 AI）。
        # 与 20 分钟的完整自检分工：探活抓"接口挂了"，自检抓"数据/口径不对"。
        # ⚠️ 不加"仅交易日"限制 —— 接口该什么时候都能探，休市时挂了同样要知道。
        self.scheduler.add_job(
            self._api_watch,
            trigger="interval",
            minutes=5,
            id="api_watch",
            max_instances=1,
        )
        # 推送补发复查：每60秒检查该推的推了没（睡眠唤醒/服务未重启也能补推）
        # v2.6.6: 电脑睡眠唤醒后 APScheduler 把错过的 cron 判 missed 丢弃，
        # 而补推逻辑原来只在服务启动时执行一次 → 睡眠后永远漏推。
        # 现在周期复查，任何时刻到点没推就补，跨天自动重置标记。
        self.scheduler.add_job(
            _check_recover_push,
            trigger="interval",
            seconds=60,
            id="recover_push_check",
            max_instances=1,
            misfire_grace_time=3600,
        )
        # 健康监控：每10分钟检查一次，抓取停了主动告警
        self.scheduler.add_job(
            self._health_check,
            trigger="interval",
            seconds=600,
            id="health_check",
            max_instances=1,
        )
        # ── v2.10.53（2026-10-15 左总"人工深筛"）：**增量初筛** ──
        # 盘后每轮抓取（600s）后，把"水位线之后新入库的 A股相关消息"判一遍（单遍），
        # 结果**追加**到 .filtered_news.json → 看板即显"入选初筛"，左总才能边抓边选消息。
        # ⚠️ 开机补跑天然覆盖（水位线存文件里，关机积压开机后第一次跑一次补判）
        # ⚠️ 没有新消息 = 不调 LLM（盘中不抓消息 → 空转零成本）
        # ⚠️ 判读失败 → 不落盘、不推进水位线 → 下轮重判（宁重复不丢）
        # 🔴🔴 v2.10.126（2026-10-21 22:07 左总"一小时一轮"）：增量初筛 10 分钟 → **60 分钟**。
        #   起因：这是每天唯一烧 DeepSeek 的地方（今日 206 次调用 / 205 万 tokens / 约 4 元，
        #   占全天 LLM 开销的 97%），而它唯一的产出是"消息看板上每条消息的入选/淘汰标注"。
        #   左总确认标注要留、但没必要 10 分钟一次 ⇒ 降频到 1 小时，成本降约 83%（约 0.6 元/天）。
        #   代价：标注最多延迟 1 小时（盘后看消息完全够用）。
        #   ⚠️ 不会漏消息：`ai_news_filter_incremental` 按**水位线**纯增量取数、每轮上限 `_INC_MAX`，
        #      超上限的部分下一轮接着判（水位线只推进到已判的最后一条）。
        #   回滚：seconds 改回 600。
        self.scheduler.add_job(
            self._incremental_filter,
            trigger="interval",
            seconds=3600,
            id="incremental_filter",
            max_instances=1,
            misfire_grace_time=3600,
        )
        # ── v2.10.54（2026-10-17 左总"我要手动点击分析才能开始分析"）──
        # 🔴 「入选即自动分析」的那个 60s 定时任务**已删除**。
        #    现在受益链**只有一条触发路径**：看板点该条的「🔗 分析」
        #    → POST /news-board/deep-analyze → 后台跑。
        #    回滚：见 manual_deep.py.bak-改手动分析 / 本文件 .bak-改手动分析。
        # 日志清理：每7天自动删除旧日志
        self.scheduler.add_job(
            self._cleanup_logs,
            trigger="interval",
            days=7,
            id="cleanup_logs",
            max_instances=1,
        )
        logger.info(f"调度器已启动，共 {len(scrapers)} 个任务")

    async def _backfill_until(self, scraper: BaseScraper,
                             min_lookback_hours: float = 0) -> datetime:
        """v2.9.56：算该源深翻页的**目标时间**（gap-aware，只补空档）。

        = max(该源库内最新一条 published_at − 1 分钟, 上一交易日 15:00)

        为什么不直接固定"翻回上一交易日 15:00"：
        - 服务正常连续抓取时，库内已是最新 → 目标≈现在 → **第一页就停，零浪费**；
        - 停机后有空洞 → 目标正好落在空洞边缘，**只补没抓到的部分**；
        - 下限锁在"上一交易日 15:00"→ 即使停了一周也最多只回补到选股窗口起点，
          不会灌进一堆与选股无关的陈年消息（也顺带把请求量兜住）。
        """
        from src.工具.trading_window import overnight_start_utc
        try:
            floor_bj = overnight_start_utc().astimezone(BEIJING_TZ) - timedelta(minutes=1)
        except Exception:
            floor_bj = datetime.now(BEIJING_TZ) - timedelta(hours=24)

        try:
            async with self._sessionmaker() as _s:
                rows = await repo.list_news(_s, source_id=scraper.source_id, limit=1)
            if rows and rows[0].published_at is not None:
                latest = rows[0].published_at
                if latest.tzinfo is None:  # 库里 published_at 存的是北京时间
                    latest = latest.replace(tzinfo=BEIJING_TZ)
                else:
                    latest = latest.astimezone(BEIJING_TZ)
                target = max(latest - timedelta(minutes=1), floor_bj)
                # 🔴 v2.10.144：**启动补全强制回补 N 小时**。
                #   原来的 gap-aware 只认"该源最新一条"——最新一条是今晚 22 点，
                #   目标就是 22 点前 1 分钟 ⇒ **中间白天那 20 小时的空洞永远补不到**
                #   （这就是"启动自动补了、但消息还是少"的真正原因）。
                if min_lookback_hours > 0:
                    # 🔴 方向不能搞反：目标时间**越早 = 要翻的页越多**。
                    #   所以取 min(target, N小时前)，再抬到 floor 之上（不早于上一交易日 15:00）。
                    _from = datetime.now(BEIJING_TZ) - timedelta(hours=min_lookback_hours)
                    target = max(min(target, _from), floor_bj)
                return target
        except Exception as e:
            logger.warning(f"追补目标计算失败({scraper.source_id}): {e}")
        if min_lookback_hours > 0:
            try:
                _from = datetime.now(BEIJING_TZ) - timedelta(hours=min_lookback_hours)
                return min(floor_bj, _from) if _from < floor_bj else max(_from, floor_bj)
            except Exception:
                pass
        return floor_bj

    # ── v2.10.123：补全轮转游标（持久化，关机不丢进度）──
    @staticmethod
    def _cursor_path() -> Path:
        # parents[1] = src → src/配置/.backfill_cursor.json（与其他运行时 json 同目录）
        return Path(__file__).resolve().parents[1] / _BACKFILL_CURSOR_FILE

    def _cursor_load(self, total: int) -> int:
        """读"下次从第几个源开始补"；文件缺失/损坏/越界 → 0。"""
        if total <= 0:
            return 0
        try:
            d = json.loads(self._cursor_path().read_text(encoding="utf-8"))
            return int(d.get("idx") or 0) % total
        except Exception:
            return 0

    def _cursor_save(self, idx: int) -> None:
        try:
            p = self._cursor_path()
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(
                json.dumps({"idx": int(idx),
                            "updated_at": datetime.now(BEIJING_TZ).strftime("%Y-%m-%d %H:%M:%S")},
                           ensure_ascii=False),
                encoding="utf-8")
        except Exception as e:
            logger.debug(f"补全游标写入失败（不影响补全）: {e}")

    async def _run_backfill(self, scrapers: list, reason: str, page_cap: int = 60,
                            budget_sec: int = 900) -> None:
        """v2.9.56：对全部源做一次「深翻页补全」——把没抓到的消息空档补回来。

        用于两个时机：① 8:40 盘前补全（保证 9:00 选股原料完整）；② 开机追补。
        每源一轮即可（深翻页本身已覆盖"从最新翻到目标时间"的全过程），
        页数上限 sina 180、其余 60（实测 20 小时窗口 10 页内翻完，上限只是兜底）。

        ⚠️ 请求量实测（2026-10-02，`工具/实测深翻页.py --hours 200`，最坏情况=长假后首次开机）：
          总量 **约 365 次请求 / 约 3 分钟**（顺序发起，每页间隔 0.3~0.5s，单源串行、无并发）。
          对照组：机器整夜开着时，盘后 600s 轮询一晚上就要发 **约 540 次**（18h × 6轮/h × 5源）
          → **补全比"正常轮询"还少 30%**，所以它**不是**封 API 的风险来源。
          常态（只关一晚，gap ~18h）更小：每源约 13 页 → **合计约 65 次**。
        ⚠️ 单飞保护：8:40 定时任务与开机追补在"8:40~9:00 之间开机"时会撞在一起（misfire 宽限
          20 分钟）→ 用 `_backfilling` 做单飞，第二次直接跳过（两者补的是同一个空档，没必要跑两遍）。
        """
        # v2.9.56：单飞保护 —— "8:40~9:00 之间开机"时，8:40 的定时任务（misfire 宽限 20 分钟）
        #   会和开机追补同时发起；两者补的是同一个空档 → 第二次直接跳过，避免请求翻倍。
        if self._backfilling:
            logger.info(f"深翻页补全已在运行，跳过本次：{reason}")
            return

        import time as _tb
        logger.info(f"深翻页补全开始：{reason}")
        self._backfilling = True
        self._backfill_started = _tb.time()        # v2.10.122：看门狗用
        self._backfill_budget = budget_sec         # v2.10.134：看门狗阈值跟预算走
        _deadline = _tb.time() + budget_sec   # v2.10.122：整体上限（默认 15 分钟）
        _done = 0
        # 🔴 v2.10.123：核心源每次先补 + 其余按持久化游标轮转。
        #   否则反复开关机会永远停在 sina/wallstreetcn 这几个源上，后面 40+ 个源一辈子轮不到。
        _core = [s for s in scrapers if s.source_id in _BACKFILL_CORE_SOURCES]
        _rest = [s for s in scrapers if s.source_id not in _BACKFILL_CORE_SOURCES]
        _c0 = self._cursor_load(len(_rest))
        _ridx_all = list(range(len(_rest)))
        _rot = _ridx_all[_c0:] + _ridx_all[:_c0]        # 游标轮转后的顺序
        # v2.10.134：慢源挪到队尾 —— 游标索引不变（仍指向 _rest 原序），只调整执行顺序
        _fast = [i for i in _rot if _rest[i].source_id not in _BACKFILL_SLOW_SOURCES]
        _slow = [i for i in _rot if _rest[i].source_id in _BACKFILL_SLOW_SOURCES]
        _order = [(None, s) for s in _core]                      # 核心源：每次必补
        _order += [(i, _rest[i]) for i in (_fast + _slow)]       # 其余：快源先、慢源垫后
        if _slow:
            logger.info(f"深翻页补全：{len(_slow)} 个已知慢源排在队尾"
                        f"（{','.join(_rest[i].source_id for i in _slow)}）")
        if _c0:
            logger.info(f"深翻页补全：核心 {len(_core)} 源每次先补，"
                        f"其余从第 {_c0}/{len(_rest)} 个接着往后（反复开关机也能逐个轮到）")
        try:
            for _ridx, scraper in _order:
                # 🔴 v2.10.122：整体超时 —— 旧版没有上限，13:43 那次卡了近 2 小时把采集拖停。
                #   超时就收手，剩下的空档交给下一轮补全（gap-aware，不会丢消息）。
                if _tb.time() > _deadline:
                    logger.warning(
                        f"深翻页补全整体超时（{budget_sec // 60} 分钟），已补 {_done}/{len(scrapers)} 个源，"
                        f"余下留给下一轮")
                    break
                # v2.10.144：启动补全强制回补 24 小时，堵住"开机前的空洞"
                target = await self._backfill_until(scraper, min_lookback_hours=24)
                try:
                    scraper.deep_until = target
                    scraper.deep_max_pages = 180 if scraper.source_id == "sina" else page_cap
                    logger.info(
                        f"深翻页补全 {scraper.source_id}: 目标 {target.strftime('%m-%d %H:%M')}"
                        f"（上限{scraper.deep_max_pages}页）")
                    # 🔴 v2.10.122：单源上限（一个源卡住/翻页死循环不该拖死整轮补全）
                    #   v2.10.134：180 → **60 秒** —— 5 个慢源 × 180s = 900s 正好吃光
                    #   15 分钟预算，其余源全没轮到。
                    # 🔴🔴 v2.10.142（2026-10-26 08:35 实盘事故）：
                    #   **60 秒把 sina 整源切死** —— 08:33:32 开始翻页，55 页抓完 1100 条
                    #   （实测 58 秒），刚进入库就被 `wait_for` 取消 ⇒ **1100 条一条没进库**，
                    #   日志只留一句"单源超时（60s），跳过该源"，当天消息看板 0 条。
                    #   ⇒ 改成**按源区分**：只有 `_BACKFILL_SLOW_SOURCES` 那 5 个真慢源用 60s，
                    #     其余正常源给 180s（抓取+入库都要算在这一次 wait_for 里）。
                    #   慢源已在队尾，60s 切断不影响别人；正常源给足时间才不会白抓。
                    _tmo = (_BACKFILL_SOURCE_TIMEOUT
                            if scraper.source_id in _BACKFILL_SLOW_SOURCES
                            else _BACKFILL_NORMAL_TIMEOUT)
                    await asyncio.wait_for(self._poll_source(scraper, catchup=True), _tmo)
                    _done += 1
                    # 🔴 v2.10.123：每补完**一个非核心源**就推进游标 —— 这样"开机→补几个→关机"
                    #   反复几次也能逐个轮到，不会永远只补前几个。
                    if _ridx is not None and _rest:
                        self._cursor_save((_ridx + 1) % len(_rest))
                    await asyncio.sleep(2)
                except asyncio.TimeoutError:
                    _tto = (_BACKFILL_SOURCE_TIMEOUT
                            if scraper.source_id in _BACKFILL_SLOW_SOURCES
                            else _BACKFILL_NORMAL_TIMEOUT)
                    logger.warning(f"深翻页补全 {scraper.source_id} 单源超时"
                                   f"（{_tto}s），跳过该源")
                except Exception as e:
                    logger.warning(f"深翻页补全 {scraper.source_id} 失败: {e}")
                finally:
                    try:
                        scraper.deep_until = None
                        scraper.deep_max_pages = 0
                    except Exception:
                        pass
        finally:
            self._backfilling = False
            self._backfill_started = 0.0
        logger.info(f"深翻页补全结束：{_done}/{len(scrapers)} 个源完成")

    def _backfill_watchdog(self) -> None:
        """v2.10.122：深翻页补全看门狗（每分钟由 `_adjust_intervals` 调用）。

        为什么必须有它：`_run_backfill` 的 `finally` 只有在函数**能继续执行**时才跑到。
        一旦卡死在某个 await（13:43 那次卡了近 2 小时），finally 永远不执行，
        `_backfilling` 恒为 True ⇒ `_poll_source` 对所有源提前 return ⇒ **采集静默停摆**，
        日志里却只有一行"深翻页补全开始"，没有任何异常线索。

        ⇒ 超过 18 分钟（比内部 15 分钟上限再留 3 分钟余量）就强制复位并告警。

        🔴 v2.10.134：阈值改成 **跟本次预算走**（budget + 3 分钟）。
           v2.10.132 把盘前预算提到 30 分钟，但这里写死 18 分钟 ⇒ 盘前那次会在第 18 分钟
           被误判"卡死"强制复位，30 分钟预算等于白给。已修正。
        """
        import time as _tw
        if not self._backfilling or not self._backfill_started:
            return
        _run = _tw.time() - self._backfill_started
        _limit = getattr(self, "_backfill_budget", 900) + 180
        if _run > _limit:
            logger.error(
                f"🔴 深翻页补全已运行 {_run/60:.1f} 分钟仍未结束（预算 "
                f"{getattr(self, '_backfill_budget', 900)/60:.0f} 分钟）→ 判定卡死，"
                f"强制复位 _backfilling（采集立即恢复；本轮补全放弃）")
            self._backfilling = False
            self._backfill_started = 0.0

    async def _startup_catchup(self, scrapers: list) -> None:
        """开机智能追补（v2.9.56）。

        方案由 `catchup_plan(now_bj)` 决定 —— 交易日**任何时段开机**都深翻页补全
        （gap-aware，只补没抓到的空档）；休市日只浅抓 1 轮。
        判定逻辑与"为什么盘中也要补"见 `catchup_plan` 的 docstring。
        """
        from datetime import datetime as dt
        now_bj = dt.now(BEIJING_TZ)
        deep, rounds_per_source, reason = catchup_plan(now_bj)

        # 🔴🔴 v2.10.121（2026-10-21 19:35 左总实测"打开大概花了 2 分钟"）：
        #   服务一启动就**立刻**跑 52 源的深翻页补全（串行、每源 60~180 页），
        #   把事件循环和出口连接打满 ⇒ 左总双击看板的头几分钟，每个接口都在排队，
        #   页面要等一两分钟才出内容，模拟盘/消息看板同样慢。
        #   ⇒ **开机先静默 180 秒**：这段时间只服务 API，让看板秒开；之后才开始补数据。
        #   代价：开机后 3 分钟内新消息入库延后（补全会把这些补回来，一条不少）。
        #   回滚：把 180 改成 0。
        _quiet = 180
        if _quiet > 0:
            logger.info(f"开机静默 {_quiet}s：先让看板可打开，再开始补数据"
                        f"（{reason}）")
            await asyncio.sleep(_quiet)

        logger.info(f"开机追补: {reason}")
        if deep:
            # v2.10.144：回补 24 小时 × 49 源，900 秒（15 分钟）跑不完 →
            #   与 8:35 盘前补全同口径给 1800 秒（30 分钟）。超时机制仍在，不会无限拖。
            await self._run_backfill(scrapers, reason, budget_sec=1800)

        if rounds_per_source:
            for scraper in scrapers:
                try:
                    for round_num in range(1, rounds_per_source + 1):
                        try:
                            await self._poll_source(scraper, catchup=True)
                            await asyncio.sleep(2)
                        except Exception as e:
                            logger.warning(f"追补 {scraper.source_id} 第{round_num}轮失败: {e}")
                finally:
                    try:
                        scraper.deep_until = None
                        scraper.deep_max_pages = 0
                    except Exception:
                        pass
        logger.info("开机追补完成")

        # 🔴 v2.10.140（2026-10-22 20:34 左总「以后我希望只要我看板打开，就能正常去拉消息
        #   跑初筛的」）：
        #   原来补全跑完流程就结束了，**第一轮初筛要等 interval=3600 才触发**。
        #   实测今天：20:24 补全完成（补回 269 条），初筛排到 **21:09** ——
        #   中间 45 分钟看板上看不到任何新入选，左总以为"消息还是很少"。
        #   ⇒ 补完**立刻判一轮**，把刚补回来的消息马上标出来。
        #
        #   成本：`ai_news_filter_incremental()` 自带水位线判断 ——
        #     没有新消息就直接返回、**不调 LLM、零成本**；有新消息才判（今天这批约 1 毛）。
        #   回滚：删掉这个 try 块即可，回到"只在整点小时判"。
        try:
            await self._incremental_filter()
        except Exception as e:
            logger.warning(f"开机追补后的初筛失败（不影响其它链路，整点那轮仍会跑）: {e}")


        # 🔴 v2.10.128（2026-10-21 23:15 左总"晚上关机早上打开，是堆在一起跑一轮吗？"）：
        #   **补判必须放在采集之后**（先有消息才能判），而且要**连续跑多轮**。
        #   原因：单轮上限 `_INC_MAX=700`，隔夜积压实测 3123 条 ⇒ 一轮只判 1/5，
        #   剩下要等 1 小时定时器，5 小时才判完（早上 8 点开机、下午 1 点才标完）。
        await self._catchup_incremental_loop()

    async def _catchup_incremental_loop(self) -> None:
        """开机补判：连续跑增量初筛，直到水位线不再推进（或达到轮次上限）。

        判定"还有没有剩余"用**水位线是否变化**（比"入选数为 0"可靠：
        判了 700 条全淘汰时入选也是 0，但水位线会动）。
        每轮成本约 ¥0.02，8 轮约 ¥0.16；没消息时每轮立即返回、零成本。
        """
        import time as _t
        try:
            from src.分析.核心.ai_news_filter import _wm_last_at
        except Exception:
            _wm_last_at = None

        _t0 = _t.time()
        _rounds = 0
        for i in range(8):                      # 8 轮 × 700 = 5600 条，够覆盖隔夜+周末
            _before = _wm_last_at() if _wm_last_at else None
            await self._incremental_filter()
            _rounds = i + 1
            _after = _wm_last_at() if _wm_last_at else None
            if _before is not None and _after == _before:
                break                           # 水位线没动 = 没有新消息了，判完了
            await asyncio.sleep(3)

        logger.info(f"开机补判结束：跑了 {_rounds} 轮，耗时 {(_t.time() - _t0) / 60:.1f} 分钟")

    async def _stats_catchup(self) -> None:
        """开机统计补齐 — 每次服务启动（交易日）无条件执行一次。

        结算所有到期推荐 → 刷新胜率Excel → 刷新复盘txt。
        全部幂等：check_results 只结算未结算的；胜率更新按 (code,date) 去重；
        复盘更新按 code 去重。重复运行不产生重复数据。
        作用：即使 15:05 定时任务没跑成/子进程失败，只要电脑开机就补齐统计文档。
        """
        try:
            from datetime import datetime as _dt
            now_bj = _dt.now(BEIJING_TZ)
            # 周末也跑：周五15:05没跑成时，周末开机补结算/补文档（check_results按最新收盘价结算，幂等无害）
            logger.info("开机统计补齐: 开始")
            # 1. 结算所有到期推荐
            from src.调度.复盘.performance_tracker import check_results
            await check_results()
            # 2. 刷新统计文档（子进程，幂等）—— v2.9.31：只刷新胜率，复盘已改为模拟盘单票复盘
            import subprocess as _sub
            import sys as _sys
            from pathlib import Path as _Path
            for script_name, script_path in [
                ("胜率", _Path(r"C:\Users\44924\Desktop\hello\胜率统计-AI\胜率更新.py")),
            ]:
                if not script_path.exists():
                    logger.warning(f"开机统计补齐: {script_name} 脚本不存在: {script_path}")
                    continue
                try:
                    result = _sub.run(
                        [_sys.executable, str(script_path)],
                        capture_output=True, text=True, encoding="utf-8", timeout=120,
                    )
                    stdout = (result.stdout or "").strip()
                    stderr = (result.stderr or "").strip()
                    if result.returncode == 0:
                        key = [l for l in stdout.split("\n") if any(
                            kw in l for kw in ["已结算", "待结算", "新增", "无新", "完成", "退出"])]
                        if key:
                            logger.info(f"开机统计补齐: {script_name} ✅ {' | '.join(key[:2])}")
                        else:
                            logger.info(f"开机统计补齐: {script_name} ✅ 已执行")
                    else:
                        logger.warning(f"开机统计补齐: {script_name} ❌ {(stderr or stdout)[:200]}")
                except Exception as e:
                    logger.warning(f"开机统计补齐: {script_name} 异常: {e}")
            logger.info("开机统计补齐: 完成")
        except Exception as e:
            logger.warning(f"开机统计补齐失败: {e}")

    async def _health_check(self) -> None:
        """健康监控：检查最近抓取是否正常。超过15分钟无新数据→告警。

        ⚠️ v2.9.55：**交易时段直接跳过** —— 盘中已改为「不抓取」（左总"盘中不收集消息"，
           盘中消息不进选股窗口），此时"无新消息"属**预期行为**，不报警。
        """
        if is_trading_time():
            return
        try:
            sm = get_sessionmaker()
            async with sm() as session:
                from src.存储 import repository as repo
                latest = await repo.list_news(session, limit=1)
                if not latest:
                    return
                now = datetime.now(BEIJING_TZ)
                latest_time = latest[0].published_at
                if latest_time is None:
                    return
                # published_at 是北京时间还是UTC？按北京时间处理
                if latest_time.tzinfo is None:
                    latest_time = latest_time.replace(tzinfo=BEIJING_TZ)
                gap_minutes = (now - latest_time).total_seconds() / 60

                if gap_minutes > 30:
                    msg = f"🚨 系统异常：{gap_minutes:.0f}分钟无新消息入库！请检查服务是否正常运行。"
                    logger.critical(msg)
                    # 健康告警仅记录日志，不推微信
                elif gap_minutes > 15:
                    msg = f"⚠️ 系统提示：{gap_minutes:.0f}分钟无新消息入库。可能是盘后正常静默，也可能是抓取异常。"
                    logger.warning(msg)
        except Exception as e:
            logger.warning(f"健康检查失败: {e}")

    async def _incremental_filter(self) -> None:
        """v2.10.53（2026-10-15 左总"人工深筛"）：增量初筛 —— 判"水位线之后新入库的消息"。

        每 3600s（1 小时）跑一遍 —— v2.10.126 左总"一小时一轮"（原 600s）。
          省 DeepSeek：今日 206 次调用/205 万 tokens 占全天开销 97%，降频后约 0.6 元/天。
          · 有新消息 → 单遍判读 → **追加**到 .filtered_news.json → 看板显"入选初筛"
          · 无新消息 → 直接返回（不调 LLM，零成本）
          · 判读失败 → 不推进水位线，下轮重判（宁重复不丢）
        开机补跑靠水位线天然覆盖。
        """
        try:
            # ══ v2.10.63（2026-10-17 左总"按键词筛前先读正文"）══
            # 先把「content=标题」的空壳消息补成真全文，否则关键词筛选读不到正文。
            # 每轮补 150 条（4 并发 + 同站间隔），盘后 600s 一轮，一天足够摊完全库。
            # 失败不影响初筛（原样保留标题当正文）。
            try:
                from src.采集.pipeline.body_fetcher import fill_missing
                _st = await fill_missing(limit=150, days=2)
                if _st.get("ok"):
                    logger.info(f"正文补全：{_st['ok']}/{_st.get('total', 0)} 条")
            except Exception as _e:
                logger.warning(f"正文补全失败（不影响初筛）: {_e}")

            from src.分析.核心.ai_news_filter import ai_news_filter_incremental
            new_ids = await ai_news_filter_incremental()
            if new_ids:
                logger.info(f"增量初筛：新增入选 {len(new_ids)} 条")
        except Exception as e:
            logger.warning(f"增量初筛失败（下轮自动重试）: {e}")

    async def _cleanup_logs(self) -> None:
        """每7天清理超过7天的旧日志文件。"""
        import time as _time
        from pathlib import Path as _Path
        log_dir = _Path(__file__).parent.parent.parent / "日志"
        if not log_dir.exists():
            return
        cutoff = _time.time() - 7 * 86400
        for f in log_dir.glob("*.log*"):
            try:
                if f.stat().st_mtime < cutoff:
                    f.unlink()
                    logger.info(f"清理旧日志: {f.name}")
            except Exception:
                pass

    async def _selfcheck(self) -> None:
        """v2.9.36：自检巡检 —— 发现问题立刻推微信（纯观测，绝不影响主流程）。"""
        try:
            from src.调度.自检 import run_selfcheck
            await run_selfcheck("定时")
        except Exception as e:
            logger.warning(f"自检任务异常（忽略，不影响主流程）: {type(e).__name__} {e}")

    async def _api_watch(self) -> None:
        """v2.10.19：全接口探活（每 5 分钟，零 token）。

        只做「接口能不能正常返回」这一层，**不跑交易日窗口**（休市时接口同样该通）。
        异常时复用自检那套 pushplus 推送 + 「同类每天最多 1 次」去重。
        """
        try:
            # ⚠️ 本模块头部没有 import json / Path（避免影响既有代码），这里局部引入
            import json as _json
            from pathlib import Path as _Path
            from src.调度.深度巡检 import check_api_all
            # 🔴 v2.10.38（2026-10-13 左总"短线看板又没啦"）：`check_api_all` 是**同步**
            #   函数（urllib 探 127.0.0.1），原来直接调用 ⇒ 阻塞事件循环；一旦被探的
            #   接口卡住（如 /board/links），循环冻结 20s+，看板与所有调度任务一起停摆。
            #   必须下线程跑。
            bad, title, detail = await asyncio.to_thread(check_api_all)
            if not bad:
                return
            logger.warning(f"接口探活异常 · {title}：{(detail or '')[:200]}")
            st_file = _Path(__file__).parent.parent / "配置" / ".watchdog_state.json"
            today = datetime.now().strftime("%Y-%m-%d")
            try:
                st = _json.loads(st_file.read_text(encoding="utf-8")) if st_file.exists() else {}
            except Exception:
                st = {}
            if st.get("api_alerted") == today:
                return
            # v2.10.73：探活告警推送已关闭 → 只留上面那行 warning 日志
            if not PUSH_API_ALERT:
                return
            from src.展示.pushers import pushplus
            body = (f"**探活时间**：{datetime.now():%m-%d %H:%M}（每 5 分钟一次）\n\n"
                    f"### 🔴 {title}\n{detail}\n\n"
                    "---\n（深度巡检 · 只探接口可达性，不看返回内容）")
            if await pushplus.send("🔴 短线AI 接口探活告警", body):
                st["api_alerted"] = today
                st_file.parent.mkdir(parents=True, exist_ok=True)
                st_file.write_text(_json.dumps(st, ensure_ascii=False, indent=2), encoding="utf-8")
                logger.info("接口探活告警已推送")
        except Exception as e:
            logger.warning(f"接口探活任务异常（忽略）: {type(e).__name__} {e}")

    async def _adjust_intervals(self) -> None:
        """根据交易时段调整抓取频率。"""
        # 🔴 v2.10.122（2026-10-21 左总"已经没有自启动了，你先做吧"）：
        #   深翻页补全的**看门狗**。`_run_backfill` 的 finally 只在本函数能继续执行时才跑到；
        #   一旦卡死在某个 await（13:43 那次就卡了 2 小时），finally 永远不执行，
        #   `_backfilling` 一直为 True ⇒ `_poll_source` 对所有源提前 return ⇒ **采集静默停摆**，
        #   而日志里只有一行"深翻页补全开始"、看不出异常。
        #   ⇒ 每分钟巡检一次：运行超时就直接复位，宁可放弃这次补全，也不能让采集停着。
        self._backfill_watchdog()

        trading = is_trading_time()
        for source_id, (trading_int, after_int) in self._job_intervals.items():
            job_id = f"poll_{source_id}"
            job = self.scheduler.get_job(job_id)
            if job is None:
                continue
            target = trading_int if trading else after_int
            # v2.9.55：target <= 0 表示「该时段不抓取」→ **暂停 job**（另一个时段到点自动恢复）
            if target <= 0:
                if job.next_run_time is not None:
                    self.scheduler.pause_job(job_id)
                    logger.info(f"{source_id}: {'盘中' if trading else '盘后'}不抓取 → 已暂停")
                continue
            # 从"暂停"回到"运行"（如 15:30 收盘后恢复盘后抓取）
            if job.next_run_time is None:
                self.scheduler.resume_job(job_id)
                logger.info(f"{source_id}: 恢复抓取（{target}s/轮）")
            current = job.trigger.interval_seconds if hasattr(job.trigger, 'interval_seconds') else None
            if current and abs(current - target) > 5:
                self.scheduler.reschedule_job(job_id, trigger="interval", seconds=target)
                logger.debug(f"{source_id}: 间隔 {current}s → {target}s ({'盘中' if trading else '盘后'})")

    def _mark_pushed(self, push_name: str) -> None:
        """记录某类推送今天已成功执行（写 .catchup），避免开机补推重复推送。"""
        try:
            import json as _json3
            from pathlib import Path as _Path3
            catchup_f = _Path3(__file__).parent.parent.parent / "src/配置" / ".catchup"
            catchup_d = _json3.loads(catchup_f.read_text()) if catchup_f.exists() else {}
            if push_name not in catchup_d.get("pushed", []):
                catchup_d.setdefault("pushed", []).append(push_name)
                catchup_f.write_text(_json3.dumps(catchup_d))
        except Exception as e:
            logger.warning(f"标记推送状态失败: {push_name} {e}")

    def _load_watchlist(self) -> dict[str, str]:
        """加载自选股列表（缓存，只在文件变化时重新读取）。"""
        import os
        from pathlib import Path
        wl_path = Path(__file__).parent.parent.parent / "config" / "自选股列表" / "watchlist.yaml"
        if not wl_path.exists():
            return {}
        mtime = os.path.getmtime(str(wl_path))
        if mtime > self._watchlist_mtime:
            import yaml
            wl = yaml.safe_load(wl_path.read_text(encoding="utf-8"))
            self._watchlist = (wl or {}).get("watchlist", {})
            self._watchlist_mtime = mtime
        return self._watchlist

    # ══════════════════════════════════════════════════════════════
    # v2.9.32：_record_stock_picks 已删除（左总 2026-09-22 定案）
    # ──────────────────────────────────────────────────────────────
    # 原逻辑：「从消息标签里提取股票代码 → 直接 record_pick 记成一次推荐」
    # —— 这正是"消息直接点名个股就成立推荐"的制度本体，虽已无调用点（v2.7.54 后
    #    实时推送下线而成为死代码），仍属点名制度残留，故整段删除。
    # 推荐记录现在只由选股链路（板块传导 → AI 挑股）产生。
    # ══════════════════════════════════════════════════════════════

    async def _poll_source(self, scraper: BaseScraper, catchup: bool = False) -> None:
        source_id = scraper.source_id

        import time as _time
        # 🔴 v2.10.121：开机静默期内不跑常规轮询 —— 52 个源首次触发是"启动即跑"，
        #   同时冲上去会把事件循环打满，看板接口全部排队（左总实测打开要 2 分钟）。
        if not catchup and self._quiet_until and _time.time() < self._quiet_until:
            logger.debug(f"{source_id}: 开机静默期内，跳过本轮")
            return

        # v2.9.56：深翻页补全进行中 → 挂起常规轮询。避免两个任务同时用同一个 scraper
        #   对象（常规轮询会把 deep_until 也读走 → 每次都翻 60 页），也避免加剧
        #   SQLite 写锁竞争（v2.7.85 当年关掉深翻页的原因之一）。
        if self._backfilling and not catchup:
            logger.debug(f"{source_id}: 补全进行中，跳过本轮常规抓取")
            return

        # 熔断检查
        if source_id in self._circuit_broken:
            if _time.time() < self._circuit_broken[source_id]:
                return  # 还在熔断期，跳过
            del self._circuit_broken[source_id]
            self._failures[source_id] = 0

        started_at = datetime.now(timezone.utc)

        async with self._sessionmaker() as session:
            # 🔴 v2.10.139（2026-10-22 20:05）：**建日志失败绝不能丢消息**。
            #   v2.10.89 的注释写的是"跳过本次抓取的**日志记录**"，但代码是 `return`
            #   ⇒ 整个源本轮**一条都不抓**。实测 2026-10-22 全天 919 次这个警告
            #   （每小时几十个源：16 时 14 次、18 时 76 次、19 时 46 次），
            #   17 点整点入库 0 条；当天入库 2572 条 vs 前天 4854 条（少一半）。
            #   ⇒ 改成 log_entry=None 继续往下抓，只在 update 时判空跳过日志更新。
            log_entry = None
            try:
                log_entry = await repo.create_scraping_log(session, source_id, started_at)
            except Exception as _ce:
                try:
                    await session.rollback()
                except Exception:
                    pass
                logger.warning(f"[{source_id}] 建抓取日志失败（不记日志，**继续抓取**）: "
                               f"{type(_ce).__name__}: {_ce}")
            try:
                items = await scraper.run()
                new_count = 0
                dup_count = 0

                # ── 逐条处理（WAL+busy_timeout=120s 内置锁，不再用 asyncio.Lock）──
                for _idx, item in enumerate(items):
                    # v2.7.85：深翻页追补一次可能上千条，逐条富化是同步 CPU 密集
                    # （jieba 分词/名称匹配），必须定期让出事件循环，否则会阻塞
                    # APScheduler 的常规抓取任务（实测把 30s 抓取堵死报 max_instances）。
                    if _idx and _idx % 25 == 0:
                        await asyncio.sleep(0)
                    # 🔴 v2.10.145（2026-11-04 22:30 实盘事故，连续第 3 次）：
                    #   **入库比抓取慢得多** —— sina 24 小时 1680 条，抓只用 93 秒，
                    #   入库（逐条 jieba 分词 + 465 板块匹配 + 去重查库）要 4 分钟以上。
                    #   原来**全批只 commit 一次**，所以 `wait_for(360s)` 到点整批被取消
                    #   ⇒ 1680 条一条不剩（日志只剩"单源超时，跳过该源"）。
                    #   ⇒ 每 50 条提交一次：超时只丢最后一批，前面已入库的全保住；
                    #     顺带让看板能"陆续"看到消息，不再是憋几分钟后突然全出来。
                    if _idx and _idx % 50 == 0:
                        try:
                            await session.commit()
                        except Exception as _ce:
                            logger.warning(f"[{source_id}] 分批提交失败（跳过该批，继续）: "
                                           f"{type(_ce).__name__}")
                            try:
                                await session.rollback()
                            except Exception:
                                pass
                    # v2.9.57：`backfill_max_age`（秒）只由「历史回填脚本」设置；
                    #   常规抓取 / 开机追补该属性不存在 → 传 None → 行为完全不变。
                    item = normalize(item, allow_older=catchup,
                                     max_age=getattr(scraper, "backfill_max_age", None))
                    if item is None:
                        continue
                    item = enrich(item)
                    if item is None:
                        continue  # v2.7.30 平庸消息硬拦截（年报/回购/担保/收评等）

                    # ── 消息分级 ──
                    from src.分析.核心.news_tier import classify, should_push_wechat, tier_label as get_tier_label
                    tier = classify(item.title, item.content or "", item.tags, item.importance)

                    # ── 过滤2: 旧闻重发检测 ──
                    # v2.7.85：catchup（开机深翻页追补）跳过——72小时相似度逐条查库是
                    # 追补最慢的一环（上千条 × 每条一次库查询），而这些历史消息本就"旧"，
                    # 跨源重复交给 deduplicate 处理即可。仍需算 simhash 供 dedup 使用。
                    try:
                        from src.工具.hash import compute_simhash
                        from src.工具.text import tokenize_cached
                        stale_text = item.title + " " + (item.content[:300] if item.content else "")
                        item.simhash = str(compute_simhash(list(tokenize_cached(stale_text))))
                        if not catchup:
                            from src.采集.pipeline.dedup import is_stale_news
                            if await is_stale_news(session, item, hours=72):
                                print(f"  [旧] 旧闻→丢弃: {item.title[:60]}")
                                continue
                    except Exception:
                        pass  # 旧闻检测失败不影响正常流程

                    # ── 去重+存库 ──
                    news_id, is_new, confirmed_by = await deduplicate(session, item)
                    # 写入tier分级到数据库
                    if is_new:
                        from sqlalchemy import update as sql_update
                        from src.存储.models import NewsItem as _NewsItem
                        await session.execute(
                            sql_update(_NewsItem).where(_NewsItem.id == news_id).values(tier=tier)
                        )
                    tier_label_str = get_tier_label(tier)

                    if is_new:
                        new_count += 1
                        # 桌面打印
                        conf = ""
                        icon = "🔥" if item.importance >= 8 else "⚡" if item.importance >= 7 else "📌"
                        ago = ""
                        if item.published_at:
                            mins = int((datetime.now(timezone.utc) - item.published_at).total_seconds() / 60)
                            ago = f" {mins}分钟前" if mins < 60 else f" {mins//60}小时前" if mins < 1440 else ""
                        try:
                            print(f"\n{icon} [{item.source_id}]{conf}{ago} {item.title[:80]}")
                        except UnicodeEncodeError:
                            pass

                        # 打印级别标签（C级也不跳过，交给AI判断是否可执行）
                        # ── 盘后不推任何实时微信（定时扫描负责）──
                        if not is_trading_time():
                            self._pending_pushes.append(item)
                            continue

                        # 盘中实时推送已全部禁用（v3.0 仅保留早盘推荐）
                        # 普通消息：B级收藏批量推送（仅CMD桌面战报）
                        from src.工具.source_ids import NEWS_SOURCE_IDS as _NEWS_SRC
                        if (tier == "B" or item.importance >= 6
                                or item.source_id in _NEWS_SRC):
                            self._pending_pushes.append(item)
                    else:
                        dup_count += 1

                # ── 提交写入（WAL模式+120s busy_timeout防锁）──
                try:
                    await session.commit()
                except Exception as _commit_e:
                    if "database is locked" in str(_commit_e).lower():
                        logger.warning(f"[{source_id}] 数据库忙，等待2秒后重试...")
                        import asyncio as _asyncio
                        await _asyncio.sleep(2)
                        await session.commit()
                    else:
                        raise

                try:
                    if log_entry is not None:      # v2.10.139：日志没建起来就只跳过日志更新
                        await repo.update_scraping_log(
                            session, log_entry.id,
                            items_fetched=len(items), items_new=new_count,
                            items_duplicate=dup_count, status="success",
                        )
                    await session.commit()
                except Exception as _log_e:
                    # 🔴 v2.10.89（2026-10-19 21:38 全线停更事故）：
                    #   原来遇锁只打日志、**不回滚** ⇒ Session 停在 "transaction has been rolled back"
                    #   状态，之后同一 session 上的「看板刷新 / 后续写库」全部失败，
                    #   导致采集明明在跑、看板却一整天不更新（今天 629 次 database is locked）。
                    #   ⇒ 这里必须 rollback 让 Session 恢复可用；日志写失败本身不影响抓取结果。
                    try:
                        await session.rollback()
                    except Exception:
                        pass
                    if "database is locked" in str(_log_e).lower():
                        logger.warning(f"[{source_id}] 日志写入遇锁，已回滚跳过（不阻塞主流程）")
                    else:
                        logger.warning(f"[{source_id}] 日志写入失败（已回滚，忽略）: {type(_log_e).__name__}: {_log_e}")

                # 刷新 CMD 看板（按SABC分级排序）
                if new_count > 0:
                    try:
                        from src.展示.pushers.console_display import dashboard
                        from src.存储.models import NewsItem as NewsItemModel
                        # 🔴 v2.10.58（左总"把 SABC 全部清掉"）：不再按档位排序，改**纯时间倒序**
                        from sqlalchemy import select, desc
                        total = await repo.count_news(session)
                        stmt = (select(NewsItemModel)
                                .order_by(desc(NewsItemModel.published_at))
                                .limit(15))
                        result = await session.execute(stmt)
                        latest = result.scalars().all()
                        if not latest:
                            latest = await repo.list_news(session, limit=15)
                        by_source = {}
                        from src.工具.source_ids import NEWS_SOURCE_IDS as _NEWS_SRC2
                        for sid in _NEWS_SRC2:
                            c = await repo.count_news(session, source_id=sid)
                            if c > 0:
                                by_source[sid] = c
                        dashboard({"total": total, "by_source": by_source}, latest,
                                  f"{scraper.source_name} 新增 {new_count} 条")
                    except Exception as e:
                        logger.error(f"看板刷新失败: {e}")

            except Exception as e:
                logger.error(f"[{source_id}] 抓取失败: {e}", exc_info=True)
                # 熔断计数
                self._failures[source_id] = self._failures.get(source_id, 0) + 1
                if self._failures[source_id] >= 3:
                    import time as _time
                    self._circuit_broken[source_id] = _time.time() + 600  # 10分钟熔断
                    logger.warning(f"[{source_id}] 连续失败3次，熔断10分钟")
                # 🔴 v2.10.89：失败分支写日志同样可能遇锁 —— 必须包住并回滚，
                #   否则异常抛出后 Session 失效，会连带后面所有任务（同 21:38 事故）。
                try:
                    if log_entry is not None:      # v2.10.139：同上，日志没建起来就跳过
                        await repo.update_scraping_log(
                            session, log_entry.id,
                            error_message=str(e)[:500], status="error",
                        )
                        await session.commit()
                except Exception as _log_e2:
                    try:
                        await session.rollback()
                    except Exception:
                        pass
                    logger.warning(f"[{source_id}] 失败日志写入也失败（已回滚）: {type(_log_e2).__name__}")

    async def _flush_to_desktop(self) -> None:
        """每2分钟刷新桌面看板，不推微信。"""
        while True:
            await asyncio.sleep(120)
            if not self._pending_pushes:
                continue
            items = self._pending_pushes[:]
            self._pending_pushes.clear()

            # 只刷CMD看板，不推微信
            try:
                from src.工具.hash import compute_simhash, is_similar
                from src.工具.text import tokenize_cached

                # 去重合并：SimHash分组，同主题只保留最重要的
                groups = []
                used = set()
                for i, item in enumerate(items):
                    if i in used:
                        continue
                    group = [item]
                    fp1 = compute_simhash(list(tokenize_cached(item.title[:100])))
                    for j, other in enumerate(items):
                        if j <= i or j in used:
                            continue
                        fp2 = compute_simhash(list(tokenize_cached(other.title[:100])))
                        if is_similar(fp1, fp2, threshold=8):  # 宽松阈值，同主题合并
                            group.append(other)
                            used.add(j)
                    used.add(i)
                    groups.append(group)

                # 每组取最重要的那条做代表
                merged_items = []
                for g in groups:
                    g.sort(key=lambda x: x.importance, reverse=True)
                    best = g[0]
                    if len(g) > 1:
                        best.content = f"{best.content or best.title}（共{len(g)}条相关消息）"
                    merged_items.append(best)

                # 情绪统计
                pos = sum(1 for i in merged_items if any(w in (i.title or "") for w in
                    ["利好","涨停","增持","回购","突破","中标","签约","订单"]))
                neg = sum(1 for i in merged_items if any(w in (i.title or "") for w in
                    ["利空","跌停","暴跌","减持","处罚","立案","亏损","暴雷"]))
                mood = "偏多 📈" if pos > neg * 1.5 else ("偏空 📉" if neg > pos * 1.5 else "中性 ➡️")

                # 板块热度
                from collections import Counter
                sc = Counter()
                for item in merged_items:
                    for tag in item.tags:
                        if tag.startswith("sector:"):
                            sc[tag[7:]] += 1
                hot_sectors = " | ".join(f"{s}({c})" for s, c in sc.most_common(3))

                # 组建战报
                body = f"## 情绪: {mood}（利多{pos}/利空{neg}）"
                if hot_sectors:
                    body += f"\n## 板块: {hot_sectors}"
                # v2.9.32：删除「## 个股: xxx」段（原按 stock: 标签统计被点名最多的个股列出）
                # 左总 2026-09-22 定案：完全取消消息直接对股票的点名制度 —— 战报只留情绪与板块。
                body += f"\n\n> 原{len(items)}条合并为{len(merged_items)}条\n\n---\n"

                # 重要消息
                important = [i for i in merged_items if i.importance >= 7]
                normal = [i for i in merged_items if i.importance < 7]

                if important:
                    body += "## 🔥 重要消息\n\n"
                    for item in important[:5]:
                        icon = "🔴" if item.importance >= 8 else "⚡"
                        body += f"{icon} **[{item.source_id}] {item.title[:60]}**\n"
                        if item.content and item.content != item.title:
                            body += f"> {item.content[:150]}\n"
                        body += "\n"

                if normal:
                    body += "## 📌 其他消息\n\n"
                    for item in normal[:8]:
                        body += f"· [{item.source_id}] {item.title[:70]}\n"

                if len(items) > 13:
                    body += f"\n...共{len(items)}条\n"

                body += "\n---\n⚡ 桌面看板"

                print(f"\n📰 战报({len(items)}条) {mood}")
            except Exception as e:
                logger.error(f"桌面刷新失败: {e}")

    async def _push_evidence_report(self, item, news_id: str, confirmed_by: str = None, signal_quality: dict = None, tier_label_str: str = "", tier: str = "B") -> None:
        """推送完整证据链：原文 + AI穿透解读 + 操作建议 + 信号质量。"""
        try:
            from src.分析.核心.llm_client import llm_client
            from src.配置.settings import settings

            # 分类 + 板块
            cat = ""
            sectors = []
            for tag in item.tags:
                if tag.startswith("cat:"):
                    cat_map = {"政策": "🏛️政策", "外盘": "🌍外盘", "行业": "🏭行业", "公司": "🏢公司"}
                    cat = cat_map.get(tag[4:], tag[4:])
                if tag.startswith("sector:"):
                    sectors.append(tag[7:])
            sector_str = ", ".join(sectors[:5]) if sectors else "未识别"

            # AI详细解读：股票+止盈止损+操作+总结
            ai_block = ""
            stock_tag = ""  # 提前初始化，防止AI未调用时引用报错
            result = {}  # 初始化，防止AI未调用时引用报错
            if settings.LLM_API_KEY:
                try:
                    from src.分析.核心.personalized import get_personalized_prefix
                    persona = get_personalized_prefix()
                    result = await llm_client.chat_json(
                        system_prompt=(
                            f"{persona}\n"
                            "你是一个擅长从消息中推断受益股票的A股分析师。\n"
                            "你会收到一个初步的SABC分级，但这是关键词匹配的结果，仅供参考。你必须独立判断这条消息的真实价值。\n"
                            "一个被标为C级的回购消息，如果规模大且注销，可能比被标为A级的模糊利好更重要。\n\n"
                            "⚠️ 第一关：时间判断。这条消息是「首次披露」还是「旧闻重发/正式公告」？\n"
                            "- 如果消息说「正式公告」「董事会决议」「股东大会通过」→ 利好已落地，前面已有预期 → 不推荐\n"
                            "- 如果消息说「首次」「突破」「突发」「刚刚」→ 利好刚发酵 → 可以分析\n"
                            "- 并购/重组/增发类公告消息 → 99%是落地而非发酵 → 不推荐\n\n"
                            "采用「单点穿透六问」分析，就这一条消息追问到底：\n"
                            "1. 改变了什么？→ 成本/收入/格局的具体变化\n"
                            "2. 变化幅度多大？→ 边际改善还是结构变革？\n"
                            "3. 谁直接受益？→ 必须说出具体公司+传导链，不能「行业好推龙头」\n"
                            "4. 落地周期？→ 明天兑现还是三年规划？中间有哪些验证节点？\n"
                            "5. 市场定价了多少？→ 前3天涨过没有？涨了多少？\n"
                            "6. 逻辑有没有漏洞？→ 反着推一遍，前提站得住吗？\n\n"
                            "回复JSON：{\n"
                            "  \"六问穿透\":[{\"问\":\"1.改变了什么\",\"答\":\"一句话\"},...],\n"
                            "  \"穿透结论\":\"通过/不通过\",\n"
                            "  \"推断链\":\"从消息到股票的逻辑推导\",\n"
                            "  \"关联股票\":\"代码+名称。推断不出则留空。禁止看到行业就推龙头。\",\n"
                            "  \"影响分析\":\"对板块和个股的影响\",\n"
                            "  \"操作方向\":\"偏多/偏空/中性\",\n"
                            "  \"仓位\":\"1-2成(10-20%)\",\n"
                            "  \"买入策略\":\"尾盘14:30-15:00确认强势后轻仓\",\n"
                            "  \"止损位\":\"跌破3%或开盘价\",\n"
                            "  \"止盈位\":\"涨8-10%\",\n"
                            "  \"持有天数\":\"1-3天\",\n"
                            "  \"总结\":\"30字\"\n"
                            "}"
                        ),
                        user_prompt=(
                            f"消息：{item.title}\n"
                            f"内容：{(item.content or '')[:600]}\n"
                            f"初步分级：{tier_label_str}（仅供参考，你必须独立判断）\n"
                            f"板块：{sector_str}\n"
                            f"分类：{cat}\n"
                            f"来源：{item.source_id}\n"
                            f"验证范式：单点穿透——该消息自身的逻辑是否成立，能否穿透六个追问？\n"
                        ),
                        max_tokens=800,
                    )
                    stocks = (result.get('关联股票','') or '').strip()
                    impact = result.get('影响分析','')
                    direction = result.get('操作方向','中性')
                    position = result.get('仓位','1-2成')
                    buy = result.get('买入策略','')
                    stop = result.get('止损位','跌破3%或开盘价')
                    profit = result.get('止盈位','涨8-10%')
                    hold = result.get('持有天数','1-3天')
                    summary = result.get('总结','')
                    chain = result.get('推断链', '')

                    # 无明确受益股 → 不推送
                    if not stocks:
                        logger.info(f"AI判定无明确受益个股，跳过推送: {item.title[:60]}")
                        return

                    # ── 提取股票代码，加入推送标题 ──
                    import re
                    stock_codes_in_msg = list(set(re.findall(r'\b(6\d{5}|0\d{5}|3\d{5})\b', str(stocks))))
                    # 标题中标注关联股票
                    stock_tag = f" → {'/'.join(stock_codes_in_msg[:3])}" if stock_codes_in_msg else ""

                    # ── P7 信号质量四刀过滤 ──
                    sq_result = None
                    try:
                        from src.分析.质控.signal_quality import check_signal_quality
                        sq_result = await check_signal_quality(
                            item.title, item.content or "", item.tags,
                            published_at=item.published_at,
                            stock_codes=stock_codes_in_msg,
                            tier=tier,
                        )
                        if not sq_result["passed"]:
                            logger.info(f"P7拦截不推微信: {item.title[:60]} — {sq_result['summary']}")
                            return
                    except Exception as _p7e:
                        logger.warning(f"P7检查异常放行: {_p7e}")

                    ai_block = (
                        f"🎯 关联: {stocks}\n" +
                        (f"🔗 推断: {chain}\n" if chain else "") +
                        f"\n📈 影响: {impact}\n\n"
                        f"💰 操作方案\n"
                        f"   方向: {direction}\n"
                        f"   仓位: {position}\n"
                        f"   买入: {buy}\n"
                        f"   持有: {hold}\n"
                        f"   止损: {stop}\n"
                        f"   止盈: {profit}\n\n"
                        f"💡 {summary}"
                    )
                except Exception:
                    ai_block = f"📈 方向: 待AI确认\n💡 关注板块: {sector_str}"

            # 组装报告
            body = f"**{item.title[:60]}**\n\n"
            if item.content and item.content != item.title:
                body += f"> {item.content[:200]}\n\n"

            # 六问穿透结果
            liu_wen = result.get("六问穿透", []) if isinstance(result, dict) else []
            if liu_wen:
                body += f"📊 单点穿透验证\n"
                body += "### 🔍 穿透六问\n"
                for qa in liu_wen:
                    body += f"**{qa.get('问','')}**: {qa.get('答','')}\n"
                body += f"\n**穿透结论**: {'✅ 通过' if result.get('穿透结论') == '通过' else '⚠️ ' + str(result.get('穿透结论','待定'))}\n\n"

            body += f"🏷️ 分类: {cat} | 板块: {sector_str}\n\n"
            if ai_block:
                body += f"{ai_block}\n"
            # P7: 信号质量四刀过滤结果
            if sq_result:
                try:
                    from src.分析.质控.signal_quality import format_quality_summary
                    sq_text = format_quality_summary(sq_result)
                    if sq_text:
                        body += f"\n{sq_text}\n"
                except Exception:
                    pass
            # 消息力度评估（单点穿透，不依赖source_count）
            try:
                from src.分析.质控.news_strength import evaluate_strength, format_strength_report
                strength_result = evaluate_strength(
                    item.title, item.content or "", item.tags,
                    tier=tier,
                    importance=item.importance,
                )
                strength_text = format_strength_report(strength_result)
                if strength_text:
                    body += f"\n{strength_text}\n"
            except Exception:
                pass
            body += "---\n⚡ 依据: 单点穿透 + AI分析"

            import sys; sys.path.insert(0, r"C:\Users\44924\Desktop\hello\微信推送")
            from 推送控制器 import push_evidence_report
            await push_evidence_report(item.title[:35], stock_tag, body)
        except Exception as e:
            logger.error(f"Evidence push failed: {e}")

    def stop(self) -> None:
        if self._flush_task:
            self._flush_task.cancel()
        self.scheduler.shutdown(wait=True)
        logger.info("调度器已停止")
