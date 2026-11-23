"""关键词筛选 —— 初筛前面的那道预判断（零 token）。

位置：采集落库 → **本模块** → AI 初筛（ai_news_filter）
职责：只做两件粗活
  ① 黑名单：标题命中极端利空词 → 直接丢
  ② 白名单：标题或正文命中强利好词 → 才算"有资格"进 AI 初筛
两者都不中 → 丢。**不做任何内容判读**，那是 AI 的事。

判定顺序（顺序不能变）：
  排除短语 → 黑名单(标题) → 白名单(标题+正文) → 都不中则丢

配置（改完立即生效，不用重启）：
  src/配置/关键词_黑名单_利空.txt
  src/配置/关键词_白名单_利好.txt
格式：`# 一、顶层政策` 这种分类标题 + 一行一个词。
"""

from __future__ import annotations

import io
import os
import re
import time
from typing import Iterable

from src.工具.logging_config import get_logger

logger = get_logger(__name__)

_CFG = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))), "配置")
_BLACK_FILE = os.path.join(_CFG, "关键词_黑名单_利空.txt")
_WHITE_FILE = os.path.join(_CFG, "关键词_白名单_利好.txt")

_SEC_RE = re.compile(r"^#\s*[零一二三四五六七八九]、")
_TTL = 60.0
_cache: dict = {"at": 0.0, "black": [], "soft": [], "excl": [], "white": []}


def _parse(path: str) -> dict:
    """解析关键词表：# 零、排除短语 / # 九、软利空 / 其他分类→硬词。"""
    out = {"excl": [], "soft": [], "hard": [], "white": []}
    if not os.path.exists(path):
        logger.warning(f"[关键词] 文件不存在 {path}")
        return out
    mode = None
    is_white = "白名单" in os.path.basename(path)
    for line in io.open(path, encoding="utf-8"):
        s = line.strip()
        if not s:
            continue
        if s.startswith("#"):
            if not _SEC_RE.match(s):
                continue
            if "排除" in s or "例外" in s:
                mode = "excl"
            elif "软利空" in s:
                mode = "soft"
            else:
                mode = "white" if is_white else "hard"
            continue
        if mode:
            out[mode].append(s)
    return out


def load_tables(force: bool = False) -> dict:
    """读两张表（60 秒缓存；force=True 立即重读）。"""
    now = time.time()
    if not force and now - _cache["at"] < _TTL:
        return _cache
    b = _parse(_BLACK_FILE)
    w = _parse(_WHITE_FILE)
    _cache.update({
        "at": now,
        "black": b["hard"], "soft": b["soft"],
        # 🔴 两张表的「排除」语义不同，必须分开存（2026-10-18 修 bug）：
        #   · 黑名单的 excl = **豁免词**（"制止低价倾销"/"反内卷"命中 → 不判利空，放行）
        #   · 白名单的 excl = **丢弃词**（"预计"/"答记者问"命中 → 直接丢）
        #   之前合并成一个 "excl" 当丢弃用，导致「反内卷」「制止低价倾销」这类**利好**标题被误杀。
        "excl_black": b["excl"],
        "excl_white": w["excl"],
        "excl": list(dict.fromkeys(b["excl"] + w["excl"])),   # 兼容老调用
        "white": w["white"],
    })
    return _cache


def _hits(text: str, words: Iterable[str]) -> list[str]:
    return [w for w in words if w in text]


def judge(title: str, content: str = "") -> dict:
    """判一条消息。

    Returns:
        {"verdict": "drop"|"pass", "reason": str, "hits": [...], "soft": [...]}
        · drop  → 不进初筛
        · pass  → 有资格进 AI 初筛
    """
    t = title or ""
    c = content or ""
    tb = load_tables()

    # ① 排除短语（只看标题：正文里"预计/有望"满地都是）
    h = _hits(t, tb.get("excl_white", []))
    if h:
        return {"verdict": "drop", "reason": "excl", "hits": h, "soft": []}

    # ② 黑名单（只看标题）；先过「豁免词」——"制止低价倾销"/"反内卷"里的利空词不算利空
    if not _hits(t, tb.get("excl_black", [])):
        h = _hits(t, tb["black"])
        if h:
            return {"verdict": "drop", "reason": "black", "hits": h, "soft": []}

    # ③ 白名单（标题 + 正文）—— 正文是硬要求，别只读标题
    #    v2.10.63：区分命中位置。标题命中=硬命中（A 级），只有正文命中=B 级。
    #    为什么分：正文补到 600~900 字后，长文章几乎必然含某个白名单词
    #    （实测「演唱会经济」「最强地级市为何死磕制造业」都因正文命中进来）。
    ht = _hits(t, tb["white"])
    hb = _hits(c, tb["white"])
    if ht or hb:
        soft = _hits(t + " " + c, tb["soft"])
        return {"verdict": "pass", "reason": "white",
                "hits": list(dict.fromkeys(ht + hb)),
                "where": "title" if ht else "body",
                "title_hits": ht, "body_hits": hb, "soft": soft}

    return {"verdict": "drop", "reason": "no_kw", "hits": [], "soft": []}


# ══ 宽松模式用的「信号词」：只要标题或正文出现任意一个，就说明这条消息有事发生 ══
# 用途：宽松模式不用白名单当准入，只用它挡「完全没事的空壳」（纯外盘数据/纯播报/纯评论）。
# 为什么宽：2026-10-18 回测证明，白名单准入会漏掉 95% 的大涨机会（12.6% vs 12.6% 零增益）。
SIGNAL = [
    # 政策动作
    "印发", "发布", "出台", "下发", "批复", "核准", "批准", "施行", "实施", "落地",
    "部署", "启动", "试点", "征求", "规划", "方案", "办法", "细则", "条例", "标准",
    "目录", "清单", "通知", "意见", "指导", "补贴", "专项", "降准", "降息", "关税",
    "准入", "许可", "配额", "管制", "限制出口", "禁止出口", "豁免",
    # 供需与价格
    "涨价", "提价", "降价", "上调", "下调", "涨价函", "报价", "供需", "缺口",
    "限产", "减产", "增产", "扩产", "复产", "去产能", "反内卷", "自律",
    "供不应求", "满产", "缺货", "库存新低", "库存降至",
    # 经营动作
    "中标", "签约", "签订", "订单", "合同", "交付", "投产", "量产", "下线",
    "突破", "流片", "获批", "认证", "定点", "收购", "重组", "分拆", "增持",
    "回购", "股权激励", "分红", "业绩", "预增", "预盈", "扭亏", "超预期",
    # 利空（也是信号，交给 AI 判）
    "减持", "立案", "调查", "处罚", "违规", "退市", "亏损", "预亏", "计提",
    "违约", "诉讼", "停产", "召回", "事故", "爆炸", "起火",
    # 事件/主题
    "定档", "开幕", "举办", "峰会", "论坛", "展会", "赛事", "开工", "并网", "封关",
]


def has_signal(title: str, content: str = "") -> bool:
    """有没有任何"事情发生"的迹象。没信号 = 空壳，宽松模式下丢。"""
    t = title or ""
    c = content or ""
    # 纯数据播报（EIA/统计口径）：带"前值"且没有白名单词 → 这是行情数字，不是消息
    if any(w in t for w in ("前值", "公布值", "预期值")):
        return False
    for w in SIGNAL:
        if w in t or w in c:
            return True
    return False


def _text(it, key: str) -> str:
    """兼容三种写法：NewsItem 对象 / dict / sqlite3.Row。"""
    if it is None:
        return ""
    if isinstance(it, dict):
        return it.get(key) or ""
    try:
        v = it[key]          # sqlite3.Row
        return v or ""
    except Exception:
        return getattr(it, key, "") or ""


def _lcs(a: str, b: str) -> int:
    """最长公共子串长度（标题短，DP 够快）。"""
    if not a or not b:
        return 0
    prev = [0] * (len(b) + 1)
    best = 0
    for i in range(1, len(a) + 1):
        cur = [0] * (len(b) + 1)
        ai = a[i - 1]
        for j in range(1, len(b) + 1):
            if ai == b[j - 1]:
                cur[j] = prev[j - 1] + 1
                if cur[j] > best:
                    best = cur[j]
        prev = cur
    return best


_LCS_MIN = 8          # 共享 8 个连续汉字 = 同一件事
_KW_TOP = 12          # 标题前 12 字更干净（去掉"【】｜"等）


def _norm_t(t: str) -> str:
    return re.sub(r"[^\u4e00-\u9fa5A-Za-z0-9]", "", t or "")


def dedup_events(rows: list, hits_of=None) -> tuple[list, dict]:
    """事件级去重：同一件事的多条播报只留信息最全（正文最长）的一条。

    为什么需要（2026-10-17 实测）：关键词筛出 102 条，其中「禁止出口目录」11 条、
    「城镇供热三年行动」2 条、「电影+体育」3 条 —— 人工看全是重复，白费眼力。

    算法：**按命中词分组** → 组内两两算**最长公共子串**，≥8 字判同一事件。
    （3-gram Jaccard 合不住：改写过的标题相似度不够；LCS 抓的是"禁止出口限制出口技术目录"
      这种核心实体串。）
    """
    if not rows:
        return [], {"in": 0, "out": 0, "merged": 0}

    def tget(r):
        return _text(r, "title")

    def cget(r):
        return _text(r, "content")

    # 1) 每条算命中词（没传就现算）
    if hits_of is None:
        hits_of = {}
        for r in rows:
            hits_of[id(r)] = judge(tget(r), cget(r)).get("hits") or []

    # 2) 按命中词分组（一条进多组，用并查集合并）
    parent = {i: i for i in range(len(rows))}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    by_kw = {}
    for i, r in enumerate(rows):
        for w in hits_of.get(id(r)) or []:
            by_kw.setdefault(w, []).append(i)

    for idxs in by_kw.values():
        if len(idxs) < 2 or len(idxs) > 80:      # 太大说明词太泛，跳过
            continue
        for x in range(len(idxs)):
            for y in range(x + 1, len(idxs)):
                a, b = idxs[x], idxs[y]
                if find(a) == find(b):
                    continue
                if _lcs(_norm_t(tget(rows[a])), _norm_t(tget(rows[b]))) >= _LCS_MIN:
                    union(a, b)

    # 3) 每组留正文最长的那条
    groups = {}
    for i in range(len(rows)):
        groups.setdefault(find(i), []).append(i)
    keep = []
    for idxs in groups.values():
        best = max(idxs, key=lambda i: len(cget(rows[i])))
        keep.append((best, len(idxs)))
    keep.sort()
    out = [rows[i] for i, _ in keep]
    merged = len(rows) - len(out)
    return out, {"in": len(rows), "out": len(out), "merged": merged}


def judge_loose(title: str, content: str = "") -> dict:
    """宽松判定（2026-10-18 左总定："只挡绝对利空和垃圾，其余交给 AI"）。

    挡三样：① 排除短语 ② 黑名单（退市/立案/亏损这类绝对利空）③ **完全没信号的空壳**
    其余全放。白名单只用来打标记和排序，**不再决定去留**。
    依据：白名单准入实测 12.6% vs 12.6% 零增益，会漏掉 95% 的大涨机会。
    """
    t = title or ""
    c = content or ""
    tb = load_tables()
    h = _hits(t, tb.get("excl_white", []))
    if h:
        return {"verdict": "drop", "reason": "excl", "hits": h, "where": ""}
    if not _hits(t, tb.get("excl_black", [])):
        h = _hits(t, tb["black"])
        if h:
            return {"verdict": "drop", "reason": "black", "hits": h, "where": ""}
    if not has_signal(t, c):
        return {"verdict": "drop", "reason": "no_signal", "hits": [], "where": ""}
    ht = _hits(t, tb["white"])
    hb = _hits(c, tb["white"])
    return {"verdict": "pass", "reason": "signal",
            "hits": list(dict.fromkeys(ht + hb)),
            "title_hits": ht, "body_hits": hb,
            "where": "title" if ht else ("body" if hb else "none")}


def pre_filter(items: list, dedup: bool = True, mode: str = "strict") -> tuple[list, dict]:
    """批量预筛。mode="strict"=白名单准入（省成本，会漏）；"loose"=只挡利空+空壳（不漏）。"""
    """批量预筛。返回 (通过的 items, 统计)。

    dedup=True（默认）：通过的消息再做**事件级去重**，同一件事只留正文最长的一条。
    """
    passed, stat = [], {"in": len(items), "out": 0, "drop_excl": 0,
                        "drop_black": 0, "drop_no_kw": 0, "drop_no_signal": 0,
                        "soft": 0, "merged": 0, "kw_title": 0, "kw_body": 0}
    jf = judge_loose if mode == "loose" else judge
    for it in items:
        r = jf(_text(it, "title"), _text(it, "content"))
        if r["verdict"] == "pass":
            passed.append(it)
            stat["out"] += 1
            if r.get("where") == "title":
                stat["kw_title"] += 1
            elif r.get("where") == "body":
                stat["kw_body"] += 1
            if r.get("soft"):
                stat["soft"] += 1
        else:
            stat[f"drop_{r['reason']}"] = stat.get(f"drop_{r['reason']}", 0) + 1
    if dedup and len(passed) > 1:
        passed, dd = dedup_events(passed)
        stat["merged"] = dd["merged"]
        stat["out"] = len(passed)
    stat["mode"] = mode
    return passed, stat


def stats_line(stat: dict) -> str:
    return (f"关键词筛选 {stat['in']} → {stat['out']} 条"
            f"（标题命中 {stat.get('kw_title', 0)}｜仅正文命中 {stat.get('kw_body', 0)}"
            f"｜排除短语 {stat.get('drop_excl', 0)}｜黑名单 {stat.get('drop_black', 0)}"
            f"｜无利好词 {stat.get('drop_no_kw', 0)}｜软利空降权 {stat.get('soft', 0)}"
            f"｜同事件合并 {stat.get('merged', 0)}）")
