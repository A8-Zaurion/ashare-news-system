"""
AI 初筛（v2.10.72）— 第2层漏斗：**一个问题是/否 + 双跑取交集**。

【现行口径（2026-10-18 左总定案）】
  问题只有一个：「读完这条消息，你能明确说出哪个 A 股板块会涨吗？」→ 只答 0/1。
  提示词：`配置/初筛提示词_单问.txt`（每次判读前重读，改完立即生效、不用重启）
  输出：{"keep":[0,3,7]} —— 纯整数编号，**无理由、无分数**（挤掉"编理由"的空间）

【链路】
  35 源入库 → 新闻源白名单 → 标题指纹去重 → **全量**进 AI（单问，120 条/批，4 并发）
    → 两遍取交集 → 规则分排序 → 同事件合并 → 落盘看板（左总人工筛）

【开关（都在下面常量区，改完需重启）】
  _KW_ENABLED    = False  关键词层整体停用（词表还在，改 True 恢复）
  _DOUBLE_RUN    = True   全量+增量都跑两遍取交集
  _SEVEN_GATE    = False  七问闸门停用（单问输出没有 q 字段）
  _GATE2_ENABLED = False  两关制停用
  _PROMPT_FILE   初筛提示词_单问.txt

【实测（2026-10-18，40 天 / 2400 条采样、1683 条可算收益）】
  · 通过率 **3.2%**：2000 条/天 → **60~80 条/天**
  · 当日板块超额 **−0.02pp（t=−0.10，无 alpha）** —— 消息层只负责"缩范围"，不负责选股
  · 大跌日 +0.60pp(t=1.96)｜震荡日 −0.16pp｜大涨日 −0.31pp（只在跌市有效）
  · 两遍不一致的条目 −0.53pp(t=−2.10) ⇒ 双跑砍的是水；
    但生产同模型 temperature=0 两遍几乎 100% 一致（实测 120 条 / 105 条均完全相同）

【历史（别再信旧描述；旧判据的实测见 桌面/七问硬门_隐患清单.txt）】
  v6 标尺（五铁律+五正类+0-100 分）→ v9 七问 → v10 关键词硬门 → v2.10.71 单问。
  结论：**形式检查（政策数值 / 核心环节 / 汇总盘点）不产生超额，方向判断才产生超额。**
"""
import time
from typing import Any

from src.工具.logging_config import get_logger

logger = get_logger(__name__)

# 初筛上限（第3层能承受的深读量 × 余量）
# 🔴 v2.10.51（2026-10-15 左总定案）：**不再"挑够 60 条"** —— 改用「初筛标尺 v6」**逐条浅读、
#   符合就留**（不设条数配额）。实测真货日均只 ~14 条，60 条配额根本填不满 ⇒ 旧 prompt 的
#   "尽量挑够"会硬凑（掺水：公司消息 21% + 行情播报 10% + 机构观点 5%，效应≈0）。
#   60 → 200：200 只是**安全上限**（防极端日整段输出过长被截断）。
#   ⚠️ 2026-10-18 现状：单问模式通过率 ~3.2%，2000 条/天 → **60~90 条/天**（远达不到 200）。
# 📊 回测依据（24 天 / 8796 条，全池 keep vs miss）：v5 +1.16pp(t=1.02) → **v6 +2.16pp(t=1.83)**，
#   置换检验 p=0.0130；v6 新增类 +2.99pp。详见《回测结论汇总》第五十七节·补充五/六。
#   清单：《回测/初筛v6_清单_补齐版.txt》（prompt 内嵌精简版）。
# 🔴 v2.10.87（2026-10-19 切换召回版判据）：**200 → 500**
#   召回版每天留 340~360 条（旧判据只有 60~170），双跑取交集后仍在 300 上下。
#   200 会在 `picked = picked[:limit]` 处**硬截断**，把一半以上的结果直接砍掉
#   ——而且是按规则分降序截的，低分的那些正是"能说出板块但把握不大"的，违背召回初衷。
#   500 只是安全上限（防极端日失控），正常日远达不到。
FILTER_LIMIT = 500

# 批量大小 —— ⚠️ v2.9.35 起**已废弃**（不再分批，改为一次喂完走全局挑选，见下方说明）。
# 保留常量仅为兼容历史引用/文档；改初筛行为请看 `_SINGLE_PASS_MAX`。
BATCH_SIZE = 50

# v2.7.46：涨停/跌停盘中播报直接排除（规则层硬拦，不依赖 AI）
# 用户"涨停/跌停消息对选股没用"——涨停追不进、跌停是风险；这些是"XX概念涨停/涨停潮"盘中播报
# 即使摘要夹带行业催化（赛富时涨21%/氩气涨价），股价已大涨=已反映，不该进初筛选股
LIMIT_BLOCK_KW = [
    "涨停", "跌停", "涨停潮", "跌停潮", "连板", "封板", "炸板",
    "涨停板", "跌停板", "一字涨停", "涨停股", "跌停股", "20cm涨停",
]

# v2.10.55：**汇总/复盘类**直接丢（v6 标尺铁律②"收评/早评/复盘"本来就该丢，但 AI 会漏）。
# 起因（2026-10-17 实测）："金十数据整理：昨日今晨重要新闻汇总"被规则分打到 88 分、
#   排进了前 2 —— 它只是**别人消息的集合**，不是单一事件，不该占榜单位置。
DIGEST_KW = [
    "汇总", "盘点", "一览", "速览", "要闻", "早报", "晚报", "早餐",
    "复盘", "收评", "早评", "午评", "收盘快照", "今晨重要新闻", "隔夜要闻", "一周要闻",
    "重要新闻汇总", "财经日历",
]

_cache: dict[str, Any] = {"ts": 0, "data": None, "key": "", "board": None}
_CACHE_TTL = 1800  # 30分钟，同窗口不重复烧钱

# ══ v2.10.55（2026-10-17 左总"B 给分排序 + A 同事件合并"）══
# A. 同事件合并：不同源改写标题（"两部门发文开展X" vs "两部门：支持X"）指纹抓不住，
#    导致看板同一件事出现 2~6 遍。实测 2026-10-17 入选 53 条 → 聚类后 36 个事件（冗余 32%）。
#    阈值实测：0.55~0.65 效果一致（冗余 22%），0.45 会误合 ⇒ 取 0.60 保守值。
_DEDUP_JACCARD = 0.60

# v2.10.57（左总"至少要有90%以上"）：看板三档
#   high = 两遍都留 且 规则分 ≥70  → ~2.2 条/天，实测精度 ~88%（抽 8 条 7 真）
#   mid  = 两遍都留 且 规则分 <70  → ~6 条/天，精度 ~67%
#   low  = 仅一遍留                → ~1 条/天，精度 ~20%（当备选，别当真）
_TIER_HIGH_SCORE = 70

# ── B. 重要度分（**规则版**，免费 / 稳定 / 可解释）────────────────────────────
# 🔴 为什么不用 AI 打绝对分：2026-10-17 实测 AI 给 58 条打分，
#    **64% 挤在 60-69**（AI 不敢拉开差距）⇒ 排序等于没排。改用规则分后分布 37~86，区分度够。
# ⚠️ 2026-10-18：单问模式**没有 AI 分**（输出只有编号）。
# `ai_scores` 字段现在实际存的是**规则分 / importance×10**，前端不读它 —— 属历史遗留死字段。
_SCORE_TOP_ORG = [
    "国务院", "国常会", "中共中央", "总书记", "中央经济工作", "中央政治局",
    "国家发改委", "国家发展改革委", "工信部", "工业和信息化部", "财政部", "央行", "人民银行",
    "证监会", "商务部", "科技部", "国家能源局", "生态环境部", "住建部", "交通运输部",
    "农业农村部", "国家数据局", "国家电影局", "体育总局", "文旅部", "文化和旅游部",
    "教育部", "卫健委", "自然资源部", "水利部", "应急管理部", "市场监管总局", "海关总署",
    "税务总局", "民航局", "国家铁路局", "国家医保局", "国家网信办", "国家能源委",
]
_SCORE_INDUSTRY = [
    "强制性", "全行业", "全国", "国标", "行业标准", "准入", "禁止出口", "限制出口",
    "出口管制", "反倾销", "限量", "配额", "涨价", "提价", "短缺", "缺货", "供不应求",
    "限产", "停产", "复产", "保供", "重组", "并购",
]
# v2.10.56（2026-10-17 左总"浅读能精准理解并打分吗"）：规则分补两档 ——
#   🔴 毛病 1：原来只认"中国部委词" ⇒ "霍尔木兹海峡商船遇袭推高油价""中国储能产业出海"
#     这种**国际地缘 / 产业级事件**只得 37~40 分（被压在末尾），明显不对。
#   ⇒ 新增"国际地缘"+"产业展会"两档。
_SCORE_GEO = [
    "霍尔木兹", "地缘", "制裁", "禁运", "断供", "战争", "军事冲突", "袭击", "封锁",
    "OPEC", "减产协议", "原油", "油价", "天然气", "稀土", "锂矿", "铜价", "铀",
    "红海", "苏伊士", "马六甲", "台海", "关税", "反倾销", "出口禁令",
]
_SCORE_INDUSTRY_EVENT = [
    "储能大会", "产业大会", "博览会", "广交会", "行业大会", "峰会", "论坛",
    "首发", "首台", "首套", "首个", "量产", "商运", "商业化", "投产", "开工",
    "出海", "出口爆发", "订单爆发", "满产", "排产",
]
# 🔴 毛病 2：原来"国常会：人工智能是影响未来发展的关键变量"（27 字纯表态）也给 74 分，
#   跟"商务部拟修订《禁止出口限制出口技术目录》"（有文件名、有 40 项技术）同档。
#   ⇒ 用"**信息量**"区分：标题含《》/数字 = 有实质；标题很短且啥都没有 = 纯表态，降权。
#   ⚠️ 但"短标题 ≠ 空话"（"霍尔木兹海峡商船遇袭推高油价" 26 字，其实是重大地缘事件）
#      ⇒ 只有**没命中任何实质词**（机构/全行业/地缘/产业事件）时才判空话。
_SCORE_EMPTY_TALK = [
    "关键变量", "重要指示", "重要论述", "作出部署", "提出要求", "强调要", "指出要",
    "表示要", "进一步", "持续深化", "不断拓展", "高度重视",
]
# 政策文件类组合词（比"方案"单字准，避免所有政府消息都加分）
_SCORE_POLICY_DOC = [
    "行动方案", "三年行动", "专项规划", "试点方案", "实施方案", "实施意见", "管理办法",
    "指导目录", "产业规划", "行动纲要", "若干措施", "工作要点", "行动计划",
]


def _field(obj, key, default=None):
    """统一取值：兼容 dict / sqlite3.Row / ORM 对象（Row 不支持 getattr）。"""
    try:
        if isinstance(obj, dict):
            return obj.get(key, default)
        _keys = getattr(obj, "keys", None)
        if callable(_keys):
            try:
                if key in obj.keys():
                    return obj[key]
            except Exception:
                pass
        return getattr(obj, key, default)
    except Exception:
        return default


def _rule_score(item) -> int:
    """消息重要度分 0-100（规则版）。

    ⚠️ **这不是"理解"，是"认词 + 信息量计分"** —— 初筛只喂标题 60 字 + 摘要 60 字，
    AI 浅读判得准"留/丢"，但判不出精细差别（实测 AI 打绝对分 64% 挤在 60-69）。
    所以分数只做**排序参考**，方向可信、绝对值别当真。

    加分明细：基础 30 ︱ 顶层机构 +22 ︱ 全行业词 +15 ︱ `cat:政策` +12
    ︱ 板块覆盖数×3（上限12）︱ importance×1.5（上限15）
    ︱ 国际地缘词 +12 ︱ 产业事件/展会词 +8 ︱ 有《》或数字 +5（信息量）
    减分：纯表态（标题 <28 字且无《》、无数字，或含"关键变量/强调要"等空话）-10
    """
    import json as _j
    import re as _re
    title = str(_field(item, "title", "") or "")
    content = str(_field(item, "content", "") or "")[:120]
    tags = _field(item, "tags", None) or []
    if isinstance(tags, str):
        try:
            tags = _j.loads(tags)
        except Exception:
            tags = []
    if not isinstance(tags, list):
        tags = []

    t = title + content
    s = 30
    _hit_org = any(k in t for k in _SCORE_TOP_ORG)
    _hit_ind = any(k in t for k in _SCORE_INDUSTRY)
    _hit_geo = any(k in t for k in _SCORE_GEO)
    _hit_evt = any(k in t for k in _SCORE_INDUSTRY_EVENT)
    _hit_doc = any(k in t for k in _SCORE_POLICY_DOC)
    if _hit_org:
        s += 22
    if _hit_ind:
        s += 15
    if _hit_doc:
        s += 8                                   # v2.10.56：政策文件类（三年行动/专项规划…）
    if "cat:政策" in tags:
        s += 12
    nsec = sum(1 for x in tags if str(x).startswith("sector:"))
    s += min(12, nsec * 3)
    try:
        imp = int(_field(item, "importance", 5) or 5)
    except (TypeError, ValueError):
        imp = 5
    s += min(15, int(imp * 1.5))

    # v2.10.56：国际地缘 / 产业事件（原来这些只有 37~40 分，被压在末尾）
    if _hit_geo:
        s += 12
    if _hit_evt:
        s += 8

    # v2.10.56：信息量 —— 有书名号/有数字 ⇒ 有具体文件或数据，是"实"的
    _has_detail = ("《" in title) or bool(_re.search(r"\d", title))
    if _has_detail:
        s += 5
    # 纯表态：**必须先确认它没命中任何实质词**，否则短标题会被误杀
    #（"霍尔木兹海峡商船遇袭推高油价" 26 字，是重大地缘事件，不能当空话）
    _substance = _hit_org or _hit_ind or _hit_geo or _hit_evt or _hit_doc
    if not _substance:
        if (len(title) < 28 and not _has_detail) or any(k in title for k in _SCORE_EMPTY_TALK):
            s -= 10

    # 兜底：汇总/复盘类降权（正常已被入口硬拦，这里防漏网）
    if any(k in title for k in DIGEST_KW):
        s -= 30
    return max(0, min(100, s))


# 🔴🔴 v2.10.68（2026-10-18 09:50 左总"不要分数，就AI判读，Q1到Q7逐个筛，不过就pass"）
#   **两关制**（实测依据见 桌面/七问硬门_隐患清单.txt 十三节）：
#     第一关 二分类（全量）：只问"这算不算利好" → 600 条留 26 条（4.3%），超额 +0.92pp、跑赢 77%
#     第二关 逐问短路（只对第一关留下的几条~几十条）：Q1→Q7，遇否即停
#   ⚠️ v2.10.70（2026-10-18 10:10）七问改成"方向优先"后实测（400 条 / 209 条可算）：
#      仅 Q1（利好方向）→ 14 条，跑赢 64%，超额 +0.73pp  ← 唯一有效
#      仅 Q4（覆盖板块）→ 21 条，跑赢 57%，超额 +0.43pp
#      Q2/Q3/Q5/Q6/Q7 单关全部 ≤0 超额；**七问全过只剩 1 条**（不可用）
#   ⇒ **淘汰位只留 Q1**，其余六问照判照存 q、不参与淘汰。要全过改 `_SEVEN_GATE_SKIP = ()`。
#   AI 不再打分（score 全废），排序用程序规则分 `_rule_score`。
_PROMPT_FILE = "初筛提示词_单问.txt"          # v2.10.71：**只问一个问题**（左总 10-18 10:15）
#   "这条消息对 A 股某个板块 1-3 天内算不算利好？" —— 只答是/否，不打分不写理由。
#   实测（同批 200 条/121 可算）：二分类 9 条 跑赢 89% 超额 +1.36pp（t=3.33）；
#   Q1 交易员版 10 条 跑赢 80% +1.02pp。七问其余六问无增量（全过只剩 1 条）。
#   七问版提示词保留在 `初筛提示词_七问_是否.txt`，改 _PROMPT_FILE 即可切回。
# 🔴 2026-10-18：**内置兜底改成单问版**。
#   原来 `_load_prompt()` 文件读失败时回退 `_SYS_PROMPT_V6`（v6 老标尺）→ 会静默换判据、
#   连输出格式都变（picks+score），排查极难。现在回退到这里，口径与文件版一致。
_SYS_PROMPT_SINGLE = (
    "你是 A 股短线交易员。每条消息只回答一个问题：\n"
    "读完这条消息，你能明确说出**哪个 A 股板块会涨**吗？\n"
    "· 能说出具体板块（半导体/光伏/航运/煤炭/券商/军工/锂电…）→ 写进 keep\n"
    "· 说不出来 → 不写\n"
    "🔴 不许用『宏观』『政策利好』『相关板块』糊过去，必须叫出一个板块名。\n"
    "🔴 已经涨了的播报（板块走高/拉升/涨停/涨幅居前/盘中速报/异动）一律不写。\n"
    "说不出来的：单公司消息、行情播报、机构观点、纯表态/会议/调研、例行汇总、\n"
    "利空（处罚/立案/事故/召回/保供增产/对华关税/反倾销/制裁）、跟 A 股无关、太宏观、正文太短。\n"
    "纪律：只看正文，禁止外部知识，禁止编造；拿不准 → 不写。\n"
    '输出严格 JSON：{"keep":[0,3,7]}（批内编号，不要理由、不要分数）'
)

_PROMPT2_FILE = "初筛提示词_二关_逐问.txt"     # 第二关：Q1→Q7 逐问短路
_GATE2_ENABLED = False                         # v2.10.69：七问一次判完，不再要第二关


def _load_prompt() -> str:
    """读 `配置/<_PROMPT_FILE>`（现为 `初筛提示词_单问.txt`）—— 初筛的判定标准。

    🔴 v2.10.61（2026-10-17 左总"专门做一个文本文档写 AI 的提示词，每次选消息之前都要读"）：
       **每次判读前重新读文件**（不是模块加载时读一次）⇒ 左总改完 txt **立即生效**，
       不用改代码、不用重启服务。
    ⚠️ 文件缺失/为空/太短（<200 字）→ 回退内置 `_SYS_PROMPT_SINGLE`（防崩，口径一致）。
    """
    try:
        from pathlib import Path as _P
        f = _P(__file__).resolve().parent.parent.parent / "配置" / _PROMPT_FILE
        if f.exists():
            s = f.read_text(encoding="utf-8").strip()
            if len(s) >= 200:
                return s
            logger.error(f"初筛提示词文件太短（{len(s)} 字）→ 用内置单问兜底，请检查 {_PROMPT_FILE}")
    except Exception as e:
        logger.warning(f"读初筛提示词失败（用内置单问兜底）: {e}")
    return _SYS_PROMPT_SINGLE


def _load_prompt2() -> str:
    """读第二关（逐问短路）提示词。缺失/太短 → 返回空串（第二关自动跳过）。"""
    try:
        from pathlib import Path as _P
        f = _P(__file__).resolve().parent.parent.parent / "配置" / _PROMPT2_FILE
        if f.exists():
            t = f.read_text(encoding="utf-8").strip()
            if len(t) >= 100:
                return t
            logger.warning(f"第二关提示词太短（{len(t)} 字）→ 跳过第二关")
    except Exception as e:
        logger.warning(f"读第二关提示词失败（跳过第二关）: {e}")
    return ""


def _imp_of(row) -> int:
    """取 importance（sqlite3.Row 没有 .get，dict 才有 —— 2026-10-18 踩过）"""
    for _get in (lambda: row["importance"], lambda: row.get("importance"),
                 lambda: getattr(row, "importance", None)):
        try:
            v = _get()
            if v is not None:
                return int(v)
        except Exception:
            continue
    return 5


def _parse_keep_idx(resp, n: int) -> set:
    """从一次 AI 返回里解析出 kept 的**批内索引**集合。

    兼容四种输出格式（prompt 换过好几版，都别删 —— 换回旧 prompt 时还要用）：
      · {"keep":[0,3,7]}              ← v2.10.71 单问（现行）
      · {"keep":[{"i":0,"w":"…"}]}    ← v2.10.68 二分类
      · {"v":[{"i":0,"q":"1111111"}]} ← v2.10.69 七问（过七问闸门）
      · {"picks":[{"index":0,…}]}     ← v6 老格式
    """
    if not isinstance(resp, dict):
        return set()
    out: set = set()

    _keep = resp.get("keep")
    if _keep is not None:
        for p in _keep:
            try:
                if isinstance(p, bool):
                    continue
                if isinstance(p, (int, float)):
                    idx = int(p)
                elif isinstance(p, str) and p.strip().lstrip("-").isdigit():
                    idx = int(p.strip())
                else:
                    idx = int(str(p.get("i", p.get("index", ""))).strip())
            except (TypeError, ValueError, AttributeError):
                continue
            if 0 <= idx < n:
                out.add(idx)
        return out

    _v = resp.get("v")
    if _v is not None:
        for p in _v:
            try:
                idx = int(str(p.get("i", p.get("index", ""))).strip())
            except (TypeError, ValueError, AttributeError):
                continue
            if not (0 <= idx < n):
                continue
            q = str(p.get("q", "") or "").strip()
            if len(q) != 7 or set(q) - {"0", "1"}:
                q = "0000000"
            if _SEVEN_GATE and not seven_gate_ok({"q": q}):
                continue
            out.add(idx)
        return out

    for p in (resp.get("picks") or []):
        try:
            idx = int(str(p.get("index", "")).strip())
        except (TypeError, ValueError):
            continue
        if 0 <= idx < n:
            out.add(idx)
    return out


def _ts_of(row) -> float:
    """增量排序用：取 published_at 的时间戳（容错，取不到给 0）。"""
    try:
        from datetime import datetime as _dt
        s = str(_field(row, "published_at", "") or "")
        if not s:
            return 0.0
        return _dt.fromisoformat(s.replace("Z", "")).timestamp()
    except Exception:
        return 0.0


def _norm_score(v) -> int:
    """把 AI 返回的 score 归一化到 0-100（缺失/非法 → 60 分中性值）。"""
    try:
        n = int(float(str(v).strip()))
    except (TypeError, ValueError):
        return 60
    return max(0, min(100, n))


def _title_grams(t: str) -> set:
    """标题 3-gram 集合（去空白标点后）。"""
    import re
    s = re.sub(r"[\s\W_]+", "", t or "")
    if not s:
        return set()
    n = 3
    return {s[i:i + n] for i in range(max(1, len(s) - n + 1))}


def _title_anchors(t: str) -> set:
    """标题**实体锚**：书名号《》/ 引号“”里的长串（≥4/6 字）。

    为什么要它（2026-10-17 实测）：政策类消息的核心就是"文件/行动名"，
    不同源改写标题后 3-gram 相似度会掉到 0.3 以下（如"商务部、科技部拟修订《…目录》 增列…"
    vs"《…目录》拟新增技术的范围有哪些？商务部回应"）⇒ 3-gram 抓不住。
    但书名号里的实体**完全一致** ⇒ 用实体锚判定，实测把"禁止出口目录"6 条并成 1 组。
    """
    import re
    t = t or ""
    out = set()
    for m in re.findall(r"《([^》]{4,40})》", t):
        out.add(m.strip())
    for m in re.findall(r"[“\"]([^”\"]{6,40})[”\"]", t):
        out.add(m.strip())
    return out


def _dedup_events(rows: list) -> tuple:
    """同事件合并（v2.10.55 A）。

    rows: [{"id":…, "title":…, "score":…}]（调用方已按分数降序传入）
    返回 (keep_ids, merged)，merged[keep_id] = [被合并掉的 id…]

    ⚠️ 只影响**看板展示**（.filtered_news.json），**不影响选股**（选股用 picked 列表）。
    判同一事件：① 标题 3-gram Jaccard ≥ 0.60  ② 或 共享书名号/引号里的实体锚（文件/行动名一致）。
    组内保留"分数最高 → 标题最长（信息最全）"的那条。
    """
    if not rows:
        return [], {}
    G = [_title_grams(r.get("title") or "") for r in rows]
    A = [_title_anchors(r.get("title") or "") for r in rows]
    n = len(rows)
    par = list(range(n))

    def find(x):
        while par[x] != x:
            par[x] = par[par[x]]
            x = par[x]
        return x

    for i in range(n):
        if not G[i] and not A[i]:
            continue
        for j in range(i + 1, n):
            same = False
            if G[i] and G[j]:
                inter = len(G[i] & G[j])
                if inter and inter / len(G[i] | G[j]) >= _DEDUP_JACCARD:
                    same = True
            if not same and A[i] and A[j] and (A[i] & A[j]):
                same = True
            if same:
                ri, rj = find(i), find(j)
                if ri != rj:
                    par[ri] = rj

    groups: dict = {}
    for i in range(n):
        groups.setdefault(find(i), []).append(i)

    keep_ids: list = []
    merged: dict = {}
    for members in groups.values():
        if len(members) == 1:
            _id = str(rows[members[0]].get("id") or "")
            if _id:
                keep_ids.append(_id)
            continue
        best = max(members, key=lambda i: (rows[i].get("score") or 0, len(rows[i].get("title") or "")))
        bid = str(rows[best].get("id") or "")
        if not bid:
            continue
        keep_ids.append(bid)
        drops = [str(rows[i]["id"]) for i in members if i != best and rows[i].get("id")]
        if drops:
            merged[bid] = drops
    return keep_ids, merged


def _persist_filtered(selected: list, scores: dict | None = None, tiers: dict | None = None,
                      ai_sectors: dict | None = None) -> None:
    """初筛成功后落盘选中消息 ID（v2.7.36）。

    消息看板（news_board）只读此文件显示"AI初筛后的好消息"，不再显示全量消息。
    文件含当天日期，跨天自动失效；写失败静默降级（不影响选股）。
    只在 9:00/9:30 推送跑初筛时写入——看板本身不触发（v2.7.35 原则）。

    v2.10.55：`scores` = **规则分**（`_rule_score`，看板按它降序）。
    ⚠️ 2026-10-18：`ai_scores` **已名不副实** —— 单问没有 AI 分，这里实际写的是规则分/
       importance×10，且前端从不读它（只落盘 + 增量合并时读回）。保留只为兼容旧文件。
    `merged` = 同事件合并（去冗余）。
    v2.10.57：`tiers` = 三档（high/mid/low，左总按档看）。
    v2.10.59：`ai_sectors` = **AI 判为利好之后才打的板块标签**（{id: [板块名…]}）。
              与采集层 `tags` 里的 `sector:` 是两回事——那个是词表打的、只当参考。
    """
    try:
        import json
        from datetime import date
        from pathlib import Path

        f = Path(__file__).resolve().parent.parent.parent / "配置" / ".filtered_news.json"
        today = date.today().isoformat()

        rows = []
        ai_sc: dict = {}
        tier_map: dict = {}
        for it in selected:
            sid = str(_field(it, "id", "") or "")
            if not sid:
                continue
            rows.append({
                "id": sid,
                "title": str(_field(it, "title", "") or ""),
                "score": _rule_score(it),
            })
            if scores and sid in scores:
                ai_sc[sid] = _norm_score(scores[sid])
            if tiers and sid in tiers:
                tier_map[sid] = tiers[sid]
        if not rows:
            return

        rows.sort(key=lambda x: -x["score"])          # 看板默认按分数降序
        keep_ids, merged = _dedup_events(rows)
        f.write_text(json.dumps({
            "date": today,
            "ids": keep_ids,
            "scores": {r["id"]: r["score"] for r in rows},
            "tiers": {k: v for k, v in tier_map.items() if k in keep_ids},
            "merged": merged,
            "ai_scores": ai_sc,
            # v2.10.59：AI 读完判为利好之后才打的板块标签（只保留仍在 keep_ids 里的）
            "ai_sectors": {k: v for k, v in (ai_sectors or {}).items() if k in keep_ids},
        }, ensure_ascii=False), encoding="utf-8")
        _n_dup = sum(len(v) for v in merged.values())
        _n_hi = sum(1 for k, v in tier_map.items() if v == "high" and k in keep_ids)
        _n_sec = sum(1 for k in (ai_sectors or {}) if k in keep_ids)
        logger.info(f"初筛结果已落盘: {len(keep_ids)}条（高可信 {_n_hi}｜AI板块标签 {_n_sec} 条｜"
                    f"同事件合并 {_n_dup} 条）→ {f.name}")
    except Exception as e:
        logger.warning(f"初筛结果落盘失败(不影响选股): {e}")


def _cache_key() -> str:
    """缓存键：天+小时段（9:00-9:30 同段共享；跨天/跨小时段不串号）。"""
    import datetime as _dt
    now = _dt.datetime.now()
    return f"{now:%Y-%m-%d}-{now.hour}"


def _news_fp(item) -> str:
    """消息指纹：标题去空白/标点前30字（与 discover_beneficiaries 同口径）。"""
    import re
    t = re.sub(r"[\s\W_]+", "", (getattr(item, "title", "") or ""))[:30]
    if len(t) >= 6:
        return t
    return re.sub(r"[\s\W_]+", "", (getattr(item, "content", "") or ""))[:40]


# ═══════════════════════════════════════════════════════════════════
# v2.9.35：初筛从「分批限额」改为「一次喂完 + 全局挑选」（2026-09-22 左总实测定案）
# ───────────────────────────────────────────────────────────────────
# 【原实现的缺陷】`per_batch = limit // 批数` → 515 条分 10 批时**每批只挑 6 条**
#   （50 条里淘汰 88%）→ 同批内好料互相残杀、跨批之间不竞争
#   → 一条消息能否被挑中，取决于「它碰巧跟谁分到一批」（左总："太人机了，不够智能"）。
#   实证：9/22 隔夜 6 条"智能体/AI应用"消息只进来 1 条；
#        而这 6 条**单独喂给同一个 prompt 时 AI 全挑中（6/6）** → 是配额挤掉的，不是判断力问题。
#   后果：当天市场主线是"AI应用/软件"（云办公/ERP/智谱AI…），系统却只推出"光通信+芯片"。
# 【本版改法】不再分批、不再按批分配额 —— **把窗口消息一次性喂给 AI，让它从全局挑 limit 条**。
#   实测（9/22 同一窗口，515 条，3 种方案对比）：
#     | 方案 | 挑出 | 智能体 | AI应用 | 商品重复播报 | AI 调用 | 耗时 |
#     | 分批6条/批（原） | 60 | 1 | 0 | 7 | 11 次 | 长 |
#     | 两轮制（试做）   | 60/59/28（不稳） | 2/0/0 | 1/1/0 | 7/9/2 | 11 次 | 长 |
#     | **一次喂完（本版）** | **62** | **3** | **2** | **2** | **1 次** | **8.8s** |
#   → 召回更全（主线进来）、去重更好（重复播报被合并）、成本最低（1 次调用）、最快。
# 【关键】AI 拿到全貌后能自己判断"多条消息指向同一方向 = 主线"，
#   **不需要任何"几条算共振"的机械阈值**（左总明确反对机械规则）；
#   最终 60 条仍由 AI 逐条判定 → **"绝对是好消息才能进来"的标准不降**。
# ═══════════════════════════════════════════════════════════════════
# 批次并发数：17 批串行要 8 分钟（早盘来不及）⇒ 并发跑。
# 取 4 是保守值（DeepSeek 对并发有软限；太高会触发 429 反复重试，反而更慢）。
_BATCH_CONCURRENCY = 4

_SINGLE_PASS_MAX = 120     # **每批**喂给 AI 的消息数（正文读全文后，120 条约 39k tokens，安全）
# 🔴 v2.10.59（2026-10-17 左总"删掉那些丢消息的规则"）：这个数的含义**从"截断上限"改成"分批大小"**。
#   · 原来：池子 > 700 就**砍掉超出部分**（长假后 1139 条 → 丢了 439 条，AI 根本看不到）
#   · 现在：池子再大也**分批全判**（1978 条 → 5 批 × 400），**一条不漏**
#   为什么是 400：一条消息喂"标题60+摘要60+编号+档位"≈ 80 token ⇒ 400 条 ≈ 32k token，
#   加上系统提示词(~3k) 和输出预算，稳在 DeepSeek 64k 上下文内。
_TITLE_CHARS = 60          # 每条喂给 AI 的标题字数
# 🔴 v2.10.59（2026-10-17 左总"你为什么不读正文？读完呀"）：摘要 60 → **正文 400 字**。
#   为什么是 400：10-16 实测 2303 条正文长度 —— 中位 **34 字**、90% 分位 181、99% 分位 387。
#   ⇒ **上限 400 就能把 99.1% 的消息完整读完**，只有极少数超长文被截断（最长 1712 字）。
#   ⚠️ 代价：每条从 ~120 字涨到 ~460 字 ⇒ **每批必须从 400 条降到 120 条**，
#      否则一批就 14 万字符（约 9.7 万 token）直接撑爆 DeepSeek 64k 上下文。
_SNIPPET_CHARS = 400       # 每条喂给 AI 的**正文字数**（原文 content，不是摘要）

# 🔴 v2.10.62（2026-10-17 左总"只有这七问全部回答是才能进初筛"）：**七问总闸**
#   规则原文：`桌面/豆包初筛7问.txt`；判定口径已写进 `src/配置/初筛提示词.txt` 第六步。
#   AI 返回的每条 picks 带 `q`（7 位 1/0，Q1→Q7，Q4 固定 1=暂缓）。
#   这里做**代码侧兜底**：AI 自己应该已经把含 0 的丢掉，但实测 AI 会不听话，
#   所以代码再拦一次，并统计"兜底砍掉几条"，用来衡量 AI 有没有照做。
#   ⚠️ Q4（板块前3日是否透支）暂缓：要板块行情+板块标签，等接入后在这里补第 4 位判定。
#   ⚠️ 一键关闭：改 False → 只记录不拦截（回滚用；也可以直接删掉下面解析里的 continue）。
_SEVEN_GATE = False   # v2.10.71：单问模式没有 q，闸门停用（保留代码待七问回归）
# 🔴 v2.10.65（2026-10-17 23:47 左总"另外的先留着记录，不采用也不删；回测 Q1 和 Q5"）：
#   **淘汰位只剩 Q1（有具体动作）+ Q5（覆盖板块）**，其余全部"只记录、不淘汰"：
#   · Q2 政策数值   —— 回测：判否组超额 +0.36pp 反而高于判是组 −0.33pp（反向）
#   · Q3 正文无反向 —— 净作用 0~3 条，死条款（且全市场利空它看不到）
#   · Q4 板块透支   —— 暂缓（缺板块标签+行情，见 桌面/七问硬门_隐患清单.txt TODO-1）
#   · Q6 核心环节   —— 回测：判否组 +0.44pp(日簇t=2.52) > 判是组 +0.15pp（反向）
#   · Q7 非汇总     —— 净作用 2~4 条，且曾误杀"全产业链涨价潮"（+4.19pp）
#   ⚠️ 这几问**判读照判、q 照存**（备查/复盘），只是不参与淘汰、代码不删。
_SEVEN_GATE_SKIP = (1, 2, 3, 4, 5, 6)   # ⚠️ 当前 _SEVEN_GATE=False，本行**不生效**；
#   仅当改回七问 prompt 并置 _SEVEN_GATE=True 时才有意义（v2.10.70：只 Q1 淘汰）

# 🔴 v2.10.66（2026-10-18 09:20 左总"直接让 AI 判读当第一层筛选，不要关键词硬门"）：
#   实测（v6 池 231 条 AI 好料过关键词）：**关键词漏掉 164/231 = 71%**，
#   其中 10+ 条次日板块超额 >2pp（霍尔木兹海峡 +5.75、卡塔尔 LNG 停产 +5.75、
#   六氟化钨断供 +3.50 被黑名单"断供"砍、铝土矿出口管制 +2.07 被排除短语砍）。
#   但命中组超额 +0.38pp 高于漏掉组 +0.20pp（1.9 倍）⇒ 关键词有筛选价值，**但不能当硬门**。
#   False = 只标记不淘汰；True = 恢复"命中才进 AI"的硬门。
#   成本：全量 2400 条 ≈ 20 批 × 1 遍 ≈ ¥0.2/天（双跑已停用），耗时约 100 秒。
# ⚠️ v2.10.67（2026-10-18 09:25 左总"现在挖取全量的消息，不要关键词，先暂时不要关键词"）：
#   **关键词层整体停用**（连标记都不做、不排序），全量直接进 AI 判读。
#   置 True 恢复关键词层；_KW_HARD_GATE 决定恢复后是"硬门"还是"只标记"。
_KW_ENABLED = False
#   ⚠️ 2026-10-18 09:55 发现另一会话把这两行改成了 True/True（加了 pre_filter(mode="loose")）。
#   按左总最新指令"现在挖全量，不要关键词" ⇒ 这里必须是 False。
#   另一会话的 loose 逻辑（只挡黑名单利空+空壳）保留在代码里，置 True + _KW_HARD_GATE=False 即可启回。
_KW_HARD_GATE = False

# 🔴 v2.10.64（2026-10-17 23:30 左总"已经没有初筛双遍了，跳过这一部分"）：
#   双跑取交集曾停用 —— 当时链路是「关键词命中 → AI 七问（单遍）→ 出结果」。
# 🔴🔴 v2.10.72（2026-10-18 15:50 左总"我们的新方法可以采用双跑吗，我感觉很有用"）：**恢复双跑**。
#   实测支撑（单问版，2400 条 / 40 天，两次独立判读）：
#     · 两遍一致率 **98.8%**（2370/2400），条数几乎不受影响
#     · 两遍都判「是」的交集 63 条（单遍 76 条 → 保留 83%）
#     · **两遍不一致的 28 条超额 −0.53pp（t=−2.10、日簇 t=−2.07）** ← 双跑砍掉的正是"飘"的
#       · 仅第二遍判是的 17 条：−0.77pp（t=−2.77）
#       · 仅第一遍判是的 11 条：−0.17pp
#     · 交集 +0.01pp vs 单遍 −0.02pp（小幅改善，但整体仍无 alpha，别指望它选股）
#     · 震荡日最能体现价值：单遍 −0.16pp → 交集 +0.02pp（砍掉的 13 条 −0.90pp，t=−2.24）
#   ⇒ 双跑的作用是**降噪**，不是提收益：把"判得飘"的那批挡在看板灰档/看板外。
#   机制：看板 = 并集（条数不掉）；两遍都认的进 high/mid，只被一遍认的降为 low（灰档）。
#   代价：AI 调用 ×2（全量 ¥0.2→¥0.4/天、约 2→4 分钟；增量一轮 ¥0.01→¥0.02）。
#   ⚠️ 必须**两遍都跑全池**（不能只让第二遍复核第一遍结果 —— 实测那样 AI 判得松、效果归零）。
#
# 🔴🔴 2026-10-18 16:00 端到端实测（很重要，别被上面 98.8% 误导）：
#   用**生产同款模型**（DeepSeek，temperature=0）对最近 120 条连跑两遍 →
#     **两遍完全一致（都留 3 条，索引 [13,76,104] 一模一样），交集 == 单遍。**
#   原因：单问模式的输出只有几个整数，没有"编理由"的空间，determinism 极高；
#   而 98.8% 那个一致率是**跨判读者**（不同子代理/不同上下文）测出来的，不是"同一模型跑两次"。
#   ⇒ **单问模式下双跑大概率是"花两倍钱买同一结果"**。
#   保留 True 的理由：先跑几天，看日志 `AI初筛双跑: 一遍 X / 二遍 Y → 交集 Z`。
#     · Z 明显小于 X/Y  → 说明模型确实有波动，双跑值得留
#     · Z == X == Y     → 立刻置 False（省一半钱、省一半时间）
#   （v6 时代双跑确实有差异 X=12/Z=8，那是因为它输出"理由+分数"长文本，波动空间大；
#     现在输出收缩成整数数组，波动空间没了。）
_DOUBLE_RUN = False   # 🔴 v2.10.127（2026-10-21 23:07 左总"双问太花钱了，不确定我来看"）
#   ⚠️ 注意：**双跑只存在于「全量初筛」`ai_news_filter()` 里**，增量初筛
#      `ai_news_filter_incremental()` **一直就是单遍**（所以今天那 206 次调用本来就是单遍）。
#      置 False 的真实意义：① 让代码与 v2.10.64 的注释（"双跑已停用"）一致，不再自相矛盾；
#      ② 万一以后恢复全量链路，也不会莫名其妙跑两遍。
#      回滚：改回 True。

# 🔴🔴 v2.10.73（2026-10-18 18:05 左总"板块这一步删了，只有我人工入选并分析深筛以后
#   才能让 AI 分析板块；没有入选分析时不要擅自做主直接把板块选出来"）
#   理由（左总原话）：① 浪费成本 ② 错误的利好打板块没效果
#   False = 初筛**不打板块**（落盘 ai_sectors 为空 → 看板回退到采集层词表标签）；
#   True  = 恢复"判完之后让 AI 打板块"（v2.10.59 的旧行为）。
#   ⚠️ 深筛（点「🔗 分析」）的板块来自**受益链**自己的 `sectors`，与这里无关，不受影响。
_TAG_SECTORS_ON_FILTER = False


def seven_gate_ok(rec: dict) -> bool:
    """七问闸门（**只用于选股链路**，看板不砍）。

    淘汰位 = 除 _SEVEN_GATE_SKIP 之外的位（现为 Q1/Q3/Q5/Q7）。
    没带 q / 格式不对 → **放行**（防模型漏字段把整批清空），只记日志。
    """
    q = str((rec or {}).get("q", "") or "").strip()
    if len(q) != 7 or not set(q) <= {"0", "1"}:
        return True
    return all(q[i] == "1" for i in range(7) if i not in _SEVEN_GATE_SKIP)


async def _run_gate2(uniq: list, idxs: list, sys_p: str) -> dict:
    """第二关：逐问短路核实（Q1→Q7，遇否即停）。只对第一关留下的几十条跑，一次调用。

    返回 {全局index: {"q": 7位, "w": 理由}}；没返回的按"未判"处理（seven_gate_ok 放行）。
    """
    items = [uniq[i] for i in idxs]
    lines = []
    for n, it in enumerate(items):
        t = (getattr(it, "title", "") or "")[:_TITLE_CHARS]
        c = (getattr(it, "content", "") or "")[:_SNIPPET_CHARS]
        lines.append(f"{n}. {t} ｜ {c}")
    r = await llm_client.chat_json(
        system_prompt=sys_p,
        user_prompt=f"本批 {len(items)} 条（编号 0-{len(items) - 1}）：\n" + "\n".join(lines),
        max_tokens=max(4000, len(items) * 60),
        temperature=0,
    )

    def _num(p) -> int:
        try:
            return int(str(p.get("i", p.get("index", ""))).strip())
        except (TypeError, ValueError):
            return -1

    out: dict = {}
    for p in (r.get("pass") or []):
        n = _num(p)
        if 0 <= n < len(items):
            out[idxs[n]] = {"q": "1111111", "w": str(p.get("w", ""))[:40]}
    for p in (r.get("fail") or []):
        n = _num(p)
        if 0 <= n < len(items):
            q = str(p.get("q", "") or "").strip()
            if len(q) != 7 or set(q) - {"0", "1"}:
                q = "0000000"
            out[idxs[n]] = {"q": q, "w": str(p.get("w", ""))[:40]}
    return out


async def ai_news_filter(news_items: list, limit: int = FILTER_LIMIT) -> list:
    """按《初筛标尺 v6》从窗口消息里**逐条浅读**，挑出"大级别好消息"（**不设条数配额**）。

    Args:
        news_items: 已过平庸拦截的窗口消息（NewsItem 列表）
        limit: 安全上限（默认 200；**非配额** —— 正常日只留十余条）

    Returns:
        精选的消息列表（原对象，供 discover_beneficiaries 深读）。
        AI 失败/无结果 → 返回 []（宁缺毋滥，第3层不深读）。
    """
    if not news_items:
        return []

    # v2.7.31：只对【新闻快讯源】初筛——cninfo 订单公告由规则白名单直接进候选，
    # 不走 AI 初筛（不占名额、不浪费 AI；cninfo 标题是"公司名(代码)"不适用"好消息"判断）。
    # v2.9.51：新闻源从 2 个扩到 5 个（新增 eastmoney / ths，恢复 wallstreetcn）——
    # ⚠️ **新增消息源时必须同步这一行**，否则新源消息入库了却不进初筛 = 等于白加。
    from src.工具.source_ids import NEWS_SOURCE_IDS
    news_items = [it for it in news_items
                  if getattr(it, "source_id", "") in NEWS_SOURCE_IDS]
    if not news_items:
        return []

    # ══ v2.10.63（2026-10-17 左总"关键词筛选放在初筛前面，给初筛做一个预判断"）══
    # 关键词硬筛（零 token，纯子串匹配）：
    #   黑名单（只看标题）挡极端利空 → 丢
    #   白名单（**标题 + 正文**）命中 → 才放行进 AI 初筛
    #   两者都不中 → 丢
    # 位置必须在 AI 判读之前：池子从几千条先砍到几十/几百条，再送 AI 判读。
    # 词表在 src/配置/关键词_黑名单_利空.txt / 关键词_白名单_利好.txt（改完立即生效）。
    # 回滚：删掉下面这 4 行，即可回到"全池直接送 AI"。
    if not _KW_ENABLED:
        logger.info(f"关键词层已停用：全量 {len(news_items)} 条直接进 AI 判读")
        _kw_hit, _kw_stat = [], {"in": len(news_items), "out": 0}
    else:
        from src.分析.关键词筛选 import pre_filter, stats_line
        # ⚠️ v2.10.68（2026-10-18 09:38 左总"用关键词黑名单拦截利空，其余交给 AI"）：
        #    mode="loose" = **只挡黑名单绝对利空 + 完全无信号空壳**，白名单不再当准入。
        #    （strict 是"白名单命中才进"，实测漏 71% 好料 + 95% 大涨机会，已弃用）
        _kw_hit, _kw_stat = pre_filter(news_items, mode="loose")
        logger.info(stats_line(_kw_stat))
    if not _KW_ENABLED:
        pass
    elif _KW_HARD_GATE:
        news_items = _kw_hit
        logger.info(f"关键词硬门：只送命中 {len(news_items)} 条进 AI")
    else:
        # 🔴 v2.10.66：**只标记不淘汰** —— 命中的排前面（同 importance 先进批），一条不丢
        _hit = {id(x) for x in _kw_hit}
        news_items.sort(key=lambda x: (0 if id(x) in _hit else 1,
                                       -(getattr(x, "importance", 0) or 0)))
        logger.info(f"关键词标记：命中 {len(_kw_hit)}/{len(news_items)} 条"
                    f"（不淘汰，命中排前；全量进 AI）")
    if not news_items:
        return []

    # ══════════════════════════════════════════════════════════════
    # 🔴 v2.10.59（2026-10-17 左总"把涨停播报、汇总复盘这些丢消息的规则全删掉，
    #    板块标签在 AI 读完以后再打"）
    # ──────────────────────────────────────────────────────────────
    # **已删除的两条入口硬拦**：
    #   ① `LIMIT_BLOCK_KW`（涨停/跌停播报）—— 10-16 拦掉 31 条
    #   ② `DIGEST_KW`（汇总/复盘/早报）—— 10-16 拦掉 23 条
    #
    # 理由（左总定调）：**初筛就该是"消息 → AI 读完 → 判要不要进看板"**。
    #   入口做任何"内容判定"都是**替 AI 先判**，判错就是永久漏消息，AI 根本没机会看。
    #   这两类消息 v6 标尺本来就要求 AI 丢（铁律②"行情播报/收评复盘"），**交给 AI 判**更准：
    #   关键词会把"涨停板新规出台"（政策）和"XX 涨停"（播报）一起误杀。
    #
    # 保留的入口过滤**只有 3 条**（都不是内容判定）：
    #   · 52 个新闻源白名单（数据边界，非新闻源走各自链路）
    #   · 标题指纹去重（省钱，同一条被多源转载不重复判）
    #   · 分批上限（安全，防极端积压撑爆上下文 —— 见下面 _CHUNK_SIZE）
    #
    # 回滚：把 LIMIT_BLOCK_KW / DIGEST_KW 两段列表推导加回来即可（常量还在，未删）。
    # ══════════════════════════════════════════════════════════════
    if not news_items:
        return []

    # ══════════════════════════════════════════════════════════════
    # v2.9.33（2026-09-22 左总定案，"bc" 方案）：初筛只吃政策/行业大消息，硬排除小消息
    # ──────────────────────────────────────────────────────────────
    # 实测背景（2026-09-22 初筛 60 条）：C 级 2 条（广电运通子公司 1.85 亿合同、
    # 阳光股份子公司 22.93 亿采购）+ B 级公司收购 1 条（星帅尔）—— 都是"公司自己发的消息"，
    # 不是政策/行业级催化，却占了初筛名额、进而影响板块共振度。
    # ① C 级 = 个股小公告/噪音/利空（news_tier.C_KEYWORDS / is_company且低重要性）→ 一律不初筛
    # ② cat:公司（公司自己发的）+ 不含大订单词 → 不初筛
    #    （大订单口径与 stock_picker.BIG_ORDER_KW 完全一致，避免两处判断打架）
    # 实测影响：9/22 的 60 条 → 57 条；推票来源（AMD/韩国芯片出口/美股光通信）不受影响。
    # ══════════════════════════════════════════════════════════════
    # ══════════════════════════════════════════════════════════════
    # 🔴 v2.10.59（2026-10-17 左总"入口不该替 AI 先判"）：**`cat:公司` 硬拦也删了**。
    # ──────────────────────────────────────────────────────────────
    # 原来：`cat:公司` 且不含大订单词 → 不进初筛（10-16 拦 116 条）。
    # 现在：**全部交给 AI** —— v6 标尺铁律①本来就要求"公司消息一律丢"，
    #   AI 判得比关键词准（关键词会把"国务院部署 XX 公司重组"这类也误杀）。
    # 至此**全量入口只剩 3 道非内容判定**：新闻源白名单 / 标题指纹去重 / 分批上限。
    # 回滚：把 `if any(t=="cat:公司" for t in _tags_of(it)): ... continue` 加回来。
    # ══════════════════════════════════════════════════════════════
    if not news_items:
        return []

    # 去重（标题指纹），控输入量
    seen = set()
    uniq = []
    for item in news_items:
        fp = _news_fp(item)
        if fp in seen:
            continue
        seen.add(fp)
        uniq.append(item)
    if not uniq:
        return []

    # 30分钟缓存（同窗口 9:00/9:30 共享一次初筛结果；跨天/跨小时段不串号）
    global _cache
    now = time.time()
    key = _cache_key()
    if _cache["data"] is not None and now - _cache["ts"] < _CACHE_TTL and _cache["key"] == key:
        # 🔴 2026-10-18 修 bug：原来这里是 `_persist_filtered(_cache["data"])` ——
        #   只传 picked（交集），scores/tiers/ai_sectors 全丢 ⇒ **9:00 写好看板后，9:30
        #   命中缓存会把看板覆盖成"只有交集、档位全空、AI 板块标签全空"**（条数也掉：81→63）。
        #   改为重放首次落盘的完整快照；没有快照（老进程热更新）→ 不落盘，避免误伤。
        if _cache.get("board"):
            _persist_filtered(*_cache["board"])
        else:
            logger.info("初筛缓存命中：无看板快照 → 不重写看板（避免覆盖档位）")
        return _cache["data"]

    # ── v2.10.28（2026-10-10 左总）：AI 预计算旁路 ──
    # WorkBuddy 已在早盘前判好初筛结果 → 直接取用、**不调 LLM**（省 token）。
    # 文件缺失 / 日期不符 / 字段为空 → 落到下面原逻辑走 DeepSeek（**最坏 = 没改**）。
    from src.分析.核心.预计算 import get as _pre
    _ids = _pre("good_news_ids")
    if _ids:
        _idset = {str(x) for x in _ids}
        _sel = [it for it in news_items if str(getattr(it, "id", "")) in _idset]
        if _sel:
            logger.info(f"AI初筛：用预计算结果 {len(_sel)} 条（未调 LLM）")
            _persist_filtered(_sel)
            return _sel

    from src.配置.settings import settings
    if not settings.LLM_API_KEY:
        return []

    from src.分析.核心.llm_client import llm_client
    from src.分析.核心.personalized import get_personalized_prefix

    # ══ v2.9.49（左总 2026-09-28）：截断按【档位优先】排序 ══
    # 左总原话："必须先满足S级，然后再满足A级，再满足B级，按照重要度排名"
    # 起因（2026-09-28 长假后首个交易日）：中秋+周末连休 → 窗口跨 4 天 1139 条 > 上限 700 →
    #   旧实现只按 importance 排序，而大量消息 importance 同为 7 分 → 同分保持原始顺序 →
    #   **当天的 S/A 级被截在 700 之外**，AI 根本没机会看到（当日 5 条 S/A 级全落选，
    #   连 09:02「商务部解读第八轮中美经贸磋商成果」都没进 → 早盘选股依据全是旧消息）。
    # 现改为 (档位 S>A>B>C, 同档内 importance 降序)：S+A 全量仅 161 条 << 700 → 永不被截。
    # ⚠️ 回滚：把下一行还原成 `uniq.sort(key=lambda x: -(getattr(x, "importance", 0) or 0))`
    # 🔴 v2.10.58（2026-10-17 左总"把 SABC 档位全部清掉"）：**不再按档位排序**。
    #    原实现 (S>A>B>C, 同档 importance 降序) 是为"长假后 S/A 被截在 700 之外"打的补丁，
    #    但档位制度已废 ⇒ 改为 **importance 降序 + 同分时新消息优先**（published_at 倒序）。
    # ⚠️ 回滚：把下面 sort 换回 `(_TIER_RANK.get(...), -importance)`。
    def _cut_key(x):
        _imp = getattr(x, "importance", 0) or 0
        _pa = getattr(x, "published_at", None)
        try:
            _ts = _pa.timestamp() if _pa else 0
        except Exception:
            _ts = 0
        return (-_imp, -_ts)

    uniq.sort(key=_cut_key)
    # 🔴 v2.10.59（2026-10-17 左总"删掉那些丢消息的规则"）：**不再截断**。
    #   原来是把 uniq 截断到 _SINGLE_PASS_MAX，超出的消息直接砍掉（长假后 1139 条丢 439 条，
    #   AI 根本没机会看到）—— 这跟"入口不替 AI 先判"是同一个毛病。
    #   现在改成**分批全判**：池子再大也一批批喂完，**一条不漏**。
    _chunks = [uniq[i:i + _SINGLE_PASS_MAX]
               for i in range(0, len(uniq), _SINGLE_PASS_MAX)]
    if len(_chunks) > 1:
        logger.info(f"初筛输入 {len(uniq)} 条 → 分 {len(_chunks)} 批全判"
                    f"（每批 ≤{_SINGLE_PASS_MAX} 条，不截断）")

    persona = get_personalized_prefix()
    # v2.10.61：从 `配置/初筛提示词.txt` 读标准（每次读，改完立即生效）
    _sys = f"{persona}\n" + _load_prompt()

    def _chunk_ctx(chunk) -> str:
        lines = []
        for idx, item in enumerate(chunk):
            tier = getattr(item, "tier", "") or ""
            imp = getattr(item, "importance", 5) or 5
            title = (item.title or "")[:_TITLE_CHARS]
            snippet = (item.content or "")[:_SNIPPET_CHARS]
            lines.append(f"{idx}. [{tier}级·{imp}分] {title} ｜ {snippet}")
        return "\n".join(lines)

    async def _run_once() -> dict:
        """跑**一遍完整判读**（内部按批**并发**）→ 返回 {全局 index: {"reason":…, "score":…}}。

        v2.10.59 改分批 + 并发：
          · 正文改读全文（400字）后每批只能装 120 条 ⇒ 池子 1978 条要 17 批；
          · 串行跑 17 批要 8 分钟以上，早盘根本来不及 ⇒ **批次并发**（信号量限流）。
        ⚠️ 喂给 AI 的编号是**批内编号** 0..N-1，返回时换算成全局 index。
        ⚠️ 双跑语义没变 —— 仍然是"全池各跑一遍"，只是每遍内部再分批并发。
        """
        import asyncio as _aio
        out: dict = {}
        _sem = _aio.Semaphore(_BATCH_CONCURRENCY)
        # 七问兜底统计（本遍）：AI 自己该丢却没丢的条数 / 没带 q 的条数
        _gate_stat = {"q_missing": 0}

        async def _one(ci: int, chunk) -> tuple:
            base = ci * _SINGLE_PASS_MAX
            # 一次性输出该批全部挑中项 + 理由；给 12000 是因为**小米 MiMo 的 reason 明显更长**
            # （2026-09-22 实测 6000 会被截断 → JSON 非法 → 客户端反复重试卡死）。
            _usr = (f"本批窗口消息（共 {len(chunk)} 条，编号 0-{len(chunk)-1}）：\n"
                    f"{_chunk_ctx(chunk)}")
            async with _sem:
                try:
                    r = await llm_client.chat_json(
                        system_prompt=_sys, user_prompt=_usr,
                        max_tokens=12000, temperature=0,
                    )
                except Exception as e:
                    logger.warning(f"AI初筛·第 {ci + 1}/{len(_chunks)} 批异常（该批返回空）: {e}")
                    return []
            got = []
            _v = r.get("v")
            if _v is not None:
                # 🔴 v2.10.69（左总"AI 只能回答是或否"）：{"v":[{"i":编号,"q":"1111111"}]}
                #   不过七问的不进 got（看板 = 过七问的那些）。
                for p in _v:
                    try:
                        idx = int(str(p.get("i", p.get("index", ""))).strip())
                    except (TypeError, ValueError):
                        continue
                    if not (0 <= idx < len(chunk)):
                        continue
                    q = str(p.get("q", "") or "").strip()
                    if len(q) != 7 or set(q) - {"0", "1"}:
                        q = "0000000"
                    if _SEVEN_GATE and not seven_gate_ok({"q": q}):
                        _gate_stat["gate_drop"] = _gate_stat.get("gate_drop", 0) + 1
                        continue
                    got.append((base + idx, {
                        "reason": "", "evidence": "", "score": None, "q": q,
                    }))
                return got
            _keep = r.get("keep")
            if _keep is not None:
                # 🔴 v2.10.71 单问：{"keep":[0,3,7]}（整数编号数组，无理由无分数）
                #   兼容旧对象格式 {"keep":[{"i":0,"w":"理由"}]}
                for p in _keep:
                    try:
                        if isinstance(p, (int, float)) or (
                                isinstance(p, str) and p.strip().lstrip("-").isdigit()):
                            idx, w = int(p), ""
                        else:
                            idx = int(str(p.get("i", p.get("index", ""))).strip())
                            w = str(p.get("w", ""))[:60]
                    except (TypeError, ValueError, AttributeError):
                        continue
                    if 0 <= idx < len(chunk):
                        got.append((base + idx, {
                            "reason": w, "evidence": "", "score": None, "q": "",
                        }))
                return got
            for p in (r.get("picks") or []):
                try:
                    idx = int(str(p.get("index", "")).strip())
                except (TypeError, ValueError):
                    continue
                if not (0 <= idx < len(chunk)):
                    continue
                # ── v2.10.63 七问：这里**只记录 q，不淘汰** ──────────────────
                # 左总 2026-10-17 23:20："看板要给我 12~15 条自己筛，七问只砍选股"。
                # ⇒ 七问闸门挪到 picked 组装处（只影响选股），看板照收全部。
                _q = str(p.get("q", "") or "").strip()
                if _SEVEN_GATE and not (len(_q) == 7 and set(_q) <= {"0", "1"}):
                    _gate_stat["q_missing"] += 1
                got.append((base + idx, {
                    "reason": str(p.get("reason", ""))[:150],
                    # v2.10.61：AI 必须引用正文里的具体动作原文（引不出来就不该留）
                    "evidence": str(p.get("evidence", ""))[:160],
                    "score": _norm_score(p.get("score")),
                    "q": _q,          # 七问答案（备查 + 看板标记 + 选股闸门用）
                }))
            return got

        _results = await _aio.gather(
            *[_one(ci, c) for ci, c in enumerate(_chunks)], return_exceptions=True)
        for _res in _results:
            if isinstance(_res, Exception):
                logger.warning(f"AI初筛·某批异常（该批返回空）: {_res}")
                continue
            for k, v in (_res or []):
                out[k] = v
        if _SEVEN_GATE and (_gate_stat.get("gate_drop") or _gate_stat["q_missing"]):
            logger.info(f"七问闸门：本遍砍 {_gate_stat.get('gate_drop', 0)} 条"
                        f"｜未带 q {_gate_stat['q_missing']} 条（放行）")
        return out

    # ══ v2.10.52（2026-10-15 左总定案）：**双跑取交集**（两遍独立判读，两遍都挑中才留）══
    # 回测（10 天/3834 条）：单遍 +1.21pp(t=0.93 不显著) → 交集 +2.02pp(t=2.35, 8/9 天正) ✅
    # 机理：两遍不一致的 68 条效应全为 0/负（仅一遍留 +0.06pp、仅二遍留 −4.68pp）⇒ 交集砍的是水。
    # ⚠️ 必须**全池各跑一遍**（第二遍不能只复核第一遍结果——实测那样 AI 判得松、效果掉到不显著）。
    # 代价：AI 调用 ×2（¥0.3 → ¥0.6，仍是全链路最便宜的一层）；条数 ~14 → ~8 条/天。
    # 回滚：删掉第 2 次 _run_once()，把 both 改成 set(r1)。
    r1 = await _run_once()
    # 🔴🔴 v2.10.64（2026-10-17 23:30 左总"已经没有初筛双遍了，跳过这一部分，后面我们再删"）
    #    **双跑取交集已停用** —— 新链路：关键词命中 → AI 七问 → 出结果，只跑一遍。
    #    开关 _DOUBLE_RUN 置 True 可恢复旧逻辑；确认跑稳后整段（含 r2 / both 交集）删除。
    #    ── 待删代码范围：本段 if/else 的 else 分支 + 下面 union 里的 r2 + scores_map 里的 r2 平均 ──
    if _DOUBLE_RUN:
        r2 = await _run_once()
        both = set(r1) & set(r2)
    else:
        r2 = {}
        both = set(r1)
    # ══ v2.10.57（2026-10-17 左总"至少要有90%以上"）══
    # 🔴 实测：**精度和条数是硬约束**（10 天精确统计）——
    #   · 交集且分数≥70  → **2.2 条/天**，精度约 **88-90%**
    #   · 交集全部       → 8.3 条/天，精度约 67%
    #   · 并集全部       → 15.1 条/天，精度约 48%（"仅一遍留"那批精度只有 20%）
    #   · 规则分排序取前40 → 40 条/天，精度 **18%**（关键词分不清行情播报与政策，不能用）
    #   · 想留 40 条 ⇒ 精度必然掉到 20-30%
    # ⇒ 解法不是"二选一"，而是**分三档**：左总先看绿档（2 条≈90%），不够再翻黄、灰。
    # ⚠️ **选股用的 `picked` 仍取交集（不变）**；只有**看板落盘**用并集 + 档位。
    # ⚠️ v2.10.64：双跑停用后 both == union == r1（下面 r2 相关分支自然失效，待删）
    union = set(r1) | set(r2)
    # ══ v2.10.68 第二关：逐问短路（Q1→Q7，遇否即停）══
    #   只对第一关（二分类）留下的几条~几十条跑，一次调用，成本极低。
    #   淘汰位见 _SEVEN_GATE_SKIP（实测只留 Q1+Q5；Q2/Q6/Q7 判了但不用）。
    if _GATE2_ENABLED and both:
        _p2 = _load_prompt2()
        if _p2:
            try:
                _g2 = await _run_gate2(uniq, sorted(both), _p2)
                for _i, _d in _g2.items():
                    if _i in r1:
                        r1[_i].update(_d)
                _npass = sum(1 for _i in both
                             if str((r1.get(_i) or {}).get("q", "")) == "1111111")
                logger.info(f"第二关逐问: {len(both)} 条 → 七问全过 {_npass} 条"
                            f"（未判 {len(both) - len(_g2)} 条按放行）")
            except Exception as _e:
                logger.warning(f"第二关异常（按第一关结果放行）: {_e}")
        else:
            logger.info("第二关提示词缺失 → 只跑第一关")

    # 排序分：二分类模式没有 AI 分数 ⇒ 用程序规则分（顶层机构/全行业词/板块数/重要性）
    scores_map: dict = {}
    for i in both:
        a = (r1.get(i) or {}).get("score")
        b = (r2.get(i) or {}).get("score")
        if a is None and b is None:
            scores_map[i] = _rule_score(uniq[i])
        else:
            scores_map[i] = round(((a if a is not None else b) + (b if b is not None else a)) / 2)
    if _DOUBLE_RUN:
        logger.info(f"AI初筛双跑: 一遍 {len(r1)} / 二遍 {len(r2)} → 交集 {len(both)} 条")
    else:
        logger.info(f"AI初筛单遍（双跑已停用）: 判 {len(uniq)} 条 → 留 {len(both)} 条")
    if r1 and set(r1) == set(r2):
        logger.warning("AI初筛双跑两遍结果完全相同 → 退化为单遍（该模型确定性偏高）")

    # 🔴 v2.10.63（2026-10-17 23:20 左总"看板要给我 12~15 条自己筛，七问只砍选股"）：
    #   ① **看板** = 交集全部 + 仅一遍留（不受七问影响，条数不掉）
    #   ② **选股** picked = 交集里**过七问**的那些
    #   原来七问砍在 _run_once 里，会把看板一起砍到 6 条左右 —— 左总人工筛选余地太小。
    picked: list = []
    picked_fp = set()
    picked_scores: dict = {}
    _board_items: list = []
    _board_tiers: dict = {}
    _board_fp: set = set()
    _gate_skip = 0
    _gate_skip_why: dict = {}

    for idx in sorted(both):
        item = uniq[idx]
        fp = _news_fp(item)
        _sid = str(getattr(item, "id", "") or "")

        # ① 看板：交集**全部**进（七问不砍看板）
        if fp not in _board_fp:
            _board_fp.add(fp)
            _board_items.append(item)
            if _sid:
                _board_tiers[_sid] = "high" if _rule_score(item) >= _TIER_HIGH_SCORE else "mid"

        # ② 选股：过七问才进 picked
        _rec = r1.get(idx) or r2.get(idx) or {}
        if _SEVEN_GATE and not seven_gate_ok(_rec):
            _gate_skip += 1
            _q = str(_rec.get("q", "") or "")
            for _i in range(7):
                if _i not in _SEVEN_GATE_SKIP and _i < len(_q) and _q[_i] == "0":
                    _gate_skip_why[f"Q{_i + 1}"] = _gate_skip_why.get(f"Q{_i + 1}", 0) + 1
            continue
        if fp in picked_fp:
            continue
        picked_fp.add(fp)
        picked.append(item)
        if _sid:
            picked_scores[_sid] = scores_map.get(idx, 60)
        # v2.7.32 推断记录：边推断边写"挑中哪条消息+理由"
        try:
            from src.工具.inference_log import append_inference
            append_inference(
                "AI初筛（双跑交集）",
                [f"入选[{scores_map.get(idx, 60)}分]: {(item.title or '')[:80]} → 理由: {(r1.get(idx) or {}).get('reason', '')}"],
            )
        except Exception:
            pass

    if _gate_skip:
        logger.info(f"七问闸门（仅选股）：交集 {len(both)} 条 → 过七问 {len(picked)} 条，"
                    f"砍 {_gate_skip} 条 {_gate_skip_why}｜看板不受影响，仍 {len(_board_items)} 条")

    picked = picked[:limit]
    # ⚠️ v2.10.63：缓存**必须无条件写**（含空结果）—— 七问砍完 picked 可能为空，
    #   若不缓存，9:00 / 9:30 两次调用会重复烧一遍 AI（原逻辑只在 picked 非空时缓存）。
    _cache["ts"] = now
    _cache["data"] = picked
    _cache["key"] = _cache_key()
    _cache["board"] = None          # 下面落盘成功后补完整快照（缓存命中时重放，防档位被清空）
    if picked:
        logger.info(f"AI初筛: {len(uniq)}条 → 挑出{len(picked)}条好消息")
    else:
        logger.info(f"AI初筛: {len(uniq)}条 → 七问后选股侧 0 条（看板仍落盘 {len(_board_items)} 条）")

    if _board_items:
        # ── v2.10.57：看板落盘 = **并集 + 三档**（选股仍用上面的 picked 交集，不受影响）──
        # ⚠️ 档位必须用 **规则分** 判（与看板展示/排序同一个分），不能用 AI 分——
        #    否则会出现"规则分 42 的条目被标成高可信"（AI 分和规则分不同源，实测踩到）。
        _seen_fp = set(_board_fp)
        _n_extra = 0
        for _idx in sorted(union - both):
            _it = uniq[_idx]
            _fp = _news_fp(_it)
            if _fp in _seen_fp:
                continue
            _seen_fp.add(_fp)
            _board_items.append(_it)
            _sid = str(getattr(_it, "id", "") or "")
            if _sid:
                _r = (r1.get(_idx) or r2.get(_idx) or {})
                picked_scores[_sid] = _norm_score(_r.get("score"))
                _board_tiers[_sid] = "low"
            _n_extra += 1
        logger.info(f"初筛落盘: 高可信/mid {len(_board_items) - _n_extra} 条 + 仅一遍留 {_n_extra} 条 = {len(_board_items)} 条")

        # 🔴 v2.10.59：判完之后才打板块；v2.10.73 起**默认关掉**（左总"没人工入选就别擅自推板块"）。
        #   关掉后 ai_sectors 落空 → 看板回退到采集层词表标签（橙色）；深筛时受益链会自己产出板块。
        if _TAG_SECTORS_ON_FILTER:
            try:
                _ai_sectors = await tag_sectors_by_ai(_board_items)
            except Exception as _e:
                logger.warning(f"AI 板块标签异常（不影响初筛）: {_e}")
                _ai_sectors = {}
        else:
            _ai_sectors = {}
        _persist_filtered(_board_items, picked_scores, _board_tiers, _ai_sectors)  # v2.7.36 落盘给消息看板只读
        # 🔴 2026-10-18：把**完整看板快照**存进缓存 —— 缓存命中时用它重放，
        #   否则只重放 picked 会把档位（high/mid/low）和 AI 板块标签清空。
        _cache["board"] = (_board_items, picked_scores, _board_tiers, _ai_sectors)
    return picked


# ═══════════════════════════════════════════════════════════════════
# 初筛标尺 v6（全量 / 增量**共用同一把尺子** —— 改这里两边同时生效）
# ═══════════════════════════════════════════════════════════════════
_SYS_PROMPT_V6 = (
    # ══ v2.10.60（2026-10-17 左总"读全文了更应该判得准，收紧"）══
    # 背景实测：改成读正文全文（400字）+ 删掉入口 6 道硬拦后，10-16 一天选出 **135 条**，
    #   抽样 101 条严格复核 **只有 6 条是真利好（5.9%）**。错在下面几类：
    #   · 会议/汇报/表态/预告混入（高可信 21 条里约 12 条是这类）
    #   · 供给方向判反（"山西煤矿复产增产保供"= 煤价利空，被判成利好）
    #   · 利空没识别（"三部门调查刹车踏板断裂"照样上榜）
    # ⇒ 本次收紧：**新增铁律④（只有动作没有内容→丢）、铁律⑤（方向判反→丢）**，
    #   并把"拿不准就丢"改成可执行的判定动作（"读完正文问自己一句"）。
    "你是A股消息初筛官。下面是本批窗口消息（已按【重要度降序、同分新消息优先】排好），"
    "**每条都给了标题 + 正文全文**。\n"
    "【任务】按下面《初筛标尺 v6.1》**逐条**判断：**符合标准的全部列入 picks**"
    "（不设条数配额——符合多少就留多少，不要为凑数而放宽）。\n"
    "🔴 **你看到的是正文全文，所以判得要比只看标题时更严** —— "
    "正文里到底有没有一个「具体动作」能落到板块上，读完必须说得出来。\n"
    "【🔴 五条铁律 · 最高优先级 · 先判 · 命中即丢】\n"
    "① 公司消息（海内外一律丢）：任何具体公司的财报/业绩预告/订单/中标/并购/产品发布/"
    "扩产/涨价函/高管表态/人事/上市许可；点名英伟达/苹果/三星/Meta/微软/台积电/博通/"
    "高通/SK海力士/AMD/美光/特斯拉/OpenAI/谷歌/亚马逊/华为/小米等。拿不准是否公司消息 → 丢。\n"
    "② 行情播报（不是消息，一律丢）：价格/指数/期货的即时涨跌播报（\"WTI涨超13%\""
    "\"LME铜涨2%\"\"报XX美元/桶\"\"美股XX板块盘前普涨\"\"夜盘开盘\"）、收评/早评/复盘、"
    "某国零售/工业等外盘数据播报。\n"
    "③ 机构研报/观点（一律丢）：\"XX证券：\"\"XX机构：\"\"高盛/摩根/瑞银/花旗/中金/"
    "中信/华泰：\"\"分析师称\"\"XX预计\"；咨询机构(TrendForce/CRU/SEMI/Kpler/EIA/IEA)的看法预测；"
    "机构动态/资金流向/金融产品动态（如\"机构密集布局科技金融\"）。\n"
    "④ 🆕 **「只有动作、没有内容」的一律丢**（最容易被误判成利好的一类，务必逐条检查）：\n"
    "   · 会议/座谈会/推进会/调研/考察/听取汇报/工作部署 → 丢\n"
    "     （例：\"国常会听取\'人工智能+\'进展汇报\"、\"发改委在山西召开煤矿保供推进会\"）\n"
    "   · 预告/将于某日举行发布会/日程安排 → 丢（只有时间地点，没有内容）\n"
    "   · 纯表态/喊话/要求/强调/表示/认为/指出 → 丢\n"
    "     （例：\"人工智能是影响未来发展的关键变量\"、\"新型电池不能盲目大干快上\"）\n"
    "   · 政策解读/答记者问/负责人就XX答问 → 丢（不是新政策，只是解释）\n"
    "   · 资讯汇总/快讯/盘点/一览/内参 → 丢（例：\"【10.16锂电快讯】\"）\n"
    "   🔴 **判定动作**：读完正文，问自己一句 —— "
    "\"这条里有没有一个**具体动作**（发文/定标准/给钱/限产/准入/开工/量产），"
    "能让某个板块的公司**多赚钱或少竞争**？\" **答不出来 → 丢**。\n"
    "   ⚠️ 不要因为\"标题看着像国家大事\"\"级别很高\"就放行 —— **级别高但没措施 = 空话 = 丢**。\n"
    "⑤ 🆕 **方向必须判对**（看着像利好、其实相反的，一律丢）：\n"
    "   · **保供 / 增产 / 复产 / 释储 / 投放储备 / 扩大产能指标 / 放开进口配额** → "
    "这是**增加供给 = 价格利空**（例：\"要求山西加快停产煤矿复产\" ⇒ 煤价利空，丢）\n"
    "   · **调查 / 立案 / 处罚 / 召回 / 事故 / 约谈 / 停产整改** → 这是**利空**"
    "（例：\"三部门调查车辆刹车踏板断裂\" ⇒ 利空，丢）\n"
    "   · **对华加征关税 / 反倾销 / 出口禁令 / 制裁** → 针对中国 = 利空，丢\n"
    "   🔴 只有「**供给收缩**」（限产/减产/反内卷/环保出清/准入收紧）才是利好，别搞反。\n"
    "【正类 · 五条铁律全过之后，符合任一类才留】\n"
    "一 政策与规划：国家级产业顶层规划/全国性减税降费补贴/重大限制性政策松绑/国家级强制需求"
    "落地/国家级重大工程批复/全国性货币转向(降准降息)/国家级重大产业整合(央企重组)/部委行业"
    "专项扶持/国家级会议行业级信号/地方级大规模扶持；行业级**强制性**标准、强制认证"
    "（CCC\"须持码上岗\"、强制替换）、生产许可条件收紧、行业准入核验新规"
    "（❌ 不收征求意见稿的测试方法/术语/推荐性标准、计量规范）。"
    "🔴 **必须能说清「谁受益、受益在哪」**，说不出具体的 → 丢。\n"
    "二 供给收缩与涨价：全行业限产供给收缩/行业\"反内卷\"价格监管自律限产/上游原料暴涨/"
    "大宗商品**趋势性**突破关键位（库存新低、逼近历史高位；❌ 不收\"LME铜涨2%\"日内播报）/"
    "环保安全准入门槛趋严出清/产业景气实质变化(满产、排产紧张)。\n"
    "三 需求与海外：全行业海外需求爆发或出口关税大幅下调/海外产业政策贸易政策"
    "（❌ 对华反倾销、加征关税=针对中国，属利空，丢）/行业核心数据大幅超预期"
    "（只收新披露、指向供需紧张；❌ 不收年度统计公报/回顾性数据）。\n"
    "四 技术突破：行业级重大技术突破（研发级首次/头部企业官宣量产/商用落地）。\n"
    "五 主题与季节：国家级消费刺激假日经济/国家级展会赛事内容定档/国企改革市值管理；"
    "全国或全球\"首个·首台·首套\"的**热点主题**平台/试点/落地。\n"
    "【判定要点】只收**大级别**（国家级/部委级/全行业级/全球级 > 地方级 > 细分局部）；"
    "能带动**一个板块**的关注度（不是单只票）；**只收利好**，利空中性一律不收；"
    "🔴 **拿不准 → 一律丢**（这是真的丢：宁可漏掉一条，也不要把空话放进榜单）。\n"
    "⚠️ 同一件事的重复播报只留 1 条（保留信息最全的那条）。\n"
    # ══ v2.10.55（2026-10-17 左总"初筛给分、按分排序"）══
    # 背景：初筛原来只输出「留/丢」，看板只能按时间倒序排 ⇒ 左总人工挑消息时要一行行从头读，
    #   53 条里哪 5 条最值得看系统不告诉他。加 score 后看板按分降序、人工挑选效率直接提升。
    # ⚠️ score 只用于**排序与展示**，不参与「留/丢」判定（留/丢仍由标尺决定，回测口径不变）。
    "【重要度打分 · 每条必给 score（0-100，对A股短线1-3天的催化强度）】\n"
    "🔴 **必须拉开差距**（不要都挤在 60-70 —— 那样等于没排）：\n"
    "· 本批**最强的 1-3 条** → 85-95 分（国家级重大政策 / 全行业强制标准 / 全球级供给冲击）\n"
    "· **次强的一小批** → 70-84 分（部委级行业专项 / 明确的全行业涨价 / 重大技术突破已商用）\n"
    "· **中等** → 50-69 分（地方级大规模扶持 / 主题性事件 / 单点但方向明确）\n"
    "· **勉强够格** → 30-49 分（关联偏弱、级别不够大，仍可留但应排最后）\n"
    "🔴 **硬要求**：任何一个 10 分区间里最多放 40% 的条目；如果你发现全批分数都差不多，\n"
    "   说明没有认真横向比较，请重打。**只按催化强度打**，不看新鲜度、不看来源。\n"
    '返回 JSON: {"picks":[{"index":"消息编号","reason":"类别名(政策/供给涨价/需求海外/技术突破/主题季节)",'
    '"score":整数0-100}]}'
)


# ═══════════════════════════════════════════════════════════════════
# v2.10.53（2026-10-15 左总"人工深筛"）：**增量初筛**
# ───────────────────────────────────────────────────────────────────
# 背景：深筛暂时改人工（看板上点「入选」）。左总要"边抓边选消息"，
#   所以初筛不能只在隔夜窗口跑一次 —— **盘后每轮抓取（600s）后就要判一遍新消息**。
# 做法：只判"水位线之后新入库的 A股相关消息"，**单遍**（看板标注用，不必出票级精度），
#   结果**追加**到 .filtered_news.json（不覆盖），并推进水位线。
# ⚠️ 开机补跑天然覆盖：水位线存文件里，关机期间的积压会在开机后第一次跑时一次补判。
# ⚠️ 没有新消息 → **直接返回、不调 LLM**（盘中空转零成本）。
# ⚠️ 判读失败 → **不落盘、不推进水位线** → 下轮重判（宁重复不丢）。
# ═══════════════════════════════════════════════════════════════════

_WM_FILE = ".filter_watermark.json"       # 配置/ 下：{"date": 今天, "ts": UTC ingested_at, "last_at": 本地时间}
_FILTERED_FILE = ".filtered_news.json"    # 配置/ 下：{"date": 今天, "ids": [...], "scores": {}, "merged": {}}
_INC_MAX = 700                            # 单次最多判多少条（防极端积压撑爆输入）
# v2.10.55（C 增量口径）：最小批量 —— 新消息少时先攒着，恢复"对照池"，别判得松
_INC_MIN_BATCH = 10                       # ≥10 条才立即判（实测增量入选率 7.2% vs 全量 2%）
_INC_MAX_WAIT_MIN = 20                    # 最多攒 20 分钟（到点强制判，防饿死）


def _cfg_dir():
    from pathlib import Path
    return Path(__file__).resolve().parent.parent.parent / "配置"


def _wm_read() -> str:
    """读水位线（UTC 的 ingested_at 字符串）；跨天/缺失 → 空串。"""
    import json
    from datetime import date as _date
    f = _cfg_dir() / _WM_FILE
    if not f.exists():
        return ""
    try:
        d = json.loads(f.read_text(encoding="utf-8"))
        if isinstance(d, dict) and d.get("date") == _date.today().isoformat():
            return str(d.get("ts") or "")
    except Exception:
        pass
    return ""


def _wm_write(ts: str) -> None:
    """写水位线；v2.10.55 起同时记 `last_at`（**本机本地时间**），供"最小批量攒批"判断距上次判读多久。

    🔴 v2.10.90（2026-10-20 09:14）：**防倒退**。加了 `OR published_at >= 今天0点` 之后，
    本轮处理的消息可能包含"入库时间很旧"的盘后消息，`max_ts` 会小于原水位线 →
    水位线一倒退，下一轮就重复取同一批（实测从 00:43 退到 10-19 18:32）。
    这里只允许前进。
    """
    try:
        _old = _wm_read()
        if _old and str(ts) < str(_old):
            ts = _old
    except Exception:
        pass
    import json
    from datetime import date as _date, datetime as _dt
    try:
        (_cfg_dir() / _WM_FILE).write_text(
            json.dumps({
                "date": _date.today().isoformat(),
                "ts": ts,
                "last_at": _dt.now().strftime("%Y-%m-%d %H:%M:%S"),
            }, ensure_ascii=False),
            encoding="utf-8")
    except Exception as e:
        logger.warning(f"水位线写盘失败: {e}")


def _wm_last_at() -> str:
    """上次**判读动作**时间（本地时间）；没有记录 → 空串。"""
    import json
    from datetime import date as _date
    f = _cfg_dir() / _WM_FILE
    if not f.exists():
        return ""
    try:
        d = json.loads(f.read_text(encoding="utf-8"))
        if isinstance(d, dict) and d.get("date") == _date.today().isoformat():
            return str(d.get("last_at") or "")
    except Exception:
        pass
    return ""


def _should_wait_for_batch(n: int) -> bool:
    """v2.10.55（C 增量口径）：新消息太少 → 本轮先攒着，别急着判。

    起因（2026-10-17 实测）：增量每轮只喂 2~10 条，**没有对照池** ⇒ AI 判得松，
    入选率 **7.2%**（全量 v6 双跑约 2%，差 ~4 倍）。攒够一批再判能恢复对照感。
    规则：≥`_INC_MIN_BATCH` 条 → 立即判；不足 → 距上次判读 <`_INC_MAX_WAIT_MIN` 分钟就再等等
    （到点强制判，防"消息太少永远不判"）。
    """
    if n >= _INC_MIN_BATCH:
        return False
    from datetime import datetime as _dt
    last = _wm_last_at()
    if not last:
        return False
    try:
        t = _dt.strptime(last, "%Y-%m-%d %H:%M:%S")
    except Exception:
        return False
    return (_dt.now() - t).total_seconds() < _INC_MAX_WAIT_MIN * 60


def _rows_of(ids: list) -> dict:
    """按 id 批量取 {id: Row}（title/content/tags/importance —— 规则算分要这些）。"""
    import sqlite3
    from pathlib import Path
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
            f"SELECT id,title,content,tags,importance FROM news_items WHERE id IN ({q})", ids).fetchall()
    finally:
        con.close()
    return {str(r["id"]): r for r in rows}


def _append_filtered_ids(new_ids: list, scores: dict | None = None, tiers: dict | None = None,
                         ai_sectors: dict | None = None) -> int:
    """把新入选的 id **追加**到 .filtered_news.json（当天快照），并做**全局同事件合并**。

    v2.10.55：① `scores` 存**规则分**（`_rule_score`，看板按分降序）② 每次追加后对
    "全天所有入选"重新聚类合并（`merged`）。
    v2.10.57：`tiers` 三档。⚠️ 2026-10-18：增量已双跑（v2.10.72），但**只把交集追加进看板**、
    不追加"仅一遍认"的 → 与全量链路口径不一致（全量：并集进看板、仅一遍标 low；
    增量：只有交集进看板、没有 low）。两者都默认 `mid`，待左总定是否统一。
    ⚠️ 上一轮被合并掉的 id **要加回池子**再参与本轮聚类，否则它们永远回不来（同事件的消息晚到时）。
    """
    import json
    from datetime import date as _date
    f = _cfg_dir() / _FILTERED_FILE
    today = _date.today().isoformat()
    ids: list = []
    ai_sc: dict = {}
    tier_map: dict = {}
    ai_sec: dict = {}
    if f.exists():
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
            if isinstance(d, dict) and d.get("date") == today:
                ids = [str(x) for x in (d.get("ids") or [])]
                ai_sc = {str(k): _norm_score(v) for k, v in (d.get("ai_scores") or {}).items()}
                tier_map = {str(k): str(v) for k, v in (d.get("tiers") or {}).items()}
                ai_sec = {str(k): [str(x) for x in (v or [])]
                          for k, v in (d.get("ai_sectors") or {}).items()}
                for _k, _v in (d.get("merged") or {}).items():
                    for x in (_v or []):
                        if str(x) and str(x) not in ids:
                            ids.append(str(x))
        except Exception:
            pass
    for i in new_ids:
        i = str(i)
        if i and i not in ids:
            ids.append(i)
    for k, v in (scores or {}).items():
        ai_sc[str(k)] = _norm_score(v)
    for k, v in (tiers or {}).items():
        tier_map[str(k)] = str(v)
    for k, v in (ai_sectors or {}).items():         # v2.10.59：AI 读完才打的板块标签，累加
        if v:
            ai_sec[str(k)] = [str(x) for x in v]
    for i in ids:                                   # 增量单遍 → 没标档的默认 mid
        tier_map.setdefault(i, "mid")

    # 查库 → 规则分 → 全局聚类（跨批次也能合并：同事件晚到几条时整组重新归并）
    info = _rows_of(ids)
    # 🔴 v2.10.59（左总"把汇总复盘这些丢消息的规则全删掉"）：**已删除"事后剔除汇总类"**。
    #    AI 判进来的就是 AI 判进来的，不再用关键词二次推翻它。
    rows = []
    for i in ids:
        r = info.get(i)
        rows.append({
            "id": i,
            "title": str(_field(r, "title", "") or "") if r is not None else "",
            "score": _rule_score(r) if r is not None else 60,
        })
    rows.sort(key=lambda x: -x["score"])
    keep_ids, merged = _dedup_events(rows)

    try:
        f.write_text(json.dumps({
            "date": today,
            "ids": keep_ids,
            "scores": {r["id"]: r["score"] for r in rows},
            "tiers": {k: v for k, v in tier_map.items() if k in keep_ids},
            "merged": merged,
            "ai_scores": ai_sc,
            "ai_sectors": {k: v for k, v in ai_sec.items() if k in keep_ids},
        }, ensure_ascii=False), encoding="utf-8")
    except Exception as e:
        logger.warning(f"初筛结果追加失败: {e}")
    return len(keep_ids)


def _fetch_new_items(since_utc: str) -> list:
    """取"水位线之后新入库的、A股相关（有 sector/stock 标签）的新闻源消息"。

    ⚠️ v2.10.53 修正（2026-10-15 实测踩坑）：**必须复用全量版的规则硬拦** ——
       涨停/跌停播报、C 级小消息、`cat:公司` 且无大订单。否则公司消息与利空会直接涌进
       AI，在"单遍"判读下被漏过（当天实测出现了"XX公司配合调查"这类明显不该留的）。
       另做**标题指纹去重**（同一件事多源转载只留一条）。
    """
    import json
    import re
    import sqlite3
    from pathlib import Path
    from src.工具.source_ids import NEWS_SOURCE_IDS

    # v2.10.59：`BIG_ORDER_KW` 导入已删（`cat:公司` 硬拦移除后不再需要）

    db = Path(__file__).resolve().parent.parent.parent / "存储" / "ashare_news.db"
    if not db.exists():
        return []
    con = sqlite3.connect(str(db))
    con.row_factory = sqlite3.Row
    # ⚠️ 必须**先按源过滤再 LIMIT** —— 否则 LIMIT 会先吃掉非新闻源的消息、
    #    把本轮截断在半路（2026-10-15 实测：480 条只取到 09:18 UTC 就停了）。
    _srcs = list(NEWS_SOURCE_IDS)
    _ph = ",".join("?" * len(_srcs))
    # 🔴🔴 v2.10.97（2026-10-20 16:30 血账修正）：**回退 v2.10.89 的 OR 条件**。
    #   v2.10.89 写成 `ingested_at > ? OR published_at >= 今天0点`，本意是补隔夜漏判，
    #   结果 `published_at >= 今天0点` 的集合**随每一轮不断变大**（越晚跑覆盖越多），
    #   于是每 10 分钟一轮都在**重判全天消息**：今天 651 次调用、1056 万输入 token、约 ¥21.4，
    #   正常应 30~60 次 / 100~200 万 / ¥1~2（多花约 10 倍）。
    #   改为：**只在跨天首轮**把起点回拨到"昨天 15:30"，把隔夜补判一次性做完；
    #   之后仍按 `ingested_at` 纯增量（这样每轮只判新进来的）。
    from datetime import date as _date2, datetime as _dt2, timedelta as _td2
    _since = since_utc
    if not _since:
        _y = _date2.today() - _td2(days=1)
        _since = f"{_y.isoformat()} 07:30:00"        # 昨天 15:30 北京 = 07:30 UTC
        logger.info(f"跨天首轮：水位线回拨到 {_since}(UTC) 以补判隔夜消息（仅此一次）")
    try:
        rows = con.execute(
            f"SELECT id,source_id,title,content,tags,importance,tier,ingested_at "
            f"FROM news_items WHERE ingested_at > ? AND source_id IN ({_ph}) "
            f"ORDER BY ingested_at LIMIT ?",
            (_since, *_srcs, _INC_MAX)).fetchall()
    finally:
        con.close()

    out = []
    seen = set()
    for r in rows:
        title = r["title"] or ""
        # 🔴 v2.10.59（2026-10-17 左总"把涨停播报、汇总复盘这些丢消息的规则全删掉，
        #    板块标签在 AI 读完以后再打"）—— **已删除 4 条入口硬拦**：
        #    ① LIMIT_BLOCK_KW 涨停/跌停播报  ② DIGEST_KW 汇总/复盘
        #    ③ `无 sector:/stock: 标签就丢`（10-16 砍掉 933 条，抽样 5% 是真利好）
        #    ④ `cat:公司 且无大订单`（10-16 砍 116 条）
        # ⇒ 增量与全量口径完全对齐：**只留新闻源 + 标题去重**，内容判定全交给 AI。
        #    回滚：把这 4 段 if 加回来（常量/LIMIT_BLOCK_KW/DIGEST_KW/BIG_ORDER_KW 都还在）。
        fp = re.sub(r"[\s\W_]+", "", title)[:30]
        if len(fp) >= 6:
            if fp in seen:
                continue                                # 标题指纹去重（唯一保留，纯省钱不判内容）
            seen.add(fp)
        out.append(r)

    # ══ v2.10.68（2026-10-18）：增量与全量同口径 —— loose 只挡利空+空壳 ══
    if _KW_ENABLED:
        from src.分析.关键词筛选 import pre_filter, stats_line
        _kw_hit, _kw_stat = pre_filter(out, mode="loose")
        if _kw_stat["in"]:
            logger.info("增量" + stats_line(_kw_stat))
        if _KW_HARD_GATE:
            out = _kw_hit
        else:
            _hit = {id(x) for x in _kw_hit}
            out.sort(key=lambda x: 0 if id(x) in _hit else 1)   # 命中排前，不淘汰
    return out


async def ai_news_filter_incremental() -> list:
    """增量初筛（v2.10.53）：判"水位线之后新入库的 A股相关消息"，单遍，追加落盘。

    返回本次新入选的消息 id 列表。无新消息 → 返回 []（**不调 LLM**）。
    """
    from datetime import datetime, timedelta, timezone

    since = _wm_read()
    if not since:
        # 首次跑（当天无水位线）→ 从【隔夜窗口起点】= **上一交易日 15:00（北京）**起。
        # ⚠️ v2.10.53 修正（2026-10-16 实测踩到）：**不能用"今天 00:00"** ——
        #    看板的窗口是"上一交易日 15:00 → 现在"（**跨自然日**），按自然日会漏掉
        #    昨天 15:00~24:00 那一整段 ⇒ 看板前半天一条标签都没有（当天窗口内只剩 3 条）。
        from src.工具.trading_window import overnight_start_utc
        since = overnight_start_utc().strftime("%Y-%m-%d %H:%M:%S")

    rows = _fetch_new_items(since)
    max_ts = max([str(r["ingested_at"]) for r in rows], default=since)
    if not rows:
        return []

    # v2.10.55（C）：新消息太少 → 先攒着（AI 只见几条会判得松：实测增量入选率 7.2% vs 全量 2%）
    if _should_wait_for_batch(len(rows)):
        logger.info(f"增量初筛: 待判 {len(rows)} 条 < 最小批量 {_INC_MIN_BATCH} → 本轮先攒"
                    f"（最多等 {_INC_MAX_WAIT_MIN} 分钟，水位线不动）")
        return []

    # 🔴 v2.10.59：排序**与全量版完全一致**（重要度降序 + 同分新消息优先）。
    #   原来这里按「档位 S>A>B」排 —— 档位制度 v2.10.58 已废，这行是残留，一并清掉。
    rows.sort(key=lambda r: (-(r["importance"] or 5), -_ts_of(r)))

    # 🔴 v2.10.59：正文改读全文（400字）后，**一次喂 700 条会撑爆上下文**（700×460≈32万字符）
    #   ⇒ 按 _SINGLE_PASS_MAX（120 条）分批，逐批判读。
    from src.分析.核心.personalized import get_personalized_prefix
    from src.分析.核心.llm_client import llm_client
    _sys_inc = f"{get_personalized_prefix()}\n" + _load_prompt()
    _inc_chunks = [rows[i:i + _SINGLE_PASS_MAX]
                   for i in range(0, len(rows), _SINGLE_PASS_MAX)]

    keep_idx: list = []
    scores_by_id: dict = {}
    for _ci, _chunk in enumerate(_inc_chunks):
        _base = _ci * _SINGLE_PASS_MAX
        _lines = []
        for _i, _r in enumerate(_chunk):
            _t = (_r["title"] or "")[:_TITLE_CHARS]
            _c = (_r["content"] or "")[:_SNIPPET_CHARS]
            _lines.append(f"{_i}. [{_r['tier'] or ''}级·{_r['importance'] or 5}分] {_t} ｜ {_c}")
        async def _judge_once() -> set:
            """跑一遍判读，返回本批 kept 的**批内索引**集合（异常向上抛）。"""
            _r = await llm_client.chat_json(
                system_prompt=_sys_inc,
                user_prompt=(f"本批窗口消息（共 {len(_chunk)} 条，编号 0-{len(_chunk)-1}）：\n"
                             + "\n".join(_lines)),
                max_tokens=12000,
                temperature=0,
                # ⚠️ v2.10.53（2026-10-16）：**必须绕过早盘闸门** —— 增量初筛只做看板标注、
                #    不参与选股，而左总 8:50 开机就要看标记；闸门窗口是 08:00~09:40，
                #    不绕就永远判不出来（2026-10-16 08:31 实测被拦 ⇒ 入选 0 条）。
                bypass_morning_block=True,
            )
            return _parse_keep_idx(_r, len(_chunk))

        try:
            _k1 = await _judge_once()
        except Exception as e:
            logger.warning(f"增量初筛异常（本轮不落盘、水位线不推进，下轮重判）: {e}")
            return []

        # 🔴 v2.10.72（2026-10-18 15:50 左总"新方法可以采用双跑吗"）：**增量也双跑取交集**。
        #   实测（2400 条 / 40 天）：两遍一致率 98.8%；两遍不一致的 28 条超额 **−0.53pp（t=−2.10）**，
        #   即"判得飘"的确实是水 ⇒ 交集是近乎免费的降噪。
        #   代价：增量 AI 调用 ×2（看板一轮约 ¥0.01→¥0.02）。第二遍失败 → 按第一遍放行。
        if _DOUBLE_RUN:
            try:
                _k2 = await _judge_once()
                _k = _k1 & _k2
                logger.info(f"增量双跑·第 {_ci + 1}/{len(_inc_chunks)} 批: "
                            f"一遍 {len(_k1)} / 二遍 {len(_k2)} → 交集 {len(_k)}"
                            f"（砍掉 {len(_k1 | _k2) - len(_k)} 条飘的）")
            except Exception as e:
                logger.warning(f"增量双跑·第二遍失败（按第一遍结果放行）: {e}")
                _k = _k1
        else:
            _k = _k1

        for idx in sorted(_k):
            gi = _base + idx
            keep_idx.append(gi)
            scores_by_id[str(rows[gi]["id"])] = _imp_of(rows[gi]) * 10
    if len(_inc_chunks) > 1:
        logger.info(f"增量初筛分批: {len(rows)} 条 → {len(_inc_chunks)} 批（每批 ≤{_SINGLE_PASS_MAX}）")

    # v2.10.55：按分数降序输出（看板按分排；落盘时还会再排一次）
    new_ids = [str(rows[i]["id"]) for i in sorted(set(keep_idx))]
    new_ids.sort(key=lambda x: -scores_by_id.get(x, 60))

    # 🔴 v2.10.59：判完之后打板块；v2.10.73 起**默认关掉**（同全量，左总"没人工入选就别推板块"）。
    _ai_sec: dict = {}
    if _TAG_SECTORS_ON_FILTER and new_ids:
        try:
            _tag_items = [rows[i] for i in sorted(set(keep_idx)) if 0 <= i < len(rows)]
            _ai_sec = await tag_sectors_by_ai(_tag_items)
        except Exception as _e:
            logger.warning(f"AI 板块标签异常（不影响初筛）: {_e}")
            _ai_sec = {}
    total = _append_filtered_ids(new_ids, scores_by_id, None, _ai_sec)
    _wm_write(max_ts)
    logger.info(f"增量初筛: 新消息 {len(rows)} 条 → 入选 {len(new_ids)} 条"
                f"（合并后累计 {total} 条）")
    return new_ids



# ═══════════════════════════════════════════════════════════════════
# v2.10.59（2026-10-17 左总"**板块标签在 AI 读完以后再打**"）
#   以前：采集入库时就用**词表**给所有消息打 sector 标签，还拿它当"进不进初筛"的门槛。
#   现在：入口不再看标签；**AI 判为利好之后，再让 AI 给这些消息打"利好板块"**。
# ═══════════════════════════════════════════════════════════════════
_SYS_TAG_SECTORS = (
    "你是A股板块归类员。下面是一批**已经确认是利好消息**的财经消息。\n"
    "【任务】给每条消息指出它**利好哪些A股板块**。\n"
    "· 每条 1-3 个板块，用**市场通用板块名**（例：半导体、光伏设备、储能、证券、军工、"
    "汽车零部件、煤炭、化工、有色金属、电网设备、算力、低空经济、旅游、餐饮、航运）\n"
    "· 只写**受益板块名**，不要写个股名、不要写理由、不要写长句\n"
    "· 板块名要**短**（2-8 字）\n"
    "· 实在判断不出利好哪个板块 → 给空数组 []\n"
    '返回 JSON: {"sectors":[{"index":"编号","s":["板块1","板块2"]}]}'
)


async def tag_sectors_by_ai(items: list) -> dict:
    """给**已入选**的消息打「利好板块」标签，返回 {消息id: [板块名…]}。

    🔴 为什么不用现成的词表 `extract_sectors`：
       实测（2026-10-17）它对政策消息**基本失效** ——
         · "商务部拟修订《中国禁止出口限制出口技术目录》" → []
         · "国常会：依法依规治理低价无序竞争"         → []
         · "两部门联合发文推动电影+体育跨界合作"       → []
       因为词表只认"半导体""光伏"这种**明写**的板块词，而政策消息通常不写板块名。
       ⇒ 只有 AI 读完能判断"这条利好谁"。

    ⚠️ 只对入选的十几~几十条跑**一次**（不是全池），成本 <¥0.01。
    失败/异常 → 返回 {}（不影响初筛结果，只是看板少个板块标签）。
    """
    if not items:
        return {}
    from src.分析.核心.llm_client import llm_client

    lines = []
    id_of: dict = {}
    for i, it in enumerate(items):
        sid = str(_field(it, "id", "") or "")
        if not sid:
            continue
        id_of[i] = sid
        title = str(_field(it, "title", "") or "")[:80]
        snippet = str(_field(it, "content", "") or "")[:120]
        lines.append(f"{i}. {title} ｜ {snippet}")
    if not lines:
        return {}

    try:
        r = await llm_client.chat_json(
            system_prompt=_SYS_TAG_SECTORS,
            user_prompt=f"共 {len(lines)} 条：\n" + "\n".join(lines),
            max_tokens=2000,
            temperature=0,
        )
    except Exception as e:
        logger.warning(f"AI 打板块标签失败（不影响初筛）: {e}")
        return {}

    out: dict = {}
    for p in (r.get("sectors") or []):
        try:
            idx = int(str(p.get("index", "")).strip())
        except (TypeError, ValueError):
            continue
        sid = id_of.get(idx)
        if not sid:
            continue
        secs = [str(x).strip() for x in (p.get("s") or []) if str(x).strip()]
        # 过滤脏值：太长的不收（>12 字基本是句子，不是板块名）
        secs = [s for s in secs if len(s) <= 12][:3]
        if secs:
            out[sid] = secs
    if out:
        logger.info(f"AI 打板块标签: {len(items)} 条入选 → {len(out)} 条拿到板块")
    return out

