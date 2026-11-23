# -*- coding: utf-8 -*-
"""抓同花顺**概念板块**成分股（概念 → 股票）。

## 为什么
2026-10-21 左总：板块**只有同花顺的「行业板块」和「概念板块」两类**（与手机版同花顺一致），
"无论是传导至板块，还是板块传导至股票"都用同花顺板块。
行业 90 个的成分股已有（`ths_components.json`），**概念 375 个此前完全没有成分股**
⇒ 概念板块进不了「板块→个股」这一步。

## 产出
`src/配置/ths_concept_components.json`
  {"updated_at": "...", "concepts": {"云游戏": {"code": "308603", "stocks": [{"code":"...","name":"..."}]}, ...}}

## 🔴 同花顺抓取铁律（违反=封 IP，左总 2026-10-20 定）
1. **有头模式**（headless=False）—— 无头会被 JS 检出 webdriver，直接弹验证码/空白
2. **每板块随机休眠 2~4 秒**、翻页 1.8~2.8 秒
3. 页面改版就失效 —— 选择器抓空要改代码，这不是官方 API
4. **只负责「板块→成分股」**，行情走 `抓取_同花顺概念行情.py`（akshare）
5. 每天一次、断点续传（已抓的跳过）
6. 窗口移到屏幕外（`-2400,-2400`），不干扰左总看盘

## 用法
    python 工具/抓取_同花顺概念成分股.py                 # 全量（断点续传，约 1 小时）
    python 工具/抓取_同花顺概念成分股.py --limit 30      # 只抓涨幅前 30（试跑/应急）
    python 工具/抓取_同花顺概念成分股.py --retry-empty   # 重抓之前抓到 0 只的
"""
from __future__ import annotations

import argparse
import json
import os
import random
import re
import sys
import time

import httpx

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# 🔴 v2.10.118：重定向到文件时 stdout 默认 GBK ⇒ print("✅…") 抛 UnicodeEncodeError，
#   抓了 2 小时却死在最后一行（`日志/概念行情.log` 已实际发生过）。
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass
OUT = os.path.join(BASE, "src", "配置", "ths_concept_components.json")
CONCEPT_FILE = os.path.join(BASE, "src", "配置", "ths_concepts.json")
LOCK = os.path.join(BASE, "日志", ".ths_concept.lock")     # 防并发（v2.10.118）
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0 Safari/537.36")
SLEEP_MIN, SLEEP_MAX = 1.5, 2.5      # 板块之间
PAGE_WAIT = (2.0, 3.0)               # 翻页之间
PAGE_BURST = 4                       # 连续翻 N 页后强制长歇
BURST_REST = (6, 10)                 # 长歇多久
                                     # 🔴 v2.10.130（2026-10-21 20:48 左总"不能快一点吗"）：
                                     #   板块 3~5 → **1.5~2.5s**、翻页 3.5~5.5 → **2.0~3.0s**、
                                     #   长歇 8~14 → **6~10s**。
                                     #   依据：今天从 0 抓到 275 个一路没被封（3.5~5.5s 间隔），
                                     #   且现在是**盘后 21 点**，同花顺访问量远低于盘中，风控环境宽松。
                                     #   实测预期：单板块 5 页 ≈ 14s（原 40s），100 个约 24 分钟。
                                     #   ⚠️ 若开始出现「第N页空白」说明压过头，把 PAGE_WAIT 下限提回 3.0。
                                     #   回滚：SLEEP 3~5 / PAGE_WAIT 3.5~5.5 / BURST_REST 8~14
DAILY_LIMIT = 400                    # 单次运行最多抓 N 个板块（跑完就停，剩下的明天接着抓）
                                     # 🔴 v2.10.121（2026-10-21 15:00 左总"继续抓股票"）：200 → 400。
                                     #   概念共 375 个 ⇒ 400 = 一次抓完，不再分两天。
                                     #   50 秒/个 ⇒ 350 个约 4.8 小时（14:50 起跑，19:30 前后收工）。
                                     #   断点续传保证中断也不丢，不必担心跑太久。
                                     #   回滚：改回 200。
                                     # 🔴 v2.10.117（2026-10-21 左总"很多板块推不出个股，123都做"）：
                                     #   120 → 200。背景：白名单已放开 465 个板块，但概念成分股
                                     #   只抓到 20/375 ⇒ AI 一旦判出概念板块就查不到成分股、直接 0 票。
                                     #   每板块 28~49 秒 ⇒ 200 个约 1.6~2.2 小时（15:30 起跑，19:00 前结束）。
                                     #   ⚠️ 不改成"不限量"：同花顺是网页不是 API，连抓 3.7 小时
                                     #     封 IP 风险不可控（10-21 上午连翻 13 页就被打到 403）。
                                     #     配合断点续传，2 天可补齐 355 个。
                                     #   回滚：改回 120。
FAIL_STREAK_STOP = 5                 # 连续 N 个板块抓取异常/截断 → 判定被限流，立即停止本次运行
                                     # v2.10.130：3 → 5（提速后偶发空白页不应直接熔断）


def _official_count(name: str) -> int | None:
    """官方「涨跌家数」之和 ≈ 该板块成分股数（用于校验抓取是否被截断）。"""
    try:
        d = json.load(open(CONCEPT_FILE, encoding="utf-8"))
        v = (d.get("concepts") or {}).get(name) or {}
        up, dn = v.get("up"), v.get("down")
        if up is None or dn is None:
            return None
        return int(up) + int(dn)
    except Exception:
        return None


def load_old() -> dict:
    if os.path.exists(OUT):
        try:
            return json.load(open(OUT, encoding="utf-8"))
        except Exception:
            pass
    return {"updated_at": "", "concepts": {}}


def get_concept_list() -> list[tuple[str, str]]:
    """概念清单（name, code）：优先用刚抓好的行情文件（375 个，带 code）。"""
    try:
        d = json.load(open(CONCEPT_FILE, encoding="utf-8"))
        out = []
        for nm, v in (d.get("concepts") or {}).items():
            cd = str(v.get("code") or "").strip()
            if nm and cd.isdigit():
                out.append((nm, cd))
        if out:
            return out
    except Exception:
        pass
    import akshare as ak
    df = ak.stock_board_concept_name_ths()
    return [(str(r["name"]).strip(), str(r["code"]).strip()) for _, r in df.iterrows()
            if str(r["code"]).strip().isdigit()]


_ROW_RE = re.compile(
    r'stockpage\.10jqka\.com\.cn/(\d{6})/"[^>]*>\s*(\d{6})\s*</a>\s*</td>\s*'
    r'<td>\s*<a[^>]*stockpage\.10jqka\.com\.cn/\d{6}[^>]*>\s*([^<]{1,12})\s*</a>',
    re.S)


def crawl_one(code: str) -> list:
    """抓一个概念的成分股（**按流通市值升序**翻页，最多 5 页）。

    🔴 v2.10.119：同花顺概念详情页**最多 5 页 = 50 只**，第 6 页起服务端返回 192 字节空壳，
       不是限流（第1/5页都 200/73KB 正常）。小概念抓到的数量与官方涨跌家数完全吻合。
       按 `field/199112/order/asc`（流通市值升序）抓 ⇒ 前 50 只 = 该概念**市值最小的 50 只**，
       正好覆盖"20-100 亿小盘"（默认是降序，拿到的全是大票，没用）。

    🔴🔴 v2.10.123（2026-10-21 18:50）：**playwright → httpx**
       实测有头浏览器今天反复"静默卡死"（进程莫名消失 / goto 一直超时，
       9 个 chrome 挂着但 5 分钟零输出）；同一时刻 httpx 直连同花顺
       `HTTP 200 / 73KB / 标题正常 / 10 只股票` ⇒ **网页没事，是浏览器挂了**。
       改 httpx 后：云游戏 27 只、27 秒（原来 50 秒），不需要浏览器窗口，也不会再卡死。
       页面是服务端渲染（HTML 里直接有 `<td>代码</td><td>名称</td>`），不需要执行 JS。
    """
    stocks, seen = [], set()
    hdr = {"User-Agent": UA, "Referer": "http://q.10jqka.com.cn/gn/"}
    with httpx.Client(timeout=20, headers=hdr, follow_redirects=True) as cli:
        for pg_no in range(1, 6):                   # 🔴 页面上限 5 页（第 6 页必空）
            if pg_no > 1 and (pg_no - 1) % PAGE_BURST == 0:
                time.sleep(random.uniform(*BURST_REST))     # 连翻几页后长歇，躲风控
            _sort = "field/199112/order/asc/"       # 流通市值升序（小票优先）
            url = (f"http://q.10jqka.com.cn/gn/detail/code/{code}/{_sort}"
                   if pg_no == 1 else
                   f"http://q.10jqka.com.cn/gn/detail/code/{code}/{_sort}page/{pg_no}/")
            try:
                r = cli.get(url)
            except Exception as e:
                print(f"      ⚠ 第{pg_no}页请求失败({type(e).__name__})，停止；已抓 {len(stocks)} 只",
                      flush=True)
                break
            if r.status_code != 200 or len(r.text) < 5000:
                # 第 6 页起是 192 字节空壳；<5000 字节一律按"到底/被拒"处理
                print(f"      ⚠ 第{pg_no}页空白({r.status_code}/{len(r.text)}B)，停止；"
                      f"已抓 {len(stocks)} 只", flush=True)
                break
            added = 0
            for m in _ROW_RE.finditer(r.text):
                c, n = m.group(1), m.group(3).strip()
                if len(c) == 6 and c.isdigit() and c not in seen:
                    seen.add(c)
                    stocks.append({"code": c, "name": n})
                    added += 1
            if added == 0:
                break
            if pg_no < 5:
                time.sleep(random.uniform(*PAGE_WAIT))
    return stocks


def _partial(name: str, stocks: list) -> bool:
    """抓到的数量明显少于官方「涨跌家数」⇒ 被判为截断（下次重抓）。"""
    off = _official_count(name)
    if off is None or off <= 0:
        return False
    return len(stocks) < off - 3


def _pid_alive(pid: int) -> bool:
    """Windows 下判断 PID 是否存活（tasklist，不依赖 psutil）。"""
    import subprocess
    try:
        out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"],
                             capture_output=True, timeout=10)
        return str(pid).encode() in (out.stdout or b"")
    except Exception:
        return False


def _acquire_lock() -> bool:
    """v2.10.118（2026-10-21 左总"现在也可以补一下"）：**进程互斥**。

    背景：15:30 服务会自动起一次本脚本（`stats.py::_bg_loop` ③），若手动已在跑，
    就是**两个进程同时抓同花顺** ⇒ 必触发限流（10-21 上午连翻 13 页就被打到 403）。
    做法：PID 锁文件。已有活进程 → 直接跳过本次；超过 6 小时视为僵尸锁（进程被强杀时不会自清）。
    """
    try:
        if os.path.exists(LOCK):
            try:
                d = json.load(open(LOCK, encoding="utf-8"))
                pid, ts = int(d.get("pid") or 0), float(d.get("ts") or 0)
            except Exception:
                pid, ts = 0, 0.0
            if pid and time.time() - ts < 6 * 3600 and _pid_alive(pid):
                print(f"⏸ 已有抓取进程在跑（PID {pid}，已运行 {(time.time()-ts)/60:.0f} 分钟）"
                      f"→ 本次跳过，避免两个进程同时抓同花顺", flush=True)
                return False
        os.makedirs(os.path.dirname(LOCK), exist_ok=True)
        json.dump({"pid": os.getpid(), "ts": time.time(),
                   "at": time.strftime("%Y-%m-%d %H:%M:%S")},
                  open(LOCK, "w", encoding="utf-8"))
        return True
    except Exception as e:
        print(f"⚠️ 锁文件异常（继续跑）: {type(e).__name__} {e}", flush=True)
        return True


def _release_lock() -> None:
    try:
        if os.path.exists(LOCK):
            d = json.load(open(LOCK, encoding="utf-8"))
            if int(d.get("pid") or 0) == os.getpid():
                os.remove(LOCK)
    except Exception:
        pass


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0, help="只抓涨幅前 N 个（试跑）")
    ap.add_argument("--daily-limit", type=int, default=DAILY_LIMIT,
                    help=f"本次最多抓 N 个板块（默认 {DAILY_LIMIT}，跑完就停，剩下的下次接着抓）")
    ap.add_argument("--retry-empty", action="store_true", help="（兼容旧参数，已默认重抓截断项）")
    ap.add_argument("--force", action="store_true",
                    help="强制重抓全部（忽略已有数据）。季度手动更新用这个："
                         "python 工具/抓取_同花顺概念成分股.py --force")
    args = ap.parse_args()

    if not _acquire_lock():          # v2.10.118：与 15:30 自动任务互斥
        return 0

    data = load_old()
    cons: dict = data.setdefault("concepts", {})

    items = get_concept_list()
    if args.limit:
        # 按涨幅降序取前 N（新人/热点优先有数据）
        try:
            pc = json.load(open(CONCEPT_FILE, encoding="utf-8")).get("concepts") or {}
            items.sort(key=lambda x: -(pc.get(x[0], {}).get("pct") or -999))
        except Exception:
            pass
        items = items[: args.limit]
    print(f"同花顺概念：{len(items)} 个", flush=True)

    def _need(nm: str) -> bool:
        # 🔴 v2.10.124（2026-10-21 左总"我以后手动更新"）：`--force` = 全部重抓。
        #   日常不跑（成分股变动很慢，实测半年才加 7% 的票）；要更新时手动执行：
        #     python 工具/抓取_同花顺概念成分股.py --force
        if args.force:
            return True
        v = cons.get(nm) or {}
        st = v.get("stocks") or []
        if not st:
            return True
        if not v.get("partial"):
            return False
        # 🔴 v2.10.119：概念页上限 5 页 = 50 只 ⇒ 抓到 ≥45 只的 partial 属于"已到顶"，
        #   **不再反复重抓**（否则每天开头都撞这几个大概念，抓 3 个就熔断，永远补不完）。
        #   只有真·中途断（<45 只）才重抓。
        return len(st) < 45

    todo = [(nm, cd) for nm, cd in items if _need(nm)]
    # 🔴 2026-10-21：**按当日涨幅降序**排队 —— 消息驱动的概念基本都是当天热点，
    #   限量抓时先把热门的抓完（即使要分几天，热门板块第一天就有成分股）
    try:
        _pc = json.load(open(CONCEPT_FILE, encoding="utf-8")).get("concepts") or {}
        todo.sort(key=lambda x: -(_pc.get(x[0], {}).get("pct") or -999))
    except Exception:
        pass
    print(f"待抓成分股：{len(todo)} 个概念（已完整 {len(items) - len(todo)} 个跳过）", flush=True)
    if not todo:
        print("✅ 全部已抓，无需再跑")
        _release_lock()
        return 0
    if args.daily_limit and len(todo) > args.daily_limit:
        print(f"⚠️ 本次限量 {args.daily_limit} 个（共 {len(todo)} 个待抓，其余下次接着抓）"
              f"｜限速：板块间 {SLEEP_MIN:.0f}~{SLEEP_MAX:.0f}s、翻页 {PAGE_WAIT[0]:.0f}~{PAGE_WAIT[1]:.0f}s、"
              f"每 {PAGE_BURST} 页歇 {BURST_REST[0]}~{BURST_REST[1]}s", flush=True)
        todo = todo[: args.daily_limit]

    # 🔴 v2.10.123：不再用 playwright（有头浏览器今天反复静默卡死），改 httpx 直连。
    #   页面是服务端渲染，不需要浏览器；也不需要窗口，不干扰看盘。
    streak = 0                                   # 连续异常/截断计数（熔断用）
    for i, (nm, cd) in enumerate(todo, 1):
        t0 = time.time()
        try:
            st = crawl_one(cd)
        except Exception as e:
            print(f"  [{i}/{len(todo)}] {nm} ❌ {type(e).__name__}", flush=True)
            streak += 1
            time.sleep(20)
            if streak >= FAIL_STREAK_STOP:
                print(f"⛔ 连续 {streak} 个异常 ⇒ 判定被限流，**立即停止本次运行**"
                      f"（已抓的已落盘，明天接着跑）", flush=True)
                break
            continue
        part = _partial(nm, st)
        cons[nm] = {"code": cd, "stocks": st, "partial": part, "order": "asc"}
        mark = " ⚠截断" if part else ""
        print(f"  [{i}/{len(todo)}] {nm}: {len(st)} 只（{time.time()-t0:.0f}s）{mark}", flush=True)
        # 🔴 v2.10.120（2026-10-21 二次修正）：熔断只认**真·异常**，两种：
        #   ① 抓到 0 只  ② 与官方家数对不上（part=True）**且**只抓到 <45 只（真被中途掐断）
        #   ⚠️ 不能只看 `len(st) < 45`：小概念真实只有 22/26/36 只（互联网保险 22、
        #      家庭医生 26、黑龙江自贸区 36），会被误判成失败 ⇒ 连续 3 个就熔断。
        #      14:16 那次跑到第 13 个就被这条误杀，白白少抓 187 个。
        _abnormal = (not st) or (part and len(st) < 45)
        streak = streak + 1 if _abnormal else 0
        if streak >= FAIL_STREAK_STOP:
            print(f"⛔ 连续 {streak} 个截断/空 ⇒ 判定被限流，**立即停止本次运行**"
                  f"（明天接着跑，别硬撑）", flush=True)
            break
        if i % 5 == 0:                          # 每 5 个落一次盘（断点续传）
            data["updated_at"] = time.strftime("%Y-%m-%d %H:%M")
            tmp = OUT + ".tmp"
            json.dump(data, open(tmp, "w", encoding="utf-8"), ensure_ascii=False)
            os.replace(tmp, OUT)
        time.sleep(random.uniform(SLEEP_MIN, SLEEP_MAX))

    data["updated_at"] = time.strftime("%Y-%m-%d %H:%M")
    tmp = OUT + ".tmp"
    json.dump(data, open(tmp, "w", encoding="utf-8"), ensure_ascii=False)
    os.replace(tmp, OUT)

    ok = sum(1 for v in cons.values() if v.get("stocks"))
    total = sum(len(v.get("stocks") or []) for v in cons.values())
    print(f"\n✅ 完成：{ok}/{len(items)} 个概念有成分股｜共 {total} 条概念-个股")
    print(f"输出：{OUT}")
    _release_lock()
    return 0


if __name__ == "__main__":
    sys.exit(main())
