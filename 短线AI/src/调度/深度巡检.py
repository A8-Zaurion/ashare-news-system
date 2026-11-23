# -*- coding: utf-8 -*-
"""深度巡检 —— "程序员视角"的自检（v2.10.19，2026-10-07）

左总要求：「像程序员一样检测系统哪里有故障、哪个 API 接口掉了」。

## 与现有自检的区别（这是本模块存在的理由）
| | 原有 10 项 | 本模块 |
|---|---|---|
| 接口覆盖 | 只有 4 个**页面路由** | **全部 19 个**（从 `/openapi.json` 自动发现，零手工维护）|
| 判定深度 | 只看 `HTTP 200` | 200 → JSON 可解析 → **关键字段在不在** → **值域对不对** |
| 空数据 | 一律当正常 | **区分"正常的空"和"异常的空"** |

🔑 **为什么不能只看 HTTP 200**（2026-10-07 三个真实教训）：
1. pushplus 推送返回 **HTTP 200** 但业务 `code=999`（漏 token）⇒ 告警静默丢失
2. `/board/links` 返回 200，但 `source="pending"` 掩盖了"文件写坏"的真实故障
3. 数据文件存在但**内容是错的**（字段缺失 / 值域非法 / 内部算不平）

## 全部零 token
只做三件事：读本地文件、`urllib` 探 `127.0.0.1`、读 `/openapi.json`。
**不调任何 AI，不写任何业务数据。**
"""
from __future__ import annotations

import json
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

BEIJING = timezone(timedelta(hours=8))
ROOT = Path(__file__).resolve().parent.parent.parent          # .../短线AI
CFG = ROOT / "src" / "配置"
BASE = "http://127.0.0.1:8000"



def _now() -> datetime:
    return datetime.now(BEIJING)


def _get(path: str, timeout: int = 20) -> tuple[int, bytes]:
    """GET 一个本地 URL，返回 (status, body)。永不抛异常。"""
    try:
        req = urllib.request.Request(BASE + path)
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        try:
            return e.code, e.read()
        except Exception:
            return e.code, b""
    except Exception as e:
        return 0, f"{type(e).__name__}: {e}".encode("utf-8")


def _get_json(path: str, timeout: int = 20):
    """返回 (status, 对象|None, 错误说明)。"""
    st, raw = _get(path, timeout)
    if st != 200:
        return st, None, f"HTTP {st}"
    try:
        return st, json.loads(raw.decode("utf-8", errors="replace")), ""
    except Exception as e:
        return st, None, f"响应不是合法 JSON（{type(e).__name__}）"


# ══════════════════════════════════════════════════════════════════
# ① 全接口自动探活
# ══════════════════════════════════════════════════════════════════

# ⚠️ 404 属**正常**的接口前缀（v2.10.19 实测踩到）：
#    `/news/{id}`、`/analysis/{id}`、`/deep/{id}` 都是"按 id 查单条"。
#    这条消息**没做过 AI 精读/分析**时，返回 404 是正常业务状态，不是故障。
#    不区分的话，5 分钟一次探活会天天误报、把你的微信刷爆。
#    ⚠️ 但 **500 仍然要报**（那是真异常），所以只容忍 404。
_TOLERATE_404 = ("/api/v1/analysis/", "/api/v1/deep/", "/api/v1/news/")

_PLACEHOLDER_Q = {"q": "test", "keyword": "test", "limit": "5", "offset": "0", "hours": "48"}
_NEWS_ID_CACHE: dict = {}


def _real_news_id() -> str | None:
    """取一个**真实存在**的新闻 id。

    🔑 为什么必须取真实的：`/news/{id}` 这类接口，拿不存在的 id 返回 404/422，
    那是"我们请求构造错了"、**不是接口坏了** —— 不区分就会天天误报。
    """
    if "id" in _NEWS_ID_CACHE:
        return _NEWS_ID_CACHE["id"]
    st, obj, _ = _get_json("/api/v1/news?limit=1&hours=72")
    got = None
    if st == 200 and isinstance(obj, dict):
        items = obj.get("items") or obj.get("news") or []
        if items and isinstance(items[0], dict):
            got = str(items[0].get("id") or "") or None
    _NEWS_ID_CACHE["id"] = got
    return got


def _all_get_routes() -> tuple[list, str]:
    """从 /openapi.json 自动发现所有 GET 路由，**按契约补齐必需参数**。"""
    st, doc, err = _get_json("/openapi.json")
    if st != 200 or not isinstance(doc, dict):
        return [], f"/openapi.json 取不到（{err or '未知'}）"
    nid = _real_news_id()
    out = []
    for path_, ops in (doc.get("paths") or {}).items():
        if "get" not in ops:
            continue
        path_, note = path_, []
        for q in (ops["get"].get("parameters") or []):
            nm, where = q.get("name", ""), q.get("in", "query")
            if where == "path" and "{" + nm + "}" in path_:
                if nm == "news_id":
                    path_ = path_.replace("{news_id}", nid or "1")
                    if not nid:
                        note.append("库中暂无消息，news_id 用了占位 1")
                else:
                    path_ = path_.replace("{" + nm + "}", "1")
            elif where == "query" and q.get("required") and nm in _PLACEHOLDER_Q:
                path_ += ("&" if "?" in path_ else "?") + f"{nm}={_PLACEHOLDER_Q[nm]}"
        out.append((path_, "；".join(note)))
    return sorted(out), ""


def check_api_all() -> tuple[bool, str, str]:
    """⑪ **全部接口逐个探活**（自动发现 + 按契约构造，零手工维护）。"""
    routes, err = _all_get_routes()
    if not routes:
        return False, "", ""          # 拿不到路由 → 说明服务有问题，交给 health 检查报
    bad, slow = [], []
    for path_, note in routes:
        t0 = datetime.now()
        st, _raw = _get(path_, timeout=25)
        cost = (datetime.now() - t0).total_seconds()
        if st == 404 and path_.startswith(_TOLERATE_404):
            continue                      # 正常的"未做分析"，不算故障
        if st != 200:
            bad.append(f"  · `{path_}` → {st or '连接失败'}" + (f"（{note}）" if note else ""))
        elif cost > 8:
            slow.append(f"{path_} {cost:.1f}s")
    if bad:
        return True, f"{len(bad)}/{len(routes)} 个接口不可用", (
            "以下接口没有正常返回 200：\n" + "\n".join(bad) +
            "\n\n排查：先确认服务是否活着（`netstat -ano | grep :8000`），再看 `日志/system.log`。\n"
            "（若某接口因「库里暂无数据」返回 404，属正常，不应计入）")
    if slow:
        return False, "", ""
    return False, "", ""


# ══════════════════════════════════════════════════════════════════
# ② 关键接口的响应结构 + 值域校验
# ══════════════════════════════════════════════════════════════════

def _check_board_links(d) -> list[str]:
    errs = []
    if not isinstance(d, dict):
        return ["`/board/links` 返回不是对象"]
    src = d.get("source")
    if src not in ("live", "pending", "closed"):
        return [f"`source` 非法：{src!r}（应 live/pending/closed）"]
    secs = d.get("sectors") or []
    msgs = d.get("messages") or []
    if not isinstance(secs, list) or not isinstance(msgs, list):
        return ["`sectors`/`messages` 不是数组"]
    # 🔑 核心：区分「正常的空」和「异常的空」
    if src == "live" and not secs:
        errs.append("`source=live` 但 `sectors` 为空 —— 链路声称已落盘却没有任何板块，属数据损坏")
    if src != "live" and secs:
        errs.append(f"`source={src}` 却返回了 {len(secs)} 个板块 —— 状态与数据矛盾")
    for s in secs[:20]:
        if not (s.get("name") or "").strip():
            errs.append("存在板块 `name` 为空")
        st = s.get("stock_count")
        if st is not None and (not isinstance(st, int) or st < 0):
            errs.append(f"板块 `{s.get('name')}` 的 stock_count 非法：{st!r}")
        if s.get("pricing") and s["pricing"] not in ("零定价", "半定价", "已定价"):
            errs.append(f"板块 `{s.get('name')}` 定价档非法：{s['pricing']!r}")
    return errs


def _check_summary(d) -> list[str]:
    errs = []
    if not isinstance(d, dict):
        return ["`/board/summary` 返回不是对象"]
    idx = d.get("indexes") or []
    if not isinstance(idx, list):
        return ["`indexes` 不是数组"]
    if idx and len(idx) < 6:
        errs.append(f"指数只返回 {len(idx)} 个（正常 7 个）—— 行情源可能部分失败")
    for x in idx:
        pc = x.get("pct")
        if pc is not None and not (-25 <= float(pc) <= 25):
            errs.append(f"指数 `{x.get('name')}` 涨跌幅离谱：{pc}%")
    sim = d.get("sim") or {}
    pct = sim.get("累计pct")
    if pct is not None and not (-90 <= float(pct) <= 500):
        errs.append(f"模拟盘累计收益率离谱：{pct}%")
    return errs


def _check_news(d) -> list[str]:
    errs = []
    if not isinstance(d, dict):
        return ["`/news` 返回不是对象"]
    items = d.get("items") or d.get("news") or []
    if not isinstance(items, list):
        return ["`items` 不是数组"]
    for n in items[:30]:
        if not (n.get("title") or "").strip():
            errs.append("存在标题为空的消息")
            break
        t = (n.get("tier") or "").upper()
        if t and t not in ("S", "A", "B", "C"):
            errs.append(f"消息 tier 非法：{t!r}")
            break
    return errs


def _check_hot_sectors(d) -> list[str]:
    """板块榜：顺带验证**归并口径**（2026-10-07 踩过：申万三级名解析不出 → 归并失效）。"""
    errs = []
    if not isinstance(d, dict):
        return ["`/stats/hot_sectors` 返回不是对象"]
    items = d.get("hot_sectors") or []
    if not isinstance(items, list):
        return ["`hot_sectors` 不是数组"]
    for s in items[:20]:
        if not (s.get("sector") or "").strip():
            errs.append("板块名为空")
            break
    # 🔴 v2.10.111（左总"申万三级全部取消"）：板块名必须在**同花顺两类**（行业 90 + 概念 375）里
    try:
        from src.工具.ths_sector import is_ths_sector
        unresolved = [s["sector"] for s in items
                      if s.get("sector") and not is_ths_sector(s["sector"])]
        if items and len(unresolved) == len(items):
            errs.append(f"全部 {len(items)} 个板块都不在同花顺板块集里 —— "
                        f"板块口径可能断了（样例：{unresolved[:3]}）")
    except Exception:
        pass
    return errs


_PAYLOAD_CHECKS = {
    "/api/v1/board/links?limit=1": _check_board_links,
    "/api/v1/board/summary": _check_summary,
    "/api/v1/news?limit=30&hours=48": _check_news,
    "/api/v1/stats/hot_sectors?limit=20": _check_hot_sectors,
}


def check_api_payload() -> tuple[bool, str, str]:
    """⑫ **关键接口的响应结构 / 值域 / 业务口径**校验（不止看 200）。"""
    problems = []
    for path, fn in _PAYLOAD_CHECKS.items():
        st, obj, err = _get_json(path)
        if st != 200 or obj is None:
            problems.append(f"  · `{path.split('?')[0]}` → {err or '无响应'}")
            continue
        try:
            for e in fn(obj):
                problems.append(f"  · `{path.split('?')[0]}` → {e}")
        except Exception as ex:
            problems.append(f"  · `{path.split('?')[0]}` → 校验器异常 {type(ex).__name__}: {ex}")
    if problems:
        return True, f"{len(problems)} 处响应异常", (
            "接口能返回 200，但**内容不对**（这正是只看 HTTP 状态会漏掉的问题）：\n"
            + "\n".join(problems))
    return False, "", ""


# ══════════════════════════════════════════════════════════════════
# ③ 数据文件：存在 + 可解析 + 内部算得平
# ══════════════════════════════════════════════════════════════════

def check_data_integrity() -> tuple[bool, str, str]:
    """⑬ 关键数据文件健康度 + **内部一致性**（不是"文件在就行"）。"""
    errs = []

    # ① 模拟盘账户：总额必须 = 现金 + 持仓市值
    try:
        p = ROOT / "模拟盘" / "账户状态.json"
        d = json.loads(p.read_text(encoding="utf-8-sig"))
        cash = float(d.get("现金") or 0)
        total = float(d.get("总额") or 0)
        holds = d.get("持仓") or []
        mv = 0.0
        for h in holds:
            code = h.get("code")
            if not code:
                errs.append(f"持仓里有条目缺 `code`（{h}）")
                continue
            if h.get("shares") is None or h.get("buy_price") is None:
                errs.append(f"持仓 `{code}` 缺 shares/buy_price")
                continue
            mv += float(h.get("现价") or h["buy_price"]) * float(h["shares"])
        expect = cash + mv
        if abs(expect - total) > max(1.0, total * 0.005):
            errs.append(f"账户**算不平**：现金 {cash:,.0f} + 持仓市值 {mv:,.0f} = {expect:,.0f}，"
                        f"但文件里 `总额` = {total:,.0f}（差 {abs(expect-total):,.0f}）")
    except FileNotFoundError:
        errs.append("`模拟盘/账户状态.json` 不存在")
    except Exception as e:
        errs.append(f"账户状态读取失败：{type(e).__name__}: {e}")

    # ② 今日快照：可解析 + picks 结构
    for name, key in ((".morning_snapshot.json", "picks"), (".sector_scores.json", "sectors")):
        fp = CFG / name
        if not fp.exists():
            continue                      # 休市/未到点，属正常，不报
        try:
            d = json.loads(fp.read_text(encoding="utf-8-sig"))
        except Exception as e:
            errs.append(f"`{name}` 解析失败（文件损坏）：{type(e).__name__}")
            continue
        rows = d.get(key) or []
        if rows and not isinstance(rows, list):
            errs.append(f"`{name}.{key}` 不是数组")
        for r in (rows[:20] if isinstance(rows, list) else []):
            if not isinstance(r, dict):
                errs.append(f"`{name}.{key}` 里有非对象元素")
                break
            if key == "picks" and not (r.get("code") or "").strip():
                errs.append(f"`{name}` 有候选缺 `code`")
                break
        dt = str(d.get("date") or "")
        if dt and not (len(dt) == 10 and dt[4] == "-" and dt[7] == "-"):
            errs.append(f"`{name}.date` 格式异常：{dt!r}")

    # ③ 看板链路文件：能解析 + 与今天是否匹配
    fp = CFG / ".board_links.json"
    if fp.exists():
        try:
            d = json.loads(fp.read_text(encoding="utf-8-sig"))
            if not (d.get("date") or "").strip():
                errs.append("`.board_links.json` 缺 `date` 字段")
        except Exception as e:
            errs.append(f"`.board_links.json` 解析失败（落盘被截断？）：{type(e).__name__}")

    if errs:
        return True, f"{len(errs)} 处数据异常", "数据层检查发现问题：\n" + "\n".join(f"  · {e}" for e in errs)
    return False, "", ""


# ══════════════════════════════════════════════════════════════════
# ④ 业务口径一致性
# ══════════════════════════════════════════════════════════════════

def check_business_rules() -> tuple[bool, str, str]:
    """⑭ 业务口径：板块归并覆盖率、映射表完整性、定价档枚举。"""
    errs = []
    try:
        # ① 🔴 v2.10.97（2026-10-20 全链路统一同花顺）：检查**同花顺行业表 + 成分股表**
        #    （原"申万三级→一级映射"随申万体系一起废弃）
        try:
            import json as _j
            from pathlib import Path as _P
            # __file__ = 短线AI/src/调度/深度巡检.py → parents[2] = 短线AI/
            _base = _P(__file__).resolve().parents[2]
            _sec = _j.load(open(_base / "src" / "配置" / "ths_sectors.json", encoding="utf-8"))
            _cmp = _j.load(open(_base / "src" / "配置" / "ths_components.json", encoding="utf-8"))
            _n_sec = len(_sec.get("sectors") or {})
            _cmp_s = _cmp.get("sectors") or {}
            _empty = [n for n, v in _cmp_s.items() if not (v.get("stocks"))]
            if _n_sec < 80:
                errs.append(f"同花顺行业仅 **{_n_sec}** 个（应 ~90）—— 行业行情抓取可能失败")
            if not _cmp_s:
                errs.append("同花顺成分股表为空 —— **板块→个股断链**，选股会 0 票")
            elif _empty:
                errs.append(f"成分股表有 **{len(_empty)}** 个空行业（样例：{_empty[:3]}）")
        except Exception as _e:
            errs.append(f"同花顺板块表读取失败：{type(_e).__name__}")
        # ② 🆕 v2.10.111：检查**同花顺概念板块表**（左总"概念+行业两类都要"）
        try:
            import json as _j2
            from pathlib import Path as _P2
            _base2 = _P2(__file__).resolve().parents[2]
            _cn = _j2.load(open(_base2 / "src" / "配置" / "ths_concepts.json", encoding="utf-8"))
            _n_cn = len(_cn.get("concepts") or {})
            if _n_cn < 300:
                errs.append(f"同花顺概念板块仅 **{_n_cn}** 个（应 ~375）—— 概念行情抓取可能失败")
            _cc_path = _base2 / "src" / "配置" / "ths_concept_components.json"
            if _cc_path.exists():
                _cc = _j2.load(open(_cc_path, encoding="utf-8")).get("concepts") or {}
                _done = sum(1 for v in _cc.values() if v.get("stocks") and not v.get("partial"))
                _part = [k for k, v in _cc.items() if v.get("partial")]
                if _part:
                    errs.append(f"概念成分股有 **{len(_part)}** 个被截断（限流，下次任务会重抓）：{_part[:3]}")
                if not _cc:
                    errs.append("概念成分股表为空 —— 概念板块暂时无法「板块→个股」")
                _ = _done
        except Exception:
            pass
    except Exception as e:
        errs.append(f"口径校验异常：{type(e).__name__}: {e}")

    if errs:
        return True, f"{len(errs)} 处口径问题", "业务口径检查发现问题：\n" + "\n".join(f"  · {e}" for e in errs)
    return False, "", ""


# ══════════════════════════════════════════════════════════════════
# 调度分组：探活（5 分钟）/ 校验（20 分钟）
# ══════════════════════════════════════════════════════════════════

LIGHT_CHECKS = [("api_all", check_api_all)]

DEEP_CHECKS = [
    ("api_payload", check_api_payload),
    ("data_integrity", check_data_integrity),
    ("business_rules", check_business_rules),
]


async def run_deep_check(light: bool = False) -> list[dict]:
    """跑一轮深度巡检。`light=True` 只跑探活（可高频）。返回异常项列表。"""
    out: list[dict] = []
    for name, fn in (LIGHT_CHECKS if light else LIGHT_CHECKS + DEEP_CHECKS):
        try:
            bad, title, detail = fn()
            if bad:
                out.append({"key": f"deep_{name}", "title": title, "detail": detail})
        except Exception as e:
            out.append({"key": f"deep_{name}", "title": f"{name} 检查器异常",
                        "detail": f"{type(e).__name__}: {e}"})
    return out
