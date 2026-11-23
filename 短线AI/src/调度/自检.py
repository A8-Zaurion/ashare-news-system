# -*- coding: utf-8 -*-
"""自检巡检 —— 发现问题立刻推微信（左总 2026-09-22 要求："检测出问题马上推送"）。

【设计原则】
1. **纯观测**：只读 DB / 落盘文件 / 实时行情，不做任何主观判断，不改任何业务数据。
2. **绝不干扰主流程**：全部包 try/except，出错只记日志。
3. **只在有问题时推**：正常的日子一条都不发；同类问题**每天最多推 1 次**（防刷屏）。

【检查项】对应 2026-09-22 踩过的坑，每条都能"用数据判死"：
  ① 消息源断流    —— 最近 90 分钟入库 0 条（cls+sina 都哑了）
  ② 初筛质量塌陷  —— 窗口消息 ≥300 条但初筛挑出 < 40 条（配额/截断类问题复发）
  ③ 出口市值越界  —— 当天选出的票里出现流通市值不在 20-100 亿的（市值过滤失效复发）
  ④ 选股空产出    —— 交易日 9:30 后当天 0 票（受益链断/链路异常）

【v2.10.8 新增 6 项（2026-10-07 左总："适配一下新系统，找出有问题的地方，有问题就推送"）】
  ⚠️ **全部零 token**：只读本地文件时间戳 / 存在性 + 本地 HTTP 探活（127.0.0.1），不调任何 AI。
  ⑤ 模拟盘未结算  —— 交易日 15:30 后 `模拟盘/账户状态.json` 的「最后运行」不是今天
 ⑥ 看板入口异常  —— 桌面 `总看板.vbs`（须含 `/all`）/ `总看板-自启动.vbs` 缺失或指向被改错
 ⑦ 看板链路未落盘 —— 当天有选股快照，但 `.board_links.json` 缺失/不是当天（看板会**静默降级**）
 ⑧ 看板页面打不开 —— `/`、`/news-board`、`/sim`、`/all` 有非 200（服务活着但页面渲染坏）
 ⑨ 日志停止写入  —— `日志/system.log` 超 60 分钟没更新（**自检自己每 20 分钟必写一条**，可当心跳）
 ⑩ 磁盘空间不足  —— C 盘剩余 < 30GB（打满会导致消息库/账户/日志全部写不进去）

  （原「服务健康」检查项已于 **2026-09-23 删除**，函数 check_service_alive 一并移除。
   根因：async 函数里用同步 urlopen 请求**自己进程**的 /health → 阻塞事件循环 →
   自己发的请求没人处理 → 必然超时 → 每 20 分钟误报一次"服务不可用"
   （2026-09-22 20:42 起即如此，2026-09-23 08:47 首次推到微信）。
   自检能执行本身就证明服务进程活着；真挂了自检 job 也执行不了、推不出告警 →
   该检查项只有误报、零正面价值。服务存活靠看板/人工（看板打不开即知）。
   ⚠️ 新增的 ⑧「看板页面打不开」**不是**它的复活：⑧ 用 `asyncio.to_thread` 把请求
   丢到线程里（**不阻塞事件循环**），且只判"页面渲染是否正常"，不判"进程死活"。）

"""
import json
import sqlite3
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from src.工具.logging_config import get_logger
from src.工具.trading_day import is_trading_day  # v2.9.48 休息日不巡检（修复中秋推「选股快照缺失」）
from src.工具.shared import is_trading_time     # v2.9.55 盘中不抓消息 → 断流检查须跳过交易时段

logger = get_logger(__name__)

# ══════════════════════════════════════════════════════════════════════
# v2.10.73（2026-10-18 左总："自检告警/接口探活/拦截AI告警 这三个取消"）
#   自检**照跑**（巡检 + 自愈 + 写日志都保留），只是**不再推微信**。
#   原因：这几类"异常才推"常年刷屏（探活几乎天天一条、拦截一天两三条），
#        把真正要看的 9:15 选股 / 15:05 复盘 淹掉了。
#   回滚：改回 True。
# ══════════════════════════════════════════════════════════════════════
PUSH_SELFCHECK_ALERT = False

BEIJING = timezone(timedelta(hours=8))
_ROOT = Path(__file__).resolve().parent.parent.parent
_DB = _ROOT / "src" / "存储" / "ashare_news.db"
_FILTERED = _ROOT / "src" / "配置" / ".filtered_news.json"
_SNAPSHOT = _ROOT / "src" / "配置" / ".morning_snapshot.json"
_STATE = _ROOT / "日志" / ".selfcheck_state.json"   # 记录"今天推过哪些告警"

# 市值区间（与选股出口一致）
CAP_MIN, CAP_MAX = 20.0, 100.0
# 阈值
SOURCE_SILENT_MINUTES = 90
FILTER_MIN_WINDOW = 300      # 窗口消息 ≥ 这个数才检查初筛挑出量
FILTER_MIN_PICKS = 40        # 挑出少于这个数 → 告警

# ── v2.10.8 新增检查项用的路径与阈值 ──────────────────────────────────
_SIM_STATE = _ROOT / "模拟盘" / "账户状态.json"
_HELLO = _ROOT.parent                                   # hello/ 根目录
_LINKS = _ROOT / "src" / "配置" / ".board_links.json"
_LOG_FILE = _ROOT / "日志" / "system.log"
# 启动脚本：文件 → 内容里必须出现的字符串（防"文件在但指向被改错"）
_LAUNCHERS = [
    (_HELLO / "总看板.vbs", "/all"),
    # 🔴 v2.10.125（2026-10-21 左总"自启动有关的都删了"）：`总看板-自启动.vbs` **已删除**，
    #   对应任务计划（短线看板自启动 8:55 / 短线AI探活 10 分钟）也已 Unregister。
    #   这里**必须同步删掉这一项**，否则自检每天报「看板入口异常：缺文件 总看板-自启动.vbs」
    #   ——文件确实没了，但那是按要求删的，不是故障。
    #   要恢复：备份在 `短线AI/备份/`（任务_*.xml + 总看板-自启动.vbs.bak）。
]
_BOARD_ROUTES = ("/", "/news-board", "/sim", "/all")
LOG_STALE_MINUTES = 60        # system.log 超过这么久没更新 → 告警（自检自身每 20 分钟写一条）
DISK_MIN_FREE_GB = 30.0       # C 盘剩余低于这个数 → 告警
# 异步检查项（其余为同步）—— 只有这两个需要 await
_ASYNC_CHECKS = {"cap", "board_routes"}

# ── v2.10.31 新增：复盘/胜率更新检测 + 日志报错扫描 + 自愈（2026-10-11 左总）─────
#   左总："检测复盘和胜率更新……有错的、API 被封的能及时检测到，并且能给我改正。"
#   只做"必要"的：复盘/胜率未更新（真出过 —— 9-23 那笔漏写）、日志出现新 Traceback。
_WINRATE_XLSX = _HELLO / "胜率统计-AI" / "胜率统计.xlsx"
_WINRATE_SCRIPT = _HELLO / "胜率统计-AI" / "胜率更新.py"
STATS_DEADLINE = (15, 35)      # 15:05 任务 → 15:35 后仍未刷新 = 异常
LOG_TAIL_BYTES = 200_000       # 只扫 system.log 尾部这么多字节（不整文件读）
LOG_ERROR_MAX = 5              # 一次最多报几条报错



def _now() -> datetime:
    return datetime.now(BEIJING)


def _in_active_window() -> bool:
    """只在白天的【交易日】巡检 —— 夜里/周末/法定节假日不巡检（左总要求"别骚扰"）。

    v2.9.48：原来只判 weekday()<5（周末），**漏了法定节假日** → 2026-09-25 中秋节
    （周五）被当成交易日 → 发现快照还是 9/24 的 → **每 20 分钟推一次「选股快照缺失」告警**。
    """
    now = _now()
    return is_trading_day(now) and 8 <= now.hour < 22


def _today() -> str:
    return _now().date().isoformat()


def _load_state() -> dict:
    try:
        if _STATE.exists():
            d = json.loads(_STATE.read_text(encoding="utf-8"))
            if d.get("date") == _today():
                return d
    except Exception:
        pass
    return {"date": _today(), "pushed": []}


def _save_state(st: dict) -> None:
    try:
        _STATE.parent.mkdir(parents=True, exist_ok=True)
        _STATE.write_text(json.dumps(st, ensure_ascii=False), encoding="utf-8")
    except Exception as e:
        logger.warning(f"自检状态写入失败: {e}")


# ══════════════════════════════════════════════════════════════════
# 各检查项（返回 (是否异常, 标题, 详情)）
# ══════════════════════════════════════════════════════════════════

def check_source_alive() -> tuple[bool, str, str]:
    """① 消息源：最近 N 分钟一条都没入库

    ⚠️ v2.9.55：**交易时段跳过** —— 盘中已改为「不抓取」（左总"盘中不收集消息"），
       "无新消息"是预期行为，不该报警（否则每个交易日盘中都会误报）。
    """
    if is_trading_time():
        return False, "", ""
    try:
        c = sqlite3.connect(f"file:{_DB}?mode=ro", uri=True)
        after = (_now() - timedelta(minutes=SOURCE_SILENT_MINUTES)).strftime("%Y-%m-%d %H:%M")
        n = c.execute(
            "select count(*) from news_items where published_at >= ?", (after,)).fetchone()[0]
        c.close()
        if n == 0:
            return True, "消息源断流", (
                f"最近 {SOURCE_SILENT_MINUTES} 分钟**所有消息源一条都没入库**。\n"
                f"排查：① 抓取器是否异常（`日志/system.log` 搜 '抓取完成'）② 服务是否在跑（8000 端口）。")
        return False, "", ""
    except Exception as e:
        return False, "", f"（检查异常，忽略：{e}）"


def check_filter_quality() -> tuple[bool, str, str]:
    """② 初筛：窗口消息多但只挑出很少 → 配额/截断问题复发"""
    try:
        if not _FILTERED.exists():
            return False, "", ""
        d = json.loads(_FILTERED.read_text(encoding="utf-8-sig"))
        if d.get("date") != _today():
            return False, "", ""
        picks = len(d.get("ids") or [])
        # 算窗口消息量（上一交易日 15:00 起）
        c = sqlite3.connect(f"file:{_DB}?mode=ro", uri=True)
        after = (_now() - timedelta(hours=20)).strftime("%Y-%m-%d %H:%M")
        from src.工具.source_ids import NEWS_SOURCE_IDS_SQL
        win = c.execute(
            "select count(*) from news_items where published_at >= ? "
            f"and source_id in ({NEWS_SOURCE_IDS_SQL})",
            (after,)).fetchone()[0]
        c.close()
        if win >= FILTER_MIN_WINDOW and picks < FILTER_MIN_PICKS:
            return True, "初筛挑出量异常偏少", (
                f"窗口消息 **{win} 条**，初筛只挑出 **{picks} 条**（阈值 {FILTER_MIN_PICKS}）。\n"
                f"排查：① AI 输出是否被 max_tokens 截断（`日志/system.log` 搜'不是有效 JSON'）"
                f" ② 是否退回分批限额老逻辑。")
        return False, "", ""
    except Exception as e:
        return False, "", f"（检查异常，忽略：{e}）"


def _snapshot_picks() -> list[dict]:
    try:
        if not _SNAPSHOT.exists():
            return []
        d = json.loads(_SNAPSHOT.read_text(encoding="utf-8-sig"))
        if d.get("date") != _today():
            return []
        return [p for p in (d.get("picks") or []) if p.get("code")]
    except Exception:
        return []


async def check_cap_range() -> tuple[bool, str, str]:
    """③ 出口市值越界 —— 市值过滤失效会立刻在这里暴露"""
    try:
        picks = _snapshot_picks()
        if not picks:
            return False, "", ""
        from src.工具.price_check import check_prices
        codes = [p["code"] for p in picks]
        prices = await check_prices(codes) or {}
        out = []
        for p in picks:
            cap = float((prices.get(p["code"]) or {}).get("circulating_market_cap") or 0)
            if cap > 0 and not (CAP_MIN <= cap <= CAP_MAX):
                out.append(f"  · {p.get('name') or ''}({p['code']}) 流通 **{cap:.0f} 亿**")
        if out:
            return True, "出口市值越界（过滤可能又失效）", (
                f"今天选出的票里有 {len(out)} 只不在 {CAP_MIN:.0f}-{CAP_MAX:.0f} 亿区间：\n"
                + "\n".join(out) +
                "\n排查：`stock_picker` 的补 cap 是否生效、`_ai_pick_sector_stocks` 市值筛选是否生效、"
                "`选股策略.yaml` 的兜底只数是否为 0。")
        return False, "", ""
    except Exception as e:
        return False, "", f"（检查异常，忽略：{e}）"


def check_empty_output() -> tuple[bool, str, str]:
    """④ 交易日 9:30 后当天 0 票。

    v2.10.75（2026-10-18 左总"选股不等 9 点，人工入选分析的同时出票"）：
      **只在「定时全量扫描开启」时判**。定时扫描停用后，"当天没出票"取决于
      左总有没有在看板点「入选 + 🔗 分析」，属正常状态，不该报异常。
      恢复定时扫描（orchestrator.MORNING_SCAN_ENABLED = True）后本项自动恢复。
    """
    try:
        try:
            from src.调度.orchestrator import MORNING_SCAN_ENABLED
        except Exception:
            MORNING_SCAN_ENABLED = True
        if not MORNING_SCAN_ENABLED:
            return False, "", ""
        now = _now()
        # v2.9.48：原来只判 weekday()>=5 → 漏了法定节假日（中秋 9/25 被当交易日 → 误报快照缺失）
        if not is_trading_day(now) or now.hour < 9 or (now.hour == 9 and now.minute < 30):
            return False, "", ""
        if not _SNAPSHOT.exists():
            return True, "今天没有选股结果", (
                "交易日已过 9:30，但**没有生成选股快照**（`.morning_snapshot.json` 缺失或不是今天的）。\n"
                "排查：早盘扫描是否执行、推送是否发出（`日志/system.log` 搜 'AI初筛'/'受益链'）。")
        d = json.loads(_SNAPSHOT.read_text(encoding="utf-8-sig"))
        if d.get("date") != _today():
            return True, "今天的选股快照缺失", (
                f"快照日期是 {d.get('date')}，不是今天 {_today()}。\n"
                "排查：早盘扫描是否执行。")
        if not (d.get("picks") or []):
            return True, "今天 0 票（空产出）", (
                "今天是交易日但**一只票都没选出来**。\n"
                "常见原因：① 受益链断了（板块数=0）② 市值过滤把候选全砍了（兜底已关）。\n"
                "排查：`日志/system.log` 搜 '板块严选'/'市值过滤'/'AI全淘汰'。")
        return False, "", ""
    except Exception as e:
        return False, "", f"（检查异常，忽略：{e}）"


# ══════════════════════════════════════════════════════════════════
# v2.10.8 新增 6 项（2026-10-07 左总："适配一下新系统，找出有问题的地方"）
#   全部零 token —— 只读本地文件 + 本地 HTTP 探活，不调任何 AI。
# ══════════════════════════════════════════════════════════════════

def check_sim_settled() -> tuple[bool, str, str]:
    """⑤ 交易日 15:30 后模拟盘没结算（`账户状态.json` 的「最后运行」不是今天）。

    口径依据（已核实 `模拟盘/每日运行.py:150`）：**无条件**写 `最后运行` 并落盘，
    无持仓日也会走 mark_to_market + 净值记录 ⇒「不是今天」= 真的没跑 / 落盘失败。
    """
    try:
        now = _now()
        if not is_trading_day(now) or (now.hour, now.minute) < (15, 30):
            return False, "", ""
        if not _SIM_STATE.exists():
            return True, "模拟盘账户文件缺失", (
                f"`{_SIM_STATE}` 不存在。\n排查：模拟盘目录是否被移动/删除。")
        d = json.loads(_SIM_STATE.read_text(encoding="utf-8-sig"))
        last = str(d.get("最后运行") or "")
        if not last.startswith(_today()):
            return True, "模拟盘今天没有结算", (
                f"交易日已过 15:30，但模拟盘「最后运行」是 **{last or '（空）'}**，不是今天 {_today()}。\n"
                f"持仓 {len(d.get('持仓') or [])} 只｜总资产 {d.get('总额')}\n"
                "排查：① 15:20 结算 job 是否执行（`日志/system.log` 搜 '结算'）"
                " ② 账户状态落盘是否失败（文件被占用 / Errno 13）。")
        return False, "", ""
    except Exception as e:
        return False, "", f"（检查异常，忽略：{e}）"


def check_launchers() -> tuple[bool, str, str]:
    """⑥ 看板启动脚本缺失 / 指向被改错（v2.10.7 三合一后桌面只留 `总看板.vbs`）。"""
    try:
        bad = []
        for p, need in _LAUNCHERS:
            if not p.exists():
                bad.append(f"  · **缺文件** `{p.name}`（{p.parent}）")
                continue
            try:
                raw = p.read_bytes().decode("gbk", "ignore")
            except Exception as e:
                bad.append(f"  · `{p.name}` 读不出（{type(e).__name__}）")
                continue
            if need not in raw:
                bad.append(f"  · `{p.name}` 里找不到 `{need}`（入口指向可能被改错）")
        if bad:
            return True, "看板启动脚本异常", (
                "看板入口有问题（双击可能打不开 / 打开的页面不对）：\n" + "\n".join(bad) +
                "\n正常应只有：桌面 `总看板.vbs`（→ `/all` 三合一）。"
                "自启动 vbs 已于 2026-10-21 按要求删除，不再检查。")
        return False, "", ""
    except Exception as e:
        return False, "", f"（检查异常，忽略：{e}）"


def check_board_links() -> tuple[bool, str, str]:
    """⑦ 看板链路没落盘 —— 当天有选股快照，但 `.board_links.json` 缺失/不是当天。

    后果：看板首页会**静默降级**成「快照兜底」（三列链路不完整），界面上看不出是坏的。
    """
    try:
        picks = _snapshot_picks()
        if not picks:
            return False, "", ""            # 今天本来就没选股 → 不判（避免假期误报）
        if not _LINKS.exists():
            return True, "看板链路未落盘", (
                f"今天已选出 {len(picks)} 只票，但 `src/配置/.board_links.json` **不存在** →\n"
                "看板首页会降级成「快照兜底」（消息/板块/个股三列链路不完整）。\n"
                "排查：选股末尾 `_dump_board_links()` 是否执行（`日志/system.log` 搜 '落盘'）。")
        d = json.loads(_LINKS.read_text(encoding="utf-8-sig"))
        if d.get("date") != _today():
            return True, "看板链路落盘不是今天", (
                f"`src/配置/.board_links.json` 日期是 **{d.get('date')}**，不是今天 {_today()}，"
                "但今天已有选股快照 → 落盘没跟上（或写入失败）。\n"
                "看板显示的是旧数据。排查：同上，看 `_dump_board_links` 与落盘异常日志。")
        return False, "", ""
    except Exception as e:
        return False, "", f"（检查异常，忽略：{e}）"


async def check_board_routes() -> tuple[bool, str, str]:
    """⑧ 看板页面打不开 —— 服务进程活着，但某个页面渲染不出（改了模板就可能 500）。

    ⚠️ 必须用 `asyncio.to_thread`：历史教训（check_service_alive，2026-09-23 删）——
       async 里用**同步** urlopen 请求自己进程 → 阻塞事件循环 → 必然超时 → 每轮误报。
    ⚠️ 本项**只**抓"路由级渲染异常"，抓不到"进程死了"（进程死 → 自检也停 → 推不出来）。
    """
    import asyncio
    import urllib.request

    def _probe() -> list[str]:
        out = []
        for u in _BOARD_ROUTES:
            try:
                code = urllib.request.urlopen(f"http://127.0.0.1:8000{u}", timeout=25).status
                if code != 200:
                    out.append(f"  · `{u}` → HTTP {code}")
            except Exception as e:
                out.append(f"  · `{u}` → {type(e).__name__}")
        return out

    try:
        bad = await asyncio.to_thread(_probe)
        if bad:
            return True, "看板页面打不开", (
                "以下页面请求失败（服务进程还在，是页面本身渲染坏了）：\n" + "\n".join(bad) +
                "\n排查：`日志/system.log` 搜该路由名；多为模板/数据格式改动引入的渲染异常。")
        return False, "", ""
    except Exception as e:
        return False, "", f"（检查异常，忽略：{e}）"


def check_log_stale() -> tuple[bool, str, str]:
    """⑨ 日志停止写入 —— `日志/system.log` 超 60 分钟没更新。

    判死依据（已核实）：**自检自己每 20 分钟必写一条日志**（`run_selfcheck` 无论是否
    在巡检时段、是否发现问题，开头都会 `logger.info(...)`）⇒ 只要服务活着，
    system.log 至少每 20 分钟动一次；超 60 分钟没动 = **日志写不进去了**
    （文件被占用 / 轮转异常 / 磁盘满）。
    ⚠️ 告警推送走网络（pushplus），**不受日志坏掉影响** → 这类告警发得出去。
    """
    try:
        if not _LOG_FILE.exists():
            return True, "日志文件不存在", (
                f"`{_LOG_FILE}` 不存在。\n排查：日志目录是否被删/被移动。")
        gap = (time.time() - _LOG_FILE.stat().st_mtime) / 60
        if gap > LOG_STALE_MINUTES:
            return True, "日志已停止写入", (
                f"`日志/system.log` 已 **{gap:.0f} 分钟**没更新（阈值 {LOG_STALE_MINUTES} 分钟）。\n"
                "自检每 20 分钟必写一条日志 ⇒ 说明**日志写入失败**（文件被占用 / 轮转异常 / 磁盘满）。\n"
                "影响：出问题时看不到日志。排查：**重启服务**即可恢复（历史同类问题重启即好）。")
        return False, "", ""
    except Exception as e:
        return False, "", f"（检查异常，忽略：{e}）"


def check_disk_space() -> tuple[bool, str, str]:
    """⑩ 磁盘空间不足 —— 空间打满会让消息库/账户状态/日志**全部写不进去**（静默失效）。"""
    try:
        import shutil
        _total, _used, free = shutil.disk_usage(str(_ROOT))
        free_gb = free / (1024 ** 3)
        if free_gb < DISK_MIN_FREE_GB:
            return True, "磁盘剩余空间不足", (
                f"`{_ROOT.drive}` 剩余 **{free_gb:.1f} GB**（阈值 {DISK_MIN_FREE_GB:.0f} GB）。\n"
                "空间打满会导致消息库 / 模拟盘账户 / 日志**全部写不进去**（静默失效）。\n"
                "可清理：`短线AI/日志/`、`_tmp_待清理/`、旧备份。"
                "⚠️ **绝对不能删** `Downloads` 里的 A股历史回测数据。")
        return False, "", ""
    except Exception as e:
        return False, "", f"（检查异常，忽略：{e}）"


# ══════════════════════════════════════════════════════════════════
# v2.10.31 新增 2 项（2026-10-11 左总："检测复盘和胜率更新……并且能给我改正"）
#   只做"必要"的：复盘/胜率未更新（真出过 —— 9-23 那笔漏写）、日志出现新 Traceback。
#   两者都零 token；第一项**可自愈**（自动补跑，见下方 `_heal_review_stats`）。
# ══════════════════════════════════════════════════════════════════

def check_review_stats_updated() -> tuple[bool, str, str]:
    """⑮ 复盘/胜率未更新 —— 交易日 15:35 后 `胜率统计.xlsx` 还不是今天的。

    判据依据（已核实 orchestrator）：15:05 `review_1505` 任务会跑
    `胜率统计-AI/胜率更新.py` 刷 Excel（**脚本幂等**，按 (code,date) 去重）。
    所以"Excel 没刷成今天" = 那个任务真的没跑成（关机 / 子进程失败）。
    这是"复盘/胜率更新"最硬的痕迹，比查日志可靠。
    ⚠️ 本项**可自愈**：命中后自动补跑，补跑成功就不推微信。
    """
    try:
        now = _now()
        if not is_trading_day(now) or (now.hour, now.minute) < STATS_DEADLINE:
            return False, "", ""
        if not _WINRATE_XLSX.exists():
            return True, "胜率统计文件缺失", (
                f"`{_WINRATE_XLSX}` 不存在。\n"
                "排查：`胜率统计-AI/` 目录是否被移动/删除。")
        mt = datetime.fromtimestamp(_WINRATE_XLSX.stat().st_mtime, BEIJING)
        if mt.date().isoformat() != _today():
            return True, "复盘/胜率今天没有更新", (
                f"交易日已过 15:35，但 `胜率统计.xlsx` 最后修改是 **{mt:%Y-%m-%d %H:%M}**，不是今天。\n"
                "⇒ 15:05「全天复盘 + 胜率刷新」任务可能没跑成（电脑关机 / 子进程失败）。\n"
                "（本项会**自动补跑**，补跑成功就不打扰您。）")
        return False, "", ""
    except Exception as e:
        return False, "", f"（检查异常，忽略：{e}）"


def check_log_errors() -> tuple[bool, str, str]:
    """⑯ 日志今天出现新的未捕获异常（Traceback）。

    ⚠️ 只认 `Traceback (most recent call last)`：普通网络 ERROR（httpx 超时、DNS 失败）
    多为抖动，不报 —— 否则每天都会误报一堆。
    用 `_STATE` 的 `seen_errors` 记指纹，同一异常只报一次（防刷屏）。
    """
    try:
        if not _LOG_FILE.exists():
            return False, "", ""
        with open(_LOG_FILE, "rb") as f:
            try:
                f.seek(-LOG_TAIL_BYTES, 2)
            except OSError:
                f.seek(0)                      # 文件比这个还小 → 从头读
            tail = f.read().decode("utf-8", "ignore")
        today = _today()
        lines = tail.split("\n")
        sigs: list[str] = []
        for i, l in enumerate(lines):
            if "Traceback (most recent call last)" not in l:
                continue
            # 时间戳在 Traceback 的上一行（logging 格式：时间戳打在首行）
            if not (lines[i - 1].startswith(today) if i > 0 else False):
                continue
            for j in range(i + 1, min(i + 14, len(lines))):
                s = lines[j].strip()
                if s and not s.startswith(("File ", "Traceback")) and not lines[j].startswith("    "):
                    sigs.append(s[:120])
                    break
        if not sigs:
            return False, "", ""
        st = _load_state()
        seen = set(st.get("seen_errors") or [])
        fresh = [s for s in dict.fromkeys(sigs) if s not in seen]
        if not fresh:
            return False, "", ""
        st["seen_errors"] = list(seen | set(fresh))[-50:]
        _save_state(st)
        return True, f"日志今天出现 {len(fresh)} 个新报错", (
            "`日志/system.log` 今天出现**未捕获异常**（Traceback）：\n"
            + "\n".join(f"  · `{s}`" for s in fresh[:LOG_ERROR_MAX]) +
            "\n排查：`日志/system.log` 搜该异常类型；反复出现说明代码有 bug，需要修。")
    except Exception as e:
        return False, "", f"（检查异常，忽略：{e}）"


# （原 check_service_alive 已于 2026-09-23 删除 —— 自 ping 必然误报，
#   理由见文件头 docstring。别再加回来：要监控服务存活得用**外部**看门狗，
#   自检与主服务同进程，自己永远检测不到自己真挂了。）


# ══════════════════════════════════════════════════════════════════
# 深度巡检桥接（v2.10.19）
# ══════════════════════════════════════════════════════════════════

def _deep(name: str) -> tuple[bool, str, str]:
    """把 `深度巡检` 的检查项包装成自检统一的 `(bad, title, detail)` 格式。

    为什么要单独一层：深度巡检要能被① 20 分钟的完整自检调用、② 5 分钟的轻量探活
    （只有 `api_all`）调用，两边共用同一份实现，避免逻辑分叉。
    """
    try:
        from src.调度.深度巡检 import LIGHT_CHECKS, DEEP_CHECKS
    except Exception as e:                      # 模块缺失/导入失败 → 自检要能报出来
        return True, "深度巡检模块不可用", f"导入 `src.调度.深度巡检` 失败：{type(e).__name__}: {e}"
    table = dict(LIGHT_CHECKS + DEEP_CHECKS)
    fn = table.get(name)
    if not fn:
        return False, "", ""
    bad, title, detail = fn()
    return bad, (f"[深度巡检] {title}" if bad else ""), detail


# ══════════════════════════════════════════════════════════════════
# 主入口
# ══════════════════════════════════════════════════════════════════

# ══════════════════════════════════════════════════════════════════
# 自愈（v2.10.31）—— 只做"幂等、安全"的修复：补跑 / 重刷。
#   绝不改代码、不删数据、不重复推送；修好了就不打扰左总，修不好才走告警。
# ══════════════════════════════════════════════════════════════════

async def _try_heal(name: str) -> str | None:
    """对可自愈项执行修复。成功返回一句说明，否则返回 None（只记日志，不再推微信）。"""
    try:
        if name == "review_stats":
            return await _heal_review_stats()
        # v2.10.73（2026-10-18 左总"异常能自己修就别催我"）：模拟盘未结算 → 幂等补跑
        if name == "sim_settled":
            return await _heal_sim_settled()
    except Exception as e:
        logger.warning(f"自愈 {name} 异常: {type(e).__name__} {e}")
    return None


async def _heal_sim_settled() -> str | None:
    """「模拟盘今天没有结算」的自愈：幂等补跑一次结算（与 15:20 同一个入口）。

    ⚠️ 只补"没结算"这一种，不碰持仓/不动账户文件；结算本身是幂等的
       （`每日运行.run(phase="settle")` 对已结算日期直接跳过）。
    """
    try:
        import asyncio

        # 防御：非交易日 / 未到 15:30 一律不补跑（正常只会从 check_sim_settled 进来，
        # 这里再挡一层，防止以后别处误调把周末的账户状态改乱）
        _n = _now()
        if not is_trading_day(_n) or (_n.hour, _n.minute) < (15, 30):
            return None

        def _run():
            import sys as _sys
            _sim = str(_ROOT / "模拟盘")
            if _sim not in _sys.path:
                _sys.path.insert(0, _sim)
            import 每日运行
            return 每日运行.run(phase="settle")

        r = await asyncio.to_thread(_run)
        d = json.loads(_SIM_STATE.read_text(encoding="utf-8-sig"))
        if str(d.get("最后运行") or "").startswith(_today()):
            return (f"已自动补跑模拟盘结算（卖{r.get('sold')}笔/买{r.get('bought')}笔，"
                    f"总资产 {r.get('equity', 0):,.0f}）")
        logger.warning("自愈 sim_settled 未生效：跑完后「最后运行」仍不是今天")
        return None
    except Exception as e:
        logger.warning(f"自愈 sim_settled 失败: {type(e).__name__} {e}")
        return None


async def _heal_review_stats() -> str | None:
    """「复盘/胜率未更新」的自愈：结算到期推荐 + 幂等重跑「胜率更新.py」。

    复用 orchestrator `_stats_catchup` 的同一套动作（**全部幂等、不推微信**）。
    """
    try:
        # ① 结算所有到期推荐（只结算"未结算"的，幂等）
        from src.调度.复盘.performance_tracker import check_results
        await check_results()
        # ② 幂等重刷胜率 Excel（子进程）
        if not _WINRATE_SCRIPT.exists():
            return None
        import subprocess
        import sys as _sys
        r = subprocess.run(
            [_sys.executable, str(_WINRATE_SCRIPT)],
            capture_output=True, text=True, encoding="utf-8", timeout=120)
        if r.returncode == 0 and _WINRATE_XLSX.exists():
            mt = datetime.fromtimestamp(_WINRATE_XLSX.stat().st_mtime, BEIJING)
            if mt.date().isoformat() == _today():
                return "已自动补跑「胜率更新.py」，Excel 已刷新为今天"
        logger.warning(f"自愈 review_stats 未生效：rc={getattr(r, 'returncode', '?')} "
                       f"{(getattr(r, 'stderr', '') or '')[:150]}")
        return None
    except Exception as e:
        logger.warning(f"自愈 review_stats 失败: {type(e).__name__} {e}")
        return None


async def run_selfcheck(phase: str = "定时") -> list[dict]:
    """跑一轮自检。返回异常项列表（可能为空）。

    v2.10.73（左总 2026-10-18）：**不再推微信**。流程 = 巡检 → 能自愈的自愈 → 修不了的只写日志。
      服务彻底挂了由外部看门狗（`工具/外部探活.py`，任务计划每 10 分钟）自动拉起，
      连续拉起失败才告警，与本模块无关。

    ⚠️ 只在【交易日】8:00-22:00 真正执行 —— 夜里/周末/法定节假日跳过，避免误报打扰左总。
    """
    if not _in_active_window():
        logger.info(f"自检[{phase}]：当前不在巡检时段（交易日 8:00-22:00），跳过")
        return []

    problems: list[tuple[str, str, str]] = []
    checks = [
        ("source", check_source_alive),
        ("filter", check_filter_quality),
        ("cap", check_cap_range),
        ("empty", check_empty_output),
        # v2.10.8（2026-10-07 左总"适配新系统，找出有问题的地方"）：补齐"静默失效"盲区
        ("sim_settled", check_sim_settled),      # ⑤ 模拟盘当日未结算
        ("launchers", check_launchers),          # ⑥ 看板启动脚本缺失/指向错
        ("board_links", check_board_links),      # ⑦ 看板链路未落盘（静默降级）
        ("board_routes", check_board_routes),    # ⑧ 看板页面打不开（async）
        ("log_stale", check_log_stale),          # ⑨ 日志停止写入
        ("disk", check_disk_space),              # ⑩ 磁盘空间不足
        # ── v2.10.31（2026-10-11 左总："检测复盘和胜率更新……并且能给我改正"）──
        ("review_stats", check_review_stats_updated),  # ⑮ 复盘/胜率未更新（**可自愈**）
        ("log_errors", check_log_errors),              # ⑯ 日志今天新出现的 Traceback
    # ── v2.10.19（2026-10-07 左总："像程序员一样检测哪里有故障、哪个 API 接口掉了"）──
    #    深度巡检：**不只看 HTTP 200**，还查响应结构 / 值域 / 数据一致性 / 业务口径。
    #    全部零 token（只读本地文件 + 探 127.0.0.1）。
    #    🔴 v2.10.38（2026-10-13 左总"短线看板又没啦"）：原注释写"耗时 <2.5s"，那是
    #       看板接口还健康时的情况 —— 一旦 `/board/links` 卡住，`api_payload` 会同步
    #       死在探活上（20s×2），**整个事件循环被冻结**：实测 `system.log` 出现
    #       "job was missed by 0:02:34"，自检本身从 11:17:52 拖到 11:19:24（92 秒）。
    #       更糟的是它在**自己的循环线程里**同步探自己 → 服务器永远没法应答 → 必然超时。
    #       ⇒ 下面统一改成 `asyncio.to_thread`（同步检查一律下线程，见第 586 行）。
        ("api_payload", lambda: _deep("api_payload")),         # ⑫ 响应内容对不对
        ("data_integrity", lambda: _deep("data_integrity")),   # ⑬ 数据算得平不平
        ("business_rules", lambda: _deep("business_rules")),   # ⑭ 业务口径对不对
        # ⚠️ ("service", check_service_alive) 已于 2026-09-23 删除（自 ping 误报），勿再加。
    ]
    import asyncio
    for name, fn in checks:
        try:
            # 🔴 v2.10.38：同步检查（含所有走 urllib 探 127.0.0.1 的深度巡检）必须
            #    **下到线程里跑**，否则会阻塞事件循环 ⇒ 看板/接口全部卡死 + 调度任务 miss。
            r = await fn() if name in _ASYNC_CHECKS else await asyncio.to_thread(fn)
            bad, title, detail = r
            if bad:
                problems.append((name, title, detail))
        except Exception as e:
            logger.warning(f"自检项 {name} 异常（忽略）: {type(e).__name__} {e}")

    if not problems:
        logger.info(f"自检[{phase}]：一切正常")
        return []

    # ── v2.10.31 自愈：先尝试自动修（左总："能够给我改正，不是推完还得我讲一声"）──
    healed: list[str] = []
    still_bad: list[tuple[str, str, str]] = []
    for name, title, detail in problems:
        note = await _try_heal(name)
        if note:
            healed.append(f"{title} → {note}")
            logger.info(f"自检[{phase}] ✅ 自愈 · {title}：{note}")
        else:
            still_bad.append((name, title, detail))
    problems = still_bad
    if not problems:
        logger.info(f"自检[{phase}]：{len(healed)} 项已自动修复，不推告警")
        return [{"key": "selfhealed", "title": "已自动修复", "detail": "；".join(healed)}]

    # 防刷屏：同类问题每天最多推 1 次
    st = _load_state()
    fresh = [p for p in problems if p[0] not in st["pushed"]]
    for p in problems:
        logger.warning(f"自检[{phase}] 异常 · {p[1]}：{p[2][:120]}")

    # v2.10.73：告警推送已关闭 → 只记日志，不进推送流程（自愈在上面已跑完）
    if not PUSH_SELFCHECK_ALERT:
        logger.warning(
            f"自检[{phase}]：{len(problems)} 项异常且自愈不了（不推微信，需人工看这里）："
            + "；".join(t for _, t, _ in problems))
        return [{"key": k, "title": t, "detail": d} for k, t, d in problems]

    if not fresh:
        logger.info(f"自检[{phase}]：{len(problems)} 项异常，但今天已推送过，跳过")
        return [{"key": k, "title": t, "detail": d} for k, t, d in problems]

    body = f"**自检时间**：{_now().strftime('%m-%d %H:%M')}（{phase}）\n\n"
    for _, title, detail in fresh:
        body += f"### 🔴 {title}\n{detail}\n\n"
    body += "---\n（短线AI 自动自检，仅异常时推送）"

    try:
        from src.展示.pushers import pushplus
        ok = await pushplus.send("🔴 短线AI 自检告警", body)
        logger.info(f"自检告警推送：{'成功' if ok else '失败'}")
    except Exception as e:
        logger.error(f"自检告警推送失败: {type(e).__name__} {e}")
        ok = False

    # ⚠️ 只有推送【成功】才记入"已推送"。推送失败（如网络抖动 DNS 解析不了）
    # 不当作"已推"，下一轮会继续重试——否则一次失败的推送会把当天同类的
    # 真实告警也屏蔽掉（左总就收不到真出问题的提醒了）。
    if ok:
        for k, _, _ in fresh:
            if k not in st["pushed"]:
                st["pushed"].append(k)
        _save_state(st)
    else:
        logger.warning(
            f"自检告警推送未成功，本轮 {len(fresh)} 项不计入防刷屏名单，"
            f"下一轮（约20分钟后）继续重试")

    return [{"key": k, "title": t, "detail": d} for k, t, d in problems]
